"""Operational consolidation and associative navigation over canonical revisions.

This is a service of OperationalMemory/Neuron/Motherboard, not another Adapter
or canonical store. Cues are caller-declared; hashes locate candidates, never truth.
"""
import hashlib
import json
import re
import sqlite3
from .operational import PROJECT_RECORD_LIMIT, encoded, text, timestamp
from urdyn._lifecycle import lifecycle

RECIPE = 'operational-canonical-cues-v1'
ROLES = {'decision','rationale','experiment','result','constraint','error','correction','task','goal','component'}
RELATIONS = {'motivated_by','result_of','corrects','completes','depends_on','related_to'}
# A current record that corrects or completes another keeps the other's text
# and author intact; readers see who replaced it instead of a second truth.
SUPERSEDING = {'corrects': 'corrected_by', 'completes': 'completed_by'}


def superseded_marks(records):
    """{target: {'corrected_by'|'completed_by': [{memory_id, author}]}} among `records` ({mid: record})."""
    marks = {}
    for mid, record in records.items():
        for rel in record['organization'].get('relations', ()):
            field = SUPERSEDING.get(rel['kind'])
            if field and rel['target'] in records and rel['target'] != mid:
                marks.setdefault(rel['target'], {}).setdefault(field, []).append(
                    dict(memory_id=mid, author=record['proposer']))
    return marks


def sha(value):
    return hashlib.sha256(value.encode()).hexdigest()


def tokens(value):
    return {word.casefold() for word in re.findall(r'\w+', value) if len(word)>1}


def validate_organization(value, principal, owner):
    if type(value) is not dict or not {'project','role'}<=set(value) or set(value)-{'project','role','status','entities','cues','relations','importance','event_time'}:
        raise ValueError('explicit bounded organization required')
    value=json.loads(encoded(value))
    text(value['project'],'project',128)
    if value.get('event_time') is not None:
        from .neural import _time
        value['event_time']=_time(value['event_time']).isoformat()
    if value['role'] not in ROLES:raise ValueError('unknown information role')
    value.setdefault('status','open');value.setdefault('importance','normal')
    if value['status'] not in {'open','completed','recorded'}:raise ValueError('unknown activity status')
    if value['importance'] not in {'normal','important','critical'}:raise ValueError('unknown explicit importance')
    if value['importance']!='normal' and principal!=owner:raise ValueError('importance requires explicit owner declaration')
    for field in ('entities','cues'):
        value.setdefault(field,[])
        if type(value[field]) is not list or len(value[field])>16:raise ValueError('bounded cue list required')
        for cue in value[field]:text(cue,field,128)
        value[field]=list(dict.fromkeys(value[field]))
    value.setdefault('relations',[])
    if type(value['relations']) is not list or len(value['relations'])>16:raise ValueError('bounded relations required')
    for relation in value['relations']:
        if type(relation) is not dict or set(relation)!={'kind','target','certainty'}:raise ValueError('exact explicit relation required')
        if relation['kind'] not in RELATIONS or relation['certainty'] not in {'declared','hypothesis'}:raise ValueError('unknown relation semantics')
        if type(relation['target']) is not str or not re.fullmatch('[0-9a-f]{32}',relation['target']):raise ValueError('canonical relation target required')
    return value


def index_for(api, handle):
    return api.system.neural_memory(operational=api)._episode_index(handle)


def binding_key(binding):
    return sha(encoded([binding.owner,binding.scope,binding.kind]))


def tables(db):
    db.execute('CREATE TABLE IF NOT EXISTS operational_incoming (binding TEXT NOT NULL,project TEXT NOT NULL,source TEXT NOT NULL,target TEXT NOT NULL,kind TEXT NOT NULL,certainty TEXT NOT NULL,ordinal INTEGER NOT NULL,PRIMARY KEY(source,ordinal))')
    db.execute('CREATE INDEX IF NOT EXISTS incoming_target ON operational_incoming(binding,project,target)')
    db.execute('CREATE TABLE IF NOT EXISTS operational_navigation (memory_id TEXT PRIMARY KEY,binding TEXT NOT NULL,project TEXT NOT NULL,digest TEXT NOT NULL,payload TEXT NOT NULL,checksum TEXT NOT NULL)')
    db.execute('CREATE INDEX IF NOT EXISTS navigation_project ON operational_navigation(binding,project)')
    db.execute('CREATE TABLE IF NOT EXISTS operational_cues (binding TEXT NOT NULL,project TEXT NOT NULL,cue TEXT NOT NULL,memory_id TEXT NOT NULL,start INTEGER NOT NULL,end INTEGER NOT NULL,PRIMARY KEY(binding,project,cue,memory_id,start))')
    db.execute('CREATE TABLE IF NOT EXISTS navigation_progress (binding TEXT PRIMARY KEY,cursor INTEGER NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS navigation_integrity (binding TEXT PRIMARY KEY,expected_rows INTEGER NOT NULL,checksum TEXT)')
    if 'checksum' not in {r[1] for r in db.execute('PRAGMA table_info(navigation_integrity)')}:
        db.execute('ALTER TABLE navigation_integrity ADD COLUMN checksum TEXT')


SEAL_VERSION='v2:'


