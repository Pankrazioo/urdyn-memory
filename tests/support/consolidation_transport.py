"""A -> B -> A through installed subprocess CLI, with no Engine imports here."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess


def main():
    p=argparse.ArgumentParser();p.add_argument('--python-a',required=True);p.add_argument('--python-b',required=True);p.add_argument('--root',type=Path,required=True);p.add_argument('--source',required=True);args=p.parse_args()
    root=args.root;root.mkdir(parents=True,exist_ok=False);calls=[]
    env={k:v for k,v in os.environ.items() if k not in {'PYTHONPATH','PYTHONHOME','VIRTUAL_ENV'}}
    def run(python,argv,payload=None):
        command=[python,'-I','-B',*argv]
        r=subprocess.run(command,input=json.dumps(payload) if payload is not None else None,text=True,capture_output=True,env=env,cwd=root,timeout=90)
        calls.append(dict(argv=command,input=payload,stdout=r.stdout,stderr=r.stderr,exit=r.returncode))
        (root/'calls.json').write_text(json.dumps(calls,ensure_ascii=False,indent=2)+'\n')
        if r.returncode:raise RuntimeError('installed consumer failed; original bytes preserved in calls.json')
        return json.loads(r.stdout)
    def core(python,operation,**payload):
        argv=[str(Path(python).with_name('urdyn')),'json',operation,'--brain-path',str(root/'Brain')]
        if operation!='create':argv+=['--brain-id',bid]
        if payload:argv+=['--input-json',json.dumps(payload)]
        r=subprocess.run(argv,capture_output=True,text=True,env=env,cwd=root,timeout=90)
        calls.append(dict(argv=argv,stdout=r.stdout,stderr=r.stderr,exit=r.returncode))
        if r.returncode:raise RuntimeError(r.stdout)
        return json.loads(r.stdout)['data']
    bid=core(args.python_a,'create')['brain_id']
    def client(python,principal,operation,payload,write=False):
        argv=['-m','urdyn.system.client',operation,'--brain-path',str(root/'Brain'),'--brain-id',bid,
              '--principal',principal,'--owner','codex','--scope','project:transport','--brain-kind','project','--archive-root',str(root/'reviews')]
        if write:argv+=['--grant-write']
        return run(python,argv,payload)
    def record(python,principal,key,value,role,*,links=(),importance='normal',origin=None,revision=None,status='open'):
        evidence=core(python,'evidence-add',content='Synthetic source: '+key,kind='user_statement')
        payload=dict(key=key,category='decision' if role=='decision' else 'constraint' if role=='constraint' else 'activity',value=value,
                     origin=origin or ('declared' if principal=='codex' else 'inferred'),evidence_ids=[evidence['evidence_id']],
                     organization=dict(project='Beacon',role=role,cues=['session continuation'],entities=['Receiver'],relations=list(links),importance=importance,status=status))
        if revision:payload['expected_revision']=revision
        return client(python,principal,'record',payload,True)
    reason=record(args.python_a,'codex','reason','The former export altered repeated bytes.','rationale')
    decision=record(args.python_a,'codex','decision','Use the bounded local transport.','decision',links=[dict(kind='motivated_by',target=reason['memory_id'],certainty='declared')])
    failed=record(args.python_a,'codex','failed','The former retry lost the final fragment.','error')
    constraint=record(args.python_a,'codex','constraint','Keep a recoverable local archive.','constraint',importance='critical')
    old=record(args.python_a,'codex','task','Run the integrity check.','task')
    record(args.python_a,'codex','task','Integrity check completed.','task',revision=old['memory_id'],status='completed')
    task=record(args.python_a,'codex','next','Measure the independent sample.','task')
    hypothesis=record(args.python_a,'codex','hypothesis','A different layout may be faster.','result',origin='hypothesis')
    request=dict(project='Beacon',budget=32768)
    packet_b=client(args.python_b,'claude','project',request)
    packet_b_stdout=calls[-1]['stdout']
    ids={i['memory_id'] for i in packet_b['items']}
    assert {decision['memory_id'],reason['memory_id'],failed['memory_id'],constraint['memory_id'],task['memory_id']}<=ids
    assert old['memory_id'] not in ids
    assert next(i for i in packet_b['items'] if i['memory_id']==hypothesis['memory_id'])['epistemic_state']=='inferred'
    assert any(r['kind']=='motivated_by' for r in packet_b['relations'])
    new=record(args.python_b,'claude','continuation','Preserve the original stdout before interpretation.','decision',links=[dict(kind='related_to',target=failed['memory_id'],certainty='declared')])
    packet_a=client(args.python_a,'codex','project',request)
    assert new['memory_id'] in {i['memory_id'] for i in packet_a['items']}
    # Snapshot/restore execute in independent installed interpreters. Host policy
    # is recreated from trusted code, not loaded from the Brain.
    helper='''import json,sys
from pathlib import Path
from urdyn import Urdyn,BrainBinding,BrainRouter
from urdyn.system import Motherboard,SecurityAdapter,IntegrationAdapter
from urdyn.system.operational import OperationalMemory,OperationalBinding
root=Path(sys.argv[1]);source=sys.argv[2];policy=SecurityAdapter(lambda p,b,o:p in {"codex","claude"})
if sys.argv[3]=="backup":
 h=Urdyn.open(root/"Brain");board=Motherboard(BrainRouter({"bound":BrainBinding(h.urdyn_id,h.path)}),policy,root/"reviews")
 api=OperationalMemory(board,{"bound":OperationalBinding("codex","project:transport",kind="project",readers=("claude",))})
 print(json.dumps(IntegrationAdapter(board).backup_operational("codex","bound","codex",api,root/"backup",authorized=True,writers_stopped=True,source_reference=source,policy_reference="synthetic-local-v1")))
else:
 anchor=json.loads((root/"snapshot-receipt.json").read_text())["manifest_sha256"]
 board,api,report=IntegrationAdapter.restore_operational(root/"backup",root/"restored",expected_manifest_sha256=anchor,expected_source_reference=source,security=policy)
 packet=board.project_context("claude","bound","codex","project:transport","Beacon",api,budget=32768)
 print(json.dumps({"report":report,"packet":packet}))
'''
    snapshot=run(args.python_a,['-c',helper,str(root),args.source,'backup'])
    (root/'snapshot-receipt.json').write_text(json.dumps(snapshot))
    restored=run(args.python_b,['-c',helper,str(root),args.source,'restore'])
    assert packet_a['items']==restored['packet']['items']
    assert restored['packet']['navigation_state']=='canonical_fallback'
    result=dict(passed=True,brain_id=bid,source=args.source,consumer_kind='two installed CLI subprocess consumers; not live AI agents',
                a_to_b=True,b_to_a=True,restart=True,restore=True,obsolete_excluded=True,hypothesis_not_promoted=True,
                packet_b_stdout_sha256=hashlib.sha256(packet_b_stdout.encode()).hexdigest(),items=len(packet_a['items']))
    (root/'RESULT.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))


if __name__=='__main__':main()
