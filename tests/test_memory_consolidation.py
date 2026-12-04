"""Frozen acceptance requirements for canonical-first memory consolidation."""
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
import pytest
from test_neural_information import lab
from urdyn.system import AccessDenied, IntegrationAdapter, Motherboard
from urdyn.system.operational import OperationalBinding, OperationalMemory


def broken(*args, **kwargs):
    raise RuntimeError('injected extractor failure')


def test_canonical_survives_extractor_failure_and_bounded_repair(lab, monkeypatch):
    brain, board = lab
    service = board.incremental_information(semantic_candidates=False)
    original = service._extract
    monkeypatch.setattr(service, '_extract', broken)
    receipt = service.acquire_text('owner', 'one', 'Harbor uses instrument Prism.')
    assert brain.get_memory(receipt['memory_id']).content == 'Harbor uses instrument Prism.'
    assert receipt['index_state'] == 'pending_rebuild'
    monkeypatch.setattr(service, '_extract', original)
    assert service.rebuild_page('owner', 'one')['prepared'] == 1
    monkeypatch.setattr(service, '_extract', broken)
    assert service.ask('owner', 'one', 'Which instrument does Harbor use?')['coverage'] == [True]


def test_persisted_catalog_avoids_all_extraction_in_ask(lab, monkeypatch):
    _, board = lab
    service = board.incremental_information(semantic_candidates=False)
    service.acquire_text('owner', 'one', 'Harbor uses instrument Prism. Prism requires procedure Delta.')
    before = service.ask('owner', 'one', 'Which instrument does Harbor use and which procedure does it require?')
    monkeypatch.setattr(service, '_extract', broken)
    after = service.ask('owner', 'one', 'Which instrument does Harbor use and which procedure does it require?')
    assert before == after and after['coverage'] == [True, True]


@pytest.mark.parametrize('fault', ['checksum', 'brain', 'digest', 'recipe', 'span'])
def test_corrupt_catalog_never_supplies_support(lab, monkeypatch, fault):
    brain, board = lab
    service = board.incremental_information(semantic_candidates=False)
    mid = service.acquire_text('owner', 'one', 'Harbor uses instrument Prism.')['memory_id']
    index = service.neural._episode_index(brain)
    with index.connect(write=True) as db:
        raw = db.execute('SELECT payload FROM natural_catalogs WHERE memory_id=?', (mid,)).fetchone()[0]
        data = json.loads(raw)
        if fault == 'brain': data['brain_id'] = 'foreign'
        if fault == 'digest': data['canonical_sha256'] = 'wrong'
        if fault == 'recipe': data['catalog_recipe'] = 'obsolete'
        if fault == 'span': data['facets'][0]['roles']['subject'] = [-1, 500]
        raw = json.dumps(data)
        checksum = 'wrong' if fault == 'checksum' else hashlib.sha256(raw.encode()).hexdigest()
        db.execute('UPDATE natural_catalogs SET payload=?,checksum=? WHERE memory_id=?', (raw, checksum, mid))
    monkeypatch.setattr(service, '_extract', broken)
    with pytest.raises(RuntimeError): service.catalog('owner', 'one', mid)


def test_old_revision_and_live_revocation_precede_cache(lab):
    brain, board = lab
    service = board.incremental_information(semantic_candidates=False)
    mid = service.acquire_text('owner', 'one', 'Harbor uses instrument Prism.')['memory_id']
    brain.remember('Harbor uses instrument Lens.', supersedes=mid)
    with pytest.raises(KeyError): service.catalog('owner', 'one', mid)
    board.security.authorize = lambda *args: False
    with pytest.raises(AccessDenied): service.catalog('owner', 'one', mid)


def operational(lab):
    brain, board = lab
    api = OperationalMemory(board, {'one': OperationalBinding('owner', 'project:harbor', kind='project', readers=('reader',))})
    return brain, board, api


