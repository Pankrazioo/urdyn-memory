"""Consultability is separate from semantic/admission quality.

Frozen scores in structural tests are observed-channel replay, not ONNX tests.
The CLI integration uses the installed public console entry point via subprocess.
"""
import dataclasses
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from urdyn import (Urdyn, DocumentReference, DocumentInspection, DocumentError,
                   DOCUMENT_CONTRACT_VERSION)

CASES=json.loads((Path(__file__).parent/'data/document_consultation_v1.json').read_text())

def setup_case(tmp_path,monkeypatch,spec):
    cx=Urdyn.create(tmp_path,'general');seeded={}
    for path,text in spec['docs'].items():
        (tmp_path/path).write_text(text);seeded[path]=cx.seed([path])[0]
    scores={f'{seeded[path].evidence.evidence_id}#{idx}':score for path,entries in spec['semantic_scores'].items() for idx,score in entries.items()}
    monkeypatch.setattr(Urdyn,'_context_evidence_semantic_admitted',lambda *a,**kw:(frozenset(s.evidence.evidence_id for s in seeded.values()),scores))
    return cx,seeded

@pytest.mark.parametrize('spec',CASES,ids=lambda s:s['name'])
@pytest.mark.parametrize('budget',[1,4000])
def test_frozen_omission_resolves_exactly_without_changing_composition(tmp_path,monkeypatch,spec,budget):
    cx,seeded=setup_case(tmp_path,monkeypatch,spec)
    before=cx.context(spec['query'],budget=budget)
    canonical_hash=hashlib.sha256(cx._db_path.read_bytes()).hexdigest()
    snapshot=cx.inspect_documents(spec['query'],brain_id=cx.urdyn_id,budget=budget)
    assert snapshot.context==before
    assert snapshot.context.project_evidence_informational_completeness=='not_assessed'
    excluded=[c for c in snapshot.candidates if not c.trace.selected]
    assert excluded
    target=next(c for c in excluded if any(g in cx.read_document(c.reference).text for g in spec['gold_facts']))
    read=cx.read_document(target.reference)
    assert read.text==cx.get_evidence(target.reference.evidence_id).content[read.start:read.end]
    assert read.reference.observation_id==read.reference.evidence_id
    assert read.observation.source_id==read.reference.source_id
    assert read.observation_is_current
    assert target.trace.reason in ('query_token_coverage','budget')
    assert not any(read.text==i.content for s in snapshot.context.sections for i in s.items)
    assert hashlib.sha256(cx._db_path.read_bytes()).hexdigest()==canonical_hash
    page=snapshot.page(limit=1)
    assert len(page['rows'])==1 and page['total']==len(snapshot.candidates)
    assert 'project_evidence' not in page['context'] # trace is paged, not repeated unbounded
    assert page['informational_completeness']=='not_assessed' and page['search_complete'] is None

def test_one_operation_pagination_and_roundtrip_do_not_search_again(tmp_path,monkeypatch):
    cx,_=setup_case(tmp_path,monkeypatch,CASES[0])
    called=[];original=Urdyn._context_evidence_semantic_admitted
    def counted(*a,**kw):called.append(1);return original(*a,**kw)
    monkeypatch.setattr(Urdyn,'_context_evidence_semantic_admitted',counted)
    snapshot=cx.inspect_documents(CASES[0]['query'],brain_id=cx.urdyn_id)
    assert len(called)==1
    rows=[]
    for offset in range(len(snapshot.candidates)):
        rows.extend(snapshot.page(offset=offset,limit=1)['rows'])
    restored=DocumentInspection.from_dict(snapshot.to_dict())
    assert restored.to_dict()==snapshot.to_dict()
    assert rows==snapshot.to_dict()['candidates']
    assert len(called)==1

