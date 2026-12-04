"""Natural input to natural question, without caller-provided triples."""
import pytest
from test_neural_information import lab
from urdyn.system.natural_information import extract,interpret
from urdyn.system import IntegrationAdapter,AccessDenied

@pytest.mark.parametrize('text,question',[
 ('Il progetto Boreale utilizza il metodo Atlas. Atlas produce risultati negativi.','Quale metodo utilizza Boreale e quali risultati produce?'),
 ('Boreale uses Atlas. Atlas contains twelve records.','Which collection does Boreale use and how many records does it contain?'),
 ('Officina impiega Team. Team produce componenti nuovi.','Quale gruppo impiega Officina e quali componenti produce?')])
def test_natural_input_and_question(lab,text,question):
    b,board=lab;n=board.natural_information();receipt=n.acquire_text('owner','one',text)
    out=IntegrationAdapter(board).natural_information('owner',dict(brain='one',question=question,limit=16,budget=4000))
    assert out['coverage']==[True,True]
    assert out['factual_admission'] is False and out['sufficiency']=='not_verified'
    for f in receipt['catalog']['facets']:
        for a,z in f['support']:assert text[a:z].strip()
    assert b.get_memory(receipt['memory_id']).content==text


def test_wrong_entity_and_absent_property(lab):
    b,board=lab;n=board.natural_information()
    n.acquire_text('owner','one','Boreale uses Atlas. Other contains twelve records.')
    out=n.ask('owner','one','Which collection does Boreale use and how many records does it contain?')
    assert out['coverage']==[True,False]
    out=n.ask('owner','one','What equipment does Boreale require?')
    assert out['evidence']==[]


def test_qualification_not_generalized(lab):
    b,board=lab;n=board.natural_information()
    n.acquire_text('owner','one','Boreale requires Atlas only if cold.')
    out=n.ask('owner','one','What equipment does Boreale require?')
    assert not any(out['coverage'])


def test_unknown_syntax_and_revocation(lab):
    b,board=lab;n=board.natural_information()
    n.acquire_text('owner','one','Un resoconto tematico senza relazione esplicita.')
    assert n.ask('owner','one','Spiegami la causa')['status']=='question_interpretation_unavailable'
    board.security.authorize=lambda *a:False
    with pytest.raises(AccessDenied):n.ask('owner','one','What equipment does Boreale require?')


def test_separate_memories_progressive_retrieval(lab):
    b,board=lab;n=board.natural_information()
    n.acquire_text('owner','one','Boreale uses Atlas.')
    n.acquire_text('owner','one','Atlas contains twelve records.')
    out=n.ask('owner','one','Which collection does Boreale use and how many records does it contain?')
    assert out['coverage']==[True,True] and len(out['evidence'])==2
    assert out['status']=='candidate_coverage_unverified'
    assert out['retrieval_probes']<=8 and not out['question_semantics_complete']


def test_ambiguous_coordination_and_json_are_not_flattened():
    assert extract('Boreale uses Atlas or Vega.')[0]==[]
    assert extract('{"note":"Boreale uses Atlas."}')[0]==[]


def test_catalog_failure_preserves_canonical_receipt(lab,monkeypatch):
    from urdyn.system.neural_index import EpisodeIndex
    monkeypatch.setattr(EpisodeIndex,'publish_natural_catalog',lambda *a:(_ for _ in ()).throw(OSError('injected failure')))
    b,board=lab;n=board.natural_information()
    receipt=n.acquire_text('owner','one','Boreale uses Atlas.')
    assert receipt['index_state']=='pending_rebuild'
    assert b.get_memory(receipt['memory_id']).content=='Boreale uses Atlas.'
    assert n.catalog('owner','one',receipt['memory_id'])['facets']
