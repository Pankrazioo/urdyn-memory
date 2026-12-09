"""Derived incoming postings over the existing operational navigation index."""
import json
import sqlite3
import re
from . import consolidation as c
from .neural_read import current_scope

RANK={'corrects':0,'completes':0,'result_of':1,'motivated_by':2,'depends_on':3,'related_to':4}
LIMIT=c.PROJECT_RECORD_LIMIT


def relations(record):
    return record.get('organization',{}).get('relations',[])+[
        dict(kind='depends_on',target=mid,certainty='declared') for mid in record.get('support_ids',[])]


def load(neural,principal,brain,root,allow_history):
    if neural.operational is None:raise ValueError('incoming navigation requires an operational binding')
    h,_,record=neural._resolve(principal,brain,root,allow_history)
    if not record or not record.get('organization'):raise ValueError('incoming navigation requires an organized operational root')
    api=neural.operational;_,binding=api._open(principal,brain,record['owner'],'read')
    project=record['organization']['project'];bk=c.binding_key(binding);pk=c.sha(project)
    scope=current_scope(neural,principal,brain);scope.refresh(h)
    hints={};cursor=0;state='persisted_validated';index=neural._episode_index(h)
    try:
        with index.connect() as db:
            seal=db.execute('SELECT expected_rows,checksum FROM navigation_integrity WHERE binding=?',(bk,)).fetchone()
            if seal is None or tuple(seal)!=c.navigation_seal(db,bk,seal[1]):raise ValueError('invalid navigation seal')
            progress=db.execute('SELECT cursor FROM navigation_progress WHERE binding=?',(bk,)).fetchone()
            cursor=progress[0] if progress else 0
            if type(cursor) is not int or not 0<=cursor<=scope.cursor:raise ValueError('invalid navigation cursor')
            # Only current revisions count against the bound (see consolidation.candidates).
            rows=[row for row in db.execute('SELECT memory_id,digest,payload,checksum FROM operational_navigation WHERE binding=? AND project=? ORDER BY memory_id', (bk,pk)) if row[0] in scope.order]
            if len(rows)>LIMIT:raise ValueError('navigation metadata bound')
        for mid,digest,payload,checksum in rows:
            value=json.loads(payload)
            if c.sha(payload)!=checksum or type(value) is not dict or value.get('recipe')!=c.RECIPE:raise ValueError('invalid navigation projection')
            if type(value.get('relations')) is not list or len(value['relations'])>16 or type(value.get('support_ids')) is not list or len(value['support_ids'])>8:raise ValueError('invalid derived relation bounds')
            for rel in value['relations']:
                if type(rel) is not dict or set(rel)!={'target','kind','certainty'} or rel['kind'] not in c.RELATIONS or rel['certainty'] not in {'declared','hypothesis'}:raise ValueError('invalid derived relation')
            targets=value['support_ids']+[r['target'] for r in value['relations']]
            if any(type(t) is not str or not re.fullmatch('[0-9a-f]{32}',t) for t in targets):raise ValueError('invalid derived endpoint')
            hints[mid]=(digest,value)
    except (OSError,ValueError,KeyError,TypeError,sqlite3.DatabaseError):
        hints={};cursor=0;state='canonical_fallback'
    pending=[mid for mid,seq in sorted(scope.order.items(),key=lambda x:x[1]) if seq>cursor]
    complete=len(pending)<=LIMIT
    for mid in pending[:LIMIT]:
        pair=c.resolve(api,h,binding,mid,project)
        if pair:hints[mid]=(c.sha(pair[0].content),c.projection(*pair))
    if pending and state=='persisted_validated':state='persisted_with_canonical_suffix'
    incoming={}
    for mid,(_,hint) in hints.items():
        for ordinal,rel in enumerate(hint['relations']+[dict(kind='depends_on',target=t,certainty='declared') for t in hint['support_ids']]):
            incoming.setdefault(rel['target'],[]).append((mid,rel['kind'],rel['certainty'],ordinal))
    return dict(handle=h,binding=binding,project=project,bk=bk,pk=pk,hints=hints,incoming=incoming,
        index=index,state=state,complete=complete,scope=scope)


def edges(neural,principal,brain,view,target,include_provisional):
    """Authorize candidates before ranking/fanout; unadmitted sources stay hidden."""
    from . import AccessDenied
    expected=view['incoming'].get(target,[]);stored=[];available=True
    try:
        with view['index'].connect() as db:
            stored=db.execute('SELECT source,kind,certainty,ordinal FROM operational_incoming WHERE binding=? AND project=? AND target=? LIMIT ?',
                (view['bk'],view['pk'],target,LIMIT+1)).fetchall()
        if len(stored)>LIMIT:view['complete']=False;stored=stored[:LIMIT]
    except (OSError,ValueError,sqlite3.DatabaseError):available=False
    sources=set(x[0] for x in expected)|set(x[0] for x in stored);out=[]
    for source in sources:
        try:h,m,r=neural._resolve(principal,brain,source)
        except (AccessDenied,KeyError,ValueError):continue
        if not r or r.get('organization',{}).get('project')!=view['project']:continue
        if r.get('expires_at') and c.timestamp(r['expires_at'])<=neural.operational.clock():continue
        canonical=[(source,rel['kind'],rel['certainty'],ordinal) for ordinal,rel in enumerate(relations(r)) if rel['target']==target]
        hint=view['hints'].get(source)
        if hint is None or hint!=(c.sha(m.content),c.projection(m,r)):
            # Never trust a forged posting to discover a new factual edge.
            view['complete']=False;view['state']='projection_unavailable';continue
        if not available or {x for x in stored if x[0]==source}!=set(canonical):
            view['state']='posting_fallback' if view['state']=='persisted_validated' else view['state']
        for src,kind,certainty,_ in canonical:
            if certainty=='hypothesis' and not include_provisional:continue
            out.append((RANK.get(kind,9),view['scope'].order.get(src,2**63),src))
    if not available and view['state']=='persisted_validated':view['state']='posting_fallback'
    # Multiple explicit relations to the same source consume one node slot.
    return list(dict.fromkeys(row[2] for row in sorted(out)))
