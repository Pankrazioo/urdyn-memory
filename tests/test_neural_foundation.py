"""Canonical neural views, explicit history and declared episodes."""
import json
import pytest
from urdyn import Urdyn,BrainBinding,BrainRouter
from urdyn.system import Motherboard,SecurityAdapter,AccessDenied,IntegrationAdapter

@pytest.fixture
def lab(tmp_path):
    b=Urdyn.create(tmp_path/'brain','general')
    board=Motherboard(BrainRouter({'a':BrainBinding(b.urdyn_id,b.path)}),SecurityAdapter(lambda p,k,o:p=='owner' and k=='a'),tmp_path/'reviews')
    return b,board,board.neural_memory()


def test_progressive_view_and_json_preserve_unknowns(lab):
    b,board,n=lab;e=b.add_evidence('Owner said blue');m=b.remember('Prefer blue',evidence=[e])
    zero=n.inspect('owner','a',m.memory_id)
    assert 'catalog' not in zero and 'canonical' not in zero
    one=n.inspect('owner','a',m.memory_id,depth=1)
    assert one['catalog']['importance'] is None and one['catalog']['recording_reason'] is None
    three=n.inspect('owner','a',m.memory_id,depth=3)
    assert three['canonical']['content']=='Prefer blue' and three['relations'][0]['type']=='references'
    json.dumps(three,allow_nan=False)
    assert b.get_memory(m.memory_id)==m


def test_revision_currency_and_explicit_history_permission(lab):
    b,board,n=lab;a=b.remember('Use one');z=b.remember('Use two',supersedes=a.memory_id)
    with pytest.raises(KeyError):n.inspect('owner','a',a.memory_id)
    assert n.inspect('owner','a',a.memory_id,allow_history=True)['status']=='historical'
    assert n.inspect('owner','a',z.memory_id,depth=2)['relations'][0]['type']=='supersedes'
    board.security.authorize=lambda p,k,o:o=='read'
    with pytest.raises(AccessDenied):n.inspect('owner','a',a.memory_id,allow_history=True)


def test_explicit_episode_persists_without_copy_or_temporal_causality(lab):
    b,board,n=lab;a=b.remember('Tentativo fallito');z=b.remember('Corrected method',supersedes=a.memory_id)
    ep=n.episode('owner','a','Sessione di sviluppo',[z.memory_id],event_time='2026-11-16T14:00:00+01:00')
    packet=n.inspect('owner','a',ep['neuron_id'],depth=4)
    assert packet['relations'][0]['target']['memory_id']==z.memory_id
    assert packet['contextual_reconstruction']['causal_inference'] is False
    again=Motherboard(board.router,board.security,board.archive_root).neural_memory()
    assert again.inspect('owner','a',ep['neuron_id'],depth=1)['catalog']['event_time']=='2026-11-16T13:00:00+00:00'
    assert 'Corrected method' not in b.get_memory(ep['neuron_id']).content
    page=again.chronos('owner','a',limit=2)
    assert len(page['items'])==2 and page['page_full'] and not page['as_of_state_reconstruction']
    nextpage=again.chronos('owner','a',after=page['next_cursor'],limit=2)
    assert len(nextpage['items'])==1


def test_episode_retries_are_canonically_idempotent(lab):
    b,board,n=lab;m=b.remember('Decision')
    one=n.episode('owner','a','Review',[m.memory_id]);two=n.episode('owner','a','Review',[m.memory_id])
    assert one==two and len(b.timeline())==2


def test_live_denial_and_strict_consumer_contract(lab):
    b,board,n=lab;m=b.remember('Private');api=IntegrationAdapter(board)
    with pytest.raises(AccessDenied):n.inspect('other','a',m.memory_id)
    with pytest.raises(ValueError):api.inspect_neuron('owner',{'brain':'a'})
    out=api.inspect_neuron('owner',{'brain':'a','memory_id':m.memory_id,'depth':0,'allow_history':False})
    assert out['neuron_id']==m.memory_id
    board.security.authorize=lambda *a:False
    with pytest.raises(AccessDenied):api.chronos('owner',{'brain':'a','after':0,'limit':10,'recorded_before':None})


@pytest.mark.parametrize('limit',[0,257,True])
def test_bounded_reference_pages(lab,limit):
    with pytest.raises(ValueError):lab[0].memory_refs(limit=limit)


def test_map_exact_intervals_and_supersession_fail_closed(lab):
    b,board,n=lab
    text='# Manuale\n\nRequired inspection.\n\nIndependent uniform policy.'
    (b.path/'manual.md').write_text(text);b.seed(['manual.md'])
    pool=board.brain_adapter.document_candidates('owner','a','inspection')[1];ref=pool.observations[0]
    view=n.document_map('owner','a',ref)
    assert len(view['nodes'])==3
    assert [text[v['start']:v['end']] for v in view['nodes']]==['# Manuale','Required inspection.','Independent uniform policy.']
    assert view['nodes'][1]['parent']==view['nodes'][0]['map_node_id']
    assert 'chunk_id' not in view['nodes'][1]
    (b.path/'manual.md').write_text('Replacement');b.seed(['manual.md'])
    from urdyn import DocumentError
    with pytest.raises(DocumentError):n.document_map('owner','a',ref)


