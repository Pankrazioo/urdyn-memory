"""Bridge refusals name the problem with a stable code and never echo values."""
import json

import pytest

from urdyn import Urdyn
from urdyn.system.bridge import Broker, Grant


@pytest.fixture
def bridge(tmp_path):
    brain = Urdyn.create(tmp_path / 'Brain', 'general')
    grant = Grant(brain.path, brain.urdyn_id, tmp_path / 'reviews', 'agent-A', 'host-owner', 'project:errors', 'Harbor',
                  frozenset({'read', 'search', 'context', 'write'}))
    b = Broker(grant, tmp_path / 'bridge.sock')
    yield b
    b.close()


def refusal(b, name, args):
    result, _ = b.rpc(dict(jsonrpc='2.0', id=2, method='tools/call', params=dict(name=name, arguments=args)), True)
    assert result['result']['isError']
    return json.loads(result['result']['content'][0]['text'])


def ok(b, name, args):
    result, _ = b.rpc(dict(jsonrpc='2.0', id=2, method='tools/call', params=dict(name=name, arguments=args)), True)
    assert not result['result']['isError'], result
    return json.loads(result['result']['content'][0]['text'])


def note(**extra):
    return dict(dict(key='db-choice', value='SQLite is the store.', role='decision', source='user said in chat'), **extra)


def test_missing_argument_names_the_field_and_explains_it(bridge):
    args = note(); del args['source']
    out = refusal(bridge, 'memory_write', args)
    assert out['error'] == 'missing_argument' and out['field'] == 'source'
    assert 'Where it comes from' in out['hint']


def test_unknown_argument_lists_the_accepted_ones(bridge):
    out = refusal(bridge, 'memory_write', note(category='decision'))
    assert out['error'] == 'unknown_argument' and out['field'] == 'category'
    assert 'key' in out['hint'] and 'source' in out['hint']


def test_bad_enum_lists_the_allowed_values(bridge):
    out = refusal(bridge, 'memory_write', note(role='fact'))
    assert out == {'error': 'invalid_argument', 'field': 'role',
                   'hint': 'must be one of: decision, rationale, experiment, result, constraint, error, correction, '
                           'task, goal, component'}


def test_bad_id_format_is_explained(bridge):
    out = refusal(bridge, 'memory_read', dict(memory_id='abc'))
    assert out['error'] == 'invalid_argument' and out['field'] == 'memory_id' and '32 lowercase hex' in out['hint']


def test_unknown_tool(bridge):
    assert refusal(bridge, 'memory_delete', {})['error'] == 'unknown_tool'


def test_revising_an_existing_key_says_which_revision_to_pass(bridge):
    first = ok(bridge, 'memory_write', note())
    out = refusal(bridge, 'memory_write', note(value='PostgreSQL is the store.'))
    assert out['error'] == 'revision_conflict' and out['field'] == 'expected_revision'
    assert first['memory_id'] in out['hint']
    revised = ok(bridge, 'memory_write', note(value='PostgreSQL is the store.', expected_revision=first['memory_id']))
    assert revised['memory_id'] != first['memory_id']


def test_expected_revision_for_a_new_key(bridge):
    out = refusal(bridge, 'memory_write', note(expected_revision='a' * 32))
    assert out['error'] == 'not_found' and out['field'] == 'expected_revision'


def test_relation_without_target(bridge):
    out = refusal(bridge, 'memory_write', note(relation_kind='corrects'))
    assert out == {'error': 'missing_argument', 'field': 'related_to', 'hint': 'relation_kind needs related_to'}


def test_refusals_never_echo_argument_values(bridge):
    secret = 'sk-SECRET-VALUE-123'
    for args in (note(role=secret), note(category=secret), note(related_to=secret)):
        text = json.dumps(refusal(bridge, 'memory_write', args))
        assert secret not in text


def test_published_schema_is_plain_json_schema_with_descriptions(bridge):
    tools = {t['name']: t for t in bridge.tools()}
    props = tools['memory_write']['inputSchema']['properties']
    for name in ('key', 'value', 'role', 'source', 'expected_revision'):
        assert props[name].get('description'), name
    allowed = {'type', 'minLength', 'maxLength', 'enum', 'pattern', 'description', 'items', 'maxItems'}
    for tool in tools.values():
        for field in tool['inputSchema']['properties'].values():
            assert set(field) <= allowed, field


def test_query_is_accepted_as_the_search_text(bridge):
    ok(bridge, 'memory_write', note())
    by_query = ok(bridge, 'memory_search', dict(query='which store'))
    by_text = ok(bridge, 'memory_search', dict(text='which store'))
    assert by_query['items'] and [i['memory_id'] for i in by_query['items']] == [i['memory_id'] for i in by_text['items']]
    assert ok(bridge, 'memory_context', dict(query='which store'))['items']


def test_query_alias_does_not_hide_a_conflict(bridge):
    out = refusal(bridge, 'memory_search', dict(text='a', query='b'))
    assert out['error'] == 'unknown_argument' and out['field'] == 'query'
