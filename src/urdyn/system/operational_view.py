"""Live view of the current operational records of one Brain and binding.

Canonical revisions are immutable and append-only: a record decoded and
validated once stays valid until a later event supersedes it. The view keeps
the current records of one binding and brings them up to date by reading only
the events after its cursor, under the Brain's lifecycle lock, so a call no
longer decodes and validates every record of the Brain again.

It caches canonical data, never permissions: callers authorize every call as
before, and delivered items are still checked against canonical storage. It
starts again from the first event when the Brain's storage files were replaced
or the event at its cursor is no longer the one it read (a restore).
"""
import threading

from urdyn._lifecycle import lifecycle

CONFLICT = 'conflicting current keys require explicit correction'


def _stamp(handle):
    return tuple((s.st_dev, s.st_ino) for s in ((handle.path / '.urdyn').stat(), (handle.path / '.urdyn/memory.db').stat()))


class OperationalView:
    """Current `(memory, record)` pairs of one binding, in event order."""

    PAGE = 256

    def __init__(self):
        self._lock = threading.RLock()
        self._reset(None)

    def _reset(self, stamp):
        self.stamp = stamp
        self.cursor = 0
        self.anchor = None
        self.pairs = {}  # memory_id -> (memory, record), in event order
        self.keys = {}  # (category, key) -> memory_ids
        self.conflicts = set()  # keys held by more than one current record
        self.derived = {}  # memory_id -> {name: value computed once from the pair}
        self.parsed = {}  # navigation payload -> (its sha, decoded hint), rows of the last search

    def current(self, api, handle, binding, *, check_keys=True):
        """The pairs `_current` returns, with the same errors. `check_keys=False`
        lists them even when two share a key (what `records()` always did)."""
        # The lifecycle lock first: writers hold it while they read the view,
        # so taking the view's lock first could deadlock with them.
        with lifecycle(handle.path), self._lock:
            self._refresh(api, handle, binding)
            if check_keys and self.conflicts:
                raise ValueError(CONFLICT)
            return list(self.pairs.values())

    def derive(self, memory_id, name, compute):
        """`compute()` once per current record; the pair it reads never changes."""
        with self._lock:
            values = self.derived.setdefault(memory_id, {})
            if name not in values:
                values[name] = compute()
            return values[name]

    def _anchor_holds(self, handle):
        if self.anchor is None:
            return self.cursor == 0
        rows = handle.memory_refs(after=self.cursor - 1, limit=1)
        return bool(rows) and (rows[0][0], rows[0][1]) == (self.cursor, self.anchor)

    def _refresh(self, api, handle, binding):
        stamp = _stamp(handle)
        if stamp != self.stamp or not self._anchor_holds(handle):
            self._reset(stamp)
        while True:
            page = handle.memory_refs(after=self.cursor, limit=self.PAGE)
            if not page:
                return
            memories = handle.get_memories([row[1] for row in page])
            for sequence, memory_id, _, _, _, supersedes, _ in page:
                memory = memories[memory_id]
                record = api._decode(memory, handle, binding) if memory is not None else None  # may raise: the cursor stays
                if supersedes:
                    self._drop(supersedes)
                if record is not None:
                    self._add(memory, record)
                self.cursor, self.anchor = sequence, memory_id
            if len(page) < self.PAGE:
                return

    def _add(self, memory, record):
        self.pairs[memory.memory_id] = (memory, record)
        key = (record['category'], record['key'])
        holders = self.keys.setdefault(key, set())
        holders.add(memory.memory_id)
        if len(holders) > 1:
            self.conflicts.add(key)

    def _drop(self, memory_id):
        pair = self.pairs.pop(memory_id, None)
        if pair is None:
            return
        key = (pair[1]['category'], pair[1]['key'])
        holders = self.keys.get(key, set())
        holders.discard(memory_id)
        if len(holders) <= 1:
            self.conflicts.discard(key)
        if not holders:
            self.keys.pop(key, None)
        self.derived.pop(memory_id, None)
