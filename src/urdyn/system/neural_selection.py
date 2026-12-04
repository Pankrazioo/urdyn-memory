"""Bounded structural evidence-set experiment; no labels or factual admission.

Map membership is a textual relation, never an entailment/complementarity claim.
All output remains original canonical chunks. Defaults in other policies persist.
"""
import math
from .passage_policy import context,encode,select,Selection
from urdyn._relevance import tokens

MODES=('catalog','structure','coverage')


def project(passages,maps):
    """Project exact paragraph spans onto existing canonical chunk identities."""
    groups=[]
    for view in maps:
        ref=view['canonical_ref']
        for node in view['nodes']:
            if node['type']!='paragraph':continue
            members=tuple(i for i,p in enumerate(passages)
                if p.reference.evidence_id==ref['evidence_id']
                and p.reference.source_id==ref['source_id']
                and p.reference.observation_digest==ref['observation_digest']
                and p.reference.start<node['end'] and p.reference.end>node['start'])
            if members:groups.append(members)
    return tuple(dict.fromkeys(groups))


def choose(query,passages,brain_id,budget,maps,*,mode='coverage'):
    """Compare map access, atomic paragraph units, and bounded set exploration.

    Fixed objective combines diminishing query-facet coverage with relevance
    and representation of distinct structural units. It estimates usefulness,
    not evidence sufficiency. Search is bounded, not an exact knapsack oracle.
    """
    if mode not in MODES:raise ValueError('unknown neural selection mode')
    if type(budget) is not int or not 0<=budget<=16000:raise ValueError('budget must be 0..16000')
    if len(passages)>256:raise ValueError('candidate bound exceeded')
    if len(maps)>32 or sum(len(m['nodes']) for m in maps)>8192:
        raise ValueError('structural map work bound exceeded')
    if not isinstance(query,str) or not query.strip() or len(query)>8192:raise ValueError('bounded query required')
    groups=project(passages,maps)
    if mode=='catalog':
        return select(query,passages,brain_id,budget,policy_id='p1-fusion-v1'),{'mode':mode,'groups':len(groups),'set_states':0}
    q=tokens(query);terms=[tokens(p.text)&q for p in passages]
    weights={t:math.log(1+len(passages)/(1+sum(t in ts for ts in terms))) for t in q}
    norm=sum(weights.values()) or 1
    rel=[.5*sum(weights[t] for t in ts)/norm+.5*max(0.,min(1.,(dict(p.scores).get('semantic',0.)-.2)/.8)) for p,ts in zip(passages,terms)]
    eligible=tuple(i for i,v in enumerate(rel) if v>0)
    # Structure-only comparator requires split paragraphs atomically. Overlap
    # through mixed chunks forms a transitive unit; explicitly measured cost.
    parent=list(range(len(passages)))
    def root(i):
        while parent[i]!=i:i=parent[i]
        return i
    for g in groups:
        for i in g[1:]:parent[root(i)]=root(g[0])
    atomic={}
    for i in eligible:atomic.setdefault(root(i),set()).add(i)
    for g in groups:
        if any(i in eligible for i in g):atomic.setdefault(root(g[0]),set()).update(g)
    units=tuple(frozenset(g) for g in atomic.values()) if mode=='structure' else tuple(dict.fromkeys(
        [frozenset((i,)) for i in eligible]+[frozenset(g) for g in groups if any(i in eligible for i in g)]))
    base=len(encode(context(brain_id,())))
    costs=[len(encode({'reference':p.reference.to_dict(),'source_path':p.source_path,'text':p.text}))+1 for p in passages]
    def cost(s):return base+sum(costs[i] for i in s)-(1 if s else 0)
    cache={}
    def value(s):
        if s not in cache:
            counts={t:sum(t in terms[i] for i in s) for t in q}
            facets=sum(weights[t]*(1-math.exp(-n)) for t,n in counts.items())/norm
            structural=sum(max((rel[i] for i in g if i in s),default=0.) for g in groups)/max(1,len(groups))
            cache[s]=facets+.25*structural+.1*sum(rel[i] for i in s)
        return cache[s]
    empty=frozenset();best=empty;frontier=[empty];visited={empty}
    for _ in range(min(16,len(passages))):
        options=[]
        for state in frontier:
            for unit in units:
                new=state|unit
                if new in visited:continue
                visited.add(new)
                if cost(new)>budget:continue
                score=value(new)
                if score<=value(state):continue
                options.append(new)
        if not options:break
        # Keep distinct promising subsets; no repeated adjustment on a gold set.
        frontier=sorted(options,key=lambda s:(-value(s),cost(s),tuple(sorted(s))))[:8]
        if (value(frontier[0]),-cost(frontier[0]))>(value(best),-cost(best)):best=frontier[0]
    chosen=tuple(passages[i] for i in sorted(best))
    payload=context(brain_id,chosen) if base<=budget else None
    used=len(encode(payload)) if payload is not None else 0
    assert used<=budget
    reasons=tuple((p.reference,'selected' if i in best else 'not_selected_budget' if i in eligible else 'no_query_signal') for i,p in enumerate(passages))
    result=Selection(chosen,tuple(passages[i] for i in eligible),reasons,value(best),payload,used)
    return result,dict(mode=mode,groups=len(groups),units=len(units),set_states=len(visited),
        search_depth_limit=16,beam_width=8,informational_completeness='not_assessed',
        structural_relation='same exact paragraph; not entailment',gold_used=False)


def compose(board,principal,brain,task,*,budget=4000,mode='coverage',observer=None):
    """Live authorized Motherboard route using acquired/reconstructed maps."""
    import time
    from .document_context import resolve_selected
    from urdyn._documents import DocumentError
    started=time.perf_counter()
    if mode not in MODES or type(budget) is not int or not 0<=budget<=16000:raise ValueError('invalid neural plan')
    h,pool=board.brain_adapter.document_candidates(principal,brain,task)
    if len(pool.observations)>32:raise ValueError('structural observation work bound exceeded')
    neural=board.neural_memory()
    maps=[neural.document_map(principal,brain,r) for r in pool.observations]
    selection,diagnostics=choose(task,pool.passages,h.urdyn_id,budget,maps,mode=mode)
    if observer is not None:observer('selected')
    fresh=board._open(principal,brain,'read')
    if fresh.urdyn_id!=h.urdyn_id:raise DocumentError('wrong_brain','Brain binding changed')
    resolve_selected(fresh,pool,selection.selected)
    board.security.require(principal,brain,'read')
    return dict(contract_version='urdyn-neural-document-plan-experimental-v1',mode=mode,
        context=selection.context,used=selection.used,budget=budget,budget_unit='context_json_characters',
        factual_admission=False,informational_completeness='not_assessed',
        candidate_enumeration_complete=pool.enumeration_complete,
        diagnostics=dict(diagnostics,candidates=len(pool.passages),missing_channels=pool.missing_channels,
            work_limit_reasons=pool.work_limit_reasons,map_states=[m['retrieval_profile']['index_state'] for m in maps],
            wall_s=time.perf_counter()-started),authentication='host_asserted_not_authenticated')
