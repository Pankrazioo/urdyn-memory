"""General query composes existing policies without weakening eligibility."""
import hashlib,json
from pathlib import Path
import pytest
from general_query_fixture import DATA,build_brain
from test_representation_identity import lab  # noqa: F401

@pytest.mark.parametrize('brain',['alpha','beta'])
@pytest.mark.parametrize('case',DATA['queries'],ids=lambda q:q['id'])
def test_frozen_queries(brain,case,tmp_path):
    cx,ids=build_brain(tmp_path/brain,brain)
    result=cx.query(case['text'],kinds=case.get('kinds'),include_history=case.get('include_history',False))
    errata=json.loads((Path(__file__).parent/"data/general_query_v1_errata.json").read_text())
    expected=errata["corrections"].get(case["id"],case)["admitted"]
    assert {h.memory.memory_id for h in result.hits if h.decision=='admitted'}=={ids[k] for k in expected}
    assert {ids[k] for k in case.get('candidate',[])} <= {h.memory.memory_id for h in result.hits if h.decision=='candidate'}
    assert result.brain_id==cx.urdyn_id
    assert all(h.reference.brain_id==cx.urdyn_id and h.reference.revision_id==h.memory.memory_id for h in result.hits)
    assert result.informational_completeness=='not_assessed'
    json.dumps(result.to_dict())

@pytest.mark.parametrize('kwargs',[{'text':''},{'text':None},{'text':'q','limit':True},{'text':'q','limit':0},{'text':'q','limit':1001},{'text':'q','kinds':'note'},{'text':'q','kinds':[]},{'text':'q','kinds':['unknown']},{'text':'q','include_history':1}])
def test_validation(tmp_path,kwargs):
    cx,_=build_brain(tmp_path/'b','alpha')
    with pytest.raises(ValueError):cx.query(**kwargs)

@pytest.mark.parametrize('kwargs',[{'limit':False},{'kinds':['unknown']},{'include_history':1}])
def test_invalid_arguments_do_not_plan_inference(tmp_path,monkeypatch,kwargs):
    cx,_=build_brain(tmp_path/'b','alpha')
    def unexpected_plan(*args,**kw):
        raise AssertionError('Invalid arguments must not start encoder planning')
    monkeypatch.setattr(cx,'_plan_inference',unexpected_plan)
    with pytest.raises(ValueError):cx.query('Argo runtime',**kwargs)

def test_provenance_conflicts_and_history(tmp_path):
    cx,ids=build_brain(tmp_path/'b','alpha')
    hit=cx.query('Argo runtime',kinds=['environment']).hits[0]
    assert hit.provenance==() and hit.is_current
    note=next(h for h in cx.query('Argo handbook',kinds=['note']).hits if h.memory.memory_id==ids['note'])
    assert note.conflicts and not any(h.memory.kind!='note' for h in cx.query('Argo handbook',kinds=['note']).hits)
    assert {m.memory_id for m in note.conflicts[0].participants}=={ids['note'],ids['decision']}
    source=cx.query('Argo provenance',kinds=['note']).hits[0]
    assert source.provenance[0].source_id and source.provenance[0].observation_is_current is False
    old=cx.query('discontinued bronze',kinds=['environment'],include_history=True).hits[0]
    assert not old.is_current and old.decision=='candidate'
    assert old.superseded_by[0].memory_id==ids['environment']

def test_semantic_candidates_limits_and_incomplete(tmp_path,lab):
    cx,ids=build_brain(tmp_path/'b','alpha')
    before=cx.query('tropical penguins orbit Neptune')
    assert not before.search_complete and not before.abstained
    cx.semantic_setup()
    snapshot=hashlib.sha256(cx._db_path.read_bytes()).hexdigest()
    result=cx.query('Which interpreter must execute Argo?',kinds=['environment'])
    assert any(h.memory.memory_id==ids['environment'] and h.decision=='candidate' for h in result.hits)
    assert result.search_complete and result.abstained
    short=cx.query('tropical penguins orbit Neptune',limit=1)
    assert len(short.hits)==1 and short.results_truncated and short.search_complete and short.abstained
    assert not short.query_text_truncated
    assert hashlib.sha256(cx._db_path.read_bytes()).hexdigest()==snapshot

def test_root_and_lesson_policy_parity(tmp_path,lab):
    cx,ids=build_brain(tmp_path/'b','alpha');cx.semantic_setup()
    for text in ['Argo cache','Argo migration','How should Argo migrations prevent partial updates?']:
        pre=cx.preflight(text);result=cx.query(text,kinds=['root_cause','lesson'])
        assert {h.memory.memory_id for h in result.hits if h.decision=='admitted'}=={m.memory_id for m in (*pre.root_causes,*pre.verified_lessons)}
        assert all(h.decision=='candidate' for h in result.hits if h.memory.memory_id==ids['unverified_lesson'])
