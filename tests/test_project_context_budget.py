"""Fresh development fixtures for project-context decision and wire budgeting."""
import pytest

from test_memory_consolidation import context, operational, put
from test_neural_information import lab
from urdyn.system import AccessDenied
from urdyn.system.operational import encoded


@pytest.fixture
def dispatch(lab):
    assets = operational(lab)
    root = put(assets, 'relay', 'Station relay: switch to the backup antenna. ' +
               'Keep the beacon on during the transition. ' * 14, 'decision')
    reason = put(assets, 'shield', 'The shielding overheats during transmission. ' +
                 'A second cycle caused another temperature spike. ' * 13, 'rationale',
                 relations=[dict(kind='motivated_by', target=root['memory_id'], certainty='declared')])
    caveat = put(assets, 'interlock', 'Non disattivare l’interblocco quando il segnale è assente. ' +
                 'L’interblocco deve restare attivo. ' * 16, 'correction',
                 relations=[dict(kind='corrects', target=root['memory_id'], certainty='declared')])
    put(assets, 'roster', 'Cafeteria roster.', 'task',
        relations=[dict(kind='related_to', target=root['memory_id'], certainty='declared')])
    return assets, {r['memory_id'] for r in (root, reason, caveat)}


def test_compact_recovers_complementary_evidence_under_same_hard_budget(dispatch):
    assets, expected = dispatch
    request = dict(task='station relay', mode='integrated_value')
    full = context(assets, **request)
    assert {i['memory_id'] for i in full['items']} == expected
    assert len(full['relations']) == 2

    legacy = context(assets, budget=4000, **request)
    assert len(legacy['items']) == 1 and legacy['omitted'] == 2
    packet = context(assets, budget=4000, context_format='compact', **request)
    ids = {i['memory_id'] for i in packet['items']}
    assert len(ids) == 2 and ids < expected
    assert {i['role'] for i in packet['items']} & {'rationale', 'correction'}
    assert len(packet['relations']) == 1 and not packet['composition_complete']
    edge = packet['relations'][0]
    assert {edge['source'], edge['target']} == ids and edge['certainty'] == 'declared'
    assert packet['omitted'] == 1
    assert packet['used'] == len(encoded(packet)) <= 4000
    assert packet['contract_version'] == 'urdyn-project-context-compact-v1'
    assert packet['sufficiency'] == 'not_verified' and not packet['factual_admission']
    original = {i['memory_id']: i for i in full['items']}
    for item in packet['items']:
        reference = original[item['memory_id']]
        for field in ('value', 'record_id', 'version', 'evidence_ids', 'canonical_sha256',
                      'recorded_at', 'epistemic_state', 'author', 'origin'):
            assert item[field] == reference[field]
    assert packet['semantic_retrieval']['fallback_used']
    assert packet['context_insufficient']  # Semantic index is unavailable.
    assert legacy == context(assets, budget=4000, context_format='full', **request)
    roomy = context(assets, context_format='compact', **request)
    assert {i['memory_id'] for i in roomy['items']} == expected
    assert len(roomy['relations']) == 2 and roomy['composition_complete']


def test_compact_empty_inventory_abstains_without_overflow(lab):
    packet = context(operational(lab), task='unknown', mode='lexical', budget=1024,
                     context_format='compact')
    assert packet['items'] == [] and packet['task_status'] == 'no_matching_candidates'
    assert len(encoded(packet)) == packet['used'] <= 1024
    with pytest.raises(ValueError, match='context format'):
        context(operational(lab), context_format='arbitrary')


def test_compact_pairs_first_seed_before_a_lower_priority_unlinked_seed(dispatch, monkeypatch):
    assets, expected = dispatch
    _, board, _ = assets
    original = context(assets, task='station relay', mode='integrated_value')
    root = next(item['memory_id'] for item in original['items'] if item['role'] == 'decision')
    unrelated = put(assets, 'shipping', 'Station relay merchandise shipment. ' +
                    'This shipment has a separate requisition. ' * 14, 'task')
    foreign_id = unrelated['memory_id']

    def semantic(*args, **kwargs):
        return {root: 0.9, foreign_id: 0.6}, {'state': 'ready', 'index_coverage_complete': True}

    monkeypatch.setattr(type(board.semantic_engine), 'project_candidates', semantic)
    controls = dict(task='station relay', mode='integrated_value', context_format='compact')
    assert {i['memory_id'] for i in context(assets, **controls)['items']} == expected | {foreign_id}
    packet = context(assets, budget=4000, **controls)
    seed, complement = packet['items']
    assert seed['memory_id'] == root
    assert complement['memory_id'] in expected - {root}
    assert len(packet['relations']) == 1
    assert packet['omitted'] == 2 and packet['context_insufficient']


def test_compact_preserves_uncertainty_conditions_and_revocation(lab):
    assets = operational(lab)
    brain, board, api = assets
    before = put(assets, 'relay', 'Relay opens automatically.', 'decision')
    evidence = brain.add_evidence('Synthetic field report', kind='user_statement')
    current = api.put(
        'owner', 'one', 'owner', key='relay', category='decision',
        value='Il relè non si apre automaticamente.', origin='hypothesis',
        evidence_ids=[evidence.evidence_id], conditions=['manual override'],
        expected_revision=before['memory_id'], authorized=True,
        organization=dict(project='Harbor', role='decision', event_time='2024-06-02T13:00:00+00:00'))
    foreign = api.put(
        'owner', 'one', 'owner', key='foreign', category='activity',
        value='Synthetic foreign sentinel', origin='inferred', evidence_ids=[evidence.evidence_id],
        authorized=True, organization=dict(project='Other', role='task'))
    out = context(assets, mode='lexical', budget=4000, context_format='compact')
    item, = out['items']
    assert item['memory_id'] == current['memory_id']
    assert item['supersedes'] == before['memory_id']
    assert item['event_time'] == '2024-06-02T13:00:00+00:00'
    assert item['conditions'] == item['unresolved_conditions'] == ['manual override']
    assert item['epistemic_state'] == 'inferred' and item['origin'] == 'hypothesis'
    assert item['applicability'] == 'not_established' and out['context_insufficient']
    assert foreign['memory_id'] not in encoded(out)
    board.security.authorize = lambda *args: False
    with pytest.raises(AccessDenied):
        context(assets, context_format='compact')
