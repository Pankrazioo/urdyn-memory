"""Preflight: selecting prior experience relevant to an upcoming task.

Other pools retain their existing policy. Since 0.5.0 root causes have
separate query-relative admission metadata (see `RootCauseRetrieval`);
semantic scores in that view describe proposals, not authority. The older
channel description below applies to the other pools, not root admission.

Deterministic, not a search engine and not the Context Compiler: no
summarization, no token budgeting. Two independent, deterministic
retrieval channels feed the same admission decision (see
`_retrieval.py` for why): the structured lexical majority rule
(`_relevance.is_relevant`), and FTS5/BM25 candidate widening for
queries a natural phrasing dilutes past that rule's threshold. Either
channel admitting a candidate is enough; a candidate need not clear
both.

Relevance is decided two ways:

1. Direct vocabulary overlap with the task (an attempt's own task/approach
   text, a lesson's or root cause's own content), through either channel.
2. Shared provenance: a root cause or lesson that cites the same Evidence
   as an attempt already judged relevant is included even if its own
   wording shares no vocabulary with the task at all. A root cause like
   "the old token was reused after rotation" has nothing lexically in
   common with "authentication refresh logic" — it is relevant because it
   explains the *same observed failure*, which Evidence is what actually
   connects it to the matching attempt.

A third, OPTIONAL channel (A7.4) can widen candidate recall further: a
calibrated semantic-similarity admission (`_semantic.py`, brute-force
cosine over static embeddings), passed in here as
`attempt_semantic_admitted`/`memory_semantic_admitted` -- pre-computed
id sets, already filtered through whichever abstention policy decides
"is this candidate semantically relevant enough" for the pool they came
from (see `_semantic.py`'s module docstring). Historically at most one
id each; since A23.1 the caller's verified-lesson pool contributes a
BOUNDED SET instead of a single winner, which changes nothing here --
this module has never done anything with these but test id membership,
and deliberately does not know how many ids any pool decided to admit
or why. This module never
computes or sees a similarity score itself: it only checks id membership,
exactly like the FTS channel above. Defaults to empty, so a workspace
without the `[semantic]` extra installed (or without `urdyn semantic
setup` having been run) behaves exactly as it did before A7.4.

`open_conflicts` (A14.1) is a fourth, orthogonal signal, not a fourth
relevance channel: it never decides whether a Memory is shown, only
whether Urdyn additionally discloses that a shown Memory is party to an
open canonical `Conflict` (see `_conflict.py`). See `PreflightConflict`
and `Preflight.open_conflicts` for the relevance rule and why it
deliberately reuses this module's existing machinery instead of adding a
new semantic pool.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping, Sequence

from ._attempt import OUTCOME_FAILED, OUTCOME_SUCCEEDED, Attempt
from ._chunk import DEFAULT_CHUNK_MAX_CHARS, EvidenceChunk, chunk_evidence, score_evidence_chunks
from ._conflict import Conflict
from ._errors import UrdynStorageError
from ._evidence import RECOMMENDED_VALIDATION_EVIDENCE_KINDS, Evidence
from ._memory import Memory
from ._relevance import attempt_search_text as _attempt_search_text
from ._relevance import is_relevant as _is_relevant
from ._relevance import memory_search_text as _memory_search_text
from ._relevance import tokens as _tokens
from ._retrieval import fts_admitted_ids as _fts_admitted_ids
from ._semantic_store import SemanticState
from ._source import Source
from ._skill import Skill
from ._chunk import chunk_semantic_id
from ._root_cause_retrieval import RootCauseRetrieval, root_cause_retrieval
from ._lesson_retrieval import LessonRetrieval, lesson_retrieval

_VALIDATION_EVIDENCE_KINDS = RECOMMENDED_VALIDATION_EVIDENCE_KINDS


def attempt_is_relevant(
    query_tokens: frozenset[str],
    attempt: Attempt,
    *,
    fts_admitted_ids: frozenset[str],
    semantic_admitted_ids: frozenset[str],
) -> bool:
    """Whether `attempt` clears any of the three independent attempt
    relevance channels described in the module docstring: lexical
    majority overlap, FTS5/BM25 widening, or semantic admission.

    Extracted from `build_preflight` (A29.1) so `Urdyn.context()` can
    apply the identical admission decision to standalone attempt
    candidates without re-deriving it -- there is exactly one definition
    of "is this attempt relevant to this task", used by both consumers.
    """
    if _is_relevant(query_tokens, _attempt_search_text(attempt.task, attempt.approach)):
        return True
    if attempt.attempt_id in fts_admitted_ids:
        return True
    return attempt.attempt_id in semantic_admitted_ids


def evidence_is_relevant(
    query_tokens: frozenset[str],
    evidence: Evidence,
    *,
    fts_admitted_ids: frozenset[str],
    semantic_admitted_ids: frozenset[str],
) -> bool:
    """Whether a seeded document's current-observation `evidence`
    clears any of the three independent relevance channels described in
    the module docstring: lexical majority overlap over its own
    `content`, FTS5/BM25 widening, or semantic admission.

    Same two-of-four shape as `attempt_is_relevant`: no provenance-
    rescue channel, because Evidence does not cite other Evidence the
    way a Memory does. Used only by `Urdyn.context()`'s PROJECT EVIDENCE
    pool -- `build_preflight` never calls this, exactly as it never
    reads Decision memories (see `_context.py`'s module docstring for
    why `context()` and `preflight()` deliberately differ here).
    """
    return evidence_admission(
        query_tokens,
        evidence,
        fts_admitted_ids=fts_admitted_ids,
        semantic_admitted_ids=semantic_admitted_ids,
    ).admitted


CHANNEL_LEXICAL = "lexical"
CHANNEL_FTS = "fts"
CHANNEL_SEMANTIC = "semantic"


@dataclasses.dataclass(frozen=True, slots=True)
class EvidenceAdmission:
    """WHICH of `evidence_is_relevant`'s three channels fired, not just
    whether any of them did.

    Internal instrumentation only: no public API, no CLI output, and
    nothing here changes the admission DECISION -- `admitted` is exactly
    the boolean OR the three channels always produced. It exists because
    "this document was admitted" alone is unactionable when a real
    workspace surfaces a surprising document: knowing it came in through
    FTS widening rather than lexical majority is the difference between
    a tuning question and a corpus question.
    """

    lexical: bool
    fts: bool
    semantic: bool

    @property
    def admitted(self) -> bool:
        return self.lexical or self.fts or self.semantic

    @property
    def channels(self) -> tuple[str, ...]:
        names = []
        if self.lexical:
            names.append(CHANNEL_LEXICAL)
        if self.fts:
            names.append(CHANNEL_FTS)
        if self.semantic:
            names.append(CHANNEL_SEMANTIC)
        return tuple(names)


def evidence_admission(
    query_tokens: frozenset[str],
    evidence: Evidence,
    *,
    fts_admitted_ids: frozenset[str],
    semantic_admitted_ids: frozenset[str],
) -> EvidenceAdmission:
    """The per-channel breakdown behind `evidence_is_relevant`.

    Evaluates all three channels rather than short-circuiting on the
    first hit. That is a deliberate, bounded cost paid for observability:
    `_is_relevant` is a set intersection over an already-tokenized
    document and the other two are frozenset membership tests, so
    nothing here is a new pass over the corpus.
    """
    return EvidenceAdmission(
        lexical=_is_relevant(query_tokens, evidence.content),
        fts=evidence.evidence_id in fts_admitted_ids,
        semantic=evidence.evidence_id in semantic_admitted_ids,
    )


@dataclasses.dataclass(frozen=True, slots=True)
class ProjectEvidenceCandidate:
    """One admitted chunk of one seeded document, carrying the signals
    that decide where it sits in the budget queue.

    `lexical_shared_tokens` is the (intent-weighted, A54 --
    `_chunk._weighted_overlap`) score `score_evidence_chunks` already
    computes to order chunks WITHIN a document; `semantic_score` is the
    cosine the semantic channel already computed for this exact chunk
    when available, otherwise None. An observed 0.0 remains distinct.
    Only semantic-admitted Sources use this value in the existing order key.
    """

    evidence: Evidence
    source_path: str
    chunk: EvidenceChunk
    lexical_shared_tokens: int
    semantic_score: float | None
    admission: EvidenceAdmission
    source_id: str | None = None
    semantic_match: bool = False


def ordered_project_evidence(
    query_tokens: frozenset[str],
    current_source_evidence: Sequence[tuple[Source, Evidence]],
    *,
    fts_admitted_ids: frozenset[str],
    semantic_admitted_ids: frozenset[str],
    semantic_scores: Mapping[str, float] | None = None,
    max_chars: int = DEFAULT_CHUNK_MAX_CHARS,
    _admissions: list | None = None,
) -> tuple[ProjectEvidenceCandidate, ...]:
    """Compose current admitted Source chunks using existing ranking signals.

    Source admission and the ordering key are unchanged: lexical overlap,
    observed chunk cosine, path, chunk index. Per-Source maxima grant Source
    admission only; they are never copied to its individual chunks. Observed
    semantic chunks survive the lexical leading-chunk fallback so their exact
    identity and score can reach sufficiency, budget selection and diagnostics.
    """
    scores = semantic_scores or {}
    candidates: list[ProjectEvidenceCandidate] = []
    for source, evidence in current_source_evidence:
        admission = evidence_admission(
            query_tokens,
            evidence,
            fts_admitted_ids=fts_admitted_ids,
            semantic_admitted_ids=semantic_admitted_ids,
        )
        if _admissions is not None:
            _admissions.append((source, evidence, admission))
        if not admission.admitted:
            continue
        chunks = chunk_evidence(evidence, max_chars=max_chars)
        observed = {chunk_semantic_id(evidence.evidence_id, c.chunk_index):
                    float(scores[chunk_semantic_id(evidence.evidence_id, c.chunk_index)])
                    for c in chunks if chunk_semantic_id(evidence.evidence_id, c.chunk_index) in scores}
        best = max(observed.values(), default=None)
        scored = list(score_evidence_chunks(query_tokens, chunks))
        included = {c.chunk_index for _, c in scored}
        # Lexical zero-overlap fallback must not erase observed semantic
        # passages. Retain their existing scores; use the unchanged key.
        if admission.semantic:
            scored.extend(score_evidence_chunks(query_tokens, (c,))[0]
                          for c in chunks if c.chunk_index not in included
                          and chunk_semantic_id(evidence.evidence_id, c.chunk_index) in observed)
        for shared, chunk in scored:
            cid = chunk_semantic_id(evidence.evidence_id, chunk.chunk_index)
            semantic_score = observed.get(cid)
            candidates.append(
                ProjectEvidenceCandidate(
                    evidence=evidence,
                    source_path=source.path,
                    chunk=chunk,
                    lexical_shared_tokens=shared,
                    semantic_score=semantic_score,
                    admission=admission,
                    source_id=source.source_id,
                    semantic_match=admission.semantic and cid in observed and observed[cid] == best,
                )
            )
    candidates.sort(
        key=lambda c: (-c.lexical_shared_tokens, -(c.semantic_score if c.admission.semantic and c.semantic_score is not None else 0.0), c.source_path, c.chunk.chunk_index)
    )
    return tuple(candidates)


def minimum_sufficient_project_evidence(
    query_tokens: frozenset[str],
    candidates: Sequence[ProjectEvidenceCandidate],
) -> tuple[ProjectEvidenceCandidate, ...]:
    """Preserve lexical coverage and observed semantic winning passages.

    Keep the first candidate, new query-token coverage, the first semantic
    Source and all tied maximum-scoring observed chunks of admitted Sources.
    Source-level admission does not prove its other chunks redundant or
    relevant. All remaining candidates stay in the selection trace with a
    sufficiency omission reason. No score, threshold or ordering is invented;
    compiler budget selection remains a prefix scan.
    """
    kept: list[ProjectEvidenceCandidate] = []
    covered: set[str] = set()
    represented_sources: set[str] = set()
    for candidate in candidates:
        chunk_tokens = query_tokens & _tokens(candidate.chunk.text)
        new_tokens = chunk_tokens - covered
        new_semantic_source = candidate.admission.semantic and candidate.evidence.evidence_id not in represented_sources
        if not kept or new_tokens or new_semantic_source or candidate.semantic_match:
            kept.append(candidate)
            covered |= chunk_tokens
            represented_sources.add(candidate.evidence.evidence_id)
    return tuple(kept)


@dataclasses.dataclass(frozen=True, slots=True)
class ProjectEvidenceTrace:
    """One derived, public selection record about how a
    PROJECT EVIDENCE candidate fared in one `context()` call.

    Exposed through CompiledContext.project_evidence as diagnostic metadata;
    omitted passages do not become LLM instructions. Evidence and Source IDs
    identify the current observation; offsets are exact character intervals.
    """

    source_path: str
    chunk_index: int
    chunk_count: int
    channels: tuple[str, ...]
    lexical_shared_tokens: int
    semantic_score: float | None
    position: int
    sufficient: bool
    selected: bool
    evidence_id: str | None = None
    source_id: str | None = None
    chunk_id: str | None = None
    start: int | None = None
    end: int | None = None
    reason: str | None = None


def trace_project_evidence(
    candidates: Sequence[ProjectEvidenceCandidate],
    selected_keys: frozenset[tuple[str, int]],
    *,
    sufficient_keys: frozenset[tuple[str, int]] | None = None,
) -> tuple[ProjectEvidenceTrace, ...]:
    """Pair each ordered candidate with whether the budget scan actually
    took it. `selected_keys` is `(source_path, chunk_index)` pairs, the
    only identity a rendered PROJECT EVIDENCE item exposes (its
    `entity_id` is the PARENT Evidence's, shared by every chunk of
    document -- see `_chunk.py`).

    `sufficient_keys` (A54) is the same kind of key set, but for which
    candidates survived `minimum_sufficient_project_evidence` -- so a
    candidate that was cut for REDUNDANCY (never even offered to the
    budget scan) can be told apart, in this diagnostic-only trace, from
    one that was cut because it did not FIT. `None` (the default) marks
    every candidate sufficient, for callers that never ran that filter.
    """
    sufficient = sufficient_keys if sufficient_keys is not None else None
    retained_texts = set()
    rows = []
    for position, candidate in enumerate(candidates):
        key = (candidate.source_path, candidate.chunk.chunk_index)
        kept = sufficient is None or key in sufficient
        selected = key in selected_keys
        text_key = (candidate.evidence.evidence_id, candidate.source_id,
                    candidate.source_path, candidate.chunk.text)
        duplicate = not kept and text_key in retained_texts
        if kept:
            retained_texts.add(text_key)
        reason = ("selected" if selected else "budget" if kept else
                  "duplicate_text" if duplicate else "query_token_coverage")
        rows.append(ProjectEvidenceTrace(
            source_path=candidate.source_path, chunk_index=candidate.chunk.chunk_index,
            chunk_count=candidate.chunk.chunk_count, channels=candidate.admission.channels,
            lexical_shared_tokens=candidate.lexical_shared_tokens,
            semantic_score=candidate.semantic_score, position=position,
            sufficient=kept, selected=selected,
            evidence_id=candidate.evidence.evidence_id, source_id=candidate.source_id,
            chunk_id=chunk_semantic_id(candidate.evidence.evidence_id,candidate.chunk.chunk_index),
            start=candidate.chunk.start, end=candidate.chunk.end, reason=reason,
        ))
    return tuple(rows)


def memory_is_relevant(
    query_tokens: frozenset[str],
    memory: Memory,
    *,
    fts_admitted_ids: frozenset[str],
    semantic_admitted_ids: frozenset[str],
    relevant_attempt_evidence_ids: frozenset[str],
) -> bool:
    """Whether `memory` clears any of the four independent memory
    relevance channels described in the module docstring: lexical
    majority overlap, FTS5/BM25 widening, semantic admission, or
    evidence-provenance rescue.

    Extracted from `build_preflight` (A29.1) for the same reason as
    `attempt_is_relevant`: `Urdyn.context()` needs the identical
    decision for Memory kinds `build_preflight` itself never receives
    (`invariant`, `decision`), and must not re-implement the four-channel
    rule to get it.
    """
    if _is_relevant(query_tokens, _memory_search_text(memory.content)):
        return True
    if memory.memory_id in fts_admitted_ids:
        return True
    if memory.memory_id in semantic_admitted_ids:
        return True
    return not relevant_attempt_evidence_ids.isdisjoint(memory.evidence_ids)


@dataclasses.dataclass(frozen=True, slots=True)
class RelevanceContext:
    """Precomputed relevance-admission inputs shared by every candidate
    category `build_preflight` and `Urdyn.context()` both filter over:
    the FTS-admitted id sets for each entity type, and which attempts are
    already judged relevant to `task` -- the basis
    `relevant_attempt_evidence_ids` (evidence-provenance rescue) needs.
    Never persisted, never returned from a public API: purely an
    intermediate result of `build_relevance_context`.
    """

    query_tokens: frozenset[str]
    attempt_fts_admitted: frozenset[str]
    memory_fts_admitted: frozenset[str]
    known_failures: tuple[Attempt, ...]
    relevant_successes: tuple[Attempt, ...]
    relevant_attempt_evidence_ids: frozenset[str]
    source_evidence_fts_admitted: frozenset[str] = frozenset()


def build_relevance_context(
    task: str,
    *,
    attempts: list[Attempt],
    attempt_fts_candidates: list[tuple[str, str]] = (),
    memory_fts_candidates: list[tuple[str, str]] = (),
    attempt_semantic_admitted: frozenset[str] = frozenset(),
    source_evidence_fts_candidates: list[tuple[str, str]] = (),
) -> RelevanceContext:
    """The one place `task` is tokenized and attempts are sorted into
    known-failure/relevant-success pools. Both `build_preflight` and
    `Urdyn.context()` call this rather than re-deriving it, so the two
    consumers can never silently disagree about which attempts are
    relevant to `task` or which Evidence a provenance rescue may cite.

    `source_evidence_fts_candidates`/`source_evidence_fts_admitted`
    follow the same shape as the attempt/memory FTS pair, computed here
    for the same reason (one tokenization of `task`, shared by every
    consumer) even though only `Urdyn.context()`'s PROJECT EVIDENCE pool
    reads the result today -- `build_preflight` simply never looks at
    this field, exactly as it never reads `decision_memories`.
    """
    query_tokens = frozenset(_tokens(task))
    attempt_fts_admitted = _fts_admitted_ids(query_tokens, list(attempt_fts_candidates))
    memory_fts_admitted = _fts_admitted_ids(query_tokens, list(memory_fts_candidates))
    source_evidence_fts_admitted = _fts_admitted_ids(query_tokens, list(source_evidence_fts_candidates))

    def _attempt_matches(attempt: Attempt) -> bool:
        return attempt_is_relevant(
            query_tokens,
            attempt,
            fts_admitted_ids=attempt_fts_admitted,
            semantic_admitted_ids=attempt_semantic_admitted,
        )

    known_failures = tuple(a for a in attempts if a.outcome == OUTCOME_FAILED and _attempt_matches(a))
    relevant_successes = tuple(a for a in attempts if a.outcome == OUTCOME_SUCCEEDED and _attempt_matches(a))
    relevant_attempt_evidence_ids = frozenset(
        evidence_id for attempt in (*known_failures, *relevant_successes) for evidence_id in attempt.evidence_ids
    )
    return RelevanceContext(
        query_tokens=query_tokens,
        attempt_fts_admitted=attempt_fts_admitted,
        memory_fts_admitted=memory_fts_admitted,
        known_failures=known_failures,
        relevant_successes=relevant_successes,
        relevant_attempt_evidence_ids=relevant_attempt_evidence_ids,
        source_evidence_fts_admitted=source_evidence_fts_admitted,
    )


@dataclasses.dataclass(frozen=True, slots=True)
class PreflightConflict:
    """A derived, read-only pairing of a canonical `Conflict` with the two
    Memories it names, scoped to a single `Preflight` result.

    NOT a canonical primitive: `Conflict` itself (see `_conflict.py`)
    deliberately carries only `memory_ids`/`recorded_at`, because the
    conflict relation is a fact about two ids, not about their content.
    But a `Preflight` result is meant to be self-sufficient -- a consumer
    that already has one should not need a second lookup (`state()`,
    `timeline()`, or a new `get_memory()`) just to read what the two
    participants actually say. This type closes exactly that gap, for
    THIS result only: it is never persisted, never returned by any other
    API, and changes nothing about what `Urdyn.conflicts()`/
    `Urdyn.open_conflicts()` return.

    `memories` holds the SAME `Memory` objects admitted elsewhere in this
    `Preflight` when a participant also qualifies for `root_causes`/
    `verified_lessons`/`open_invalidations` -- never a copy, never
    derived or summarized text. Always ordered like `conflict.memory_ids`:
    `memories[0]` is the Memory named by `memory_ids[0]`, `memories[1]`
    by `memory_ids[1]`, regardless of which order the two Memories were
    created or declared in (see `_conflict.canonical_pair`).
    """

    conflict: Conflict
    memories: tuple[Memory, Memory]


@dataclasses.dataclass(frozen=True, slots=True)
class Preflight:
    """Prior experience relevant to a task, grouped by what it means for
    an agent about to start work. A category is empty, not absent, when
    Urdyn has nothing relevant on record for it.

    Since 0.5.0 `root_causes` contains direct lexical/FTS matches only.
    `root_cause_retrieval` separately describes admitted results and
    exploratory candidates, channels, scores, completeness and abstention.
    Neither decision certifies truth or changes canonical epistemic state.
    None means the policy was not reported (including direct construction),
    never verified admission. See `docs/root-cause-retrieval.md`.

    `lesson_retrieval` applies the same direct-match policy to verified Lessons.
    Similarity and provenance produce candidates, not query admission.

    `invariants` (A9.1) is the one exception to "relevant to a task": it
    is every CURRENT project-wide operational invariant (`Memory` of kind
    `invariant`), included unconditionally regardless of `task`'s own
    wording. An invariant is not a piece of experience that may or may
    not bear on this particular task the way a lesson or root cause
    does -- it is a constraint the project holds at all times, so it
    bypasses the lexical/FTS/semantic admission channels entirely and is
    filtered only by current state (superseded invariants are excluded,
    exactly like every other kind). Deliberately placed last and
    defaulted to `()` to keep the pre-A9.1 four-field shape a valid,
    unbroken prefix of this one.

    `open_invalidations` (A11.3) is every CURRENT `Memory` of kind
    `invalidation` relevant to `task`, using the same relevance-matching
    machinery as `root_causes` and `verified_lessons`. Unlike `invariants`,
    an invalidation is not project-wide by default and does not bypass
    relevance matching. It answers a question none of the other fields
    can: not "what do we currently know" but "what prior knowledge had
    its current authority explicitly withdrawn without a replacement".
    An agent must not confuse an empty `root_causes`/`verified_lessons`/
    `invariants` (Urdyn has nothing on record) with a non-empty
    `open_invalidations` (Urdyn had something on record and explicitly
    stopped trusting it). Never contains the Memory that was invalidated
    -- only the invalidation itself. Deliberately placed last and
    defaulted to `()` for the same backward-compatibility reason as
    `invariants`.

    `pending` (A22.1) is every CURRENT `Memory` of kind `pending`
    relevant to `task`, using the same relevance-matching machinery as
    `root_causes`/`verified_lessons`/`open_invalidations`. Like
    `open_invalidations` and UNLIKE `invariants`, unfinished operational
    work is not project-wide by default: a pending item is surfaced only
    when it is relevant to THIS task, never as an unconditional dump of
    everything still open. It answers yet another question none of the
    other fields can: not "what do we currently know" and not "what did
    we stop trusting", but "what work is still open that bears on what
    you are about to do". A pending is NOT elevated in authority by its
    kind -- it keeps whatever `epistemic_state` it was recorded with
    (`user_asserted` by default), and being shown here is a statement
    about relevance, never about truth. Closure needs no new mechanism:
    a completed or cancelled pending is superseded by whatever Memory
    records the resolution (see `_memory.py`'s KIND_PENDING note), which
    makes it non-current, which removes it from this field for exactly
    the same reason it removes it from every other one. Deliberately
    placed last and defaulted to `()` for the same
    backward-compatibility reason as `invariants`/`open_invalidations`/
    `open_conflicts`.

    `open_conflicts` (A14.1) is every OPEN canonical `Conflict` (see
    `Urdyn.open_conflicts()` -- both participants current) relevant to
    `task`, paired with the two Memories it names as a `PreflightConflict`
    (see that class for why). A root-cause participant must be admitted
    in `root_causes`; candidate-only relations remain diagnostic in
    `root_cause_retrieval`. Other kinds retain their existing relevance
    rule (lexical, FTS, semantic, or evidence-provenance rescue), OR because
    it is already shown in `verified_lessons`/`open_invalidations` -- deliberately
    NOT `invariants`, whose always-include rule would otherwise make
    every conflict touching an invariant appear regardless of `task`. A
    conflict is included if EITHER participant is relevant -- one-sided
    sufficiency, not both: a Memory Urdyn is about to show as
    individually authoritative must never be shown without also
    surfacing that Urdyn knows it is contradicted, even if the other
    side of that contradiction says nothing the task's own wording
    matches. This never changes `verified`/epistemic status, never
    resolves which side is correct, and never removes anything from
    `root_causes`/`verified_lessons`/`open_invalidations` -- it is a
    strictly additive signal alongside them. Deliberately placed last and
    defaulted to `()` for the same backward-compatibility reason as
    `invariants`/`open_invalidations`.

    `retrieval` (A27) is not experience at all: it reports which
    retrieval substrate produced this result -- semantic plus lexical,
    or lexical alone because the semantic index was never enabled, is
    unusable on this machine, or could not be brought up to date. A26
    measured why a consumer needs it: with the semantic index absent,
    every semantic pool returned "nothing admitted", which is exactly
    what a pool that RAN and abstained returns, so an incomplete answer
    was indistinguishable from a complete one. `None` only when a caller
    built this object directly instead of going through
    `Urdyn.preflight()`. Excluded from `is_empty()` on purpose: it
    describes HOW the answer was produced, never WHAT was found -- an
    empty result with a healthy substrate and an empty result with no
    substrate are both empty, and that is the point of reporting it
    separately.

    `search_index` () reports the derived FTS5 index this call
    could use: `missing` (the FTS channel could not contribute any
    candidate) or `unchecked` (present and used, not verified by this
    call; `Urdyn.search_index_state()` verifies it). Like `retrieval`, it
    describes HOW the answer was produced and never changes WHAT was
    selected. `None` when built directly instead of through `Urdyn`.
    """

    task: str
    known_failures: tuple[Attempt, ...]
    root_causes: tuple[Memory, ...]
    verified_lessons: tuple[Memory, ...]
    recommended_validation: tuple[Evidence, ...]
    invariants: tuple[Memory, ...] = ()
    open_invalidations: tuple[Memory, ...] = ()
    open_conflicts: tuple[PreflightConflict, ...] = ()
    pending: tuple[Memory, ...] = ()
    retrieval: SemanticState | None = None
    search_index: str | None = None
    # None preserves direct construction and explicitly means policy unreported.
    root_cause_retrieval: RootCauseRetrieval | None = None
    lesson_retrieval: LessonRetrieval | None = None

    def is_empty(self) -> bool:
        return not (
            self.known_failures
            or self.root_causes
            or self.verified_lessons
            or self.recommended_validation
            or self.invariants
            or self.open_invalidations
            or self.open_conflicts
            or self.pending
        )


def build_preflight(
    task: str,
    *,
    attempts: list[Attempt],
    root_cause_memories: list[Memory],
    verified_lesson_memories: list[Memory],
    evidence_lookup: Callable[[str], Evidence],
    attempt_fts_candidates: list[tuple[str, str]] = (),
    memory_fts_candidates: list[tuple[str, str]] = (),
    attempt_semantic_admitted: frozenset[str] = frozenset(),
    memory_semantic_admitted: frozenset[str] = frozenset(),
    invariant_memories: list[Memory] = (),
    invalidation_memories: list[Memory] = (),
    pending_memories: list[Memory] = (),
    open_conflicts: list[Conflict] = (),
    conflict_participants: Mapping[str, Memory] = {},  # noqa: B006 -- never mutated, see below
    retrieval: SemanticState | None = None,
    search_index: str | None = None,
    root_cause_semantic_scores: tuple[tuple[str, float], ...] = (),
    root_cause_semantic_incomplete: str | None = "semantic_not_evaluated",
    lesson_semantic_scores: tuple[tuple[str, float], ...] = (),
    lesson_semantic_incomplete: str | None = "semantic_not_evaluated",
    lesson_skills: Sequence[Skill] = (),
) -> Preflight:
    """Pure selection logic, operating on data already fetched from
    storage. Takes no dependency on SQLite so it can be tested and
    reasoned about independently of the storage boundary.

    `attempt_fts_candidates`/`memory_fts_candidates` are `(entity_id,
    text)` pairs already ranked best-first by BM25 for this `task` (see
    `MemoryStore.search_candidates`), or `()` if FTS5 is unavailable --
    channel B then contributes nothing and matching falls back to the
    lexical channel alone, exactly as before A7. Only ids also present
    in `attempts`/`root_cause_memories`/`verified_lesson_memories` can
    ever be admitted through them: those lists are already filtered to
    current state and, for lessons, to `verified` -- a candidate the FTS
    channel ranks highly but that was excluded from those lists (a
    superseded memory, an unverified lesson) is never even considered,
    the same way a lexical match on such an item already isn't.

    `evidence_lookup` is expected to raise if given an id that does not
    resolve: every id passed to it here came from an attempt's or
    memory's own `evidence_ids`, so a miss means the persisted provenance
    link is dangling, not that the caller asked about something that
    was never expected to exist.

    `invariant_memories` (A9.1) bypasses relevance matching entirely: the
    caller is expected to have already filtered it to current, kind
    `invariant` memories (see `Urdyn.preflight`), and every one of them
    is included in the result regardless of `task`. No lexical/FTS/
    semantic channel is consulted for this field.

    `invalidation_memories` (A11.3) is expected to already be filtered to
    current, kind `invalidation` memories, exactly like
    `root_cause_memories`/`verified_lesson_memories`. Unlike
    `invariant_memories`, it goes through the SAME `_memory_matches`
    relevance gate as root causes/lessons -- an invalidation is not
    project-wide by default. `memory_semantic_admitted` is shared with
    root causes/lessons only insofar as the caller chooses to union
    independently-computed admission sets before calling this function;
    this function itself does not know or care where that set's members
    came from, so it cannot introduce cross-pool competition on its own.

    `pending_memories` (A22.1) is expected to already be filtered to
    current, kind `pending` memories, exactly like
    `invalidation_memories`, and goes through the SAME `_memory_matches`
    relevance gate -- no new threshold, no pending-specific score, no
    boost, and specifically no "return everything still open" shortcut.
    A22 measured that the existing gate already both admits the relevant
    pending and rejects the unrelated one for the same task, so the only
    thing missing was this parameter. The caller is expected to have
    computed whatever semantic admission it wants for pending in its OWN
    disjoint pool (see `Urdyn.preflight`); this function only checks id
    membership in `memory_semantic_admitted` and therefore cannot itself
    create competition between pending and any other category.

    `open_conflicts` (A14.1) is expected to already be filtered to OPEN
    conflicts (see `Urdyn.open_conflicts()`) -- this function has no
    concept of "current" and does not re-derive it. `conflict_participants`
    must map every id named by every conflict in `open_conflicts` to its
    (current) `Memory`; a miss raises `UrdynStorageError` rather than
    silently dropping the conflict (see the fail-closed check below).
    Deliberately takes NO new semantic admission set for conflicts: a
    participant inherits relevance from `root_causes`/`verified_lessons`/
    `open_invalidations` if it is already in one of them (which already
    reflects whatever the semantic channel decided for that field), and
    otherwise falls back to the same lexical/FTS/semantic/evidence-rescue
    `_memory_matches` gate used everywhere else in this function -- never
    a dedicated conflict-only semantic pool (see A14.0.1's
    cross-conflict-suppression finding for why one was rejected).
    """
    relevance = build_relevance_context(
        task,
        attempts=attempts,
        attempt_fts_candidates=attempt_fts_candidates,
        memory_fts_candidates=memory_fts_candidates,
        attempt_semantic_admitted=attempt_semantic_admitted,
    )
    query_tokens = relevance.query_tokens
    known_failures = relevance.known_failures
    relevant_successes = relevance.relevant_successes

    def _memory_matches(memory: Memory) -> bool:
        return memory_is_relevant(
            query_tokens,
            memory,
            fts_admitted_ids=relevance.memory_fts_admitted,
            semantic_admitted_ids=memory_semantic_admitted,
            relevant_attempt_evidence_ids=relevance.relevant_attempt_evidence_ids,
        )

    # Root causes and Lessons separate direct admission from proposals.
    # Invalidation and pending pools retain their existing rules.
    lesson_view = lesson_retrieval(
        skills=lesson_skills,        roots=verified_lesson_memories, query_tokens=query_tokens,
        fts_candidates=memory_fts_candidates, fts_admitted=relevance.memory_fts_admitted,
        semantic_proposals=memory_semantic_admitted, semantic_scores=lesson_semantic_scores,
        semantic_incomplete=lesson_semantic_incomplete,
        relevant_evidence=relevance.relevant_attempt_evidence_ids,
        retrieval=retrieval, search_index=search_index,
        conflicts=open_conflicts, participants=conflict_participants,
    )
    verified_lessons = tuple(d.memory for d in lesson_view.decisions if d.decision == "admitted")
    open_invalidations = tuple(memory for memory in invalidation_memories if _memory_matches(memory))
    pending = tuple(memory for memory in pending_memories if _memory_matches(memory))

    candidate_evidence_ids: list[str] = []
    for source in (*verified_lessons, *relevant_successes):
        for evidence_id in source.evidence_ids:
            if evidence_id not in candidate_evidence_ids:
                candidate_evidence_ids.append(evidence_id)

    recommended_validation = []
    for evidence_id in candidate_evidence_ids:
        evidence = evidence_lookup(evidence_id)
        if evidence.kind in _VALIDATION_EVIDENCE_KINDS:
            recommended_validation.append(evidence)

    # [A14.1] Fail-closed integrity: every participant of every OPEN
    # conflict must resolve in `conflict_participants`. `open_conflicts()`
    # already guarantees both participants are current, and the caller is
    # expected to have built `conflict_participants` from that SAME
    # current-state read -- so a miss here is never "this conflict just
    # isn't relevant", it is `conflict_participants`/`open_conflicts`
    # disagreeing about what is current, an internal inconsistency.
    # Silently dropping such a conflict would make storage corruption
    # indistinguishable from "Urdyn checked and found nothing wrong",
    # which is exactly the false certainty A14 exists to prevent -- so
    # this raises instead of skipping, checked BEFORE relevance so a
    # corrupted-but-irrelevant conflict cannot slip through unexamined.
    for conflict in open_conflicts:
        for memory_id in conflict.memory_ids:
            if memory_id not in conflict_participants:
                raise UrdynStorageError(
                    f"Open conflict {conflict.memory_ids!r} references memory {memory_id!r} "
                    "that is missing from the current participant map"
                )

    root_view = root_cause_retrieval(
        roots=root_cause_memories, query_tokens=query_tokens,
        fts_candidates=memory_fts_candidates, fts_admitted=relevance.memory_fts_admitted,
        semantic_proposals=memory_semantic_admitted, semantic_scores=root_cause_semantic_scores,
        semantic_incomplete=root_cause_semantic_incomplete,
        relevant_evidence=relevance.relevant_attempt_evidence_ids,
        retrieval=retrieval, search_index=search_index,
        conflicts=open_conflicts, participants=conflict_participants,
    )
    root_causes = tuple(d.memory for d in root_view.decisions if d.decision == "admitted")

    # [A14.1] Rule A': a conflict participant is relevant if it clears
    # the same lexical/FTS/semantic/evidence-rescue gate as everything
    # else (`_memory_matches`), OR the SAME Memory object already
    # appears in `root_causes`/`verified_lessons`/`open_invalidations`.
    # Deliberately excludes `invariants`: those are always-include
    # regardless of `task`, so treating invariant membership as a
    # relevance signal would make every conflict touching an invariant
    # appear on every task, defeating relevance entirely (measured in
    # A14.0.1's invariant-contagion probe). This is also how semantic
    # admission reaches conflicts without a dedicated pool: if the
    # semantic channel already admitted a participant into one of the
    # three gated fields, it is already in `_conflict_gated_ids` below.
    _conflict_gated_ids = frozenset(
        memory.memory_id for memory in (*root_causes, *verified_lessons, *open_invalidations)
    )

    def _conflict_participant_relevant(memory_id: str) -> bool:
        if memory_id in _conflict_gated_ids:
            return True
        # Candidate-only root conflicts belong to diagnostic metadata,
        # not the legacy admitted-experience view or its is_empty().
        if conflict_participants[memory_id].kind in {"root_cause", "lesson"}:
            return False
        return _memory_matches(conflict_participants[memory_id])

    # One-sided sufficiency (A14.0.1): a Memory Urdyn is about to show
    # as individually authoritative must not be shown without also
    # surfacing that it is contradicted, even when the other side of that
    # contradiction says nothing the task's own wording matches.
    preflight_conflicts = tuple(
        PreflightConflict(
            conflict=conflict,
            memories=(
                conflict_participants[conflict.memory_ids[0]],
                conflict_participants[conflict.memory_ids[1]],
            ),
        )
        for conflict in open_conflicts
        if _conflict_participant_relevant(conflict.memory_ids[0])
        or _conflict_participant_relevant(conflict.memory_ids[1])
    )

    return Preflight(
        task=task,
        known_failures=known_failures,
        root_causes=root_causes,
        verified_lessons=verified_lessons,
        recommended_validation=tuple(recommended_validation),
        invariants=tuple(invariant_memories),
        open_invalidations=open_invalidations,
        open_conflicts=preflight_conflicts,
        pending=pending,
        retrieval=retrieval,
        search_index=search_index,
        root_cause_retrieval=root_view,
        lesson_retrieval=lesson_view,
    )
