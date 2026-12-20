# Changelog

## [0.5.0] - 2026-12-21

### Fixed

- Empty or error-shaped `config.json` dicts no longer fabricate an
  identical-architecture verdict: `fetch_config` accepts a config dict only
  when it has a non-empty string `model_type`, and zero compared fields are
  treated as indeterminate instead of identical (`src/dropbrief/fetch.py`,
  `src/dropbrief/archdiff.py`, `src/dropbrief/briefing.py`).
- Transient upstream probe failures (transport errors, HTTP 403/408/429/5xx)
  are no longer cached as "not live" and no longer drive a hold verdict or
  overwrite a valid offline snapshot; they surface as a clean fetch error
  (`src/dropbrief/fetch.py`, `src/dropbrief/cli.py`). `diff` and `brief` only
  translate those fetch failures into the clean error line instead of
  swallowing unrelated programming errors (`src/dropbrief/cli.py`).
- Snapshot and briefing writes are atomic: a partial write leaves the
  previous valid file intact instead of truncating it
  (`src/dropbrief/snapshot.py`, `src/dropbrief/briefing.py`).
- A cache file containing invalid UTF-8 is treated as a miss instead of
  raising `UnicodeDecodeError` (`src/dropbrief/fetch.py`).
- Reordering a list-valued config field is no longer reported as an
  architecture change (`src/dropbrief/archdiff.py`).
- An unreadable offline snapshot (directory or permission error) and an
  out-of-set verdict/change value in a schema-valid snapshot now produce the
  documented one-line corrupt-snapshot error instead of a traceback
  (`src/dropbrief/snapshot.py`, `src/dropbrief/__init__.py`).
- HuggingFace API 200 bodies with the wrong JSON shape return a diagnostic
  `RepoStatus` instead of crashing `status`, and non-JSON 200s are no longer
  reported live (`src/dropbrief/fetch.py`).

### Changed

- Version lockstep to 0.5.0 across `VERSION`, `pyproject.toml`,
  `__version__`, `web/site.json` `meta.content_version`, and the demo record.

## [0.4.0] - 2026-11-18

### Fixed

- The cache envelope is now untrusted as a whole, not just its `data` field:
  a cache file that is valid JSON but not an envelope object, or whose
  `fetched_at` is not a string, is a miss instead of a raw traceback out of
  `dropbrief status`/`diff`/`brief` (`src/dropbrief/fetch.py`).
- A failed cache write no longer aborts a fetch that already succeeded. A
  read-only `$HOME` or a locked-down container now runs uncached instead of
  raising `PermissionError`/`FileExistsError` mid-command
  (`src/dropbrief/fetch.py`).
- `dropbrief diff` on a drop with no registered prior version exits 1 (the
  same contract as `brief` for the identical condition) instead of exit 0
  with no delta computed, and the note no longer prints a bare `None`
  (`src/dropbrief/cli.py`).

### Changed

- An offline briefing names its provenance: `dropbrief brief --offline`
  renders `数据来源 离线快照（无网络出站）` instead of claiming a live or
  cached fetch. Online briefings keep their existing wording, and the
  snapshot JSON format is unchanged (`src/dropbrief/briefing.py`,
  `src/dropbrief/cli.py`).
- Version lockstep to 0.4.0 across `VERSION`, `pyproject.toml`, `__version__`,
  and `web/site.json` `meta.content_version`.

## [0.3.0] - 2026-10-16

### Fixed

- The 15-min cache is no longer trusted blindly: a poisoned or schema-drifted
  cache entry now degrades to a refetch instead of crashing `dropbrief status`
  with a raw pydantic traceback, and a non-dict config-cache payload no longer
  feeds `dropbrief diff` a fabricated identical-architecture verdict
  (`src/dropbrief/fetch.py`).
- `dropbrief brief --offline` reports a corrupted or mangled snapshot
  (truncated transfer is the normal air-gap failure) as a one-line error
  naming the file, instead of a raw pydantic traceback
  (`src/dropbrief/snapshot.py`).

### Added

- `dropbrief brief --save-snapshot` writes the DropBrief JSON the offline mode
  reads, closing the documented connected-to-air-gap handoff: previously no
  CLI command could produce a snapshot, even though the loader's not-found
  message told operators to run `brief` on a connected box first.

### Changed

- Version lockstep to 0.3.0 across `VERSION`, `pyproject.toml`, `__version__`
  (which drives `--version` and the fetch `User-Agent`), and
  `web/site.json` `meta.content_version`.

## [0.2.0] - 2026-09-11

### Fixed

- `dropbrief brief <unknown-model>` no longer crashes with a raw `KeyError`
  traceback and exit 1; it now prints the same clean one-line error as
  `status`/`diff` and exits 2 (`src/dropbrief/cli.py`).
- The shipped offline snapshot now lands in the wheel: `snapshots/` is
  force-included as `dropbrief/data/snapshots` and the loader searches it, so
  the quickstart `uvx dropbrief brief --offline qwen3.8-27b` works on a clean
  install (`pyproject.toml`, `src/dropbrief/snapshot.py`).
- `fetch_config` honors the registry-declared `config_path` instead of always
  fetching `config.json`, so a drop with a non-default release config is no
  longer silently diffed against the wrong file (`src/dropbrief/fetch.py`).

### Added

- The roadmapped m2 reddit corroboration: when the arch-delta is identical,
  `dropbrief diff` and the briefing auto-cite the matching
  `/r/LocalLLaMA/comments/1voblcs` operator finding from the registry's new
  `corroboration` field (`docs/model-families.yaml`, `src/dropbrief/archdiff.py`).
- A `--version` flag on the CLI, and `web/site.json` `meta.content_version`.

### Changed

- Version lockstep to 0.2.0 across `VERSION`, `pyproject.toml`,
  `__version__`, and the fetch `User-Agent` (now derived from `__version__`).

## [0.1.0] - 2026-08-15

- Initial release: `dropbrief status` (live + quant inventory with a 15-minute
  cache), `dropbrief diff` (config.json arch-delta versus the prior drop),
  `dropbrief brief` (one-screen decision briefing) with `--offline` air-gap
  snapshot support, and the Qwen / GLM / DeepSeek / Kimi model-family registry.

[0.5.0]: https://github.com/SuperMarioYL/dropbrief/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/SuperMarioYL/dropbrief/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/SuperMarioYL/dropbrief/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/SuperMarioYL/dropbrief/compare/v0.1.0...v0.2.0
