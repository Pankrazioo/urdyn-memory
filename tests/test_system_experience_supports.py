"""PI-01/PI-02: direct dependency warnings, separate from canonical conflicts."""
import datetime as dt
import pytest
from urdyn import Urdyn
from urdyn.system import NeuronExperience
from urdyn.system.operational import encoded
from test_system_operational_profile import lab,put


def propose(lab,support=(),*,conditions=(),descriptive=()):
 b,_,_,api=lab;e=b.add_evidence('Synthetic recorded check',kind='test_result')
 value=dict(situation='lab',objective='reuse',problem='calibration',solution='use procedure',
            result='recorded check',conditions=list(descriptive),tools=['gauge'],avoid=['unverified transfer'])
 return api.put('alice','personal','alice',key='experience',category='experience',value=value,
  origin='inferred',evidence_ids=[e.evidence_id],conditions=conditions,support_ids=support,authorized=True)


def approve(lab,r):lab[3].review_experience('reviewer','personal','alice',r['review_id'],approve=True)
def packet(lab,tags=(),budget=8192):return lab[3].packet('alice','personal','alice','prepare task',tags=tags,budget=budget)
def derived(p):return next(i for i in p['items'] if i['category']=='experience')
def conflict(lab,a,z):
 b=lab[0];ms={m.memory_id:m for m in b.state()};b.record_conflict(ms[a['memory_id']],ms[z['memory_id']])


@pytest.mark.parametrize('when',['before_review','after_review'])
def test_dependency_conflict_is_warning_with_canonical_provenance(lab,when):
 b,_,_,api=lab;a=put(lab,key='method',category='procedure');z=put(lab,key='counterclaim')
 e=propose(lab,[a['memory_id']])
 if when=='before_review':conflict(lab,a,z)
 approve(lab,e)
 if when=='after_review':conflict(lab,a,z)
 before=b.timeline();i=derived(packet(lab));issue=i['support_issues'][0]
 assert i['level']=='WARNING' and i['applicability']=='support_requirements_unresolved'
 assert issue['reason']=='support_conflict' and issue['support_id']==a['memory_id']
 assert issue['conflicts_with']==[z['memory_id']] and issue['brain_id']==b.urdyn_id
 source=next(m for m in b.state() if m.memory_id==a['memory_id'])
 assert issue['support_evidence_ids']==list(source.evidence_ids)
 assert all(b.get_evidence(eid) for eid in issue['support_evidence_ids'])
 assert i['conflicts_with']==[]  # No canonical conflict invented for the experience.
 assert i['channel']=='experience_derived_reviewed' and i['epistemic_state']=='inferred'
 assert b.timeline()==before and next(m for m in b.state() if m.memory_id==e['memory_id']).epistemic_state=='inferred'


def test_non_operational_counterclaim_is_not_lost(lab):
 b=lab[0];a=put(lab,category='procedure');e=propose(lab,[a['memory_id']]);approve(lab,e)
 counter=b.remember('A canonical counterclaim outside the operational JSON schema.')
 source=next(m for m in b.state() if m.memory_id==a['memory_id']);b.record_conflict(source,counter)
 i=derived(packet(lab))
 assert i['level']=='WARNING' and i['support_issues'][0]['conflicts_with']==[counter.memory_id]
 assert i['conflicts_with']==[]


def test_closed_support_conflict_stops_warning(lab):
 b=lab[0];a=put(lab,category='procedure');z=put(lab,key='counterclaim');e=propose(lab,[a['memory_id']]);approve(lab,e)
 conflict(lab,a,z);assert derived(packet(lab))['level']=='WARNING'
 b.remember('Revised counterclaim',supersedes=z['memory_id'])
 i=derived(packet(lab));assert i['level']=='ADVISORY' and not i.get('support_issues')


def test_direct_and_support_conflicts_are_separate(lab):
 a=put(lab,key='support');z=put(lab,key='counterclaim');e=propose(lab,[a['memory_id']]);approve(lab,e)
 conflict(lab,a,z);conflict(lab,e,z)
 i=derived(packet(lab))
 assert i['conflicts_with']==[z['memory_id']]
 assert i['support_issues'][0]['support_id']==a['memory_id']


