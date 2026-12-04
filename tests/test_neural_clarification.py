"""Natural requests, human answers, canonical provenance and safe suppression."""
import pytest
from test_neural_information import lab
from urdyn.system import AccessDenied

Q='Which method does Boreale use and what results does it produce?'


def setup(lab):
    b,board=lab;n=board.natural_information()
    context=b.add_evidence('Owner-declared shared project context')
    a=n.acquire_text('owner','one','Boreale uses Atlas.',evidence_ids=[context.evidence_id])['memory_id']
    z=n.acquire_text('owner','one','Experiment produces negative results.',evidence_ids=[context.evidence_id])['memory_id']
    service=board.clarifications();service.prepare('owner','one');service.rebuild_page('owner','one')
    return b,board,n,service,a,z


def proposal(service):
    result=service.suggest('owner','one',Q,'owner')
    assert result['plan']['coverage']==[True,False]
    assert len(result['proposals'])==1
    return result['proposals'][0]


def test_positive_human_context_improves_natural_plan_with_attribution(lab):
    b,board,n,c,a,z=setup(lab);p=proposal(c)
    shown=c.show('owner','one',p['proposal_id'])
    assert 'Atlas' in shown['question'] and 'non è documentato' in shown['question']
    before=n.ask('owner','one',Q);assert before['coverage']==[True,False]
    response=c.answer('owner','one',p['proposal_id'],shown['revision_ref'],'yes')
    after=n.ask('owner','one',Q);assert after['coverage']==[True,True]
    attribution=[i['relationship_attribution'] for i in after['evidence'] if 'relationship_attribution' in i]
    assert attribution[0]['origin']=='user_declared' and attribution[0]['evidence_id']==response['revision_ref']
    assert after['factual_admission'] is False and after['sufficiency']=='not_verified'
    # Control evidence never becomes a generic Memory retrieval hit.
    assert len(b.timeline())==2


@pytest.mark.parametrize('answer',['no','unknown','defer'])
def test_negative_unknown_and_deferral_do_not_create_support(lab,answer):
    b,board,n,c,a,z=setup(lab);p=proposal(c)
    c.answer('owner','one',p['proposal_id'],p['revision_ref'],answer)
    assert n.ask('owner','one',Q)['coverage']==[True,False]
    assert c.suggest('owner','one',Q,'owner')['clarification_status']=='already_considered'
    assert not c.pending('owner','one')['items']


def test_ignoring_question_never_blocks_read_or_acquisition(lab):
    b,board,n,c,a,z=setup(lab);proposal(c)
    assert n.ask('owner','one',Q)['coverage']==[True,False]
    n.acquire_text('owner','one','Workshop uses Tool.')
    assert len(c.pending('owner','one')['items'])==1


def test_revision_and_revocation_reject_late_answers(lab):
    b,board,n,c,a,z=setup(lab);p=proposal(c)
    b.remember('Revised result',supersedes=z)
    with pytest.raises(KeyError):c.answer('owner','one',p['proposal_id'],p['revision_ref'],'yes')
    assert not c.pending('owner','one')['items']
    board.security.authorize=lambda *a:False
    with pytest.raises(AccessDenied):c.pending('owner','one')


def test_correction_is_new_user_statement_not_source_edit(lab):
    b,board,n,c,a,z=setup(lab);p=proposal(c);original=b.get_memory(z).content
    r=c.answer('owner','one',p['proposal_id'],p['revision_ref'],'correct',correction='It refers to a different experiment.')
    assert b.get_memory(z).content==original
    assert b.get_evidence(r['revision_ref']).kind=='user_statement'
    assert n.ask('owner','one',Q)['coverage']==[True,False]


def test_reply_requires_exact_proposal_revision_and_recipient(lab):
    b,board,n,c,a,z=setup(lab);p=proposal(c)
    with pytest.raises(AccessDenied):c.show('other','one',p['proposal_id'])
    c.answer('owner','one',p['proposal_id'],p['revision_ref'],'yes')
    with pytest.raises(ValueError):c.answer('owner','one',p['proposal_id'],p['revision_ref'],'no')


def test_orphaned_canonical_response_recovers_without_duplicate(lab,monkeypatch):
    from urdyn.system.neural_index import EpisodeIndex
    b,board,n,c,a,z=setup(lab);p=proposal(c)
    original=EpisodeIndex.clarification_publish
    monkeypatch.setattr(EpisodeIndex,'clarification_publish',lambda *a,**kw:(_ for _ in ()).throw(OSError('injected after canonical commit')))
    result=c.answer('owner','one',p['proposal_id'],p['revision_ref'],'no')
    assert result['index_state']=='pending_rebuild'
    assert b.get_evidence(result['revision_ref']).kind=='user_statement'
    monkeypatch.setattr(EpisodeIndex,'clarification_publish',original)
    c.prepare('owner','one',writers_stopped=True);c.rebuild_page('owner','one')
    assert c.suggest('owner','one',Q,'owner')['clarification_status']=='already_considered'


