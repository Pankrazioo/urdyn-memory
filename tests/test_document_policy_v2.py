"""Canonical invariants and discriminating v2 regressions, lexical execution."""
import dataclasses
import json
import pytest
from urdyn import Urdyn,BrainRouter,BrainBinding,DocumentError
from urdyn.system import Motherboard,SecurityAdapter,AccessDenied,IntegrationAdapter
from urdyn.system.document_candidates import collect_candidates
from urdyn.system.passage_policy import select,encode,POLICIES


def setup(tmp_path,body=None):
    b=Urdyn.create(tmp_path/'brain','general')
    body=body or ('Crane brake may be bypassed only on the isolated test stand.\n\n'
        'Crane brake must not be bypassed above occupied work areas.\n\n'
        +'Archive paper notice. '*90)
    (b.path/'record.md').write_text(body);b.seed(['record.md'])
    s=Motherboard(BrainRouter({'a':BrainBinding(b.urdyn_id,b.path)}),
        SecurityAdapter(lambda p,br,op:p=='reader' and br=='a' and op=='read'),tmp_path/'reviews')
    return b,s


@pytest.mark.parametrize('policy',POLICIES)
@pytest.mark.parametrize('budget',[1,900,2000,4000,16000])
def test_exact_budget_and_contrast_identity(tmp_path,policy,budget):
    b,s=setup(tmp_path);before=b.context('Crane brake',budget=4000)
    r=s.document_context_v2('reader','a','Crane brake',budget=budget,policy_id=policy)
    assert r['used']<=budget
    assert r['used']==(len(encode(r['context'])) if r['context'] is not None else 0)
    if r['context']:
        for item in r['context']['items']:
            from urdyn import DocumentReference
            ref=DocumentReference.from_dict(item['reference'])
            assert b.read_document(ref).text==item['text']
    assert before==b.context('Crane brake',budget=4000)
    assert not b.state()


def test_zero_overlap_neighbor_enumerated_without_admission_change(tmp_path):
    b,s=setup(tmp_path,'Crane calibration uses fixture Z-9.\n\nIt requires dry nitrogen.\n\n'+'Archive notice. '*100)
    old=b.inspect_documents('Crane calibration',brain_id=b.urdyn_id)
    pool=collect_candidates(b,'Crane calibration')
    rescued=[p for p in pool.passages if p.text=='It requires dry nitrogen.']
    assert rescued and rescued[0].legacy_position is None
    assert all(c.reference!=rescued[0].reference for c in old.candidates)
    assert all(p.reference.source_id==old.candidates[0].reference.source_id for p in pool.passages)


def test_same_text_different_offsets_remain_distinct(tmp_path):
    b,s=setup(tmp_path,'Tern locked.\n\nTern locked.\n\n'+'Archive notice. '*110)
    r=s.document_context_v2('reader','a','Tern locked',policy_id='p0-fit-v1')
    refs=[i['reference'] for i in r['context']['items'] if i['text']=='Tern locked.']
    assert len(refs)==2 and refs[0]['start']!=refs[1]['start']


def test_mutation_after_selection_fails_closed(tmp_path):
    b,s=setup(tmp_path)
    def mutate(stage):
        (b.path/'record.md').write_text('Crane brake replacement rule.');b.seed(['record.md'])
    with pytest.raises(DocumentError) as e:
        s.document_context_v2('reader','a','Crane brake',observer=mutate)
    assert e.value.code=='not_current'


def test_revoked_policy_before_emission(tmp_path):
    _,s=setup(tmp_path)
    with pytest.raises(AccessDenied):
        s.document_context_v2('reader','a','Crane brake',observer=lambda _:setattr(s.security,'authorize',lambda *a:False))


def test_denied_before_retrieval_and_strict_protocol(tmp_path,monkeypatch):
    _,s=setup(tmp_path)
    monkeypatch.setattr(Urdyn,'_gather_experience',lambda *a:pytest.fail('retrieval before authorization'))
    with pytest.raises(AccessDenied):s.document_context_v2('stranger','a','Crane brake')
    with pytest.raises(ValueError):IntegrationAdapter(s).document_context_v2('reader',{'brain':'a'})


def test_shortlist_bound_declares_incomplete(tmp_path):
    b,_=setup(tmp_path,'\n\n'.join(f'Crane brake operation {i}.' for i in range(270)))
    pool=collect_candidates(b,'Crane brake')
    assert len(pool.passages)==256 and pool.excluded_by_cap==14
    assert not pool.enumeration_complete and 'candidate_cap' in pool.work_limit_reasons


def test_wrong_brain_in_pure_selector(tmp_path):
    b,_=setup(tmp_path);pool=collect_candidates(b,'Crane brake')
    with pytest.raises(ValueError,match='wrong Brain'):select('Crane',pool.passages,'another',4000)


