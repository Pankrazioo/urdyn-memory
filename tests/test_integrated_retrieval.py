"""Contract tests use deterministic synthetic vectors, not MiniLM quality claims."""
import json
import pytest
from test_neural_information import lab
from test_operational_semantic import prepared
from test_memory_consolidation import put,context
from urdyn.system import AccessDenied


def story(lab,monkeypatch):
    assets,service,root,_,calls=prepared(lab,monkeypatch)
    reason=put(assets,'reason','The old vessel fractured.','rationale',relations=[dict(kind='motivated_by',target=root['memory_id'],certainty='declared')])
    correction=put(assets,'correction','Avoid freezing the samples.','correction',relations=[dict(kind='corrects',target=root['memory_id'],certainty='declared')])
    noise=put(assets,'noise','Cafeteria roster for next month.','task',relations=[dict(kind='related_to',target=root['memory_id'],certainty='declared')])
    hypothesis=put(assets,'hypothesis','A new vessel might work.','result',origin='hypothesis',relations=[dict(kind='depends_on',target=root['memory_id'],certainty='hypothesis')])
    for r in [reason,correction,noise,hypothesis]:service.prepare('owner','one',dict(memory_id=r['memory_id']))
    codec=service._codec(assets[0]);original=codec[0].embed
    def embed(model,texts):
        if texts==['unmatched']:
            import numpy as np
            return np.array([[-1.,0.]],dtype=np.float32)
        return original(model,texts)
    codec[0].embed=embed
    return assets,service,root,reason,correction,noise,hypothesis


def test_real_navigation_adds_complements_and_selection_rejects_weak_links(lab,monkeypatch):
    assets,service,root,reason,correction,noise,hypothesis=story(lab,monkeypatch)
    expanded=context(assets,task='cold',mode='expanded');integrated=context(assets,task='cold',mode='integrated')
    ids=lambda out:{i['memory_id'] for i in out['items']}
    assert noise['memory_id'] in ids(expanded) and noise['memory_id'] not in ids(integrated)
    assert {root['memory_id'],reason['memory_id'],correction['memory_id']}<=ids(integrated)
    assert hypothesis['memory_id'] not in ids(integrated)
    assert integrated['navigation_retrieval']['policy_rejected']>=1 and not integrated['factual_admission']
    assert next(i for i in integrated['items'] if i['memory_id']==reason['memory_id'])['relevance']['navigation']['complement']


def test_no_matching_seed_does_not_expand_project(lab,monkeypatch):
    assets,*_=story(lab,monkeypatch)
    out=context(assets,task='unmatched',mode='integrated')
    assert not out['items'] and out['navigation_retrieval']['successful_inspections']==0
    assert out['task_status']=='no_matching_candidates' and out['sufficiency']=='not_verified'


def test_unavailable_encoder_fallback_is_declared(lab,monkeypatch):
    assets,service,*_=story(lab,monkeypatch);monkeypatch.setattr(service,'_codec',lambda h:None)
    out=context(assets,task='refrigeration unit',mode='integrated')
    assert out['items'] and out['semantic_retrieval']['fallback_used'] and out['context_insufficient']


def test_cross_project_support_never_consumes_budget_or_leaks_refs(lab,monkeypatch):
    assets,service,root,*_=story(lab,monkeypatch);brain,board,api=assets;e=brain.add_evidence('Other project')
    other=api.put('owner','one','owner',key='private',category='activity',value='PRIVATE-SENTINEL',origin='inferred',authorized=True,evidence_ids=[e.evidence_id],organization=dict(project='Other',role='task'))
    r=api.put('owner','one','owner',key='cross',category='activity',value='Refrigeration unit.',origin='inferred',authorized=True,evidence_ids=[e.evidence_id],support_ids=[other['memory_id']],organization=dict(project='Harbor',role='decision'))
    service.prepare('owner','one',dict(memory_id=r['memory_id']))
    from urdyn.system.neural import NeuralMemory
    original=NeuralMemory.inspect;visited=[]
    def inspect(self,p,b,mid,**kw):visited.append(mid);return original(self,p,b,mid,**kw)
    monkeypatch.setattr(NeuralMemory,'inspect',inspect)
    out=context(assets,task='cold',mode='integrated');wire=json.dumps(out)
    assert other['memory_id'] not in visited and other['memory_id'] not in wire and 'PRIVATE-SENTINEL' not in wire


def test_revision_and_revocation_revalidated(lab,monkeypatch):
    assets,service,root,reason,*_=story(lab,monkeypatch)
    put(assets,'reason','Superseded by a different procedure.','rationale',expected_revision=reason['memory_id'])
    out=context(assets,task='cold',mode='integrated')
    assert reason['memory_id'] not in {i['memory_id'] for i in out['items']} and out['context_insufficient']
    assets[1].security.authorize=lambda *a:False
    with pytest.raises(AccessDenied):context(assets,task='cold',mode='integrated')


