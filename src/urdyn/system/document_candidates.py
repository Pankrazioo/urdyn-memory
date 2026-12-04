"""Request-local document projection. Admission is the existing Core policy.

No persistent authority/cache, new Evidence, text deduplication or global Brain
generation. Enumeration is capped AFTER canonical retrieval materialization;
that upstream cost is deliberately not advertised as bounded by shortlist size.
"""
from dataclasses import dataclass, replace
import hashlib
import re
import time

from urdyn._chunk import chunk_evidence, _weighted_overlap
from urdyn._documents import DocumentError, _reference
from urdyn._preflight import ordered_project_evidence, build_relevance_context, minimum_sufficient_project_evidence
from urdyn._relevance import tokens
from urdyn._lexicon import FUNCTION_WORDS, fold_word, stem
from urdyn._workspace import _semantic_outcome_guarded

# Path parts that say nothing about a document's topic.
_PATH_NOISE = frozenset({'fonti', 'docs', 'doc', 'md', 'txt', 'json', 'yaml', 'yml', 'rst'})
PER_SOURCE_LEXICAL = 8  # lexical shortlist slots one document can take (headers mode)
# Wide admission: Core admits a Source by a strict majority of the query's
# words, so a long question sharing one rare exact term ("Chaquopy", "UUIDv7")
# with a document never reaches it, and the semantic channel admits only 2
# Sources. The document context ranks passages itself afterwards, so it can
# afford a wider door: the best Sources by BM25 (FTS5, already indexed) and
# up to 8 by semantic similarity.
WIDE_BM25_SOURCES = 8
WIDE_SEMANTIC_SOURCES = 8


def path_terms(path):
    """Topic words of a Source path: project folder and file name."""
    return {t for t in tokens(re.sub(r'([a-z])([A-Z])', r'\1 \2', str(path))) if t not in _PATH_NOISE and not t.isdigit()}


def _stems(words):
    return {stem(w) for w in words if fold_word(w) not in FUNCTION_WORDS}


@dataclass(frozen=True)
class Passage:
    reference: object
    source_path: str
    text: str
    admission: tuple
    legacy_position: int | None
    legacy_sufficient: bool = False
    ranks: tuple = ()
    scores: tuple = ()
    origin: str = 'direct'

    @property
    def key(self):
        return (self.source_path, self.reference.evidence_id, self.reference.chunk_index)


@dataclass(frozen=True)
class CandidatePool:
    passages: tuple
    observations: tuple
    admissions: tuple
    missing_channels: tuple
    work_limit_reasons: tuple
    enumerated_count: int
    excluded_by_cap: int
    fts_bound_reached: bool
    timings: tuple

    @property
    def enumeration_complete(self):
        return not any(r in ('enumeration_limit','candidate_cap') for r in self.work_limit_reasons)


def fuse(passage, k0=60):
    # Fixed theoretical normalizer: adding a distractor does not rescale peers.
    return sum(1/(k0+rank) for _,rank in passage.ranks) / (2/(k0+1))


