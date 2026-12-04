"""Offline consumer: installed public CLI only; no private Engine imports.

Run with --cli-a ENV_A/bin/urdyn --cli-b ENV_B/bin/urdyn
--python-b ENV_B/bin/python --root NEW_DIRECTORY. Logs contain synthetic data.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import zipfile


def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def run(cli_a,cli_b,python_b,root):
    root.mkdir(mode=0o700)
    cwd=root/'external-cwd';cwd.mkdir()
    env={k:v for k,v in os.environ.items() if k not in ('PYTHONPATH','PYTHONHOME','VIRTUAL_ENV')}
    env.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',PYTHONDONTWRITEBYTECODE='1',HF_HOME=str(root/'empty-model-cache'))
    calls=[]
    def call(executable,op,path=None,bid=None,payload=None,archive=None,expected=0,raw=None):
        cmd=[str(executable),'json',op]
        if path is not None:cmd+=['--brain-path',str(path)]
        if bid is not None:cmd+=['--brain-id',bid]
        if archive is not None:cmd+=['--archive',str(archive)]
        if payload is not None or raw is not None:cmd+=['--input-json',raw if raw is not None else json.dumps(payload)]
        result=subprocess.run(cmd,cwd=cwd,env=env,capture_output=True,text=True)
        data=json.loads(result.stdout)
        calls.append({'argv':cmd,'exit':result.returncode,'json':data,'stderr':result.stderr})
        (root/'calls.json').write_text(json.dumps(calls,indent=2)+'\n')
        assert result.returncode==expected and not result.stderr,(cmd,result.returncode,result.stderr,data)
        assert data['contract_version']=='engine-cli-v1' and data['ok']==(expected==0)
        return data['data'] if expected==0 else data['error']
    a=root/'brain-a';b=root/'brain-b';restored=root/'restored'
    aid=call(cli_a,'create',a)['brain_id'];bid=call(cli_b,'create',b)['brain_id']
    assert aid!=bid
    call(cli_a,'open',a,aid)
    evidence=call(cli_a,'evidence-add',a,aid,{'content':'Synthetic test: archive verification passed. café π','kind':'test_result'})
    eid=evidence['evidence_id']
    old=call(cli_a,'remember',a,aid,{'content':'Orion runtime requires Python312','kind':'environment','evidence_ids':[eid]})
    current=call(cli_a,'remember',a,aid,{'content':'Orion runtime requires Python313','kind':'environment','supersedes':old['memory_id'],'evidence_ids':[eid]})
    memories=[]
    for kind in ['note','decision','lesson','root_cause','pending','question','invariant','environment','invalidation']:
        payload={'content':'Orion synthetic '+kind+' canonical record','kind':kind,'evidence_ids':[eid]}
        if kind=='lesson':payload.update(epistemic_state='verified',supporting_evidence_ids=[eid])
        memories.append(call(cli_a,'remember',a,aid,payload))
    call(cli_a,'conflict-add',a,aid,{'memory_id_a':memories[0]['memory_id'],'memory_id_b':memories[1]['memory_id']})
    call(cli_a,'attempt',a,aid,{'task':'Orion runtime deployment','approach':'Synthetic failed trial','outcome':'failed','evidence_ids':[eid]})
    source=a/'manual.md'
    source.write_text('archive backup retention lasts twenty days.')
    old_source=call(cli_a,'seed',a,aid,{'paths':['manual.md']})[0]
    source.write_text('archive backup retention lasts thirty days.')
    new_source=call(cli_a,'seed',a,aid,{'paths':['manual.md']})[0]
    for label,observation in [('historical',old_source),('current',new_source)]:
        call(cli_a,'remember',a,aid,{'content':'Orion runtime '+label+' source retention',
             'evidence_ids':[observation['evidence']['evidence_id']]})
    # The canonical backup contract refuses live project files; removal here is
    # explicit test-fixture cleanup, not behaviour of the CLI or backup policy.
    source.unlink()
    call(cli_b,'remember',b,bid,{'content':'Beta isolated runtime record'})
    query=call(cli_a,'query',a,aid,{'text':'Orion runtime'})
    assert any(h['reference']['memory_id']==current['memory_id'] for h in query['hits'])
    assert all(h['reference']['memory_id']!=old['memory_id'] for h in query['hits'])
    history_query=call(cli_a,'query',a,aid,{'text':'Orion runtime','include_history':True})
    assert any(h['reference']['memory_id']==old['memory_id'] and not h['is_current'] and h['decision']=='candidate' for h in history_query['hits'])
    negative=call(cli_a,'query',a,aid,{'text':'tropical penguins orbit Neptune'})
    assert not negative['hits'] and not negative['search_complete'] and not negative['abstained']
    assert 'semantic_unavailable' in negative['incomplete_reasons']
    call(cli_b,'query',b,aid,{'text':'Orion runtime'},expected=3)
    call(cli_a,'open',a,bid,expected=3)
    call(cli_a,'remember',a,aid,raw='{',expected=2)
    call(cli_a,'remember',a,aid,{'content':'SENSITIVE_PAYLOAD_DO_NOT_ECHO','kind':'unsupported'},expected=2)
    assert 'SENSITIVE_PAYLOAD_DO_NOT_ECHO' not in json.dumps(calls[-1]['json'])
    def canonical(executable,path):
        state=call(executable,'state',path,aid);history=call(executable,'history',path,aid)
        sources=call(executable,'sources',path,aid)
        evidence_ids={e for m in history for e in m['evidence_ids']}
        evidence_ids.update(o['evidence_id'] for s in sources for o in s['observations'])
        return {'state':state,'history':history,'sources':sources,
            'evidence':[call(executable,'evidence-get',path,aid,{'evidence_id':e}) for e in sorted(evidence_ids)],
            'conflicts':call(executable,'conflicts',path,aid),'skills':call(executable,'skills',path,aid),
            'preflight':call(executable,'preflight',path,aid,{'task':'Orion runtime'})}
    before=canonical(cli_a,a)
    assert {m['kind'] for m in before['state']}=={'note','decision','lesson','root_cause','pending','question','invariant','environment','invalidation'}
    archive=root/'brain-a.zip';hashes={n:digest(a/n) for n in ['.urdyn/memory.db','.urdyn/manifest.json']}
    call(cli_a,'backup-create',a,aid,archive=archive)
    inspected=call(cli_b,'backup-inspect',bid=aid,archive=archive)
    assert inspected['brain_id']==aid and inspected['format']==1
    call(cli_b,'backup-inspect',bid=bid,archive=archive,expected=3)
    call(cli_b,'backup-restore',restored,aid,archive=archive)
    assert hashes=={n:digest(restored/n) for n in hashes}
    assert hashes=={n:digest(a/n) for n in hashes}
    after=canonical(cli_b,restored);assert before==after
    query2=call(cli_b,'query',restored,aid,{'text':'Orion runtime'});assert query==query2
    assert not (restored/'.urdyn/semantic_index.db').exists()
    call(cli_b,'search-index-rebuild',restored,aid)
    assert canonical(cli_b,restored)==before
    status=call(cli_b,'status',restored,aid)
    assert status['semantic']['status']!='ready'
    # Known existing destinations are refused without any replacement/merge.
    b_before=digest(b/'.urdyn/memory.db')
    call(cli_b,'backup-restore',b,aid,archive=archive,expected=5)
    assert digest(b/'.urdyn/memory.db')==b_before
    occupied=root/'occupied';occupied.mkdir();(occupied/'sentinel').write_text('keep existing bytes')
    call(cli_b,'backup-restore',occupied,aid,archive=archive,expected=5)
    assert (occupied/'sentinel').read_text()=='keep existing bytes'
    failures={}
    bad=root/'corrupt.zip';bad.write_bytes(b'corrupt archive')
    failures['corrupt']=bad
    for name in ['version','engine-version','incomplete','digest']:
        path=root/(name+'.zip')
        with zipfile.ZipFile(archive) as src,zipfile.ZipFile(path,'w') as dst:
            for member in src.namelist():
                if name=='incomplete' and member=='.urdyn/memory.db':continue
                data=src.read(member)
                if member=='backup.json' and name in ('version','engine-version'):
                    value=json.loads(data);value['format' if name=='version' else 'urdyn_memory']=999 if name=='version' else 'unsupported';data=json.dumps(value).encode()
                if member=='.urdyn/memory.db' and name=='digest':data=data[:-1]+bytes([data[-1]^1])
                dst.writestr(member,data)
        failures[name]=path
    for name,path in failures.items():
        dest=root/('rejected-'+name)
        call(cli_b,'backup-inspect',bid=aid,archive=path,expected=7)
        call(cli_b,'backup-restore',dest,aid,archive=path,expected=7)
        assert not dest.exists()
    # Installed Python public backup API, with stdlib rename fault injection.
    # Transport CLI intentionally never replaces an existing destination.
    interruptions=[]
    fault_code='''import os,sys
from pathlib import Path
from urdyn.backup import restore_backup
root=Path(sys.argv[1]);original=os.replace
step=int(sys.argv[3]);count=0
def replace(a,b):
 global count
 original(a,b)
 if Path(b) in (root,root.parent/('.'+root.name+'.rollback')):
  count+=1
  if count==step:os._exit(72)
os.replace=replace
restore_backup(root,sys.argv[2])
'''
    for step in (1,2):
        fault=root/('interrupt-'+str(step));shutil.copytree(restored,fault)
        marker=call(cli_b,'remember',fault,aid,{'content':'pre-restore retained marker '+str(step)})
        old_hash=digest(fault/'.urdyn/memory.db')
        result=subprocess.run([str(python_b),'-I','-B','-c',fault_code,str(fault),str(archive),str(step)],cwd=cwd,env=env,capture_output=True,text=True)
        assert result.returncode==72 and not result.stderr
        recovery=subprocess.run([str(python_b),'-I','-B','-c','import sys; from urdyn.backup import recover_interrupted_restore; recover_interrupted_restore(sys.argv[1])',str(fault)],cwd=cwd,env=env,capture_output=True,text=True)
        assert recovery.returncode==0 and not recovery.stderr
        retained=fault if step==1 else root/('.'+fault.name+'.rollback')
        assert digest(retained/'.urdyn/memory.db')==old_hash
        assert marker in call(cli_b,'history',retained,aid)
        if step==2:assert call(cli_b,'history',fault,aid)==before['history']
        interruptions.append({'rename_checkpoint':step,'process_exit':72,'recovery_exit':0,'preexisting_database_retained_exactly':True,'retained_location':str(retained)})
    (root/'canonical-before.json').write_text(json.dumps(before,indent=2)+'\n')
    (root/'canonical-after.json').write_text(json.dumps(after,indent=2)+'\n')
    summary={'passed':True,'brain_a':aid,'brain_b':bid,'all_nine_kinds':True,'canonical_payload_equal':True,'canonical_file_hashes':hashes,
        'archive_sha256':digest(archive),'canonical_db_and_manifest_byte_identical_after_restore':True,'query_equal_after_restore':True,
        'explicit_fts_rebuild_preserves_canonical_projection':True,'semantic_index_not_transported_or_downloaded':True,
        'negative_query_incomplete_not_false_abstention':True,'isolation_and_identity_refusals':True,
        'bad_archives_refused':list(failures),'occupied_destination_preserved':True,'interruptions':interruptions,
        'public_subprocess_calls':len(calls),'pythonpath':env.get('PYTHONPATH'),'cwd':str(cwd)}
    (root/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    return summary


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--cli-a',type=Path,required=True);p.add_argument('--cli-b',type=Path,required=True)
    p.add_argument('--python-b',type=Path,required=True);p.add_argument('--root',type=Path,required=True)
    args=p.parse_args();print(json.dumps(run(args.cli_a,args.cli_b,args.python_b,args.root),indent=2))
