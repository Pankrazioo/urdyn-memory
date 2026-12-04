"""Query-relative Lesson decisions, independent of canonical verification."""
from collections.abc import Sequence
from dataclasses import dataclass, replace
from ._root_cause_retrieval import RootCauseDecision, RootCauseRetrieval, root_cause_retrieval
from ._relevance import is_relevant
from ._skill import Skill


@dataclass(frozen=True, slots=True)
class LessonSkillMatch:
    """Canonical link used for relevance; applicability is not evaluated."""
    skill_id: str
    conditions: tuple[str, ...]
    field: str = 'purpose'
    conditions_status: str = 'not_evaluated'


@dataclass(frozen=True, slots=True)
class LessonDecision(RootCauseDecision):
    """A Lesson match or proposal; admission never certifies truth."""
    skill_matches: tuple[LessonSkillMatch, ...] = ()
    authorizes_execution: bool = False


@dataclass(frozen=True, slots=True)
class LessonRetrieval(RootCauseRetrieval):
    """Direct lexical/FTS or linked Skill-purpose admission and proposals."""
    policy_version: str = 'lesson-query-v2'
    incomplete_reasons: tuple[str, ...] = ('semantic_not_evaluated',)


def lesson_retrieval(*, skills: Sequence[Skill] = (), **observations) -> LessonRetrieval:
    # The caller supplies canonical CURRENT Lessons and Skills from one read.
    roots = tuple(m for m in observations['roots'] if m.kind == 'lesson' and m.epistemic_state == 'verified')
    observations = dict(observations, roots=roots)
    view = root_cause_retrieval(**observations)
    decisions = {d.memory.memory_id: LessonDecision(d.memory, d.decision, d.channels, d.reasons,
                                                   d.semantic_score, d.conflicts_with) for d in view.decisions}
    matches = {}
    eligible = {m.memory_id: m for m in roots}
    for skill in skills:
        if skill.source_lesson_id in eligible and is_relevant(observations['query_tokens'], skill.purpose):
            matches.setdefault(skill.source_lesson_id, []).append(LessonSkillMatch(skill.skill_id, skill.conditions))
    partners = {}
    for conflict in observations['conflicts']:
        a, b = conflict.memory_ids
        partners.setdefault(a, []).append(b)
        partners.setdefault(b, []).append(a)
    for mid, links in matches.items():
        prior = decisions.get(mid, LessonDecision(eligible[mid], 'candidate', (), (),
                                                 conflicts_with=tuple(partners.get(mid, ()))))
        decisions[mid] = replace(prior, decision='admitted',
                                 channels=prior.channels + ('skill_purpose',),
                                 reasons=tuple('no_direct_memory_match' if r == 'no_direct_match' else r for r in prior.reasons) + ('direct_skill_purpose_match',),
                                 skill_matches=tuple(links))
    # A new direct match must disclose its canonical conflicts too, including
    # participants outside the eligible Lesson pool. Never admit a partner.
    pending = list(decisions)
    for mid in pending:
        for partner in partners.get(mid, ()):
            if partner not in decisions:
                decisions[partner] = LessonDecision(observations['participants'][partner], 'candidate',
                    ('conflict',), ('open_conflict_participant',), conflicts_with=tuple(partners.get(partner, ())))
                pending.append(partner)
    admitted = [decisions[m.memory_id] for m in roots if m.memory_id in decisions and decisions[m.memory_id].decision == 'admitted']
    candidates = [d for d in decisions.values() if d.decision == 'candidate']
    abstained = view.complete and not admitted
    return LessonRetrieval(decisions=tuple(admitted + candidates), complete=view.complete,
                           incomplete_reasons=view.incomplete_reasons, abstained=abstained,
                           abstention_reason='no_direct_match' if abstained else None)
