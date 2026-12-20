"""Tests for dropbrief.fetch — the m1 fetch + 15-min cache falsifier.

All network is stubbed via ``httpx.MockTransport``; no real egress.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from dropbrief.fetch import Cache, Fetcher, ProbeError
from dropbrief.registry import load_default

HF = "https://huggingface.co/api/models/"
MS = "https://www.modelscope.cn/api/v1/models/"
CFG = "https://huggingface.co/"


def _handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if url.startswith(HF):
        repo = url[len(HF):]
        if "pulled" in repo:
            return httpx.Response(404, json={"error": "repo not found"})
        return httpx.Response(
            200,
            json={
                "id": repo,
                "siblings": [
                    {"rfilename": "config.json"},
                    {"rfilename": "model.safetensors"},
                    {"rfilename": "tokenizer.json"},
                ],
            },
        )
    if url.startswith(MS):
        repo = url[len(MS):]
        return httpx.Response(
            200,
            json={"Data": {"Files": [{"Name": "config.json"}, {"Name": "model.pt"}]}},
        )
    if url.startswith(CFG) and url.endswith("config.json"):
        return httpx.Response(200, json={"model_type": "qwen3", "hidden_size": 5120})
    return httpx.Response(404, text="no route")


def _client() -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(_handler), headers={"User-Agent": "test"})


def _fetcher(tmp_path: Path) -> Fetcher:
    return Fetcher(client=_client(), cache=Cache(tmp_path / "cache"))


def _fetcher_with(tmp_path: Path, handler) -> Fetcher:  # type: ignore[no-untyped-def]
    client = httpx.Client(transport=httpx.MockTransport(handler), headers={"User-Agent": "test"})
    return Fetcher(client=client, cache=Cache(tmp_path / "cache"))


def test_resolve_known_drops():
    reg = load_default()
    for name in ("qwen3.8-27b", "Qwen3.8-27B", "Qwen/Qwen3.8-27B"):
        rec = reg.resolve(name)
        assert rec.model_id == "Qwen/Qwen3.8-27B"
    assert reg.resolve("glm-4.5").model_id == "THUDM/GLM-4.5"


def test_resolve_unknown_raises():
    reg = load_default()
    with pytest.raises(KeyError):
        reg.resolve("llama-3")


def test_fetch_live_status_parses_both_surfaces(tmp_path):
    rec = load_default().resolve("qwen3.8-27b")
    live = _fetcher(tmp_path).fetch_live_status(rec)
    surfaces = {r.surface for r in live.repos}
    assert surfaces == {"huggingface", "modelscope"}
    assert all(r.live for r in live.repos)
    assert live.repos[0].file_count == 3  # HF siblings
    assert live.repos[1].file_count == 2  # MS Files
    # quant inventory mirrors the registry specs, probed live
    kinds = sorted(q.kind for q in live.quant_inventory)
    assert kinds == ["fp8", "gguf", "gguf"]
    assert all(q.live for q in live.quant_inventory)


def test_fetch_live_status_15min_cache_hit(tmp_path):
    rec = load_default().resolve("qwen3.8-27b")
    fetcher = _fetcher(tmp_path)
    first = fetcher.fetch_live_status(rec)
    assert first.cache_hit is False
    second = fetcher.fetch_live_status(rec)
    assert second.cache_hit is True
    # identical content served from cache
    assert second.model_id == first.model_id
    assert [r.live for r in second.repos] == [r.live for r in first.repos]


def test_cache_expires_after_ttl(tmp_path):
    cache = Cache(tmp_path / "c", ttl_seconds=1)
    cache.set("k", {"v": 1}, fetched_at=datetime.now(timezone.utc))
    assert cache.get("k") == {"v": 1}
    expired = datetime.now(timezone.utc) - timedelta(seconds=60)
    cache.set("k2", {"v": 2}, fetched_at=expired)
    assert cache.get("k2") is None


def test_pulled_repo_marked_not_live(tmp_path):
    rec = load_default().resolve("qwen3.8-27b")
    rec = rec.model_copy(update={"hf_repo": "Qwen/pulled-mid-release"})
    live = _fetcher(tmp_path).fetch_live_status(rec)
    hf = next(r for r in live.repos if r.surface == "huggingface")
    assert hf.live is False
    assert hf.http_status == 404
    assert hf.note == "not found / pulled"


def test_fetch_config_returns_parsed_json(tmp_path):
    rec = load_default().resolve("qwen3.8-27b")
    cfg = _fetcher(tmp_path).fetch_config(rec)
    assert cfg == {"model_type": "qwen3", "hidden_size": 5120}


def test_fetch_config_uses_registry_config_path(tmp_path):
    # The registry's config_path is the single source of truth; a drop that
    # declares a non-default release config must be fetched from that path,
    # not the hardcoded default config.json.
    rec = load_default().resolve("qwen3.8-27b").model_copy(
        update={"config_path": "config_v2.json"}
    )
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        seen.append(url)
        if url.endswith("config_v2.json"):
            return httpx.Response(200, json={"model_type": "v2-arch", "hidden_size": 9999})
        if url.endswith("config.json"):
            return httpx.Response(200, json={"model_type": "WRONG-DEFAULT-CONFIG"})
        return httpx.Response(404, text="no route")

    client = httpx.Client(transport=httpx.MockTransport(handler), headers={"User-Agent": "test"})
    fetcher = Fetcher(client=client, cache=Cache(tmp_path / "cache"))

    cfg = fetcher.fetch_config(rec)
    assert cfg == {"model_type": "v2-arch", "hidden_size": 9999}
    assert any(u.endswith("config_v2.json") for u in seen)
    assert not any(u.endswith("/config.json") for u in seen)

    # repeat call is served from the per-path cache — still one request
    fetcher.fetch_config(rec)
    assert len(seen) == 1


def test_fetch_config_cached(tmp_path):
    rec = load_default().resolve("qwen3.8-27b")
    fetcher = _fetcher(tmp_path)
    calls = {"n": 0}
    orig = fetcher.client.get

    def counting_get(url, *a, **kw):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        return orig(url, *a, **kw)

    fetcher.client.get = counting_get  # type: ignore[assignment]
    fetcher.fetch_config(rec)
    fetcher.fetch_config(rec)
    # second call served from cache — only one network GET
    assert calls["n"] == 1


@pytest.mark.parametrize("bad", [{}, {"error": "Not Found"}])
def test_fetch_config_refetches_error_shaped_cache(tmp_path, bad):
    reg = load_default()
    rec = reg.resolve("qwen3.8-27b")
    prior = reg.prior(rec)
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json={"model_type": "qwen3", "hidden_size": 5120})

    fetcher = _fetcher_with(tmp_path, handler)
    fetcher._cache.set(f"config:{rec.model_id}:config.json", bad)
    fetcher._cache.set(f"config:{prior.model_id}:config.json", bad)
    assert fetcher.fetch_config(rec) == {"model_type": "qwen3", "hidden_size": 5120}
    assert fetcher.fetch_config(prior) == {"model_type": "qwen3", "hidden_size": 5120}
    assert calls["n"] == 2


@pytest.mark.parametrize("bad", [{}, {"error": "Not Found"}, {"model_type": ""}])
def test_fetch_config_rejects_error_shaped_http_200(tmp_path, bad):
    rec = load_default().resolve("qwen3.8-27b")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=bad)

    fetcher = _fetcher_with(tmp_path, handler)
    with pytest.raises(ValueError):
        fetcher.fetch_config(rec)
    assert fetcher._cache.get(f"config:{rec.model_id}:config.json") is None


@pytest.mark.parametrize("surface", ["hf", "ms"])
@pytest.mark.parametrize("failure", ["connect_error", "timeout", "503", "429", "403"])
def test_degraded_probe_raises_and_does_not_cache(tmp_path, surface, failure):
    def failing(request: httpx.Request) -> httpx.Response:
        if failure == "connect_error":
            raise httpx.ConnectError("simulated outage", request=request)
        if failure == "timeout":
            raise httpx.ConnectTimeout("simulated connect timeout", request=request)
        return httpx.Response(int(failure), text="upstream failure")

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if surface == "hf" and url.startswith(HF):
            return failing(request)
        if surface == "ms" and url.startswith(MS):
            return failing(request)
        return _handler(request)

    rec = load_default().resolve("qwen3.8-27b")
    fetcher = _fetcher_with(tmp_path, handler)
    with pytest.raises(ProbeError) as excinfo:
        fetcher.fetch_live_status(rec)
    assert fetcher._cache.get(f"live:{rec.model_id}") is None
    assert not fetcher._cache._path(f"live:{rec.model_id}").exists()
    if failure == "connect_error":
        assert "simulated outage" in str(excinfo.value)


@pytest.mark.parametrize(
    "body_kind", ["list", "string", "null", "non-json", "siblings-int", "siblings-null"]
)
def test_hf_probe_bad_200_body_is_diagnostic_not_live(tmp_path, body_kind):
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == HF + "Qwen/Qwen3.8-27B":
            if body_kind == "list":
                return httpx.Response(200, json=[])
            if body_kind == "string":
                return httpx.Response(
                    200, content=b'"error"', headers={"content-type": "application/json"}
                )
            if body_kind == "null":
                return httpx.Response(
                    200, content=b"null", headers={"content-type": "application/json"}
                )
            if body_kind == "non-json":
                return httpx.Response(200, text="not json")
            if body_kind == "siblings-null":
                return httpx.Response(200, json={"siblings": None})
            return httpx.Response(200, json={"siblings": 5})
        return _handler(request)

    rec = load_default().resolve("qwen3.8-27b")
    fetcher = _fetcher_with(tmp_path, handler)
    live = fetcher.fetch_live_status(rec)
    hf = next(r for r in live.repos if r.surface == "huggingface")
    assert hf.live is False
    assert hf.http_status == 200
    assert hf.note
    # A malformed 200 is not a definitive answer, so it must not be cached.
    assert fetcher._cache.get(f"live:{rec.model_id}") is None


def test_malformed_200_is_not_cached_and_refetches(tmp_path):
    rec = load_default().resolve("qwen3.8-27b")
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == HF + rec.hf_repo:
            calls["n"] += 1
            return httpx.Response(200, json=[])
        return _handler(request)

    fetcher = _fetcher_with(tmp_path, handler)
    first = fetcher.fetch_live_status(rec)
    assert first.cache_hit is False
    assert fetcher._cache.get(f"live:{rec.model_id}") is None
    second = fetcher.fetch_live_status(rec)
    assert second.cache_hit is False
    assert calls["n"] == 2


def test_malformed_quant_probe_blocks_live_cache(tmp_path):
    rec = load_default().resolve("qwen3.8-27b")
    quant_repo = rec.quants[0].repo
    assert rec.quants[0].surface == "huggingface"

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == HF + quant_repo:
            return httpx.Response(200, json={"siblings": None})
        return _handler(request)

    fetcher = _fetcher_with(tmp_path, handler)
    live = fetcher.fetch_live_status(rec)
    assert all(q.live is False for q in live.quant_inventory if q.repo == quant_repo)
    assert fetcher._cache.get(f"live:{rec.model_id}") is None


def test_modelscope_probe_non_object_body_does_not_raise(tmp_path):
    rec = load_default().resolve("qwen3.8-27b")

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == MS + rec.modelscope_id:
            return httpx.Response(200, json=[])
        return _handler(request)

    fetcher = _fetcher_with(tmp_path, handler)
    live = fetcher.fetch_live_status(rec)
    ms = next(r for r in live.repos if r.surface == "modelscope")
    assert ms.live is False
    assert ms.http_status == 200
    assert ms.note
    assert fetcher._cache.get(f"live:{rec.model_id}") is None


def test_modelscope_null_files_is_diagnostic_not_live(tmp_path):
    rec = load_default().resolve("qwen3.8-27b")

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == MS + rec.modelscope_id:
            return httpx.Response(200, json={"Data": {"Files": None}})
        return _handler(request)

    fetcher = _fetcher_with(tmp_path, handler)
    live = fetcher.fetch_live_status(rec)
    ms = next(r for r in live.repos if r.surface == "modelscope")
    assert ms.live is False
    assert ms.http_status == 200
    assert "not a list" in ms.note
    assert fetcher._cache.get(f"live:{rec.model_id}") is None


def test_healthy_second_fetch_makes_no_http_calls(tmp_path):
    rec = load_default().resolve("qwen3.8-27b")
    fetcher = _fetcher(tmp_path)
    calls = {"n": 0}
    orig = fetcher.client.get

    def counting_get(url, *a, **kw):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        return orig(url, *a, **kw)

    fetcher.client.get = counting_get  # type: ignore[assignment]
    first = fetcher.fetch_live_status(rec)
    assert first.cache_hit is False
    assert all(r.live for r in first.repos)
    assert all(q.live for q in first.quant_inventory)
    calls_after_first = calls["n"]
    second = fetcher.fetch_live_status(rec)
    assert second.cache_hit is True
    assert calls["n"] == calls_after_first
