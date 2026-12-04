"""Fresh fixtures following canonical evidence through six retrieval stages."""
import pytest

from test_memory_consolidation import context, operational, put
from test_neural_information import lab
from urdyn._relevance import is_relevant, tokens
from urdyn.system.operational import encoded
from urdyn.system import retrieval_navigation
from urdyn.system.neural import NeuralMemory


@pytest.mark.parametrize('language', ['en', 'it'])
def test_two_question_units_survive_crowded_root_selection(lab, monkeypatch, language):
    assets = operational(lab)
    _, board, _ = assets
    if language == 'en':
        task = 'What is the crane interlock procedure and what is the coolant bypass interval?'
        left, right = 'The crane interlock procedure keeps the latch closed.', 'The coolant bypass interval is six minutes.'
        nearby = 'Crane interlock procedure simulator uses a cardboard latch.'
    else:
        task = 'Qual è la procedura del ponte mobile e qual è la durata del circuito ausiliario?'
        left, right = 'La procedura del ponte mobile impone il blocco del varco.', 'La durata del circuito ausiliario è sei minuti.'
        nearby = 'Il plastico mostra la procedura del ponte mobile con una barriera di carta.'
    first = put(assets, 'operation', left, 'decision')['memory_id']
    second = put(assets, 'timing', right, 'constraint')['memory_id']
    linked = put(assets, 'rationale', 'Run 17 jammed in a crosswind.', 'rationale', relations=[
        dict(kind='motivated_by', target=first, certainty='declared'),
    ])['memory_id']
    noise = [put(assets, f'mockup-{i}', f'{nearby} Batch {i}.', 'task')['memory_id'] for i in range(3)]
    gold = {first, second, linked}
    scores = {first: .98, second: .55, **{mid: .95 - i*.02 for i, mid in enumerate(noise)}}
    monkeypatch.setattr(type(board.semantic_engine), 'project_candidates',
                        lambda *a, **k: (scores, dict(state='ready', index_coverage_complete=True)))
    original = retrieval_navigation.compose
    navigate = NeuralMemory.navigate
    trace = {}

    def record_navigation(self, *args, **kwargs):
        walk = navigate(self, *args, **kwargs)
        trace.setdefault('reached', set()).update(node['neuron_id'] for node in walk['nodes'])
        return walk

    def record_composition(neural, principal, brain, mapped, task, associated, semantic, important, mode):
        trace['brain'] = set(mapped)
        query = frozenset(tokens(task))
        trace['candidates'] = set(semantic) | associated | {
            mid for mid, (_, record) in mapped.items() if is_relevant(query, encoded(record['value']))
        }
        selected, edges, details = original(neural, principal, brain, mapped, task, associated, semantic, important, mode)
        trace.update(candidates=details.get('_direct', trace['candidates']),
                     roots=details['_seeds'], selected=selected)
        return selected, edges, details

    monkeypatch.setattr(NeuralMemory, 'navigate', record_navigation)
    monkeypatch.setattr(retrieval_navigation, 'compose', record_composition)
    packet = context(assets, task=task, mode='integrated_value', context_format='compact', budget=4000)
    trace['delivered'] = {item['memory_id'] for item in packet['items']}
    stages = ('brain','candidates','roots','reached','selected','delivered')
    counts = [len(trace.get(stage, set()) & gold) for stage in stages]
    print(language, dict(zip(stages, counts)))
    assert counts == [3, 2, 2, 3, 3, 3]
    assert len(trace['roots']) <= 4 and len(trace['reached']) <= 32
    assert packet['navigation_retrieval']['lexical_units'] == {
        'requested': 2, 'represented_in_roots': 2, 'represented_in_delivery': 2,
    }
    assert {edge['source'] for edge in packet['relations']} == {linked}
    assert packet['sufficiency'] == 'not_verified'
    assert packet['used'] == len(encoded(packet)) <= 4000


def test_lexical_units_admit_unlinked_records_and_declare_a_missing_revision(lab, monkeypatch):
    assets = operational(lab)
    _, board, _ = assets
    first = put(assets, 'calibration', 'Spectral sensor calibration requires a reference plate.', 'constraint')
    second = put(assets, 'flush', 'Sterile purge schedule: do not flush before closing the valve.', 'correction')
    monkeypatch.setattr(type(board.semantic_engine), 'project_candidates',
                        lambda *a, **k: ({}, dict(state='ready', index_coverage_complete=True)))
    request = dict(task='Spectral sensor calibration; sterile purge schedule',
                   mode='integrated_value', context_format='compact', budget=4000)
    both = context(assets, **request)
    assert {item['memory_id'] for item in both['items']} == {first['memory_id'], second['memory_id']}
    assert both['relations'] == []
    assert any('do not flush' in item['value'] for item in both['items'])
    assert both['navigation_retrieval']['lexical_units']['represented_in_delivery'] == 2
    assert not both['context_insufficient']

    put(assets, 'flush', 'Maintenance date is pending.', 'correction', expected_revision=second['memory_id'])
    incomplete = context(assets, **request)
    assert [item['memory_id'] for item in incomplete['items']] == [first['memory_id']]
    assert incomplete['navigation_retrieval']['lexical_units'] == {
        'requested': 2, 'represented_in_roots': 1, 'represented_in_delivery': 1,
    }
    assert incomplete['context_insufficient'] and incomplete['sufficiency'] == 'not_verified'
    assert second['memory_id'] not in encoded(incomplete)


def test_covered_units_do_not_add_lexical_distractors(lab, monkeypatch):
    assets = operational(lab)
    _, board, _ = assets
    first = put(assets, 'plate', 'Detector alignment plate target: center crosshair.', 'decision')
    second = put(assets, 'cooler', 'The thermal chamber cooldown interval is twenty minutes.', 'constraint')
    distractor = put(assets, 'diagram', 'Detector alignment plate target drawn in a training diagram.', 'task')
    expected = {first['memory_id'], second['memory_id']}
    monkeypatch.setattr(type(board.semantic_engine), 'project_candidates',
                        lambda *a, **k: (dict.fromkeys(expected, .8), dict(state='ready', index_coverage_complete=True)))
    packet = context(assets, task='Detector alignment plate target; thermal chamber cooldown interval',
                     mode='integrated_value', context_format='compact', budget=4000)
    assert {item['memory_id'] for item in packet['items']} == expected
    assert distractor['memory_id'] not in encoded(packet)
    assert packet['navigation_retrieval']['seed_roots'] == 2
    assert packet['navigation_retrieval']['lexical_units']['represented_in_delivery'] == 2
