"""fetch — the m1 fetch + 15-min cache falsifier.

This module IS the killer-falsifier from analysis_report §6: "build a 30-line
scraper; if it answers live/arch/quant/worth-switching for the next drop, the
moat is gone and only the arch-delta + worth-switching intelligence remains."

It deliberately stays small and transparent. The residual value lives in
:mod:`dropbrief.archdiff` and :mod:`dropbrief.briefing`, not here.

Design notes
------------
* An ``httpx.Client`` is injected (or constructed lazily) so the test suite can
  drive the falsifier with an ``httpx.MockTransport`` — no real network, no
  flakiness, no need for recorded cassettes.
* The 15-minute JSON cache (plan m1) lives on disk under
  ``~/.dropbrief/cache/`` so a repeat ``dropbrief status`` within the window is
  a sub-second cache hit — the whole point of "one cached command".
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

import httpx
from pydantic import ValidationError

from . import CACHE_TTL_SECONDS, __version__
from . import LiveStatus, QuantArtifact, RepoStatus
from .registry import ModelRecord

HUGGINGFACE_API = "https://huggingface.co/api/models/{repo}"
HUGGINGFACE_CONFIG = "https://huggingface.co/{repo}/resolve/main/{path}"
MODELSCOPE_API = "https://www.modelscope.cn/api/v1/models/{repo}"
# A short, honest User-Agent. HF/ModelScope both 403 a bare httpx UA.
# Derived from __version__ so the UA tracks the lockstep version.
USER_AGENT = f"dropbrief/{__version__} (+https://github.com/SuperMarioYL/dropbrief)"

DEFAULT_CACHE_DIR = Path(os.environ.get("DROPBRIEF_CACHE_DIR", Path.home() / ".dropbrief" / "cache"))


class ProbeError(RuntimeError):
    """A probe got a non-definitive answer (transport error or retryable HTTP status).

    A transient upstream failure must not be cached as "not live" or turned
    into a hold/quant-unavailable verdict; the caller surfaces this as a clean
    fetch error instead.
    """


class _ProbeOutcome(NamedTuple):
    """One probe's status plus whether the upstream gave a definitive answer.

    A malformed HTTP 200 body is reported as a diagnostic non-live row (m25),
    but it is not definitive: it must not be cached for 15 minutes as if the
    repo had been checked (m19).
    """

    status: RepoStatus
    definitive: bool


def _is_valid_config(data: dict) -> bool:
    """A usable release config.json is an object with a non-empty string model_type.

    Empty or error-shaped payloads (``{}``, ``{"error": "Not Found"}``) used to
    pass the ``isinstance(dict)`` check and fabricate an identical-architecture
    verdict from zero compared fields.
    """
    model_type = data.get("model_type")
    return isinstance(model_type, str) and bool(model_type.strip())


class Cache:
    """A tiny on-disk JSON cache with a TTL — the 15-min falsifier cache."""

    def __init__(self, cache_dir: Path | str = DEFAULT_CACHE_DIR, ttl_seconds: int = CACHE_TTL_SECONDS) -> None:
        self.dir = Path(cache_dir)
        self.ttl = timedelta(seconds=ttl_seconds)

    def _path(self, key: str) -> Path:
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return self.dir / f"{digest}.json"

    def get(self, key: str) -> dict | None:
        path = self._path(key)
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # ValueError covers both malformed JSON and undecodable (non-UTF-8)
            # bytes; either way the entry is a miss.
            return None
        # The envelope is the cache's own private format. Anything else (a torn
        # write, a hand edit, another tool) is a miss, not an error the operator
        # can act on, so it must not reach the CLI as a traceback.
        if not isinstance(payload, dict):
            return None
        ts = payload.get("fetched_at")
        if not isinstance(ts, str) or not ts:
            return None
        try:
            fetched = datetime.fromisoformat(ts)
        except ValueError:
            return None
        if fetched.tzinfo is None:
            fetched = fetched.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - fetched > self.ttl:
            return None
        return payload.get("data")

    def set(self, key: str, data: dict, fetched_at: datetime | None = None) -> None:
        ts = (fetched_at or datetime.now(timezone.utc)).isoformat()
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._path(key).write_text(
                json.dumps({"fetched_at": ts, "data": data}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            # Best-effort: a read-only home or a locked-down container must not
            # turn a fetch that already succeeded into a failure. The next run
            # simply refetches.
            pass

    def clear(self) -> None:
        for p in self.dir.glob("*.json"):
            try:
                p.unlink()
            except OSError:
                pass


class Fetcher:
    """Fetches live status + quant inventory + config.json for a drop."""

    def __init__(
        self,
        client: httpx.Client | None = None,
        cache: Cache | None = None,
        timeout: float = 10.0,
    ) -> None:
        self._client = client
        self._cache = cache or Cache()
        self._timeout = timeout

    @property
    def client(self) -> httpx.Client:
        # Lazily build a real client only when one was not injected (i.e. in
        # production; tests always inject one with a MockTransport).
        if self._client is None:
            self._client = httpx.Client(
                headers={"User-Agent": USER_AGENT},
                follow_redirects=True,
                timeout=self._timeout,
            )
        return self._client

    # -- public API ---------------------------------------------------------

    def fetch_live_status(self, record: ModelRecord) -> LiveStatus:
        """Probe HF + ModelScope for the drop + its registered quant repos.

        Result is the cached LiveStatus; ``cache_hit`` is True when served
        from the 15-min cache without any network call.
        """
        cache_key = f"live:{record.model_id}"
        cached = self._cache.get(cache_key)
        if isinstance(cached, dict):
            try:
                return LiveStatus.model_validate(cached).model_copy(update={"cache_hit": True})
            except ValidationError:
                # Poisoned or schema-drifted entry (torn write, upgrade
                # residue): the cache is best-effort, so discard it and
                # refetch rather than crash.
                pass

        repo_probes = [
            self._probe_hf(record.hf_repo),
            self._probe_modelscope(record.modelscope_id),
        ]
        quants, quant_definitive = self._probe_quant_inventory(record)
        status = LiveStatus(
            model_id=record.model_id,
            repos=[probe.status for probe in repo_probes],
            quant_inventory=quants,
        )
        if all(probe.definitive for probe in repo_probes) and quant_definitive:
            self._cache.set(cache_key, status.model_dump(mode="json"))
        return status

    def fetch_quant_inventory(self, record: ModelRecord) -> list[QuantArtifact]:
        """Public wrapper used by the CLI's quant-only view."""
        return self._fetch_quant_inventory(record)

    def fetch_config(self, record: ModelRecord, config_path: str | None = None) -> dict:
        """Fetch the release ``config.json`` from HuggingFace for arch-diff.

        Cached per (model_id, path) under the same 15-min cache. The path
        defaults to the registry-declared ``record.config_path`` (the single
        source of truth); the explicit argument stays an override.
        """
        path = config_path or record.config_path
        cache_key = f"config:{record.model_id}:{path}"
        cached = self._cache.get(cache_key)
        if isinstance(cached, dict) and _is_valid_config(cached):
            return cached
        # A non-dict or error-shaped entry is treated as a miss: feeding a
        # poisoned payload into the arch-diff would fabricate a verdict.
        url = HUGGINGFACE_CONFIG.format(repo=record.hf_repo, path=path)
        data = self._get_json_or_raise(url)
        if not _is_valid_config(data):
            raise ValueError(f"invalid config payload at {url}: missing non-empty string model_type")
        self._cache.set(cache_key, data)
        return data

    # -- internals ----------------------------------------------------------

    def _fetch_quant_inventory(self, record: ModelRecord) -> list[QuantArtifact]:
        return self._probe_quant_inventory(record)[0]

    def _probe_quant_inventory(self, record: ModelRecord) -> tuple[list[QuantArtifact], bool]:
        out: list[QuantArtifact] = []
        definitive = True
        for spec in record.quants:
            if spec.surface == "modelscope":
                probe = self._probe_modelscope(spec.repo)
            else:
                probe = self._probe_hf(spec.repo)
            definitive = definitive and probe.definitive
            out.append(
                QuantArtifact(
                    kind=spec.kind,
                    repo=spec.repo,
                    surface=spec.surface,
                    files=[],
                    live=probe.status.live,
                )
            )
        return out, definitive

    def _probe_hf(self, repo: str) -> _ProbeOutcome:
        url = HUGGINGFACE_API.format(repo=repo)
        try:
            resp = self.client.get(url)
        except httpx.HTTPError as exc:
            raise ProbeError(str(exc) or type(exc).__name__) from exc
        if resp.status_code in (404, 410):
            return _ProbeOutcome(
                RepoStatus(
                    surface="huggingface",
                    repo=repo,
                    http_status=resp.status_code,
                    live=False,
                    note="not found / pulled",
                ),
                True,
            )
        if resp.status_code != 200:
            # Retryable / non-definitive status (403, 408, 429, 5xx, ...): a
            # transient failure, never a cached "not live" answer.
            raise ProbeError(f"huggingface {repo}: HTTP {resp.status_code}")
        try:
            body = resp.json()
        except ValueError:
            return _ProbeOutcome(
                RepoStatus(
                    surface="huggingface",
                    repo=repo,
                    http_status=200,
                    live=False,
                    note="invalid JSON response",
                ),
                False,
            )
        if not isinstance(body, dict):
            return _ProbeOutcome(
                RepoStatus(
                    surface="huggingface",
                    repo=repo,
                    http_status=200,
                    live=False,
                    note=f"unexpected response shape: {type(body).__name__}",
                ),
                False,
            )
        if "siblings" in body and not isinstance(body["siblings"], list):
            return _ProbeOutcome(
                RepoStatus(
                    surface="huggingface",
                    repo=repo,
                    http_status=200,
                    live=False,
                    note="unexpected response shape: siblings is not a list",
                ),
                False,
            )
        siblings = body.get("siblings") or []
        files = [s.get("rfilename") for s in siblings if isinstance(s, dict) and s.get("rfilename")]
        return _ProbeOutcome(
            RepoStatus(
                surface="huggingface",
                repo=repo,
                http_status=200,
                live=True,
                file_count=len(files),
                note=f"{len(files)} files" if files else "live, no file list",
            ),
            True,
        )

    def _probe_modelscope(self, repo: str) -> _ProbeOutcome:
        url = MODELSCOPE_API.format(repo=repo)
        try:
            resp = self.client.get(url)
        except httpx.HTTPError as exc:
            raise ProbeError(str(exc) or type(exc).__name__) from exc
        if resp.status_code in (404, 410):
            return _ProbeOutcome(
                RepoStatus(
                    surface="modelscope",
                    repo=repo,
                    http_status=resp.status_code,
                    live=False,
                    note="not found / pulled",
                ),
                True,
            )
        if resp.status_code != 200:
            raise ProbeError(f"modelscope {repo}: HTTP {resp.status_code}")
        try:
            body = resp.json()
        except ValueError:
            return _ProbeOutcome(
                RepoStatus(
                    surface="modelscope",
                    repo=repo,
                    http_status=200,
                    live=False,
                    note="invalid JSON response",
                ),
                False,
            )
        if not isinstance(body, dict):
            return _ProbeOutcome(
                RepoStatus(
                    surface="modelscope",
                    repo=repo,
                    http_status=200,
                    live=False,
                    note=f"unexpected response shape: {type(body).__name__}",
                ),
                False,
            )
        # ModelScope wraps payload in {"Data": {"Files": [{"Name": ...}]}}
        data = body.get("Data")
        if not isinstance(data, dict):
            return _ProbeOutcome(
                RepoStatus(
                    surface="modelscope",
                    repo=repo,
                    http_status=200,
                    live=False,
                    note="unexpected response shape: Data is not an object",
                ),
                False,
            )
        if "Files" in data and not isinstance(data["Files"], list):
            return _ProbeOutcome(
                RepoStatus(
                    surface="modelscope",
                    repo=repo,
                    http_status=200,
                    live=False,
                    note="unexpected response shape: Files is not a list",
                ),
                False,
            )
        raw_files = data.get("Files") or []
        files = [f.get("Name") for f in raw_files if isinstance(f, dict) and f.get("Name")]
        return _ProbeOutcome(
            RepoStatus(
                surface="modelscope",
                repo=repo,
                http_status=200,
                live=True,
                file_count=len(files),
                note=f"{len(files)} files" if files else "live, no file list",
            ),
            True,
        )

    def _get_json_or_raise(self, url: str) -> dict:
        resp = self.client.get(url)
        resp.raise_for_status()
        try:
            data = resp.json()
        except ValueError as exc:
            raise ValueError(f"invalid JSON at {url}: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError(f"unexpected JSON shape at {url}: {type(data).__name__}")
        return data


__all__ = ["Cache", "Fetcher", "DEFAULT_CACHE_DIR"]
