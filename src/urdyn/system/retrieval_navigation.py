"""Motherboard composition using existing seed engines and bounded Neuron BLTF.

Selection admits structural context, never factual support or inferred causality.
"""
from math import log
import re
from unicodedata import normalize

from urdyn._relevance import tokens
from urdyn._lexicon import FUNCTION_WORDS, fold_word
from .operational import encoded
from .neural_read import read_scope

STRONG={'motivated_by','result_of','corrects','completes','depends_on'}
ROOT_LIMIT = 4  # 8 with a profile measured worse: 83 vs 86 of 140 key records (packet budget, not roots)
VALUE_MODES = frozenset({'integrated_value', 'integrated_context'})
LISTED = 8  # ids listed per gate outcome; totals are always reported
# Requests for a reason; matched on accent-folded, casefolded text.
_REASON = re.compile(r'\b(?:why|reason|reasons|rationale|motivation|motivated|cause|caused|'
                     r'perche|motivo|motivi|motivazione|motivazioni|ragione|ragioni|causa|'
                     r'come mai|per quale)\b')
# Information roles a request asks for (integrated_context only). Closed EN/IT
# lists on folded text; a match adds role-typed records as candidates.
_ROLE_INTENTS = (
    ('task', re.compile(r'\b(?:in sospeso|da fare|ancora apert[oiae]|rimast[oiae] (?:da|in)|prossim[ie] (?:passi|azioni|mosse)|'
                        r'cosa (?:resta|rimane)|todo|to do|pending|open tasks?|next steps?|what(?: is|s)? left|backlog)\b')),
    ('decision', re.compile(r'\b(?:decis[oaie]|decisione|decisioni|scelt[oaie] (?:fatt|pres)\w*|decided|decision|decisions)\b')),
    ('result', re.compile(r'\b(?:risultat[oi]|esit[oi]|results?|outcomes?)\b')),
    ('error', re.compile(r'\b(?:problem[ai]|errori?|guast[oi]|bugs?|problems?|errors?|failures?|fallimenti?)\b')),
    ('constraint', re.compile(r'\b(?:vincol[oi]|diviet[oi]|regol[ae]|constraints?|rules?|restrictions?)\b')),
    ('goal', re.compile(r'\b(?:obiettiv[oi]|goals?|vision[e]?|long term|lungo periodo|lungo termine)\b')),
)
_RECENT = re.compile(r'\b(?:ultim[oaie]|recent[ei]?|recentemente|di recente|latest|recently|last)\b')
ROLE_LIMIT = 8  # role-typed candidates added per request
_CLAUSE_BOUNDARIES = re.compile(r'\s+(?:and|e)\s+|[;?\n]+', re.IGNORECASE)
_QUESTION_WORDS = {
    'what', 'which', 'when', 'where', 'why', 'how', 'whose', 'who',
    'che', 'chi', 'come', 'cosa', 'dove', 'perche', 'qual', 'quale', 'quali', 'quando',
    'e', 'il', 'lo', 'la', 'i', 'gli', 'le', 'un', 'una', 'di', 'del', 'della',
    'dello', 'dei', 'degli', 'delle', 'da', 'dal', 'nel', 'al', 'alla', 'per', 'con',
    'non',
}


def _terms(text):
    folded = normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')
    return tokens(folded) - _QUESTION_WORDS


def _cue_terms(memory, record):
    """Topic words of a record's indexed cue spans, without the project field."""
    import json
    from .consolidation import projection
    terms = set()
    for span in projection(memory, record)['spans']:
        if span['field'] != 'project':
            terms |= tokens(json.loads(memory.content[span['start']:span['end']]))
    return {t for t in terms if fold_word(t) not in FUNCTION_WORDS}


def _query_units(task):
    clauses = [_terms(part) for part in _CLAUSE_BOUNDARIES.split(task) if part.strip()]
    if not 2 <= len(clauses) <= ROOT_LIMIT:
        return []
    # Shared topic words cannot establish that a record covers a distinct unit.
    units = [clause - set().union(*(other for j, other in enumerate(clauses) if j != i))
             for i, clause in enumerate(clauses)]
    return units if all(len(unit) >= 2 for unit in units) else []


def _value_terms(value):
    """Only tokenize canonical string values, ignoring JSON field names."""
    terms = set()
    pending = [value]
    while pending:
        child = pending.pop()
        if isinstance(child, str):
            terms.update(_terms(child))
        elif isinstance(child, dict):
            pending.extend(child.values())
        elif isinstance(child, list):
            pending.extend(child)
    return terms


def _folded(task):
    return normalize('NFKD', task).encode('ascii', 'ignore').decode('ascii').casefold()


