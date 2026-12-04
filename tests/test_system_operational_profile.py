"""Operational contracts; synthetic data only, no authenticated-host claim."""
import datetime as dt,json,hashlib
import pytest
from urdyn import Urdyn,BrainRouter,BrainBinding
from urdyn.system import Motherboard,SecurityAdapter,IntegrationAdapter,AccessDenied
from urdyn.system.operational import OperationalMemory,OperationalBinding,encoded

@pytest.fixture
def lab(tmp_path):
 b=Urdyn.create(tmp_path/'brain','general');other=Urdyn.create(tmp_path/'other','general')
 board=Motherboard(BrainRouter({'personal':BrainBinding(b.urdyn_id,b.path),'other':BrainBinding(other.urdyn_id,other.path)}),SecurityAdapter(lambda p,k,o:p in {'alice','reviewer','tool','bob'}),tmp_path/'neurons')
 api=OperationalMemory(board,{'personal':OperationalBinding('alice','project:one',readers=('reviewer','tool')),'other':OperationalBinding('bob','project:two')},clock=lambda:dt.datetime(2026,11,13,tzinfo=dt.timezone.utc))
 return b,other,board,api

def put(lab,**kw):
 b,_,_,api=lab;e=b.add_evidence('explicit synthetic owner statement')
 return api.put('alice','personal','alice',key=kw.pop('key','preference'),category=kw.pop('category','preference'),value=kw.pop('value','Use isolated environments.'),origin=kw.pop('origin','declared'),evidence_ids=[e.evidence_id],authorized=True,**kw)

def test_versions_and_retention_not_ranking(lab):
 b,_,_,api=lab;a=put(lab);n=put(lab,value='Use disposable environments.',expected_revision=a['memory_id'])
 assert a['record_id']==n['record_id'] and n['version']==2
 before=b.timeline();api.packet('alice','personal','alice','unrelated',tags=['other'])
 assert b.timeline()==before
 rows=api.records('alice','personal','alice',history=True)
 assert len(rows)==2 and not rows[0]['current'] and rows[1]['current']
 with pytest.raises(ValueError):put(lab,expected_revision=a['memory_id'])

def test_no_overwrite_without_revision(lab):
 put(lab)
 with pytest.raises(ValueError):put(lab,value='other')

def test_expiry_never_invalidates_canonical_memory(lab):
 b,_,_,api=lab;r=put(lab,category='temporary',expires_at='2020-01-01T00:00:00+00:00')
 p=api.packet('alice','personal','alice','task')
 assert not p['items'] and p['expired']==1
 assert r['memory_id'] in {m.memory_id for m in b.state()}

def test_explicit_required_and_uncertainty(lab):
 _,_,_,api=lab
 with pytest.raises(ValueError):put(lab,category='constraint',origin='inferred',required=True,required_authorized=True)
 r=put(lab,category='constraint',required=True,required_authorized=True,conditions=['build'])
 assert api.packet('alice','personal','alice','task')['unresolved_required']==1
 p=api.packet('alice','personal','alice','task',tags=['build'])
 assert p['items'][0]['level']=='REQUIRED' and p['items'][0]['memory_id']==r['memory_id']

def test_hypotheses_are_not_certain(lab):
 _,_,_,api=lab;put(lab,origin='hypothesis')
 r=api.packet('alice','personal','alice','task')['items'][0]
 assert r['level']=='WARNING' and r['origin']=='hypothesis' and r['epistemic_state']=='inferred'

@pytest.mark.parametrize('actor,brain,owner',[('bob','personal','alice'),('alice','personal','bob'),('alice','other','bob')])
def test_no_implicit_profile_sharing(lab,actor,brain,owner):
 _,_,_,api=lab;put(lab)
 with pytest.raises(AccessDenied):api.packet(actor,brain,owner,'task')

