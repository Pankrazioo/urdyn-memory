"""D1 regressions and explicit incompleteness over public canonical APIs."""
import pytest
from test_neural_information import lab
from test_memory_consolidation import operational,put
from urdyn.system import AccessDenied,IntegrationAdapter


@pytest.mark.parametrize('principal',['owner','reader'])
@pytest.mark.parametrize('depth',[2,3,4])
def test_history_with_clarification_read_is_readable(lab,principal,depth):
    assets=operational(lab);brain,board,api=assets
    old=put(assets,'mode','Slow mode.','decision')
    new=put(assets,'mode','Staged mode.','decision',expected_revision=old['memory_id'])
    neural=board.neural_memory(operational=api)
    item=neural.inspect(principal,'one',old['memory_id'],depth=depth,allow_history=True)
    assert item['status']=='historical'
    request=dict(brain='one',memory_id=old['memory_id'],depth=depth,allow_history=True)
    assert IntegrationAdapter(board).inspect_neuron(principal,request,operational=api)['status']=='historical'
    walk=neural.navigate(principal,'one',new['memory_id'],allow_history=True)
    assert old['memory_id'] in {n['neuron_id'] for n in walk['nodes']} and not walk['truncated']


@pytest.mark.parametrize('clarification',[False,True])
def test_history_grants_are_still_required(lab,clarification):
    assets=operational(lab);brain,board,api=assets
    old=put(assets,'mode','Slow mode.','decision');put(assets,'mode','Staged mode.','decision',expected_revision=old['memory_id'])
    board.security.authorize=lambda p,b,o:o=='read' or o=='clarify_relation_read' and clarification
    with pytest.raises(AccessDenied):board.neural_memory(operational=api).inspect('reader','one',old['memory_id'],depth=2,allow_history=True)


def test_unreadable_nonroot_is_incomplete_without_details(lab,monkeypatch):
    brain,board=lab;target=brain.remember('Target');root=brain.remember('Root',supersedes=target.memory_id)
    neural=board.neural_memory();original=neural.inspect
    def fail(principal,brain,mid,**kw):
        if mid==target.memory_id:raise AccessDenied('PRIVATE DETAILS')
        return original(principal,brain,mid,**kw)
    monkeypatch.setattr(neural,'inspect',fail)
    result=neural.navigate('owner','one',root.memory_id,allow_history=True)
    assert result['truncated'] and not result['navigation_complete']
    assert 'PRIVATE DETAILS' not in str(result)


def test_omitted_relation_propagates_incompleteness(lab):
    assets=operational(lab);brain,board,api=assets
    old=put(assets,'target','Old decision.','decision')
    root=put(assets,'root','Declared relation.','result',relations=[dict(kind='related_to',target=old['memory_id'],certainty='declared')])
    put(assets,'target','Replacement.','decision',expected_revision=old['memory_id'])
    result=board.neural_memory(operational=api).navigate('reader','one',root['memory_id'])
    assert result['truncated'] and not result['navigation_complete']


def test_operational_history_grant_is_distinct_from_core_history(lab):
    assets=operational(lab);brain,board,api=assets;old=put(assets,'mode','Slow mode.','decision')
    put(assets,'mode','Staged mode.','decision',expected_revision=old['memory_id'])
    board.security.authorize=lambda p,b,o:o in {'read','read_history','clarify_relation_read'}
    with pytest.raises(AccessDenied):board.neural_memory(operational=api).inspect('reader','one',old['memory_id'],depth=2,allow_history=True)