def test_observation_change_never_substitutes_current_text(tmp_path,monkeypatch):
    cx,seeded=setup_case(tmp_path,monkeypatch,CASES[0]);spec=CASES[0]
    snapshot=cx.inspect_documents(spec['query'],brain_id=cx.urdyn_id)
    ref=snapshot.candidates[-1].reference;old=cx.read_document(ref)
    (tmp_path/'runbook.md').write_text('Aster current replacement text.')
    assert cx.read_document(ref).text==old.text # file change alone is not a recorded observation
    updated=cx.seed(['runbook.md'])[0]
    with pytest.raises(DocumentError) as err:cx.read_document(ref)
    assert err.value.code=='not_current'
    historic=cx.read_document(ref,allow_history=True)
    assert historic.text==old.text and not historic.observation_is_current
    assert historic.current_observation_id==updated.evidence.evidence_id
    assert snapshot.candidates[-1].observation_is_current_at_capture
    source=cx.read_document_source(ref,offset=1376,limit=69,allow_history=True)
    assert source.text==spec['gold_facts'][0]

@pytest.mark.parametrize('change,code',[
    ({'start':1377},'invalid_reference'),({'chunk_count':999},'invalid_reference'),
    ({'observation_digest':'0'*64},'invalid_reference'),
    ({'evidence_id':'0'*32,'observation_id':'0'*32,'chunk_id':'0'*32+'#5'},'not_found'),
    ({'source_id':'0'*32},'not_found'),({'brain_id':'wrong'},'wrong_brain'),
])
def test_reference_failures_are_explicit(tmp_path,monkeypatch,change,code):
    cx,_=setup_case(tmp_path,monkeypatch,CASES[0]);s=cx.inspect_documents(CASES[0]['query'],brain_id=cx.urdyn_id)
    ref=s.candidates[-1].reference
    with pytest.raises(DocumentError) as err:cx.read_document(dataclasses.replace(ref,**change))
    assert err.value.code==code

def test_brain_isolation_and_invalid_inputs(tmp_path,monkeypatch):
    cx,_=setup_case(tmp_path/'a',monkeypatch,CASES[0]);other=Urdyn.create(tmp_path/'b','general')
    s=cx.inspect_documents(CASES[0]['query'],brain_id=cx.urdyn_id)
    with pytest.raises(DocumentError,match='different Brain'):other.read_document(s.candidates[-1].reference)
    with pytest.raises(DocumentError):cx.inspect_documents('query',brain_id=other.urdyn_id)
    for limit in (0,201,True):
        with pytest.raises(DocumentError):s.page(limit=limit)
    for invalid in ({},None,{'brain_id':cx.urdyn_id}):
        with pytest.raises(DocumentError):DocumentReference.from_dict(invalid)
    with pytest.raises(DocumentError):DocumentInspection.from_dict({'contract_version':'future'})
    for budget in (0,True,1_000_001):
        with pytest.raises(DocumentError):cx.inspect_documents('query',brain_id=cx.urdyn_id,budget=budget)

def test_raw_channel_hits_are_separate_from_admitted_and_selected(tmp_path,monkeypatch):
    cx=Urdyn.create(tmp_path,'general');(tmp_path/'a.md').write_text('Botanical exhibition of orchids.')
    seeded=cx.seed(['a.md'])[0];eid=seeded.evidence.evidence_id
    monkeypatch.setattr(Urdyn,'_context_evidence_semantic_admitted',lambda *a,**kw:(frozenset(),{eid+'#0':0.0}))
    s=cx.inspect_documents('backup archive retention',brain_id=cx.urdyn_id)
    assert not s.candidates
    hit=next(h for h in s.retrieval_hits if h.channel=='semantic')
    assert hit.score==0.0 and not hit.source_admitted and not hit.admitted_via_channel
    assert hit.passage_considered is False and hit.passage_selected is False
    assert cx.read_document(hit.reference).text==seeded.evidence.content

