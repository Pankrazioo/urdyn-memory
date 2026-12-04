"""Structural documents cannot evict protected operational context."""
import pytest
from urdyn.system import AccessDenied,IntegrationAdapter
from urdyn.system.passage_policy import encode
from test_system_operational_profile import lab,put
from test_context_plan_compatibility import query_all


@pytest.mark.parametrize('mode',['catalog','structure','coverage'])
@pytest.mark.parametrize('budget',[2048,8192])
def test_required_warning_reservation_uses_existing_guards(lab,monkeypatch,mode,budget):
    b,_,board,api=lab
    rule=put(lab,key='mandatory',category='constraint',value='Do not bypass crane brake.',required=True,required_authorized=True)
    warning=put(lab,key='method',category='procedure',value='Crane brake reset.',conditions=['isolated'])
    (b.path/'manual.md').write_text('Crane brake reset requires inspection.\n\n'+'Inventory labels. '*100)
    board.neural_memory().seed_documents('alice','personal',['manual.md'])
    query_all(monkeypatch,lab)
    r=IntegrationAdapter(board).neural_context_plan('alice',dict(brain='personal',owner='alice',scope='project:one',task='Crane brake reset',budget=budget,mode=mode),api)
    assert r['used']==len(encode(r['context']))<=budget
    op=r['context']['operational'];ids={i['memory_id'] for i in op['items']}
    assert rule['memory_id'] in ids or op['required_omitted']>0
    assert warning['memory_id'] in ids or op['essential_omitted']>0
    for i in op['items']:
        if i['memory_id']==warning['memory_id']:assert i['level']=='WARNING'
    if op['essential_omitted']:assert op['context_insufficient']


def test_scope_denial_precedes_structural_reads(lab,monkeypatch):
    b,_,board,api=lab
    monkeypatch.setattr(board.brain_adapter,'document_candidates',lambda *a,**k:pytest.fail('scope bypass'))
    with pytest.raises(AccessDenied):board.neural_context_plan('alice','personal','alice','other','Crane',api)
