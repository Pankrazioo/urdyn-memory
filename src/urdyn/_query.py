"""General Memory projection using the existing direct-match and query policies."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from datetime import datetime
import json
from functools import wraps
from ._memory import Memory, VALID_KINDS
from ._evidence import Evidence
from ._source import SourceObservation
from ._conflict import Conflict
from ._semantic_store import SemanticState
from ._root_cause_retrieval import root_cause_retrieval
from ._lesson_retrieval import lesson_retrieval, LessonSkillMatch
from ._relevance import tokens, is_relevant
from ._retrieval import fts_admitted_ids, _FTS_CANDIDATE_LIMIT
from ._errors import UrdynStorageError


@dataclass(frozen=True, slots=True)
class MemoryReference:
    brain_id: str
    memory_id: str
    revision_id: str


@dataclass(frozen=True, slots=True)
class QueryProvenance:
    evidence: Evidence
    source_id: str | None = None
    source_path: str | None = None
    observation: SourceObservation | None = None
    observation_is_current: bool | None = None


@dataclass(frozen=True, slots=True)
class QueryConflict:
    brain_id: str
    conflict: Conflict
    participants: tuple[Memory, Memory]
    is_open: bool


@dataclass(frozen=True, slots=True)
class QueryChannel:
    name: str
    status: str
    eligible: int
    examined: int
    truncated: bool = False
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class QueryHit:
    reference: MemoryReference
    memory: Memory
    is_current: bool
    superseded_by: tuple[MemoryReference, ...]
    provenance: tuple[QueryProvenance, ...]
    conflicts: tuple[QueryConflict, ...]
    decision: str
    channels: tuple[str, ...]
    reasons: tuple[str, ...]
    policy_version: str
    semantic_score: float | None = None
    skill_matches: tuple[LessonSkillMatch, ...] = ()
    authorizes_execution: bool = False


@dataclass(frozen=True, slots=True)
class QueryResult:
    brain_id: str
    text: str
    kinds: tuple[str, ...]
    include_history: bool
    limit: int
    hits: tuple[QueryHit, ...]
    channels: tuple[QueryChannel, ...]
    retrieval: SemanticState
    eligible_count: int
    admission_eligible_count: int
    admitted_count: int
    candidate_count: int
    search_complete: bool
    incomplete_reasons: tuple[str, ...]
    abstained: bool
    results_truncated: bool
    truncated_channels: tuple[str, ...]
    query_text_truncated: bool = False
    informational_completeness: str = 'not_assessed'

    def to_dict(self) -> dict:
        """JSON-compatible canonical data; independent of LLM rendering."""
        def encode(value):
            if isinstance(value, datetime):
                return value.isoformat()
            raise TypeError(f'Unsupported query value: {type(value).__name__}')
        return json.loads(json.dumps(asdict(self), default=encode, allow_nan=False))


def validate_query(text, kinds, limit, include_history):
    if not isinstance(text, str) or not text.strip():
        raise ValueError('Query text must be a nonempty string')
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Query limit must be an integer between 1 and 1000')
    if type(include_history) is not bool:
        raise ValueError('include_history must be a bool')
    if kinds is None:
        return tuple(sorted(VALID_KINDS))
    if not isinstance(kinds, (tuple, list)) or not kinds:
        raise ValueError('kinds must be a nonempty list or tuple of supported kinds')
    if any(not isinstance(k, str) or k not in VALID_KINDS for k in kinds):
        raise ValueError('Unsupported Memory kind')
    return tuple(sorted(set(kinds)))


def validated_query(method):
    """Reject invalid public inputs before lifecycle or encoder planning."""
    @wraps(method)
    def call(self, text, *, kinds=None, limit=20, include_history=False):
        validate_query(text, kinds, limit, include_history)
        return method(self, text, kinds=kinds, limit=limit, include_history=include_history)
    return call


def compose_query(*, brain_id, text, kinds, limit, include_history, memories,
                  current_ids, fts_candidates, semantic_scores, semantic_incomplete,
                  retrieval, search_index, conflicts, skills, sources, evidence_lookup):
    """Project one canonical snapshot; no SQL, inference or new ranking here."""
    by_id = {m.memory_id: m for m in memories}
    eligible = [m for m in memories if m.kind in kinds and (include_history or m.memory_id in current_ids)]
    ids = {m.memory_id for m in eligible}
    # Eligibility precedes the defensive FTS scan bound and every policy.
    fts = [(mid, content) for mid, content in fts_candidates if mid in ids]
    query_tokens = frozenset(tokens(text))
    admitted_fts = fts_admitted_ids(query_tokens, fts)
    scores = [(mid, score) for mid, score in semantic_scores if mid in ids]
    score_by_id = dict(scores)
    current = [m for m in eligible if m.memory_id in current_ids]
    policy_eligible = [m for m in current if m.kind != 'lesson' or m.epistemic_state == 'verified']
    open_conflicts = [c for c in conflicts if all(mid in current_ids for mid in c.memory_ids)]
    observations = dict(query_tokens=query_tokens, fts_candidates=fts, fts_admitted=admitted_fts,
                        semantic_proposals=frozenset(), relevant_evidence=frozenset(),
                        semantic_incomplete=semantic_incomplete, retrieval=retrieval,
                        search_index=search_index, conflicts=open_conflicts, participants=by_id)
    decisions = {}
    policies = {}
    for kind_group, version in [('root_cause', 'root-cause-query-v1'), ('lesson', 'lesson-query-v2'),
                                ('other', 'direct-memory-query-v1')]:
        pool = [m for m in policy_eligible if (m.kind == kind_group if kind_group != 'other'
                                              else m.kind not in {'root_cause', 'lesson'})]
        pool_ids = {m.memory_id for m in pool}
        args = dict(observations, roots=pool, semantic_scores=[(mid,s) for mid,s in scores if mid in pool_ids])
        view = lesson_retrieval(skills=skills, **args) if kind_group == 'lesson' else root_cause_retrieval(**args)
        for d in view.decisions:
            # Conflict metadata is retained independently; it cannot bypass
            # this query's record/kind eligibility or steal another pool.
            if d.memory.memory_id in pool_ids:
                decisions[d.memory.memory_id] = d
                policies[d.memory.memory_id] = version
    eligible_for_admission = {m.memory_id for m in policy_eligible}
    fts_seen = {mid for mid,_ in fts[:_FTS_CANDIDATE_LIMIT]}
    from ._root_cause_retrieval import RootCauseDecision
    for memory in eligible:
        mid = memory.memory_id
        if mid in eligible_for_admission:
            continue
        channels, reasons = [], []
        if is_relevant(query_tokens, memory.content):
            channels.append('lexical'); reasons.append('direct_lexical_match')
        if mid in fts_seen:
            channels.append('fts')
        if mid in admitted_fts:
            reasons.append('direct_fts_match')
        if mid in score_by_id:
            channels.append('semantic'); reasons.append('similarity_is_not_corroboration')
        if not channels:
            continue
        reasons.append('superseded_history_not_admitted' if mid not in current_ids else 'lesson_not_verified')
        decisions[mid] = RootCauseDecision(memory,'candidate',tuple(channels),tuple(reasons),score_by_id.get(mid))
        policies[mid] = ('lesson-query-v2' if memory.kind == 'lesson' else
                         'root-cause-query-v1' if memory.kind == 'root_cause' else 'direct-memory-query-v1')
    # Exactly the existing composition: canonical admitted order, then existing
    # semantic order for candidates, then remaining canonical proposals.
    ordered = [m.memory_id for m in eligible if m.memory_id in decisions and decisions[m.memory_id].decision == 'admitted']
    ordered.extend(mid for mid,_ in scores if mid in decisions and decisions[mid].decision == 'candidate' and mid not in ordered)
    ordered.extend(m.memory_id for m in eligible if m.memory_id in decisions and m.memory_id not in ordered)
    incomplete = []
    if search_index != 'unchecked': incomplete.append('fts_unavailable')
    if len(fts) > _FTS_CANDIDATE_LIMIT: incomplete.append('fts_shortlist_truncated')
    if retrieval.status != 'ready': incomplete.append('semantic_unavailable')
    if semantic_incomplete: incomplete.append(semantic_incomplete)
    incomplete = tuple(dict.fromkeys(incomplete))
    admitted_count = sum(d.decision == 'admitted' for d in decisions.values())
    observation_by_evidence = {obs.evidence_id:(source,obs) for source in sources for obs in source.observations}
    def reference(mid): return MemoryReference(brain_id,mid,mid)
    hits = []
    for mid in ordered[:limit]:
        d=decisions[mid];memory=d.memory;provenance=[]
        for eid in dict.fromkeys((*memory.evidence_ids,*memory.supporting_evidence_ids)):
            evidence=evidence_lookup(eid)
            if evidence is None: raise UrdynStorageError(f'Missing canonical Evidence {eid!r}')
            linked=observation_by_evidence.get(eid)
            provenance.append(QueryProvenance(evidence) if linked is None else
                              QueryProvenance(evidence,linked[0].source_id,linked[0].path,linked[1],
                                              linked[0].latest_observation.evidence_id==eid))
        related=[]
        for conflict in conflicts:
            if mid in conflict.memory_ids:
                try: participants=tuple(by_id[p] for p in conflict.memory_ids)
                except KeyError as error: raise UrdynStorageError('Conflict references missing canonical Memory') from error
                related.append(QueryConflict(brain_id,conflict,participants,all(p in current_ids for p in conflict.memory_ids)))
        hits.append(QueryHit(reference(mid),memory,mid in current_ids,
                            tuple(reference(m.memory_id) for m in memories if m.supersedes==mid),
                            tuple(provenance),tuple(related),d.decision,d.channels,d.reasons,policies[mid],
                            d.semantic_score,getattr(d,'skill_matches',())))
    channels=(QueryChannel('lexical','ready',len(eligible),len(eligible)),
              QueryChannel('fts',search_index or 'missing',len(eligible),min(len(fts),_FTS_CANDIDATE_LIMIT),len(fts)>_FTS_CANDIDATE_LIMIT),
              QueryChannel('semantic',retrieval.status,len(eligible),len(scores),semantic_incomplete=='semantic_results_limited',semantic_incomplete))
    return QueryResult(brain_id,text,kinds,include_history,limit,tuple(hits),channels,retrieval,
                       len(eligible),len(policy_eligible),admitted_count,len(decisions)-admitted_count,
                       not incomplete,incomplete,not incomplete and admitted_count==0,len(ordered)>limit,
                       tuple(c.name for c in channels if c.truncated))
