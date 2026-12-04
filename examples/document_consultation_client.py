"""Public API + subprocess example; requires installed/importable Urdyn.

python document_consultation_client.py --root NEW_DIRECTORY --cli urdyn
No model setup or download, no private imports.
"""
import argparse
import json
import subprocess
from pathlib import Path
from urdyn import Urdyn, DocumentReference

def run(root, executable):
    if root.exists():raise ValueError('Use a new directory')
    cx=Urdyn.create(root,'general')
    body=('backup archive encryption uses AES-256. '*25)+'\n\n'+('backup archive retention lasts thirty days. '*25)
    (root/'runbook.md').write_text(body);cx.seed(['runbook.md'])
    task='backup archive'
    memory_query=cx.query(task)
    capture=cx.inspect_documents(task,brain_id=cx.urdyn_id,budget=4000)
    omitted=next(c for c in capture.candidates if not c.trace.selected)
    read=cx.read_document(omitted.reference)
    assert read.text==cx.get_evidence(read.reference.evidence_id).content[read.start:read.end]
    assert read.text not in [i.content for s in capture.context.sections for i in s.items]
    common=['--brain-path',str(cx.path),'--brain-id',cx.urdyn_id]
    def command(*args):
        result=subprocess.run([executable,'documents',*args],capture_output=True,text=True,check=True)
        payload=json.loads(result.stdout);assert payload['ok']
        return payload['data']
    saved=root/'document-capture.json'
    first=command('inspect',task,*common,'--limit','1','--snapshot-out',str(saved))
    page=first
    while not any(not c['trace']['selected'] for c in page['rows']):
        if page['next_offset'] is None:raise AssertionError('Expected a known exclusion')
        page=command('page',*common,'--snapshot',str(saved),'--offset',str(page['next_offset']),'--limit','1')
    excluded=next(c for c in page['rows'] if not c['trace']['selected'])
    reference=DocumentReference.from_dict(excluded['reference'])
    canonical=command('read',*common,'--reference-json',json.dumps(reference.to_dict()))
    source=command('source',*common,'--reference-json',json.dumps(reference.to_dict()),'--limit','4096')
    assert canonical['text']==read.text and source['text']==body
    return {'contract_version':capture.contract_version,'brain_id':cx.urdyn_id,
       'memory_query_hits':len(memory_query.hits),'context_used':capture.context.used,
       'fact_was_delivered':False,'omission_reason':omitted.trace.reason,
       'reference':reference.to_dict(),'canonical_passage':canonical,'canonical_source':source,
       'api_and_cli_agree':True,'informational_completeness':'not_assessed'}

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--root',type=Path,required=True);parser.add_argument('--cli',default='urdyn')
    args=parser.parse_args()
    print(json.dumps(run(args.root,args.cli),ensure_ascii=True,indent=2))
