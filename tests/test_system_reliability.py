"""Host anchors, exact bytes and quiescent composite recovery, not authentication."""
import json
import hashlib
import sqlite3
from pathlib import Path
import pytest
from urdyn.system import IntegrationAdapter,SecurityAdapter,AccessDenied
from urdyn.system.reliability import IntegrityError,encode
from test_system_operational_profile import lab,put,experience
from test_system_contextual_priority import ask


def test_exact_bytes_and_long_payload(tmp_path):
    raw=b' { "items": [], "text": "'+b'y'*280+b'", "brain_id":"abc", "scope":"one" }\n'
    adapter=IntegrationAdapter;root=tmp_path/'capture'
    with pytest.raises(IntegrityError):adapter.capture_payload(raw,root)
    assert not root.exists()
    receipt=adapter.capture_payload(raw,root,authorized=True)
    assert (root/'payload.json').read_bytes()==raw
    read=adapter.verify_payload(root,expected_receipt_sha256=receipt['receipt_sha256'])
    assert read['payload']==raw and read['receipt']['metadata']['brain_revision'] is None
    with pytest.raises(FileExistsError):adapter.capture_payload(raw,root,authorized=True)
    (tmp_path/'interpretation.json').write_text('{"claim":"not canonical"}')
    assert adapter.verify_payload(root,expected_receipt_sha256=receipt['receipt_sha256'])['payload']==raw


@pytest.mark.parametrize('tamper',['payload','receipt','both','no_anchor','missing'])
def test_tampering_and_unverifiable_are_not_verified(tmp_path,tamper):
    root=tmp_path/'capture';r=IntegrationAdapter.capture_payload(b'{"items":[]}',root,authorized=True)
    if tamper in ('payload','both'):(root/'payload.json').write_bytes(b'{"changed":true}')
    if tamper in ('receipt','both'):
        d=json.loads((root/'receipt.json').read_text());d['sha256']=hashlib.sha256((root/'payload.json').read_bytes()).hexdigest();d['bytes']=(root/'payload.json').stat().st_size;d['metadata']['scope']='forged';(root/'receipt.json').write_bytes(encode(d))
    if tamper=='missing':(root/'receipt.json').unlink() # only this test's fresh synthetic output
    with pytest.raises((IntegrityError,OSError)):
        IntegrationAdapter.verify_payload(root,expected_receipt_sha256=None if tamper=='no_anchor' else r['receipt_sha256'])


@pytest.mark.parametrize('raw',[b'[]',b'{"a":1,"a":2}',b'{"x":NaN}',b'\xff',b'{"items":0}'])
def test_invalid_payload_not_persisted(tmp_path,raw):
    with pytest.raises(IntegrityError):IntegrationAdapter.capture_payload(raw,tmp_path/'bad',authorized=True)
    assert not (tmp_path/'bad').exists()


def seed(lab):
    old=put(lab,key='decision',category='decision',value='old')
    current=put(lab,key='decision',category='decision',expected_revision=old['memory_id'],value='current '+('y'*280))
    profile=put(lab,key='profile',category='role')
    e=experience(lab,support=[current['memory_id']]);lab[3].review_experience('reviewer','personal','alice',e['review_id'],approve=True)
    return old,current,profile,e


def backup(lab,path):
    return IntegrationAdapter(lab[2]).backup_operational('alice','personal','alice',lab[3],path,authorized=True,writers_stopped=True,source_reference='test-source',policy_reference='local test policy')


def restore(src,dst,receipt,**kw):
    return IntegrationAdapter.restore_operational(src,dst,expected_manifest_sha256=receipt['manifest_sha256'],expected_source_reference=kw.get('reference','test-source'),security=kw.get('security',SecurityAdapter(lambda p,b,o:p in ('alice','reviewer','tool'))))