def test_important_unrelated_record_is_reserved_without_becoming_an_answer(lab,monkeypatch):
    assets,*_=story(lab,monkeypatch);critical=put(assets,'critical','Preserve the recovery archive.','constraint',importance='critical')
    out=context(assets,task='unmatched',mode='integrated')
    assert {i['memory_id'] for i in out['items']}=={critical['memory_id']}
    assert out['task_status']=='no_matching_candidates' and out['important_omitted']==0


def test_budget_and_no_encoder_under_canonical_lock(lab,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from urdyn._lifecycle import lifecycle
    assets,service,*_=story(lab,monkeypatch);codec=service._codec(assets[0]);original=codec[0].embed
    def embed(model,texts):
        def lock():
            with lifecycle(assets[0].path):return True
        with ThreadPoolExecutor(max_workers=1) as pool:assert pool.submit(lock).result(timeout=2)
        return original(model,texts)
    codec[0].embed=embed
    out=context(assets,task='cold',mode='integrated',budget=4000)
    assert len(json.dumps(out,ensure_ascii=False,sort_keys=True,separators=(',',':')))==out['used']<=4000


def test_inventory_does_not_run_semantics_or_navigation(lab,monkeypatch):
    assets,service,*_=story(lab,monkeypatch)
    monkeypatch.setattr(service,'_codec',lambda h:pytest.fail('inventory loaded encoder'))
    from urdyn.system.neural import NeuralMemory
    monkeypatch.setattr(NeuralMemory,'navigate',lambda *a,**k:pytest.fail('inventory navigation'))
    assert context(assets,mode='integrated')['task_status']=='not_requested'


def test_seed_cap_and_navigation_failure_are_explicit(lab,monkeypatch):
    assets,*_=story(lab,monkeypatch)
    out=context(assets,task='Harbor',mode='integrated')
    assert out['navigation_retrieval']['seeds_omitted']>0 and out['context_insufficient']
    from urdyn.system.neural import NeuralMemory
    def unavailable(*a,**kw):raise RuntimeError('PRIVATE PATH')
    monkeypatch.setattr(NeuralMemory,'navigate',unavailable)
    out=context(assets,task='cold',mode='integrated')
    assert out['items'] and out['context_insufficient'] and not out['navigation_retrieval']['navigation_complete']
    assert 'PRIVATE PATH' not in json.dumps(out)


def test_restore_rebuild_preserves_selected_context(lab,monkeypatch,tmp_path):
    from urdyn.system import IntegrationAdapter
    assets,service,*_=story(lab,monkeypatch);brain,board,api=assets
    before=context(assets,task='cold',mode='integrated');adapter=IntegrationAdapter(board)
    snap=adapter.backup_operational('owner','one','owner',api,tmp_path/'backup',authorized=True,writers_stopped=True,source_reference='integrated1',policy_reference='synthetic')
    rb,op,_=adapter.restore_operational(tmp_path/'backup',tmp_path/'restore',expected_manifest_sha256=snap['manifest_sha256'],expected_source_reference='integrated1',security=board.security)
    restored=rb.brain_adapter.open('owner','one','read');new_service=rb.semantic_engine.project_token_index(rb,op)
    monkeypatch.setattr(new_service,'_codec',lambda h:service._codec(brain))
    rb.prepare_project_semantics('owner','one','owner','project:harbor','Harbor',op)
    after=context((restored,rb,op),task='cold',mode='integrated')
    assert before['items']==after['items']


def test_native_host_pool_is_applied_before_fanout(lab,monkeypatch):
    from test_memory_consolidation import operational
    assets=operational(lab);brain,board,api=assets;target=put(assets,'target','Selected target.','decision')
    e=brain.add_evidence('Other project')
    foreign=api.put('owner','one','owner',key='foreign',category='activity',value='PRIVATE',origin='inferred',evidence_ids=[e.evidence_id],authorized=True,organization=dict(project='Other',role='task'))
    root=api.put('owner','one','owner',key='root',category='activity',value='Root.',origin='inferred',evidence_ids=[e.evidence_id],authorized=True,
        support_ids=[foreign['memory_id'],target['memory_id']],organization=dict(project='Harbor',role='task'))
    neural=board.neural_memory(operational=api)
    out=neural.navigate('reader','one',root['memory_id'],fanout=1,allowed_memory_ids=[root['memory_id'],target['memory_id']])
    assert {i['neuron_id'] for i in out['nodes']}=={root['memory_id'],target['memory_id']}
    assert foreign['memory_id'] not in json.dumps(out)
