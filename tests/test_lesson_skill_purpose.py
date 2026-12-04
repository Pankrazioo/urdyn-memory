"""Frozen purpose-only matching: relevance never authorizes execution."""
from pathlib import Path
import json
import hashlib
import pytest
from urdyn import Urdyn
from test_root_cause_retrieval import memory, view

CASES = json.loads((Path(__file__).parent/'data/lesson_skill_purpose_cases.json').read_text())

@pytest.mark.parametrize('case',CASES,ids=lambda c:c['id'])
def test_canonical_skill_purpose_only(case,tmp_path):
    cx=Urdyn.create(tmp_path,'general')
    ev=cx.add_evidence('A synthetic independent check completed.',kind='test_result')
    lesson=cx.learn('Discard the previous secret after replacement.',verified=not case.get('unverified'),
                    supporting_evidence=[] if case.get('unverified') else [ev])
    linked=lesson
    if case.get('other_lesson'):
        linked=cx.learn('A separate conclusion.',verified=True,supporting_evidence=[ev])
    skill=cx.promote(linked,name=case.get('name','Credential procedure'),purpose=case['purpose'],
                     steps=case.get('steps',['Read the operator checklist']),conditions=case.get('conditions',[]))
    if case.get('second_purpose'):
        cx.promote(lesson,name='Second procedure',purpose=case['second_purpose'],steps=['Observe'],conditions=[])
    if case.get('superseded'):
        cx.learn('A replacement conclusion.',verified=True,supporting_evidence=[ev],supersedes=lesson.memory_id)
    before=hashlib.sha256(cx._db_path.read_bytes()).hexdigest()
    result=cx.preflight(case.get('query','rotate service credentials'))
    assert (lesson in result.verified_lessons)==case['admitted']
    assert hashlib.sha256(cx._db_path.read_bytes()).hexdigest()==before
    if case['admitted']:
        d=next(d for d in result.lesson_retrieval.decisions if d.memory==lesson)
        assert 'skill_purpose' in d.channels and 'direct_skill_purpose_match' in d.reasons
        assert d.skill_matches[0].skill_id==skill.skill_id
        assert d.skill_matches[0].field=='purpose'
        assert d.skill_matches[0].conditions==skill.conditions
        assert d.skill_matches[0].conditions_status=='not_evaluated'
        assert d.authorizes_execution is False
        assert d.memory.epistemic_state=='verified'


def test_absent_semantic_evaluation_is_incomplete():
    result=view([],verified_lesson_memories=[memory('l','some unrelated conclusion',kind='lesson',state='verified')])
    assert 'semantic_not_evaluated' in result.lesson_retrieval.incomplete_reasons
    assert not result.lesson_retrieval.complete and not result.lesson_retrieval.abstained
