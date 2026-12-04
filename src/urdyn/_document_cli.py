"""Small JSON-only CLI surface for public document consultation."""
import argparse
import json
import os
import tempfile
from pathlib import Path

from ._documents import (DOCUMENT_CONTRACT_VERSION, DocumentError, DocumentReference, DocumentInspection)
from ._errors import UrdynError, UrdynNotFoundError
from ._workspace import Urdyn

MAX_SNAPSHOT_BYTES=64*1024*1024
EXIT_CODES={'invalid_argument':2,'invalid_reference':2,'invalid_snapshot':2,'response_too_large':2,
            'wrong_brain':3,'not_found':4,'not_current':5,'storage_error':6}

class _Parser(argparse.ArgumentParser):
    def error(self,message):raise DocumentError('invalid_argument',message)

def _parser():
    p=_Parser(prog='urdyn documents',description='Document consultation v1, JSON only')
    subs=p.add_subparsers(dest='operation',required=True)
    for name in ('inspect','page','read','source'):
        q=subs.add_parser(name)
        q.add_argument('--brain-path',required=True)
        q.add_argument('--brain-id',required=True)
        if name=='inspect':
            q.add_argument('task');q.add_argument('--budget',type=int,default=4000)
            q.add_argument('--snapshot-out',help='Save the full transient capture for later pages (exclusive create)')
        if name=='page':q.add_argument('--snapshot',required=True)
        if name in ('inspect','page'):
            q.add_argument('--collection',choices=('candidates','retrieval_hits'),default='candidates')
            q.add_argument('--offset',type=int,default=0);q.add_argument('--limit',type=int,default=100)
        else:
            q.add_argument('--reference-json',required=True)
            q.add_argument('--allow-history',action='store_true')
        if name=='source':
            q.add_argument('--offset',type=int,default=0);q.add_argument('--limit',type=int,default=4096)
    return p

def _read_json(path):
    with Path(path).open('rb') as f:data=f.read(MAX_SNAPSHOT_BYTES+1)
    if len(data)>MAX_SNAPSHOT_BYTES:raise DocumentError('response_too_large','Snapshot exceeds 64 MiB')
    try:return json.loads(data)
    except (ValueError,UnicodeError,RecursionError) as exc:raise DocumentError('invalid_snapshot','Invalid snapshot JSON') from exc

def _export_snapshot(inspection,path):
    from ._document_serialization import iter_json
    target=Path(path)
    fd,temporary=tempfile.mkstemp(prefix='.urdyn-snapshot-',dir=target.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            size=0
            for fragment in iter_json(inspection):
                data=fragment.encode('utf-8');size+=len(data)
                if size>MAX_SNAPSHOT_BYTES:
                    raise DocumentError('response_too_large','Snapshot exceeds 64 MiB; no export published')
                f.write(data)
        # Atomic no-clobber publication in the same filesystem; mode remains 0600.
        os.link(temporary,target)
    finally:
        os.unlink(temporary)

def main(argv):
    try:
        args=_parser().parse_args(argv)
        cx=Urdyn.open(args.brain_path) # explicit path; no discovery, fallback or watcher supervision
        if cx.urdyn_id!=args.brain_id:raise DocumentError('wrong_brain','Opened Brain differs from explicit identity')
        if args.operation=='inspect':
            # Validate pagination before inference or writing an export.
            from ._documents import _int, MAX_DOCUMENT_PAGE
            _int(args.offset,'offset',0,2**63-1);_int(args.limit,'limit',1,MAX_DOCUMENT_PAGE)
            inspection=cx.inspect_documents(args.task,brain_id=args.brain_id,budget=args.budget)
            data=inspection.page(collection=args.collection,offset=args.offset,limit=args.limit)
            if args.snapshot_out:
                _export_snapshot(inspection,args.snapshot_out)
            data['saved_snapshot']=bool(args.snapshot_out)
        elif args.operation=='page':
            inspection=DocumentInspection.from_dict(_read_json(args.snapshot))
            if inspection.brain_id!=args.brain_id:raise DocumentError('wrong_brain','Snapshot belongs to another Brain')
            data=inspection.page(collection=args.collection,offset=args.offset,limit=args.limit)
            data['loaded_caller_snapshot']=True
            data['snapshot_authenticated']=False
        else:
            if len(args.reference_json)>16384:raise DocumentError('invalid_reference','Reference exceeds 16384 characters')
            try:reference=DocumentReference.from_dict(json.loads(args.reference_json))
            except (ValueError,RecursionError) as exc:raise DocumentError('invalid_reference','Invalid reference JSON') from exc
            if args.operation=='read':data=cx.read_document(reference,allow_history=args.allow_history).to_dict()
            else:data=cx.read_document_source(reference,offset=args.offset,limit=args.limit,allow_history=args.allow_history).to_dict()
        print(json.dumps({'contract_version':DOCUMENT_CONTRACT_VERSION,'ok':True,'data':data},ensure_ascii=True,allow_nan=False))
        return 0
    except DocumentError as exc:
        code=exc.code;message=str(exc)
    except (FileNotFoundError,UrdynNotFoundError) as exc:
        code='not_found';message=str(exc)
    except ValueError as exc:
        code='invalid_argument';message=str(exc)
    except (OSError,UrdynError) as exc:
        code='storage_error';message=str(exc)
    print(json.dumps({'contract_version':DOCUMENT_CONTRACT_VERSION,'ok':False,'error':{'code':code,'message':message}},ensure_ascii=True))
    return EXIT_CODES[code]