def test_neural_query_consults_catalog_without_promoting_inferences(lab):
    b,board,n=lab;m=b.remember('Crane inspection hypothesis',epistemic_state='inferred')
    result=n.query('owner','a','Crane inspection')
    assert result['items'][0]['neuron_id']==m.memory_id
    assert result['items'][0]['epistemic_status']=='inferred' and result['factual_admission'] is False


def test_episode_metadata_cannot_bypass_revoked_member_scope(lab):
    b,board,n=lab
    from urdyn.system.operational import OperationalMemory,OperationalBinding
    op=OperationalMemory(board,{'a':OperationalBinding('owner','project:one')})
    evidence=b.add_evidence('Declared private preference')
    rec=op.put('owner','a','owner',key='private',category='preference',value='Private blue',origin='declared',evidence_ids=[evidence.evidence_id],authorized=True)
    scoped=board.neural_memory(operational=op)
    episode=scoped.episode('owner','a','Private context',[rec['memory_id']])
    with pytest.raises(AccessDenied):n.inspect('owner','a',episode['neuron_id'],depth=0)
    op.withdraw('owner','a','owner',rec['memory_id'],reason='withdrawn',mode='delete',authorized=True)
    with pytest.raises(AccessDenied):scoped.inspect('owner','a',rec['memory_id'],allow_history=True)


def test_reference_and_inspection_do_not_use_full_timeline(lab,monkeypatch):
    b,board,n=lab;m=b.remember('Simple memory')
    monkeypatch.setattr(Urdyn,'timeline',lambda *a,**kw:pytest.fail('full timeline'))
    monkeypatch.setattr(Urdyn,'state',lambda *a,**kw:pytest.fail('full state'))
    assert b.memory_refs(limit=1)[0][1]==m.memory_id
    assert n.inspect('owner','a',m.memory_id)['neuron_id']==m.memory_id


def test_reverse_episode_context_is_canonical_and_rebuildable(lab):
    b,board,n=lab;m=b.remember('Use verified recovery',kind='decision')
    ep=n.episode('owner','a','Recovery experiment',[m.memory_id])
    result=n.inspect('owner','a',m.memory_id,depth=4)
    assert result['contextual_reconstruction']['related_episodes']['episodes'][0]['neuron_id']==ep['neuron_id']
    n._episode_index(b).path.unlink()
    assert n.episode_context('owner','a',m.memory_id)['index_state']=='absent'
    assert n.rebuild_episode_page('owner','a')['published']==1
    assert n.rebuild_episode_page('owner','a')['published']==1
    assert len(n.episode_context('owner','a',m.memory_id)['episodes'])==1


def test_index_failure_does_not_lose_canonical_episode(lab,monkeypatch):
    b,board,n=lab;m=b.remember('Decision')
    from urdyn.system.neural_index import EpisodeIndex
    monkeypatch.setattr(EpisodeIndex,'publish',lambda *a:(_ for _ in ()).throw(OSError('synthetic crash')))
    ep=n.episode('owner','a','Experiment',[m.memory_id])
    assert ep['index_state']=='pending_rebuild'
    assert b.get_memory(ep['neuron_id']) is not None


def test_episode_default_is_provisional_and_declaration_requires_host_permission(lab):
    b,board,n=lab;m=b.remember('Decision')
    ep=n.episode('owner','a','Proposed reconstruction',[m.memory_id])
    assert ep['epistemic_status']=='inferred'
    assert n.inspect('owner','a',ep['neuron_id'],depth=2)['relations'][0]['basis']=='inferred_unreviewed'
    board.security.authorize=lambda p,k,o:o in ('read','write')
    with pytest.raises(AccessDenied):n.episode('owner','a','Declared reconstruction',[m.memory_id],origin='declared')


def test_historical_members_keep_meaning_after_rebuild(lab):
    b,board,n=lab;old=b.remember('Old decision');ep=n.episode('owner','a','Original session',[old.memory_id])
    b.remember('New decision',supersedes=old.memory_id)
    n._episode_index(b).path.unlink()
    n.rebuild_episode_page('owner','a',allow_history=True)
    assert n.episode_context('owner','a',old.memory_id,allow_history=True)['episodes'][0]['neuron_id']==ep['neuron_id']


def test_selective_evidence_requires_authorized_attached_neuron(lab):
    b,board,n=lab;e=b.add_evidence('Unicode café π result');m=b.remember('Result',evidence=[e]);other=b.add_evidence('unrelated')
    read=n.evidence('owner','a',m.memory_id,e.evidence_id,offset=8,limit=6)
    assert read['text']==e.content[8:14]
    with pytest.raises(AccessDenied):n.evidence('owner','a',m.memory_id,other.evidence_id)
    with pytest.raises(ValueError):n.evidence('owner','a',m.memory_id,e.evidence_id,offset=1000)


