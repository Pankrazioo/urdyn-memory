"""`urdyn mcp`: the bridge served over stdio, and notes (memories saved outside the bridge)."""
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from urdyn import Urdyn
from urdyn.system.bridge_stdio import StdioBroker, grant_for, serve

INIT = {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
        'params': {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}}}


def _call(identity, name, **arguments):
    return {'jsonrpc': '2.0', 'id': identity, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}}


def _session(broker, *messages):
    """Run one stdio session; return responses by id (tool results decoded)."""
    stdin = io.BytesIO(b''.join(json.dumps(m).encode() + b'\n' if isinstance(m, dict) else m for m in messages))
    stdout = io.BytesIO()
    serve(broker, stdin, stdout)
    out = {}
    for line in stdout.getvalue().splitlines():
        response = json.loads(line)
        result = response.get('result') or {}
        if 'content' in result:
            out[response['id']] = (json.loads(result['content'][0]['text']), result['isError'])
        else:
            out[response['id']] = response
    return out


@pytest.fixture
def brain(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_STATE_HOME', str(tmp_path / 'state'))
    b = Urdyn.create(tmp_path / 'osteria', 'general')
    return b


def test_tools_over_stdio_and_read_only(brain):
    out = _session(StdioBroker(grant_for(brain)), INIT, {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                   {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})
    names = {t['name'] for t in out[2]['result']['tools']}
    assert {'memory_search', 'memory_context', 'memory_read', 'document_read', 'memory_write'} <= names
    read_only = _session(StdioBroker(grant_for(brain, write=False)), INIT, {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})
    assert 'memory_write' not in {t['name'] for t in read_only[2]['result']['tools']}


def test_tools_carry_titles_and_behaviour_hints(brain):
    """Clients ask the user before a tool that may change something; reads must say they do not."""
    out = _session(StdioBroker(grant_for(brain)), INIT, {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})
    tools = {t['name']: t for t in out[2]['result']['tools']}
    for tool in tools.values():
        assert tool['title'] and tool['annotations']['title'] == tool['title']
        assert tool['annotations']['openWorldHint'] is False
    assert all(tools[name]['annotations']['readOnlyHint'] is True for name in tools if name != 'memory_write')
    write = tools['memory_write']['annotations']
    assert (write['readOnlyHint'], write['destructiveHint'], write['idempotentHint']) == (False, False, True)


def test_grant_is_bound_by_the_host(brain, tmp_path):
    grant = grant_for(brain, project='cucina')
    assert grant.project == 'cucina' and grant.scope == 'project:cucina'
    assert grant.archive_root == tmp_path / 'state' / 'urdyn' / 'bridge' / brain.urdyn_id
    assert not grant.archive_root.is_relative_to(brain.path)
    assert grant_for(brain).project == 'osteria'  # default: the directory name
    with pytest.raises(ValueError):
        import getpass
        grant_for(brain, agent=getpass.getuser())


def test_notes_bring_terminal_memories_to_agents(brain):
    kept = brain.remember('Il fornitore del pesce è Mario, consegna il martedì.', kind='decision')
    old = brain.remember('Il pane arriva alle sette.', kind='note')
    brain.remember('Il pane arriva alle sei.', kind='note', supersedes=old.memory_id)
    out = _session(StdioBroker(grant_for(brain)), INIT,
                   _call(2, 'memory_search', text='fornitore del pesce'),
                   _call(3, 'memory_read', memory_id=kept.memory_id),
                   _call(4, 'memory_search', text='quando arriva il pane'),
                   _call(5, 'memory_read', memory_id=old.memory_id))
    packet, error = out[2]
    assert not error
    assert [(n['memory_id'], n['kind'], n['match']) for n in packet['notes']] == [(kept.memory_id, 'decision', 'words')]
    assert packet['notes'][0]['value'] == kept.content
    note, error = out[3]
    assert not error and note['note']['value'] == kept.content
    bread = [n['value'] for n in out[4][0].get('notes', [])]
    assert bread == ['Il pane arriva alle sei.']  # superseded history is not a current note
    assert out[5][1]  # nor readable as one


def test_brains_without_notes_keep_the_same_packet(brain):
    out = _session(StdioBroker(grant_for(brain)), INIT,
                   _call(2, 'memory_write', key='chiusura', value='Il lunedì il ristorante è chiuso.', role='decision',
                         source='detto dal titolare'),
                   _call(3, 'memory_search', text='quando è chiuso il ristorante'))
    receipt, error = out[2]
    assert not error and receipt['origin'] == 'inferred'
    packet, _ = out[3]
    assert 'notes' not in packet  # agent records are items, never notes
    assert [i['memory_id'] for i in packet['items']] == [receipt['memory_id']]


def test_long_notes_are_cut_and_budget_holds(brain):
    long = 'Procedura di chiusura cassa: ' + ' '.join(f'passo {i} controllare il fondo cassa' for i in range(200))
    brain.remember(long, kind='note')
    packet, _ = _session(StdioBroker(grant_for(brain), diagnostics=True), INIT, _call(2, 'memory_search', text='chiusura cassa fondo'))[2]
    assert len(packet['notes'][0]['value']) == StdioBroker.NOTE_CHARS and packet['notes'][0]['value'].endswith('…')
    assert packet['used'] <= packet['budget']


def test_bad_input_does_not_stop_the_server(brain):
    stdin = io.BytesIO(json.dumps(INIT).encode() + b'\n{not json}\n' + b'x' * 70000 + b'\n\n'
                       + json.dumps({'jsonrpc': '2.0', 'id': 9, 'method': 'ping'}).encode() + b'\n')
    stdout = io.BytesIO()
    serve(StdioBroker(grant_for(brain)), stdin, stdout)
    responses = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert [r.get('error', {}).get('code') for r in responses] == [None, -32700, -32600, None]
    assert responses[-1] == {'jsonrpc': '2.0', 'id': 9, 'result': {}}


def test_cli_serves_mcp_on_stdio(brain, tmp_path):
    brain.remember('La password del wifi è sul frigo.', kind='note')
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src') + os.pathsep + os.environ.get('PYTHONPATH', ''),
               XDG_STATE_HOME=str(tmp_path / 'state'))
    messages = b''.join(json.dumps(m).encode() + b'\n' for m in (INIT, _call(2, 'memory_search', text='wifi')))
    run = subprocess.run([sys.executable, '-c', 'from urdyn._cli import main; raise SystemExit(main())', 'mcp'],
                         input=messages, capture_output=True, cwd=brain.path, env=env, timeout=120)
    assert run.returncode == 0, run.stderr
    lines = [json.loads(line) for line in run.stdout.splitlines()]  # stdout carries only the protocol
    assert [r['id'] for r in lines] == [1, 2]
    packet = json.loads(lines[1]['result']['content'][0]['text'])
    assert packet['notes'][0]['value'] == 'La password del wifi è sul frigo.'
    assert b'urdyn mcp: Brain' in run.stderr


def test_agent_view_keeps_the_memories_and_drops_diagnostics(brain):
    calls = (INIT,
             _call(2, 'memory_write', key='chiusura', value='Il lunedì il ristorante è chiuso.', role='decision',
                   source='detto dal titolare', entities=['ristorante']),
             _call(3, 'memory_search', text='quando è chiuso il ristorante'))
    full = _session(StdioBroker(grant_for(brain), diagnostics=True), *calls)
    lean = _session(StdioBroker(grant_for(brain)), *calls)  # same write again: reused, same packet
    full_packet, lean_packet = full[3][0], lean[3][0]
    assert [i['value'] for i in lean_packet['items']] == [i['value'] for i in full_packet['items']] != []
    item = lean_packet['items'][0]
    assert item['author'] and item['memory_id'] and item['epistemic_state'] == 'inferred'
    for hidden in ('semantic_retrieval', 'navigation_retrieval', 'brain_id', 'used', 'budget'):
        assert hidden not in lean_packet
    for hidden in ('relevance', 'canonical_sha256', 'record_id', 'evidence_ids'):
        assert hidden not in item
    assert set(lean[2][0]) <= {'memory_id', 'version', 'reused', 'origin'}
    assert len(json.dumps(lean_packet)) < len(json.dumps(full_packet)) / 2


def test_agent_view_keeps_what_document_read_needs(brain):
    (Path(brain.path) / 'manuale.md').write_text('# Manuale\n\nLa lavastoviglie si pulisce ogni venerdì sera.\n')
    brain.seed([Path(brain.path) / 'manuale.md'])
    packet, _ = _session(StdioBroker(grant_for(brain)), INIT,
                         _call(2, 'memory_search', text='quando si pulisce la lavastoviglie'))[2]
    passage = packet['documents']['items'][0]
    assert passage['source_path'] == 'manuale.md' and 'venerdì' in passage['text']
    assert re.fullmatch('[0-9a-f]{32}#[0-9]+', passage['chunk_id'])
    assert 'reference' not in passage


def test_model_change_rebuilds_agent_record_windows(brain, tmp_path, monkeypatch):
    np = pytest.importorskip('numpy')
    import sqlite3
    import types
    from urdyn.system.bridge_stdio import refresh_token_windows, state_dir
    from urdyn.system.token_index import TokenIndex

    class Encoding:
        def __init__(self, offsets):
            self.offsets, self.ids = offsets, [0] * (len(offsets) + 2)

    class Words:
        def encode(self, text):
            return Encoding([(m.start(), m.end()) for m in re.finditer(r'\S+', text)])

    semantic = types.SimpleNamespace(embed=lambda model, texts: np.array([[1., 0.] for _ in texts], dtype=np.float32))
    codec = dict(provider='unit-test-only', model_id='old-model', normalization='unit', dimensions=2, limit=128,
                 recipe='test', tokenizer_sha256='test')
    current = [codec]
    monkeypatch.setattr(TokenIndex, '_codec', lambda self, h: (semantic, None, Words(), dict(current[0])))

    assert refresh_token_windows(brain) == dict(rebuilt=0, current=0, failed=0)
    assert not state_dir(brain.urdyn_id).exists()  # never served: nothing created

    write = lambda project, key: _session(StdioBroker(grant_for(brain, project=project)), INIT,
                                          _call(2, 'memory_write', key=key, value='Il forno si accende alle cinque.',
                                                role='decision', source='detto dal titolare'))[2]
    for key in ('forno', 'apertura'):  # a project other than the folder name
        receipt, error = write('negozio', key)
        assert not error and receipt['memory_id']

    def models():
        path = next(state_dir(brain.urdyn_id).glob('neural-*.sqlite'))
        with sqlite3.connect(path) as db:
            return sorted(json.loads(c)['model_id'] for (c,) in db.execute('SELECT codec FROM token_origins_value_v1'))

    assert models() == ['old-model', 'old-model']
    current[0] = dict(codec, model_id='new-model')
    assert refresh_token_windows(brain) == dict(rebuilt=2, current=0, failed=0)
    assert models() == ['new-model', 'new-model']
    assert refresh_token_windows(brain) == dict(rebuilt=0, current=2, failed=0)


def test_projects_share_a_brain_and_see_only_their_own_records(brain):
    """Two projects in one Brain: both can write, each reads only its records.

    The search words match both records; each project gets only its own.
    """
    kitchen, hall = grant_for(brain, project='cucina'), grant_for(brain, project='sala')
    first = _session(StdioBroker(kitchen), INIT,
                     _call(2, 'memory_write', key='chiusura', value='La cucina chiude alle 22.', role='decision',
                           source='detto dal titolare'))
    second = _session(StdioBroker(hall), INIT,
                      _call(2, 'memory_write', key='chiusura', value='La sala chiude alle 23.', role='decision',
                            source='detto dal titolare'),
                      _call(3, 'memory_search', text='chiude'),
                      _call(4, 'memory_read', memory_id=first[2][0]['memory_id']))
    (kitchen_receipt, kitchen_error), (hall_receipt, hall_error) = first[2], second[2]
    assert not kitchen_error and not hall_error  # the same key in another project is not a conflict
    assert [i['value'] for i in second[3][0]['items']] == ['La sala chiude alle 23.']
    assert second[4][1]  # the kitchen's record is not readable from the hall
    again = _session(StdioBroker(kitchen), INIT, _call(2, 'memory_search', text='chiude'))
    assert [i['memory_id'] for i in again[2][0]['items']] == [kitchen_receipt['memory_id']]


def test_record_ceiling_counts_only_the_projects_own_records(brain, monkeypatch):
    """Notes and other projects never use up a project's records."""
    from urdyn.system.operational import OperationalMemory
    monkeypatch.setattr(OperationalMemory, 'MAX_CURRENT_RECORDS', 2)
    for i in range(4):
        brain.remember(f'Nota {i} sul turno della sera.', kind='note')
    _session(StdioBroker(grant_for(brain, project='sala')), INIT,
             *[_call(2 + i, 'memory_write', key=f'sala-{i}', value=f'Regola {i} della sala.', role='decision', source='x')
               for i in range(2)])
    out = _session(StdioBroker(grant_for(brain, project='cucina')), INIT,
                   *[_call(2 + i, 'memory_write', key=f'k{i}', value=f'Regola {i} della cucina.', role='decision', source='x')
                     for i in range(3)])
    assert not out[2][1] and not out[3][1]  # four notes and two hall records do not count
    assert out[4] == ({'error': 'record_limit_reached', 'field': 'key',
                       'hint': 'this project holds the most current memories allowed; '
                               'change an existing key with expected_revision instead'}, True)
    revised = _session(StdioBroker(grant_for(brain, project='cucina')), INIT,
                       _call(2, 'memory_write', key='k0', value='Regola 0 della cucina, corretta.', role='decision',
                             source='x', expected_revision=out[2][0]['memory_id']))
    assert not revised[2][1]  # revising a current record is still allowed at the ceiling