def put(assets, key, value, role, *, relations=(), importance='normal', origin='declared', status='open', expected_revision=None):
    brain, _, api = assets
    evidence = brain.add_evidence('Synthetic declared source: ' + key, kind='user_statement')
    return api.put('owner', 'one', 'owner', key=key, category='decision' if role=='decision' else 'constraint' if role=='constraint' else 'activity',
        value=value, origin=origin, evidence_ids=[evidence.evidence_id], authorized=True,
        expected_revision=expected_revision,
        organization=dict(project='Harbor', role=role, status=status, entities=['Prism'], cues=['safe transfer'],
                          relations=list(relations), importance=importance))


def context(assets, **kwargs):
    _, board, api = assets
    return board.project_context('reader', 'one', 'owner', 'project:harbor', 'Harbor', api, **kwargs)


def test_associative_context_keeps_rationale_importance_and_uncertainty(lab):
    assets = operational(lab)
    reason = put(assets, 'reason', 'Observed corruption under the previous transport.', 'rationale')
    decision = put(assets, 'decision', 'Retain the bounded local protocol.', 'decision',
                   relations=[dict(kind='motivated_by', target=reason['memory_id'], certainty='declared')])
    important = put(assets, 'constraint', 'Keep the recovery archive.', 'constraint', importance='critical')
    hypothesis = put(assets, 'hypothesis', 'A different codec might help.', 'result', origin='hypothesis')
    result = context(assets, task='safe transfer', mode='union')
    ids = {item['memory_id'] for item in result['items']}
    assert {reason['memory_id'], decision['memory_id'], important['memory_id'], hypothesis['memory_id']} <= ids
    assert result['factual_admission'] is False
    assert next(i for i in result['items'] if i['memory_id']==hypothesis['memory_id'])['epistemic_state']=='inferred'
    assert any(r['kind']=='motivated_by' for r in result['relations'])
    assert context(assets, task='a question with no known cue', mode='associative')['important_omitted'] == 0


def test_project_index_fallback_revision_and_no_foreign_brain(lab, tmp_path):
    assets = operational(lab)
    old = put(assets, 'task', 'Perform the initial check.', 'task')
    new = put(assets, 'task', 'Verification completed.', 'task', status='completed', expected_revision=old['memory_id'])
    result = context(assets)
    assert old['memory_id'] not in {i['memory_id'] for i in result['items']}
    assert new['memory_id'] in {i['memory_id'] for i in result['items']}
    brain, board, api = assets
    index = board.neural_memory(operational=api)._episode_index(brain)
    index.path.unlink()
    assert {i['memory_id'] for i in context(assets)['items']} == {new['memory_id']}
    assert context(assets)['navigation_state'] == 'canonical_fallback'
    board.security.authorize = lambda *args: False
    with pytest.raises(AccessDenied): context(assets)


def test_explicit_importance_cannot_be_claimed_by_nonowner(lab):
    assets = operational(lab)
    brain, _, api = assets
    evidence = brain.add_evidence('Tool proposal')
    with pytest.raises(ValueError):
        api.put('reader', 'one', 'owner', key='forged', category='activity', value='x', origin='inferred',
                evidence_ids=[evidence.evidence_id], authorized=True,
                organization=dict(project='Harbor', role='task', importance='critical'))


def test_uncertain_relation_remains_unverified_and_no_bare_action_on_missing_reason(lab):
    assets = operational(lab)
    reason = put(assets, 'reason', 'An uncertain explanation.', 'rationale', origin='hypothesis')
    put(assets, 'decision', 'Try a different transport.', 'decision',
        relations=[dict(kind='motivated_by', target=reason['memory_id'], certainty='hypothesis')])
    result = context(assets)
    assert result['relations'][0]['certainty'] == 'hypothesis'
    assets[2].withdraw('owner', 'one', 'owner', reason['memory_id'], reason='Not established', authorized=True)
    result = context(assets)
    assert result['context_insufficient'] and not result['relations']


