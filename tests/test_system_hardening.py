import json,os,subprocess
from pathlib import Path
import pytest
from urdyn import Urdyn,BrainRouter,BrainBinding
from urdyn.system import Motherboard,SecurityAdapter,IntegrationAdapter,digest
from urdyn.system.adapters import AgentContinuityAdapter,LocalDocumentAdapter,DocumentProposal,ExperienceLearning


def setup(tmp):
 b=Urdyn.init(tmp/'brain');s=Motherboard(BrainRouter({'a':BrainBinding(b.urdyn_id,b.path)}),SecurityAdapter(lambda *a:True),tmp/'neurons');return b,s

def git(root,*args):return subprocess.check_output(['/usr/bin/git','-C',str(root),*args],text=True).strip()
def repo(tmp):
 r=tmp/'repo';r.mkdir();git(r,'init');commit(r);return r
def commit(r):git(r,'-c','user.name=Test','-c','user.email=test@example.invalid','commit','--allow-empty','-m','one')
def approve(s,m,rel='synonym',exp='telescope'):
 i=s.propose('writer','a','alias',exp,rel,m.memory_id);s.review('reviewer','a',i,approve=True);return i


def test_origin_receipt_and_repository_identity(tmp_path):
 b,s=setup(tmp_path);r=repo(tmp_path);a=AgentContinuityAdapter(s,r);t=a.begin('writer','a','task')
 commit(r)
 with pytest.raises(ValueError):a.finish('agent','a',t['memory_id'],'done',git(r,'rev-parse','HEAD'))
 manual=b.remember('manual',kind='pending')
 with pytest.raises(ValueError):a.finish('agent','a',manual.memory_id,'done',git(r,'rev-parse','HEAD'))
 # Returning to the original commit at another repository is not identity equivalence.
 other=tmp_path/'other';subprocess.run(['git','clone',str(r),str(other)],check=True,capture_output=True)
 with pytest.raises(ValueError):AgentContinuityAdapter(s,other).finish('agent','a',t['memory_id'],'done',t['receipt']['head'])


def test_receipt_disables_helpers_and_environment_redirects(tmp_path,monkeypatch):
 r=repo(tmp_path);marker=tmp_path/'executed';helper=tmp_path/'helper'
 helper.write_text('#!/bin/sh\ntouch '+str(marker)+'\n');helper.chmod(0o700)
 git(r,'config','core.fsmonitor',str(helper))
 expected=git(r,'rev-parse','HEAD')
 monkeypatch.setenv('GIT_DIR',str(tmp_path/'missing'))
 monkeypatch.setenv('GIT_CONFIG_COUNT','1');monkeypatch.setenv('GIT_CONFIG_KEY_0','core.fsmonitor');monkeypatch.setenv('GIT_CONFIG_VALUE_0',str(helper))
 receipt=IntegrationAdapter.git_receipt(r)
 assert receipt['head']==expected and not marker.exists()


@pytest.mark.parametrize('component',['file','directory'])
def test_descriptor_walk_rejects_concurrent_symlink(tmp_path,monkeypatch,component):
 _,s=setup(tmp_path);root=tmp_path/'docs';root.mkdir();(root/'sub').mkdir();target=root/'sub'/'safe';target.write_text('allowed')
 outside=tmp_path/'outside';outside.mkdir();(outside/'safe').write_text('secret')
 adapter=LocalDocumentAdapter(s,root);original=os.open;armed=[True]
 def racing(path,flags,*args,**kwargs):
  if armed[0] and str(path)==('safe' if component=='file' else 'sub'):
   armed[0]=False
   if component=='file':target.unlink();target.symlink_to(outside/'safe')
   else:(root/'sub').rename(root/'old');(root/'sub').symlink_to(outside,target_is_directory=True)
  return original(path,flags,*args,**kwargs)
 monkeypatch.setattr(os,'open',racing)
 with pytest.raises(ValueError):adapter.inspect('sub/safe')
 adapter.close()