def navigation_seal(db,binding,stored=None):
    """Detect missing/misrouted metadata, including before a later publication.

    This scans compact derived metadata, not canonical values. Its linear cost
    is explicit; it is an accidental-corruption check, not authentication.

    The seal covers each row's id, project, canonical digest and payload
    checksum, not the payload itself: every reader checks a row's payload
    against its checksum before using it, so a changed payload is caught there
    and a changed checksum here. Reading payloads only to hash them made the
    seal cost grow with their size on every write and every search.
    `stored` is the seal kept in the index: one written before this version
    is checked the way it was computed.
    """
    digest=hashlib.sha256();count=0
    if stored is not None and not str(stored).startswith(SEAL_VERSION):
        for row in db.execute('SELECT memory_id,project,digest,payload,checksum FROM operational_navigation WHERE binding=? ORDER BY memory_id',(binding,)):
            digest.update(encoded(row).encode());count+=1
        return count,digest.hexdigest()
    # One line per row; the fields are fixed-length hex text, so the line
    # needs no further encoding (a value of another type changes the line).
    for row in db.execute("SELECT memory_id||' '||project||' '||digest||' '||checksum||char(10) FROM operational_navigation WHERE binding=? ORDER BY memory_id",(binding,)):
        digest.update((row[0] if row[0] is not None else '\x00').encode());count+=1
    return count,SEAL_VERSION+digest.hexdigest()


def projection(memory, record):
    """Index metadata and offsets only; no canonical value/text replica."""
    org=record['organization'];literal=encoded(org)
    start=memory.content.index('"organization":')+len('"organization":')
    if memory.content[start:start+len(literal)]!=literal:raise ValueError('canonical organization encoding required')
    spans=[]
    for field in ('project','role','entities','cues'):
        needle=encoded(field)+':';position=start+literal.index(needle)+len(needle)
        values=org[field] if isinstance(org[field],list) else [org[field]]
        for value in values:
            a=memory.content.index(encoded(value),position);b=a+len(encoded(value));position=b
            spans.append(dict(field=field,start=a,end=b))
    cue_hashes=[]
    for span in spans:
        for token in sorted(tokens(json.loads(memory.content[span['start']:span['end']]))):
            cue_hashes.append([sha(token),span['start'],span['end']])
    return dict(recipe=RECIPE,spans=spans,cue_hashes=cue_hashes,
                importance=org['importance'],required=record['required'],relations=org['relations'],support_ids=record['support_ids'])


def publish(api, handle, binding, memory, record):
    payload=encoded(projection(memory,record));bk=binding_key(binding);pk=sha(record['organization']['project'])
    with index_for(api,handle).connect(write=True) as db:
        tables(db)
        previous=db.execute('SELECT expected_rows,checksum FROM navigation_integrity WHERE binding=?',(bk,)).fetchone()
        if previous is not None and tuple(previous)!=navigation_seal(db,bk,previous[1]):
            # Do not bless an earlier gap by resealing only a new row. Rebuild
            # the contiguous prefix; reads inspect the still-uncovered suffix.
            db.execute('DELETE FROM navigation_progress WHERE binding=?',(bk,))
        db.execute('INSERT OR REPLACE INTO operational_navigation VALUES (?,?,?,?,?,?)',
                   (memory.memory_id,bk,pk,sha(memory.content),payload,sha(payload)))
        if memory.supersedes:
            # The revision this one replaces is no longer current: its rows would
            # only take room in the project's bound (see candidates).
            db.execute('DELETE FROM operational_navigation WHERE memory_id=? AND binding=?',(memory.supersedes,bk))
            db.execute('DELETE FROM operational_incoming WHERE source=? AND binding=?',(memory.supersedes,bk))
            db.execute('DELETE FROM operational_cues WHERE memory_id=? AND binding=?',(memory.supersedes,bk))
        db.execute('DELETE FROM operational_incoming WHERE source=?',(memory.memory_id,))
        relations=record['organization']['relations']+[dict(kind='depends_on',target=mid,certainty='declared') for mid in record['support_ids']]
        db.executemany('INSERT INTO operational_incoming VALUES (?,?,?,?,?,?,?)',
            [(bk,pk,memory.memory_id,r['target'],r['kind'],r['certainty'],i) for i,r in enumerate(relations)])
        db.execute('DELETE FROM operational_cues WHERE memory_id=?',(memory.memory_id,))
        for span in json.loads(payload)['spans']:
            value=json.loads(memory.content[span['start']:span['end']])
            for token in sorted(tokens(value)):
                db.execute('INSERT OR IGNORE INTO operational_cues VALUES (?,?,?,?,?,?)',
                           (bk,pk,sha(token),memory.memory_id,span['start'],span['end']))
        count,checksum=navigation_seal(db,bk)
        db.execute('INSERT OR REPLACE INTO navigation_integrity VALUES (?,?,?)',(bk,count,checksum))


def resolve(api,handle,binding,mid,project=None):
    return _admit(api,handle,binding,handle.get_memory(mid),project)


def resolve_many(api,handle,binding,mids,project=None):
    """`resolve` for several ids with batched canonical reads: {mid: pair or None}."""
    mids=list(dict.fromkeys(mids));found={}
    step=handle.MAX_MEMORIES_PER_READ
    for start in range(0,len(mids),step):
        for mid,memory in handle.get_memories(mids[start:start+step]).items():
            found[mid]=_admit(api,handle,binding,memory,project)
    return found


def _admit(api,handle,binding,memory,project):
    if memory is None:return None
    try:record=json.loads(memory.content)
    except (TypeError,ValueError):return None
    if type(record) is not dict or record.get('schema')!='urdyn-operational-v1':return None
    if (record.get('owner'),record.get('scope'),record.get('brain_kind'))!=(binding.owner,binding.scope,binding.kind):return None
    record=api._decode(memory,handle,binding)
    if record['status']!='active' or not record.get('organization'):return None
    org=record['organization']
    validate_organization(org,record['proposer'],binding.owner)
    if project is not None and org['project']!=project:return None
    if record['expires_at'] and timestamp(record['expires_at'])<=api.clock():return None
    return memory,record


