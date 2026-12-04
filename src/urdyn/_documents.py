"""Versioned, observational document consultation; no retrieval or selection policy."""
from dataclasses import dataclass, asdict, fields
from datetime import datetime
import hashlib
import json
import math
import re
import uuid

from ._errors import UrdynError
from ._chunk import chunk_evidence, DEFAULT_CHUNK_MAX_CHARS
from ._context import CompiledContext, ContextItem, ContextSection
from ._preflight import ProjectEvidenceTrace
from ._semantic_store import SemanticState
from ._source import SourceObservation

DOCUMENT_CONTRACT_VERSION = 'document-consultation-v1'
MAX_DOCUMENT_PAGE = 200
MAX_DOCUMENT_SOURCE_CHARS = 16384
MAX_DOCUMENT_BUDGET = 1_000_000
_ID = re.compile(r'[0-9a-f]{32}')

class DocumentError(UrdynError):
    """Stable machine-readable consultation failure code."""
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code

def _int(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise DocumentError('invalid_argument', f'{name} must be an integer in [{low}, {high}]')

def _json(value):
    return json.loads(json.dumps(value, default=lambda x: x.isoformat() if isinstance(x, datetime) else asdict(x), allow_nan=False))

@dataclass(frozen=True, slots=True)
class DocumentReference:
    brain_id: str
    source_id: str
    evidence_id: str
    observation_id: str
    observation_digest: str
    chunk_id: str | None = None
    chunk_index: int | None = None
    chunk_count: int | None = None
    start: int | None = None
    end: int | None = None
    chunking_version: str = 'paragraph-chunks-v1'

    def __post_init__(self):
        if not isinstance(self.brain_id, str) or not self.brain_id or len(self.brain_id)>128:
            raise DocumentError('invalid_reference', 'Explicit Brain identity required')
        if any(not isinstance(v,str) or not _ID.fullmatch(v) for v in (self.source_id,self.evidence_id,self.observation_id)):
            raise DocumentError('invalid_reference', 'Malformed Source, Evidence or observation identity')
        if self.observation_id != self.evidence_id:
            raise DocumentError('invalid_reference', 'Observation identity must be its canonical Evidence ID')
        if not isinstance(self.observation_digest,str) or not re.fullmatch('[0-9a-f]{64}',self.observation_digest):
            raise DocumentError('invalid_reference', 'Observation digest required')
        if self.chunking_version != 'paragraph-chunks-v1':
            raise DocumentError('invalid_reference', 'Unsupported chunking contract')
        fields=(self.chunk_id,self.chunk_index,self.chunk_count,self.start,self.end)
        if all(v is None for v in fields):return
        if any(v is None for v in fields):
            raise DocumentError('invalid_reference', 'Chunk identity and intervals must be supplied together')
        for value in (self.chunk_index,self.chunk_count,self.start,self.end):
            if isinstance(value,bool) or not isinstance(value,int):raise DocumentError('invalid_reference','Chunk fields must be integers')
        if not (0<=self.chunk_index<self.chunk_count and 0<=self.start<self.end) or self.chunk_id!=f'{self.evidence_id}#{self.chunk_index}':
            raise DocumentError('invalid_reference','Invalid chunk identity or interval')

    def to_dict(self):return asdict(self)

    @classmethod
    def from_dict(cls, value):
        try:return cls(**value)
        except (TypeError,KeyError) as exc:raise DocumentError('invalid_reference','Malformed document reference') from exc

@dataclass(frozen=True, slots=True)
class DocumentCandidate:
    reference: DocumentReference
    observation: SourceObservation
    trace: ProjectEvidenceTrace
    observation_is_current_at_capture: bool = True
    admitted: bool = True

    def __post_init__(self):
        t=self.trace
        if self.admitted is not True or self.observation_is_current_at_capture is not True or type(t.selected) is not bool or type(t.sufficient) is not bool:
            raise DocumentError('invalid_snapshot','Invalid admitted passage state')
        if t.reason not in ('selected','query_token_coverage','duplicate_text','budget'):
            raise DocumentError('invalid_snapshot','Unknown observed omission reason')
        if t.semantic_score is not None and (type(t.semantic_score) not in (int,float) or not math.isfinite(t.semantic_score)):
            raise DocumentError('invalid_snapshot','Invalid observed score')

@dataclass(frozen=True, slots=True)
class DocumentRetrievalHit:
    channel: str
    channel_position: int
    entity_id: str
    reference: DocumentReference | None
    score: float | None
    source_admitted: bool
    admitted_via_channel: bool
    observation_is_current_at_capture: bool | None
    passage_considered: bool | None = None
    passage_selected: bool | None = None

    def __post_init__(self):
        if self.channel not in ('fts','semantic') or type(self.channel_position) is not int or self.channel_position<0:
            raise DocumentError('invalid_snapshot','Invalid channel position')
        if type(self.source_admitted) is not bool or type(self.admitted_via_channel) is not bool:
            raise DocumentError('invalid_snapshot','Invalid channel admission flag')
        if self.observation_is_current_at_capture is not None and type(self.observation_is_current_at_capture) is not bool:
            raise DocumentError('invalid_snapshot','Invalid observation currency')
        if any(v is not None and type(v) is not bool for v in (self.passage_considered,self.passage_selected)):
            raise DocumentError('invalid_snapshot','Invalid passage stage')
        if self.score is not None and (type(self.score) not in (int,float) or not math.isfinite(self.score)):
            raise DocumentError('invalid_snapshot','Invalid channel score')

@dataclass(frozen=True, slots=True)
class DocumentRead:
    reference: DocumentReference
    source_path: str
    observation: SourceObservation
    evidence_recorded_at: datetime
    observation_is_current: bool
    current_observation_id: str
    text: str
    start: int
    end: int
    total_characters: int
    next_offset: int | None = None
    contract_version: str = DOCUMENT_CONTRACT_VERSION

    def to_dict(self):return _json(self)

@dataclass(frozen=True, slots=True)
class DocumentInspection:
    """Immutable transient capture of ONE context operation; not a new search."""
    brain_id: str
    snapshot_id: str
    context: CompiledContext
    candidates: tuple[DocumentCandidate, ...]
    retrieval_hits: tuple[DocumentRetrievalHit, ...]
    fts_bound_reached: bool
    contract_version: str = DOCUMENT_CONTRACT_VERSION
    informational_completeness: str = 'not_assessed'
    retrieval_exhaustiveness: str = 'not_assessed'

    def __post_init__(self):
        if self.contract_version!=DOCUMENT_CONTRACT_VERSION or not isinstance(self.brain_id,str) or not self.brain_id:
            raise DocumentError('invalid_snapshot','Invalid document snapshot identity or version')
        if not isinstance(self.snapshot_id,str) or not _ID.fullmatch(self.snapshot_id) or not isinstance(self.fts_bound_reached,bool):
            raise DocumentError('invalid_snapshot','Invalid snapshot metadata')
        if self.informational_completeness!='not_assessed' or self.retrieval_exhaustiveness!='not_assessed':
            raise DocumentError('invalid_snapshot','Snapshot must not assert informational completeness')
        if self.context.project_evidence_informational_completeness!='not_assessed':
            raise DocumentError('invalid_snapshot','Context must not assert informational completeness')
        if tuple(c.trace for c in self.candidates)!=self.context.project_evidence:
            raise DocumentError('invalid_snapshot','Candidate trace does not match captured context')
        for position,c in enumerate(self.candidates):
            r,t,o=c.reference,c.trace,c.observation
            if (r.brain_id,r.source_id,r.evidence_id,r.start,r.end,r.chunk_id)!=(self.brain_id,t.source_id,t.evidence_id,t.start,t.end,t.chunk_id) or o.evidence_id!=r.evidence_id or o.source_id!=r.source_id or o.digest!=r.observation_digest or t.position!=position:
                raise DocumentError('invalid_snapshot','Inconsistent candidate provenance or order')
        if any(h.reference and h.reference.brain_id!=self.brain_id for h in self.retrieval_hits):
            raise DocumentError('invalid_snapshot','Channel reference belongs to a different Brain')

    def page(self, *, collection='candidates', offset=0, limit=100):
        if collection not in ('candidates','retrieval_hits'):
            raise DocumentError('invalid_argument','Unknown document collection')
        _int(offset,'offset',0,2**63-1);_int(limit,'limit',1,MAX_DOCUMENT_PAGE)
        rows=getattr(self,collection);end=min(offset+limit,len(rows))
        context = {f.name:getattr(self.context,f.name) for f in fields(self.context) if f.name!='project_evidence'}
        return _json({'contract_version':self.contract_version,'brain_id':self.brain_id,'snapshot_id':self.snapshot_id,
          'collection':collection,'offset':offset,'limit':limit,'total':len(rows),'rows':rows[offset:end],
          'next_offset':end if end<len(rows) else None,'page_truncated':offset>0 or end<len(rows),
          'counts':{'admitted_passages':len(self.candidates),'selected_passages':sum(c.trace.selected for c in self.candidates),
                    'excluded_passages':sum(not c.trace.selected for c in self.candidates),'observed_channel_hits':len(self.retrieval_hits)},
          'context':context,'context_trace_location':'candidates collection',
          'informational_completeness':self.informational_completeness,
          'retrieval_exhaustiveness':self.retrieval_exhaustiveness,'search_complete':None,
          'capture_scope':'all admitted passage traces and retained raw FTS/semantic channel hits of this operation',
          'limits':{'max_page_rows':MAX_DOCUMENT_PAGE,'fts_evaluation_bound':200,'fts_bound_reached':self.fts_bound_reached,
                    'fts_truncation':'possible_at_bound' if self.fts_bound_reached else 'not_asserted',
                    'text_in_rows':False,'pagination_reexecutes_search':False}})

    def to_dict(self):return _json(self)

    @classmethod
    def from_dict(cls,value):
        """Load a caller-saved capture as data, not an authenticated attestation.

        Canonical reads ALWAYS validate its references independently.
        """
        if type(value) is not dict or 'contract_version' not in value:
            raise DocumentError('invalid_snapshot','Explicit contract_version required')
        from ._document_serialization import validate_snapshot
        validate_snapshot(value, cls)
        try:
            if value['contract_version']!=DOCUMENT_CONTRACT_VERSION:raise ValueError('version')
            if value.get('informational_completeness','not_assessed')!='not_assessed' or value.get('retrieval_exhaustiveness','not_assessed')!='not_assessed':raise ValueError('completeness')
            def observation(d):return SourceObservation(**{**d,'observed_at':datetime.fromisoformat(d['observed_at'])})
            def trace(d):return ProjectEvidenceTrace(**{**d,'channels':tuple(d['channels'])})
            ctx=value['context']
            context=CompiledContext(**{**ctx,'sections':tuple(ContextSection(s['heading'],tuple(ContextItem(**i) for i in s['items'])) for s in ctx['sections']),
                'project_evidence':tuple(trace(t) for t in ctx.get('project_evidence',())),
                'retrieval':SemanticState(**ctx['retrieval']) if ctx['retrieval'] else None})
            candidates=tuple(DocumentCandidate(DocumentReference.from_dict(c['reference']),observation(c['observation']),trace(c['trace']),
                     c.get('observation_is_current_at_capture',True),c.get('admitted',True)) for c in value['candidates'])
            hits=tuple(DocumentRetrievalHit(**{**h,'reference':DocumentReference.from_dict(h['reference']) if h['reference'] else None}) for h in value['retrieval_hits'])
            result=cls(**{**value,'context':context,'candidates':candidates,'retrieval_hits':hits})
            if any(c.reference.brain_id!=result.brain_id for c in candidates) or any(h.reference and h.reference.brain_id!=result.brain_id for h in hits):raise ValueError('Brain')
            return result
        except (ValueError, DocumentError) as exc:
            raise DocumentError('invalid_snapshot','Malformed document snapshot') from exc

def _reference(brain_id,source,observation,chunk=None):
    return DocumentReference(brain_id,source.source_id,observation.evidence_id,observation.evidence_id,observation.digest,
        **({'chunk_id':f'{observation.evidence_id}#{chunk.chunk_index}','chunk_index':chunk.chunk_index,'chunk_count':chunk.chunk_count,
            'start':chunk.start,'end':chunk.end} if chunk is not None else {}))

def capture_documents(brain_id, context, admissions, fts_candidates, semantic_scores):
    """Read only signals retained by the SAME context call, without re-ranking."""
    observations={};chunks={};admitted={}
    for source,evidence,admission in admissions:
        admitted[evidence.evidence_id]=admission
        for observation in source.observations:observations[observation.evidence_id]=(source,observation,evidence)
        for chunk in chunk_evidence(evidence):chunks[f'{evidence.evidence_id}#{chunk.chunk_index}']=(source,source.latest_observation,chunk)
    rows=[]
    for t in context.project_evidence:
        source,observation,chunk=chunks[t.chunk_id]
        if (chunk.start,chunk.end)!=(t.start,t.end):raise DocumentError('invalid_reference','Captured interval mismatch')
        rows.append(DocumentCandidate(_reference(brain_id,source,observation,chunk),observation,t))
    hits=[]
    trace_by_chunk={t.chunk_id:t for t in context.project_evidence}
    for position,(eid,_text) in enumerate(fts_candidates):
        found=observations.get(eid);a=admitted.get(eid)
        source,observation,_=found if found else (None,None,None)
        hits.append(DocumentRetrievalHit('fts',position,eid,_reference(brain_id,source,observation) if found else None,None,
          bool(a and a.admitted),bool(a and a.fts),source.latest_observation.evidence_id==eid if found else None))
    for position,(cid,score) in enumerate(semantic_scores.items()):
        found=chunks.get(cid)
        source,observation,chunk=found if found else (None,None,None)
        a=admitted.get(observation.evidence_id) if found else None
        hits.append(DocumentRetrievalHit('semantic',position,cid,_reference(brain_id,source,observation,chunk) if found else None,
          score,bool(a and a.admitted),bool(a and a.semantic),True if found else None,
          cid in trace_by_chunk,trace_by_chunk[cid].selected if cid in trace_by_chunk else False))
    return DocumentInspection(brain_id,uuid.uuid4().hex,context,tuple(rows),tuple(hits),len(fts_candidates)>=200)

def resolve_document(brain_id,store,reference,*,allow_history=False,source_offset=None,source_limit=None):
    if not isinstance(reference,DocumentReference):raise DocumentError('invalid_reference','Expected DocumentReference')
    if reference.brain_id!=brain_id:raise DocumentError('wrong_brain','Reference belongs to a different Brain')
    if not isinstance(allow_history,bool):raise DocumentError('invalid_argument','allow_history must be boolean')
    # One read snapshot for Source history, Evidence and current-observation flag.
    # No canonical writes, migrations or index work.
    store._connection.execute('BEGIN')
    try:
        return _resolve_document(brain_id,store,reference,allow_history=allow_history,
                                 source_offset=source_offset,source_limit=source_limit)
    finally:
        store._connection.rollback()

def _resolve_document(brain_id,store,reference,*,allow_history,source_offset,source_limit):
    source=next((s for s in store.list_sources() if s.source_id==reference.source_id),None)
    if source is None:raise DocumentError('not_found','Source does not exist in this Brain')
    observation=next((o for o in source.observations if o.evidence_id==reference.evidence_id),None)
    if observation is None:raise DocumentError('not_found','Evidence is not an observation of this Source')
    evidence=store.get_evidence(reference.evidence_id)
    if evidence is None:raise DocumentError('not_found','Canonical Evidence not found')
    if evidence.kind!='document_observation' or observation.digest!=reference.observation_digest or hashlib.sha256(evidence.content.encode('utf-8')).hexdigest()!=observation.digest:
        raise DocumentError('invalid_reference','Canonical observation or digest mismatch')
    current=source.latest_observation.evidence_id==reference.evidence_id
    if not current and not allow_history:raise DocumentError('not_current','Observation is historical; allow_history=True required')
    if reference.chunk_id is not None:
        chunks=chunk_evidence(evidence,max_chars=DEFAULT_CHUNK_MAX_CHARS)
        if reference.chunk_index>=len(chunks):raise DocumentError('invalid_reference','Chunk index out of range')
        c=chunks[reference.chunk_index]
        if (c.chunk_count,c.start,c.end)!=(reference.chunk_count,reference.start,reference.end):
            raise DocumentError('invalid_reference','Chunk interval does not match canonical observation')
        start,end=c.start,c.end
    else:start,end=0,len(evidence.content)
    next_offset=None
    if source_offset is not None:
        _int(source_offset,'offset',0,len(evidence.content));_int(source_limit,'limit',1,MAX_DOCUMENT_SOURCE_CHARS)
        start=source_offset;end=min(start+source_limit,len(evidence.content))
        next_offset=end if end<len(evidence.content) else None
    elif end-start>MAX_DOCUMENT_SOURCE_CHARS:
        raise DocumentError('response_too_large','Use read_document_source to page the canonical observation')
    return DocumentRead(reference,source.path,observation,evidence.recorded_at,current,source.latest_observation.evidence_id,
                        evidence.content[start:end],start,end,len(evidence.content),next_offset)
