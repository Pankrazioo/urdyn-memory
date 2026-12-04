"""Manual host-bound JSON consumer. Writes require an explicit host CLI grant.

The host fixes CLI arguments; request JSON cannot select Brain/principal/scope.
Run `python -m urdyn.system.client capabilities` for the experimental contracts.
"""
import argparse
import json
from pathlib import Path
import sys
from urdyn import BrainBinding,BrainRouter,BrainRoutingError,DocumentError
from . import Motherboard,SecurityAdapter,IntegrationAdapter,AccessDenied
from .operational import OperationalBinding,OperationalMemory
from .passage_policy import encode


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation',choices=('capabilities','documents','plan','project','record','acquire','rebuild'))
    parser.add_argument('--brain-path',type=Path);parser.add_argument('--brain-id')
    parser.add_argument('--principal',choices=('codex','claude'))
    parser.add_argument('--document-reranker-dir',type=Path,help='trusted host local pinned ONNX assets; no runtime download')
    parser.add_argument('--owner');parser.add_argument('--scope')
    parser.add_argument('--brain-kind',choices=('personal','project'),default='personal')
    parser.add_argument('--archive-root',type=Path,help='trusted host derived/review root')
    parser.add_argument('--grant-write',action='store_true',help='host authorizes bounded record/acquire writes')
    parser.add_argument('--grant-maintenance',action='store_true',help='host authorizes explicit rebuild only')
    args=parser.parse_args(argv)
    try:
        if args.operation=='capabilities':result=IntegrationAdapter.capabilities()
        else:
            if not all((args.brain_path,args.brain_id,args.principal)):
                raise ValueError('host Brain path/identity/principal required')
            raw=sys.stdin.buffer.read(16385)
            if len(raw)>16384:raise ValueError('request exceeds 16384 bytes')
            from .reliability import parse
            request=parse(raw)
            modern=args.operation in ('project','record','acquire','rebuild')
            if type(request) is not dict:raise ValueError('JSON object required')
            if not modern and set(request)!={'task','budget','policy_id'}:
                raise ValueError('request must contain only task, budget, policy_id')
            granted={'read'}
            if args.grant_write:granted.add('write')
            if args.grant_maintenance:granted.update({'write','token_maintain'})
            policy=SecurityAdapter(lambda p,b,o:p==args.principal and b=='bound' and o in granted)
            from .adapters import SemanticEngine
            board=Motherboard(BrainRouter({'bound':BrainBinding(args.brain_id,args.brain_path)}),
                policy,args.archive_root or args.brain_path.parent/'reviews',semantic_engine=SemanticEngine(document_reranker_dir=args.document_reranker_dir))
            adapter=IntegrationAdapter(board)
            if args.operation=='documents':result=adapter.document_context_v2(args.principal,dict(brain='bound',**request))
            else:
                if not args.owner or not args.scope:raise ValueError('host owner/scope binding required')
                api=OperationalMemory(board,{'bound':OperationalBinding(args.owner,args.scope,kind=args.brain_kind,readers=(args.principal,))})
                if modern and {'brain','owner','scope'} & request.keys():raise ValueError('host bindings cannot be selected by payload')
                if args.operation=='project':
                    result=adapter.project_context(args.principal,dict(brain='bound',owner=args.owner,scope=args.scope,**request),api)
                elif args.operation=='record':
                    result=adapter.consolidate_record(args.principal,dict(brain='bound',owner=args.owner,**request),api)
                elif args.operation=='acquire':
                    if set(request)!={'text','evidence_ids'}:raise ValueError('exact acquisition request required')
                    result=board.incremental_information(operational=api).acquire_text(args.principal,'bound',request['text'],evidence_ids=request['evidence_ids'])
                elif args.operation=='rebuild':
                    if set(request)!={'after','limit'}:raise ValueError('exact repair page required')
                    result=adapter.consolidation_rebuild(args.principal,dict(brain='bound',owner=args.owner,**request),api)
                    result['natural']=board.incremental_information(operational=api).rebuild_page(args.principal,'bound',**request)
                else:result=adapter.context_plan(args.principal,dict(brain='bound',owner=args.owner,scope=args.scope,**request),api)
        sys.stdout.write(encode(result)+'\n');return 0
    except (DocumentError,BrainRoutingError,AccessDenied,ValueError,TypeError,KeyError,OSError) as exc:
        code=exc.code if isinstance(exc,DocumentError) else 'wrong_brain_binding' if isinstance(exc,BrainRoutingError) else 'denied' if isinstance(exc,AccessDenied) else 'io_error' if isinstance(exc,OSError) else 'invalid_request'
        sys.stdout.write(encode({'error':{'code':code,'message':str(exc)}})+'\n');return 2


if __name__=='__main__':raise SystemExit(main())
