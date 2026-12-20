"""snapshot — air-gap offline snapshot read/write.

A 信创/政企 procurement box has no egress, so it cannot browse reddit /
HuggingFace / ModelScope at drop time. The `--offline` path reads a
pre-shipped snapshot directory (a JSON DropBrief written by a connected run,
or a curated public snapshot shipped in-repo under ``snapshots/``) and emits
the identical briefing with zero network calls.

Layout
------
* User snapshots: ``~/.dropbrief/snapshots/<alias>/brief.json``
* Packaged public snapshots: ``dropbrief/data/snapshots/<alias>/brief.json``
  (force-included from ``snapshots/`` at wheel-build time, so an installed
  ``uvx dropbrief brief --offline`` works cold with zero egress).
* Repo public snapshots: ``<repo>/snapshots/<alias>/brief.json`` (a source
  checkout serves the same files before packaging).
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from . import DropBrief

DEFAULT_SNAPSHOT_DIR = Path(os.environ.get("DROPBRIEF_SNAPSHOT_DIR", Path.home() / ".dropbrief" / "snapshots"))
# The wheel force-includes snapshots/ here (pyproject force-include), so this
# is where an installed package (pip/uvx) finds the shipped public snapshots.
PACKAGED_SNAPSHOT_DIR = Path(__file__).resolve().parent / "data" / "snapshots"
# A source checkout (editable install / clone) serves the repo's snapshots/.
SHIPPED_SNAPSHOT_DIR = Path(__file__).resolve().parent.parent.parent / "snapshots"


def _alias_dir(alias: str, base: Path) -> Path:
    safe = alias.lower().replace("/", "_")
    return base / safe


def atomic_write_text(path: Path, text: str) -> None:
    """Write ``text`` atomically, leaving any previous file intact on failure.

    The temp file lives in the target directory so ``os.replace`` stays on the
    same filesystem. Snapshots and briefings travel through air-gap transfers;
    a partial write must never truncate the last valid artifact.
    """
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        tmp.write_text(text, encoding="utf-8")
        with tmp.open("a", encoding="utf-8") as fh:
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def save_snapshot(brief: DropBrief, alias: str, snapshot_dir: Path | str = DEFAULT_SNAPSHOT_DIR) -> Path:
    """Write a DropBrief as a snapshot JSON (the connected run's export)."""
    base = Path(snapshot_dir)
    d = _alias_dir(alias, base)
    d.mkdir(parents=True, exist_ok=True)
    out = d / "brief.json"
    atomic_write_text(out, brief.model_dump_json(indent=2))
    return out


def load_snapshot(alias: str, snapshot_dir: Path | str | None = None) -> DropBrief:
    """Read a snapshot by alias, no network.

    Looks first in ``snapshot_dir`` (default the user dir), then the packaged
    public snapshots (where the wheel ships them), then the repo checkout's
    snapshots/ dir. Raises FileNotFoundError if none exists — a clear "no
    snapshot for this drop" message is the only failure mode an air-gapped
    operator should see.
    """
    search: list[Path] = []
    if snapshot_dir is not None:
        search.append(Path(snapshot_dir))
    search.append(DEFAULT_SNAPSHOT_DIR)
    search.append(PACKAGED_SNAPSHOT_DIR)
    search.append(SHIPPED_SNAPSHOT_DIR)

    for base in search:
        candidate = _alias_dir(alias, base) / "brief.json"
        if candidate.exists():
            try:
                return DropBrief.model_validate_json(candidate.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                # pydantic ValidationError and JSON parse errors both ride
                # ValueError; a directory or permission error is OSError. An
                # air-gapped snapshot commonly arrives mangled (truncated
                # email/IM attachment) or unreadable; a clear one-line message
                # is the only failure mode the operator should ever see.
                raise ValueError(_corrupt_message(alias, candidate, exc)) from exc

    raise FileNotFoundError(
        f"no offline snapshot for '{alias}'. "
        f"Run `dropbrief brief {alias} --save-snapshot` on a connected box first, or ship a "
        f"public snapshot under snapshots/{alias}/brief.json."
    )


def _corrupt_message(alias: str, path: Path, exc: BaseException) -> str:
    lines = str(exc).splitlines()
    cause = (lines[0] if lines else type(exc).__name__)[:160]
    return (
        f"corrupt offline snapshot for '{alias}': {path} ({cause}). "
        f"Re-copy it from a connected box (`dropbrief brief {alias} --save-snapshot`) "
        f"or delete the file."
    )


def available_shipped() -> list[str]:
    """List the aliases that ship with a free public snapshot."""
    aliases: set[str] = set()
    for base in (PACKAGED_SNAPSHOT_DIR, SHIPPED_SNAPSHOT_DIR):
        if base.exists():
            aliases.update(p.parent.name for p in base.glob("*/brief.json"))
    return sorted(aliases)


__all__ = [
    "atomic_write_text",
    "save_snapshot",
    "load_snapshot",
    "available_shipped",
    "DEFAULT_SNAPSHOT_DIR",
    "PACKAGED_SNAPSHOT_DIR",
    "SHIPPED_SNAPSHOT_DIR",
]
