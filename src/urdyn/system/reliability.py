"""Opt-in host-owned byte receipts and QUIESCENT operational snapshots.

Not authentication, an OS sandbox, or an atomic multi-database transaction.
No retention job, automatic query persistence, policy execution or activation.
"""
import dataclasses
from contextlib import closing
import datetime as dt
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import sys
from uuid import uuid4

PAYLOAD = 'urdyn-payload-receipt-v1'
SNAPSHOT = 'urdyn-operational-backup-v1'
MAX_JSON = 2 * 1024 * 1024
MAX_FILE = 512 * 1024 * 1024

class IntegrityError(ValueError):
    """Integrity/compatibility unavailable or violated; no verified result."""


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                      allow_nan=False, default=lambda x: x.isoformat() if isinstance(x, dt.datetime) else _unsupported()).encode('utf-8')


def _unsupported():
    raise IntegrityError('unsupported JSON value')


def parse(raw):
    if not isinstance(raw, bytes) or len(raw)>MAX_JSON:raise IntegrityError('bounded UTF-8 JSON bytes required')
    def unique(pairs):
        out={}
        for k,v in pairs:
            if k in out:raise IntegrityError('duplicate JSON key')
            out[k]=v
        return out
    try:return json.loads(raw.decode('utf-8'), object_pairs_hook=unique,
                          parse_constant=lambda _: _unsupported())
    except (ValueError, UnicodeError, RecursionError) as e:raise IntegrityError('invalid strict UTF-8 JSON') from e


def digest(raw):return hashlib.sha256(raw).hexdigest()


def _read(path, limit=MAX_JSON):
    fd=os.open(path, os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):raise IntegrityError('regular file required')
        data=f.read(limit+1)
    if len(data)>limit:raise IntegrityError('file exceeds limit')
    return data


def _write(path, raw):
    with Path(path).open('xb') as f:f.write(raw);f.flush();os.fsync(f.fileno())


def _sync(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(fd)
    finally:os.close(fd)


def _hashfile(path):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW);total=0;h=hashlib.sha256()
    with os.fdopen(fd,'rb') as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):raise IntegrityError('regular file required')
        while block:=f.read(1024*1024):
            total+=len(block)
            if total>MAX_FILE:raise IntegrityError('snapshot file exceeds limit')
            h.update(block)
    return {'bytes':total,'sha256':h.hexdigest()}


def _anchor(raw, expected):
    if not isinstance(expected,str) or len(expected)!=64:raise IntegrityError('trusted external SHA-256 required; integrity NOT VERIFIED')
    if digest(raw)!=expected:raise IntegrityError('trusted digest mismatch')


def _metadata(packet):
    if not isinstance(packet,dict):raise IntegrityError('JSON object required')
    items=packet.get('items',[])
    if not isinstance(items,list) or any(not isinstance(i,dict) for i in items):raise IntegrityError('items must be JSON records')
    return {'brain_id':packet.get('brain_id'),'scope':packet.get('scope'),
            'owner':packet.get('owner'),'contract_version':packet.get('contract_version'),
            'brain_revision':None,
            'record_revisions':[{k:i.get(k) for k in ('memory_id','record_id','version')}
                                for i in items],
            'revision_scope':'delivered records only; no global Brain revision attested'}


def capture_payload(raw, destination, *, authorized=False):
    """Persist EXACT supplied bytes; caller must retain returned anchor separately.

    Destination is a trusted host path, never a field from agent query JSON.
    Interrupted captures remain inspectable; missing receipt means incomplete.
    """
    if authorized is not True:raise IntegrityError('explicit persistence authorization required')
    packet=parse(raw);metadata=_metadata(packet);root=Path(destination)
    receipt={'contract':PAYLOAD,'capture_id':uuid4().hex,'bytes':len(raw),
             'sha256':digest(raw),'metadata':metadata,'authentication':'NOT PROVIDED',
             'interpretation':'separate untrusted agent artifact; never part of payload'}
    receipt_raw=encode(receipt)
    if len(receipt_raw)>MAX_JSON:raise IntegrityError('receipt metadata exceeds bound')
    root.mkdir(mode=0o700)  # exclusive; never replaces a previous capture
    _write(root/'payload.json',raw)
    _write(root/'receipt.json',receipt_raw);_sync(root);_sync(root.parent)
    return {'receipt_sha256':digest(receipt_raw),'payload_sha256':receipt['sha256'],
            'authentication':'NOT PROVIDED','destination':str(root)}


