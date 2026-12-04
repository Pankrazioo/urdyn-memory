"""Audit regressions: canonical identity, metamorphic query case and scope."""
import pytest
from types import SimpleNamespace as N
from urdyn import Urdyn,BrainRouter,BrainBinding,DocumentReference
from urdyn.system import Motherboard,SecurityAdapter
from urdyn.system.composition import select_passages

def board(tmp_path,body):
 b=Urdyn.create(tmp_path/'brain','general');(b.path/'record.md').write_text(body);b.seed(['record.md'])
 return b,Motherboard(BrainRouter({'a':BrainBinding(b.urdyn_id,b.path)}),SecurityAdapter(lambda *a:True),tmp_path/'neurons')

def test_duplicate_content_has_distinct_canonical_identity(tmp_path):
 body='Tern locked.\n\nTern locked.\n\n'+'Archive handling notice. '+('Binding quality is inspected by archive staff. '*35)
 b,s=board(tmp_path,body);r=s.document_context('reader','a','Tern locked')
 items=[i for sec in r['context']['sections'] for i in sec['items']]
 assert len(items)==2
 assert [r['chunk_index'] for r in r['references']]==[0,1]
 for i,ref in zip(items,r['references'],strict=True):
  assert i['chunk_index']==ref['chunk_index']
  assert i['chunk_id']==ref['chunk_id']==f"{i['entity_id']}#{i['chunk_index']}"
  assert i['start']==ref['start'] and i['end']==ref['end']
  assert b.read_document(DocumentReference.from_dict(ref)).text==i['content']
 assert items[0]['start']!=items[1]['start']

@pytest.mark.parametrize('verb',['Describe','Outline','Explain','Summarize'])
def test_sentence_initial_case_is_not_an_entity_requirement(tmp_path,verb):
 _,s=board(tmp_path,'The evacuation route uses the western stairs. Emergency evacuation notices direct staff to the western stairs.')
 a=s.document_context('reader','a',verb+' the evacuation route.')
 b=s.document_context('reader','a',verb.lower()+' the evacuation route.')
 assert a['references'] and a['references']==b['references']
 assert a['context']['sections']==b['context']['sections']

@pytest.mark.parametrize('query',['Tern locked','tern locked','TERN LOCKED'])
def test_true_source_entity_preserved_independent_of_query_case(query):
 def c(t):return N(chunk=N(text=t),semantic_score=.4,admission=N(semantic=True))
 target=c('Tern locked because a key is missing.');other=c('Oriole locked because a latch is missing.')
 assert select_passages(query,(target,other))==(target,)

def test_evidence_shared_and_no_unemitted_reads(tmp_path,monkeypatch):
 _,s=board(tmp_path,'Tern locked.\n\nTern locked.\n\n'+'Archive notice. '+('Binding inspection is routine. '*60))
 loads=[];reads=[];get=Urdyn.get_evidence;read=Urdyn.read_document
 def counted_get(self,eid):loads.append(eid);return get(self,eid)
 def counted_read(self,*a,**kw):reads.append(a[0]);return read(self,*a,**kw)
 monkeypatch.setattr(Urdyn,'get_evidence',counted_get);monkeypatch.setattr(Urdyn,'read_document',counted_read)
 r=s.document_context('reader','a','Tern locked',budget=1)
 assert r['status']=='budget_exhausted' and len(loads)==1 and not reads

def test_currentness_rechecked_after_ranking(tmp_path,monkeypatch):
 from urdyn import DocumentError
 import urdyn.system.composition as composition
 b,s=board(tmp_path,'Tern locked because a key is missing.');original=composition.select_passages;seen=[]
 def replace(query,candidates):
  selected=original(query,candidates);seen.append(True)
  (b.path/'record.md').write_text('Tern unlocked with another key.');b.seed(['record.md'])
  return selected
 monkeypatch.setattr(composition,'select_passages',replace)
 with pytest.raises(DocumentError) as err:s.document_context('reader','a','Tern locked')
 assert seen and err.value.code=='not_current'