def test_expiry_and_missing_index_leave_search_available(lab):
    import datetime as dt
    b,board,n,c,a,z=setup(lab);p=proposal(c)
    e=b.get_evidence(p['revision_ref']);c.clock=lambda:e.recorded_at+dt.timedelta(days=2)
    assert c.show('owner','one',p['proposal_id'])['state']=='expired'
    with pytest.raises(ValueError,match='expired'):c.answer('owner','one',p['proposal_id'],p['revision_ref'],'yes')
    c.neural._episode_index(b).path.unlink()
    assert n.ask('owner','one',Q)['coverage']==[True,False]


def test_unresolved_qualification_cannot_be_passed_as_context_token(lab):
    b,board=lab;n=board.natural_information()
    mid=n.acquire_text('owner','one','Boreale requires Atlas only if cold.')['memory_id']
    p=n.plan('owner','one',[mid],[dict(subject='Boreale',property='require')],conditions=['unresolved_natural_qualification'])
    assert not any(p['coverage'])


def test_backup_restore_recovers_control_evidence_and_links(lab,tmp_path):
    from urdyn.system import IntegrationAdapter
    from urdyn.system.operational import OperationalMemory,OperationalBinding
    b,board,n,c,a,z=setup(lab);p=proposal(c)
    response=c.answer('owner','one',p['proposal_id'],p['revision_ref'],'yes')
    op=OperationalMemory(board,{'one':OperationalBinding('owner','project:synthetic')})
    adapter=IntegrationAdapter(board)
    receipt=adapter.backup_operational('owner','one','owner',op,tmp_path/'backup',authorized=True,writers_stopped=True,source_reference='clarification-synthetic',policy_reference='test policy')
    restored,_,report=adapter.restore_operational(tmp_path/'backup',tmp_path/'restored',expected_manifest_sha256=receipt['manifest_sha256'],expected_source_reference='clarification-synthetic',security=board.security)
    rc=restored.clarifications();rc.prepare('owner','one');rc.rebuild_page('owner','one')
    assert report['status']=='RESTORED_AND_VERIFIED'
    after=restored.natural_information().ask('owner','one',Q)
    assert after['coverage']==[True,True]
    assert any(x.get('relationship_attribution',{}).get('evidence_id')==response['revision_ref'] for x in after['evidence'])


def test_stale_derived_queue_cannot_resurrect_rejected_link(lab,tmp_path):
    import shutil
    b,board,n,c,a,z=setup(lab);p=proposal(c)
    accepted=c.answer('owner','one',p['proposal_id'],p['revision_ref'],'yes')
    path=c.neural._episode_index(b).path;shutil.copyfile(path,tmp_path/'old.sqlite')
    c.answer('owner','one',p['proposal_id'],accepted['revision_ref'],'no')
    shutil.copyfile(tmp_path/'old.sqlite',path)
    assert n.ask('owner','one',Q)['coverage']==[True,False]


def test_two_concurrent_answers_do_not_branch_canonical_chain(lab,monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    b,board,n,c,a,z=setup(lab);p=proposal(c);barrier=threading.Barrier(2)
    original=c._load
    def loaded(*args,**kwargs):
        result=original(*args,**kwargs);barrier.wait(timeout=10);return result
    monkeypatch.setattr(c,'_load',loaded)
    def reply(value):return c.answer('owner','one',p['proposal_id'],p['revision_ref'],value)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(reply,v) for v in ('yes','no')]
        results=[f.result() for f in futures]
    assert sum('revision_ref' in r for r in results)==1
    monkeypatch.setattr(c,'_load',original)
    c.prepare('owner','one',writers_stopped=True);c.rebuild_page('owner','one')
    assert c.show('owner','one',p['proposal_id'])['state'] in ('accepted','rejected')


def test_recipient_must_have_current_endpoint_access_before_proposal(lab):
    b,board,n,c,a,z=setup(lab)
    board.security.authorize=lambda p,k,o:p=='owner' or (p=='recipient' and o=='clarify_receive')
    with pytest.raises(AccessDenied):c.suggest('owner','one',Q,'recipient')
    assert not c.pending('owner','one')['items']


def test_question_cap_and_no_shared_context_prevent_automatic_pairs(lab):
    b,board,n,c,a,z=setup(lab)
    limited=board.clarifications(max_pending=1);proposal(limited)
    assert limited.suggest('owner','one',Q,'owner')['clarification_status']=='pending_limit'
    # Ordinary acquisition never requires a queue or prompts the user.
    n.acquire_text('owner','one','Unrelated uses Another.')
    assert len(limited.pending('owner','one')['items'])==1


