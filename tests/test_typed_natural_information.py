"""Literal requested properties/units are constraints, not topical keywords."""
import pytest
from test_neural_information import lab

@pytest.mark.parametrize('text,question,expected',[
 ('Boreale uses dataset Atlas. Atlas contains 12000 records.','Which dataset does Boreale use and how many records does it contain?',[True,True]),
 ('Il progetto Boreale utilizza il dataset Atlas. Atlas contiene 12.000 registrazioni.','Quale dataset utilizza Boreale e quante registrazioni contiene?',[True,True]),
 ('Workshop uses instrument Echo. Echo contains 7 compartments.','Which instrument does Workshop use and how many compartments does it contain?',[True,True]),
 ('Boreale contains 12 files.','How many records does Boreale contain?',[False]),
 ('Boreale uses dataset Atlas.','Which telephone does Boreale use?',[False]),
 ('Boreale uses a version of Atlas.','Which dataset does Boreale use?',[False]),
 ('Boreale uses a label of dataset Atlas.','Which dataset does Boreale use?',[False]),
 ('Boreale contains twelve records.','How many records does Boreale contain?',[False]),
])
def test_typed_natural_requirements(lab,text,question,expected):
    b,board=lab;n=board.natural_information();n.acquire_text('owner','one',text)
    out=n.ask('owner','one',question,typed=True)
    assert out['coverage']==expected
    if not any(expected):assert out['evidence']==[]
    assert out['sufficiency']=='not_verified' and out['factual_admission'] is False


def test_correct_unit_is_selected_instead_of_shorter_wrong_unit(lab):
    b,board=lab;n=board.natural_information()
    n.acquire_text('owner','one','Atlas contains 2 files.')
    right=n.acquire_text('owner','one','Atlas contains 12000 records.')['memory_id']
    out=n.ask('owner','one','How many records does Atlas contain?',typed=True)
    assert out['coverage']==[True] and {e['memory_id'] for e in out['evidence']}=={right}
