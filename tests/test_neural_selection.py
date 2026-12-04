"""Canonical set planning safety and exact budget invariants."""
import pytest
from urdyn import Urdyn,BrainRouter,BrainBinding,DocumentError
from urdyn.system import Motherboard,SecurityAdapter,AccessDenied,IntegrationAdapter
from urdyn.system.neural_selection import choose,project
from urdyn.system.passage_policy import encode


def setup(tmp_path):
    b=Urdyn.create(tmp_path/'brain','general')
    board=Motherboard(BrainRouter({'one':BrainBinding(b.urdyn_id,b.path)}),SecurityAdapter(lambda *a:True),tmp_path/'reviews')
    text='# Crane inspection\n\nCrane inspection requires a permit.\n\nUniform purchase uses a different department.'
    (b.path/'manual.md').write_text(text)
    board.neural_memory().seed_documents('owner','one',['manual.md'])
    return b,board,text


@pytest.mark.parametrize('mode',['catalog','structure','coverage'])
def test_plan_resolves_exact_canonical_payload_and_budget(tmp_path,mode):
    b,board,text=setup(tmp_path)
    packet=IntegrationAdapter(board).neural_document_context('owner',dict(brain='one',task='Crane permit',budget=4000,mode=mode))
    assert packet['used']==len(encode(packet['context']))<=4000
    assert packet['factual_admission'] is False
    for item in packet['context']['items']:
        r=item['reference'];assert item['text']==text[r['start']:r['end']]
    assert packet['diagnostics']['map_states']==['derived_persisted']


def test_selection_does_not_force_unrelated_neighbor(tmp_path):
    b,board,_=setup(tmp_path)
    # The Core preserves short documents as one mixed chunk. This check needs
    # genuinely distinct candidates; it must not pretend to edit that chunk.
    (b.path/'manual.md').write_text('Crane inspection requires a permit.\n\n'+
        'Uniform purchase uses a different department. '*35)
    board.neural_memory().seed_documents('owner','one',['manual.md'])
    packet=board.neural_document_context('owner','one','Crane permit',mode='coverage')
    assert all('Uniform' not in item['text'] for item in packet['context']['items'])


def test_short_mixed_chunk_is_not_silently_rewritten(tmp_path):
    b,board,text=setup(tmp_path)
    packet=board.neural_document_context('owner','one','Crane permit',mode='coverage')
    assert packet['context']['items'][0]['text']==text


def test_late_policy_revocation_fails_closed(tmp_path):
    b,board,_=setup(tmp_path)
    def revoke(stage):board.security.authorize=lambda *a:False
    with pytest.raises(AccessDenied):board.neural_document_context('owner','one','Crane',observer=revoke)


def test_late_observation_supersession_fails_closed(tmp_path):
    b,board,_=setup(tmp_path)
    def supersede(stage):
        (b.path/'manual.md').write_text('New manual');b.seed(['manual.md'])
    with pytest.raises(DocumentError):board.neural_document_context('owner','one','Crane',observer=supersede)


def test_limits_and_small_budget(tmp_path):
    b,board,_=setup(tmp_path)
    with pytest.raises(ValueError):board.neural_document_context('owner','one','Crane',mode='unknown')
    with pytest.raises(ValueError):board.neural_document_context('owner','one','Crane',budget=True)
    packet=board.neural_document_context('owner','one','Crane',budget=0)
    assert packet['context'] is None and packet['used']==0
    with pytest.raises(ValueError):IntegrationAdapter(board).neural_document_context('owner',{'brain':'one'})


def test_map_projection_keeps_distinct_chunk_identity(tmp_path):
    b,board,_=setup(tmp_path)
    h,pool=board.brain_adapter.document_candidates('owner','one','Crane')
    views=[board.neural_memory().document_map('owner','one',r) for r in pool.observations]
    groups=project(pool.passages,views)
    assert groups and all(len(g)==1 for g in groups)
    # An equal interval with another observation digest cannot join this map.
    from dataclasses import replace
    p=pool.passages[0]
    forged=replace(p,reference=replace(p.reference,observation_digest='0'*64))
    assert project((forged,),views)==()


def test_temporal_enrichment_uses_explicit_episode_without_claiming_causality(tmp_path):
    b,board,_=setup(tmp_path)
    m=b.remember('Decisione: usare il metodo Atlas',kind='decision')
    n=board.neural_memory()
    ep=n.episode('owner','one','Esperimento Atlas con risultato negativo',[m.memory_id],event_time='2026-11-17T10:00:00+01:00')
    plain=n.query('owner','one','metodo Atlas',temporal=False)
    temporal=n.query('owner','one','metodo Atlas',temporal=True)
    assert 'chronos' not in plain and temporal['chronos']['items']
    context=n.inspect('owner','one',m.memory_id,depth=4)['contextual_reconstruction']
    assert context['related_episodes']['episodes'][0]['neuron_id']==ep['neuron_id']
    assert context['explanation'] is None and not context['causal_inference']
    assert not temporal['chronos']['as_of_state_reconstruction']


def test_structural_work_limits_are_explicit():
    with pytest.raises(ValueError,match='work bound'):
        choose('question',(),'brain',4000,[{'nodes':[]}]*33)