def test_source_acquisition_builds_reconstructible_map_without_fact_promotion(lab,monkeypatch):
    b,board,n=lab;(b.path/'doc.md').write_text('# Experiment\n\nFirst paragraph.\n\nSecond paragraph.')
    receipt=n.seed_documents('owner','a',['doc.md'])[0]
    from urdyn import DocumentReference
    ref=DocumentReference.from_dict(receipt['canonical_ref'])
    assert receipt['map_state']=='available' and not b.state()
    assert n.document_map('owner','a',ref)['retrieval_profile']['index_state']=='derived_persisted'
    n._episode_index(b).path.unlink()
    assert n.document_map('owner','a',ref)['retrieval_profile']['index_state']=='derived_request_local'
    n.prepare_document_map('owner','a',ref)
    assert n.document_map('owner','a',ref)['nodes'][1]['start']==14


def test_provisional_episode_edges_require_explicit_traversal(lab):
    b,board,n=lab;m=b.remember('Decision');ep=n.episode('owner','a','Context',[m.memory_id])
    assert len(n.navigate('owner','a',ep['neuron_id'])['nodes'])==1
    walk=n.navigate('owner','a',ep['neuron_id'],include_provisional=True)
    assert len(walk['nodes'])==2 and walk['factual_admission'] is False
    bounded=n.navigate('owner','a',ep['neuron_id'],include_provisional=True,max_nodes=1)
    assert len(bounded['nodes'])==1 and bounded['truncated']


def test_foreign_brain_node_is_not_resolved(lab,tmp_path):
    b,board,n=lab;foreign=Urdyn.create(tmp_path/'foreign','general').remember('Private foreign memory')
    with pytest.raises(KeyError):n.inspect('owner','a',foreign.memory_id)


def test_corrupt_map_is_not_an_authority(lab):
    b,board,n=lab;(b.path/'doc.md').write_text('# Header\n\nCanonical paragraph.')
    from urdyn import DocumentReference
    ref=DocumentReference.from_dict(n.seed_documents('owner','a',['doc.md'])[0]['canonical_ref'])
    with n._episode_index(b).connect(write=True) as db:
        db.execute('UPDATE document_maps SET payload=?',(json.dumps({'secret':'forged metadata'}),))
    mapped=n.document_map('owner','a',ref)
    assert 'secret' not in mapped and mapped['retrieval_profile']['index_state']=='derived_request_local'


def test_policy_revocation_during_materialization_fails_closed(lab,monkeypatch):
    b,board,n=lab;m=b.remember('Private decision');original=b.get_memory
    def read(*args,**kwargs):
        value=original(*args,**kwargs);board.security.authorize=lambda *a:False
        return value
    monkeypatch.setattr(b,'get_memory',read)
    # Router may return another handle: revoke through the public class call.
    from urdyn import Urdyn
    original_class=Urdyn.get_memory
    def class_read(self,*args,**kwargs):
        value=original_class(self,*args,**kwargs);board.security.authorize=lambda *a:False
        return value
    monkeypatch.setattr(Urdyn,'get_memory',class_read)
    with pytest.raises(AccessDenied):n.inspect('owner','a',m.memory_id,depth=1)


def test_episode_admission_reserves_aggregate_read_budget(lab):
    b,board,n=lab;leaf=b.remember('Leaf').memory_id
    children=[n.episode('owner','a',f'Child {i}',[leaf])['neuron_id'] for i in range(10)]
    parents=[n.episode('owner','a',f'Parent {i}',children)['neuron_id'] for i in range(5)]
    root=n.episode('owner','a','Root',parents)['neuron_id']
    large=n.episode('owner','a','Large',[root,*parents])['neuron_id']
    assert n.inspect('owner','a',large)['status']=='current'
    before=b.memory_refs(limit=64)
    with pytest.raises(ValueError,match='bound/cycle'):
        n.episode('owner','a','Would exceed aggregate read bound',[large,root])
    assert b.memory_refs(limit=64)==before


def test_episode_admission_reserves_root_depth(lab):
    b,board,n=lab;mid=b.remember('Leaf').memory_id
    for i in range(8):mid=n.episode('owner','a',f'Depth {i}',[mid])['neuron_id']
    assert n.inspect('owner','a',mid)['status']=='current'
    before=b.memory_refs(limit=64)
    with pytest.raises(ValueError,match='bound/cycle'):
        n.episode('owner','a','Too deep',[mid])
    assert b.memory_refs(limit=64)==before


def test_reference_cursor_matches_sqlite_integer_domain(lab):
    b=lab[0];b.remember('Recorded')
    assert b.memory_refs(after=2**63-1)==()
    for cursor in (-1,True,2**63):
        with pytest.raises(ValueError,match='cursor'):b.memory_refs(after=cursor)
