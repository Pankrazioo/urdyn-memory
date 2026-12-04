"""Pure opt-in policies over canonical passages; scores are not factual truth.

P0/P1 and the bounded lexical diversification comparator require no model.
No equivalence merging, relative-to-pool thresholds or corpus identifiers.
"""
import json
import math
import re
from dataclasses import dataclass
from urdyn._relevance import tokens
from .document_candidates import fuse

CONTRACT='urdyn-document-context-experimental-v2'
POLICIES=('p0-fit-v1','p1-fusion-v1','p1-window-v1','p1-structural-v1',
          'p2-diversity-v1','p2-relevance-v1','p2-linear-low-v1','p2-linear-v1','p2-linear-high-v1',
          'p2-hybrid-v1','p2-critical-coverage-v1','p3-rank-v1','p2-hybrid-path-v1','p2-hybrid-path-v2','p2-hybrid-path-v3','p4-results-v1','p4-results-v2')
# Policies whose candidates are scored with their Source path words and stems.
RESULTS_POLICIES=frozenset({'p4-results-v1','p4-results-v2'})
HEADER_POLICIES=frozenset({'p2-hybrid-path-v1','p2-hybrid-path-v2','p2-hybrid-path-v3'})|RESULTS_POLICIES
WIDE_POLICIES=frozenset({'p2-hybrid-path-v3'})|RESULTS_POLICIES  # v2 selection with wide Source admission
PATH_POLICIES=HEADER_POLICIES-RESULTS_POLICIES
PATH_K=10          # rank-fusion constant: the top of a channel dominates
PATH_DEPTH=64      # ranks beyond the shortlist quota carry no weight
PATH_RESCUE=8      # a channel's top passages are never pruned by the classifier
PATH_PER_SOURCE=2  # passages selected from one document (v2: before the leftover budget is filled)
_HEADING_LINE=re.compile(r'\s*#{1,6}\s')


def heading_only(text):
    """A passage made only of Markdown heading lines states no fact."""
    lines=[l for l in text.splitlines() if l.strip()]
    return bool(lines) and all(_HEADING_LINE.match(l) for l in lines)


def encode(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)


def component(p):
    return {'reference':p.reference.to_dict(),'source_path':p.source_path,'text':p.text}


def context(brain_id,passages):
    return {'contract_version':CONTRACT,'brain_id':brain_id,
        'items':[component(p) for p in passages],
        'informational_completeness':'not_assessed','factual_admission':False}


def features(query,p):
    """Observable lexical/format features, not entailment or factual admission."""
    q=tokens(query);t=tokens(p.text);n=max(1,len(re.findall(r'\w+',p.text)))
    shared=len(q&t);coverage=shared/max(1,len(q))
    heading=all(x.lstrip().startswith('#') for x in p.text.splitlines() if x.strip())
    question='?' in p.text
    causal=bool(re.search(r'\b(because|due to|caused|perché|poiché)\b',p.text,re.I))
    why=bool(re.search(r'\b(why|cause|perché|spiega)\b',query,re.I))
    unknown=bool(re.search(r'\b(no (?:record|information|signing|invoice|bank|approval)|not (?:recorded|available)|without (?:naming|identifying|giving)|omit\w*|does not (?:specify|contain)|non (?:è (?:registrat|disponibil)|indica)|senza indicazione|priva di)\b',p.text,re.I))
    numeric_query=bool(re.search(r'\b(how (?:many|much)|quanto|quanti|when|date|dates|number|serial|code|coordinates|password|weight|weigh|fee|cost|limit|limits|threshold|thresholds)\b',query,re.I))
    number=bool(re.search(r'\d|\b(one|two|three|four|five|six|seven|eight|nine|ten|uno|due|tre|quattro)\b',p.text,re.I))
    catalogue=bool(re.search(r'\b(inventory|catalog\w*|brochure\w*|poster\w*|souvenir\w*|decorativ\w*|labels|leaflet\w*|cartolin\w*|arredi|imballaggi)\b',p.text,re.I))
    return (coverage,shared/math.sqrt(n),min(n/40,1),float(heading),float(question),
        float(why and causal),float(why and not causal),float(unknown),
        max(0,dict(p.scores).get('semantic',0)),float(bool(re.search(r'\d',p.text))),
        float(bool(re.search(r'\b(obsolete|archived|old|superat\w*|storico|vecchio)\b',p.text,re.I))),
        math.log1p(n),float(numeric_query),float(number),float(numeric_query and not number),float(catalogue))


