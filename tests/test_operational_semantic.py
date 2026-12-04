"""Contract tests use synthetic vectors; real MiniLM quality is measured separately."""
import json
from concurrent.futures import ThreadPoolExecutor
import pytest
from test_neural_information import lab
from test_memory_consolidation import operational,put,context
from test_token_index import fake_codec
from urdyn.system import AccessDenied


def prepared(lab,monkeypatch):
    assets=operational(lab);brain,board,api=assets
    target=put(assets,'refrigeration','The refrigeration unit preserves the samples.','decision')
    literal=put(assets,'literal','Cold is mentioned in this unrelated glossary.','result')
    service=board.semantic_engine.project_token_index(board,api)
    codec=fake_codec();calls=[]
    def embed(model,texts):
        import numpy as np
        calls.extend(texts)
        return np.array([[1.,0.] if any(x in t.casefold() for x in ['cold','refrigeration']) else [0.,1.] for t in texts],dtype=np.float32)
    codec[0].embed=embed
    monkeypatch.setattr(service,'_codec',lambda h:codec)
    for record in [target,literal]:service.prepare('owner','one',dict(memory_id=record['memory_id']))
    calls.clear()
    return assets,service,target,literal,calls


def test_hybrid_queries_semantics_even_with_literal_hit(lab,monkeypatch):
    assets,service,target,literal,calls=prepared(lab,monkeypatch)
    old=context(assets,task='cold',mode='union')
    assert target['memory_id'] not in {i['memory_id'] for i in old['items']}
    out=context(assets,task='cold',mode='hybrid')
    assert {i['memory_id'] for i in out['items']}=={target['memory_id'],literal['memory_id']}
    assert calls==['cold'] and out['semantic_retrieval']['index_coverage_complete']
    assert out['factual_admission'] is False and out['sufficiency']=='not_verified'
    assert not out['relations']


def test_missing_preparation_is_explicit_not_complete(lab,monkeypatch):
    assets,service,target,literal,calls=prepared(lab,monkeypatch)
    put(assets,'new','A newly recorded exception.','constraint')
    out=context(assets,task='cold',mode='hybrid')
    assert not out['semantic_retrieval']['index_coverage_complete']
    assert out['semantic_retrieval']['requested_origins']==3
    assert out['semantic_retrieval']['prepared_origins']==2 and out['context_insufficient']


def test_partial_semantic_index_keeps_lexical_fallback(lab,monkeypatch):
    assets,service,_,_,_=prepared(lab,monkeypatch)
    new=put(assets,'new','Cold exception not prepared yet.','constraint')
    out=context(assets,task='cold',mode='semantic')
    assert new['memory_id'] in {i['memory_id'] for i in out['items']}
    assert out['semantic_retrieval']['fallback_used']


def test_missing_encoder_falls_back_without_core_query(lab,monkeypatch):
    assets,service,_,literal,_=prepared(lab,monkeypatch)
    monkeypatch.setattr(service,'_codec',lambda h:None)
    from urdyn import Urdyn
    monkeypatch.setattr(Urdyn,'query',lambda *a,**kw:pytest.fail('implicit Core semantic refresh'))
    out=context(assets,task='cold',mode='semantic')
    assert literal['memory_id'] in {i['memory_id'] for i in out['items']}
    assert out['semantic_retrieval']['fallback_used'] and out['context_insufficient']


def test_other_project_corrupt_vectors_do_not_influence_results(lab,monkeypatch):
    assets,service,target,literal,calls=prepared(lab,monkeypatch)
    before=context(assets,task='cold',mode='hybrid')
    brain,board,api=assets;e=brain.add_evidence('Other project statement')
    foreign=api.put('owner','one','owner',key='foreign',category='activity',value='cold private',origin='inferred',evidence_ids=[e.evidence_id],authorized=True,
        organization=dict(project='Other',role='task'))
    service.prepare('owner','one',dict(memory_id=foreign['memory_id']))
    with service._index(brain).connect(write=True) as db:
        db.execute('UPDATE token_origins SET codec=? WHERE origin_id=?',('malformed','memory:'+foreign['memory_id']))
    after=context(assets,task='cold',mode='hybrid')
    assert after==before


def test_revision_and_revocation_never_reuse_stale_results(lab,monkeypatch):
    assets,service,target,literal,calls=prepared(lab,monkeypatch)
    put(assets,'refrigeration','The procedure is withdrawn.','decision',expected_revision=target['memory_id'])
    result=context(assets,task='cold',mode='hybrid')
    assert target['memory_id'] not in {i['memory_id'] for i in result['items']}
    assert not result['semantic_retrieval']['index_coverage_complete']
    assets[1].security.authorize=lambda *a:False
    with pytest.raises(AccessDenied):context(assets,task='cold',mode='hybrid')


def test_encoder_is_outside_canonical_lifecycle_lock(lab,monkeypatch):
    assets,service,_,_,_=prepared(lab,monkeypatch)
    codec=service._codec(assets[0]);original=codec[0].embed
    def check(model,texts):
        from urdyn._lifecycle import lifecycle
        def acquire():
            with lifecycle(assets[0].path):return True
        with ThreadPoolExecutor(max_workers=1) as pool:assert pool.submit(acquire).result(timeout=2)
        return original(model,texts)
    codec[0].embed=check
    assert context(assets,task='cold',mode='hybrid')['items']


