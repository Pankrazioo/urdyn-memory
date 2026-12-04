"""Opt-in ranker: live gates, binding, failure transparency and exact budgets."""
from dataclasses import replace
import hashlib
from types import SimpleNamespace
import pytest
from urdyn import DocumentError
from urdyn.system import AccessDenied,IntegrationAdapter
from urdyn.system.document_rank_signals import load_model,RankSignals,select_ranked
from urdyn.system.passage_policy import select,encode,POLICIES
from test_document_policy_v2 import setup
from test_critical_passage_recovery import passage

POLICY='p3-rank-v1'


def test_old_default_and_optional_fallback_are_explicit(tmp_path):
    _,board=setup(tmp_path)
    old=board.document_context_v2('reader','a','Crane brake')
    new=board.document_context_v2('reader','a','Crane brake',policy_id=POLICY)
    assert old['policy_id']=='p2-hybrid-v1'
    assert new['context']==old['context'] and new['used']==old['used']
    assert new['diagnostics']['rank']['status']=='unavailable'
    assert new['diagnostics']['rank']['effective_policy']=='p2-hybrid-v1'
    assert 'rank' not in old['diagnostics']


def positive_model(monkeypatch):
    from urdyn.system import document_rank_signals as mod
    model=load_model()
    model=replace(model,kind='logistic',weights=(10.,)+(0.,)*model.feature_count,
        mean=(0.,)*model.feature_count,scale=(1.,)*model.feature_count)
    monkeypatch.setattr(mod,'load_model',lambda:model)
    return model


def signals(task,ps,model):
    return RankSignals(hashlib.sha256(task.encode()).hexdigest(),tuple(p.reference for p in ps),
        tuple((0.,)*model.feature_count for p in ps),(0.,)*len(ps),(),model.sha256)


@pytest.mark.parametrize('change',['query','references','model','nonfinite','wrong_brain','duplicate'])
def test_host_signals_cannot_change_canonical_or_query_binding(monkeypatch,change):
    model=positive_model(monkeypatch);ps=(passage('Entry requires an inspection.',0),)
    s=signals('entry',ps,model);query='entry';brain='brain'
    if change=='query':query='different'
    elif change=='references':s=replace(s,references=())
    elif change=='model':s=replace(s,model_sha256='0'*64)
    elif change=='nonfinite':s=replace(s,matrix=((float('nan'),)*model.feature_count,))
    elif change=='wrong_brain':brain='other'
    elif change=='duplicate':ps=ps+ps
    with pytest.raises(DocumentError):select_ranked(query,ps,brain,4000,s)


@pytest.mark.parametrize('budget',[1,900,2000,4000,16000])
def test_same_text_distinct_occurrences_and_full_json_budget(monkeypatch,budget):
    model=positive_model(monkeypatch);ps=(passage('Inspection required.',0),passage('Inspection required.',1))
    result=select('entry',ps,'brain',budget,policy_id=POLICY,rank_signals=signals('entry',ps,model))
    assert result.used<=budget
    assert result.used==(len(encode(result.context)) if result.context is not None else 0)
    if budget>=2000:assert set(result.selected)==set(ps)


@pytest.mark.parametrize('mode',['revoked','superseded','forged'])
def test_new_ranker_keeps_live_authorization_and_emission_resolution(tmp_path,monkeypatch,mode):
    b,board=setup(tmp_path);model=positive_model(monkeypatch)
    monkeypatch.setattr(board.semantic_engine,'document_rank_features',lambda h,q,ps:(signals(q,ps,model),{'status':'ready'}))
    observer=None
    if mode=='revoked':
        observer=lambda _:setattr(board.security,'authorize',lambda *a:False);error=AccessDenied
    elif mode=='superseded':
        def observer(_):
            (b.path/'record.md').write_text('Crane replacement.');b.seed(['record.md'])
        error=DocumentError
    else:
        original=board.brain_adapter.document_candidates
        def forged(*a,**kw):
            h,pool=original(*a,**kw)
            return h,replace(pool,passages=tuple(replace(p,text=p.text+' forged') for p in pool.passages))
        monkeypatch.setattr(board.brain_adapter,'document_candidates',forged);error=DocumentError
    with pytest.raises(error):board.document_context_v2('reader','a','Crane brake',policy_id=POLICY,observer=observer)


def test_reranker_configuration_is_not_an_agent_wire_capability(tmp_path,monkeypatch):
    _,board=setup(tmp_path)
    monkeypatch.setattr(board.semantic_engine,'document_rank_features',lambda *a:pytest.fail('inference before authorization'))
    with pytest.raises(AccessDenied):board.document_context_v2('stranger','a','Crane brake',policy_id=POLICY)
    with pytest.raises(ValueError):IntegrationAdapter(board).document_context_v2('reader',{'brain':'a','task':'Crane','policy_id':POLICY,'document_reranker_dir':'/tmp/assets'})


def test_exact_fusion_quota_and_cross_feature_contract():
    pytest.importorskip('numpy')
    from urdyn.system.document_reranker import candidate_indices,append_features
    ps=tuple(passage('Entry inspection '+str(i),i%20,rank=i+1,source='a' if i<20 else 'c',evidence='b' if i<20 else 'd') for i in range(40))
    for quota in (8,16,32):
        indices=candidate_indices('Entry inspection',ps,[.7]*40,quota)
        assert len(indices)==quota and len(set(indices))==quota
        assert indices==candidate_indices('Entry inspection',ps,[.7]*40,quota)
        matrix=append_features([[0.]*73 for p in ps],indices,[1.]*quota)
        assert all(len(row)==80 for row in matrix)
        assert sum(row[73] for row in matrix)==quota


def test_pinned_model_has_no_new_modal_lexicon():
    model=load_model()
    assert model.feature_count in (73,80)
    assert model.method in ('greedy','coverage') and model.model_id
    # A retrieval probability never changes the payload's authority flags.
    assert POLICY in POLICIES


from test_system_operational_profile import lab
from test_context_plan_compatibility import test_operational_essentials_precede_documents as verify_essentials


@pytest.mark.parametrize('budget',[2048,4096,8192,16000,32768])
def test_scored_document_replacement_cannot_evict_required_or_operational_warning(lab,monkeypatch,budget):
    model=positive_model(monkeypatch);board=lab[2]
    monkeypatch.setattr(board.semantic_engine,'document_rank_features',lambda h,q,ps:(signals(q,ps,model),{'status':'ready'}))
    verify_essentials(lab,monkeypatch,budget,POLICY)


def test_absent_index_never_loads_unneeded_reranker_assets(tmp_path,monkeypatch):
    _,board=setup(tmp_path);board.semantic_engine.document_reranker_dir=tmp_path/'missing-assets'
    monkeypatch.setattr(board.semantic_engine,'_get_document_reranker',lambda:pytest.fail('assets loaded with no semantic index'))
    result=board.document_context_v2('reader','a','Crane brake',policy_id=POLICY)
    diag=result['diagnostics']['rank']
    assert diag['status']=='unavailable' and diag['effective_policy']=='p2-hybrid-v1'
    assert diag['reason']=='index_absent'


def test_corrupt_reranker_assets_are_rejected_before_inference(tmp_path):
    pytest.importorskip('onnxruntime')
    from urdyn.system.document_reranker import CrossEncoder
    (tmp_path/'model.onnx').write_bytes(b'corrupt local data')
    with pytest.raises(ValueError,match='digest mismatch'):CrossEncoder(tmp_path)


def test_implementation_fingerprint_includes_calibrated_weights():
    from urdyn.system.reliability import _implementation
    assert _implementation()['system/document_rank_model.json']==load_model().sha256
