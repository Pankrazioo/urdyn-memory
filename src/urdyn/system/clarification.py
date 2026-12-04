"""Canonical control Evidence with a rebuildable, fail-closed derived queue.

No proposal is an admitted semantic edge. A user's statement remains attributed,
not authenticated or independently verified. Generic Memory retrieval never
indexes this unattached control Evidence.
"""
import datetime as dt
import hashlib
import json
import sqlite3
from .information import encode

SCHEMA='urdyn-neural-clarification-v1'
STATES=('pending','accepted','rejected','unknown','deferred','corrected')
ANSWERS={'yes':'accepted','no':'rejected','unknown':'unknown','defer':'deferred','correct':'corrected'}


def key_for(r):
    data={k:r[k] for k in ('schema','brain_id','members','recipient','property','target_span','source_span')}
    return hashlib.sha256(encode(data).encode()).hexdigest()


def parse(e,brain_id):
    try:r=json.loads(e.content)
    except ValueError:return None
    if type(r) is not dict or r.get('schema')!=SCHEMA:return None
    if r.get('brain_id')!=brain_id or r.get('state') not in STATES:raise ValueError('invalid clarification binding/state')
    if type(r.get('members')) is not list or len(r['members'])!=2 or any(type(x) is not str or len(x)!=32 for x in r['members']) or len(set(r['members']))!=2:raise ValueError('two distinct endpoints required')
    for name in ('recipient','property','author'):
        if type(r.get(name)) is not str or not 1<=len(r[name])<=128:raise ValueError('invalid clarification role')
    if type(r.get('ttl')) is not int or not 60<=r['ttl']<=2592000:raise ValueError('invalid clarification lifetime')
    for name in ('target_span','source_span'):
        span=r.get(name)
        if type(span) is not list or len(span)!=2 or any(type(x) is not int for x in span) or not 0<=span[0]<span[1]<=65536:raise ValueError('invalid clarification span')
    if r.get('proposal_id')!=key_for(r):raise ValueError('clarification key mismatch')
    if e.kind!=('tool_output' if r['state']=='pending' else 'user_statement'):raise ValueError('invalid clarification provenance kind')
    return r