def test_fts_history_and_unicode_source_pagination(tmp_path):
    cx=Urdyn.create(tmp_path,'general');body='archivio backup café π\n'*1000
    (tmp_path/'a.md').write_text(body);seeded=cx.seed(['a.md'])[0]
    s=cx.inspect_documents('archivio backup',brain_id=cx.urdyn_id)
    assert any(h.channel=='fts' and h.score is None for h in s.retrieval_hits)
    ref=next(h.reference for h in s.retrieval_hits if h.channel=='fts')
    with pytest.raises(DocumentError) as err:cx.read_document(ref)
    assert err.value.code=='response_too_large'
    text='';offset=0
    while True:
        result=cx.read_document_source(ref,offset=offset,limit=113)
        text+=result.text
        if result.next_offset is None:break
        offset=result.next_offset
    assert text==body
    (tmp_path/'a.md').write_text(body+'changed');cx.seed(['a.md'])
    s2=cx.inspect_documents('archivio backup',brain_id=cx.urdyn_id)
    old=[h for h in s2.retrieval_hits if h.reference and h.reference.evidence_id==seeded.evidence.evidence_id]
    assert old and all(h.observation_is_current_at_capture is False and not h.source_admitted for h in old)

def test_more_than_one_maximum_page_keeps_every_omission_visible(tmp_path):
    cx=Urdyn.create(tmp_path,'general')
    (tmp_path/'many.md').write_text('\n\n'.join(f'backup archive paragraph {i}.' for i in range(220)))
    cx.seed(['many.md']);snapshot=cx.inspect_documents('backup archive',brain_id=cx.urdyn_id)
    first=snapshot.page(limit=200);second=snapshot.page(offset=first['next_offset'],limit=200)
    assert first['total']==220 and first['next_offset']==200 and second['next_offset'] is None
    rows=first['rows']+second['rows']
    assert [r['trace']['position'] for r in rows]==list(range(220))
    assert sum(not r['trace']['selected'] for r in rows)==219
    assert all(r['trace']['reason']=='query_token_coverage' for r in rows if not r['trace']['selected'])
    assert len(first['context']['sections'][0]['items'])==1

def test_snapshot_inconsistency_and_empty_task_are_structured(tmp_path,monkeypatch):
    cx,_=setup_case(tmp_path,monkeypatch,CASES[0]);s=cx.inspect_documents(CASES[0]['query'],brain_id=cx.urdyn_id)
    value=s.to_dict();value['candidates'][0]['trace']['position']=999
    with pytest.raises(DocumentError):DocumentInspection.from_dict(value)
    with pytest.raises(DocumentError) as err:cx.inspect_documents('',brain_id=cx.urdyn_id)
    assert err.value.code=='invalid_argument'

def cli(tmp_path,*args):
    command=Path(sys.executable).with_name('urdyn')
    assert command.is_file(),'Run integration tests in an environment with the public urdyn console entry point installed'
    env={**os.environ,'PYTHONPATH':str(Path(__file__).resolve().parents[1]/'src'),'PYTHONDONTWRITEBYTECODE':'1','HF_HUB_OFFLINE':'1'}
    result=subprocess.run([str(command),'documents',*args],cwd=tmp_path,env=env,text=True,capture_output=True)
    assert result.stderr==''
    data=json.loads(result.stdout)
    assert data['contract_version']==DOCUMENT_CONTRACT_VERSION
    return result.returncode,data