def _live(api,handle,binding,project):
    """`resolve` over the live view of current records: (view, mid -> pair or None).

    Same admission as `_admit`, without rereading or redecoding canonical
    storage: the view holds the binding's current records as read and
    validated from it (see operational_view).
    """
    view=api._view(handle,binding)
    live={m.memory_id:(m,r) for m,r in view.current(api,handle,binding,check_keys=False)}
    def admit(mid):
        pair=live.get(mid)
        if pair is None:return None
        memory,record=pair
        if record['status']!='active' or not record.get('organization'):return None
        view.derive(mid,'organization',lambda:validate_organization(record['organization'],record['proposer'],binding.owner))
        if project is not None and record['organization']['project']!=project:return None
        if record['expires_at'] and timestamp(record['expires_at'])<=api.clock():return None
        return pair
    return view,admit,live


def rebuild_page(api,principal,brain,owner,*,after=None,limit=64):
    handle,binding=api._open(principal,brain,owner,'write')
    api._open(principal,brain,owner,'read')
    with lifecycle(handle.path):
        index=index_for(api,handle);bk=binding_key(binding)
        with index.connect(write=True) as db:
            tables(db);row=db.execute('SELECT cursor FROM navigation_progress WHERE binding=?',(bk,)).fetchone()
            cursor=row[0] if row and after is None else 0 if after is None else after
        rows=handle.memory_refs(after=cursor,limit=limit);prepared=0
        pairs=resolve_many(api,handle,binding,[mid for _,mid,_,_,_,_,old in rows if not old])
        for _,mid,_,_,_,_,old in rows:
            if old:continue
            pair=pairs[mid]
            if pair:
                api.system.security.require(principal,brain,'write')
                publish(api,handle,binding,*pair);prepared+=1
        api._open(principal,brain,owner,'write')
        api._open(principal,brain,owner,'read')
        next_cursor=rows[-1][0] if rows else cursor
        # Holding the canonical lifecycle lock serializes cooperating builders.
        with index.connect(write=True) as db:
            row=db.execute('SELECT cursor FROM navigation_progress WHERE binding=?',(bk,)).fetchone()
            if cursor==(row[0] if row else 0):
                db.execute('INSERT OR REPLACE INTO navigation_progress VALUES (?,?)',(bk,next_cursor))
        return dict(prepared=prepared,next_cursor=next_cursor,page_full=len(rows)==limit)


def candidates(api,handle,binding,project,task,scan_limit,mode):
    """Navigate project map, then inspect only uncovered canonical suffix pages."""
    index=index_for(api,handle);bk=binding_key(binding);pk=sha(project)
    mapped={};cursor=0;state='persisted_validated';cue_ids=set();hints={}
    view,admit,live=_live(api,handle,binding,project)
    def projected(pair):
        return view.derive(pair[0].memory_id,'projection',lambda:encoded(projection(*pair)))
    # A payload's sha and decoding depend on its text only, so rows whose text
    # the last search already hashed and decoded are not done again. Bounded:
    # only the rows of the latest search are kept.
    known,seen=view.parsed,{}
    def parsed(payload):
        if payload not in seen:
            seen[payload]=known.get(payload) or (sha(payload),json.loads(payload))
        return seen[payload]
    try:
        with index.connect() as db:
            row=db.execute('SELECT cursor FROM navigation_progress WHERE binding=?',(bk,)).fetchone()
            cursor=row[0] if row else 0
            if type(cursor) is not int or not 0<=cursor<=2**63-1:raise ValueError('invalid navigation watermark')
            seal=db.execute('SELECT expected_rows,checksum FROM navigation_integrity WHERE binding=?',(bk,)).fetchone()
            if seal is None or tuple(seal)!=navigation_seal(db,bk,seal[1]):raise ValueError('incomplete navigation map')
            # Rows of revisions that are no longer current (indexes written before
            # revisions replaced their predecessor's rows) do not count against
            # the bound: it limits the project's current records.
            rows=[row for row in db.execute('SELECT memory_id,digest,payload,checksum FROM operational_navigation WHERE binding=? AND project=? ORDER BY memory_id', (bk,pk)) if row[0] in live]
            for token in tokens(task):
                cue_ids.update(r[0] for r in db.execute('SELECT memory_id FROM operational_cues WHERE binding=? AND project=? AND cue=?', (bk,pk,sha(token))) if r[0] in live)
        if len(rows)>scan_limit:return {},set(),state,False
        for mid,digest,payload,checksum in rows:
            digest_of,hint=parsed(payload)
            if digest_of!=checksum:raise ValueError('invalid map checksum')
            if hint['recipe']!=RECIPE:raise ValueError('incompatible map recipe')
            hints[mid]=hint
        query_hashes={sha(token) for token in tokens(task)}
        expected={mid for mid,hint in hints.items() if any(c[0] in query_hashes for c in hint['cue_hashes'])}
        if cue_ids!=expected:raise ValueError('incomplete cue postings')
        wanted=set(hints)
        if task and mode=='associative':
            wanted=expected|{mid for mid,h in hints.items() if h['importance']!='normal' or h['required']}
            reverse={}
            for mid,hint in hints.items():
                for target in [r['target'] for r in hint['relations']]+hint['support_ids']:reverse.setdefault(target,set()).add(mid)
            frontier=list(wanted)
            while frontier and len(wanted)<=256:
                mid=frontier.pop()
                neighbors={r['target'] for r in hints[mid]['relations']}|set(hints[mid]['support_ids'])|reverse.get(mid,set())
                for other in neighbors & hints.keys()-wanted:wanted.add(other);frontier.append(other)
            if len(wanted)>256:return {},set(),state,False
        for mid,digest,payload,checksum in rows:
            if mid not in wanted:continue
            pair=admit(mid)
            if pair is None:continue
            # Equal canonical encodings mean equal projections; any other
            # payload is compared as data, as before.
            stored=projected(pair)
            content_sha=view.derive(mid,'content_sha',lambda:sha(pair[0].content))
            if parsed(payload)[0]!=checksum or content_sha!=digest or (payload!=stored and json.loads(payload)!=json.loads(stored)):
                raise ValueError('invalid navigation projection')
            mapped[mid]=pair
        view.parsed=seen
    except (OSError,ValueError,KeyError,TypeError,IndexError,sqlite3.DatabaseError):
        mapped={};cue_ids=set();cursor=0;state='canonical_fallback'
    remaining=scan_limit;exhaustive=False
    while remaining:
        rows=handle.memory_refs(after=cursor,limit=min(64,remaining));remaining-=len(rows)
        for _,mid,_,_,_,_,old in rows:
            if old:continue
            pair=admit(mid)
            if pair:mapped[mid]=pair
        if not rows or len(rows)<min(64,remaining+len(rows)):
            exhaustive=True;break
        cursor=rows[-1][0]
    # Re-derive admitted cue matches from canonical spans. A corrupt cue posting
    # can add work but cannot add an unsupported match or relational fact.
    query=tokens(task)
    def cue_tokens(pair):
        content=pair[0].content
        return view.derive(pair[0].memory_id,'cue_tokens',lambda:frozenset().union(
            *(tokens(json.loads(content[s['start']:s['end']])) for s in json.loads(projected(pair))['spans'])))
    cue_ids={mid for mid,pair in mapped.items() if query & cue_tokens(pair)}
    return mapped,cue_ids,state,exhaustive