def test_concurrent_correction_restart_and_restore(lab, tmp_path):
    assets = operational(lab)
    old = put(assets, 'task', 'Run verification.', 'task')
    def update(i):
        try:return put(assets, 'task', 'Completed '+str(i), 'task', status='completed', expected_revision=old['memory_id'])
        except ValueError:return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(x is not None for x in pool.map(update, range(2))) == 1
    brain, board, api = assets
    restarted = Motherboard(board.router, board.security, board.archive_root)
    again = OperationalMemory(restarted, api.bindings)
    before = context((brain, restarted, again))
    integration = IntegrationAdapter(board)
    snapshot = integration.backup_operational('owner','one','owner',api,tmp_path/'backup',authorized=True,
        writers_stopped=True,source_reference='test-consolidation',policy_reference='synthetic')
    rb, ra, _ = integration.restore_operational(tmp_path/'backup',tmp_path/'restore',
        expected_manifest_sha256=snapshot['manifest_sha256'],expected_source_reference='test-consolidation',security=board.security)
    after = context((brain,rb,ra))
    assert before['items'] == after['items']


@pytest.mark.parametrize('failure', [TypeError, RuntimeError, OSError])
def test_arbitrary_extractor_failures_are_deferred(lab, monkeypatch, failure):
    brain, board = lab
    service=board.incremental_information(semantic_candidates=False)
    def fail(*args):raise failure('injected')
    monkeypatch.setattr(service,'_extract',fail)
    receipt=service.acquire_text('owner','one','A canonically valid original.')
    assert receipt['index_state']=='pending_rebuild'
    assert brain.get_memory(receipt['memory_id']).content=='A canonically valid original.'


def test_extractor_bound_is_not_a_canonical_admission_bound(lab):
    brain,board=lab
    original='z'*65537
    receipt=board.incremental_information().acquire_text('owner','one',original)
    assert receipt['catalog'] is None and receipt['index_state']=='pending_rebuild'
    assert brain.get_memory(receipt['memory_id']).content==original


def test_associative_map_loads_only_matching_group_and_important(lab,monkeypatch):
    assets=operational(lab)
    hit=put(assets,'hit','The bounded receiver is retained.','decision')
    brain,board,api=assets
    evidence=brain.add_evidence('Noise')
    noise=api.put('owner','one','owner',key='noise',category='activity',value='Other material.',origin='declared',evidence_ids=[evidence.evidence_id],authorized=True,
        organization=dict(project='Harbor',role='task',cues=['unrelated words']))
    original=brain.get_memory;calls=[]
    def tracked(mid,**kw):calls.append(mid);return original(mid,**kw)
    # Router creates fresh handles; track the public method across those handles.
    from urdyn import Urdyn
    method=Urdyn.get_memory
    def tracked_class(self,mid,**kw):calls.append(mid);return method(self,mid,**kw)
    monkeypatch.setattr(Urdyn,'get_memory',tracked_class)
    result=context(assets,task='safe transfer',mode='associative')
    assert {i['memory_id'] for i in result['items']}=={hit['memory_id']}
    assert noise['memory_id'] not in calls


def test_missing_cue_posting_and_map_row_fall_back_without_losing_importance(lab):
    assets=operational(lab)
    record=put(assets,'critical','Retain the archive.','constraint',importance='critical')
    brain,board,api=assets;index=board.neural_memory(operational=api)._episode_index(brain)
    with index.connect(write=True) as db:db.execute('DELETE FROM operational_cues')
    result=context(assets,task='safe transfer',mode='associative')
    assert result['navigation_state']=='canonical_fallback'
    assert record['memory_id'] in {i['memory_id'] for i in result['items']}
    with index.connect(write=True) as db:db.execute('DELETE FROM operational_navigation')
    assert context(assets)['navigation_state']=='canonical_fallback'


def test_foreign_brain_does_not_change_context_or_metadata(lab,tmp_path):
    from urdyn import Urdyn,BrainBinding,BrainRouter
    assets=operational(lab);put(assets,'task','Run the check.','task')
    before=context(assets)
    foreign=Urdyn.create(tmp_path/'foreign','general')
    foreign.remember('Secret project Harbor safe transfer critical decision.')
    board=assets[1]
    board.router=BrainRouter({'one':BrainBinding(assets[0].urdyn_id,assets[0].path),'foreign':BrainBinding(foreign.urdyn_id,foreign.path)})
    board.brain_adapter.router=board.router
    board.security.authorize=lambda p,b,o:b=='one'
    assert context(assets)==before
    with pytest.raises(AccessDenied):board.query('reader','foreign','Secret')


