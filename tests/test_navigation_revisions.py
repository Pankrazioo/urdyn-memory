"""Revisions do not use up a project's search bound."""
from test_memory_consolidation import context, operational, put
from test_neural_information import lab  # noqa: F401  (fixture)
from urdyn.system.consolidation import binding_key, index_for, navigation_seal


def _revise(assets, times):
    first = put(assets, 'gate', 'The gate closes at noon.', 'decision')
    put(assets, 'dock', 'The dock opens at six.', 'decision')
    revision = first
    for hour in ('one', 'two', 'three')[:times]:
        revision = put(assets, 'gate', f'The gate closes at {hour}.', 'decision',
                       expected_revision=revision['memory_id'])
    return revision


def _navigation_rows(assets):
    brain, board, api = assets
    handle, binding = api._open('owner', 'one', 'owner', 'read')
    with index_for(api, handle).connect() as db:
        return [row[0] for row in db.execute('SELECT memory_id FROM operational_navigation WHERE binding=?',
                                             (binding_key(binding),))]


def test_a_revision_replaces_the_index_rows_of_the_one_it_supersedes(lab):
    assets = operational(lab)
    _revise(assets, 3)
    assert len(_navigation_rows(assets)) == 2  # one per current record, not one per revision


def test_only_current_records_count_against_the_search_bound(lab):
    assets = operational(lab)
    revision = _revise(assets, 3)
    packet = context(assets, task='when does the gate close', scan_limit=2)
    assert revision['memory_id'] in {item['memory_id'] for item in packet['items']}


def test_rows_left_by_older_indexes_do_not_count_either(lab):
    assets = operational(lab)
    revision = _revise(assets, 3)
    brain, board, api = assets
    handle, binding = api._open('owner', 'one', 'owner', 'read')
    with index_for(api, handle).connect(write=True) as db:  # what an index written by 0.6.0 holds
        payload = db.execute('SELECT binding,project,digest,payload,checksum FROM operational_navigation WHERE memory_id=?',
                             (revision['memory_id'],)).fetchone()
        for stale in ('a' * 32, 'b' * 32, 'c' * 32):
            db.execute('INSERT INTO operational_navigation VALUES (?,?,?,?,?,?)', (stale, *payload))
        count, checksum = navigation_seal(db, binding_key(binding))
        db.execute('INSERT OR REPLACE INTO navigation_integrity VALUES (?,?,?)', (binding_key(binding), count, checksum))
    packet = context(assets, task='when does the gate close', scan_limit=2)
    assert revision['memory_id'] in {item['memory_id'] for item in packet['items']}


def test_the_navigation_index_does_not_wait_for_the_disk_on_every_commit(lab):
    assets = operational(lab)
    put(assets, 'gate', 'The gate closes at noon.', 'decision')
    brain, board, api = assets
    handle, _ = api._open('owner', 'one', 'owner', 'read')
    index = index_for(api, handle)
    with index.connect(write=True) as db:
        assert db.execute('PRAGMA journal_mode').fetchone() == ('wal',)
        assert db.execute('PRAGMA synchronous').fetchone() == (1,)  # NORMAL
    with index.connect() as db:  # readers still read it
        assert db.execute('SELECT count(*) FROM operational_navigation').fetchone() == (1,)


def _seal(assets):
    brain, board, api = assets
    handle, binding = api._open('owner', 'one', 'owner', 'read')
    with index_for(api, handle).connect() as db:
        return db.execute('SELECT expected_rows,checksum FROM navigation_integrity WHERE binding=?',
                          (binding_key(binding),)).fetchone()


def test_a_changed_payload_is_still_caught_though_the_seal_skips_payloads(lab):
    assets = operational(lab)
    put(assets, 'gate', 'The gate closes at noon.', 'decision')
    assert context(assets)['navigation_state'] == 'persisted_validated'
    brain, board, api = assets
    handle, _ = api._open('owner', 'one', 'owner', 'read')
    with index_for(api, handle).connect(write=True) as db:  # checksum and seal left as they were
        db.execute("UPDATE operational_navigation SET payload=replace(payload,'normal','critical')")
    assert context(assets)['navigation_state'] == 'canonical_fallback'


def test_a_changed_checksum_breaks_the_seal(lab):
    assets = operational(lab)
    put(assets, 'gate', 'The gate closes at noon.', 'decision')
    brain, board, api = assets
    handle, _ = api._open('owner', 'one', 'owner', 'read')
    with index_for(api, handle).connect(write=True) as db:
        db.execute("UPDATE operational_navigation SET checksum='0'||substr(checksum,2)")
    assert context(assets)['navigation_state'] == 'canonical_fallback'


def test_a_seal_written_by_an_earlier_version_is_read_and_replaced_on_the_next_write(lab):
    import hashlib
    from urdyn.system.operational import encoded
    assets = operational(lab)
    put(assets, 'gate', 'The gate closes at noon.', 'decision')
    brain, board, api = assets
    handle, binding = api._open('owner', 'one', 'owner', 'read')
    bk = binding_key(binding)
    with index_for(api, handle).connect(write=True) as db:  # the seal as 0.6.0 computed it
        digest, count = hashlib.sha256(), 0
        for row in db.execute('SELECT memory_id,project,digest,payload,checksum FROM operational_navigation '
                              'WHERE binding=? ORDER BY memory_id', (bk,)):
            digest.update(encoded(row).encode()); count += 1
        db.execute('INSERT OR REPLACE INTO navigation_integrity VALUES (?,?,?)', (bk, count, digest.hexdigest()))
    assert context(assets)['navigation_state'] == 'persisted_validated'
    put(assets, 'dock', 'The dock opens at six.', 'decision')
    assert _seal(assets)[1].startswith('v2:')
    assert context(assets)['navigation_state'] == 'persisted_validated'


def test_the_seal_does_not_read_payloads(lab):
    assets = operational(lab)
    put(assets, 'gate', 'The gate closes at noon.', 'decision')
    brain, board, api = assets
    handle, binding = api._open('owner', 'one', 'owner', 'read')
    statements = []
    with index_for(api, handle).connect() as db:
        db.set_trace_callback(statements.append)
        navigation_seal(db, binding_key(binding))
    assert statements and not any('payload' in sql for sql in statements)


def test_the_write_ahead_log_of_the_index_stays_bounded(lab, monkeypatch):
    import os
    from urdyn.system import neural_index
    monkeypatch.setattr(neural_index, 'WAL_LIMIT', 64 << 10)
    assets = operational(lab)
    brain, board, api = assets
    handle, _ = api._open('owner', 'one', 'owner', 'read')
    index = index_for(api, handle)
    sizes = []
    for n in range(40):
        put(assets, f'rule{n}', f'Rule {n}: the gate closes at {n}.', 'decision')
        sizes.append(os.path.getsize(str(index.path) + '-wal'))
    # Without the bound the log only grows (by every commit of every write).
    assert max(sizes) < (64 << 10) + (256 << 10) and sizes[-1] < max(sizes)
    assert context(assets)['navigation_state'] == 'persisted_validated'
