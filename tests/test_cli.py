"""Tests for the dropbrief CLI surface — command contracts on bad input."""

from __future__ import annotations

import httpx
import pytest
from typer.testing import CliRunner

import dropbrief.snapshot as snap
from dropbrief import LiveStatus, RepoStatus
from dropbrief.cli import app
from dropbrief.fetch import Cache, Fetcher, ProbeError
from dropbrief.snapshot import load_snapshot

runner = CliRunner()


class _StubFetcher:
    """Offline stand-in for fetch.Fetcher on the online brief path."""

    def fetch_live_status(self, record):
        return LiveStatus(
            model_id=record.model_id,
            repos=[
                RepoStatus(
                    surface="huggingface",
                    repo=record.hf_repo,
                    http_status=200,
                    live=True,
                    note="ok",
                )
            ],
        )

    def fetch_config(self, record, config_path=None):
        return {"model_type": "qwen3", "hidden_size": 5120}


class _FailingFetcher:
    """Stand-in whose probes always fail transiently."""

    def fetch_live_status(self, record):
        raise ProbeError("simulated outage")

    def fetch_config(self, record, config_path=None):
        raise ProbeError("simulated outage")


def _flat(text: str) -> str:
    # rich hard-wraps long lines in captured output; rejoin them so path
    # containment checks are wrap-tolerant.
    return text.replace("\n", "")


def test_brief_unknown_model_is_clean_error_exit_2():
    result = runner.invoke(app, ["brief", "not-a-model"])
    assert result.exit_code == 2
    assert "error:" in result.output
    assert "unknown model" in result.output
    assert "Traceback" not in result.output
    assert "KeyError" not in result.output


def test_brief_offline_unknown_model_is_clean_error_exit_2():
    result = runner.invoke(app, ["brief", "--offline", "not-a-model"])
    assert result.exit_code == 2
    assert "error:" in result.output
    assert "unknown model" in result.output
    assert "Traceback" not in result.output


def test_status_unknown_model_stays_exit_2():
    result = runner.invoke(app, ["status", "not-a-model"])
    assert result.exit_code == 2
    assert "unknown model" in result.output


def test_diff_unknown_model_stays_exit_2():
    result = runner.invoke(app, ["diff", "not-a-model"])
    assert result.exit_code == 2
    assert "unknown model" in result.output


def test_brief_offline_corrupt_snapshot_is_clean_error_exit_1(tmp_path, monkeypatch):
    # A snapshot mangled in air-gap transfer must produce a one-line error
    # naming the file — never a raw pydantic traceback (m10).
    alias_dir = tmp_path / "qwen3.8-27b"
    alias_dir.mkdir(parents=True)
    (alias_dir / "brief.json").write_text("{model_id: oops\n", encoding="utf-8")
    monkeypatch.setattr(snap, "DEFAULT_SNAPSHOT_DIR", tmp_path)
    monkeypatch.setattr(snap, "PACKAGED_SNAPSHOT_DIR", tmp_path / "no-packaged")
    monkeypatch.setattr(snap, "SHIPPED_SNAPSHOT_DIR", tmp_path / "no-shipped")

    result = runner.invoke(app, ["brief", "qwen3.8-27b", "--offline"])
    assert result.exit_code == 1
    assert "error:" in result.output
    assert str(alias_dir / "brief.json") in _flat(result.output)
    assert "Traceback" not in result.output
    assert "ValidationError" not in result.output


def test_brief_save_snapshot_writes_the_offline_json(tmp_path, monkeypatch):
    # The connected-to-air-gap handoff: --save-snapshot writes the DropBrief
    # JSON the offline mode reads (m11).
    monkeypatch.setattr(snap, "DEFAULT_SNAPSHOT_DIR", tmp_path / "snapshots")
    monkeypatch.setattr("dropbrief.cli.Fetcher", _StubFetcher)

    result = runner.invoke(
        app, ["brief", "qwen3.8-27b", "--save-snapshot", "--out", str(tmp_path / "md")]
    )
    assert result.exit_code == 0, result.output
    snap_file = tmp_path / "snapshots" / "qwen3.8-27b" / "brief.json"
    assert snap_file.exists()
    assert str(snap_file) in _flat(result.output)

    loaded = load_snapshot("qwen3.8-27b", snapshot_dir=tmp_path / "snapshots")
    assert loaded.model_id == "Qwen/Qwen3.8-27B"
    assert loaded.arch_delta.is_identical_arch is True


def test_brief_save_snapshot_conflicts_with_offline():
    result = runner.invoke(app, ["brief", "--offline", "--save-snapshot", "qwen3.8-27b"])
    assert result.exit_code == 2
    assert "error:" in result.output
    assert "--save-snapshot" in result.output
    assert "Traceback" not in result.output


def test_diff_root_drop_exits_1_with_note():
    # A drop with no registered prior cannot answer "did the architecture
    # change"; a script must not read exit 0 for an answer never produced.
    result = runner.invoke(app, ["diff", "kimi-k2"])
    assert result.exit_code == 1
    assert "无法计算 arch-delta" in _flat(result.output)
    assert "None" not in _flat(result.output)
    assert "Traceback" not in result.output


