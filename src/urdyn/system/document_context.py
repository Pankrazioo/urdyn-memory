"""Versioned document-only endpoint. Legacy contracts/defaults stay intact."""
import hashlib
import time
from dataclasses import replace
from urdyn._chunk import chunk_evidence
from .passage_policy import CONTRACT, HEADER_POLICIES, WIDE_POLICIES, encode
from urdyn._documents import DocumentError


def resolve_selected(handle,pool,selected):
    """Resolve chunks once per immutable observation, with fresh currency checks.

    Same canonical chunker/reference contract as read_document. No cache crosses
    a request. Fresh Source reads at the END catch recorded supersession while
    resolving. No persistent index, lock against hostile writers or new authority.
    """
    observations={(r.source_id,r.evidence_id):r for r in pool.observations}
    chunks={}
    for p in selected:
        ref=p.reference;root=observations.get((ref.source_id,ref.evidence_id))
        if root is None or ref.brain_id!=handle.urdyn_id:
            raise DocumentError('invalid_reference','Passage is outside admitted observations')
        if ref.evidence_id not in chunks:
            evidence=handle.get_evidence(ref.evidence_id)
            if evidence.kind!='document_observation' or hashlib.sha256(evidence.content.encode()).hexdigest()!=root.observation_digest:
                raise DocumentError('invalid_reference','Canonical observation mismatch')
            chunks[ref.evidence_id]=chunk_evidence(evidence)
        rows=chunks[ref.evidence_id]
        if ref.chunk_index is None or not 0<=ref.chunk_index<len(rows):
            raise DocumentError('invalid_reference','Canonical chunk index mismatch')
        c=rows[ref.chunk_index]
        expected=replace(root,chunk_id=f'{ref.evidence_id}#{c.chunk_index}',
            chunk_index=c.chunk_index,chunk_count=c.chunk_count,start=c.start,end=c.end)
        if ref!=expected or c.text!=p.text:
            raise DocumentError('invalid_reference','Canonical chunk reference/text mismatch')
    paths={}
    for root in pool.observations:
        read=handle.read_document_source(root,offset=0,limit=1)
        paths[(root.source_id,root.evidence_id)]=read.source_path
    if any(paths[(p.reference.source_id,p.reference.evidence_id)]!=p.source_path for p in selected):
        raise DocumentError('invalid_reference','Canonical Source path mismatch')


def compose(board,principal,brain,task,*,budget=4000,policy_id='p2-hybrid-v1',observer=None):
    extra={'headers':True} if policy_id in HEADER_POLICIES else {}
    if policy_id in WIDE_POLICIES:extra['wide']=True
    handle,pool=board.brain_adapter.document_candidates(principal,brain,task,**extra)
    selected_at=time.perf_counter()
    rank_diagnostics=None
    if policy_id=='p3-rank-v1':
        prepare=getattr(board.semantic_engine,'document_rank_features',None)
        signals,rank_diagnostics=(prepare(handle,task,pool.passages) if callable(prepare) else
            (None,{'status':'unavailable','reason':'rank_port_unavailable'}))
        effective=policy_id if signals is not None else 'p2-hybrid-v1'
        rank_diagnostics=dict(rank_diagnostics,requested_policy=policy_id,effective_policy=effective)
        kwargs={'rank_signals':signals} if signals is not None else {}
        selection=board.semantic_engine.select_document_context(task,pool.passages,handle.urdyn_id,budget,policy_id=effective,**kwargs)
    else:
        selection=board.semantic_engine.select_document_context(task,pool.passages,handle.urdyn_id,budget,policy_id=policy_id)
    selection_s=time.perf_counter()-selected_at
    if observer is not None:
        if not callable(observer):raise ValueError('host observer must be callable')
        observer('selected')
    # Re-open via live policy after retrieval. Never cache grants.
    handle=board._open(principal,brain,'read')
    if any(p.reference.brain_id!=handle.urdyn_id for p in pool.passages):
        raise DocumentError('wrong_brain','Brain binding changed during composition')
    resolve_selected(handle,pool,selection.selected)
    resolution_s=time.perf_counter()-selected_at-selection_s
    board.security.require(principal,brain,'read')
    manifest=[r.to_dict() for r in pool.observations]
    status=('budget_too_small' if selection.context is None else
        'selected' if selection.selected else 'budget_exhausted' if selection.eligible
        else 'no_eligible_passages' if pool.passages else 'no_results')
    return {'contract_version':CONTRACT,'policy_id':policy_id,'brain_id':handle.urdyn_id,
        'context':selection.context,'used':selection.used,'budget':budget,
        'budget_unit':'context_json_characters','status':status,
        'candidate_enumeration_complete':pool.enumeration_complete,
        'retrieval_complete':not pool.missing_channels and not pool.fts_bound_reached and
            'semantic_index_partial' not in pool.work_limit_reasons,
        'retrieval_exhaustiveness':'not_assessed',
        'composition_complete':len(selection.selected)==len(selection.eligible),
        'informational_completeness':'not_assessed','factual_admission':False,
        'diagnostics':{'candidate_count':len(pool.passages),'enumerated_count':pool.enumerated_count,
            'excluded_by_cap':pool.excluded_by_cap,'missing_channels':pool.missing_channels,
            'work_limit_reasons':pool.work_limit_reasons,'fts_bound_reached':pool.fts_bound_reached,
            'timings':dict(pool.timings,selection_s=selection_s,resolution_s=resolution_s),'observation_manifest':manifest,
            'observation_manifest_sha256':hashlib.sha256(encode(manifest).encode()).hexdigest(),
            'omissions':[{'reference':ref.to_dict(),'reason':reason} for ref,reason in selection.reasons if reason!='selected'],
            **({'rank':rank_diagnostics} if rank_diagnostics is not None else {}),
            'candidate_trace':[{'reference':p.reference.to_dict(),'admission':p.admission,
                'origin':p.origin,'legacy_position':p.legacy_position,'channel_ranks':p.ranks,
                'raw_scores':p.scores} for p in pool.passages]},
        'diagnostics_scope':'host-side bounded trace; excluded from context budget; never prompt material by default',
        'currentness':'validated at emission; no exclusion of future writers',
        'authentication':'host_asserted_not_authenticated'}