def _asks_reason(task):
    return bool(_REASON.search(_folded(task)))


def _requested_roles(task):
    folded = _folded(task)
    return {role for role, pattern in _ROLE_INTENTS if pattern.search(folded)}


def _asks_recent(task):
    return bool(_RECENT.search(_folded(task)))


def _value_text(value):
    parts, pending = [], [value]
    while pending:
        child = pending.pop()
        if isinstance(child, str):
            parts.append(child)
        elif isinstance(child, dict):
            pending.extend(child.values())
        elif isinstance(child, list):
            pending.extend(child)
    return ' . '.join(reversed(parts))


def record_entities(profile, state, value, organization):
    """(about confirmed, about any, named, unknown declared) for one record.

    A record is about its declared entities, or, without declarations, about
    the entities its text names; every resolved name counts as named.
    """
    from .motherboard_profile import entity_sets
    mentioned = profile.resolve(_value_text(value), state=state)
    declared, unknown_declared = [], False
    for name in organization.get('entities', ()):
        found = profile.resolve(name, state=state)
        declared.extend(found)
        unknown_declared |= not found
    about_confirmed, about_any = entity_sets(declared or mentioned)
    _, mention_any = entity_sets(mentioned)
    return about_confirmed, about_any, about_any | mention_any, unknown_declared


def context_outcomes(profile, task, mapped, brain_id=None, index=None):
    """Motherboard gate: shared words count only for the same entity.

    Returns (outcomes by memory id, details). A record is *about* the entities
    its writer declared (or, without declarations, those its text names); a
    name that only appears in the text is a mention. Outcomes:
    - same_entity: the request names an entity the record is about;
    - related_entity: no shared entity, but an owner-declared link joins them;
    - different_entity: request and record are about confirmed, unlinked,
      disjoint entities and the record does not even mention the request's
      (excluded, listed). A request about the profile subject excludes nothing;
    - uncertain: anything else; no_context: the request names nothing known.
    details['seedable'] holds same-entity records whose shared entity is
    specific to a minority of the pool: an entity most records are about (the
    project itself) cannot select records. Entities never establish truth.
    """
    from .motherboard_profile import entity_sets
    state = profile.snapshot()
    requested = profile.resolve(task, brain_id=brain_id, state=state)
    q_confirmed, q_any = entity_sets(requested)
    details = dict(surfaces=sorted({m['surface'] for m in requested}),
                   deictic=sorted({m['surface'] for m in requested if m.get('deictic')}),
                   seedable=set(), broad=[])
    if not q_any:
        return {mid: 'no_context' for mid in mapped}, details
    q_related = profile.related(q_any)
    about_subject = profile.subject() in q_any
    records = index.lookup(state['key'], list(mapped)) if index is not None else {}
    fresh = {}
    for mid, (_, record) in mapped.items():
        if mid in records:
            continue
        records[mid] = fresh[mid] = record_entities(profile, state, record['value'], record['organization'])
    if index is not None:
        index.store(state['key'], fresh)
        details['entity_index'] = index.state
    frequency = {}
    for mid, (_, about_any, _, _) in records.items():
        for entity_id in about_any:
            frequency[entity_id] = frequency.get(entity_id, 0) + 1
    broad = {e for e, count in frequency.items() if count > max(3, 0.2 * len(mapped))}
    details['broad'] = sorted(profile.name(e) or e for e in broad & q_any)
    outcomes = {}
    for mid, (about_confirmed, about_any, named, unknown_declared) in records.items():
        shared = q_confirmed & about_confirmed
        if shared:
            outcomes[mid] = 'same_entity'
            if shared - broad:
                details['seedable'].add(mid)
        elif q_related & about_any:
            outcomes[mid] = 'related_entity'
        elif (q_any | q_related) & named:
            outcomes[mid] = 'uncertain'
        elif q_confirmed and about_confirmed and not unknown_declared and not about_subject:
            outcomes[mid] = 'different_entity'
        else:
            outcomes[mid] = 'uncertain'
    return outcomes, details


def _coverage_roots(ranked, matches, units):
    uncovered = set(range(len(units)))
    representatives = []
    matching = [mid for mid in ranked if mid in matches]
    while uncovered:
        best = max(matching, key=lambda mid: len(matches[mid] & uncovered), default=None)
        if best not in matches or not (gain := matches[best] & uncovered):
            break
        representatives.append(best)
        uncovered -= gain
    return representatives, len(units) - len(uncovered)