def test_project_requires_personal_sharing_consent(lab):
 b,_,board,_=lab
 api=OperationalMemory(board,{'personal':OperationalBinding('alice','project:one',kind='project')})
 e=b.add_evidence('owner identity')
 with pytest.raises(ValueError):api.put('alice','personal','alice',key='identity',category='identity',value='synthetic',origin='declared',evidence_ids=[e.evidence_id],authorized=True)

def test_delete_and_revoke_are_explicit_logical_withdrawals(lab):
 b,_,_,api=lab;r=put(lab)
 with pytest.raises(ValueError):api.withdraw('reviewer','personal','alice',r['memory_id'],reason='no',authorized=True)
 result=api.withdraw('alice','personal','alice',r['memory_id'],mode='delete',reason='owner request',authorized=True)
 assert result['history_retained'] and not result['physical_erasure']
 assert not api.packet('alice','personal','alice','task')['items']
 assert any(m.memory_id==r['memory_id'] for m in b.timeline())

def test_no_inferred_correction_of_owner_fact(lab):
 b,_,_,api=lab;r=put(lab);e=b.add_evidence('a guess')
 with pytest.raises(ValueError):api.put('tool','personal','alice',key='preference',category='preference',value='guessed',origin='inferred',evidence_ids=[e.evidence_id],authorized=True,expected_revision=r['memory_id'])

def experience(lab,support=()):
 b,_,_,api=lab;e=b.add_evidence('assert roundtrip(42)==42: PASS',kind='test_result')
 value=dict(situation='test',objective='persist',problem='old route',solution='use explicit route',result='roundtrip passed',conditions=['lab'],tools=['python'],avoid=['implicit fallback'])
 return api.put('alice','personal','alice',key='experience',category='experience',value=value,origin='inferred',evidence_ids=[e.evidence_id],conditions=['lab'],support_ids=support,authorized=True)

def test_reuses_neuron_review_no_self_confirmation(lab):
 b,_,_,api=lab;r=experience(lab)
 assert not api.packet('alice','personal','alice','task',tags=['lab'])['items']
 with pytest.raises(ValueError):api.review_experience('alice','personal','alice',r['review_id'],approve=True)
 api.review_experience('reviewer','personal','alice',r['review_id'],approve=True)
 item=api.packet('alice','personal','alice','task',tags=['lab'])['items'][0]
 assert item['channel']=='experience_derived_reviewed' and item['level']=='ADVISORY'
 assert next(m for m in b.state() if m.memory_id==r['memory_id']).epistemic_state=='inferred'

def test_support_supersession_invalidates_reuse(lab):
 _,_,_,api=lab;a=put(lab);r=experience(lab,[a['memory_id']]);api.review_experience('reviewer','personal','alice',r['review_id'],approve=True)
 put(lab,expected_revision=a['memory_id'],value='corrected')
 p=api.packet('alice','personal','alice','task',tags=['lab'])
 assert not any(i['category']=='experience' for i in p['items']) and p['unreviewed_experiences']==1

def test_review_invalidation_reuses_existing_contract(lab):
 _,_,board,api=lab;r=experience(lab);api.review_experience('reviewer','personal','alice',r['review_id'],approve=True)
 board.invalidate('reviewer','personal',r['review_id'],'check withdrawn')
 assert not any(i['category']=='experience' for i in api.packet('alice','personal','alice','task',tags=['lab'])['items'])

def test_observed_requires_check_evidence(lab):
 with pytest.raises(ValueError):put(lab,origin='observed')

def test_conflict_downgrades_constraint(lab):
 b,_,_,api=lab;a=put(lab,key='rule_a',category='constraint',required=True,required_authorized=True);z=put(lab,key='rule_b',category='constraint',required=True,required_authorized=True)
 ms={m.memory_id:m for m in b.state()};b.record_conflict(ms[a['memory_id']],ms[z['memory_id']])
 p=api.packet('alice','personal','alice','task')
 assert len(p['items'])==2 and all(i['level']=='WARNING' and i['conflicts_with'] for i in p['items'])