def verify_payload(root, *, expected_receipt_sha256):
    """No anchor -> no verification. Do not trust an anchor beside mutable data."""
    root=Path(root);receipt_raw=_read(root/'receipt.json');_anchor(receipt_raw,expected_receipt_sha256)
    receipt=parse(receipt_raw)
    if receipt.get('contract')!=PAYLOAD:raise IntegrityError('unsupported receipt contract')
    raw=_read(root/'payload.json')
    if receipt['bytes']!=len(raw) or receipt['sha256']!=digest(raw):raise IntegrityError('payload modified')
    if receipt['metadata']!=_metadata(parse(raw)):raise IntegrityError('payload metadata mismatch')
    return {'status':'VERIFIED_AGAINST_HOST_ANCHOR','payload':raw,'receipt':receipt,
            'authentication':'NOT PROVIDED'}


def _implementation():
    package=Path(__file__).resolve().parent.parent
    files=[*package.rglob('*.py'),package/'system'/'document_rank_model.json']
    return {str(p.relative_to(package)):_hashfile(p)['sha256'] for p in sorted(files) if p.is_file()}


def _dependencies():
    result={}
    for name in ('numpy','onnxruntime','tokenizers','huggingface-hub'):
        try:result[name]=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:result[name]=None
    return result


def _is_operational(memory):
    from .operational import SCHEMA
    try:record=json.loads(memory.content)
    except (TypeError,ValueError):return False
    return isinstance(record,dict) and record.get('schema')==SCHEMA


def _projection(handle):
    memories=handle.timeline();eids=sorted({eid for m in memories for eid in m.evidence_ids})
    return {'brain_id':handle.urdyn_id,'profile':handle.profile,
            'timeline':[dataclasses.asdict(m) for m in memories],
            'state':[m.memory_id for m in handle.state()],
            'evidence':[dataclasses.asdict(handle.get_evidence(e)) for e in eids],
            'conflicts':[dataclasses.asdict(c) for c in handle.conflicts()],
            'sources':[dataclasses.asdict(s) for s in handle.sources()],
            'skills':[dataclasses.asdict(s) for s in handle.skills()]}


def _reviews(path, handle):
    """Archive-owner inspection for backup, not a replacement retrieval query."""
    if not Path(path).exists():return None
    from . import NeuronExperience
    archive=NeuronExperience.open_existing(path,handle.urdyn_id)
    with archive.connect() as db:
        if db.execute('PRAGMA integrity_check').fetchall()!=[('ok',)]:raise IntegrityError('review database corrupt')
        rows=db.execute('SELECT * FROM associations ORDER BY id').fetchall()
        contexts=db.execute('SELECT * FROM contexts ORDER BY association_id').fetchall()
    memories={m.memory_id:m for m in handle.timeline()};ids={r[0] for r in rows}
    for row in rows:
        if len(row)!=9:raise IntegrityError('incompatible review schema')
        aid,trigger,expansion,relation,mid,sha,proposer,reviewer,status=row
        if mid not in memories or digest(memories[mid].content.encode())!=sha:raise IntegrityError('review canonical binding corrupt')
        if status not in {'proposed','approved','rejected','invalidated'} or relation not in {'synonym','distinction','exception','relation'}:raise IntegrityError('invalid review state')
        if status in {'approved','rejected'} and (not reviewer or reviewer==proposer):raise IntegrityError('invalid review approval')
    if {r[0] for r in contexts}!=ids or len(contexts)!=len(ids):raise IntegrityError('review contexts incomplete')
    return {'associations':rows,'contexts':contexts}


def _file_set(root, review):
    names={'canonical.zip','binding.json','versions.json','verification.json'}
    if review:names.add('review.sqlite')
    return names


