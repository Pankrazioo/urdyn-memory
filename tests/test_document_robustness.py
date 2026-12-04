import dataclasses
import json
import os
import pytest
from urdyn import DocumentInspection, DocumentError
from urdyn import _documents as docs, _document_cli as cli_module
from test_document_consultation import setup_case, CASES, cli


def capture(tmp_path,monkeypatch):
    cx,_=setup_case(tmp_path,monkeypatch,CASES[0])
    return cx,cx.inspect_documents(CASES[0]['query'],brain_id=cx.urdyn_id)


def test_astra_depth500_python_and_public_subprocess(tmp_path,monkeypatch):
    cx,s=capture(tmp_path/'brain',monkeypatch)
    value=s.to_dict();nested=[]
    for _ in range(500):nested=[nested]
    value['context']['sections'][0]['items'][0]['provenance']=nested
    with pytest.raises(DocumentError) as error:DocumentInspection.from_dict(value)
    assert error.value.code=='invalid_snapshot'
    path=tmp_path/'deep.json';path.write_text(json.dumps(value))
    code,result=cli(tmp_path,'page','--brain-path',str(cx.path),'--brain-id',cx.urdyn_id,'--snapshot',str(path))
    assert code==2 and result['error']['code']=='invalid_snapshot'


@pytest.mark.parametrize('field,value',[('provenance',[['nested']]),('provenance_outcomes',[['id',[]]]),('conflicts_with',[{}]),('content',[]),('chunk_index',True)])
def test_nested_schema_types(tmp_path,monkeypatch,field,value):
    _,s=capture(tmp_path,monkeypatch);data=s.to_dict()
    data['context']['sections'][0]['items'][0][field]=value
    with pytest.raises(DocumentError) as error:DocumentInspection.from_dict(data)
    assert error.value.code=='invalid_snapshot'


def test_page_never_serializes_context_trace_or_outside_rows(tmp_path,monkeypatch):
    _,s=capture(tmp_path,monkeypatch);original=docs.asdict
    forbidden={id(s.context),*(id(c) for c in s.candidates[1:]),*(id(c.trace) for c in s.candidates[1:])}
    def checked(value):
        assert id(value) not in forbidden,'unrequested context/trace/row serialized'
        return original(value)
    monkeypatch.setattr(docs,'asdict',checked)
    assert len(s.page(limit=1)['rows'])==1


def test_export_incremental_limit_cleanup_and_permissions(tmp_path,monkeypatch):
    _,s=capture(tmp_path/'brain',monkeypatch)
    from urdyn import _document_serialization as serializer
    consumed=[]
    def fragments(_):
        consumed.append(1);yield 'é'*100
        consumed.append(2);yield 'tail'
    monkeypatch.setattr(serializer,'iter_json',fragments)
    monkeypatch.setattr(cli_module,'MAX_SNAPSHOT_BYTES',150)
    target=tmp_path/'out.json'
    with pytest.raises(DocumentError) as error:cli_module._export_snapshot(s,target)
    assert error.value.code=='response_too_large' and consumed==[1]
    assert not target.exists() and not list(tmp_path.glob('.urdyn-snapshot-*'))
    monkeypatch.undo()
    cli_module._export_snapshot(s,target)
    assert os.stat(target).st_mode & 0o777==0o600
    assert DocumentInspection.from_dict(json.loads(target.read_text())).to_dict()==s.to_dict()
    before=target.read_bytes()
    with pytest.raises(FileExistsError):cli_module._export_snapshot(s,target)
    assert target.read_bytes()==before and not list(tmp_path.glob('.urdyn-snapshot-*'))


def test_export_overflow_json_exit2(tmp_path,monkeypatch,capsys):
    cx,_=capture(tmp_path/'brain',monkeypatch)
    monkeypatch.setattr(cli_module,'MAX_SNAPSHOT_BYTES',100)
    target=tmp_path/'out.json'
    code=cli_module.main(['inspect',CASES[0]['query'],'--brain-path',str(cx.path),'--brain-id',cx.urdyn_id,'--snapshot-out',str(target)])
    result=capsys.readouterr();assert not result.err
    assert code==2 and json.loads(result.out)['error']['code']=='response_too_large'
    assert not target.exists() and not list(tmp_path.glob('.urdyn-snapshot-*'))


def test_subprocess_export_limit_is_structured(tmp_path,monkeypatch):
    import subprocess,sys
    cx,_=capture(tmp_path/'brain',monkeypatch)
    target=tmp_path/'overflow.json'
    program='import sys; from urdyn import _document_cli as c; c.MAX_SNAPSHOT_BYTES=100; sys.exit(c.main(sys.argv[1:]))'
    env={**os.environ,'PYTHONPATH':str(__import__('pathlib').Path(__file__).resolve().parents[1]/'src'),'PYTHONDONTWRITEBYTECODE':'1','HF_HUB_OFFLINE':'1'}
    result=subprocess.run([sys.executable,'-B','-c',program,'inspect','backup archive','--brain-path',str(cx.path),'--brain-id',cx.urdyn_id,'--snapshot-out',str(target)],env=env,text=True,capture_output=True)
    assert result.returncode==2 and result.stderr==''
    assert json.loads(result.stdout)['error']['code']=='response_too_large'
    assert not target.exists() and not list(tmp_path.glob('.urdyn-snapshot-*'))


@pytest.mark.parametrize('version',[None,'unknown-version',docs.DOCUMENT_CONTRACT_VERSION])
def test_explicit_snapshot_version_api_and_cli(tmp_path,monkeypatch,version):
    cx,s=capture(tmp_path/'brain',monkeypatch)
    value=s.to_dict()
    if version is None:value.pop('contract_version')
    else:value['contract_version']=version
    valid=version==docs.DOCUMENT_CONTRACT_VERSION
    if valid:assert DocumentInspection.from_dict(value).to_dict()==s.to_dict()
    else:
        with pytest.raises(DocumentError) as error:DocumentInspection.from_dict(value)
        assert error.value.code=='invalid_snapshot'
    path=tmp_path/'version.json';path.write_text(json.dumps(value))
    code,result=cli(tmp_path,'page','--brain-path',str(cx.path),'--brain-id',cx.urdyn_id,'--snapshot',str(path))
    assert code==(0 if valid else 2)
    if not valid:assert result['error']['code']=='invalid_snapshot'
    else:assert result['data']['total']==len(s.candidates)


def test_optional_defaults_still_work_api_and_cli(tmp_path,monkeypatch):
    cx,s=capture(tmp_path/'brain',monkeypatch);value=s.to_dict()
    value.pop('informational_completeness');value.pop('retrieval_exhaustiveness')
    for c in value['candidates']:
        c.pop('admitted');c.pop('observation_is_current_at_capture')
    for h in value['retrieval_hits']:
        h.pop('passage_considered');h.pop('passage_selected')
    restored=DocumentInspection.from_dict(value)
    assert restored.informational_completeness=='not_assessed'
    assert all(c.admitted and c.observation_is_current_at_capture for c in restored.candidates)
    assert all(h.passage_considered is None and h.passage_selected is None for h in restored.retrieval_hits)
    path=tmp_path/'optional.json';path.write_text(json.dumps(value))
    code,result=cli(tmp_path,'page','--brain-path',str(cx.path),'--brain-id',cx.urdyn_id,'--snapshot',str(path))
    assert code==0 and result['data']=={**restored.page(),'loaded_caller_snapshot':True,'snapshot_authenticated':False}