class Clarification:
    def __init__(self,board,operational=None,*,clock=None,max_pending=8,ttl_seconds=86400):
        if type(max_pending) is not int or not 1<=max_pending<=32:raise ValueError('invalid pending cap')
        if type(ttl_seconds) is not int or not 60<=ttl_seconds<=2592000:raise ValueError('invalid proposal lifetime')
        self.ttl_seconds=ttl_seconds
        self.board=board;self.neural=board.neural_memory(operational=operational)
        self.clock=clock or (lambda:dt.datetime.now(dt.timezone.utc));self.max_pending=max_pending

    def _index(self,h):return self.neural._episode_index(h)

    def prepare(self,principal,brain,*,writers_stopped=False):
        h=self.board._open(principal,brain,'write');self.board.security.require(principal,brain,'clarify_index')
        if type(writers_stopped) is not bool:raise ValueError('boolean offline recovery assertion required')
        self._index(h).clarification_reset(writers_stopped=writers_stopped)
        return {'next_cursor':0,'index_state':'rebuilding'}

    def rebuild_page(self,principal,brain,*,after=0,limit=64):
        h=self.board._open(principal,brain,'write');self.board.security.require(principal,brain,'clarify_index');index=self._index(h)
        meta=index.clarification_meta()
        if meta!=(0,after):raise ValueError('explicit sequential rebuild required')
        refs=h.evidence_refs(after=after,limit=limit)
        for _,eid,kind,_ in refs:
            if kind not in ('tool_output','user_statement'):continue
            e=h.get_evidence(eid)
            if len(e.content)>16384:continue
            r=parse(e,h.urdyn_id)
            if r is None:continue
            rows=index.clarification_rows(key=r['proposal_id'])
            expected=rows[0][1] if rows else None
            if r.get('previous')!=expected:raise ValueError('ambiguous canonical clarification chain')
            indexed=dict(r,state='expired') if r['state']=='pending' and self.clock()>=e.recorded_at+dt.timedelta(seconds=r['ttl']) else r
            if any(h.get_memory(mid) is None for mid in r['members']):indexed=dict(indexed,state='obsolete')
            index.clarification_publish(r['proposal_id'],eid,indexed,ready=False)
        cursor=refs[-1][0] if refs else after;ready=len(refs)<limit
        index.clarification_advance(after,cursor,ready)
        return {'next_cursor':cursor,'index_state':'ready' if ready else 'rebuilding'}

    def _load(self,principal,brain,eid,*,relation=False):
        from . import AccessDenied
        h=self.board._open(principal,brain,'read');e=h.get_evidence(eid);r=parse(e,h.urdyn_id)
        if r is None:raise ValueError('not clarification Evidence')
        if relation:
            if r['state']!='accepted':raise AccessDenied('not an accepted relation')
            self.board.security.require(principal,brain,'clarify_relation_read')
        else:
            if principal!=r['recipient']:raise AccessDenied('recipient mismatch')
            self.board.security.require(principal,brain,'clarify_receive')
        resolved=[self.neural._resolve(principal,brain,mid) for mid in r['members']]
        if any(x[0].urdyn_id!=h.urdyn_id for x in resolved):raise ValueError('Brain binding changed')
        source,target=(x[1] for x in resolved)
        a,b=r['source_span'];c,d=r['target_span']
        if b>len(source.content) or d>len(target.content):raise ValueError('stale endpoint span')
        return h,e,r,source,target

    def _ready(self,index,h):
        try:meta=index.clarification_meta()
        except (OSError,sqlite3.DatabaseError,ValueError):return False
        if not meta or meta[0]!=1:return False
        if h.evidence_tail()==meta[1]:return True
        rows=h.evidence_refs(after=meta[1],limit=64)
        if len(rows)==64:return False
        try:
            for _,eid,kind,_ in rows:
                if kind not in ('tool_output','user_statement'):continue
                evidence=h.get_evidence(eid)
                if len(evidence.content)<=16384 and parse(evidence,h.urdyn_id) is not None:return False
        except (ValueError,KeyError,TypeError,sqlite3.DatabaseError):return False
        return True

    def show(self,principal,brain,proposal_id):
        h=self.board._open(principal,brain,'read');index=self._index(h)
        if not self._ready(index,h):return {'status':'index_unavailable_rebuild_required'}
        rows=index.clarification_rows(key=proposal_id)
        if not rows:raise KeyError('proposal unavailable')
        try:h,e,r,source,target=self._load(principal,brain,rows[0][1])
        except KeyError:return dict(contract_version=SCHEMA,proposal_id=proposal_id,state='obsolete',question=None,factual_admission=False)
        expires=e.recorded_at+dt.timedelta(seconds=r['ttl'])
        expired=r['state']=='pending' and self.clock()>=expires
        a,b=r['source_span'];c,d=r['target_span']
        question=(f'Le informazioni sulla relazione «{r["property"]}» nel ricordo B '
            f'«{source.content[a:b]}» riguardano «{target.content[c:d]}» nel ricordo A? '
            'Il collegamento non è documentato nei due testi originali: confermi questo riferimento, senza implicare una causa?')
        # A second live validation catches revocation/currentness while rendering.
        self._load(principal,brain,e.evidence_id)
        return dict(contract_version=SCHEMA,proposal_id=proposal_id,revision_ref=e.evidence_id,
            brain_id=h.urdyn_id,members=r['members'],relation_type='contextual_support',
            state='expired' if expired else r['state'],question=None if expired else question,
            answers=list(ANSWERS),expires_at=expires.isoformat() if r['state']=='pending' else None,
            reason='uncovered request and shared canonical Evidence; relation not established',
            origin='engine_proposal' if r['state']=='pending' else 'user_declared',
            author=r['author'],recorded_at=e.recorded_at.isoformat(),correction=r.get('correction'),authentication='host_asserted_not_authenticated',factual_admission=False)

    def pending(self,principal,brain,*,limit=4,include_deferred=False):
        if type(limit) is not int or not 1<=limit<=8 or type(include_deferred) is not bool:raise ValueError('bounded pending page required')
        h=self.board._open(principal,brain,'read');self.board.security.require(principal,brain,'clarify_receive');index=self._index(h)
        if not self._ready(index,h):return {'items':[],'index_state':'unavailable_rebuild_required'}
        from . import AccessDenied
        items=[]
        for key,_,state in index.clarification_rows(recipient=principal,limit=64,active_only=True):
            if state!='pending' and not (include_deferred and state=='deferred'):continue
            try:item=self.show(principal,brain,key)
            except (AccessDenied,KeyError,ValueError):continue
            if item['state'] not in ('expired','obsolete'):items.append(item)
            if len(items)==limit:break
        return {'items':items,'index_state':'ready','scan_limit':64}

    def _persist(self,h,index,r,*,previous=None):
        r=dict(r,previous=previous)
        if not index.clarification_lock(r['proposal_id'],previous):return {'status':'index_busy_or_rebuild_required'}
        e=h.add_evidence(encode(r),kind='tool_output' if r['state']=='pending' else 'user_statement')
        try:index.clarification_publish(r['proposal_id'],e.evidence_id,r,cursor=h.evidence_tail());state='ready'
        except (OSError,ValueError,sqlite3.DatabaseError):state='pending_rebuild'
        return dict(proposal_id=r['proposal_id'],revision_ref=e.evidence_id,state=r['state'],index_state=state)

    def suggest(self,principal,brain,question,recipient,*,budget=4000,limit=16):
        from . import AccessDenied
        if type(recipient) is not str or not 1<=len(recipient)<=128:raise ValueError('bounded recipient required')
        h=self.board._open(principal,brain,'read');self.board.security.require(principal,brain,'clarify_propose')
        natural=self.board.natural_information(operational=self.neural.operational)
        plan=natural.ask(principal,brain,question,budget=budget,limit=limit)
        output={'plan':plan,'proposals':[],'clarification_optional':True}
        index=self._index(h)
        if not self._ready(index,h):return dict(output,clarification_status='index_unavailable_rebuild_required')
        if len(index.clarification_rows(recipient=recipient,limit=self.max_pending,active_only=True))>=self.max_pending:return dict(output,clarification_status='pending_limit')
        gaps=[q for q,c in zip(plan.get('requirements',[]),plan.get('coverage',[])) if not c]
        if len(gaps)!=1:return dict(output,clarification_status='no_unique_gap')
        q=gaps[0];subject=plan.get('bindings',{}).get(q['subject'],q['subject'])
        selected={x['memory_id'] for x in plan.get('evidence',[])};anchors=[];candidates=[]
        for mid in plan.get('candidate_ids',[]):
            for _,f,c,text in natural._rows(principal,brain,mid):
                if mid in selected and c['value']==subject:anchors.append((mid,f['roles']['value']))
                if c['property']==q['property'] and c['subject']!=subject:candidates.append((mid,f['support'][0]))
        pairs=set()
        for target,span in anchors:
            _,tm,_=self.neural._resolve(principal,brain,target)
            for source,source_span in candidates:
                _,sm,_=self.neural._resolve(principal,brain,source)
                if source!=target and set(tm.evidence_ids)&set(sm.evidence_ids):pairs.add((source,target,tuple(source_span),tuple(span)))
        if len(pairs)!=1:return dict(output,clarification_status='ambiguous_or_no_shared_context')
        source,target,source_span,target_span=next(iter(pairs))
        if source_span[1]-source_span[0]>512 or target_span[1]-target_span[0]>128:return dict(output,clarification_status='question_requires_more_context')
        # Recipient authorization is independent of the proposer at creation.
        self.board.security.require(recipient,brain,'clarify_receive')
        for mid in (source,target):self.neural._resolve(recipient,brain,mid)
        record=dict(schema=SCHEMA,brain_id=h.urdyn_id,members=[source,target],recipient=recipient,
            property=q['property'],source_span=list(source_span),target_span=list(target_span),ttl=self.ttl_seconds,
            state='pending',author=principal)
        key=key_for(record);record['proposal_id']=key
        if index.clarification_rows(key=key):return dict(output,clarification_status='already_considered')
        self.board.security.require(principal,brain,'write')
        output['proposals'].append(self._persist(h,index,record))
        return dict(output,clarification_status='proposed')

    def answer(self,principal,brain,proposal_id,expected_revision,answer,*,correction=None):
        if answer not in ANSWERS:raise ValueError('explicit allowed answer required')
        if answer=='correct' and (type(correction) is not str or not correction.strip()):raise ValueError('correction text required')
        if answer!='correct' and correction is not None:raise ValueError('unexpected correction')
        if correction is not None and len(correction)>2048:raise ValueError('bounded correction required')
        h=self.board._open(principal,brain,'write');self.board.security.require(principal,brain,'clarify_answer');self.board.security.require(principal,brain,'declare')
        index=self._index(h)
        if not self._ready(index,h):return {'status':'index_unavailable_rebuild_required'}
        rows=index.clarification_rows(key=proposal_id)
        if not rows:raise ValueError('proposal unavailable')
        if rows[0][1]!=expected_revision:
            _,current,record,_,_=self._load(principal,brain,rows[0][1])
            if record.get('previous')==expected_revision and record['state']==ANSWERS[answer] and record['author']==principal and record.get('correction')==correction:
                return dict(proposal_id=proposal_id,revision_ref=current.evidence_id,state=record['state'],index_state='ready',idempotent_replay=True)
            raise ValueError('proposal revision changed')
        h,e,r,_,_=self._load(principal,brain,expected_revision)
        if r['state']=='pending' and self.clock()>=e.recorded_at+dt.timedelta(seconds=r['ttl']):raise ValueError('proposal expired')
        r=dict(r,state=ANSWERS[answer],author=principal)
        if correction is not None:r['correction']=correction
        else:r.pop('correction',None)
        self.board.security.require(principal,brain,'write')
        return self._persist(h,index,r,previous=e.evidence_id)

    def supports(self,principal,brain,memory_id,*,allow_history=False):
        if type(allow_history) is not bool:raise ValueError('boolean history required')
        from . import AccessDenied
        try:self.board.security.require(principal,brain,'clarify_relation_read')
        except AccessDenied:return []
        h,_,_=self.neural._resolve(principal,brain,memory_id,allow_history)
        # Accepted clarification links bind current endpoints only. A historical
        # catalog is readable with explicit grants, without reviving old links.
        if allow_history and h.get_memory(memory_id) is None:return []
        index=self._index(h)
        if not self._ready(index,h):return []
        out=[]
        for key,eid,state in index.clarification_rows(endpoint=memory_id,limit=64):
            if state!='accepted':continue
            try:_,e,r,source,target=self._load(principal,brain,eid,relation=True)
            except (AccessDenied,KeyError,ValueError):continue
            if source.memory_id!=memory_id:continue
            c,d=r['target_span']
            out.append(dict(subject=target.content[c:d],property=r['property'],source_span=r['source_span'],
                provenance=dict(evidence_id=e.evidence_id,proposal_id=key,author=r['author'],
                    origin='user_declared',recorded_at=e.recorded_at.isoformat(),authentication='host_asserted_not_authenticated',
                    target_memory_id=target.memory_id,target_span=r['target_span']),
                verification='user_statement; not independent verification'))
        return out
