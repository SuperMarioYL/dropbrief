"""Tests for the wheel packaging of shipped offline snapshots (m5).

The v0.1.0 wheel shipped docs/model-families.yaml but NOT snapshots/, so
`uvx dropbrief brief --offline qwen3.8-27b` failed on a clean install.
These tests pin both halves of the fix: the hatch force-include that puts
snapshots/ into the wheel, and the loader lookup that finds them there.
"""

from __future__ import annotations

import json
import os
import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

import dropbrief.snapshot as snap
from dropbrief import DropBrief
from dropbrief.cli import app

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_wheel_force_includes_snapshots():
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    force_include = data["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    assert force_include.get("snapshots") == "dropbrief/data/snapshots"


def test_load_snapshot_prefers_packaged_data_dir(tmp_path, monkeypatch):
    # A marker brief placed where the wheel ships snapshots must win over the
    # source checkout's copy, proving the packaged dir is searched first.
    shipped = Path(snap.SHIPPED_SNAPSHOT_DIR) / "qwen3.8-27b" / "brief.json"
    brief = DropBrief.model_validate_json(shipped.read_text(encoding="utf-8"))
    marker = brief.model_copy(update={"model_id": "PACKAGED/marker"})

    packaged = tmp_path / "pkg" / "snapshots"
    alias_dir = packaged / "qwen3.8-27b"
    alias_dir.mkdir(parents=True)
    (alias_dir / "brief.json").write_text(marker.model_dump_json(indent=2), encoding="utf-8")

    monkeypatch.setattr(snap, "DEFAULT_SNAPSHOT_DIR", tmp_path / "no-user-snapshots")
    monkeypatch.setattr(snap, "PACKAGED_SNAPSHOT_DIR", packaged)

    loaded = snap.load_snapshot("qwen3.8-27b")
    assert loaded.model_id == "PACKAGED/marker"


def test_load_snapshot_still_falls_back_to_repo_checkout(tmp_path, monkeypatch):
    # With no packaged snapshot present, the repo checkout copy still serves.
    monkeypatch.setattr(snap, "DEFAULT_SNAPSHOT_DIR", tmp_path / "no-user-snapshots")
    monkeypatch.setattr(snap, "PACKAGED_SNAPSHOT_DIR", tmp_path / "no-packaged")

    loaded = snap.load_snapshot("qwen3.8-27b")
    assert loaded.model_id == "Qwen/Qwen3.8-27B"
    assert loaded.arch_delta.is_identical_arch is True


def test_load_snapshot_rejects_schema_incomplete_snapshot_with_clean_error(tmp_path, monkeypatch):
    # A snapshot that exists but does not validate (truncated copy, wrong
    # schema) fails with a one-line error naming the file — never a raw
    # pydantic traceback (m10).
    alias_dir = tmp_path / "qwen3.8-27b"
    alias_dir.mkdir(parents=True)
    (alias_dir / "brief.json").write_text(
        '{"model_id": "Qwen/Qwen3.8-27B", "family": "qwen3"}', encoding="utf-8"
    )
    monkeypatch.setattr(snap, "DEFAULT_SNAPSHOT_DIR", tmp_path)
    monkeypatch.setattr(snap, "PACKAGED_SNAPSHOT_DIR", tmp_path / "no-packaged")
    monkeypatch.setattr(snap, "SHIPPED_SNAPSHOT_DIR", tmp_path / "no-shipped")

    with pytest.raises(ValueError, match=r"corrupt offline snapshot") as exc_info:
        snap.load_snapshot("qwen3.8-27b")
    assert str(alias_dir / "brief.json") in str(exc_info.value)


def test_load_snapshot_rejects_invalid_json_snapshot_with_clean_error(tmp_path, monkeypatch):
    alias_dir = tmp_path / "qwen3.8-27b"
    alias_dir.mkdir(parents=True)
    (alias_dir / "brief.json").write_text("{model_id: oops\n", encoding="utf-8")
    monkeypatch.setattr(snap, "DEFAULT_SNAPSHOT_DIR", tmp_path)
    monkeypatch.setattr(snap, "PACKAGED_SNAPSHOT_DIR", tmp_path / "no-packaged")
    monkeypatch.setattr(snap, "SHIPPED_SNAPSHOT_DIR", tmp_path / "no-shipped")

    with pytest.raises(ValueError, match=r"corrupt offline snapshot"):
        snap.load_snapshot("qwen3.8-27b")


def _shipped_json() -> str:
    return (Path(snap.SHIPPED_SNAPSHOT_DIR) / "qwen3.8-27b" / "brief.json").read_text(
        encoding="utf-8"
    )


def _point_at_tmp(monkeypatch, tmp_path):
    monkeypatch.setattr(snap, "DEFAULT_SNAPSHOT_DIR", tmp_path)
    monkeypatch.setattr(snap, "PACKAGED_SNAPSHOT_DIR", tmp_path / "no-packaged")
    monkeypatch.setattr(snap, "SHIPPED_SNAPSHOT_DIR", tmp_path / "no-shipped")


def test_save_snapshot_partial_write_leaves_previous_file_intact(tmp_path, monkeypatch):
    # A full-disk partial write must not truncate the last valid snapshot.
    alias_dir = tmp_path / "qwen3.8-27b"
    alias_dir.mkdir(parents=True)
    target = alias_dir / "brief.json"
    target.write_text(_shipped_json(), encoding="utf-8")
    before = target.read_bytes()
    brief = DropBrief.model_validate_json(before.decode("utf-8"))

    def failing_write_text(self, data, *args, **kwargs):
        with open(self, "w", encoding=kwargs.get("encoding", "utf-8")) as fh:
            fh.write(data[: len(data) // 2])
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "write_text", failing_write_text)
    with pytest.raises(OSError):
        snap.save_snapshot(brief, "qwen3.8-27b", snapshot_dir=tmp_path)
    monkeypatch.undo()

    assert target.read_bytes() == before
    assert [p.name for p in alias_dir.iterdir()] == ["brief.json"]
    loaded = snap.load_snapshot("qwen3.8-27b", snapshot_dir=tmp_path)
    assert loaded.model_id == "Qwen/Qwen3.8-27B"


def test_load_snapshot_directory_candidate_is_clean_corrupt_error(tmp_path, monkeypatch):
    alias_dir = tmp_path / "qwen3.8-27b"
    (alias_dir / "brief.json").mkdir(parents=True)
    _point_at_tmp(monkeypatch, tmp_path)

    with pytest.raises(ValueError, match=r"corrupt offline snapshot") as exc_info:
        snap.load_snapshot("qwen3.8-27b")
    assert str(alias_dir / "brief.json") in str(exc_info.value)


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file permissions")
def test_load_snapshot_unreadable_file_is_clean_corrupt_error(tmp_path, monkeypatch):
    alias_dir = tmp_path / "qwen3.8-27b"
    alias_dir.mkdir(parents=True)
    target = alias_dir / "brief.json"
    target.write_text(_shipped_json(), encoding="utf-8")
    target.chmod(0)
    _point_at_tmp(monkeypatch, tmp_path)
    try:
        with pytest.raises(ValueError, match=r"corrupt offline snapshot") as exc_info:
            snap.load_snapshot("qwen3.8-27b")
        assert str(target) in str(exc_info.value)
    finally:
        target.chmod(0o644)


def test_brief_offline_unreadable_snapshot_is_clean_error(tmp_path, monkeypatch):
    alias_dir = tmp_path / "qwen3.8-27b"
    (alias_dir / "brief.json").mkdir(parents=True)
    _point_at_tmp(monkeypatch, tmp_path)

    result = CliRunner().invoke(
        app, ["brief", "--offline", "qwen3.8-27b", "--out", str(tmp_path / "md")]
    )
    assert result.exit_code == 1
    assert "error:" in result.output
    assert "corrupt offline snapshot" in result.output
    assert "Traceback" not in result.output
    assert "IsADirectoryError" not in result.output


@pytest.mark.parametrize("mutation", ["verdict", "change"])
def test_load_snapshot_rejects_out_of_set_enum_values(tmp_path, monkeypatch, mutation):
    payload = json.loads(_shipped_json())
    if mutation == "verdict":
        payload["worth_switch"]["verdict"] = "review"
    else:
        payload["arch_delta"]["is_identical_arch"] = False
        payload["arch_delta"]["changed_fields"] = [
            {"field": "hidden_size", "old": 2048, "new": 4096, "change": "modified"}
        ]
    alias_dir = tmp_path / "qwen3.8-27b"
    alias_dir.mkdir(parents=True)
    target = alias_dir / "brief.json"
    target.write_text(json.dumps(payload), encoding="utf-8")
    _point_at_tmp(monkeypatch, tmp_path)

    with pytest.raises(ValueError, match=r"corrupt offline snapshot") as exc_info:
        snap.load_snapshot("qwen3.8-27b")
    assert str(target) in str(exc_info.value)


def test_brief_offline_out_of_set_verdict_is_clean_error(tmp_path, monkeypatch):
    payload = json.loads(_shipped_json())
    payload["worth_switch"]["verdict"] = "review"
    alias_dir = tmp_path / "qwen3.8-27b"
    alias_dir.mkdir(parents=True)
    (alias_dir / "brief.json").write_text(json.dumps(payload), encoding="utf-8")
    _point_at_tmp(monkeypatch, tmp_path)
    out = tmp_path / "md"

    result = CliRunner().invoke(app, ["brief", "--offline", "qwen3.8-27b", "--out", str(out)])
    assert result.exit_code == 1
    assert "error:" in result.output
    assert "corrupt offline snapshot" in result.output
    assert "Traceback" not in result.output
    assert "KeyError" not in result.output
    assert not out.exists() or not list(out.glob("*.md"))
