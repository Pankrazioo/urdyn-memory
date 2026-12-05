"""One agent corrects or completes another agent's memory without overwriting it.

From the first multi-AI test: Codex could not revise Claude's "40 covers"
rule, so both rules stayed current, and a task agy finished stayed open.
"""
import json

import pytest

from urdyn import Urdyn
from urdyn.system import connect
from urdyn.system.bridge_stdio import StdioBroker, grant_for


@pytest.fixture
def brain(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_STATE_HOME', str(tmp_path / 'state'))
    return Urdyn.create(tmp_path / 'osteria', 'general')


def agent(brain, name):
    return StdioBroker(grant_for(brain, agent=name, project='osteria'))


def call(broker, tool, **args):
    result, _ = broker.rpc(dict(jsonrpc='2.0', id=1, method='tools/call', params=dict(name=tool, arguments=args)), True)
    return json.loads(result['result']['content'][0]['text']), result['result']['isError']


RULE = dict(key='regole-sala', value='Massimo 40 coperti a sera; il lunedì chiuso.', role='constraint',
            source='detto dal titolare')
TASK = dict(key='riepilogo-cucina', value='Da fare: riepilogo cucina per stampante a 32 colonne.', role='task',
            source='detto dal titolare')


def test_key_taken_explains_how_to_correct(brain):
    claude, codex = agent(brain, 'claude-code'), agent(brain, 'codex')
    rule, _ = call(claude, 'memory_write', **RULE)
    out, error = call(codex, 'memory_write', **dict(RULE, value='Massimo 46 coperti.'))
    assert error and out['error'] == 'key_taken'
    assert 'relation_kind=corrects' in out['hint'] and rule['memory_id'] in out['hint']


def test_correction_marks_the_old_rule_and_travels_with_it(brain):
    claude, codex = agent(brain, 'claude-code'), agent(brain, 'codex')
    rule, _ = call(claude, 'memory_write', **RULE)
    fix, error = call(codex, 'memory_write', key='capienza-sala-nuova', role='correction', source='detto dal titolare',
                      value='Sala nuova: massimo 46 coperti; il lunedì aperti a pranzo, chiusi la sera.',
                      relation_kind='corrects', related_to=rule['memory_id'])
    assert not error
    reader = agent(brain, 'agy')
    packet, _ = call(reader, 'memory_search', text='massimo coperti sera')
    items = {i['memory_id']: i for i in packet['items']}
    assert rule['memory_id'] in items and fix['memory_id'] in items  # the replacement comes with the old rule
    assert items[rule['memory_id']]['corrected_by'] == [dict(memory_id=fix['memory_id'], author='codex')]
    assert items[rule['memory_id']]['value'] == RULE['value'] and items[rule['memory_id']]['author'] == 'claude-code'
    overview, _ = call(reader, 'memory_overview')
    assert [r['memory_id'] for r in overview['rules']] == [fix['memory_id']]
    brief = connect.session_brief(brain, 'osteria')
    assert '46 coperti' in brief and '40 coperti' not in brief


def test_completed_task_leaves_the_open_tasks(brain):
    claude, agy = agent(brain, 'claude-code'), agent(brain, 'agy')
    task, _ = call(claude, 'memory_write', **TASK)
    assert [t['memory_id'] for t in call(agy, 'memory_overview')[0]['open_tasks']] == [task['memory_id']]
    done, error = call(agy, 'memory_write', key='riepilogo-cucina-fatto', role='result', source='test eseguiti',
                       value='Fatto il comando cucina: 32 colonne, senza accenti.',
                       relation_kind='completes', related_to=task['memory_id'])
    assert not error
    overview, _ = call(agy, 'memory_overview')
    assert not overview.get('open_tasks')  # empty lists are not sent to agents
    assert 'Open tasks' not in connect.session_brief(brain, 'osteria')
    assert 'cucina' in connect.session_brief(brain, 'osteria')


def test_overview_lists_latest_by_recording_time(brain):
    claude = agent(brain, 'claude-code')
    for n in range(5):
        call(claude, 'memory_write', key=f'decisione-{n}', role='decision', source='chat', value=f'Decisione numero {n}.')
    decisions = call(claude, 'memory_overview')[0]['recent_decisions']
    assert [d['key'] for d in decisions] == [f'decisione-{n}' for n in (4, 3, 2, 1, 0)]
