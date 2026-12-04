"""Query-relative root-cause decisions, independent of canonical authority.

Introduced for 0.5.0. Only the existing direct lexical/FTS rules admit a
root cause. All other observed signals are exploratory proposals. Scores
describe similarity, never proof of relevance or truth. Nothing is persisted.
"""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Mapping, Sequence
from typing import Literal

from ._memory import Memory
from ._conflict import Conflict
from ._relevance import is_relevant, memory_search_text
from ._retrieval import _FTS_CANDIDATE_LIMIT
from ._semantic_store import SemanticState


@dataclass(frozen=True, slots=True)
class RootCauseDecision:
    """A query-relative decision about the unchanged canonical Memory.

    A conflict participant can have another kind and is then always a
    candidate in this view. Neither decision changes epistemic_state.
    """

    memory: Memory
    decision: Literal["admitted", "candidate"]
    channels: tuple[str, ...]
    reasons: tuple[str, ...]
    semantic_score: float | None = None
    conflicts_with: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RootCauseRetrieval:
    """Auditable root-cause search under a versioned admission policy.

    Semantic proposals retain the existing full eligible ranking, without
    a new threshold or winner. They are not a precision-qualified shortlist.
    Completeness means the configured channels were evaluated, not that all
    relevant facts were found. Abstention requires complete search and no
    admission; an incomplete empty answer is not reported as abstention.
    None on a directly constructed Preflight means unreported policy, not
    verified admission. The policy name grants no canonical authority.
    """

    policy_version: str = "root-cause-query-v1"
    decisions: tuple[RootCauseDecision, ...] = ()
    complete: bool = False
    incomplete_reasons: tuple[str, ...] = ("not_evaluated",)
    abstained: bool = False
    abstention_reason: str | None = None


def root_cause_retrieval(
    *, roots: Sequence[Memory], query_tokens: frozenset[str],
    fts_candidates: Sequence[tuple[str, str]], fts_admitted: frozenset[str],
    semantic_proposals: frozenset[str], semantic_scores: Sequence[tuple[str, float]],
    semantic_incomplete: str | None, relevant_evidence: frozenset[str],
    retrieval: SemanticState | None, search_index: str | None,
    conflicts: Sequence[Conflict], participants: Mapping[str, Memory],
) -> RootCauseRetrieval:
    """Compose decisions using existing matching and ranking observations."""
    incomplete = []
    if search_index != "unchecked":
        incomplete.append("fts_unavailable" if search_index == "missing" else "fts_not_reported")
    if len(fts_candidates) > _FTS_CANDIDATE_LIMIT:
        incomplete.append("fts_shortlist_truncated")
    if retrieval is None or retrieval.status != "ready":
        incomplete.append("semantic_unavailable" if retrieval is not None else "semantic_not_reported")
    if semantic_incomplete:
        incomplete.append(semantic_incomplete)
    scores = dict(semantic_scores)
    fts_seen = {eid for eid, _ in fts_candidates[:_FTS_CANDIDATE_LIMIT]}
    decisions = {}
    partners: dict[str, list[str]] = {}
    for conflict in conflicts:
        a, b = conflict.memory_ids
        partners.setdefault(a, []).append(b)
        partners.setdefault(b, []).append(a)
    for memory in roots:
        mid = memory.memory_id
        channels, reasons = [], []
        lexical = is_relevant(query_tokens, memory_search_text(memory.content))
        if lexical:
            channels.append("lexical")
            reasons.append("direct_lexical_match")
        if mid in fts_seen:
            channels.append("fts")
        if mid in fts_admitted:
            reasons.append("direct_fts_match")
        if mid in scores:
            channels.append("semantic")
            reasons.append("similarity_is_not_corroboration")
        if mid in semantic_proposals:
            channels.append("semantic_provenance_policy")
            reasons.append("legacy_semantic_or_cluster_proposal")
        if not relevant_evidence.isdisjoint(memory.evidence_ids):
            channels.append("attempt_evidence")
            reasons.append("shared_evidence_is_not_query_corroboration")
        if not (lexical or mid in fts_admitted or mid in scores or mid in semantic_proposals
                or not relevant_evidence.isdisjoint(memory.evidence_ids)):
            continue
        admitted = lexical or mid in fts_admitted
        if not admitted:
            reasons.append("no_direct_match")
        decisions[mid] = RootCauseDecision(
            memory, "admitted" if admitted else "candidate", tuple(channels), tuple(reasons),
            scores.get(mid), tuple(partners.get(mid, ())),
        )
    # Include both sides, even across kinds, without importing authority or
    # admitting a participant merely because the other side was retrieved.
    pending = list(decisions)
    for mid in pending:
        for partner in partners.get(mid, ()):
            if partner not in decisions:
                decisions[partner] = RootCauseDecision(
                    participants[partner], "candidate", ("conflict",), ("open_conflict_participant",),
                    scores.get(partner), tuple(partners.get(partner, ())),
                )
                pending.append(partner)
    complete = not incomplete
    abstained = complete and not any(d.decision == "admitted" for d in decisions.values())
    # Preserve canonical order for admitted memories and the encoder's
    # existing order for semantic proposals. No second scoring/ranking rule.
    ordered = [d for d in decisions.values() if d.decision == "admitted"]
    ordered.extend(decisions[mid] for mid, _ in semantic_scores
                   if mid in decisions and decisions[mid].decision == "candidate")
    included = {d.memory.memory_id for d in ordered}
    ordered.extend(d for mid, d in decisions.items() if mid not in included)
    return RootCauseRetrieval(
        decisions=tuple(ordered), complete=complete,
        incomplete_reasons=tuple(dict.fromkeys(incomplete)), abstained=abstained,
        abstention_reason="no_direct_match" if abstained else None,
    )