def compact_item(item):
    """Keep canonical values and meaningful qualifiers; omit empty metadata."""
    for field in ('entities', 'event_time', 'supersedes', 'supporting_evidence_ids',
                  'conditions', 'unresolved_conditions', 'support_issues',
                  'conflicts_with', 'relation_incomplete'):
        if not item[field]:
            del item[field]
    if item['importance']['declared'] == 'normal':
        del item['importance']
    relevance = item['relevance']
    if 'navigation' in relevance:
        del relevance['navigation']['basis']
    if relevance.get('semantic', {}).get('score') is None:
        relevance.pop('semantic', None)
    else:
        del relevance['semantic']['status']


# Lean packets (agent-facing integrated context): more records, less metadata.
# Measured: a compact record is ~1000 JSON characters for ~300 of value, and a
# 6600 packet held 0-4 records with half its budget unused because selection
# stopped at ROOT_LIMIT roots. Lean keeps what an agent needs to use a record
# and to know how far to trust it; provenance stays one memory_read away.
LEAN_ROOT_LIMIT = 12
# Candidate floor per encoder family for lean packets (filled in rank order, so a
# weaker cosine can enter and still fall behind stronger records). Measured on
# the work Brain, key records delivered of 140 at floors 0.45/0.35/0.30:
# MiniLM 104/106/104, EmbeddingGemma 107/111/117 (mbctx-20261202 keytrace).
LEAN_SEMANTIC_FLOORS = {'minilm': 0.35, 'embeddinggemma': 0.30}
LEAN_SEMANTIC_FLOOR = min(LEAN_SEMANTIC_FLOORS.values())  # requested; each family then keeps its own


def lean_floor(diagnostic):
    """The lean floor of the family that encoded this Brain's token index."""
    from urdyn._semantic import is_gemma_model
    model = (diagnostic or {}).get('encoder_model') or ''
    return LEAN_SEMANTIC_FLOORS['embeddinggemma' if is_gemma_model(model) else 'minilm']
LEAN_FIELDS = ('memory_id', 'role', 'status', 'value', 'entities', 'event_time', 'epistemic_state',
               'importance', 'applicability', 'unresolved_conditions', 'support_issues', 'conflicts_with',
               'relation_incomplete', 'supersedes')


def lean_item(item):
    """Strip a compact item to what an agent acts on; ids open the full record."""
    score = (item.get('relevance') or {}).get('semantic', {}).get('score')
    for field in list(item):
        if field not in LEAN_FIELDS:
            del item[field]
    if item.get('applicability') == 'conditions_established_not_truth':
        del item['applicability']  # the default; 'not_established' stays visible
    if item.get('epistemic_state') == 'user_asserted':
        del item['epistemic_state']  # the default for declared records
    if score is not None:
        item['similarity'] = round(score, 2)


def wire_size(without_used):
    """Include the decimal width of the self-reported JSON character count."""
    size = without_used + 1
    while size != without_used + len(str(size)):
        size = without_used + len(str(size))
    return size


def complementary_edges(items, edges, navigation):
    """Offer one directly connected complement per admitted seed."""
    from .retrieval_navigation import STRONG

    rank = {item['memory_id']: index for index, item in enumerate(items)}
    by_seed = {}
    for edge in edges:
        if edge['kind'] not in STRONG or edge['certainty'] != 'declared':
            continue
        source, target = edge['source'], edge['target']
        for seed, other in ((source, target), (target, source)):
            if seed in rank and other in rank and seed in navigation['_seeds'] and other in navigation['_complements']:
                by_seed.setdefault(seed, []).append((other, edge))
    for options in by_seed.values():
        options.sort(key=lambda option: rank[option[0]])
    return by_seed


