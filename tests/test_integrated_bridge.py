"""New host profiles keep the existing MCP process/grant boundary."""
from dataclasses import replace
import json
import pytest
from test_local_bridge import lab,call,statement
from urdyn.system.bridge import Broker
from urdyn.system import AccessDenied


@pytest.mark.parametrize('profile,context_format', [('integrated','full'), ('integrated_value','full'),
                                                   ('integrated_value','compact')])
def test_mcp_context_uses_navigation_with_declared_semantic_fallback(lab,tmp_path,profile,context_format):
    grant=replace(lab[1],retrieval_profile=profile,context_format=context_format,
                  context_budget=4000 if context_format=='compact' else 32768)
    b=Broker(grant,tmp_path/'integrated.sock')
    try:
        reason=json.loads(call(b,'memory_write',dict(key='reason',role='rationale',value='Previous export failed.',source='Synthetic'))['content'][0]['text'])
        call(b,'memory_write',statement(related_to=reason['memory_id'],relation_kind='motivated_by'))
        packet=json.loads(call(b,'memory_search',dict(text='bounded local transport'))['content'][0]['text'])
        assert reason['memory_id'] in {i['memory_id'] for i in packet['items']}
        if context_format == 'compact':
            assert packet['contract_version'] == 'urdyn-project-context-compact-v1'
            assert packet['used'] <= 4000
        assert packet['semantic_retrieval']['fallback_used'] and packet['context_insufficient']
        assert b.audit[-1]['navigation']['complementary_items']>=1
        if profile == 'integrated_value':
            assert b.audit[-1]['semantic']['recipe'] == 'token-offset-windows-value-v1'
        if context_format == 'compact':
            read=json.loads(call(b,'memory_read',dict(memory_id=reason['memory_id']))['content'][0]['text'])
            assert 'cue_spans' in read['item']
        for bad in [dict(text='transport',mode='expanded'),dict(text='transport',allowed_memory_ids=[]),
                    dict(text='transport',context_format='compact'),dict(text='transport',budget=4000)]:
            assert call(b,'memory_search',bad)['isError']
        assert len(b.tools())==4
    finally:b.close()


@pytest.mark.parametrize('profile', ['integrated', 'integrated_value'])
def test_new_profiles_do_not_grant_model_maintenance_to_readers(lab,tmp_path,profile):
    b=Broker(replace(lab[1],retrieval_profile=profile,operations=frozenset({'read','search','context'})),tmp_path/'read.sock')
    try:
        with pytest.raises(AccessDenied):b.board.security.require(b.grant.principal,'bound','token_maintain')
        assert call(b,'memory_write',statement())['isError']
    finally:b.close()