def test_aster_literal_render_and_common_budget(tmp_path,monkeypatch):
    from test_document_consultation import setup_case,CASES
    b,_=setup_case(tmp_path/'aster',monkeypatch,CASES[0])
    board=Motherboard(BrainRouter({'a':BrainBinding(b.urdyn_id,b.path)}),
        SecurityAdapter(lambda *a:True),tmp_path/'reviews')
    r=board.document_context_v2('reader','a',CASES[0]['query'],policy_id='p2-hybrid-v1',budget=4000)
    texts=[i['text'] for i in r['context']['items']]
    assert any(CASES[0]['gold_facts'][0] in text for text in texts)
    assert sum('maintenance inventory' in text for text in texts)<=1
    assert r['used']==len(encode(r['context']))<=4000


def test_source_not_admitted_is_not_rescued(tmp_path):
    b,s=setup(tmp_path,'Unrelated orchid exhibition botanical varieties and painted cabinets.')
    pool=collect_candidates(b,'Crane brake safety torque')
    assert not pool.passages and not pool.observations


def test_forged_offset_and_observation_rejected(tmp_path,monkeypatch):
    b,s=setup(tmp_path)
    original=s.brain_adapter.document_candidates
    def forged(*a,**kw):
        handle,pool=original(*a,**kw);p=pool.passages[0]
        p=dataclasses.replace(p,reference=dataclasses.replace(p.reference,start=p.reference.start+1))
        return handle,dataclasses.replace(pool,passages=(p,*pool.passages[1:]))
    monkeypatch.setattr(s.brain_adapter,'document_candidates',forged)
    with pytest.raises(DocumentError):s.document_context_v2('reader','a','Crane brake',policy_id='p0-fit-v1')


def test_request_local_resolution_matches_public_reads(tmp_path,monkeypatch):
    import urdyn.system.document_context as composer
    b,s=setup(tmp_path,'Tern locked.\n\nTern locked.\n\n'+'Archive notice. '*110)
    original=composer.chunk_evidence;calls=[]
    def counted(evidence):calls.append(evidence.evidence_id);return original(evidence)
    monkeypatch.setattr(composer,'chunk_evidence',counted)
    first=s.document_context_v2('reader','a','Tern locked',policy_id='p0-fit-v1')
    assert len(calls)==1
    from urdyn import DocumentReference
    for item in first['context']['items']:
        assert b.read_document(DocumentReference.from_dict(item['reference'])).text==item['text']
    second=s.document_context_v2('reader','a','Tern locked',policy_id='p0-fit-v1')
    assert len(calls)==2 and first['context']==second['context']


def test_partial_semantic_index_never_claims_complete_retrieval(tmp_path,monkeypatch):
    from urdyn._semantic_store import SemanticState
    b,s=setup(tmp_path)
    original=Urdyn._gather_experience
    state=[SemanticState('ready',indexed=1)]
    monkeypatch.setattr(Urdyn,'_gather_experience',lambda self,task:
        dataclasses.replace(original(self,task),retrieval=state[0]))
    full=collect_candidates(b,'Crane brake')
    state[0]=SemanticState('stale',detail='refresh_failed',missing=1,indexed=1)
    partial=collect_candidates(b,'Crane brake')
    assert full.passages==partial.passages # diagnostics fix, no ranking tuning
    assert partial.enumeration_complete and partial.missing_channels==()
    result=s.document_context_v2('reader','a','Crane brake')
    assert result['retrieval_complete'] is False
    assert 'semantic_index_partial' in result['diagnostics']['work_limit_reasons']


@pytest.mark.parametrize('semantic_only_source',[False,True])
def test_late_semantic_failure_discards_partial_pass(tmp_path,monkeypatch,semantic_only_source):
    from urdyn._semantic_store import SemanticState
    from urdyn._workspace import _SEMANTIC_CALL,_note_semantic_failure
    body='Unrelated orchid exhibition botanical varieties.' if semantic_only_source else None
    b,s=setup(tmp_path,body);original=Urdyn._gather_experience;passes=[]
    def gather(self,task):
        material=original(self,task);outcome=_SEMANTIC_CALL.get()
        assert outcome is not None
        passes.append(outcome.forced is not None)
        state=outcome.forced or SemanticState('ready',indexed=1)
        if outcome.forced is None:outcome.prepared=state
        return dataclasses.replace(material,retrieval=state)
    def semantic(self,*args,**kw):
        if _SEMANTIC_CALL.get().forced is not None:return frozenset(),{}
        eid=kw['current_source_evidence'][0][1].evidence_id
        _note_semantic_failure(RuntimeError('controlled late query failure'))
        return frozenset((eid,)),{eid+'#0':.9}
    monkeypatch.setattr(Urdyn,'_gather_experience',gather)
    monkeypatch.setattr(Urdyn,'_context_evidence_semantic_admitted',semantic)
    result=s.document_context_v2('reader','a','Crane brake',policy_id='p0-fit-v1')
    assert passes==[False,True]
    assert result['retrieval_complete'] is False
    assert 'semantic' in result['diagnostics']['missing_channels']
    if semantic_only_source:assert result['context']['items']==[]
    else:assert result['context']['items']