def project_context(board,principal,brain,owner,scope,project,api,*,task='',budget=16000,mode='union',tags=(),scan_limit=PROJECT_RECORD_LIMIT,context_format='full'):
    if api.system is not board:raise ValueError('same Motherboard required')
    handle,binding=api._open(principal,brain,owner,'read')
    if binding.scope!=scope:
        from . import AccessDenied
        raise AccessDenied('scope mismatch')
    text(project,'project',128)
    if type(task) is not str or len(task)>2048:raise ValueError('bounded task required')
    if mode not in {'union','lexical','associative','semantic','hybrid','expanded','integrated','integrated_value','integrated_context'} or type(budget) is not int or not 1024<=budget<=32768:raise ValueError('invalid reconstruction controls')
    if type(scan_limit) is not int or not 1<=scan_limit<=PROJECT_RECORD_LIMIT:raise ValueError('invalid navigation bound')
    if context_format not in ('full', 'compact', 'lean'):
        raise ValueError('invalid project context format')
    if not isinstance(tags,(list,tuple)) or len(tags)>32:raise ValueError('bounded host conditions required')
    for tag in tags:text(tag,'tag',64)
    semantic={};semantic_diagnostic=None;initial={}
    if mode in {'semantic','hybrid','expanded','integrated','integrated_value','integrated_context'}:
        semantic_diagnostic=dict(state='not_requested',index_coverage_complete=True,reason='project inventory without query',semantic_status='similarity_only')
        if task:
            with lifecycle(handle.path):
                initial,_,_,_=candidates(api,handle,binding,project,task,scan_limit,mode)
            # No canonical lifecycle or SQL connection held while loading or
            # running the existing encoder. Revalidate the pool before emission.
            semantic_options = {'value_windows': True} if mode in ('integrated_value', 'integrated_context') else {}
            # With a Motherboard profile, personal names leave the similarity
            # query: identity is the entity gate's job, not MiniLM's.
            profile = getattr(board, 'profile', None) if mode == 'integrated_context' else None
            semantic_task = (profile.mask(task) or task) if profile is not None else task
            if context_format == 'lean' and LEAN_SEMANTIC_FLOOR is not None:
                # Lean packets are filled in rank order, so a weaker cosine can
                # enter as a candidate and still fall behind stronger records.
                semantic_options['minimum_score'] = LEAN_SEMANTIC_FLOOR
            semantic,semantic_diagnostic=board.semantic_engine.project_candidates(
                board,principal,brain,semantic_task,list(initial),api,**semantic_options)
            if semantic_task != task:
                semantic_diagnostic = dict(semantic_diagnostic, query_masked='person_names')
            if 'minimum_score' in semantic_options:
                floor = lean_floor(semantic_diagnostic)
                semantic = {mid: score for mid, score in semantic.items() if score >= floor}
                semantic_diagnostic = dict(semantic_diagnostic, minimum_score=floor)
    with lifecycle(handle.path):
        mapped,associated,state,complete=candidates(api,handle,binding,project,task,scan_limit,mode)
        derive=api._view(handle,binding).derive
        asked=tokens(task)
        lexical={mid for mid,(m,r) in mapped.items() if asked&derive(mid,'value_tokens',lambda r=r:frozenset(tokens(encoded(r['value']))))}
        if semantic_diagnostic is not None and task:
            unchanged={mid for mid in mapped if mid in initial and mapped[mid][0]==initial[mid][0]}
            semantic={mid:score for mid,score in semantic.items() if mid in unchanged}
            if set(unchanged)!=set(initial) or set(unchanged)!=set(mapped):
                semantic_diagnostic=dict(semantic_diagnostic,index_coverage_complete=False,pool_changed=True)
        fallback=bool(semantic_diagnostic is not None and task and not semantic_diagnostic['index_coverage_complete'])
        selected=set(mapped) if not task else lexical if mode=='lexical' else associated if mode=='associative' else set(semantic) if mode=='semantic' and not fallback else lexical|associated|set(semantic)
        important={mid for mid,(_,r) in mapped.items() if r['organization']['importance']!='normal' or r['required']}
        selected|=important
        navigation=None
        if mode in {'expanded','integrated','integrated_value','integrated_context'} and task:
            from .retrieval_navigation import compose
            selected,planned_edges,navigation=compose(board.neural_memory(operational=api),principal,brain,
                mapped,task,associated,semantic,important,mode,
                **({'root_limit':LEAN_ROOT_LIMIT} if context_format=='lean' else {}))
            if not navigation['navigation_complete']:complete=False
        # Traverse declared/hypothesized edges with a strict node bound, not
        # all-pairs semantic comparisons. Direction is preserved in the packet.
        frontier=[] if navigation is not None else list(selected);missing=set();edges=planned_edges if navigation is not None else [];seen=set();incoming={}
        if navigation is not None:
            missing={mid for mid in selected if any(r['target'] not in mapped for r in mapped[mid][1]['organization']['relations']) or any(t not in mapped for t in mapped[mid][1]['support_ids'])}
        for mid,(_,record) in (() if navigation is not None else mapped.items()):
            for target in [r['target'] for r in record['organization']['relations']]+record['support_ids']:incoming.setdefault(target,set()).add(mid)
        while frontier and len(seen)<256:
            mid=frontier.pop(0)
            if mid in seen:continue
            seen.add(mid)
            record=mapped[mid][1]
            links=record['organization']['relations']+[dict(kind='depends_on',target=t,certainty='declared') for t in record['support_ids']]
            for rel in links:
                target=rel['target']
                if target not in mapped:missing.add(mid);continue
                edges.append(dict(source=mid,**rel,author=record['proposer'],evidence_ids=list(mapped[mid][0].evidence_ids),
                                  attribution='consumer_declared; not independent verification'))
                if target not in selected:selected.add(target);frontier.append(target)
            # Incoming relations connect a rationale/result cue back to its
            # decision/experiment. Only exact canonical endpoints are followed.
            for other in incoming.get(mid,()):
                if other not in selected:
                    selected.add(other);frontier.append(other)
        if frontier:complete=False
        marks=superseded_marks({mid:record for mid,(_,record) in mapped.items()})
        for target in [mid for mid in selected if mid in marks]:
            # what replaced a selected record is delivered with it
            selected|={m['memory_id'] for ms in marks[target].values() for m in ms}
        current={mid:pair for mid,pair in mapped.items()}
        conflicts=api._conflict_map(handle,set(current));items=[];excluded=0
        for mid in sorted(selected):
            memory,record=mapped[mid];org=record['organization']
            # Reviewed experience has the existing stronger admission gate.
            if record['category']=='experience':
                packet=api.packet(principal,brain,owner,record['key'],tags=tags,budget=32768)
                if mid not in {i['memory_id'] for i in packet['items']}:excluded+=1;continue
            issues=api._support_issues(record['support_ids'],current,api.clock(),tags=tags,conflicts=conflicts)
            if navigation is not None:
                issues=[i for i in issues if i.get('support_id') in current]
                if any(mid not in current for mid in record['support_ids']):issues.append(dict(reason='support_unavailable_in_project'))
            conditions=sorted(set(record['conditions'])-set(tags))
            item=dict(memory_id=mid,record_id=record['record_id'],version=record['version'],category=record['category'],
                      role=org['role'],status=org['status'],value=record['value'],origin=record['origin'],
                      author=record['proposer'],entities=org['entities'],event_time=org.get('event_time'),
                      epistemic_state=memory.epistemic_state,evidence_ids=list(memory.evidence_ids),
                      supporting_evidence_ids=list(memory.supporting_evidence_ids),recorded_at=memory.recorded_at.isoformat(),
                      supersedes=memory.supersedes,importance=dict(declared=org['importance'],actor=record['proposer'] if org['importance']!='normal' else None,estimated=None),
                      relevance=dict(lexical=mid in lexical,associative=mid in associated),
                      conditions=record['conditions'],unresolved_conditions=conditions,support_issues=issues,
                      conflicts_with=sorted(conflicts.get(mid,())),relation_incomplete=mid in missing,
                      applicability='not_established' if conditions or issues or mid in missing else 'conditions_established_not_truth',
                      canonical_sha256=sha(memory.content),**marks.get(mid,{}))
            if context_format == 'full':
                item['cue_spans'] = projection(memory,record)['spans']
            items.append(item)
            if navigation is not None:item['relevance']['navigation']=dict(seed=mid in navigation['_seeds'],complement=mid in navigation['_complements'],basis='explicit_structural_context; not factual support')
            if navigation is not None and '_context_outcomes' in navigation:item['relevance']['context']=navigation['_context_outcomes'].get(mid,'not_assessed')
        if semantic_diagnostic is not None:
            for item in items:item['relevance']['semantic']=dict(score=semantic.get(item['memory_id']),status='similarity_only')
            items.sort(key=lambda i:(i['memory_id'] not in important,-(int(i['memory_id'] in lexical)+int(i['memory_id'] in associated)+semantic.get(i['memory_id'],0)),i['record_id']))
        else:items.sort(key=lambda i:(i['memory_id'] not in important,-int(i['relevance']['lexical'] or i['relevance']['associative']),i['record_id']))
        if navigation and '_order' in navigation:
            # Lean packets: rank order, so the budget drops the weakest records.
            order = navigation['_order']
            items.sort(key=lambda i: (i['memory_id'] not in important, order.get(i['memory_id'], len(order)), i['record_id']))
        representatives = navigation.get('_representatives', ()) if navigation else ()
        coverage = navigation.get('lexical_units') if navigation else None
        if representatives:
            rank = {mid: index for index, mid in enumerate(representatives)}
            complements = navigation['_complements']
            items.sort(key=lambda item: (
                item['memory_id'] not in important,
                rank.get(item['memory_id'], len(rank) + (item['memory_id'] not in complements)),
            ))
        result=dict(contract_version='urdyn-project-context-experimental-v1',brain_id=handle.urdyn_id,owner=owner,scope=scope,project=project,
                    items=[],relations=[],omitted=0,important_omitted=0,context_insufficient=bool(missing) or not complete,
                    navigation_state=state,navigation_complete=complete,composition_complete=True,
                    excluded=excluded,factual_admission=False,sufficiency='not_verified',informational_completeness='not_assessed',
                    coverage_basis='explicitly organized operational records only',task_status='not_requested' if not task else 'candidates_only' if lexical or associated or semantic else 'no_matching_candidates',
                    important_coverage='admitted_organized_records_only' if complete else 'not_assessed_due_to_navigation_limit',
                    mode=mode,used=0,budget=budget)
        if semantic_diagnostic is not None:
            result['semantic_retrieval']=dict(semantic_diagnostic,fallback_used=fallback,seed_candidates=len(semantic))
        if navigation is not None:
            result['navigation_retrieval']={k:v for k,v in navigation.items() if not k.startswith('_')}
            result['task_status']='candidates_only' if navigation['_seeds'] else 'no_matching_candidates'
        if coverage is not None:
            coverage['represented_in_delivery'] = coverage['requested']
        if context_format in ('compact', 'lean'):
            result['contract_version'] = ('urdyn-project-context-compact-v1' if context_format == 'compact'
                                          else 'urdyn-project-context-lean-v1')
            for field in ('coverage_basis', 'informational_completeness'):
                del result[field]
            for diagnostic, fields in (
                ('semantic_retrieval', ('semantic_status', 'fallback', 'factual_admission')),
                ('navigation_retrieval', ('limits', 'factual_admission')),
            ):
                if diagnostic in result:
                    for field in fields:
                        result[diagnostic].pop(field, None)
            for item in items:
                compact_item(item)
                if context_format == 'lean':
                    lean_item(item)
            # A relation borrows the provenance of its included source item.
            edges = [{field: edge[field] for field in ('source', 'target', 'kind', 'certainty')}
                     for edge in edges]
        # Reserve worst-case counters before whole-item allocation.
        result.update(omitted=len(items),important_omitted=len(important),composition_complete=False,context_insufficient=True)
        without_used = len(encoded(result)) - 1
        by_id = {item['memory_id']: item for item in items}
        item_lengths = {mid: len(encoded(item)) for mid, item in by_id.items()}
        admitted = set()
        paired_edges = set()
        # Full context keeps its existing ordered allocation. Compact integrated
        # context can admit a declared bridge and one complement with its seed.
        pairings = (complementary_edges(items, edges, navigation)
                    if context_format in ('compact', 'lean') and mode in ('integrated', 'integrated_value', 'integrated_context') and navigation and not representatives
                    else {})
        for item in items:
            mid = item['memory_id']
            if mid in admitted:
                continue
            delta = item_lengths[mid] + bool(admitted)
            if wire_size(without_used + delta) > budget:
                continue
            result['items'].append(item)
            admitted.add(mid)
            without_used += delta
            if mid in important:
                continue
            for other, edge in pairings.get(mid, ()):
                if other in admitted:
                    break
                if other in important:
                    continue
                delta = item_lengths[other] + 1 + len(encoded(edge)) + bool(result['relations'])
                if wire_size(without_used + delta) <= budget:
                    result['items'].append(by_id[other])
                    result['relations'].append(edge)
                    paired_edges.add(id(edge))
                    admitted.add(other)
                    without_used += delta
                    break
        for edge in edges:
            if edge['source'] in admitted and edge['target'] in admitted and id(edge) not in paired_edges:
                delta = len(encoded(edge)) + bool(result['relations'])
                if wire_size(without_used + delta) <= budget:
                    result['relations'].append(edge)
                    without_used += delta
        lost_edges=len(result['relations'])!=len(edges)
        unit_gap = False
        if coverage is not None:
            matches = navigation['_unit_matches']
            delivered_units = set().union(*(matches[mid] for mid in admitted if mid in matches))
            coverage['represented_in_delivery'] = len(delivered_units)
            unit_gap = coverage['represented_in_delivery'] < coverage['requested']
        result.update(omitted=len(items)-len(admitted),important_omitted=len(important-admitted),
                      composition_complete=len(items)==len(admitted) and not lost_edges,
                      context_insufficient=unit_gap or bool(missing) or not complete or bool(len(items)-len(admitted)) or lost_edges or any(i.get('support_issues') or i.get('unresolved_conditions') for i in result['items']) or semantic_diagnostic is not None and not semantic_diagnostic['index_coverage_complete'])
        result['used'] = wire_size(len(encoded(result)) - 1)
        if result['used']>budget:raise ValueError('budget cannot fit context envelope')
        again=resolve_many(api,handle,binding,selected,project)
        for mid in selected:
            if again[mid]!=mapped[mid]:raise ValueError('canonical revision changed during assembly')
        api._open(principal,brain,owner,'read')
        return result