def test_document_open_descriptor_and_forged_changed_proposals(tmp_path,monkeypatch):
 _,s=setup(tmp_path);root=tmp_path/'docs';root.mkdir();p=root/'safe';p.write_text('allowed');a=LocalDocumentAdapter(s,root,max_bytes=16);proposal=a.inspect('safe')
 original=os.read;armed=[True]
 def swap(fd,n):
  if armed[0]:armed[0]=False;p.rename(root/'old');p.symlink_to(tmp_path/'secret')
  return original(fd,n)
 monkeypatch.setattr(os,'read',swap)
 # A path replacement after open cannot redirect the descriptor to outside bytes.
 try: assert a.inspect('safe').text=='allowed'
 except ValueError: pass # rename changes ctime; safely fails closed
 forged=DocumentProposal(str(tmp_path/'secret'),digest('x'),'x')
 with pytest.raises(ValueError):a.record('writer','a',forged)
 with pytest.raises(ValueError):a.record('writer','a',proposal)
 a.close()


def test_current_guards_and_truncation(tmp_path):
 b,s=setup(tmp_path);m=b.remember('telescope in dome',kind='note');old=b.remember('old exception',kind='note')
 approve(s,m);approve(s,old,rel='exception');b.remember('withdrawn',kind='note',supersedes=old.memory_id)
 assert len(s.query('reader','a','alias')['neuron_queries'])==1
 for _ in range(9):approve(s,m)
 r=s.query('reader','a','alias');assert r['activation_truncated'] and not r['neuron_queries']


def test_live_conflict_and_duplicate_work(tmp_path):
 b,s=setup(tmp_path);m=b.remember('telescope in dome',kind='note')
 for _ in range(4):approve(s,m)
 r=s.query('reader','a','alias');assert len(r['associations'])==4 and len(r['neuron_queries'])==1
 approve(s,m,exp='microscope');assert not s.query('reader','a','alias')['neuron_queries']


def test_begin_preflight_and_policy_race(tmp_path):
 b,s=setup(tmp_path);r=repo(tmp_path);a=AgentContinuityAdapter(s,r)
 s.security.authorize=lambda p,b,o:o=='write'
 with pytest.raises(PermissionError):a.begin('writer','a','task')
 assert not b.state()
 s.security.authorize=lambda *a:True;t=a.begin('writer','a','task')
 def change(p,b,o):
  if o=='write':(r/'dirty').write_text('race')
  return True
 s.security.authorize=change
 with pytest.raises(ValueError):a.finish('agent','a',t['memory_id'],'done',t['receipt']['head'])
 assert b.state()[0].kind=='pending'


def test_provider_batch_prevalidation(tmp_path):
 b,s=setup(tmp_path);m=b.remember('telescope',kind='note')
 class Provider:
  def propose(self,text):return [dict(trigger=t,expansion='telescope',relation='synonym',context='') for t in ['valid',' ']]
 with pytest.raises(ValueError):ExperienceLearning(s,Provider()).learn('writer','a',m.memory_id)
 with s._archive(b).connect() as db:assert db.execute('select count(*) from associations').fetchone()[0]==0


def test_receipt_rejects_clean_filter_before_status(tmp_path):
 r=repo(tmp_path);marker=tmp_path/'filter-marker';helper=tmp_path/'filter-helper'
 (r/'.gitattributes').write_text('tracked filter=probe\n');(r/'tracked').write_text('one\n');git(r,'add','.');commit(r)
 helper.write_text('#!/bin/sh\ntouch '+str(marker)+'\ncat\n');helper.chmod(0o700)
 git(r,'config','filter.probe.clean',str(helper));(r/'tracked').write_text('two\n')
 with pytest.raises(ValueError,match='filters'):IntegrationAdapter.git_receipt(r)
 assert not marker.exists()


@pytest.mark.parametrize('field',['brain_id','task_digest','receipt'])
def test_finish_validates_origin_envelope_integrity(tmp_path,field):
 b,s=setup(tmp_path);r=repo(tmp_path);a=AgentContinuityAdapter(s,r)
 task=a.begin('writer','a','original task');original=next(m for m in b.state() if m.memory_id==task['memory_id'])
 data=json.loads(b.get_evidence(original.evidence_ids[0]).content)
 if field=='receipt':data[field]['head']='0'*40
 else:data[field]='corrupted'
 # Synthetic forged pending is a fault injection into the trusted canonical API.
 # It must not satisfy the continuity protocol's integrity checks.
 e=b.add_evidence(json.dumps(data));forged=b.remember('original task',kind='pending',evidence=[e])
 with pytest.raises(ValueError):a.finish('agent','a',forged.memory_id,'done',task['receipt']['head'])
 assert any(m.memory_id==forged.memory_id for m in b.state())