def test_declared_edge_is_navigable_but_disappears_after_rejection(lab):
    b,board,n,c,a,z=setup(lab);p=proposal(c)
    accepted=c.answer('owner','one',p['proposal_id'],p['revision_ref'],'yes')
    inspected=board.neural_memory().inspect('owner','one',z,depth=2)
    assert any(e['type']=='contextual_support' and e['target']['memory_id']==a and e['basis']=='user_declared' for e in inspected['relations'])
    walked=board.neural_memory().navigate('owner','one',z)
    assert a in {item['neuron_id'] for item in walked['nodes']}
    c.answer('owner','one',p['proposal_id'],accepted['revision_ref'],'no')
    assert not any(e['type']=='contextual_support' for e in board.neural_memory().inspect('owner','one',z,depth=2)['relations'])


def test_no_shared_provenance_means_no_automatic_question(lab):
    b,board=lab;n=board.natural_information()
    n.acquire_text('owner','one','Boreale uses Atlas.')
    n.acquire_text('owner','one','Experiment produces negative results.')
    c=board.clarifications();c.prepare('owner','one');c.rebuild_page('owner','one')
    result=c.suggest('owner','one',Q,'owner')
    assert result['proposals']==[] and result['clarification_status']=='ambiguous_or_no_shared_context'


def test_malformed_new_control_record_disables_links_not_normal_search(lab):
    b,board,n,c,a,z=setup(lab);p=proposal(c)
    c.answer('owner','one',p['proposal_id'],p['revision_ref'],'yes')
    b.add_evidence('{"schema":"urdyn-neural-clarification-v1"}')
    result=n.ask('owner','one',Q)
    assert result['coverage']==[True,False]


def test_response_correction_is_visible_only_to_recipient(lab):
    b,board,n,c,a,z=setup(lab);p=proposal(c)
    c.answer('owner','one',p['proposal_id'],p['revision_ref'],'correct',correction='A different experiment.')
    assert c.show('owner','one',p['proposal_id'])['correction']=='A different experiment.'
    with pytest.raises(AccessDenied):c.show('other','one',p['proposal_id'])


def test_relation_ablation_changes_only_the_declared_support(lab):
    b,board,n,c,a,z=setup(lab);p=proposal(c)
    c.answer('owner','one',p['proposal_id'],p['revision_ref'],'yes')
    control=board.natural_information(declared_relations=False).ask('owner','one',Q)
    treatment=n.ask('owner','one',Q)
    assert control['coverage']==[True,False] and treatment['coverage']==[True,True]
    assert {m.memory_id for m in b.state()}=={a,z}


def test_expired_queue_can_be_compacted_without_repeating_hypothesis(lab):
    import datetime as dt
    b,board,n,c,a,z=setup(lab);p=proposal(c);e=b.get_evidence(p['revision_ref'])
    c.clock=lambda:e.recorded_at+dt.timedelta(days=2)
    c.prepare('owner','one',writers_stopped=True);c.rebuild_page('owner','one')
    assert not c.pending('owner','one')['items']
    assert c.suggest('owner','one',Q,'owner')['clarification_status']=='already_considered'


def test_retry_same_answer_returns_same_canonical_evidence(lab):
    b,board,n,c,a,z=setup(lab);p=proposal(c)
    first=c.answer('owner','one',p['proposal_id'],p['revision_ref'],'yes')
    tail=b.evidence_tail()
    again=c.answer('owner','one',p['proposal_id'],p['revision_ref'],'yes')
    assert again['revision_ref']==first['revision_ref'] and again['idempotent_replay']
    assert b.evidence_tail()==tail


def test_obsolete_proposal_is_not_displayed_as_pending(lab):
    b,board,n,c,a,z=setup(lab);p=proposal(c)
    b.remember('Revised result',supersedes=z)
    assert c.show('owner','one',p['proposal_id'])['state']=='obsolete'
    c.prepare('owner','one',writers_stopped=True);c.rebuild_page('owner','one')
    assert not c.pending('owner','one')['items']


def test_context_confirmation_does_not_supply_another_requested_unit(lab):
    b,board=lab;n=board.natural_information();context=b.add_evidence('Shared context')
    n.acquire_text('owner','one','Boreale uses collection Atlas.',evidence_ids=[context.evidence_id])
    n.acquire_text('owner','one','Experiment contains 12 files.',evidence_ids=[context.evidence_id])
    question='Which collection does Boreale use and how many records does it contain?'
    c=board.clarifications();c.prepare('owner','one');c.rebuild_page('owner','one')
    proposal=c.suggest('owner','one',question,'owner')['proposals'][0]
    c.answer('owner','one',proposal['proposal_id'],proposal['revision_ref'],'yes')
    out=n.ask('owner','one',question,typed=True)
    assert out['coverage']==[True,False]
