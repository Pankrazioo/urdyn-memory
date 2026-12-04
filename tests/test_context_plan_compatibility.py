import json
import pytest
from urdyn.system import IntegrationAdapter,AccessDenied
from urdyn.system.passage_policy import encode
from test_system_operational_profile import lab,put,experience


def query_all(monkeypatch,lab):
    b,_,board,_=lab
    def query(*a,**kw):
        return dict(canonical=dict(hits=[dict(memory=dict(memory_id=m.memory_id)) for m in b.state()],
            search_complete=True,incomplete_reasons=[]),neuron_status='available',associations=[],neuron_queries=[])
    monkeypatch.setattr(board,'query',query)
    monkeypatch.setattr(board.semantic_engine,'operational_candidates',
        lambda result:{m.memory_id:dict(score=.9,channel='test_relevance') for m in b.state()})


@pytest.mark.parametrize('budget',[2048,4096,8192,16000,32768])
@pytest.mark.parametrize('policy',['p2-hybrid-v1','p2-critical-coverage-v1'])
def test_operational_essentials_precede_documents(lab,monkeypatch,budget,policy):
    b,_,board,api=lab
    rule=put(lab,key='brake-rule',category='constraint',value='Do not bypass crane brake.',required=True,required_authorized=True)
    warning=put(lab,key='brake-method',category='procedure',value='Crane brake reset.',conditions=['isolated'])
    (b.path/'manual.md').write_text('Crane brake reset uses the yellow switch.\n\n'+'Crane brake inventory labels. '*80)
    b.seed(['manual.md']);query_all(monkeypatch,lab)
    result=board.context_plan('alice','personal','alice','project:one','Crane brake reset',api,budget=budget,policy_id=policy)
    packet=result['context'];assert len(encode(packet))==result['used']<=budget
    op=packet['operational'];ids={i['memory_id'] for i in op['items']}
    for item in op['items']:
        if item['memory_id']==warning['memory_id']:
            assert item['level']=='WARNING' and item['condition_issues']['missing_conditions']==['isolated']
    assert rule['memory_id'] in ids or op['required_omitted']>0
    assert warning['memory_id'] in ids or op['essential_omitted']>0
    if op['essential_omitted']:assert op['context_insufficient']


def test_plan_does_not_auto_approve_experience(lab,monkeypatch):
    exp=experience(lab);query_all(monkeypatch,lab)
    packet=lab[2].context_plan('alice','personal','alice','project:one','Crane brake',lab[3])['context']
    assert exp['memory_id'] not in {i['memory_id'] for i in packet['operational']['items']}


def test_scope_checked_before_document_retrieval(lab,monkeypatch):
    monkeypatch.setattr(lab[2].brain_adapter,'document_candidates',lambda *a,**kw:pytest.fail('unscoped read'))
    with pytest.raises(AccessDenied):lab[2].context_plan('alice','personal','alice','another','task',lab[3])


def test_legacy_protocol_does_not_accept_plan_keys(lab):
    adapter=IntegrationAdapter(lab[2])
    with pytest.raises(ValueError):adapter.contextual_memory('alice',dict(brain='personal',owner='alice',scope='project:one',task='task',budget=8192,policy_id='p2-hybrid-v1'),lab[3])
    with pytest.raises(ValueError):adapter.context_plan('alice',dict(brain='personal'),lab[3])
    capabilities=adapter.capabilities()
    assert capabilities['cross_brain'] is False and capabilities['authentication']=='NOT PROVIDED'