def test_context_inventory_does_not_load_encoder(lab,monkeypatch):
    assets,service,_,_,_=prepared(lab,monkeypatch)
    monkeypatch.setattr(service,'_codec',lambda h:pytest.fail('inventory loaded encoder'))
    assert len(context(assets,mode='hybrid')['items'])==2


def test_revocation_during_query_refuses_entire_response(lab,monkeypatch):
    assets,service,_,_,_=prepared(lab,monkeypatch);codec=service._codec(assets[0]);original=codec[0].embed
    def revoke(model,texts):
        value=original(model,texts);assets[1].security.authorize=lambda *a:False;return value
    codec[0].embed=revoke
    with pytest.raises(AccessDenied):context(assets,task='cold',mode='hybrid')


def test_queries_reuse_service_without_sharing_request_diagnostics(lab,monkeypatch):
    assets,service,target,literal,calls=prepared(lab,monkeypatch)
    assert assets[1].semantic_engine.project_token_index(assets[1],assets[2]) is service
    with ThreadPoolExecutor(max_workers=2) as pool:
        a,b=list(pool.map(lambda task:context(assets,task=task,mode='semantic'),['cold','unmatched']))
    assert a['semantic_retrieval']['seed_candidates']==2
    assert b['semantic_retrieval']['seed_candidates']==0


def test_scoped_queue_does_not_claim_unrelated_jobs(lab,monkeypatch):
    assets,service,target,literal,calls=prepared(lab,monkeypatch)
    service.enqueue('owner','one',dict(memory_id=target['memory_id']))
    service.enqueue('owner','one',dict(memory_id=literal['memory_id']))
    result=service.process_jobs('owner','one',memory_ids=[target['memory_id']],max_jobs=1)
    assert result['processed'][0]['state']=='ready'
    with service._index(assets[0]).connect() as db:
        assert db.execute('SELECT state FROM token_jobs WHERE origin_id=?',('memory:'+literal['memory_id'],)).fetchone()[0]=='pending'


def test_corruption_is_not_silent_semantic_partial_success(lab,monkeypatch):
    assets,service,target,_,_=prepared(lab,monkeypatch)
    with service._index(assets[0]).connect(write=True) as db:
        db.execute('UPDATE token_windows SET checksum=? WHERE origin_id=?',('wrong','memory:'+target['memory_id']))
    result=context(assets,task='cold',mode='hybrid')
    assert result['semantic_retrieval']['state']=='deferred'
    assert result['semantic_retrieval']['fallback_used'] and result['context_insufficient']


def test_semantic_profile_keeps_budget_and_conditions(lab,monkeypatch):
    assets,service,_,_,_=prepared(lab,monkeypatch)
    out=context(assets,task='cold',mode='hybrid',budget=2000)
    assert len(json.dumps(out,sort_keys=True,ensure_ascii=False,separators=(',',':')))==out['used']<=2000
    assert out['omitted'] and out['context_insufficient']


def test_restore_declares_missing_index_and_rebuilds_without_canonical_change(lab,tmp_path,monkeypatch):
    import hashlib
    from urdyn.system import IntegrationAdapter
    assets,service,_,_,_=prepared(lab,monkeypatch)
    brain,board,api=assets
    before=context(assets,task='cold',mode='hybrid')
    integration=IntegrationAdapter(board)
    snapshot=integration.backup_operational('owner','one','owner',api,tmp_path/'snapshot',authorized=True,
        writers_stopped=True,source_reference='semantic-contract',policy_reference='synthetic')
    restored,op,_=integration.restore_operational(tmp_path/'snapshot',tmp_path/'restored',expected_manifest_sha256=snapshot['manifest_sha256'],
        expected_source_reference='semantic-contract',security=board.security)
    new=context((brain,restored,op),task='cold',mode='hybrid')
    assert new['semantic_retrieval']['fallback_used'] and new['context_insufficient']
    target=restored.brain_adapter.open('owner','one','read');db=target.path/'.urdyn/memory.db'
    digest=hashlib.sha256(db.read_bytes()).hexdigest()
    new_service=restored.semantic_engine.project_token_index(restored,op)
    monkeypatch.setattr(new_service,'_codec',lambda h:service._codec(brain))
    page=restored.prepare_project_semantics('owner','one','owner','project:harbor','Harbor',op)
    assert page['scheduled']==2 and all(p['state']=='ready' for p in page['processed'])
    after=context((brain,restored,op),task='cold',mode='hybrid')
    assert before['items']==after['items'] and after['semantic_retrieval']['index_coverage_complete']
    assert hashlib.sha256(db.read_bytes()).hexdigest()==digest


def test_host_maintenance_skips_foreign_project(lab,monkeypatch):
    assets,service,target,literal,calls=prepared(lab,monkeypatch)
    brain,board,api=assets;e=brain.add_evidence('Foreign project')
    foreign=api.put('owner','one','owner',key='foreign',category='activity',value='cold',origin='inferred',evidence_ids=[e.evidence_id],authorized=True,
        organization=dict(project='Other',role='task'))
    page=board.prepare_project_semantics('owner','one','owner','project:harbor','Harbor',api)
    assert page['scheduled']==2
    assert service.state('owner','one',dict(memory_id=foreign['memory_id']))['state']=='deferred'
