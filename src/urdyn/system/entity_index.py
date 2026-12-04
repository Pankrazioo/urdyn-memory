"""Derived per-Brain entity index for the Motherboard gate.

For each memory revision it stores which profile entities the record is
about and which it names, keyed by profile identity and revision. Canonical
records are immutable per memory id, so an entry stays valid until the
profile changes. The index never grants access and is rebuildable: a missing
or unwritable file only costs recomputation.
"""
import json
from pathlib import Path
import sqlite3

RECIPE = 'urdyn-entity-index-v1'
_MEMORY = {}
_MEMORY_LIMIT = 200000


class EntityIndex:
    def __init__(self, root, brain_id):
        self.path = None
        if root is not None and brain_id:
            self.path = Path(root)/'motherboard-entity-index'/f'{brain_id}.sqlite'
        self.state = 'memory_only'
        if self.path is not None:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self._db() as db:
                    db.execute('CREATE TABLE IF NOT EXISTS entries (key TEXT NOT NULL, memory_id TEXT NOT NULL,'
                               ' value TEXT NOT NULL, PRIMARY KEY (key, memory_id))')
                self.state = 'persistent'
            except (OSError, sqlite3.Error):
                self.path = None

    def _db(self):
        db = sqlite3.connect(self.path, timeout=2)
        db.execute('PRAGMA journal_mode=WAL')
        return db

    def lookup(self, key, memory_ids):
        key = f'{RECIPE}:{key}'
        found = {mid: _MEMORY[(key, mid)] for mid in memory_ids if (key, mid) in _MEMORY}
        missing = [mid for mid in memory_ids if mid not in found]
        if missing and self.path is not None:
            try:
                with self._db() as db:
                    for start in range(0, len(missing), 500):
                        chunk = missing[start:start + 500]
                        rows = db.execute(f'SELECT memory_id,value FROM entries WHERE key=? AND memory_id IN '
                                          f'({",".join("?" * len(chunk))})', (key, *chunk)).fetchall()
                        for mid, value in rows:
                            found[mid] = _MEMORY[(key, mid)] = _decode(value)
            except sqlite3.Error:
                self.state = 'degraded'
        return found

    def store(self, key, entries):
        key = f'{RECIPE}:{key}'
        if len(_MEMORY) + len(entries) > _MEMORY_LIMIT:
            _MEMORY.clear()
        for mid, value in entries.items():
            _MEMORY[(key, mid)] = value
        if self.path is not None and entries:
            try:
                with self._db() as db:
                    db.executemany('INSERT OR REPLACE INTO entries VALUES (?,?,?)',
                                   [(key, mid, _encode(value)) for mid, value in entries.items()])
                    db.execute('DELETE FROM entries WHERE key!=?', (key,))  # stale profile revisions
            except sqlite3.Error:
                self.state = 'degraded'


def _encode(value):
    about_confirmed, about_any, named, unknown = value
    return json.dumps([sorted(about_confirmed), sorted(about_any), sorted(named), unknown])


def _decode(text):
    about_confirmed, about_any, named, unknown = json.loads(text)
    return set(about_confirmed), set(about_any), set(named), unknown