def test_budget_is_exact_and_required_omission_visible(lab):
 _,_,_,api=lab;put(lab,category='constraint',required=True,required_authorized=True,value='x'*2000)
 p=api.packet('alice','personal','alice','task',budget=1024)
 assert len(encoded(p))<=1024 and p['required_omitted']==1 and p['truncated']

def test_read_only_integration_contract(lab):
 _,_,board,api=lab;put(lab)
 p=IntegrationAdapter(board).operational_context('reviewer',{'brain':'personal','owner':'alice','task':'task','tags':[],'budget':8192},api)
 assert p['items'] and p['executes_actions'] is False
 with pytest.raises(ValueError):IntegrationAdapter(board).operational_context('alice',{'operation':'delete'},api)

def test_missing_review_archive_degrades_without_creating_it(lab):
 b,_,board,api=lab;r=experience(lab)
 from urdyn.system import digest
 path=board.archive_root/(digest(b.urdyn_id)+'.sqlite');path.rename(path.with_suffix('.saved'))
 p=api.packet('alice','personal','alice','task',tags=['lab'])
 assert p['unavailable']==['experience_review'] and not path.exists()

def test_base_review_cannot_bypass_evidence_validation(lab):
 b,_,board,api=lab;e=b.add_evidence('unchecked proposal');value=dict(situation='x',objective='x',problem='x',solution='x',result='claimed',conditions=[],tools=[],avoid=[])
 r=api.put('alice','personal','alice',key='unconfirmed',category='experience',value=value,origin='inferred',evidence_ids=[e.evidence_id],authorized=True)
 board.review('reviewer','personal',r['review_id'],approve=True)
 assert not api.packet('alice','personal','alice','task')['items']

def test_readonly_archive_identity_and_writes(lab):
 b,_,board,_=lab;experience(lab)
 from urdyn.system import NeuronExperience,digest
 path=board.archive_root/(digest(b.urdyn_id)+'.sqlite')
 archive=NeuronExperience.open_existing(path,b.urdyn_id)
 import sqlite3
 with pytest.raises(sqlite3.OperationalError):
  with archive.connect() as db:db.execute("UPDATE associations SET status='approved'")
 with pytest.raises(ValueError):NeuronExperience.open_existing(path,'wrong')

def test_reentrant_supersession_during_evidence_read_fails_closed(lab,monkeypatch):
 b,_,_,api=lab;old=put(lab);original=Urdyn.get_evidence;seen=[]
 def changed(self,eid):
  value=original(self,eid)
  if not seen:
   seen.append(True);b.remember('explicit replacement',supersedes=old['memory_id'])
  return value
 monkeypatch.setattr(Urdyn,'get_evidence',changed)
 with pytest.raises(ValueError,match='support changed'):api.packet('alice','personal','alice','task')
 assert seen

def test_large_evidence_is_referenced_not_silently_lost(lab):
 b,_,_,api=lab;e=b.add_evidence('long evidence '*2000)
 api.put('alice','personal','alice',key='bounded',category='tool',value='a tool',origin='declared',evidence_ids=[e.evidence_id],authorized=True)
 p=api.packet('alice','personal','alice','task',budget=8192);ref=p['items'][0]['evidence'][0]
 assert not ref['content_complete'] and len(ref['content'])==512
 assert b.get_evidence(ref['evidence_id']).content==e.content

def test_observed_tool_revision_requires_new_check(lab):
 b,_,_,api=lab;e=b.add_evidence('tool version1',kind='tool_output')
 r=api.put('tool','personal','alice',key='version',category='tool',value='1',origin='observed',evidence_ids=[e.evidence_id],authorized=True)
 e2=b.add_evidence('tool version2',kind='tool_output')
 api.put('tool','personal','alice',key='version',category='tool',value='2',origin='observed',evidence_ids=[e2.evidence_id],expected_revision=r['memory_id'],authorized=True)
 assert api.packet('alice','personal','alice','task')['items'][0]['value']=='2'
