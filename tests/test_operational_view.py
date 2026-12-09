"""The live view of current agent records gives what a full scan gives.

`OperationalMemory._current` keeps, per Brain and binding, the current records
it has read and validated, and reads only the events after its cursor. These
tests compare it with the full scan it replaces (`state=handle.state()`) and
pin when it must start again.
"""
import json
import shutil

import pytest

from test_bridge_stdio import INIT, _call
from urdyn import Urdyn
from urdyn.system.bridge_stdio import StdioBroker, grant_for
from urdyn.system.operational import ORIGINS, SCHEMA


@pytest.fixture
def brain(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_STATE_HOME', str(tmp_path / 'state'))
    return Urdyn.create(tmp_path / 'osteria', 'general')


def _broker(brain, project='cucina'):
    broker = StdioBroker(grant_for(brain, project=project))
    broker.rpc(INIT, False)
    return broker


def _write(broker, key, value, **extra):
    response, _ = broker.rpc(_call(9, 'memory_write', key=key, value=value, role='decision',
                                   source='detto dal titolare', **extra), True)
    assert not response['result']['isError'], response
    return json.loads(response['result']['content'][0]['text'])


def _parts(broker):
    api = broker.operational
    handle = broker.board.brain_adapter.open(broker.grant.principal, 'bound', 'read')
    return api, handle, api.bindings['bound']


def _scan(api, handle, binding):
    return api._current(handle, binding, state=handle.state())


def _record(binding, brain, key, **fields):
    """A record of this binding written straight into canonical storage."""
    record = dict(schema=SCHEMA, brain_id=brain.urdyn_id, owner=binding.owner, scope=binding.scope,
                  brain_kind=binding.kind, category='decision', key=key, value='x', origin='inferred',
                  status='active', proposer=binding.owner, required=False)
    record.update(fields)
    return json.dumps(record, sort_keys=True)


def test_view_matches_a_full_scan_across_writers(brain):
    kitchen = _broker(brain)
    first = _write(kitchen, 'chiusura', 'La cucina chiude alle 22.')
    _write(kitchen, 'forno', 'Il forno si accende alle 17.')
    _write(_broker(brain, 'sala'), 'chiusura', 'La sala chiude alle 23.')  # another project
    brain.remember('Nota libera sul turno della sera.', kind='note')  # not a record
    _write(kitchen, 'chiusura', 'La cucina chiude alle 22:30.', expected_revision=first['memory_id'])
    api, handle, binding = _parts(kitchen)
    current = api._current(handle, binding)
    assert current == _scan(api, handle, binding)
    assert [record['key'] for _, record in current] == ['forno', 'chiusura']
    assert current[1][1]['value'] == 'La cucina chiude alle 22:30.'


def test_an_unchanged_brain_reads_no_memory_again(brain, monkeypatch):
    broker = _broker(brain)
    _write(broker, 'a', 'Uno.')
    _write(broker, 'b', 'Due.')
    api, handle, binding = _parts(broker)
    api._current(handle, binding)
    reads = []
    original = Urdyn.get_memories

    def counted(self, memory_ids, **kwargs):
        reads.append(list(memory_ids))
        return original(self, memory_ids, **kwargs)

    monkeypatch.setattr(Urdyn, 'get_memories', counted)
    api._current(handle, binding)
    assert reads == []
    brain.remember('Una nota.', kind='note')
    assert api._current(handle, binding) == _scan(api, handle, binding)
    assert [len(ids) for ids in reads] == [1]  # only the new event


def test_older_storage_put_back_in_place_starts_the_view_again(brain, tmp_path):
    broker = _broker(brain)
    _write(broker, 'a', 'Uno.')
    db = brain.path / '.urdyn' / 'memory.db'
    older = db.read_bytes()
    _write(broker, 'b', 'Due.')
    api, handle, binding = _parts(broker)
    assert len(api._current(handle, binding)) == 2
    with open(db, 'r+b') as stream:  # same file, older content: the event at the cursor is gone
        stream.write(older)
        stream.truncate()
    assert api._current(handle, binding) == _scan(api, handle, binding)
    assert [record['key'] for _, record in api._current(handle, binding)] == ['a']


def test_replaced_storage_starts_the_view_again(brain, tmp_path):
    broker = _broker(brain)
    _write(broker, 'a', 'Uno.')
    snapshot = tmp_path / 'snapshot'
    shutil.copytree(brain.path / '.urdyn', snapshot)
    _write(broker, 'b', 'Due.')
    api, handle, binding = _parts(broker)
    assert len(api._current(handle, binding)) == 2
    shutil.rmtree(brain.path / '.urdyn')
    shutil.copytree(snapshot, brain.path / '.urdyn')
    handle = broker.board.brain_adapter.open(broker.grant.principal, 'bound', 'read')
    assert [record['key'] for _, record in api._current(handle, binding)] == ['a']


def test_an_invalid_record_is_refused_on_every_call_like_the_scan(brain):
    broker = _broker(brain)
    _write(broker, 'a', 'Uno.')
    api, handle, binding = _parts(broker)
    api._current(handle, binding)
    brain.remember(_record(binding, brain, 'bad', category='bogus'), kind='note')
    with pytest.raises(ValueError):
        _scan(api, handle, binding)
    for _ in range(2):
        with pytest.raises(ValueError):
            api._current(handle, binding)


def test_duplicate_current_keys_are_refused_until_one_is_replaced(brain):
    broker = _broker(brain)
    api, handle, binding = _parts(broker)
    state = ORIGINS['inferred']
    first = brain.remember(_record(binding, brain, 'turno'), kind='decision', epistemic_state=state)
    brain.remember(_record(binding, brain, 'turno', value='y'), kind='decision', epistemic_state=state)
    for read in (_scan, lambda api, handle, binding: api._current(handle, binding)):
        with pytest.raises(ValueError, match='conflicting current keys'):
            read(api, handle, binding)
    brain.remember('Il primo turno non vale più.', kind='note', supersedes=first.memory_id)
    assert api._current(handle, binding) == _scan(api, handle, binding)
    assert [record['value'] for _, record in api._current(handle, binding)] == ['y']


def test_a_reader_waiting_for_the_brain_does_not_block_a_writer_holding_it(brain):
    import threading
    import time

    from urdyn._lifecycle import lifecycle

    broker = _broker(brain)
    _write(broker, 'a', 'Uno.')
    api, handle, binding = _parts(broker)
    results = {}

    def writer():
        with lifecycle(handle.path):  # what a write holds while it reads the view
            reader.start()
            time.sleep(0.2)  # the reader is now waiting for the Brain
            results['writer'] = api._current(handle, binding)

    reader = threading.Thread(target=lambda: results.setdefault('reader', api._current(handle, binding)), daemon=True)
    held = threading.Thread(target=writer, daemon=True)
    held.start()
    held.join(timeout=10)
    reader.join(timeout=10)
    assert not held.is_alive() and not reader.is_alive()
    assert results['writer'] == results['reader'] == _scan(api, handle, binding)