@pytest.mark.parametrize('conditions,tags,missing',[
 (['staging'],['staging'],[]),(['staging'],['production'],['staging']),
 (['staging'],[],['staging']),([],['production'],[]),
 (['production','calibration'],['production'],['calibration']),
 (['production'],['production','calibration'],[])])
def test_support_guards_are_conjunctive_and_checked_at_reuse(lab,conditions,tags,missing):
 a=put(lab,category='procedure',conditions=conditions);e=propose(lab,[a['memory_id']]);approve(lab,e)
 i=derived(packet(lab,tags));assert i['level']==('WARNING' if missing else 'ADVISORY')
 if missing:
  issue=i['support_issues'][0]
  assert issue['reason']=='support_conditions_not_satisfied' and issue['missing_conditions']==missing
  assert issue['required_conditions']==conditions and issue['support_id']==a['memory_id']
  assert issue['support_evidence_ids']
 else:assert i.get('support_issues',[])==[]
 assert i['epistemic_state']=='inferred'


def test_experience_own_guard_still_excludes_it(lab):
 a=put(lab,conditions=['staging']);e=propose(lab,[a['memory_id']],conditions=['production']);approve(lab,e)
 assert not any(i['category']=='experience' for i in packet(lab,['staging'])['items'])
 i=derived(packet(lab,['production']))
 assert i['level']=='WARNING' and i['conditions']==['production']
 assert i['support_issues'][0]['missing_conditions']==['staging']


def test_narrative_historical_conditions_are_not_universal_guards(lab):
 a=put(lab,conditions=['production']);e=propose(lab,[a['memory_id']],conditions=['production'],descriptive=['old-staging-trial','2025-maintenance'])
 approve(lab,e);i=derived(packet(lab,['production']))
 assert i['level']=='ADVISORY' and i['value']['conditions']==['old-staging-trial','2025-maintenance']
 assert i['conditions']==['production'] and not i.get('support_issues')
 # No claim that narrative tags or a declared support are verified in every environment.
 assert i['source_authority']=='host_declared_support_not_entailment'


def test_conflict_and_missing_guard_both_explained(lab):
 a=put(lab,conditions=['staging']);z=put(lab,key='counterclaim');e=propose(lab,[a['memory_id']],conditions=['production']);approve(lab,e)
 conflict(lab,a,z);i=derived(packet(lab,['production']))
 assert i['level']=='WARNING'
 assert {x['reason'] for x in i['support_issues']}=={'support_conflict','support_conditions_not_satisfied'}
 assert i['conflicts_with']==[]


def test_extension_requires_new_canonical_support_and_new_review(lab):
 b,_,_,api=lab
 a=put(lab,key='method',category='procedure',conditions=['staging']);old=propose(lab,[a['memory_id']],conditions=['production']);approve(lab,old)
 assert derived(packet(lab,['production']))['level']=='WARNING'
 check=b.add_evidence('Owner-authorized production extension: recorded production verification',kind='test_result')
 revised=api.put('alice','personal','alice',key='method',category='procedure',value='Revised method for production',
  origin='observed',evidence_ids=[check.evidence_id],conditions=['production'],expected_revision=a['memory_id'],authorized=True)
 assert not any(i['category']=='experience' for i in packet(lab,['production'])['items'])
 old_value=next(r['record']['value'] for r in api.records('alice','personal','alice') if r['memory_id']==old['memory_id'])
 new=api.put('alice','personal','alice',key='experience',category='experience',value=old_value,origin='inferred',
  evidence_ids=[check.evidence_id],conditions=['production'],support_ids=[revised['memory_id']],expected_revision=old['memory_id'],authorized=True)
 assert not any(i['category']=='experience' for i in packet(lab,['production'])['items'])
 approve(lab,new);i=derived(packet(lab,['production']))
 assert i['level']=='ADVISORY' and i['support_ids']==[revised['memory_id']] and i['epistemic_state']=='inferred'
 assert {a['memory_id'],old['memory_id']}<={m.memory_id for m in b.timeline()}


