"""Projection arithmetic and whole-budget invariants, not semantic quality claims."""
import sys
from pathlib import Path
import pytest
np=pytest.importorskip('numpy')
from urdyn import _semantic as semantic
from urdyn.system.document_rank_packing import pack
from urdyn.system.passage_policy import encode,context
from test_critical_passage_recovery import passage


def test_singleton_centering_is_finite_and_not_a_stored_embedding():
    q=np.array([[1.,0,0,0]],dtype=np.float32);v=q[0];axes=np.ones((16,4),dtype=np.float32)
    result=semantic.document_rank_projection(q,[v.tobytes()],4,axes,('one',),(None,),(('record','a',0),))
    assert result['centered']==(0.,)
    assert result['cosine']==(1.,)
    assert all(np.isfinite(x) for row in result['differences'] for x in row)
    assert not result['pairwise']


def test_projection_is_bound_to_observation_and_numeric_contract():
    q=np.array([[1.,0]],dtype=np.float32);axes=np.ones((16,2),dtype=np.float32)
    with pytest.raises(ValueError,match='parent'):
        semantic.document_rank_projection(q,[q[0].tobytes()]*2,2,axes,('a','b'),(1,None),(('a',),('b',)))
    with pytest.raises(semantic.InvalidSemanticVectors):
        semantic.document_rank_projection(q,[np.array([float('nan'),0],dtype=np.float32).tobytes()],2,axes,('a',),(None,),(('a',),))
    with pytest.raises(ValueError,match='layout'):
        semantic.document_rank_projection(q,[],2,axes,('a',),(),())


@pytest.mark.parametrize('method',['greedy','knapsack','coverage','mmr','graph'])
@pytest.mark.parametrize('budget',[1,900,2000,4000,16000])
def test_whole_budget_exact_json_and_independent_occurrence_identity(method,budget):
    ps=(passage('Aster requires an inspection.',0),passage('Aster requires an inspection.',1),
        passage('Aster postcards can be printed.'+' scenery'*50,2))
    result=pack(ps,'brain',budget,[.99,.98,.51],[.9,.8,.2],method=method,threshold=.5,
        pairwise=[[1.,1.,.5],[1.,1.,.5],[.5,.5,1.]])
    assert result.used<=budget
    assert result.used==(len(encode(result.context)) if result.context is not None else 0)
    assert len({p.reference for p in result.selected})==len(result.selected)
    if budget>=2000:assert ps[0] in result.selected and ps[1] in result.selected


def test_budget_can_replace_low_value_incumbent_with_a_relevant_passage():
    old=passage('Aster folders are arranged by colour.'+' scenery'*50,0,incumbent=True)
    relevant=passage('Aster entry requires an independent inspection.',1)
    # Budget fits exactly one; no unconditional legacy reservation.
    budget=len(encode(context('brain',(old,))))
    result=pack((old,relevant),'brain',budget,[.51,.99],[.2,1.],method='knapsack',threshold=.5)
    assert result.selected==(relevant,)
