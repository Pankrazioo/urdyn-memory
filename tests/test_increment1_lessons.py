"""Lesson query admission must not inherit canonical authority or provenance."""
from urdyn import Evidence
import pytest
from test_root_cause_retrieval import memory, view


@pytest.mark.parametrize('proposed', [frozenset({'lesson'}), frozenset()])
def test_indirect_lesson_is_not_admitted(proposed):
    lesson = memory('lesson', 'database migrations require transactions', kind='lesson', evidence=('shared',), state='verified')
    result = view([], 'certificate renewal', verified_lesson_memories=[lesson], memory_semantic_admitted=proposed, lesson_semantic_incomplete=None, evidence_lookup=lambda _: Evidence('shared', 'broad document', 'document_observation', lesson.recorded_at))
    assert result.verified_lessons == ()
    assert result.lesson_retrieval is not None
    if proposed:
        assert result.lesson_retrieval.decisions[0].decision == 'candidate'
    assert result.lesson_retrieval.abstained


def test_direct_lessons_remain_multiple_and_canonical():
    lessons = [memory(str(i), 'database migration '+text, kind='lesson', state='verified') for i,text in enumerate(['transactions','rollback'])]
    result = view([], 'database migration', verified_lesson_memories=lessons)
    assert result.verified_lessons == tuple(lessons)
    assert all(d.decision == 'admitted' for d in result.lesson_retrieval.decisions)


def test_full_semantic_ranking_retained_without_floor_or_promotion():
    lessons = [memory(str(i), 'different language '+str(i), kind='lesson', state='verified') for i in range(4)]
    result = view([], 'certificate renewal', verified_lesson_memories=lessons,
                  lesson_semantic_incomplete=None, lesson_semantic_scores=tuple((m.memory_id, .8-i*.3) for i,m in enumerate(lessons)))
    assert result.verified_lessons == ()
    assert [d.memory for d in result.lesson_retrieval.decisions] == lessons
    assert all(d.decision == 'candidate' for d in result.lesson_retrieval.decisions)
    assert result.lesson_retrieval.abstained


def test_direct_metadata_construction_does_not_claim_semantic_evaluation():
    from urdyn import LessonRetrieval
    value = LessonRetrieval()
    assert value.incomplete_reasons == ('semantic_not_evaluated',)
    assert not value.complete and not value.abstained
