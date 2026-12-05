"""Backups record the engine that wrote them; older archives of format 1 still restore."""
import json
import zipfile
from pathlib import Path

import pytest

from urdyn import Urdyn
from urdyn.backup import ENGINE_VERSION, READABLE_ENGINE_VERSIONS, BackupError, create_backup, inspect_backup, restore_backup


def _brain(tmp_path: Path) -> Path:
    root = tmp_path / "brain"
    brain = Urdyn.init(root)
    brain.remember("The bread arrives at six.", kind="note")
    return root


def _rewrite_version(archive: Path, version: str, target: Path) -> Path:
    with zipfile.ZipFile(archive) as source, zipfile.ZipFile(target, "x") as out:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == "backup.json":
                metadata = json.loads(data)
                metadata["urdyn_memory"] = version
                data = json.dumps(metadata, sort_keys=True).encode()
            out.writestr(info.filename, data)
    return target


def test_new_backup_records_this_engine_version(tmp_path):
    root = _brain(tmp_path)
    archive = tmp_path / "b.zip"
    create_backup(root, archive)
    assert json.loads(inspect_backup(archive))["urdyn_memory"] == ENGINE_VERSION


def test_engine_version_is_the_package_version():
    import tomllib
    pyproject = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    assert ENGINE_VERSION == pyproject["project"]["version"]
    assert ENGINE_VERSION in READABLE_ENGINE_VERSIONS


def test_archive_written_by_0_4_0_still_restores(tmp_path):
    root = _brain(tmp_path)
    create_backup(root, tmp_path / "b.zip")
    old = _rewrite_version(tmp_path / "b.zip", "0.4.0", tmp_path / "old.zip")
    assert json.loads(inspect_backup(old))["urdyn_memory"] == "0.4.0"
    restore_backup(tmp_path / "restored", old)
    assert [m.content for m in Urdyn.open(tmp_path / "restored").recall("bread")] == ["The bread arrives at six."]


def test_archive_from_an_unknown_engine_is_refused(tmp_path):
    root = _brain(tmp_path)
    create_backup(root, tmp_path / "b.zip")
    future = _rewrite_version(tmp_path / "b.zip", "9.0.0", tmp_path / "future.zip")
    with pytest.raises(BackupError, match="Incompatible Urdyn version"):
        restore_backup(tmp_path / "restored", future)
