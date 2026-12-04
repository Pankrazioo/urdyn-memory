"""Selection priorities are distinct from epistemic labels and guard validity."""
import pytest
from urdyn.system import IntegrationAdapter,AccessDenied
from test_system_operational_profile import lab,put,experience


def ask(lab,monkeypatch,scores,*,budget=4400,observer=None,tags=()):
 _,_,board,api=lab
 def query(*a,**kw):return dict(canonical=dict(hits=[dict(memory=dict(memory_id=mid)) for mid in scores],search_complete=True,incomplete_reasons=[]),neuron_status='available',associations=[],neuron_queries=[])
 monkeypatch.setattr(board,'query',query)
 monkeypatch.setattr(board.semantic_engine,'operational_candidates',lambda _: {mid:dict(score=s,channel='test_relevance') for mid,s in scores.items()})
 return IntegrationAdapter(board).contextual_memory('alice',dict(brain='personal',owner='alice',scope='project:one',task='priority test',budget=budget,tags=list(tags)),api,observer=observer)


def setup_decision(lab):
 r=put(lab,key='rule',category='constraint',required=True,required_authorized=True)
 d=put(lab,key='choice',category='decision',value='Current decision '+('x'*700))
 h=put(lab,key='guess',category='competence',value='Tentative idea '+('x'*700),origin='hypothesis')
 return r,d,h


def test_current_decision_not_lost_to_lower_relevance_hypothesis(lab,monkeypatch):
 r,d,h=setup_decision(lab);trace=[]
 p=ask(lab,monkeypatch,{d['memory_id']:.7,h['memory_id']:.6},observer=trace.append)
 ids={i['memory_id'] for i in p['items']}
 assert ids=={r['memory_id'],d['memory_id']} and p['omitted']==1
 rows={x['memory_id']:x for x in trace[0]['records']}
 assert trace[0]['budget']==4400 and rows[d['memory_id']]['category']=='decision' and rows[d['memory_id']]['version']==1
 assert rows[h['memory_id']]['outcome']=='budget' and rows[d['memory_id']]['admitted']
 assert rows[h['memory_id']]['dimensions']['reliability']=='hypothesis'
 assert not p['composition_complete'] and not p['context_insufficient'] and p['essential_omitted']==0


def test_hypothesis_directly_relevant_to_task_can_still_win(lab,monkeypatch):
 r,d,h=setup_decision(lab)
 p=ask(lab,monkeypatch,{d['memory_id']:.3,h['memory_id']:.95})
 ids={i['memory_id'] for i in p['items']}
 assert ids=={r['memory_id'],h['memory_id']}
 i=next(i for i in p['items'] if i['memory_id']==h['memory_id'])
 assert i['level']=='WARNING' and i['epistemic_state']=='inferred'


def test_low_relevance_action_blocker_is_preserved(lab,monkeypatch):
 r,d,h=setup_decision(lab)
 w=put(lab,key='method',category='procedure',value='Method '+('x'*700),conditions=['production'])
 p=ask(lab,monkeypatch,{d['memory_id']:.95,w['memory_id']:.2})
 ids={i['memory_id'] for i in p['items']}
 assert w['memory_id'] in ids and d['memory_id'] not in ids
 i=next(i for i in p['items'] if i['memory_id']==w['memory_id'])
 assert i['level']=='WARNING' and i['condition_issues']['missing_conditions']==['production']


def test_required_cannot_fit_discloses_insufficiency(lab,monkeypatch):
 r=put(lab,category='constraint',required=True,required_authorized=True,value='x'*2000)
 p=ask(lab,monkeypatch,{},budget=1024)
 assert p['items']==[] and p['required_omitted']==p['essential_omitted']==p['omitted']==1
 assert p['truncated'] and p['context_insufficient'] and not p['composition_complete']


def test_confirmed_profile_is_not_behind_unrelated_decision(lab,monkeypatch):
 r,d,h=setup_decision(lab);profile=put(lab,key='layout',category='preference',value='Confirmed preference '+('x'*700));trace=[]
 p=ask(lab,monkeypatch,{profile['memory_id']:.9,d['memory_id']:.3},observer=trace.append)
 assert profile['memory_id'] in {i['memory_id'] for i in p['items']}
 row=next(x for x in trace[0]['records'] if x['memory_id']==profile['memory_id'])
 assert row['dimensions']['importance']=='not_asserted' and row['dimensions']['profile_declared_confirmed']


def test_conflict_unit_keeps_diagnostics_when_only_part_fits(lab,monkeypatch):
 b=lab[0];r=put(lab,key='rule',category='constraint',required=True,required_authorized=True)
 a=put(lab,key='method',category='procedure',value='Method '+('x'*700));z=put(lab,key='counter',category='procedure',value='Counter '+('x'*700))
 ms={m.memory_id:m for m in b.state()};b.record_conflict(ms[a['memory_id']],ms[z['memory_id']]);trace=[]
 p=ask(lab,monkeypatch,{a['memory_id']:.8,z['memory_id']:.7},observer=trace.append)
 assert p['essential_omitted']==1 and p['context_insufficient'] and p['truncated']
 methods=[i for i in p['items'] if i['category']=='procedure']
 assert len(methods)==1 and methods[0]['level']=='WARNING' and methods[0]['conflicts_with']
 assert any(not unit['complete'] and len(unit['members'])==2 for unit in trace[0]['units'])
 assert len(trace[0]['relations'])==1


