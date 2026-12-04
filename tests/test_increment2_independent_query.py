"""Independent adversarial checks of frozen general-query-v1 (synthetic data)."""
import json
import pytest
from urdyn import Urdyn


def ids(result, decision=None):
    return {hit.memory.memory_id for hit in result.hits if decision is None or hit.decision == decision}


@pytest.mark.parametrize('kwargs', [
    {'text': '   '}, {'text': 42}, {'text': 'signal', 'limit': False},
    {'text': 'signal', 'limit': -1}, {'text': 'signal', 'limit': 1.5},
    {'text': 'signal', 'kinds': ()}, {'text': 'signal', 'kinds': ['note', 'bogus']},
    {'text': 'signal', 'include_history': None},
])
def test_reject_invalid_arguments_without_mutation(tmp_path, kwargs):
    cx = Urdyn.create(tmp_path / 'brain', 'general')
    before = tuple(cx.timeline())
    with pytest.raises(ValueError):
        cx.query(**kwargs)
    assert tuple(cx.timeline()) == before


def test_limit_does_not_change_full_admission_decisions(tmp_path):
    cx = Urdyn.create(tmp_path / 'brain', 'general')
    expected = {cx.remember(f'orchid telescope journal entry {n}', kind='note').memory_id for n in range(4)}
    wide = cx.query('orchid telescope', kinds=['note'], limit=20)
    small = cx.query('orchid telescope', kinds=['note'], limit=1)
    assert ids(wide, 'admitted') == expected
    assert len(small.hits) == 1 and small.hits[0].decision == 'admitted'
    assert small.results_truncated and not wide.results_truncated
    assert small.search_complete == wide.search_complete
    assert small.abstained == wide.abstained == False


def test_history_is_candidate_not_admitted_and_no_source_hits(tmp_path):
    cx = Urdyn.create(tmp_path / 'brain', 'general')
    old = cx.remember('cobalt observatory legacy schedule', kind='note')
    new = cx.remember('cobalt observatory current schedule', kind='note', supersedes=old.memory_id)
    (tmp_path / 'brain' / 'guide.md').write_text('cobalt observatory legacy schedule')
    cx.seed(['guide.md'])
    current = cx.query('cobalt observatory legacy schedule', kinds=['note'])
    historical = cx.query('cobalt observatory legacy schedule', kinds=['note'], include_history=True)
    assert old.memory_id not in ids(current)
    hit = next(h for h in historical.hits if h.memory.memory_id == old.memory_id)
    assert hit.decision == 'candidate' and not hit.is_current
    assert {r.memory_id for r in hit.superseded_by} == {new.memory_id}
    assert all(h.memory.kind == 'note' for h in historical.hits)
    assert all(h.reference.brain_id == cx.urdyn_id and h.reference.revision_id == h.memory.memory_id for h in historical.hits)
    json.dumps(historical.to_dict())


def test_more_than_200_other_kind_rows_cannot_hide_eligible_memory(tmp_path):
    cx = Urdyn.create(tmp_path / 'brain', 'general')
    for n in range(205):
        cx.remember(f'nebula lantern pattern zephyr prism mosaic quasar irrelevant {n}', kind='decision')
    target = cx.remember('nebula lantern pattern target', kind='note')
    result = cx.query('nebula lantern pattern zephyr prism mosaic quasar', kinds=['note'])
    assert ids(result, 'admitted') == {target.memory_id}
    assert all(h.memory.kind == 'note' for h in result.hits)


def test_unavailable_semantics_does_not_fabricate_complete_abstention(tmp_path):
    cx = Urdyn.create(tmp_path / 'brain', 'general')
    memory = cx.remember('marigold pressure indicator', kind='note')
    hit = cx.query('marigold pressure', kinds=['note'])
    assert memory.memory_id in ids(hit, 'admitted')
    miss = cx.query('quartz albatross radio', kinds=['note'])
    assert not miss.search_complete and not miss.abstained
    assert not miss.query_text_truncated
    assert miss.informational_completeness == 'not_assessed'