def test_public_cli_inspect_saved_page_read_history_and_errors(tmp_path):
    cx=Urdyn.create(tmp_path/'brain','general')
    (cx.path/'a.md').write_text(('backup archive encryption. '*30)+'\n\n'+('backup archive retention. '*30))
    cx.seed(['a.md']);common=['--brain-path',str(cx.path),'--brain-id',cx.urdyn_id]
    saved=tmp_path/'capture.json'
    code,data=cli(tmp_path,'inspect','backup archive',*common,'--limit','1','--snapshot-out',str(saved))
    assert code==0 and data['ok'];snapshot_id=data['data']['snapshot_id']
    code,data=cli(tmp_path,'page',*common,'--snapshot',str(saved),'--offset','1','--limit','1')
    row=data['data']['rows'][0];assert code==0 and data['data']['snapshot_id']==snapshot_id
    assert not row['trace']['selected'] and row['trace']['reason']=='query_token_coverage'
    reference=json.dumps(row['reference'])
    code,data=cli(tmp_path,'read',*common,'--reference-json',reference)
    assert code==0 and 'retention' in data['data']['text']
    (cx.path/'a.md').write_text('backup archive new observation.');cx.seed(['a.md'])
    code,data=cli(tmp_path,'read',*common,'--reference-json',reference)
    assert code==5 and data['error']['code']=='not_current'
    code,data=cli(tmp_path,'read',*common,'--reference-json',reference,'--allow-history')
    assert code==0 and 'retention' in data['data']['text'] and not data['data']['observation_is_current']
    code,data=cli(tmp_path,'read',*common,'--reference-json','{}')
    assert code==2 and data['error']['code']=='invalid_reference'
    code,data=cli(tmp_path,'inspect','backup archive',*common,'--limit','0')
    assert code==2
    code,data=cli(tmp_path,'read','--brain-path',str(cx.path),'--brain-id','wrong','--reference-json',reference)
    assert code==3 and data['error']['code']=='wrong_brain'
    code,data=cli(tmp_path,'read',*common)
    assert code==2 and data['error']['code']=='invalid_argument'
    code,data=cli(tmp_path,'inspect','',*common)
    assert code==2 and data['error']['code']=='invalid_argument'
    bad=tmp_path/'bad-snapshot.json';bad.write_text('{')
    code,data=cli(tmp_path,'page',*common,'--snapshot',str(bad))
    assert code==2 and data['error']['code']=='invalid_snapshot'

@pytest.mark.parametrize('spec',CASES[1:],ids=lambda s:s['name'])
def test_public_cli_reads_frozen_distinctive_exclusions(tmp_path,spec):
    cx=Urdyn.create(tmp_path/'brain','general')
    for path,text in spec['docs'].items():
        (cx.path/path).write_text(text);cx.seed([path])
    common=['--brain-path',str(cx.path),'--brain-id',cx.urdyn_id]
    code,data=cli(tmp_path,'inspect',spec['query'],*common,'--limit','200')
    assert code==0
    omitted=next(r for r in data['data']['rows'] if not r['trace']['selected'])
    assert omitted['trace']['reason']=='query_token_coverage'
    code,read=cli(tmp_path,'read',*common,'--reference-json',json.dumps(omitted['reference']))
    assert code==0 and spec['gold_facts'][1] in read['data']['text']
    assert read['data']['text']==cx.get_evidence(read['data']['reference']['evidence_id']).content[read['data']['start']:read['data']['end']]

def test_cli_not_found_and_failed_export_preserve_originals(tmp_path):
    cx=Urdyn.create(tmp_path/'brain','general');(cx.path/'a.md').write_text('backup archive retention.')
    cx.seed(['a.md']);capture=cx.inspect_documents('backup archive',brain_id=cx.urdyn_id)
    common=['--brain-path',str(cx.path),'--brain-id',cx.urdyn_id]
    ref=capture.candidates[0].reference.to_dict();ref['source_id']='0'*32
    code,data=cli(tmp_path,'read',*common,'--reference-json',json.dumps(ref))
    assert code==4 and data['error']['code']=='not_found'
    existing=tmp_path/'already-saved.json';existing.write_text('preserve this file')
    before=hashlib.sha256(cx._db_path.read_bytes()).hexdigest()
    code,data=cli(tmp_path,'inspect','backup archive',*common,'--snapshot-out',str(existing))
    assert code==6 and data['error']['code']=='storage_error'
    assert existing.read_text()=='preserve this file'
    assert hashlib.sha256(cx._db_path.read_bytes()).hexdigest()==before
