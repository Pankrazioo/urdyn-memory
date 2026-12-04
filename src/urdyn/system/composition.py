"""Experimental extractive document composition, not factual admission.

Current Source admission stays in Engine. The bounded graph links residual
passage vocabulary; near-copy edges do not count as independent support.
English lexical anchoring is a heuristic, never entailment or authentication.
"""
import dataclasses
import math
import re
from types import SimpleNamespace
from urdyn._context import compile_context
from urdyn._relevance import tokens


def select_passages(query, candidates):
    """Frozen cohesion selector. O(n²) comparisons, bounded by caller to256."""
    if len(candidates)>256:
        raise ValueError('document candidate bound exceeded; narrow the request')
    q=tokens(query)
    # Anchor evidence comes from the source, never query capitalization.
    named={x.casefold() for c in candidates for x in re.findall(r'\b[A-Z][A-Za-z0-9]+\b',c.chunk.text)}
    anchors=q & named
    full=[tokens(c.chunk.text) for c in candidates]
    residual=[t-q for t in full]
    scores=[]
    for i,c in enumerate(candidates):
        text=c.chunk.text
        words=max(1,len(re.findall(r'[a-z0-9]+',text.casefold())))
        heading=all(line.lstrip().startswith('#') for line in text.splitlines() if line.strip())
        cosine=max(0,c.semantic_score or 0) if c.admission.semantic else 0
        density=0 if heading else (len(q&full[i])+2*cosine)/math.sqrt(words)
        if anchors and not anchors&full[i]:
            scores.append(0.0)
            continue
        a=residual[i]
        first=second=0.0
        for j,b in enumerate(residual):
            if i==j or anchors and not anchors&full[j]:
                continue
            shared=len(a&b)
            if shared/max(1,len(a|b))>=.8:
                continue
            value=shared/math.sqrt(max(1,len(a)*len(b)))
            if value>first:second,first=first,value
            elif value>second:second=value
        scores.append((first+second+.1*density)/math.sqrt(words))
    order=sorted(range(len(candidates)),key=lambda i:(-scores[i],i))
    floor=max(scores,default=0)*.65
    return tuple(candidates[i] for i in order if scores[i]>0 and scores[i]>=floor)


def document_context(handle,task,budget=4000):
    """Documents only; no implicit replacement of canonical constraints/context.

    Snapshot semantics: currentness verified during reads, no exclusion of
    concurrent writers after capture. No completeness or answer-truth claim.
    Budget counts rendered characters, excluding fixed Engine envelope.
    """
    if type(budget) is not int or not 1<=budget<=16000:
        raise ValueError('document budget must be 1..16000 characters')
    capture=handle.inspect_documents(task,brain_id=handle.urdyn_id,budget=budget)
    if len(capture.candidates)>256:
        raise ValueError('document candidate bound exceeded; narrow the request')
    # Immutable Evidence and deterministic chunks shared for this operation.
    # Ranking uses the captured snapshot; only emitted references need fresh
    # currentness validation. No operation-wide Source/currentness cache.
    from urdyn._chunk import chunk_evidence
    from urdyn._documents import DocumentError
    evidence_cache={};chunk_cache={};candidates=[]
    for candidate in capture.candidates:
        ref=candidate.reference
        if ref.evidence_id not in evidence_cache:
            evidence=handle.get_evidence(ref.evidence_id)
            evidence_cache[ref.evidence_id]=evidence
            chunk_cache[ref.evidence_id]=chunk_evidence(evidence)
        evidence=evidence_cache[ref.evidence_id]
        chunks=chunk_cache[ref.evidence_id]
        if ref.chunk_index is None or ref.chunk_index>=len(chunks):
            raise DocumentError('invalid_reference','Captured chunk identity is invalid')
        chunk=chunks[ref.chunk_index]
        if (chunk.chunk_count,chunk.start,chunk.end)!=(ref.chunk_count,ref.start,ref.end):
            raise DocumentError('invalid_reference','Captured interval differs from canonical chunk')
        candidates.append(SimpleNamespace(evidence=evidence,source_path=candidate.trace.source_path,
            source_id=ref.source_id,reference=ref,
            semantic_score=candidate.trace.semantic_score,
            admission=SimpleNamespace(semantic='semantic' in candidate.trace.channels),chunk=chunk))
    eligible=select_passages(task,candidates)
    compiled=compile_context(task=task,budget=budget,invariants=(),invariants_excluded=0,
        pending=(),lessons=(),decisions=(),root_causes=(),known_failures=(),
        recommended_validation_candidates=(),open_conflicts=[],retrieval=capture.context.retrieval,
        project_evidence=tuple((c.evidence,c.source_path,c.chunk) for c in eligible))
    by_key={(c.evidence.evidence_id,c.reference.chunk_index):c for c in eligible}
    sections=[];references=[]
    for section in compiled.sections:
        items=[]
        for item in section.items:
            c=by_key[(item.entity_id,item.chunk_index if item.chunk_index is not None else 0)];ref=c.reference
            read=handle.read_document(ref)
            if read.text!=item.content or read.source_path!=c.source_path:
                raise DocumentError('invalid_reference','Selected canonical passage changed')
            items.append(dataclasses.replace(item,source_id=ref.source_id,chunk_id=ref.chunk_id,
                start=ref.start,end=ref.end,semantic_score=c.semantic_score))
            references.append(ref.to_dict())
        sections.append(dataclasses.replace(section,items=tuple(items)))
    compiled=dataclasses.replace(compiled,sections=tuple(sections))
    return {'policy':'residual-cohesion-v1','document_only':True,'brain_id':handle.urdyn_id,
        'context':dataclasses.asdict(compiled),'render':compiled.render(),'references':references,
        'candidate_count':len(candidates),'eligible_count':len(eligible),
        'status':'selected' if references else 'budget_exhausted' if eligible else 'no_eligible_passages',
        'informational_completeness':'not_assessed','factual_admission':False}