def create_operational_backup(adapter, principal, brain, owner, operational, destination, *,
                              authorized=False, writers_stopped=False, source_reference, policy_reference):
    """Host must stop ALL writers/reviewers, including other processes, first.

    Canonical lock and before/after comparisons add detection, not cross-DB atomicity.
    Output is complete only once manifest.json exists and its anchor is retained.
    """
    if authorized is not True or writers_stopped is not True:raise IntegrityError('authorized offline backup requires all writers/reviewers stopped')
    if not isinstance(source_reference,str) or not source_reference or not isinstance(policy_reference,str) or not policy_reference:raise IntegrityError('explicit host code and policy references required')
    if operational.system is not adapter.motherboard:raise IntegrityError('same Motherboard required')
    handle,binding=operational._open(principal,brain,owner,'backup')
    if principal!=owner:raise IntegrityError('backup requires owner')
    root=Path(destination);archive_path=adapter.motherboard.archive_root / (digest(handle.urdyn_id.encode())+'.sqlite')
    if root.resolve().is_relative_to(handle.path.resolve()) or root.resolve().is_relative_to(adapter.motherboard.archive_root.resolve()):raise IntegrityError('backup destination must be separate')
    from urdyn._lifecycle import lifecycle
    from urdyn import backup
    with lifecycle(handle.path):
        projection=_projection(handle);reviews=_reviews(archive_path,handle)
        root.mkdir(mode=0o700)
        backup.create_backup(handle.path,root/'canonical.zip')
        if reviews is not None:
            with closing(sqlite3.connect(archive_path.resolve().as_uri()+'?mode=ro',uri=True)) as src:
                with closing(sqlite3.connect(root/'review.sqlite')) as dst:
                    src.backup(dst)
                    # Normalize ONLY the newly owned snapshot, not the source.
                    # A WAL-mode source must not leave external snapshot sidecars.
                    if dst.execute('PRAGMA journal_mode=DELETE').fetchone()!=('delete',):
                        raise IntegrityError('review snapshot is not standalone')
            if _reviews(root/'review.sqlite',handle)!=reviews:raise IntegrityError('review snapshot changed')
        if encode(projection)!=encode(_projection(handle)) or reviews!=_reviews(archive_path,handle):raise IntegrityError('source changed; snapshot incomplete')
        _write(root/'binding.json',encode({'brain_alias':brain,'brain_id':handle.urdyn_id,'binding':dataclasses.asdict(binding)}))
        _write(root/'versions.json',encode({'source_reference':source_reference,'policy_reference':policy_reference,
               'policy_mode':'host-supplied; no executable policy restored','python':sys.version,
               'implementation_sha256':_implementation(),'optional_dependencies':_dependencies(),
               'semantic_artifacts':'index excluded; rebuild using separately preserved offline model/environment'}))
        _write(root/'verification.json',encode({'canonical_projection_sha256':digest(encode(projection)),
               'reviews_projection_sha256':digest(encode(reviews)),'review_present':reviews is not None}))
        files={name:_hashfile(root/name) for name in sorted(_file_set(root,reviews is not None))}
        for name in files:
            with (root/name).open('rb') as f:os.fsync(f.fileno())
        raw=encode({'contract':SNAPSHOT,'brain_id':handle.urdyn_id,'files':files,
                    'review_present':reviews is not None,'mode':'OFFLINE_HOST_QUIESCENCE_REQUIRED'})
        _write(root/'manifest.json',raw);_sync(root);_sync(root.parent)
    return {'manifest_sha256':digest(raw),'brain_id':handle.urdyn_id,'destination':str(root),
            'authentication':'NOT PROVIDED','mode':'OFFLINE_HOST_QUIESCENCE_REQUIRED'}


