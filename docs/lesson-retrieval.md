# Lesson retrieval (0.5.0)

`Preflight.verified_lessons` contains current verified Lessons with a direct
lexical/FTS match to the query. Canonical verification does not certify query
relevance. Shared Evidence, clusters, Attempt relationships and similarity only
propose candidates. `lesson_retrieval` reports the `lesson-query-v2` policy,
`LessonDecision` admitted/candidate records, channels, reasons, available scores,
conflict links, completeness and abstention. As with root causes, an incomplete
empty search is not an abstention. Direct construction defaults to unreported
metadata (`None`). Multiple direct matches coexist.

Candidates retain canonical Memory and provenance unchanged. They are available
in Preflight and CLI diagnostics, but are not automatically inserted in LLM
context or promoted through validation/conflict projection. An admitted Lesson
still discloses its open conflicts, including the nonmatching participant.
The full eligible semantic ranking remains exploratory, without a new threshold.
Historical semantic floor/cap paths now supply proposals only.

A canonical Skill whose `source_lesson_id` exactly identifies an eligible current
Lesson can supply a direct match through that single Skill's `purpose` only.
The existing lexical matcher is applied independently to each purpose: name,
steps, conditions and other Skills are never concatenated into a match.
`LessonDecision.skill_matches` records `LessonSkillMatch` identifiers, the
`purpose` field and original conditions with `conditions_status=not_evaluated`.
`authorizes_execution` remains false, including explanatory or negative topical
queries. Relevance does not assert that the Skill's conditions hold.
Missing semantic evaluation reports `semantic_not_evaluated`, never complete.
