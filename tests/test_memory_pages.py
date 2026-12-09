"""Event pages of canonical memories (`memory_refs`) and their "replaced" flag."""
import sqlite3

from urdyn import Urdyn
from urdyn._store import EVENT_KIND_MEMORY_RECORDED

# The single statement `memory_refs` used before it looked the flag up once
# per page: the reference its rows must match.
REFERENCE = ("SELECT e.sequence,m.memory_id,m.kind,m.epistemic_state,m.recorded_at,"
             "m.supersedes,EXISTS(SELECT 1 FROM memories s WHERE s.supersedes=m.memory_id) "
             "FROM events e JOIN memories m ON m.memory_id=e.subject_id "
             "WHERE e.kind=? AND e.sequence>? ORDER BY e.sequence LIMIT ?")


def _brain(tmp_path):
    cx = Urdyn.create(tmp_path / "b", "general")
    kept = cx.remember("Il forno si accende alle 17.", kind="note")
    for hour in ("18", "19"):
        kept = cx.remember(f"Il forno si accende alle {hour}.", kind="note", supersedes=kept.memory_id)
    for n in range(7):
        cx.remember(f"Nota {n} sul turno della sera.", kind="note")
    return cx


def _reference(cx, after, limit):
    db = sqlite3.connect(f"file:{cx.path / '.urdyn' / 'memory.db'}?mode=ro", uri=True)
    try:
        return [tuple(row) for row in db.execute(REFERENCE, (EVENT_KIND_MEMORY_RECORDED, after, limit))]
    finally:
        db.close()


def test_pages_match_the_single_statement_they_replace(tmp_path):
    cx = _brain(tmp_path)
    for after in (0, 1, 2, 5):
        for limit in (1, 3, 64):
            assert [tuple(row) for row in cx.memory_refs(after=after, limit=limit)] == _reference(cx, after, limit)
    flags = [row[6] for row in cx.memory_refs(after=0, limit=64)]
    assert flags[:3] == [1, 1, 0] and set(flags[3:]) == {0}


def test_a_full_read_does_not_scan_the_table_once_per_row(tmp_path):
    cx = _brain(tmp_path)
    statements = []
    original = sqlite3.connect

    def traced(*args, **kwargs):
        connection = original(*args, **kwargs)
        connection.set_trace_callback(statements.append)
        return connection

    import urdyn._store as store
    store.sqlite3.connect, saved = traced, store.sqlite3.connect
    try:
        cx.memory_refs(after=0, limit=64)
    finally:
        store.sqlite3.connect = saved
    assert not any("EXISTS(SELECT 1 FROM memories" in sql for sql in statements)