def test_composite_restore_history_review_binding_and_context(lab,tmp_path,monkeypatch):
    old,current,profile,exp=seed(lab);src=tmp_path/'snapshot';r=backup(lab,src)
    timeline=lab[0].timeline();before=lab[3].records('alice','personal','alice',history=True)
    board,api,report=restore(src,tmp_path/'restore',r)
    assert report['status']=='RESTORED_AND_VERIFIED' and report['review_present']
    assert api.records('alice','personal','alice',history=True)==before
    assert board.brain_adapter.open('alice','personal','read').timeline()==timeline
    with pytest.raises(AccessDenied):api.records('bob','personal','alice')
    # Same existing public natural endpoint; isolate composition from model availability.
    restored=(board.brain_adapter.open('alice','personal','read'),lab[1],board,api)
    packet=ask(restored,monkeypatch,{current['memory_id']:.9,profile['memory_id']:.8,exp['memory_id']:.7},tags=['lab'],budget=8192)
    assert {current['memory_id'],profile['memory_id'],exp['memory_id']}=={i['memory_id'] for i in packet['items']}
    item=next(i for i in packet['items'] if i['category']=='experience');assert item['review_id']==exp['review_id'] and item['epistemic_state']=='inferred'
    assert lab[0].timeline()==timeline
    assert not (tmp_path/'restore/Brain/.urdyn/semantic_index.db').exists()
    (tmp_path/'restore/Brain/marker').write_text('existing destination')
    with pytest.raises(FileExistsError):restore(src,tmp_path/'restore',r)
    assert (tmp_path/'restore/Brain/marker').read_text()=='existing destination'


def test_backup_requires_authorization_quiescence_and_owner(lab,tmp_path):
    adapter=IntegrationAdapter(lab[2])
    for authorized,stopped in [(False,True),(True,False)]:
        with pytest.raises(IntegrityError):adapter.backup_operational('alice','personal','alice',lab[3],tmp_path/'denied',authorized=authorized,writers_stopped=stopped,source_reference='test',policy_reference='test')
    assert not (tmp_path/'denied').exists()
    with pytest.raises((IntegrityError,AccessDenied)):adapter.backup_operational('bob','personal','alice',lab[3],tmp_path/'denied',authorized=True,writers_stopped=True,source_reference='test',policy_reference='test')