def relevance(query,p):
    f=features(query,p)
    if f[3] or f[4] or f[7]:return 0.0
    # Absolute, corpus-independent gate and bounded intent contribution.
    # This is an experimental lexical heuristic, not answerability detection.
    if not dict(p.ranks):return 0.0
    return max(0, .5*f[0]+.4*min(f[1],1)+.6*f[5]-.4*f[6]-.2*f[10])


@dataclass(frozen=True)
class Selection:
    selected: tuple
    eligible: tuple
    reasons: tuple
    objective: float
    context: dict | None
    used: int


def path_ranking(query,passages,probabilities,threshold,*,facts_only):
    """Rank fusion over the top of each channel only, and eligibility.

    A passage deep in one list no longer outranks the best of another just by
    being in both. The classifier gates eligibility only, and never prunes a
    channel's top passages. facts_only drops heading-only passages.
    """
    top=lambda p:{c:r for c,r in p.ranks if r<=PATH_DEPTH}
    scores={p.reference:sum(1/(PATH_K+r) for r in top(p).values()) for p in passages}
    eligible=tuple(p for p in passages if scores[p.reference]>0 and
        (probabilities[p.reference]>=threshold or min(top(p).values())<=PATH_RESCUE or
         features(query,p)[5] and relevance(query,p)>0))
    if facts_only:
        eligible=tuple(p for p in eligible if not heading_only(p.text))
    return scores,eligible


RESULT_FULL=1       # best passage delivered whole (p4-results-v1)
# p4-results-v2: two whole passages. The v1 page stopped near 4.8k characters
# whatever the budget. Whole-packet bench (lean records, exam queries):
# fact text in the packet 74 -> 80 of 115 with no task losing anything; three
# or four passages added nothing beyond noise and lost pointers (sources
# 104 -> 99), so two is the measured point.
RESULT_FULL_BY_POLICY={'p4-results-v1':1,'p4-results-v2':2}
RESULT_MORE=10      # further results as a pointer with a short excerpt
RESULT_PER_FILE=2   # results from one document
RESULT_EXCERPT=200  # characters of excerpt per pointer


def _excerpt(query_stems,text,size=RESULT_EXCERPT):
    """Section heading and the window of the passage that shares most query stems."""
    from .document_candidates import _stems
    lines=text.split('\n');best=(-1,0,'');heading=None
    starts=[sum(len(l)+1 for l in lines[:i]) for i in range(len(lines))]
    for i,line in enumerate(lines):
        if not line.strip() or _HEADING_LINE.match(line):continue
        window=text[starts[i]:starts[i]+size]
        score=len(query_stems&_stems(tokens(window)))
        if score>best[0]:best=(score,starts[i],window)
    if best[0]<0:best=(0,0,text[:size])
    for i,line in enumerate(lines):
        if starts[i]>best[1]:break
        if _HEADING_LINE.match(line):heading=line.strip().lstrip('#').strip()
    excerpt=' '.join(best[2].split())
    if best[1]+size<len(text):excerpt=excerpt.rstrip()+' …'
    return heading,excerpt


def pointer(p,query_stems):
    heading,excerpt=_excerpt(query_stems,p.text)
    return {'chunk_id':p.reference.chunk_id,'source_path':p.source_path,
            **({'section':heading} if heading else {}),'excerpt':excerpt}