@read_scope
def compose(neural,principal,brain,mapped,task,associated,semantic,important,mode,*,root_limit=None):
    query=frozenset(tokens(task))
    if mode == 'integrated_context' and getattr(neural.board, 'profile', None) is not None:
        # Function words of any supported language say nothing about topic.
        query = frozenset(t for t in query if fold_word(t) not in FUNCTION_WORDS) or query
    if mode == 'integrated_context' and getattr(neural.board, 'profile', None) is not None:
        # The cue channel matched any shared word, function words included, and
        # the project field, which every record of the project carries: a
        # question about Kaggle seeded every record containing "di". Keep a
        # cue association only on a topic word of role, entities or cues.
        associated = {mid for mid in associated if query & _cue_terms(*mapped[mid])}
    eligible=set(mapped)
    for mid,(_,record) in mapped.items():
        if record['category']=='experience':
            packet=neural.operational.packet(principal,brain,record['owner'],record['key'],budget=32768)
            if mid not in {i['memory_id'] for i in packet['items']}:eligible.discard(mid)
    value_tokens = {mid: tokens(encoded(r['value'])) for mid, (_, r) in mapped.items()}
    threshold = len(query) // 2 + 1  # is_relevant: a strict majority of the query's words
    literal = {mid for mid, terms in value_tokens.items() if query and len(query & terms) >= threshold}
    direct = (literal | associated | set(semantic)) & eligible
    important = important & eligible
    profile = getattr(neural.board, 'profile', None) if mode == 'integrated_context' else None
    outcomes, details, excluded, same, typed, roles, recency = {}, {}, set(), set(), set(), set(), {}
    if profile is not None:
        router = getattr(neural.board, 'router', None)
        brain_id = router.brain_id(brain) if hasattr(router, 'brain_id') else None
        from .entity_index import EntityIndex
        index = EntityIndex(getattr(neural.board, 'archive_root', None), brain_id)
        outcomes, details = context_outcomes(profile, task, {m: mapped[m] for m in eligible}, brain_id, index)
        same = details['seedable']
        excluded = {mid for mid in direct if outcomes.get(mid) == 'different_entity'}
        # Entity channel: a confirmed same-entity record is a seed even without
        # shared words (e.g. an Italian paraphrase of an English record).
        direct = (direct - excluded) | same
        roles = _requested_roles(task)
        if roles:
            # Role intent ("what is pending", "what was decided"): typed records,
            # restricted to the request's entities when it names any.
            scoped = any(o != 'no_context' for o in outcomes.values())
            pool = [mid for mid in eligible if mapped[mid][1]['organization']['role'] in roles and
                    (outcomes.get(mid) in ('same_entity', 'related_entity') if scoped else True)]
            pool.sort(key=lambda mid: (-semantic.get(mid, 0), mapped[mid][1]['record_id']))
            typed = set(pool[:ROLE_LIMIT])
            direct |= typed
        if _asks_recent(task):
            dated = sorted((mapped[mid][1]['organization'].get('event_time') or '', mid) for mid in direct)
            dated = [mid for when, mid in dated if when]
            recency = {mid: (index + 1) / len(dated) for index, mid in enumerate(dated)}

    strength = {}
    if profile is not None:
        # Equal scores (typically lexical-only candidates) were ordered by record
        # id, i.e. at random per build. Order them by how strongly they match:
        # the IDF weight of the request words each record contains.
        idf = {t: log((len(value_tokens) + 1) / (sum(t in v for v in value_tokens.values()) + 0.5)) for t in query}
        strength = {mid: sum(idf[t] for t in query & value_tokens[mid]) for mid in mapped}

    def rank(mid):
        return (-(semantic.get(mid, 0) + int(mid in literal) + int(mid in associated) + int(mid in same)
                  + int(mid in typed) + recency.get(mid, 0)),
                -strength.get(mid, 0), mapped[mid][1]['record_id'])

    ranked = sorted(direct, key=rank)
    lean = root_limit is not None
    root_limit = ROOT_LIMIT if root_limit is None else root_limit
    units = _query_units(task) if mode in VALUE_MODES else []
    matches = {}
    if units:
        for mid in eligible - {m for m, o in outcomes.items() if o == 'different_entity'}:
            terms = _value_terms(mapped[mid][1]['value'])
            covered = {index for index, unit in enumerate(units) if unit <= terms}
            if covered:
                matches[mid] = covered
    incumbent = ranked[:root_limit]
    missing_units = set(range(len(units))) - set().union(*(matches[mid] for mid in incumbent if mid in matches))
    if missing_units:
        # A new literal candidate must cover a gap in the incumbent roots.
        direct |= {mid for mid, covered in matches.items() if covered & missing_units}
        ranked = sorted(direct, key=rank)
    representatives, covered = _coverage_roots(ranked if missing_units else incumbent, matches, units)
    roots = (representatives + [mid for mid in ranked if mid not in representatives])[:root_limit]
    visited=set();reads=0;complete=len(roots)==len(ranked);states=set()
    for root in roots:
        try:
            walk=neural.navigate(principal,brain,root,mode='bltf',max_depth=2,max_nodes=8,fanout=8,
                allowed_memory_ids=list(mapped),include_provisional=False)
        except Exception as error:
            from . import AccessDenied
            if isinstance(error,AccessDenied):raise
            complete=False;states.add('navigation_unavailable');continue
        ids={n['neuron_id'] for n in walk['nodes']} & mapped.keys();visited.update(ids);reads+=len(walk['nodes'])
        complete=complete and walk['navigation_complete'];states.add(walk.get('incoming_index_state','unavailable'))
    # Re-read admission in the composer; no value from Neuron/catalog cache is used.
    admitted=visited|set(roots);edges=[];adjacency={mid:set() for mid in admitted}
    reason_requested=_asks_reason(task);withheld=set()
    for mid in admitted:
        record=mapped[mid][1]
        rels=record['organization']['relations']+[dict(kind='depends_on',target=t,certainty='declared') for t in record['support_ids']]
        for rel in rels:
            if rel['target'] not in admitted or rel['certainty']!='declared':continue
            edges.append(dict(source=mid,**rel,author=record['proposer'],evidence_ids=list(mapped[mid][0].evidence_ids),attribution='consumer_declared; not independent verification'))
            if rel['kind'] in STRONG:
                if profile is not None and rel['kind']=='motivated_by' and not reason_requested:
                    # A motivation answers "why"; otherwise list it, never drop it silently.
                    withheld.update((mid,rel['target']));continue
                adjacency[mid].add(rel['target']);adjacency[rel['target']].add(mid)
    selected=set(roots);frontier=list(roots);blocked=set()
    # Delivery order (lean packets): each root at its rank, a complement after its root.
    order={mid:float(i) for i,mid in enumerate(roots)}
    while frontier:
        mid=frontier.pop()
        for other in adjacency.get(mid,())-selected:
            if profile is not None and outcomes.get(other)=='different_entity':
                # A declared edge does not carry a record about another entity.
                blocked.add(other);continue
            selected.add(other);frontier.append(other);order[other]=order[mid]+.5
    excluded |= blocked - selected
    if mode=='expanded':selected=admitted
    complements=selected-set(roots);rejected=len(admitted-selected);selected|=important
    edges=[e for e in edges if e['source'] in selected and e['target'] in selected]
    # Verify endpoints again; permission failures are never downgraded to a fallback.
    for mid in selected:
        h,m,r=neural._resolve(principal,brain,mid)
        if m!=mapped[mid][0]:raise ValueError('canonical candidate changed during navigation')
    diagnostic=dict(profile=mode,policy='typed-explicit-context-v1',seed_candidates=len(direct),seed_roots=len(roots),
        seeds_omitted=len(direct)-len(roots),explored_candidates=len(visited),successful_inspections=reads,
        structural_candidates=len(complements),policy_rejected=rejected,navigation_complete=bool(complete),
        index_states=sorted(states),limits=dict(roots=root_limit,nodes_per_root=8,depth=2,fanout=8,total_inspections=32),
        factual_admission=False,_seeds=set(roots),_complements=complements)
    if lean:
        diagnostic['_order']=order
    if profile is not None:
        # Without a profile the packet stays byte-identical to integrated_value.
        counted = {}
        for mid in (literal | associated | set(semantic) | same | typed) & eligible:
            counted[outcomes.get(mid, 'no_context')] = counted.get(outcomes.get(mid, 'no_context'), 0) + 1
        diagnostic['context'] = dict(
            policy='motherboard-entity-context-v2', profile_state='available',
            request_entities=details['surfaces'], candidate_outcomes=dict(sorted(counted.items())),
            excluded_different_entity=sorted(excluded)[:LISTED], excluded_total=len(excluded),
            reason_requested=reason_requested, request_roles=sorted(roles), recency_requested=bool(recency),
            withheld_motivations=sorted(withheld - selected)[:LISTED], withheld_total=len(withheld - selected),
            basis='profile aliases and declared entities; not truth, entailment or sufficiency')
        if details['deictic']:
            diagnostic['context']['deictic'] = details['deictic']
        if details['broad']:
            diagnostic['context']['broad_entities'] = details['broad']
        diagnostic['_context_outcomes'] = outcomes
    if units:
        diagnostic.update(policy='typed-explicit-context-with-lexical-coverage-v1',
                          lexical_units=dict(requested=len(units), represented_in_roots=covered),
                          _representatives=representatives, _direct=direct, _unit_matches=matches)
    return selected,edges,diagnostic
