"""Operational recipe coexistence and revision handling with synthetic vectors."""
import pytest

from test_memory_consolidation import context, put
from test_neural_information import lab
from test_operational_semantic import prepared
from test_token_index import Words
from urdyn.system import AccessDenied
from urdyn.system.information import encode
from urdyn.system.token_index import VALUE_RECIPE, value_windows, windows


def test_value_offsets_use_top_level_canonical_literal():
    value = {'value': 'L’unità dice "no".'}
    record = {'schema': 'urdyn-operational-v1', 'value': value, 'version': 1}
    canonical = encode(record)
    tokenizer = Words()
    extra = set(value_windows(canonical, tokenizer, 128)) - set(windows(canonical, tokenizer, 128))
    assert [canonical[start:end] for start, end in extra] == [encode(value)]


def test_recipe_coexists_and_rebuilds_current_revisions(lab, monkeypatch):
    assets, legacy, target, _, _ = prepared(lab, monkeypatch)
    _, board, api = assets
    focused = board.semantic_engine.project_token_index(board, api, value_windows=True)
    encoder, model, tokenizer, codec = legacy._codec(assets[0])
    monkeypatch.setattr(focused, '_codec', lambda h: (encoder, model, tokenizer, dict(codec, recipe=VALUE_RECIPE)))

    def rebuild():
        return board.prepare_project_semantics('owner', 'one', 'owner', 'project:harbor', 'Harbor', api, value_windows=True)

    ordinary = context(assets, task='cold', mode='integrated')
    assert context(assets, task='cold', mode='integrated_value')['semantic_retrieval']['fallback_used']
    assert all(job['state'] == 'ready' for job in rebuild()['processed'])
    focused_result = context(assets, task='cold', mode='integrated_value')
    assert focused_result['semantic_retrieval']['index_coverage_complete']
    assert focused_result['semantic_retrieval']['recipe'] == VALUE_RECIPE
    assert context(assets, task='cold', mode='integrated') == ordinary

    updated = put(assets, 'refrigeration', 'Do not use the refrigeration unit.', 'decision',
                  expected_revision=target['memory_id'])
    assert context(assets, task='cold', mode='integrated_value')['semantic_retrieval']['fallback_used']
    rebuild()
    result = context(assets, task='cold', mode='integrated_value')
    ids = {item['memory_id'] for item in result['items']}
    assert updated['memory_id'] in ids and target['memory_id'] not in ids
    assert result['sufficiency'] == 'not_verified' and not result['factual_admission']
    api.withdraw('owner', 'one', 'owner', updated['memory_id'],
                 reason='Synthetic revocation.', authorized=True)
    revoked = context(assets, task='cold', mode='integrated_value')
    assert updated['memory_id'] not in {item['memory_id'] for item in revoked['items']}
    assets[1].security.authorize = lambda *args: False
    with pytest.raises(AccessDenied):
        context(assets, task='cold', mode='integrated_value')