@pytest.mark.parametrize('fault',['corrupt','missing','reference','contract','binding','projection','review_identity'])
def test_restore_rejects_bad_snapshots(lab,tmp_path,fault):
    seed(lab);src=tmp_path/'snapshot';receipt=backup(lab,src);manifest=json.loads((src/'manifest.json').read_text())
    if fault=='corrupt':(src/'canonical.zip').write_bytes(b'corrupted')
    if fault=='missing':(src/'review.sqlite').unlink()
    if fault=='contract':manifest['contract']='unknown'
    if fault=='binding':
        d=json.loads((src/'binding.json').read_text());d['binding']['scope']='wrong';(src/'binding.json').write_bytes(encode(d))
    if fault=='projection':
        d=json.loads((src/'verification.json').read_text());d['canonical_projection_sha256']='0'*64;(src/'verification.json').write_bytes(encode(d))
    if fault=='review_identity':
        with sqlite3.connect(src/'review.sqlite') as db:db.execute("UPDATE identity SET id='foreign'")
    # The last cases simulate an incompatible, internally rehashed package to
    # demonstrate semantic verification beyond file-copy/hash success.
    if fault in ('contract','binding','projection','review_identity'):
        for name in manifest['files']:
            data=(src/name).read_bytes();manifest['files'][name]={'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
        raw=encode(manifest);(src/'manifest.json').write_bytes(raw);receipt['manifest_sha256']=hashlib.sha256(raw).hexdigest()
    with pytest.raises((IntegrityError,ValueError,OSError,sqlite3.Error)):restore(src,tmp_path/'restore',receipt,reference='wrong' if fault=='reference' else 'test-source')
    assert not (tmp_path/'restore/RESTORE-OK.json').exists()


def test_without_review_archive_is_explicit(lab,tmp_path):
    put(lab);r=backup(lab,tmp_path/'snapshot');board,api,report=restore(tmp_path/'snapshot',tmp_path/'restore',r)
    assert not report['review_present'] and not list((tmp_path/'restore/reviews').iterdir())
    assert api.records('alice','personal','alice')


def test_capture_context_is_opt_in_authorized_and_excludes_model_interpretation(lab,tmp_path,monkeypatch):
    r=put(lab,key='decision',category='decision',value='y'*280)
    monkeypatch.setattr(lab[2],'query',lambda *a,**kw:dict(canonical=dict(hits=[dict(memory=dict(memory_id=r['memory_id']))],search_complete=True,incomplete_reasons=[]),neuron_status='available',associations=[],neuron_queries=[]))
    monkeypatch.setattr(lab[2].semantic_engine,'operational_candidates',lambda _: {r['memory_id']:dict(score=.9)})
    adapter=IntegrationAdapter(lab[2]);req=dict(brain='personal',owner='alice',scope='project:one',task='test',budget=8192)
    receipt=adapter.capture_context('alice',req,lab[3],tmp_path/'capture',authorized=True)
    verified=adapter.verify_payload(tmp_path/'capture',expected_receipt_sha256=receipt['receipt_sha256'])
    packet=json.loads(verified['payload']);assert packet['items'][0]['value']=='y'*280
    assert verified['receipt']['metadata']['record_revisions'][0]['memory_id']==r['memory_id']
    with pytest.raises(AccessDenied):adapter.capture_context('bob',req,lab[3],tmp_path/'denied',authorized=True)
    assert not (tmp_path/'denied').exists()

@pytest.mark.parametrize('change',['canonical','review'])
def test_detected_activity_leaves_no_completed_snapshot(lab,tmp_path,monkeypatch,change):
    seed(lab)
    from urdyn import backup as core
    original=core.create_backup
    def active(*args):
        result=original(*args)
        if change=='canonical':put(lab,key='during-backup')
        else:
            archive=lab[2].experience_archive(lab[0]);archive.propose('new','new','relation',lab[0].state()[0],'alice',context='project:one')
        return result
    monkeypatch.setattr(core,'create_backup',active)
    with pytest.raises(IntegrityError,match='changed'):backup(lab,tmp_path/'incomplete')
    assert not (tmp_path/'incomplete/manifest.json').exists()


def test_capture_failure_never_returns_completed_receipt(tmp_path,monkeypatch):
    from urdyn.system import reliability
    original=reliability._write
    def fail_receipt(path,raw):
        if path.name=='receipt.json':raise OSError('synthetic disk failure')
        original(path,raw)
    monkeypatch.setattr(reliability,'_write',fail_receipt)
    with pytest.raises(OSError):IntegrationAdapter.capture_payload(b'{}',tmp_path/'partial',authorized=True)
    assert (tmp_path/'partial/payload.json').exists() and not (tmp_path/'partial/receipt.json').exists()
    with pytest.raises(OSError):IntegrationAdapter.verify_payload(tmp_path/'partial',expected_receipt_sha256='0'*64)


def test_wal_review_snapshot_closes_and_is_self_contained(lab,tmp_path):
    seed(lab)
    archive=lab[2].experience_archive(lab[0])
    # Only this new synthetic archive: committed WAL is included through SQLite
    # backup, not by copying a possibly incomplete bare database file.
    db=sqlite3.connect(archive.path)
    try:
        db.execute('PRAGMA journal_mode=WAL')
        archive.propose('wal','wal association','relation',lab[0].state()[0],'alice',context='project:one')
        r=backup(lab,tmp_path/'snapshot')
    finally:db.close()
    board,api,report=restore(tmp_path/'snapshot',tmp_path/'restore',r)
    assert report['review_present'] and (tmp_path/'restore/RESTORE-OK.json').is_file()
    assert not (tmp_path/'snapshot/review.sqlite-wal').exists()