def results(query,passages,brain_id,budget,*,whole=None):
    """A results page: the best passages whole, then pointers to read on.

    Choosing the few passages that fit a small budget is where every earlier
    selector failed; finding the right file among a dozen is far more
    reliable. The reader opens a pointer with document_read.
    """
    from .passage_weights import probability
    from .document_candidates import _stems
    probabilities={p.reference:probability(features(query,p)) for p in passages}
    scores,eligible=path_ranking(query,passages,probabilities,.35,facts_only=True)
    ranked=sorted(eligible,key=lambda p:(-scores[p.reference],p.key))
    query_stems=frozenset(_stems(tokens(query)))
    payload=dict(context(brain_id,()),more=[],
        usage='items are whole passages; more are further results: call document_read with a chunk_id to read that file')
    if len(encode(payload))>budget:return Selection((),tuple(eligible),(),0.0,None,0)
    full,more,per_file=[],[],{}
    for p in ranked:
        if per_file.get(p.reference.evidence_id,0)>=RESULT_PER_FILE:continue
        if len(full)<(RESULT_FULL if whole is None else whole) and len({q.reference.evidence_id for q in full}|{p.reference.evidence_id})>len(full):
            trial=dict(payload,items=payload['items']+[component(p)])
            if len(encode(trial))<=budget:
                payload=trial;full.append(p);per_file[p.reference.evidence_id]=per_file.get(p.reference.evidence_id,0)+1
                continue
        if len(more)<RESULT_MORE:
            trial=dict(payload,more=payload['more']+[pointer(p,query_stems)])
            if len(encode(trial))<=budget:
                payload=trial;more.append(p);per_file[p.reference.evidence_id]=per_file.get(p.reference.evidence_id,0)+1
    selected=tuple(full+more);chosen={p.reference for p in selected};allowed={p.reference for p in eligible}
    reasons=tuple((p.reference,'selected' if p.reference in chosen else
        'not_selected_budget' if p.reference in allowed else 'policy_pruned') for p in passages)
    return Selection(selected,tuple(eligible),reasons,float(sum(scores[p.reference] for p in selected)),payload,len(encode(payload)))