def test_important_budget_omission_is_explicit(lab):
    assets=operational(lab)
    put(assets,'critical','x'*3500,'constraint',importance='critical')
    put(assets,'ordinary','safe transfer','task')
    packet=context(assets,task='safe transfer',budget=1500)
    assert packet['important_omitted']==1 and packet['context_insufficient']
    assert len(json.dumps(packet,ensure_ascii=False,sort_keys=True,separators=(',',':')))==packet['used']<=1500


def test_failed_navigation_publication_preserves_record_and_read_fallback(lab,monkeypatch):
    import urdyn.system.consolidation as service
    assets=operational(lab)
    monkeypatch.setattr(service,'publish',broken)
    receipt=put(assets,'decision','Keep the local protocol.','decision')
    assert receipt['consolidation_state']=='pending_rebuild'
    assert assets[0].get_memory(receipt['memory_id'])
    assert context(assets)['items'][0]['memory_id']==receipt['memory_id']


def test_neuron_exposes_explicit_relationship_and_provisional_gate(lab):
    assets=operational(lab)
    reason=put(assets,'reason','Possible explanation.','rationale',origin='hypothesis')
    decision=put(assets,'decision','Try a different transport.','decision',importance='important',
        relations=[dict(kind='motivated_by',target=reason['memory_id'],certainty='hypothesis')])
    neural=assets[1].neural_memory(operational=assets[2])
    node=neural.inspect('reader','one',decision['memory_id'],depth=2)
    assert node['catalog']['importance_basis']=='explicit_owner_declaration'
    assert any(r['basis']=='inferred_unreviewed' for r in node['relations'])
    assert len(neural.navigate('reader','one',decision['memory_id'])['nodes'])==1


def test_skipping_rebuild_page_cannot_advance_completeness_watermark(lab):
    from urdyn.system.consolidation import rebuild_page,index_for,binding_key
    assets=operational(lab);brain,_,api=assets
    brain.remember('Earlier unrelated original.')
    rebuild_page(api,'owner','one','owner',after=100000,limit=1)
    with index_for(api,brain).connect() as db:
        assert db.execute('SELECT cursor FROM navigation_progress WHERE binding=?',(binding_key(api.bindings['one']),)).fetchone() is None


def test_natural_repair_rechecks_revocation_before_receipt(lab,monkeypatch):
    brain,board=lab;service=board.incremental_information(semantic_candidates=False)
    brain.remember('Harbor uses instrument Prism.')
    original=service._publish_catalog
    def publish_then_revoke(*args):
        result=original(*args);board.security.authorize=lambda *a:False;return result
    monkeypatch.setattr(service,'_publish_catalog',publish_then_revoke)
    with pytest.raises(AccessDenied):service.rebuild_page('owner','one')


def test_navigation_repair_requires_read_not_only_write(lab):
    from urdyn.system.consolidation import rebuild_page
    assets=operational(lab);put(assets,'task','Run verification.','task')
    assets[1].security.authorize=lambda p,b,o:o=='write'
    with pytest.raises(AccessDenied):rebuild_page(assets[2],'owner','one','owner')


def test_missing_map_row_is_not_hidden_by_a_later_publication(lab):
    assets=operational(lab)
    important=put(assets,'critical','Preserve the archive.','constraint',importance='critical')
    from urdyn.system.consolidation import index_for
    with index_for(assets[2],assets[0]).connect(write=True) as db:
        db.execute('DELETE FROM operational_navigation WHERE memory_id=?',(important['memory_id'],))
    put(assets,'later','An unrelated later task.','task')
    assert important['memory_id'] in {i['memory_id'] for i in context(assets)['items']}


def test_corrupt_project_routing_cannot_hide_important_memory(lab):
    assets=operational(lab)
    important=put(assets,'critical','Preserve the archive.','constraint',importance='critical')
    from urdyn.system.consolidation import index_for
    with index_for(assets[2],assets[0]).connect(write=True) as db:
        db.execute('UPDATE operational_navigation SET project=? WHERE memory_id=?',('wrong',important['memory_id']))
    assert important['memory_id'] in {i['memory_id'] for i in context(assets)['items']}
