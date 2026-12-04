"""Regressions for the explicit experimental document composition route."""
from types import SimpleNamespace as N
import pytest
from urdyn import Urdyn,BrainRouter,BrainBinding
from urdyn.system import Motherboard,SecurityAdapter,AccessDenied
from urdyn.system.composition import select_passages

def c(text,score=.4):
 return N(chunk=N(text=text),semantic_score=score,admission=N(semantic=True))

def setup(tmp_path):
 b=Urdyn.create(tmp_path/'brain','general')
 body='\n\n'.join(['Beacon inventory: '+('component register shipping labels inspection dates. '*8)]*7+['Beacon stays blocked because a certificate is missing.'])
 (b.path/'runbook.md').write_text(body);b.seed(['runbook.md'])
 system=Motherboard(BrainRouter({'one':BrainBinding(b.urdyn_id,b.path)}),SecurityAdapter(lambda p,k,o:p=='reader' and k=='one' and o=='read'),tmp_path/'neurons')
 return b,system

def test_repetition_does_not_self_confirm():
 inventory=c('Beacon inventory component register shipping labels inspection dates. '*8)
 cause=c('Beacon stays blocked because a certificate is missing.')
 assert select_passages('Why is Beacon blocked?',(inventory,inventory,inventory,cause))==(cause,)

def test_no_candidate_means_no_invention():
 assert select_passages('Why Beacon?',())==()

def test_bounded_graph():
 with pytest.raises(ValueError):select_passages('Beacon',(c('Beacon note'),)*257)

def test_document_route_provenance_and_authority(tmp_path):
 b,s=setup(tmp_path);r=s.document_context('reader','one','Beacon',budget=400)
 assert 'certificate is missing' in r['render'];assert r['factual_admission'] is False
 assert r['document_only'] and r['informational_completeness']=='not_assessed'
 for ref in r['references']:
  from urdyn import DocumentReference
  read=b.read_document(DocumentReference.from_dict(ref))
  assert read.text==b.get_evidence(ref['evidence_id']).content[ref['start']:ref['end']]
 assert r['context']['used']<=400

def test_denied_request_never_reads(tmp_path):
 _,s=setup(tmp_path)
 with pytest.raises(AccessDenied):s.document_context('stranger','one','Beacon')

def test_budget_exhaustion_is_explicit(tmp_path):
 _,s=setup(tmp_path);r=s.document_context('reader','one','Beacon',budget=1)
 assert r['status']=='budget_exhausted' and not r['references']

@pytest.mark.parametrize('budget',[0,True,16001])
def test_budget_validation(tmp_path,budget):
 _,s=setup(tmp_path)
 with pytest.raises(ValueError):s.document_context('reader','one','Beacon',budget=budget)

def test_superseded_observation_not_reused(tmp_path):
 b,s=setup(tmp_path);before=s.document_context('reader','one','Beacon')
 (b.path/'runbook.md').write_text('Beacon uses the replacement authorization record.');new=b.seed(['runbook.md'])[0]
 after=s.document_context('reader','one','Beacon')
 assert 'certificate is missing' not in after['render']
 assert all(r['evidence_id']==new.evidence.evidence_id for r in after['references'])
 assert before['references'][0]['evidence_id']!=new.evidence.evidence_id