def select(query,passages,brain_id,budget,*,policy_id='p1-fusion-v1',rank_signals=None):
    if policy_id not in POLICIES:raise ValueError('unknown document policy')
    if type(budget) is not int or not 1<=budget<=16000:raise ValueError('document budget must be 1..16000 characters')
    if len(passages)>256:raise ValueError('document shortlist exceeds 256')
    if len({p.reference for p in passages})!=len(passages):raise ValueError('duplicate canonical reference')
    if any(p.reference.brain_id!=brain_id for p in passages):raise ValueError('wrong Brain in candidate pool')
    if policy_id=='p3-rank-v1':
        from .document_rank_signals import select_ranked
        return select_ranked(query,passages,brain_id,budget,rank_signals)
    if policy_id=='p2-critical-coverage-v1':
        from .passage_recovery import select_recovery
        return select_recovery(query,passages,brain_id,budget)
    if policy_id=='p4-results-v1':
        return results(query,passages,brain_id,budget)
    if policy_id=='p4-results-v2':
        return results(query,passages,brain_id,budget,whole=RESULT_FULL_BY_POLICY[policy_id])
    base=context(brain_id,());base_cost=len(encode(base))
    costs={p.reference:len(encode(component(p)))+1 for p in passages}
    by_ref={p.reference:p for p in passages}
    scores={p.reference:(1/(1+(p.legacy_position if p.legacy_position is not None else 10000))
        if policy_id=='p0-fit-v1' else fuse(p)) for p in passages}
    eligible=tuple(p for p in passages if scores[p.reference]>0)
    if policy_id=='p2-relevance-v1':
        scores={p.reference:scores[p.reference]*relevance(query,p) for p in passages}
        eligible=tuple(p for p in eligible if scores[p.reference]>0)
    hybrid=policy_id in ('p2-hybrid-v1',*PATH_POLICIES)
    if policy_id.startswith('p2-linear') or hybrid:
        from .passage_weights import probability
        threshold={'p2-linear-low-v1':.35,'p2-linear-v1':.5,'p2-linear-high-v1':.65,'p2-hybrid-v1':.35,
                   'p2-hybrid-path-v1':.35,'p2-hybrid-path-v2':.35,'p2-hybrid-path-v3':.35}[policy_id]
        probabilities={p.reference:probability(features(query,p)) for p in passages}
        scores={p.reference:scores[p.reference]*probabilities[p.reference] for p in passages}
        eligible=tuple(p for p in passages if probabilities[p.reference]>=threshold)
        if hybrid:
            # Development classifier can reject low-overlap causal statements
            # outside its cosine range. Retain explicit query-intent matches;
            # never reinterpret this syntactic rescue as proof of a cause.
            eligible=tuple(p for p in passages if probabilities[p.reference]>=threshold or
                features(query,p)[5] and relevance(query,p)>0)
        if policy_id in PATH_POLICIES:
            scores,eligible=path_ranking(query,passages,probabilities,threshold,
                facts_only=policy_id in ('p2-hybrid-path-v2','p2-hybrid-path-v3'))
    units=[(p.reference,) for p in eligible]
    if policy_id in ('p1-window-v1','p1-structural-v1'):
        locations={(p.reference.evidence_id,p.reference.chunk_index):p for p in passages}
        for seed in sorted(eligible,key=lambda p:(-scores[p.reference],p.key))[:8]:
            for delta in (-1,1):
                other=locations.get((seed.reference.evidence_id,seed.reference.chunk_index+delta))
                if other is not None:
                    units.append(tuple(p.reference for p in sorted((seed,other),key=lambda p:p.key)))
    token_cache={p.reference:tokens(p.text) for p in passages}
    def protected(a,b):
        # Numeric, negation and ordered lexical differences veto penalties.
        sig=lambda p:(re.findall(r'\d+(?:[.-]\d+)*',p.text),
            re.findall(r'\b(?:not|never|no|non|mai)\b',p.text.casefold()),
            tuple(re.findall(r'\w+',p.text.casefold())))
        return sig(by_ref[a])!=sig(by_ref[b])
    capped=[policy_id in PATH_POLICIES]
    def gain(unit,chosen):
        added=[r for r in unit if r not in chosen]
        value=sum(scores.get(r,0) for r in added)
        if policy_id=='p1-structural-v1' and len(unit)>1:
            value+=.2*max(scores.get(r,0) for r in unit)
        if capped[0] and len(unit)==1 and sum(
                by_ref[c].reference.evidence_id==by_ref[unit[0]].reference.evidence_id for c in chosen)>=PATH_PER_SOURCE:
            return 0
        if policy_id=='p2-diversity-v1':
            for r in added:
                redundancy=max((len(token_cache[r]&token_cache[s])/max(1,len(token_cache[r]|token_cache[s]))
                    for s in chosen if not protected(r,s)),default=0)
                value-=.25*scores.get(r,0)*redundancy
        return value
    def build(mode):
        selected=[];chosen=set();used=base_cost;objective=0.0
        capped[0]=policy_id in PATH_POLICIES
        if policy_id=='p2-hybrid-v1':
            # (p2-hybrid-path-v1 selects by its own scores only.)
            # Protect eligible incumbent prefix facts before using residual
            # budget. Relevance abstention remains explicit; no gold classes.
            incumbent=[];incumbent_cost=base_cost
            for p in sorted((p for p in passages if p.legacy_sufficient),
                    key=lambda p:p.legacy_position):
                cost=costs[p.reference]-(1 if not incumbent else 0)
                if incumbent_cost+cost>budget:break
                incumbent.append(p.reference);incumbent_cost+=cost
            for r in incumbent:
                if any(r in unit for unit in units):
                    used+=costs[r]-(1 if not chosen else 0)
                    selected.append(r);chosen.add(r);objective+=scores[r]
        while True:
            best=None
            for i,unit in enumerate(units):
                added=[r for r in unit if r not in chosen]
                if not added:continue
                cost=sum(costs[r] for r in added)-(1 if not chosen else 0)
                value=gain(unit,chosen)
                if used+cost>budget or value<=0:continue
                priority=value/cost if mode=='ratio' else value
                key=(priority,value,-i)
                if best is None or key>best[0]:best=(key,added,cost,value)
            if best is None:
                if capped[0] and policy_id in ('p2-hybrid-path-v2','p2-hybrid-path-v3'):
                    capped[0]=False  # the per-document cap is a preference: fill what is left
                    continue
                break
            _,added,cost,value=best
            selected.extend(added);chosen.update(added);used+=cost;objective+=value
        return selected,objective
    choices=[build('ratio'),build('absolute')] if policy_id!='p0-fit-v1' else [build('absolute')]
    refs,objective=max(choices,key=lambda x:(x[1],tuple(-passages.index(by_ref[r]) for r in x[0])))
    selected=tuple(by_ref[r] for r in refs)
    payload=context(brain_id,selected) if base_cost<=budget else None
    used=len(encode(payload)) if payload is not None else 0
    if used>budget:raise AssertionError('exact document budget overflow')
    chosen=set(refs);allowed={p.reference for p in eligible}
    reasons=tuple((p.reference,'selected' if p.reference in chosen else
        'not_selected_budget' if p.reference in allowed else 'policy_pruned') for p in passages)
    return Selection(selected,eligible,reasons,objective,payload,used)