def restore_operational_backup(source, destination, *, expected_manifest_sha256,
                               expected_source_reference, security):
    """Restore into a NEW root, verify semantics before returning a usable binding.

    Failed roots are retained for inspection, never activated or reused implicitly.
    Security is trusted host code, never loaded/executed from the backup.
    """
    from urdyn import backup, Urdyn, BrainRouter, BrainBinding
    from . import Motherboard,SecurityAdapter
    from .operational import OperationalMemory,OperationalBinding
    if not isinstance(security,SecurityAdapter):raise IntegrityError('explicit host SecurityAdapter required')
    src=Path(source);raw=_read(src/'manifest.json');_anchor(raw,expected_manifest_sha256);manifest=parse(raw)
    if manifest.get('contract')!=SNAPSHOT or type(manifest.get('review_present')) is not bool:raise IntegrityError('incompatible snapshot')
    names=_file_set(src,manifest['review_present'])
    if set(manifest['files'])!=names:raise IntegrityError('incomplete snapshot description')
    for name in names:
        if _hashfile(src/name)!=manifest['files'][name]:raise IntegrityError('snapshot file modified')
    versions=parse(_read(src/'versions.json'))
    if versions['source_reference']!=expected_source_reference or versions['implementation_sha256']!=_implementation():raise IntegrityError('source compatibility not established')
    root=Path(destination);root.mkdir(mode=0o700);snapshot=root/'snapshot';snapshot.mkdir()
    # Copy and recheck the actual bytes used by restore, not just a prior path.
    for name in names:
        fd=os.open(src/name,os.O_RDONLY|os.O_NOFOLLOW)
        with os.fdopen(fd,'rb') as f, (snapshot/name).open('xb') as out:
            total=0
            while block:=f.read(1024*1024):
                total+=len(block)
                if total>MAX_FILE:raise IntegrityError('snapshot grew beyond file bound')
                out.write(block)
            out.flush();os.fsync(out.fileno())
        if _hashfile(snapshot/name)!=manifest['files'][name]:raise IntegrityError('snapshot changed during copy')
    binding_data=parse(_read(snapshot/'binding.json'));verification=parse(_read(snapshot/'verification.json'))
    if versions!=parse(_read(snapshot/'versions.json')):raise IntegrityError('versions changed during copy')
    binding_data['binding']['readers']=tuple(binding_data['binding']['readers'])
    binding=OperationalBinding(**binding_data['binding']);alias=binding_data['brain_alias'];bid=manifest['brain_id']
    if binding_data['brain_id']!=bid or verification['review_present']!=manifest['review_present']:raise IntegrityError('snapshot binding mismatch')
    backup.restore_backup(root/'Brain',snapshot/'canonical.zip');handle=Urdyn.open(root/'Brain')
    if handle.urdyn_id!=bid or digest(encode(_projection(handle)))!=verification['canonical_projection_sha256']:raise IntegrityError('restored canonical projection mismatch')
    reviews=root/'reviews';reviews.mkdir();review_path=reviews/(digest(bid.encode())+'.sqlite')
    if manifest['review_present']:shutil.copyfile(snapshot/'review.sqlite',review_path)
    if manifest['review_present']:
        with review_path.open('rb') as f:os.fsync(f.fileno())
    _sync(reviews);_sync(snapshot)
    restored_reviews=_reviews(review_path,handle)
    if digest(encode(restored_reviews))!=verification['reviews_projection_sha256']:raise IntegrityError('restored review projection mismatch')
    board=Motherboard(BrainRouter({alias:BrainBinding(bid,handle.path)}),security,reviews)
    api=OperationalMemory(board,{alias:binding})
    # Decode the operational history under the restored Brain/scope/owner
    # binding. A Brain may also hold records of other projects; the binding
    # must govern at least one record when the Brain holds any.
    governed=operational=0
    for memory in handle.timeline():
        if api._decode(memory,handle,binding) is not None:governed+=1
        elif _is_operational(memory):operational+=1
    if operational and not governed:raise IntegrityError('snapshot binding governs no operational record')
    report={'status':'RESTORED_AND_VERIFIED','brain_id':bid,'brain_alias':alias,
            'history_count':len(handle.timeline()),'review_present':manifest['review_present'],
            'policy':'supplied by host; no authentication claimed','semantic':'index absent; prepare offline if required'}
    _write(root/'RESTORE-OK.json',encode(report));_sync(root);_sync(root.parent)
    return board,api,report
