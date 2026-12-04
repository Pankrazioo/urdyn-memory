import pytest
from urdyn.system import IntegrationAdapter,AccessDenied
from test_system_operational_profile import lab,put,experience

def ask(lab,task='verify calibration checksums',tags=(),budget=8192,scope='project:one'):
 return IntegrationAdapter(lab[2]).contextual_memory('alice',dict(brain='personal',owner='alice',scope=scope,task=task,budget=budget,tags=list(tags)),lab[3])

def test_text_without_ids_or_tags_preserves_unknown_guards(lab):
 a=put(lab,key='procedure',category='procedure',value='Verify calibration checksums before exporting.',conditions=['production'])
 p=ask(lab,'Verify calibration checksums in production')
 i=next(x for x in p['items'] if x['memory_id']==a['memory_id'])
 assert i['level']=='WARNING' and i['condition_issues']['missing_conditions']==['production']
 assert not p['conditions_inferred'] and p['informational_completeness']=='not_assessed'
 assert ask(lab,tags=['production'])['items'][0]['level']=='ADVISORY'

def test_scope_and_policy_checked_before_retrieval(lab,monkeypatch):
 def forbidden(*a,**k):raise AssertionError('retrieval reached')
 monkeypatch.setattr(lab[2],'query',forbidden)
 with pytest.raises(AccessDenied):ask(lab,scope='another')
 with pytest.raises(AccessDenied):IntegrationAdapter(lab[2]).contextual_memory('bob',dict(brain='personal',owner='alice',scope='project:one',task='task',budget=8192),lab[3])

def test_unmatched_required_is_considered_and_budgeted(lab):
 a=put(lab,category='constraint',value='Never transmit private material.',required=True,required_authorized=True,conditions=['special'])
 p=ask(lab,'unrelated natural request');i=p['items'][0]
 assert i['memory_id']==a['memory_id'] and i['declared_required'] and i['level']=='WARNING'
 assert p['unresolved_required']==1
 q=ask(lab,budget=1024);assert q['required_omitted']==1 and q['truncated']

def test_superseded_and_expired_not_current(lab):
 old=put(lab,value='Verify calibration checksums');new=put(lab,value='Verify calibration checksums differently',expected_revision=old['memory_id'])
 put(lab,key='expired',value='Verify calibration checksums',expires_at='2020-01-01T00:00:00Z')
 p=ask(lab);ids={i['memory_id'] for i in p['items']}
 assert new['memory_id'] in ids and old['memory_id'] not in ids and p['expired']==1

def test_reviewed_experience_and_support_guards(lab):
 b,_,_,api=lab;a=put(lab,value='Verify calibration checksums',conditions=['staging']);e=experience(lab,[a['memory_id']])
 api.review_experience('reviewer','personal','alice',e['review_id'],approve=True)
 p=ask(lab,'use explicit route roundtrip passed')
 i=next(x for x in p['items'] if x['memory_id']==e['memory_id'])
 assert i['level']=='WARNING' and i['epistemic_state']=='inferred' and i['review_id']
 assert i['condition_issues']['missing_conditions']==['lab'] and i['support_issues'][0]['missing_conditions']==['staging']
 api.withdraw('alice','personal','alice',a['memory_id'],reason='withdraw',authorized=True)
 assert not any(i['memory_id']==e['memory_id'] for i in ask(lab,'use explicit route roundtrip passed')['items'])

def test_no_automatic_review_or_factual_promotion(lab):
 put(lab,origin='hypothesis',value='Verify calibration checksums')
 p=ask(lab);assert p['items'][0]['level']=='WARNING' and p['items'][0]['epistemic_state']=='inferred'
 e=experience(lab)
 assert not any(i['memory_id']==e['memory_id'] for i in ask(lab,'use explicit route roundtrip passed')['items'])

def test_natural_request_rejects_write_fields(lab):
 with pytest.raises(ValueError):IntegrationAdapter(lab[2]).contextual_memory('alice',dict(brain='personal',owner='alice',scope='project:one',task='task',budget=8192,operation='delete'),lab[3])

def test_reviewed_neuron_expansion_is_relevance_only(lab):
 b,_,board,api=lab
 a=put(lab,value='Verify calibration checksums',conditions=['production'])
 aid=board.propose('alice','personal','restart handoff','verify calibration checksums','synonym',a['memory_id'],context='project:one')
 board.review('reviewer','personal',aid,approve=True)
 p=ask(lab,'restart handoff');i=next(i for i in p['items'] if i['memory_id']==a['memory_id'])
 assert i['relevance']['neuron_expansion'] and i['level']=='WARNING'
 assert p['retrieval']['neuron_expansions']==1 and i['epistemic_state']=='user_asserted'

def test_missing_archive_degrades_without_creating_it(lab):
 _,_,board,_=lab;put(lab,value='Verify calibration checksums')
 p=ask(lab)
 assert p['retrieval']['neuron_status']=='unavailable' and p['items']
 assert not board.archive_root.exists()
