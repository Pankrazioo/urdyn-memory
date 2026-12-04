"""Observable explicit-information behavior, independent of selector internals."""
import json
import pytest
from urdyn import Urdyn,BrainRouter,BrainBinding
from urdyn.system import Motherboard,SecurityAdapter,AccessDenied

@pytest.fixture
def lab(tmp_path):
    b=Urdyn.create(tmp_path/'brain','general')
    board=Motherboard(BrainRouter({'one':BrainBinding(b.urdyn_id,b.path)}),SecurityAdapter(lambda *a:True),tmp_path/'reviews')
    return b,board

def assertion(subject,property,value,**kw):return dict(subject=subject,property=property,value=value,**kw)
def put(board,claims):return board.information().acquire('owner','one',claims)
def reqs():return [dict(subject='Boreale',property='uses',value='?collection'),dict(subject='?collection',property='size')]

def test_complementary_entity_join_and_partial(lab):
    b,board=lab
    a=put(board,[assertion('Boreale','uses','Atlas')])
    bad=put(board,[assertion('Other','size','12000')])
    p=board.information().plan('owner','one',[a,bad],reqs())
    assert p['status']=='partial' and p['coverage']==[True,False]
    good=put(board,[assertion('Atlas','size','12000')])
    p=board.information().plan('owner','one',[a,bad,good],reqs())
    assert p['status']=='covered_explicit_request' and p['coverage']==[True,True]
    assert p['factual_admission'] is False
    assert {x['memory_id'] for x in p['evidence']}=={a,good}

def test_conditions_polarity_and_conflict(lab):
    b,board=lab
    a=put(board,[assertion('Valve','pressure','12',conditions=['cold'])])
    query=[dict(subject='Valve',property='pressure')]
    assert board.information().plan('owner','one',[a],query)['status']=='not_applicable'
    z=put(board,[assertion('Valve','pressure','15',conditions=['cold'])])
    p=board.information().plan('owner','one',[a,z],query,conditions=['cold'])
    assert p['status']=='contradictory'

def test_revision_exact_spans_and_no_text_duplication(lab):
    b,board=lab
    a=put(board,[assertion('Instrument','temperature','14')])
    view=board.information().catalog('owner','one',a)
    text=b.get_memory(a).content
    for role,span in view['facets'][0]['roles'].items():assert json.loads(text[span[0]:span[1]]) in ('Instrument','temperature','14')
    assert 'value' not in view['facets'][0]
    b.remember('Replacement',supersedes=a)
    with pytest.raises(KeyError):board.information().catalog('owner','one',a)

def test_topic_only_and_budget_do_not_claim_support(lab):
    b,board=lab;m=b.remember('A thematic report about instruments.')
    view=board.information().catalog('owner','one',m.memory_id)
    assert view['state']=='unsupported_format' and view['facets']==[]
    a=put(board,[assertion('Instrument','temperature','14')])
    p=board.information().plan('owner','one',[a],[dict(subject='Instrument',property='temperature')],budget=0)
    assert p['status']=='budget_insufficient' and p['evidence']==[]

def test_revocation_and_generic_domains(lab):
    b,board=lab
    a=put(board,[assertion('Officina','employs','Team'),assertion('Team','capacity','7')])
    p=board.information().plan('owner','one',[a],[dict(subject='Officina',property='employs',value='?team'),dict(subject='?team',property='capacity')])
    assert p['coverage']==[True,True]
    board.security.authorize=lambda *a:False
    with pytest.raises(AccessDenied):board.information().catalog('owner','one',a)


def test_multiple_values_preserve_both_sources_under_budget(lab):
    b,board=lab
    a=put(board,[assertion('Atlas','size','12')]);z=put(board,[assertion('Atlas','size','15')])
    p=board.information().plan('owner','one',[a,z],[dict(subject='Atlas',property='size')])
    assert p['status']=='contradictory'
    assert {x['memory_id'] for x in p['evidence']}=={a,z}
    assert 'require review' in p['conflict_interpretation'] and p['sufficiency']=='not_verified'
