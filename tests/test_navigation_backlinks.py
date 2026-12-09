"""Typed incoming navigation, forward priority and canonical authorization."""
import json
import pytest
from test_neural_information import lab
from test_memory_consolidation import operational,put
from urdyn.system import AccessDenied


def link(assets,key,target,kind='related_to',certainty='declared'):
    return put(assets,key,'Synthetic '+key,'result',origin='hypothesis' if certainty=='hypothesis' else 'declared',relations=[dict(kind=kind,target=target['memory_id'],certainty=certainty)])


def ids(result):return [node['neuron_id'] for node in result['nodes']]


def test_typed_backlink_beats_hub_creation_order(lab):
    assets=operational(lab);anchor=put(assets,'anchor','Anchor','decision')
    for i in range(5):link(assets,'decoy'+str(i),anchor)
    complement=link(assets,'correction',anchor,'corrects')
    neural=assets[1].neural_memory(operational=assets[2])
    assert ids(neural.navigate('reader','one',anchor['memory_id'],max_nodes=2))==[anchor['memory_id']]
    for mode in ['blt','bltf']:
        walk=neural.navigate('reader','one',anchor['memory_id'],mode=mode,max_nodes=2)
        assert ids(walk)==[anchor['memory_id'],complement['memory_id']]
        assert walk['truncated'] and not walk['factual_admission']


def test_bltf_keeps_forward_chain_ahead_of_incoming_hops(lab):
    assets=operational(lab);leaf=put(assets,'leaf','Leaf','task');middle=link(assets,'middle',leaf,'depends_on');root=link(assets,'root',middle,'depends_on')
    link(assets,'backlink',root,'corrects');neural=assets[1].neural_memory(operational=assets[2])
    bfs=neural.navigate('reader','one',root['memory_id'],max_nodes=3,max_depth=3)
    blt=neural.navigate('reader','one',root['memory_id'],mode='blt',max_nodes=3,max_depth=3)
    bltf=neural.navigate('reader','one',root['memory_id'],mode='bltf',max_nodes=3,max_depth=3)
    assert ids(bfs)==ids(bltf)==[root['memory_id'],middle['memory_id'],leaf['memory_id']]
    assert leaf['memory_id'] not in ids(blt)  # Preserve the negative comparison.


def test_provisional_links_need_explicit_inclusion(lab):
    assets=operational(lab);root=put(assets,'root','Root','decision');hypothesis=link(assets,'uncertain',root,'motivated_by','hypothesis')
    neural=assets[1].neural_memory(operational=assets[2])
    for mode in ['blt','bltf']:
        assert hypothesis['memory_id'] not in ids(neural.navigate('reader','one',root['memory_id'],mode=mode))
        walked=neural.navigate('reader','one',root['memory_id'],mode=mode,include_provisional=True)
        assert hypothesis['memory_id'] in ids(walked)
        assert next(n for n in walked['nodes'] if n['neuron_id']==hypothesis['memory_id'])['epistemic_status']=='inferred'


def test_incoming_ignores_other_project_and_withdrawn_revision(lab):
    assets=operational(lab);brain,board,api=assets;root=put(assets,'root','Root','decision');old=link(assets,'result',root,'result_of')
    put(assets,'result','No current relation.','result',expected_revision=old['memory_id'])
    neural=board.neural_memory(operational=api)
    before=neural.navigate('reader','one',root['memory_id'],mode='bltf')
    assert ids(before)==[root['memory_id']]
    e=brain.add_evidence('Other project')
    api.put('owner','one','owner',key='foreign',category='activity',value='PRIVATE-SENTINEL',origin='inferred',evidence_ids=[e.evidence_id],authorized=True,
        organization=dict(project='Other',role='task'))
    after=neural.navigate('reader','one',root['memory_id'],mode='bltf')
    assert ids(after)==ids(before) and 'PRIVATE-SENTINEL' not in json.dumps(after)


@pytest.mark.parametrize('fault',['missing','corrupt','unpublished'])
def test_backlinks_recover_from_derivative_failure(lab,fault):
    assets=operational(lab);brain,board,api=assets;root=put(assets,'root','Root','decision');child=link(assets,'reason',root,'motivated_by')
    neural=board.neural_memory(operational=api);index=neural._episode_index(brain)
    if fault=='missing':index.path.unlink()
    elif fault=='corrupt':
        with index.connect(write=True) as db:db.execute('DELETE FROM operational_incoming WHERE source=?',(child['memory_id'],))
    else:
        # A normal public canonical write can leave a valid metadata prefix.
        m=brain.get_memory(child['memory_id']);record=json.loads(m.content);record['key']='late';record['record_id']='a'*32
        extra=brain.remember(json.dumps(record,sort_keys=True,separators=(',',':')),epistemic_state=m.epistemic_state,evidence=[brain.get_evidence(m.evidence_ids[0])])
    walked=neural.navigate('reader','one',root['memory_id'],mode='bltf')
    assert child['memory_id'] in ids(walked)
    if fault=='unpublished':assert extra.memory_id in ids(walked)
    else:assert 'fallback' in walked['incoming_index_state']