@_semantic_outcome_guarded
def collect_candidates(handle, task, *, limit=256, scan_limit=20000, headers=False, wide=False):
    # Reuse the SAME per-call semantic outcome boundary as Core.context:
    # discard partial semantic mixtures and rerun lexical-only on query failure.
    if not isinstance(task,str) or not task.strip() or len(task)>8192:
        raise DocumentError('invalid_argument','Nonempty task up to 8192 characters required')
    if type(limit) is not int or not 1<=limit<=256 or type(scan_limit) is not int or not 1<=scan_limit<=20000:
        raise DocumentError('invalid_argument','Invalid document work limits')
    started=time.perf_counter()
    material=handle._gather_experience(task)
    relevance=build_relevance_context(task,attempts=material.attempts,
        attempt_fts_candidates=material.attempt_fts_candidates,
        memory_fts_candidates=material.memory_fts_candidates,
        attempt_semantic_admitted=material.attempt_semantic_admitted,
        source_evidence_fts_candidates=material.source_fts_candidates)
    semantic_ids,semantic_scores=handle._context_evidence_semantic_admitted(
        task,current_source_evidence=material.current_source_evidence,
        **({'limit':WIDE_SEMANTIC_SOURCES} if wide else {}))
    current={evidence.evidence_id for _,evidence in material.current_source_evidence}
    bm25_ids=frozenset([eid for eid,_ in material.source_fts_candidates if eid in current][:WIDE_BM25_SOURCES]) if wide else frozenset()
    admissions=[]
    legacy=ordered_project_evidence(relevance.query_tokens,material.current_source_evidence,
        fts_admitted_ids=relevance.source_evidence_fts_admitted,
        semantic_admitted_ids=semantic_ids,semantic_scores=semantic_scores,
        _admissions=admissions)
    upstream=time.perf_counter()-started
    legacy_rank={(c.evidence.evidence_id,c.chunk.chunk_index):i for i,c in enumerate(legacy)}
    sufficient={(c.evidence.evidence_id,c.chunk.chunk_index) for c in
        minimum_sufficient_project_evidence(relevance.query_tokens,legacy)}
    passages=[];observations=[];trace=[];reasons=[]
    # headers: a passage is scored with its Source path words (project folder,
    # file name) and with light stems, as a reader sees a page with its title.
    query_stems=frozenset(_stems(tokens(task))) if headers else None
    for source,evidence,admission in admissions:
        channels=tuple(c for c in ('lexical','fts','semantic') if getattr(admission,c))
        if evidence.evidence_id in bm25_ids:channels+=('bm25',)
        trace.append((source.source_id,evidence.evidence_id,channels))
        if not channels:continue
        observation=source.latest_observation
        if hashlib.sha256(evidence.content.encode()).hexdigest()!=observation.digest:
            raise DocumentError('invalid_reference','Observation digest mismatch')
        observations.append(_reference(handle.urdyn_id,source,observation))
        for chunk in chunk_evidence(evidence):
            if len(passages)>=scan_limit:
                if 'enumeration_limit' not in reasons:reasons.append('enumeration_limit')
                break
            if headers:
                score=_weighted_overlap(query_stems,_stems(tokens(chunk.text)|path_terms(source.path)))
            else:
                score=_weighted_overlap(relevance.query_tokens,tokens(chunk.text))
            scores=[('lexical',float(score))]
            cid=f'{evidence.evidence_id}#{chunk.chunk_index}'
            if admission.semantic and cid in semantic_scores:
                scores.append(('semantic',float(semantic_scores[cid])))
            pos=legacy_rank.get((evidence.evidence_id,chunk.chunk_index))
            passages.append(Passage(_reference(handle.urdyn_id,source,observation,chunk),
                source.path,chunk.text,channels,pos,
                legacy_sufficient=(evidence.evidence_id,chunk.chunk_index) in sufficient,scores=tuple(scores),
                origin='direct' if pos is not None else 'structural_rescue'))
    lexical=sorted((p for p in passages if dict(p.scores)['lexical']>0),
        key=lambda p:(-dict(p.scores)['lexical'],p.key))
    semantic=sorted((p for p in passages if 'semantic' in dict(p.scores)),
        key=lambda p:(-dict(p.scores)['semantic'],p.key))
    ranks={p.reference:[] for p in passages}
    for channel,rows in [('lexical',lexical),('semantic',semantic)]:
        for i,p in enumerate(rows,1):ranks[p.reference].append((channel,i))
    passages=[replace(p,ranks=tuple(ranks[p.reference])) for p in passages]
    by_ref={p.reference:p for p in passages}
    fused=sorted(passages,key=lambda p:(-fuse(p),p.key))
    by_location={(p.reference.evidence_id,p.reference.chunk_index):p for p in passages}
    structural=[]
    for seed in fused[:8]:
        for delta in (-1,1):
            p=by_location.get((seed.reference.evidence_id,seed.reference.chunk_index+delta))
            if p is not None and p not in structural:structural.append(p)
    shortlist={}
    # Quotas union by canonical reference only; unused space is reusable.
    if headers:
        # One long document must not take the whole lexical quota.
        taken={};capped=[]
        for p in lexical:
            if taken.get(p.reference.evidence_id,0)<PER_SOURCE_LEXICAL:
                taken[p.reference.evidence_id]=taken.get(p.reference.evidence_id,0)+1;capped.append(p)
        lexical=capped
    for channel in (lexical[:64],semantic[:64],structural[:64],fused):
        for row in channel:
            if len(shortlist)>=limit:break
            shortlist[row.reference]=by_ref[row.reference]
    excluded=len(passages)-len(shortlist)
    if excluded:reasons.append('candidate_cap')
    # Available-but-abstaining differs from unavailable, even with zero hits.
    missing=() if material.retrieval.is_usable() else ('semantic',)
    if material.retrieval.status=='stale':reasons.append('semantic_index_partial')
    return CandidatePool(tuple(sorted(shortlist.values(),key=lambda p:p.key)),
        tuple(observations),tuple(trace),missing,tuple(reasons),len(passages),excluded,
        len(material.source_fts_candidates)>=200,
        (('upstream_s',upstream),('enumeration_s',time.perf_counter()-started-upstream)))


def validate_pool(handle,pool):
    """Fresh canonical reads for each observed Source, not a stale read cache.

    Validate all admitted observations, including omitted ones. File edits alone
    do not change canonical observations; recorded Source mutations fail closed.
    This is point-in-time validation, not exclusion of concurrent external writers.
    """
    for reference in pool.observations:
        handle.read_document_source(reference,offset=0,limit=1)
