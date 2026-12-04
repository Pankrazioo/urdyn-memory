# General Memory query (0.5.0)

Frozen contract `general-query-v1`. `Urdyn.query(text, *, kinds=None, limit=20,
include_history=False)` searches only the already-open Brain. Supported kinds:
`note`, `decision`, `lesson`, `root_cause`, `pending`, `question`, `invariant`,
`environment`, `invalidation`. Source documents are provenance, not Memory hits.

Text must be a nonempty string. `kinds` is None (all kinds) or a nonempty list/
tuple of valid kind strings; duplicates are removed. `limit` is an integer
excluding bool, from 1 through 1000. History is a strict bool. Invalid arguments
raise ValueError before retrieval. Query text is never silently truncated.

Current records and kind filters are applied before channel decisions. Explicit
history additionally retrieves superseded matching records as candidates only,
never as current admission. Unverified Lessons may be direct/semantic candidates
but cannot acquire verified-Lesson admission. No implicit project scope exists.

Root causes reuse root-cause-query-v1. Eligible current verified Lessons reuse
lesson-query-v2, including canonical Skill purpose matching. Other current kinds
use the existing lexical/FTS direct matching rules; semantic similarity proposes
candidates only. No new score, fusion, threshold or entailment verifier is added.
A full eligible semantic ranking is exploratory, not precision-qualified.

FTS rows are restricted to eligible records BEFORE its existing 200-row admission
scan. Extra matches declare channel truncation. Lexical matching examines the
eligible canonical set. Semantic ranking uses the existing eligible-vector rank
and reports missing coverage. There is no added semantic shortlist. Returned
`limit` is applied only after all admission decisions. Admitted hits retain the
existing canonical order; candidates use the existing semantic order, then the
existing canonical proposal order. Admission priority follows existing retrieval
composition; it does not invent a new numeric ranking.

Public immutable result types: QueryResult, QueryHit, MemoryReference,
QueryChannel, QueryProvenance, QueryConflict. Each hit contains the canonical
Memory, Brain-qualified reference, current flag, superseded-by references,
provenance, conflict participants, channels, available semantic score, decision,
reasons, policy version and Skill-match diagnostics when applicable. The Memory
ID IS its immutable canonical revision ID; no revision counter is fabricated.
Evidence without a Source stays Evidence; memories without evidence have an
empty provenance tuple. A Source observation in provenance explicitly says
whether it is the current observation; historical provenance is not relabelled.
Conflict metadata can disclose participants outside a kind/history filter, but
those references have no automatic admission and do not consume result slots.

QueryResult reports Brain ID, input/filter/history/limit, hits, per-channel state
and examined counts, eligible and admission-eligible counts, complete search
status/incomplete reasons, pre-limit admitted/candidate counts and result/channel
truncation. `query_text_truncated` is false. `results_truncated` is separate from
technical completeness. `abstained` means technically complete search with no
admission anywhere examined, even when candidates exist; incomplete empty results
are not abstentions. No informational completeness is certified (`not_assessed`).
ONNX unavailability is explicit; direct matches still work. `to_dict()` returns
JSON-compatible data with canonical timestamps in ISO format, without LLM render.
Recall and Preflight behavior is unchanged. The known long-document selection
failure is outside this Memory query contract and remains open.