def prepare_semantic_page(board,principal,brain,owner,scope,project,api,*,after=0,limit=64,max_jobs=64,value_windows=False):
    """Explicit host maintenance, no model download or unscoped queue processing."""
    if api.system is not board:raise ValueError('same Motherboard required')
    if type(limit) is not int or not 1<=limit<=64 or type(max_jobs) is not int or not limit<=max_jobs<=64:raise ValueError('job capacity must cover the bounded reference page')
    handle,binding=api._open(principal,brain,owner,'write')
    if scope!=binding.scope:
        from . import AccessDenied
        raise AccessDenied('scope mismatch')
    text(project,'project',128);board.security.require(principal,brain,'token_maintain')
    rows=handle.memory_refs(after=after,limit=limit);ids=[]
    if type(value_windows) is not bool:raise ValueError('boolean value_windows required')
    options = {'value_windows': True} if value_windows else {}
    service=board.semantic_engine.project_token_index(board,api,**options)
    for _,mid,_,_,_,_,old in rows:
        if not old and resolve(api,handle,binding,mid,project):
            service.enqueue(principal,brain,dict(memory_id=mid));ids.append(mid)
    result=service.process_jobs(principal,brain,max_jobs=max_jobs,retry_deferred=True,memory_ids=ids)
    api._open(principal,brain,owner,'read');board.security.require(principal,brain,'token_maintain')
    return dict(result,next_cursor=rows[-1][0] if rows else after,page_full=len(rows)==limit,scheduled=len(ids),coverage='only this authorized reference page; inspect query diagnostics')


