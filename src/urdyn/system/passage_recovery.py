"""Opt-in bounded canonical obligation coverage, additive to the sealed v1.

This is a syntactic retrieval heuristic, not entailment, scope inference or
factual admission. Only admitted candidates enter; the composer still resolves
references/currentness and rechecks live authorization before emitting text.
"""
import re
from .document_candidates import fuse
from .passage_policy import Selection, component, context, encode, features, select

GENERIC=set('describe state explain summarize under what which when how whether conditions condition exceptions exception restrictions restriction rule rules permission permissions can may must shall allowed permitted forbidden prohibited the a an is are be does do it quando quale quali come può deve consentito vietato condizioni condizione eccezioni regola regole'.split())
MODAL=re.compile(r'\b(?:can(?:not)?|may|must|shall|permitt\w*|prohibit\w*|forbid\w*|allowed|only (?:if|after|when|once)|unless|once|provided|può|deve|devono|consent\w*|viet\w*|solo (?:se|quando|dopo))\b',re.I)
INTENT=re.compile(r'\b(?:when|whether|can|may|must|conditions?|exceptions?|restrictions?|rules?|permissions?|allowed|permitted|safety|quando|può|condizion\w*|eccezion\w*|regol\w*|permess\w*|consent\w*|viet\w*)\b',re.I)
NONOPERATIVE=re.compile(r'\b(?:fictional|hypothetical|illustrative|training example|historical example|example only|not an operative rule|obsolete|not (?:available|recorded|documented)|unavailable|non (?:sono|è) (?:registrat\w*|disponibil\w*))\b',re.I)
NUMERIC_TIME=re.compile(r'\b(?:date|year|month|signed|born|expire\w*|renew\w*|scad\w*|firmat\w*)\b',re.I)
ARTEFACT=re.compile(r'\b(?:catalog\w*|brochure\w*|poster\w*|souvenir\w*|leaflet\w*|labels|postcards|decorativ\w*|raffigurat\w*|targhett\w*)\b',re.I)
QUALIFIED=re.compile(r'\b(?:replica|simulation|simulator|fictional|hypothetical|illustrative|obsolete|archived)\b',re.I)
NUMERIC_INTENT=re.compile(r'\b(?:how (?:many|much)|quanti?|serial|code|coordinates|password|weight|weigh|fee|cost|limits?|thresholds?)\b',re.I)



def _stem(word):
    if len(word)>5 and word.endswith('ing'):return word[:-3]
    if len(word)>4 and word.endswith('ed'):return word[:-2]
    if len(word)>5 and word.endswith(('ches','shes','xes','sses')):return word[:-2]
    if len(word)>4 and word.endswith('s') and not word.endswith(('ss','is','us')):return word[:-1]
    return word


def _terms(text):
    from urdyn._relevance import tokens
    return {_stem(t) for t in tokens(text)}


def _normative(query, passage):
    anchors=_terms(query)-GENERIC
    if not anchors:return False
    artefacts=set(ARTEFACT.findall(query.casefold()))
    qualifiers=set(QUALIFIED.findall(query.casefold()))
    for sentence in re.split(r'(?<=[.!?])\s+|\n+',passage.text):
        if '?' in sentence or sentence.lstrip().startswith('#') or NONOPERATIVE.search(sentence):continue
        if set(ARTEFACT.findall(sentence.casefold()))-artefacts:continue
        if set(QUALIFIED.findall(sentence.casefold()))-qualifiers:continue
        if MODAL.search(sentence) and len(anchors&_terms(sentence))>=min(2,len(anchors)):
            return True
    return False


def select_recovery(query, passages, brain_id, budget):
    # v1 performs the input checks and keeps exactly its existing selection.
    base=select(query,passages,brain_id,budget,policy_id='p2-hybrid-v1')
    if not INTENT.search(query) or NUMERIC_TIME.search(query) or NUMERIC_INTENT.search(query):return base
    chosen={p.reference for p in base.selected}
    normative={p.reference for p in passages if _normative(query,p)}
    def corroborated(p):
        ranks=dict(p.ranks)
        return p.legacy_sufficient and ranks.get('lexical',999)<=2 and ranks.get('semantic',999)<=2 and not any(features(query,p)[i] for i in (3,4,7))
    seeds=sorted((p for p in passages if p.reference in normative and
        (p.reference in chosen or corroborated(p))),key=lambda p:(not p.legacy_sufficient,-fuse(p),p.key))[:8]
    proposals={};stages={}
    for seed in seeds:
        proposals[seed.reference]=seed;stages.setdefault(seed.reference,False)
        for p in passages:
            if p.reference.source_id!=seed.reference.source_id or p.reference.evidence_id!=seed.reference.evidence_id:continue
            if 0<abs(p.reference.chunk_index-seed.reference.chunk_index)<=1 and p.reference in normative:
                proposals[p.reference]=p;stages.setdefault(p.reference,True)
    selected=list(base.selected);used=base.used
    for p in sorted(proposals.values(),key=lambda p:(not p.legacy_sufficient,stages[p.reference],-fuse(p),p.key)):
        if p.reference in chosen:continue
        # Exact additive cost under the existing canonical JSON encoder. No
        # truncation, replacement by parent text or expansion outside the pool.
        extra=len(encode(component(p)))+(1 if selected else 0)
        if base.context is not None and used+extra<=budget:
            selected.append(p);chosen.add(p.reference);used+=extra
    allowed={p.reference for p in base.eligible}|set(proposals)
    payload=context(brain_id,selected) if base.context is not None else None
    if used!=(len(encode(payload)) if payload is not None else 0) or used>budget:
        raise AssertionError('exact document budget overflow')
    reasons=tuple((p.reference,'selected' if p.reference in chosen else
        'not_selected_budget' if p.reference in allowed else 'policy_pruned') for p in passages)
    return Selection(tuple(selected),tuple(p for p in passages if p.reference in allowed),
        reasons,base.objective,payload,used)