def test_backlink_path_does_not_call_records_and_rechecks_grants(lab,monkeypatch):
    assets=operational(lab);root=put(assets,'root','Root','decision');child=link(assets,'reason',root,'motivated_by')
    brain,board,api=assets;neural=board.neural_memory(operational=api)
    monkeypatch.setattr(api,'records',lambda *a,**k:pytest.fail('unbounded client records fallback'))
    assert child['memory_id'] in ids(neural.navigate('reader','one',root['memory_id'],mode='bltf'))
    board.security.authorize=lambda *a:False
    with pytest.raises(AccessDenied):neural.navigate('reader','one',root['memory_id'],mode='bltf')


def test_read_snapshot_is_not_reused_across_requests(lab,monkeypatch):
    assets=operational(lab);root=put(assets,'root','Root','decision');child=link(assets,'reason',root,'motivated_by')
    brain,board,api=assets;neural=board.neural_memory(operational=api)
    assert child['memory_id'] in ids(neural.navigate('reader','one',root['memory_id'],mode='bltf'))
    api.withdraw('owner','one','owner',child['memory_id'],reason='Synthetic revocation',authorized=True)
    assert child['memory_id'] not in ids(neural.navigate('reader','one',root['memory_id'],mode='bltf'))


def test_walk_materializes_current_once_and_preserves_standalone_view(lab,monkeypatch):
    assets=operational(lab);root=put(assets,'root','Root','decision');link(assets,'reason',root,'motivated_by')
    brain,board,api=assets;neural=board.neural_memory(operational=api)
    from urdyn.system.operational_view import OperationalView
    original=OperationalView.current;calls=[]
    def current(self,*a,**kw):calls.append(1);return original(self,*a,**kw)
    monkeypatch.setattr(OperationalView,'current',current)
    standalone=neural.inspect('reader','one',root['memory_id'],depth=2)
    # One walk brings the current records up to date once, not once per node.
    calls.clear();walk=neural.navigate('reader','one',root['memory_id'],mode='bltf');assert len(calls)==1
    assert walk['nodes'][0]==standalone


def test_foreign_brain_posting_cannot_influence_visible_metadata(lab,tmp_path):
    from urdyn import Urdyn
    assets=operational(lab);brain,board,api=assets;root=put(assets,'root','Root','decision');link(assets,'reason',root,'motivated_by')
    neural=board.neural_memory(operational=api);before=neural.navigate('reader','one',root['memory_id'],mode='bltf')
    foreign=Urdyn.create(tmp_path/'foreign','general').remember('PRIVATE-OTHER-SCOPE')
    with neural._episode_index(brain).connect(write=True) as db:
        bk,pk=db.execute('SELECT binding,project FROM operational_navigation WHERE memory_id=?',(root['memory_id'],)).fetchone()
        db.execute('INSERT INTO operational_incoming VALUES (?,?,?,?,?,?,?)',(bk,pk,foreign.memory_id,root['memory_id'],'corrects','declared',0))
    after=neural.navigate('reader','one',root['memory_id'],mode='bltf')
    assert after==before and foreign.memory_id not in json.dumps(after)


def test_reentrant_withdrawal_invalidates_current_snapshot(lab,monkeypatch):
    assets=operational(lab);brain,board,api=assets;target=put(assets,'target','Withdraw me.','decision');root=link(assets,'root',target,'depends_on')
    neural=board.neural_memory(operational=api);original=neural.inspect;done=[]
    def inspect(principal,brain,mid,**kw):
        result=original(principal,brain,mid,**kw)
        if not done:
            done.append(True);api.withdraw('owner','one','owner',target['memory_id'],reason='Synthetic reentrant revocation',authorized=True)
        return result
    monkeypatch.setattr(neural,'inspect',inspect)
    result=neural.navigate('reader','one',root['memory_id'])
    assert ids(result)==[root['memory_id']] and not result['navigation_complete']
    assert target['memory_id'] not in json.dumps(result)