def test_related_decision_does_not_travel_without_its_warning(lab,monkeypatch):
 w=put(lab,key='method',category='procedure',value='x'*2500,conditions=['production'])
 d=put(lab,key='choice',category='decision',value='Small action',support_ids=[w['memory_id']]);trace=[]
 p=ask(lab,monkeypatch,{w['memory_id']:.2,d['memory_id']:.9},budget=2048,observer=trace.append)
 assert p['context_insufficient']
 for item in p['items']:
  assert item['level']=='WARNING'
  if item['memory_id']==d['memory_id']:assert item['support_issues'][0]['support_id']==w['memory_id']
 assert w['memory_id'] in {r['memory_id'] for r in trace[0]['records'] if r['outcome']=='budget'}


def test_reviewed_derived_does_not_auto_win_over_task_decision(lab,monkeypatch):
 r,d,h=setup_decision(lab);e=experience(lab);lab[3].review_experience('reviewer','personal','alice',e['review_id'],approve=True)
 # Its own lab guard is explicitly provided; no action-blocking issue remains.
 p=ask(lab,monkeypatch,{d['memory_id']:.9,e['memory_id']:.2},tags=['lab'],budget=3500)
 assert d['memory_id'] in {i['memory_id'] for i in p['items']}
 assert all(i['epistemic_state']=='inferred' for i in p['items'] if i['category']=='experience')


def test_trace_distinguishes_lifetime_relevance_and_budget(lab,monkeypatch):
 r,d,h=setup_decision(lab);expired=put(lab,key='expired',expires_at='2020-01-01T00:00:00Z');other=put(lab,key='other');trace=[]
 p=ask(lab,monkeypatch,{d['memory_id']:.7,h['memory_id']:.6,expired['memory_id']:.9},observer=trace.append)
 rows={x['memory_id']:x for x in trace[0]['records']}
 assert rows[expired['memory_id']]['reason']=='expired'
 assert rows[other['memory_id']]['reason']=='relevance'
 assert rows[h['memory_id']]['reason']=='budget'
 assert p['informational_completeness']=='not_assessed'


def test_observer_receives_no_foreign_profile_after_denial(lab):
 trace=[]
 with pytest.raises(AccessDenied):IntegrationAdapter(lab[2]).contextual_memory('bob',dict(brain='personal',owner='alice',scope='project:one',task='test',budget=8192),lab[3],observer=trace.append)
 assert trace==[]


def test_observer_reentrant_correction_fails_closed(lab,monkeypatch):
 r,d,h=setup_decision(lab)
 def observe(trace):put(lab,key='choice',category='decision',value='Revised',expected_revision=d['memory_id'])
 with pytest.raises(ValueError,match='support changed'):ask(lab,monkeypatch,{d['memory_id']:.8},observer=observe)


def test_trace_mutation_cannot_change_packet(lab,monkeypatch):
 r,d,h=setup_decision(lab)
 def observe(trace):trace['records'].clear()
 p=ask(lab,monkeypatch,{d['memory_id']:.8},observer=observe)
 assert d['memory_id'] in {i['memory_id'] for i in p['items']}


def test_action_retains_warning_when_premise_is_outside_shortlist(lab,monkeypatch):
 w=put(lab,key='method',category='procedure',conditions=['production'])
 d=put(lab,key='choice',category='decision',value='Decision',support_ids=[w['memory_id']])
 p=ask(lab,monkeypatch,{d['memory_id']:.9},budget=8192)
 item=next(i for i in p['items'] if i['memory_id']==d['memory_id'])
 assert item['level']=='WARNING' and item['support_issues'][0]['missing_conditions']==['production']
 assert item['conflicts_with']==[] and item['epistemic_state']=='user_asserted'


def test_action_with_superseded_premise_is_not_unqualified_advisory(lab,monkeypatch):
 w=put(lab,key='method',category='procedure')
 d=put(lab,key='choice',category='decision',support_ids=[w['memory_id']])
 put(lab,key='method',category='procedure',expected_revision=w['memory_id'],value='Corrected')
 p=ask(lab,monkeypatch,{d['memory_id']:.9},budget=8192)
 item=next(i for i in p['items'] if i['memory_id']==d['memory_id'])
 assert item['level']=='WARNING' and item['support_issues'][0]['reason']=='support_not_current'
 assert p['context_insufficient']


def test_observation_is_not_confirmation_of_personal_importance(lab,monkeypatch):
 b,_,_,api=lab;e=b.add_evidence('Observed usage only',kind='tool_output')
 r=api.put('tool','personal','alice',key='observed-layout',category='preference',value='Observed layout usage',origin='observed',evidence_ids=[e.evidence_id],authorized=True)
 trace=[];p=ask(lab,monkeypatch,{r['memory_id']:.9},budget=8192,observer=trace.append)
 dims=trace[0]['records'][0]['dimensions']
 assert dims['importance']=='not_asserted' and not dims['profile_declared_confirmed']
 assert dims['reliability']=='observed' and p['items'][0]['origin']=='observed'
