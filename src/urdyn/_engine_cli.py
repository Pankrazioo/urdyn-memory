"""Product JSON adaptation of public Engine/backup APIs, without policy changes."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import tempfile
import zipfile
import zlib

from . import Urdyn, UrdynError, UrdynNotFoundError, UrdynAlreadyInitializedError, UrdynSourceError
from . import backup
from ._errors import UrdynStorageIdentityError
from ._lifecycle import lifecycle, lifecycle_many, normalize_location

VERSION='engine-cli-v1'
MAX_INPUT_BYTES=1024*1024
MAX_RESPONSE_BYTES=64*1024*1024
EXIT={'invalid_input':2,'identity_mismatch':3,'not_found':4,'destination_conflict':5,
      'storage_error':6,'archive_invalid':7,'operation_refused':8,'response_too_large':2}

class _Failure(Exception):
    def __init__(self,code,message):super().__init__(message);self.code=code

class _Parser(argparse.ArgumentParser):
    def error(self,message):raise _Failure('invalid_input','Invalid command arguments')

# Only transport syntax is validated here. Memory kinds/states/policy belong to Core.
SCHEMAS={
 'create':{},'open':{},'status':{},'sources':{},'skills':{},'search-index-rebuild':{},
 'remember':{'content':'str','kind':'str','epistemic_state':'str','supersedes':'nullable_str','evidence_ids':'ids','supporting_evidence_ids':'ids'},
 'query':{'text':'str','kinds':'nullable_ids','limit':'int','include_history':'bool'},
 'state':{'kind':'nullable_str'},'history':{'kind':'nullable_str'},
 'evidence-add':{'content':'str','kind':'str'},'evidence-get':{'evidence_id':'str'},
 'conflict-add':{'memory_id_a':'str','memory_id_b':'str'},'conflicts':{'open_only':'bool'},
 'attempt':{'task':'str','approach':'str','outcome':'str','evidence_ids':'ids'},
 'preflight':{'task':'str'},'context':{'task':'str','budget':'int'},
 'seed':{'paths':'ids'},'backup-create':{},'backup-inspect':{},'backup-restore':{},
}
REQUIRED={'remember':('content',),'query':('text',),'evidence-add':('content',),'evidence-get':('evidence_id',),
 'conflict-add':('memory_id_a','memory_id_b'),'attempt':('task','approach','outcome'),'preflight':('task',),'context':('task',),'seed':('paths',)}

def _parser():
    p=_Parser(prog='urdyn json',description='Engine JSON v1; all Brain locations explicit')
    p.add_argument('operation',choices=tuple(SCHEMAS))
    p.add_argument('--brain-path');p.add_argument('--brain-id');p.add_argument('--archive')
    p.add_argument('--profile')
    g=p.add_mutually_exclusive_group();g.add_argument('--input-json');g.add_argument('--input')
    return p

def _payload(args):
    try:
        if args.input:
            with Path(args.input).open('rb') as f:raw=f.read(MAX_INPUT_BYTES+1)
        else:raw=(args.input_json or '{}').encode('utf-8')
        if len(raw)>MAX_INPUT_BYTES:raise _Failure('invalid_input','Input exceeds 1 MiB')
        value=json.loads(raw)
    except (ValueError,UnicodeError,RecursionError) as exc:
        raise _Failure('invalid_input','Input must be a valid JSON object') from exc
    schema=SCHEMAS[args.operation]
    if type(value) is not dict or set(value)-set(schema) or any(k not in value for k in REQUIRED.get(args.operation,())):
        raise _Failure('invalid_input','Invalid operation payload fields')
    for k,v in value.items():
        typ=schema[k]
        valid=(typ=='str' and type(v) is str or typ=='nullable_str' and (v is None or type(v) is str)
            or typ=='int' and type(v) is int or typ=='bool' and type(v) is bool
            or typ in ('ids','nullable_ids') and (typ=='nullable_ids' and v is None or type(v) is list and all(type(i) is str for i in v)))
        if not valid:raise _Failure('invalid_input','Invalid operation payload type')
    return value

def _identity(cx,expected):
    if cx.urdyn_id!=expected:raise _Failure('identity_mismatch','Brain identity does not match the explicit binding')
    return cx

def _evidence(cx,ids):
    try:return [cx.get_evidence(i) for i in ids]
    except ValueError as exc:raise _Failure('not_found','Canonical Evidence not found in this Brain') from exc

def _memory(cx,mid):
    for m in cx.timeline():
        if m.memory_id==mid:return m
    raise _Failure('not_found','Canonical Memory not found in this Brain')

@contextmanager
def _archive_copy(path):
    # Private immutable input for inspect + restore, preventing a changed caller
    # archive from silently restoring an identity different from the one checked.
    with tempfile.TemporaryDirectory(prefix='urdyn-json-archive-') as temporary:
        target=Path(temporary)/'input.zip';size=0
        with Path(path).open('rb') as source, open(os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb') as dest:
            while block:=source.read(1024*1024):
                size+=len(block)
                if size>backup.MAX_ARCHIVE_BYTES:raise _Failure('archive_invalid','Archive exceeds existing backup limit')
                dest.write(block)
        yield target

def _inspect(path,expected):
    try:data=json.loads(backup.inspect_backup(path))
    except (backup.BackupError,UrdynError,zipfile.BadZipFile,zipfile.LargeZipFile,zlib.error,EOFError,UnicodeError,ValueError,RuntimeError) as exc:
        raise _Failure('archive_invalid','Archive is corrupt, incomplete or incompatible') from exc
    if data['brain_id']!=expected:raise _Failure('identity_mismatch','Archive Brain differs from expected identity')
    return data

def _dispatch(args,p):
    op=args.operation
    if args.profile is not None and op!='create':raise _Failure('invalid_input','Profile is only accepted for creation')
    if args.archive is not None and not op.startswith('backup-'):raise _Failure('invalid_input','Archive option is only accepted for backup operations')
    if op=='backup-inspect' and args.brain_path is not None:raise _Failure('invalid_input','Archive inspection does not select a live Brain path')
    if op!='backup-inspect' and not args.brain_path:raise _Failure('invalid_input','Explicit --brain-path required')
    if op!='create' and not args.brain_id:raise _Failure('invalid_input','Explicit --brain-id required')
    if op=='create' and args.brain_id is not None:raise _Failure('invalid_input','Creation generates and returns the Brain identity')
    if op.startswith('backup-') and not args.archive:raise _Failure('invalid_input','Explicit --archive required')
    if op=='create':
        cx=Urdyn.create(args.brain_path,args.profile if args.profile is not None else 'general')
        return cx.urdyn_id,{'brain_id':cx.urdyn_id,'path':str(cx.path),'profile':cx.profile}
    if op in ('backup-inspect','backup-restore'):
        with _archive_copy(args.archive) as archive:
            info=_inspect(archive,args.brain_id)
            if op=='backup-inspect':return args.brain_id,info
            root=normalize_location(args.brain_path)
            # Same lock set as the existing backup owner, including its documented
            # recovery paths. Precondition and restore share one lifecycle hold.
            with lifecycle_many((root,root.parent/('.'+root.name+'.stage'),root.parent/('.'+root.name+'.rollback'))):
                if root.exists() or root.is_symlink():raise _Failure('destination_conflict','Transport restore requires a new destination')
                try:result=json.loads(backup.restore_backup(root,archive))
                except backup.BackupError as exc:raise _Failure('operation_refused','Restore refused; inspect existing recovery state') from exc
                cx=_identity(Urdyn.open(root),args.brain_id)
                return cx.urdyn_id,{**result,'brain_id':cx.urdyn_id,'profile':cx.profile}
    cx=_identity(Urdyn.open(args.brain_path),args.brain_id)
    if op=='open':data={'brain_id':cx.urdyn_id,'profile':cx.profile,'path':str(cx.path)}
    elif op=='status':data={'brain_id':cx.urdyn_id,'profile':cx.profile,'current_memories':len(cx.state()),'historical_memories':len(cx.timeline()),'semantic':cx.semantic_state(),'search_index':cx.search_index_state()}
    elif op=='remember':
        data=cx.remember(**{k:v for k,v in p.items() if k not in ('evidence_ids','supporting_evidence_ids')},
          evidence=_evidence(cx,p.get('evidence_ids',[])),supporting_evidence=_evidence(cx,p.get('supporting_evidence_ids',[])))
    elif op=='query':data=cx.query(**p).to_dict()
    elif op=='state':data=cx.state(**p)
    elif op=='history':data=cx.timeline(**p)
    elif op=='evidence-add':data=cx.add_evidence(**p)
    elif op=='evidence-get':data=_evidence(cx,[p['evidence_id']])[0]
    elif op=='conflict-add':data=cx.record_conflict(_memory(cx,p['memory_id_a']),_memory(cx,p['memory_id_b']))
    elif op=='conflicts':data=cx.open_conflicts() if p.get('open_only',False) else cx.conflicts()
    elif op=='attempt':data=cx.record_attempt(**{k:v for k,v in p.items() if k!='evidence_ids'},evidence=_evidence(cx,p.get('evidence_ids',[])))
    elif op=='preflight':data=cx.preflight(**p)
    elif op=='context':data=cx.context(**p)
    elif op=='sources':data=cx.sources()
    elif op=='skills':data=cx.skills()
    elif op=='seed':data=cx.seed(p['paths'])
    elif op=='search-index-rebuild':data=cx.rebuild_search_index()
    elif op=='backup-create':
        with lifecycle(cx.path):
            _identity(Urdyn.open(cx.path),args.brain_id)
            try:result=json.loads(backup.create_backup(cx.path,args.archive))
            except backup.BackupError as exc:raise _Failure('operation_refused','Backup refused by canonical backup policy') from exc
        data={**result,'brain_id':cx.urdyn_id,'profile':cx.profile}
    return cx.urdyn_id,data

def main(argv):
    operation=None;identity=None
    try:
        args=_parser().parse_args(argv);operation=args.operation
        identity,data=_dispatch(args,_payload(args))
        response={'contract_version':VERSION,'operation':operation,'ok':True,'brain_id':identity,'data':data}
        from ._document_serialization import iter_json
        with tempfile.TemporaryFile('w+b') as output:
            count=0
            for fragment in iter_json(response):
                block=fragment.encode('utf-8');count+=len(block)
                if count>MAX_RESPONSE_BYTES:raise _Failure('response_too_large','Response exceeds 64 MiB')
                output.write(block)
            output.seek(0)
            while block:=output.read(65536):sys.stdout.write(block.decode('ascii'))
            sys.stdout.write('\n')
        return 0
    except _Failure as exc:code=exc.code;message=str(exc)
    except UrdynStorageIdentityError:code='identity_mismatch';message='Manifest and store Brain identities differ'
    except UrdynAlreadyInitializedError:code='destination_conflict';message='Creation destination is already initialized'
    except UrdynSourceError:code='invalid_input';message='Source input refused by canonical policy'
    except (UrdynNotFoundError,FileNotFoundError):code='not_found';message='Requested input not found at explicit location'
    except ValueError:code='invalid_input';message='Invalid operation input or canonical reference'
    except (OSError,UrdynError):code='storage_error';message='Storage operation failed; no automatic repair performed'
    print(json.dumps({'contract_version':VERSION,'operation':operation,'ok':False,'error':{'code':code,'message':message}}))
    return EXIT[code]
