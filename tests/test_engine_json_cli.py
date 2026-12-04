"""Narrow CLI adaptation tests; canonical semantics remain in Core."""
import json
import hashlib
import zipfile
from pathlib import Path
import pytest
from urdyn import Urdyn, backup
from urdyn._engine_cli import main


def invoke(capsys,op,path=None,bid=None,payload=None,archive=None,raw=None):
    args=[op]
    if path is not None:args+=['--brain-path',str(path)]
    if bid is not None:args+=['--brain-id',bid]
    if archive is not None:args+=['--archive',str(archive)]
    if payload is not None or raw is not None:args+=['--input-json',raw if raw is not None else json.dumps(payload)]
    status=main(args);output=capsys.readouterr();assert output.err==''
    value=json.loads(output.out);assert value['contract_version']=='engine-cli-v1'
    return status,value


def test_create_write_query_backup_restore(tmp_path,capsys):
    root=tmp_path/'a';code,out=invoke(capsys,'create',root);assert code==0
    bid=out['brain_id'];cx=Urdyn.open(root)
    _,ev=invoke(capsys,'evidence-add',root,bid,{'content':'synthetic test passed','kind':'test_result'})
    _,old=invoke(capsys,'remember',root,bid,{'content':'Orion runtime Python312','kind':'environment','evidence_ids':[ev['data']['evidence_id']]})
    _,new=invoke(capsys,'remember',root,bid,{'content':'Orion runtime Python313','kind':'environment','supersedes':old['data']['memory_id']})
    _,query=invoke(capsys,'query',root,bid,{'text':'Orion runtime'})
    assert any(h['reference']['memory_id']==new['data']['memory_id'] for h in query['data']['hits'])
    _,negative=invoke(capsys,'query',root,bid,{'text':'penguins tropical orbit Neptune'})
    assert negative['ok'] and negative['data']['hits']==[] and not negative['data']['search_complete']
    assert 'semantic_unavailable' in negative['data']['incomplete_reasons']
    arc=tmp_path/'a.zip';code,_=invoke(capsys,'backup-create',root,bid,archive=arc);assert code==0
    info=json.loads(backup.inspect_backup(arc));assert info['brain_id']==bid and info['format']==1
    before=(root/'.urdyn/memory.db').read_bytes()
    restored=tmp_path/'restored';code,_=invoke(capsys,'backup-restore',restored,bid,archive=arc);assert code==0
    assert (restored/'.urdyn/memory.db').read_bytes()==before
    assert Urdyn.open(restored).timeline()==cx.timeline()


@pytest.mark.parametrize('payload',[[],None,{'content':[]},{'content':'SENSITIVE_PAYLOAD_DO_NOT_ECHO','kind':'nonexistent'},{'content':'x','unknown':'secret'}])
def test_bad_input_never_echoes_content(tmp_path,capsys,payload):
    cx=Urdyn.create(tmp_path/'a')
    code,value=invoke(capsys,'remember',cx.path,cx.urdyn_id,raw=json.dumps(payload))
    assert code==2 and not value['ok'] and 'SENSITIVE' not in json.dumps(value)


def test_identity_missing_reference_and_malformed_json(tmp_path,capsys):
    cx=Urdyn.create(tmp_path/'a')
    for op,bid,payload,expected in [('status','wrong',None,3),('status',None,None,2),('evidence-get',cx.urdyn_id,{'evidence_id':'0'*32},4)]:
        assert invoke(capsys,op,cx.path,bid,payload)[0]==expected
    assert invoke(capsys,'remember',cx.path,cx.urdyn_id,raw='{')[0]==2


def test_bad_archives_and_existing_destination_preserve_data(tmp_path,capsys):
    cx=Urdyn.create(tmp_path/'a');cx.remember('keep unchanged')
    arc=tmp_path/'a.zip';backup.create_backup(cx.path,arc)
    before=(cx.path/'.urdyn/memory.db').read_bytes()
    assert invoke(capsys,'backup-restore',cx.path,cx.urdyn_id,archive=arc)[0]==5
    corrupt=tmp_path/'bad.zip';corrupt.write_bytes(b'not a zip')
    assert invoke(capsys,'backup-inspect',bid=cx.urdyn_id,archive=corrupt)[0]==7
    incompatible=tmp_path/'version.zip'
    with zipfile.ZipFile(arc) as z,zipfile.ZipFile(incompatible,'w') as out:
        for name in z.namelist():
            data=z.read(name)
            if name=='backup.json':
                meta=json.loads(data);meta['format']=999;data=json.dumps(meta).encode()
            out.writestr(name,data)
    assert invoke(capsys,'backup-restore',tmp_path/'new',cx.urdyn_id,archive=incompatible)[0]==7
    assert not (tmp_path/'new').exists()
    assert (cx.path/'.urdyn/memory.db').read_bytes()==before


def test_archive_identity_and_interrupted_stage_refused(tmp_path,capsys):
    a=Urdyn.create(tmp_path/'a');b=Urdyn.create(tmp_path/'b');arc=tmp_path/'a.zip'
    backup.create_backup(a.path,arc)
    assert invoke(capsys,'backup-inspect',bid=b.urdyn_id,archive=arc)[0]==3
    dest=tmp_path/'new';stage=tmp_path/'.new.stage';stage.mkdir();(stage/'keep').write_text('interrupted')
    assert invoke(capsys,'backup-restore',dest,a.urdyn_id,archive=arc)[0]==8
    assert not dest.exists() and (stage/'keep').read_text()=='interrupted'


def test_irrelevant_flags_and_unsafe_seed_are_refused(tmp_path,capsys):
    cx=Urdyn.create(tmp_path/'a')
    for args in [
        ['status','--brain-path',str(cx.path),'--brain-id',cx.urdyn_id,'--profile','general'],
        ['backup-inspect','--archive','anything','--brain-id',cx.urdyn_id,'--brain-path',str(cx.path)],
        ['status','--brain-path',str(cx.path),'--brain-id',cx.urdyn_id,'--archive','anything']]:
        assert main(args)==2
        assert json.loads(capsys.readouterr().out)['error']['code']=='invalid_input'
    code,value=invoke(capsys,'seed',cx.path,cx.urdyn_id,{'paths':['../../private-secret-file']})
    assert code==2 and 'private-secret' not in json.dumps(value)


def test_bounded_input_and_response_are_structured(tmp_path,capsys,monkeypatch):
    from urdyn import _engine_cli
    cx=Urdyn.create(tmp_path/'a')
    payload=tmp_path/'payload.json';payload.write_bytes(b' '*33)
    monkeypatch.setattr(_engine_cli,'MAX_INPUT_BYTES',32)
    assert main(['remember','--brain-path',str(cx.path),'--brain-id',cx.urdyn_id,'--input',str(payload)])==2
    assert json.loads(capsys.readouterr().out)['error']['code']=='invalid_input'
    cx.remember('synthetic large result '*200)
    monkeypatch.setattr(_engine_cli,'MAX_RESPONSE_BYTES',128)
    code,value=invoke(capsys,'state',cx.path,cx.urdyn_id)
    assert code==2 and value['error']['code']=='response_too_large'
    assert 'data' not in value  # no partial success object was published
