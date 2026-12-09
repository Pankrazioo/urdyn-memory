"""The full integrity scan is reused only while the database file is unchanged.

`PRAGMA quick_check` reads every page; repeating it for every checked call
made each operation slower as a Brain grew. These tests pin the rule that
keeps the guarantee: a passed scan is reused only for the same, settled file,
and any change to the file brings the full scan back.
"""

import os
import sqlite3
import time

import pytest

from urdyn import Urdyn, UrdynStorageCorruptError, UrdynStorageError
from urdyn import _store


def _db(root):
    return root / ".urdyn" / "memory.db"


def _damage_root_page(db_path, table="skills"):
    """Damage a table a memory read never touches: only the full scan sees it."""
    connection = sqlite3.connect(db_path)
    try:
        (rootpage,) = connection.execute("SELECT rootpage FROM sqlite_master WHERE name = ?", (table,)).fetchone()
        (page_size,) = connection.execute("PRAGMA page_size").fetchone()
    finally:
        connection.close()
    with open(db_path, "r+b") as stream:  # same size: only the times change
        stream.seek((rootpage - 1) * page_size)
        stream.write(b"\x07")


@pytest.fixture
def settled(monkeypatch):
    """Treat every file as settled, so a scan can be reused right away."""
    monkeypatch.setattr(_store, "_SETTLED_NS", 0)
    monkeypatch.setattr(_store, "_SETTLED_FINE_NS", 0)
    monkeypatch.setattr(_store, "_scanned", {})


def test_scan_is_reused_for_an_unchanged_settled_file(tmp_path, settled):
    cx = Urdyn.create(tmp_path / "b", "general")
    kept = cx.remember("Il pane arriva alle sei.")
    key = str(_db(cx.path).resolve())
    assert cx.get_memory(kept.memory_id) == kept
    assert _store._scanned[key] == _store._fingerprint(_db(cx.path).resolve())
    assert cx.get_memory(kept.memory_id) == kept  # reused: same answer


def test_a_change_to_the_file_brings_the_full_scan_back(tmp_path, settled):
    cx = Urdyn.create(tmp_path / "b", "general")
    kept = cx.remember("Il pane arriva alle sei.")
    assert cx.get_memory(kept.memory_id) == kept  # scan passed and recorded
    time.sleep(0.05)  # past the coarse clock tick of the recorded times
    _damage_root_page(_db(cx.path))
    with pytest.raises(UrdynStorageError):
        cx.get_memory(kept.memory_id)
    assert str(_db(cx.path).resolve()) not in _store._scanned


def test_only_the_full_scan_sees_that_damage(tmp_path, settled):
    """The boundary the reuse rule relies on: this damage is invisible to a
    memory read, so the tests above prove the scan really ran again."""
    cx = Urdyn.create(tmp_path / "b", "general")
    kept = cx.remember("Il pane arriva alle sei.")
    _damage_root_page(_db(cx.path))
    resolved = _db(cx.path).resolve()
    _store._scanned[str(resolved)] = _store._fingerprint(resolved)  # pretend it was scanned after the damage
    assert cx.get_memory(kept.memory_id) == kept


def test_recent_files_are_always_scanned(tmp_path, monkeypatch):
    monkeypatch.setattr(_store, "_scanned", {})
    monkeypatch.setattr(_store, "_SETTLED_FINE_NS", 60_000_000_000)  # every change counts as recent
    cx = Urdyn.create(tmp_path / "b", "general")
    kept = cx.remember("Il pane arriva alle sei.")
    cx.get_memory(kept.memory_id)
    assert _store._scanned == {}  # changed too recently: never reused


@pytest.mark.parametrize("modified, changed, age_ms, settled", [
    (1_700_000_000_123_456_789, 1_700_000_000_123_456_789, 60, True),    # nanosecond timestamps: 50 ms
    (1_700_000_000_123_456_789, 1_700_000_000_123_456_789, 40, False),
    (1_700_000_000_000_000_000, 1_700_000_000_000_000_000, 60, False),   # whole seconds (FAT): 2 s
    (1_700_000_000_000_000_000, 1_700_000_000_000_000_000, 2_000, True),
    (1_700_000_000_120_000_000, 1_700_000_000_123_456_789, 60, False),   # one coarse time: 2 s
])
def test_the_settle_wait_follows_the_timestamp_granularity(modified, changed, age_ms, settled):
    fingerprint = (1, 2, 4096, modified, changed)
    assert _store._settled(fingerprint, max(modified, changed) + age_ms * 1_000_000) is settled


def test_a_journal_next_to_the_database_disables_reuse(tmp_path, settled):
    cx = Urdyn.create(tmp_path / "b", "general")
    kept = cx.remember("Il pane arriva alle sei.")
    journal = str(_db(cx.path)) + "-journal"
    with open(journal, "wb"):
        pass
    try:
        assert _store._fingerprint(_db(cx.path).resolve()) is None
        cx.get_memory(kept.memory_id)
        assert _store._scanned == {}
    finally:
        os.unlink(journal)


def test_a_replaced_database_is_scanned_again(tmp_path, settled):
    cx = Urdyn.create(tmp_path / "b", "general")
    kept = cx.remember("Il pane arriva alle sei.")
    cx.get_memory(kept.memory_id)
    db = _db(cx.path)
    copy = db.with_name("copy.db")
    copy.write_bytes(db.read_bytes())
    _damage_root_page(copy)
    os.replace(copy, db)  # another inode, same size
    with pytest.raises((UrdynStorageCorruptError, UrdynStorageError)):
        cx.get_memory(kept.memory_id)