def test_revocation_during_materialization_refuses_response(lab,monkeypatch):
    assets=operational(lab);brain,board,api=assets;root=put(assets,'root','Root','decision');link(assets,'reason',root,'motivated_by')
    neural=board.neural_memory(operational=api);original=neural.inspect
    def revoked(*args,**kw):
        value=original(*args,**kw);board.security.authorize=lambda *a:False;return value
    monkeypatch.setattr(neural,'inspect',revoked)
    with pytest.raises(AccessDenied):neural.navigate('reader','one',root['memory_id'],mode='bltf')


def test_parallel_requests_do_not_share_state_or_permissions(lab,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    assets=operational(lab);brain,board,api=assets;root=put(assets,'root','Root','decision');link(assets,'reason',root,'motivated_by')
    from urdyn.system.operational_view import OperationalView
    neural=board.neural_memory(operational=api);original=OperationalView.current;calls=[]
    def current(self,*a,**kw):calls.append(1);return original(self,*a,**kw)
    monkeypatch.setattr(OperationalView,'current',current)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:neural.navigate('reader','one',root['memory_id'],mode='bltf'),range(2)))
    # Each request brings the shared records up to date itself; no permission is kept.
    assert results[0]==results[1] and len(calls)==2
    with pytest.raises(AccessDenied):neural.navigate('unknown','one',root['memory_id'],mode='bltf')


def test_restore_rebuild_uses_same_canonical_relations(lab,tmp_path):
    import hashlib
    from urdyn.system import IntegrationAdapter
    assets=operational(lab);brain,board,api=assets;root=put(assets,'root','Root','decision');link(assets,'reason',root,'motivated_by')
    before=board.neural_memory(operational=api).navigate('reader','one',root['memory_id'],mode='bltf')
    integration=IntegrationAdapter(board);snap=integration.backup_operational('owner','one','owner',api,tmp_path/'backup',authorized=True,
        writers_stopped=True,source_reference='navigation1',policy_reference='synthetic')
    rb,op,_=integration.restore_operational(tmp_path/'backup',tmp_path/'restored',expected_manifest_sha256=snap['manifest_sha256'],
        expected_source_reference='navigation1',security=board.security)
    neural=rb.neural_memory(operational=op);fallback=neural.navigate('reader','one',root['memory_id'],mode='bltf')
    assert ids(fallback)==ids(before) and 'fallback' in fallback['incoming_index_state']
    handle=rb.brain_adapter.open('owner','one','read');db=handle.path/'.urdyn/memory.db';digest=hashlib.sha256(db.read_bytes()).hexdigest()
    neural.rebuild_incoming_page('owner','one')
    rebuilt=neural.navigate('reader','one',root['memory_id'],mode='bltf')
    assert ids(rebuilt)==ids(before) and rebuilt['incoming_index_state']=='persisted_validated'
    assert digest==hashlib.sha256(db.read_bytes()).hexdigest()


def test_integration_exposes_same_opt_in_path(lab):
    from urdyn.system import IntegrationAdapter
    assets=operational(lab);root=put(assets,'root','Root','decision');child=link(assets,'reason',root,'motivated_by')
    adapter=IntegrationAdapter(assets[1]);request=dict(brain='one',memory_id=root['memory_id'],mode='bltf')
    assert child['memory_id'] in ids(adapter.navigate_neurons('reader',request,operational=assets[2]))
    with pytest.raises(ValueError):adapter.navigate_neurons('reader',dict(request,principal='owner'),operational=assets[2])


def test_wrong_operational_scope_is_not_admitted(lab):
    from urdyn.system.operational import OperationalMemory,OperationalBinding
    assets=operational(lab);root=put(assets,'root','Root','decision')
    wrong=OperationalMemory(assets[1],{'one':OperationalBinding('owner','project:other',kind='project',readers=('reader',))})
    with pytest.raises(ValueError):assets[1].neural_memory(operational=wrong).navigate('reader','one',root['memory_id'],mode='bltf')


def test_same_thread_storage_replacement_refuses_snapshot(lab,tmp_path,monkeypatch):
    import shutil
    assets=operational(lab);brain,board,api=assets;root=put(assets,'root','Root','decision')
    replacement=tmp_path/'replacement';shutil.copytree(brain.path,replacement)
    neural=board.neural_memory(operational=api);original=neural.inspect
    def replace(*args,**kw):
        value=original(*args,**kw);brain.path.rename(tmp_path/'previous');replacement.rename(brain.path);return value
    monkeypatch.setattr(neural,'inspect',replace)
    with pytest.raises(ValueError,match='storage changed'):neural.navigate('reader','one',root['memory_id'])