def test_diff_with_prior_still_exits_0(monkeypatch):
    monkeypatch.setattr("dropbrief.cli.Fetcher", _StubFetcher)
    result = runner.invoke(app, ["diff", "qwen3.8-27b"])
    assert result.exit_code == 0, result.output
    assert "完全一致" in _flat(result.output)


def test_brief_offline_labels_the_snapshot(tmp_path, monkeypatch):
    # An air-gapped brief must not claim a live or cached fetch.
    monkeypatch.setattr(snap, "DEFAULT_SNAPSHOT_DIR", tmp_path / "no-user-snapshots")
    result = runner.invoke(
        app, ["brief", "--offline", "qwen3.8-27b", "--out", str(tmp_path / "md")]
    )
    assert result.exit_code == 0, result.output
    assert "离线快照" in _flat(result.output)
    assert "实时抓取" not in _flat(result.output)
    assert "命中 15min 缓存" not in _flat(result.output)


@pytest.mark.parametrize("failure", ["connect_error", "timeout", "503", "429", "403"])
def test_status_degraded_probe_is_clean_error(tmp_path, monkeypatch, failure):
    def handler(request: httpx.Request) -> httpx.Response:
        if failure == "connect_error":
            raise httpx.ConnectError("simulated outage", request=request)
        if failure == "timeout":
            raise httpx.ConnectTimeout("simulated connect timeout", request=request)
        return httpx.Response(int(failure), text="upstream failure")

    client = httpx.Client(transport=httpx.MockTransport(handler), headers={"User-Agent": "test"})
    cache = Cache(tmp_path / "cache")
    fetcher = Fetcher(client=client, cache=cache)
    monkeypatch.setattr("dropbrief.cli.Fetcher", lambda: fetcher)

    result = runner.invoke(app, ["status", "qwen3.8-27b"])
    out = _flat(result.output)
    assert result.exit_code == 1
    assert "error:" in out
    assert "在线抓取失败" in out
    assert "Traceback" not in out
    assert "not found / pulled" not in out
    assert "✗ 503" not in out and "✗ 429" not in out and "✗ down" not in out
    assert cache.get("live:Qwen/Qwen3.8-27B") is None


def test_brief_probe_failure_keeps_snapshot_and_avoids_hold_verdict(tmp_path, monkeypatch):
    monkeypatch.setattr(snap, "DEFAULT_SNAPSHOT_DIR", tmp_path / "snapshots")
    snap_dir = tmp_path / "snapshots" / "qwen3.8-27b"
    snap_dir.mkdir(parents=True)
    existing = snap_dir / "brief.json"
    existing.write_text("previous valid snapshot", encoding="utf-8")
    before = existing.read_bytes()
    monkeypatch.setattr("dropbrief.cli.Fetcher", _FailingFetcher)

    result = runner.invoke(
        app,
        ["brief", "qwen3.8-27b", "--save-snapshot", "--out", str(tmp_path / "md")],
    )
    out = _flat(result.output)
    assert result.exit_code == 1
    assert "在线抓取失败" in out
    assert "发布可能仍在进行中" not in out
    assert "Traceback" not in out
    assert existing.read_bytes() == before


class _UnexpectedErrorFetcher:
    """Stand-in that raises a programming error, not a fetch failure."""

    def fetch_live_status(self, record):
        raise RuntimeError("unexpected bug")

    def fetch_config(self, record, config_path=None):
        raise RuntimeError("unexpected bug")


def test_unknown_model_error_has_no_stray_quotes():
    result = runner.invoke(app, ["status", "not-a-model"])
    assert result.exit_code == 2
    out = _flat(result.output)
    assert "error: unknown model" in out
    assert 'error: "' not in out


def test_diff_fetch_failure_is_clean_error(monkeypatch):
    class _ConnectErrorFetcher:
        def fetch_config(self, record, config_path=None):
            raise httpx.ConnectError("simulated outage")

    monkeypatch.setattr("dropbrief.cli.Fetcher", _ConnectErrorFetcher)
    result = runner.invoke(app, ["diff", "qwen3.8-27b"])
    out = _flat(result.output)
    assert result.exit_code == 1
    assert "抓取 config.json 失败" in out
    assert "Traceback" not in out


def test_diff_unexpected_error_is_not_swallowed(monkeypatch):
    monkeypatch.setattr("dropbrief.cli.Fetcher", _UnexpectedErrorFetcher)
    result = runner.invoke(app, ["diff", "qwen3.8-27b"])
    assert isinstance(result.exception, RuntimeError)


def test_brief_unexpected_error_is_not_swallowed(monkeypatch):
    monkeypatch.setattr("dropbrief.cli.Fetcher", _UnexpectedErrorFetcher)
    result = runner.invoke(app, ["brief", "qwen3.8-27b"])
    assert isinstance(result.exception, RuntimeError)