@pytest.mark.parametrize('state',['superseded','revoked','deleted','expired'])
def test_invalid_support_still_excluded_and_cannot_gain_new_review(lab,state):
 b,_,board,api=lab
 a=put(lab,key='method',category='procedure',expires_at='2026-11-14T00:00:00Z' if state=='expired' else None)
 e=propose(lab,[a['memory_id']]);approve(lab,e)
 # A second pending proposal permits testing review and reuse against the same new state.
 pending=board.propose('alice','personal','experience:'+e['memory_id'],'experience','relation',e['memory_id'],context='project:one')
 if state=='superseded':put(lab,key='method',category='procedure',expected_revision=a['memory_id'])
 elif state in ('revoked','deleted'):api.withdraw('alice','personal','alice',a['memory_id'],reason='owner withdraws support',mode='delete' if state=='deleted' else 'revoke',authorized=True)
 else:api.clock=lambda:dt.datetime(2026,11,14,tzinfo=dt.timezone.utc)
 with pytest.raises(ValueError,match='support no longer current'):api.review_experience('reviewer','personal','alice',pending,approve=True)
 p=packet(lab);assert not any(i['category']=='experience' for i in p['items'])
 assert p['unreviewed_experiences']==1
 assert a['memory_id'] in {m.memory_id for m in b.timeline()}


def test_foreign_brain_support_rejected(lab):
 b,other,_,api=lab;foreign=other.remember('foreign support');before=b.state()
 with pytest.raises(ValueError,match='same-owner/scope'):propose(lab,[foreign.memory_id])
 assert b.state()==before


def test_required_advisory_and_support_warning_keep_distinct_meanings(lab):
 rule=put(lab,key='rule',category='constraint',required=True,required_authorized=True)
 info=put(lab,key='info');source=put(lab,key='method',conditions=['staging']);e=propose(lab,[source['memory_id']]);approve(lab,e)
 p=packet(lab,['production']);byid={i['memory_id']:i for i in p['items']}
 assert byid[rule['memory_id']]['level']=='REQUIRED' and byid[info['memory_id']]['level']=='ADVISORY'
 assert byid[e['memory_id']]['level']=='WARNING' and p['items'][0]['memory_id']==rule['memory_id']
 small=packet(lab,['production'],budget=1024)
 assert len(encoded(small))<=1024 and small['omitted'] and small['truncated']
 # Diagnostics are never dropped from an item to fit a budget.
 for i in small['items']:
  if i['category']=='experience':assert i['level']=='WARNING' and i['support_issues']


def test_conflict_added_during_assembly_fails_closed(lab,monkeypatch):
 b=lab[0];a=put(lab);z=put(lab,key='counterclaim');e=propose(lab,[a['memory_id']]);approve(lab,e)
 original=Urdyn.get_evidence;seen=[]
 def read(self,eid):
  value=original(self,eid)
  if not seen:seen.append(True);conflict(lab,a,z)
  return value
 monkeypatch.setattr(Urdyn,'get_evidence',read)
 with pytest.raises(ValueError,match='support conflicts changed'):packet(lab)
 assert seen


def test_archive_lookup_is_read_only_and_keeps_identity(lab):
 b,_,board,_=lab;e=propose(lab);archive=board.experience_archive(b,read_only=True)
 row,scope=archive.get(e['review_id']);assert row.memory_id==e['memory_id'] and scope=='project:one'
 assert archive.get('missing') is None
 import sqlite3
 with pytest.raises(sqlite3.OperationalError):archive.review(row.id,'reviewer',True)
 with pytest.raises(ValueError):NeuronExperience.open_existing(archive.path,'foreign-brain')


@pytest.mark.parametrize('field',['digest','trigger','relation','expansion','scope'])
def test_review_lookup_still_rejects_corrupt_binding(lab,field):
 b,_,board,api=lab;e=propose(lab)
 with board.experience_archive(b).connect() as db:
  if field=='scope':db.execute('UPDATE contexts SET scope=? WHERE association_id=?',('other-scope',e['review_id']))
  else:db.execute('UPDATE associations SET '+field+'=? WHERE id=?',('corrupt',e['review_id']))
 with pytest.raises(ValueError,match='invalid experience review binding'):approve(lab,e)
 assert not any(i['category']=='experience' for i in packet(lab)['items'])
