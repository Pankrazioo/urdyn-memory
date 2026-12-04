"""Host opt-in semantic routing uses the existing confined broker contract."""
from dataclasses import replace
import json
import pytest
from test_local_bridge import lab,call,statement
from urdyn.system.bridge import Broker
from urdyn.system import AccessDenied


def test_host_profile_only_and_no_new_model_tools(lab,tmp_path,monkeypatch):
    brain,grant=lab
    b=Broker(replace(grant,retrieval_profile='hybrid'),tmp_path/'hybrid.sock')
    try:
        assert len(b.tools())==4
        assert call(b,'memory_context',dict(mode='lexical'))['isError']
        assert call(b,'memory_search',dict(text='cold',retrieval_profile='union'))['isError']
        seen=[];original=b.integration.project_context
        def capture(principal,request,api):
            seen.append(request['mode']);return original(principal,request,api)
        monkeypatch.setattr(b.integration,'project_context',capture)
        out=json.loads(call(b,'memory_search',dict(text='cold'))['content'][0]['text'])
        assert seen==['hybrid'] and not out['semantic_retrieval']['fallback_used']
        assert b.audit[-1]['semantic']['seed_candidates']==0
        assert b.board.semantic_engine.project_token_index(b.board,b.operational) is b.board.semantic_engine.project_token_index(b.board,b.operational)
    finally:b.close()


def test_read_only_cannot_run_internal_maintenance(lab,tmp_path):
    b=Broker(replace(lab[1],retrieval_profile='hybrid',operations=frozenset({'read','search','context'})),tmp_path/'read.sock')
    try:
        assert call(b,'memory_write',statement())['isError']
        with pytest.raises(AccessDenied):b.board.security.require(b.grant.principal,'bound','token_maintain')
    finally:b.close()


def test_write_keeps_canonical_when_model_is_missing_and_scopes_queue(lab,tmp_path,monkeypatch):
    b=Broker(replace(lab[1],retrieval_profile='hybrid'),tmp_path/'write.sock')
    try:
        service=b.board.semantic_engine.project_token_index(b.board,b.operational)
        seen=[];original=service.process_jobs
        def capture(*args,**kw):
            seen.append(kw['memory_ids']);return original(*args,**kw)
        monkeypatch.setattr(service,'process_jobs',capture)
        receipt=json.loads(call(b,'memory_write',statement())['content'][0]['text'])
        assert seen==[[receipt['memory_id']]]
        assert lab[0].get_memory(receipt['memory_id']).content
        assert receipt['semantic_preparation']['processed'][0]['state']=='deferred'
        out=json.loads(call(b,'memory_search',dict(text='transport'))['content'][0]['text'])
        assert out['items'] and out['semantic_retrieval']['fallback_used'] and out['context_insufficient']
        b.revoked.set()
        with pytest.raises(AccessDenied):b.board.security.require(b.grant.principal,'bound','token_maintain')
    finally:b.close()