OVERVIEW_ITEMS = 8


def project_overview(board, principal, brain, owner, scope, project, api, *, budget=12000, scan_limit=PROJECT_RECORD_LIMIT):
    """Map of a project for an agent starting a session: a map, not an answer.

    Areas come from Motherboard entities (or declared entity names without a
    profile), each with its size and latest record; plus the rules and
    corrections in force, open tasks, recent decisions and results. Records
    corrected or completed by another current record are not listed. Records are read through the same authorized
    project pool as project_context; experience keeps its own gate and is
    not listed.
    """
    from .retrieval_navigation import _value_text
    if api.system is not board:
        raise ValueError('same Motherboard required')
    handle, binding = api._open(principal, brain, owner, 'read')
    if binding.scope != scope:
        from . import AccessDenied
        raise AccessDenied('scope mismatch')
    text(project, 'project', 128)
    if type(budget) is not int or not 1024 <= budget <= 32768:
        raise ValueError('invalid overview budget')
    with lifecycle(handle.path):
        mapped, _, state, complete = candidates(api, handle, binding, project, '', scan_limit, 'integrated_value')
    pool = {mid: record for mid, (_, record) in mapped.items() if record['category'] != 'experience'}
    recorded = {mid: memory.recorded_at.isoformat() for mid, (memory, _) in mapped.items()}
    replaced = set(superseded_marks(pool))
    profile = getattr(board, 'profile', None)

    def when(mid):
        # declared event time first, then recording time: never the random id
        return (pool[mid]['organization'].get('event_time') or '', recorded.get(mid, ''))

    def brief(mid, limit=180):
        record = pool[mid]
        value = _value_text(record['value'])
        return dict(memory_id=mid, key=record['key'], role=record['organization']['role'],
                    event_time=record['organization'].get('event_time'),
                    text=value if len(value) <= limit else value[:limit - 1].rstrip() + '…')

    areas = {}
    known = {}
    if profile is not None:
        from .entity_index import EntityIndex
        from .retrieval_navigation import record_entities
        snap = profile.snapshot()
        index = EntityIndex(getattr(board, 'archive_root', None), handle.urdyn_id)
        known = index.lookup(snap['key'], list(pool))
        fresh = {mid: record_entities(profile, snap, r['value'], r['organization'])
                 for mid, r in pool.items() if mid not in known}
        index.store(snap['key'], fresh)
        known.update(fresh)
    for mid, record in pool.items():
        names = set()
        if profile is not None:
            names = {(e, profile.name(e), profile.kind(e)) for e in known[mid][1]}
        else:
            names = {(name, name, None) for name in record['organization'].get('entities', ())}
        for key, name, kind in names:
            area = areas.setdefault(key, dict(name=name, kind=kind, ids=[]))
            area['ids'].append(mid)
    ranked = sorted(areas.items(), key=lambda item: (-len(item[1]['ids']), item[1]['name'] or ''))
    roles = {}
    for record in pool.values():
        roles[record['organization']['role']] = roles.get(record['organization']['role'], 0) + 1

    def latest(ids, count):
        return sorted(ids, key=lambda mid: (when(mid), mid), reverse=True)[:count]

    # Corrected or completed records stay readable through memory_search, but a
    # map of what is current does not list them.
    by_role = lambda role: [mid for mid, r in pool.items() if r['organization']['role'] == role and mid not in replaced]
    tasks = [mid for mid in by_role('task') if pool[mid]['organization'].get('status') != 'completed']
    result = dict(contract_version='urdyn-project-overview-experimental-v1', brain_id=handle.urdyn_id,
                  project=project, memories=len(pool), roles=dict(sorted(roles.items())),
                  navigation_state=state, navigation_complete=complete, factual_admission=False,
                  basis='organized records and Motherboard entities; a map to plan memory_search, not an answer',
                  usage='Ask memory_search with the area names below: they are how this user names things.')
    if profile is not None:
        subject = profile.subject()
        registered = profile.brain(handle.urdyn_id) or {}
        result['subject'] = dict(name=profile.name(subject), kind=profile.subject_kind) if subject else None
        result['brain'] = dict(label=registered.get('label'),
                               host=profile.name(registered['host']) if registered.get('host') else None)
    sections = dict(
        areas=[dict(name=a['name'], kind=a['kind'], memories=len(a['ids']),
                    latest=brief(latest([m for m in a['ids'] if m not in replaced] or a['ids'], 1)[0]),
                    **(dict(also_called=profile.aliases(key)) if profile is not None and profile.aliases(key) else {}))
               for key, a in ranked],
        rules=[brief(mid) for mid in latest(by_role('constraint') + by_role('correction'), OVERVIEW_ITEMS)],
        open_tasks=[brief(mid) for mid in latest(tasks, OVERVIEW_ITEMS)],
        recent_decisions=[brief(mid) for mid in latest(by_role('decision'), OVERVIEW_ITEMS)],
        recent_results=[brief(mid) for mid in latest(by_role('result'), OVERVIEW_ITEMS)])
    result.update(sections, truncated={}, used=0, budget=budget)
    # Trim the longest list first until the encoded overview fits the budget.
    while len(encoded(dict(result, used=10**6))) > budget:
        name = max(sections, key=lambda n: len(result[n]))
        if not result[name]:
            raise ValueError('overview budget too small')
        result[name] = result[name][:-1]
        result['truncated'][name] = result['truncated'].get(name, 0) + 1
    while result['used'] != len(encoded(result)):  # the count includes its own digits
        result['used'] = len(encoded(result))
    return result