def compose_unified(board,principal,brain,owner,scope,task,operational,*,budget=8192,
                    policy_id='p2-hybrid-v1',tags=(),document_composer=None):
    """Keep the complete operational plan first; documents use residual space.

    No new operational score, sharing grant or auto-admission. Authorization and
    scoped bindings are checked before any document retrieval and again after it.
    """
    from . import AccessDenied
    if operational.system is not board:raise ValueError('same Motherboard required')
    handle,binding=operational._open(principal,brain,owner,'read')
    if scope!=binding.scope:raise AccessDenied('scope mismatch')
    if type(budget) is not int or not 2048<=budget<=32768:raise ValueError('plan budget must be 2048..32768')
    packet={'contract_version':'urdyn-context-plan-experimental-v3','brain_id':handle.urdyn_id,
        'owner':owner,'scope':scope,'policy_id':policy_id,'operational':None,'documents':None,
        'document_status':'not_requested','informational_completeness':'not_assessed'}
    operational_budget=budget-len(encode(packet))-64
    op=board.contextual_memory(principal,brain,owner,scope,task,operational,budget=operational_budget,tags=tags)
    packet['operational']=op
    remainder=min(16000,budget-len(encode(packet))+4-64)
    documents=None
    if remainder>0:
        composer=compose if document_composer is None else document_composer
        documents=composer(board,principal,brain,task,budget=remainder,policy_id=policy_id)
        packet['documents']=documents['context'];packet['document_status']=documents['status']
    else:packet['document_status']='budget_exhausted'
    # Documents must not conceal a concurrent operational change or new guard.
    final=board.contextual_memory(principal,brain,owner,scope,task,operational,budget=operational_budget,tags=tags)
    if encode(final)!=encode(op):
        # evaluated_at changes normally. Compare semantic content without that
        # timestamp; no global Brain revision is asserted.
        strip=lambda p:{k:v for k,v in p.items() if k!='evaluated_at'}
        if encode(strip(final))!=encode(strip(op)):
            raise DocumentError('operational_changed','Operational state changed during document composition')
    used=len(encode(packet))
    if used>budget:raise DocumentError('budget_overflow','Unified context exceeds budget')
    return {'context':packet,'used':used,'budget':budget,'budget_unit':'context_json_characters',
        'diagnostics':{'documents':documents['diagnostics'] if documents else None},
        'authentication':'host_asserted_not_authenticated'}
