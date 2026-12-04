"""Cooperative derived token work; no daemon, canonical writes or implicit model download."""
import hashlib
import json
import sqlite3
from .information import encode


class TokenJobs:
    @staticmethod
    def _jobs(db, table="token_jobs"):
        db.execute(f'CREATE TABLE IF NOT EXISTS {table} (origin_id TEXT PRIMARY KEY,origin TEXT NOT NULL,digest TEXT NOT NULL,state TEXT NOT NULL,reason TEXT)')

    @staticmethod
    def _enqueue_row(db,key,raw,digest, table="token_jobs"):
        """Shared persistence operation; authorization belongs to its caller."""
        TokenJobs._jobs(db,table)
        row=db.execute(f'SELECT digest,state FROM {table} WHERE origin_id=?',(key,)).fetchone()
        if row and row[0]==digest and row[1] in ('pending','running'):
            return dict(state=row[1],scheduled=True,reused=True)
        db.execute(f"INSERT OR REPLACE INTO {table} VALUES (?,?,?,'pending',NULL)",(key,raw,digest))
        return dict(state='pending',scheduled=True,reused=False)

    def enqueue(self,principal,brain,origin):
        h,key,_,digest=self._origin(principal,brain,origin)
        self.board.security.require(principal,brain,'write')
        with self._index(h).connect(write=True) as db:
            return self._enqueue_row(db,key,encode(origin),digest,self._queue)

    def reconcile_page(self,principal,brain,*,after=0,limit=64):
        """Discover authorized current Memory revisions using the existing event cursor."""
        from . import AccessDenied
        h=self.board._open(principal,brain,'write');self.board.security.require(principal,brain,'token_maintain')
        rows=h.memory_refs(after=after,limit=limit);scheduled=0
        for _,mid,_,_,_,_,old in rows:
            if old:continue
            try:self.enqueue(principal,brain,dict(memory_id=mid))
            except (AccessDenied,KeyError):continue
            scheduled+=1
        return dict(scheduled=scheduled,next_cursor=rows[-1][0] if rows else after,page_full=len(rows)==limit,
                    scope='authorized Memory page only; Source observations require explicit enqueue',factual_admission=False)

    def process_jobs(self,principal,brain,*,max_jobs=4,retry_deferred=False,memory_ids=None):
        from . import AccessDenied
        from urdyn import DocumentError
        if type(max_jobs) is not int or not 1<=max_jobs<=64 or type(retry_deferred) is not bool:raise ValueError('invalid cooperative work bounds')
        h=self.board._open(principal,brain,'write');self.board.security.require(principal,brain,'token_maintain');out=[]
        states=('pending','deferred') if retry_deferred else ('pending',)
        allowed=()
        if memory_ids is not None:
            import re
            if type(memory_ids) is not list or len(memory_ids)>256 or any(type(mid) is not str or not re.fullmatch('[0-9a-f]{32}',mid) for mid in memory_ids):raise ValueError('bounded scoped job references required')
            allowed=tuple('memory:'+mid for mid in memory_ids)
            if not allowed:return dict(processed=[],queue_exhaustiveness='authorized empty pool')
        # Claim a bounded page once, not a transaction per item.
        with self._index(h).connect(write=True) as db:
            self._jobs(db,self._queue);marks=','.join('?' for _ in states)
            restriction=' AND origin_id IN ('+','.join('?' for _ in allowed)+')' if memory_ids is not None else ''
            rows=db.execute(f'SELECT origin_id,origin,digest FROM {self._queue} WHERE state IN ({marks})'+restriction+' ORDER BY origin_id LIMIT ?',(*states,*allowed,max_jobs)).fetchall()
            for key,raw,digest in rows:
                db.execute(f"UPDATE {self._queue} SET state='running' WHERE origin_id=? AND digest=? AND state IN ({marks})",(key,digest,*states))
        for position,(key,raw,digest) in enumerate(rows):
            published=False
            try:
                origin=json.loads(raw);fresh,actual,_,current=self._origin(principal,brain,origin)
                if (fresh.urdyn_id,actual,current)!=(h.urdyn_id,key,digest):raise ValueError('canonical job generation changed')
                receipt=self.prepare(principal,brain,origin)
                state='ready' if receipt['state']=='ready' else 'deferred';reason=receipt.get('reason')
                published=state=='ready' and receipt.get('job_completed',False)
            except (AccessDenied,KeyError,DocumentError):state,reason='deferred','origin_unavailable_or_unauthorized'
            except (ValueError,OSError,sqlite3.DatabaseError):state,reason='error','validation_or_storage_error'
            self.board.security.require(principal,brain,'write')
            if not published:
                with self._index(h).connect(write=True) as db:
                    db.execute(f"UPDATE {self._queue} SET state=?,reason=? WHERE origin_id=? AND digest=? AND state IN ('running','ready')",(state,reason,key,digest))
            out.append(dict(state=state,reason=reason))
            if state=='deferred' and reason in ('encoder_unavailable','compatible_tokenizer_encoder_not_prepared'):
                # Do not strand unattempted claims if the shared encoder is absent.
                with self._index(h).connect(write=True) as db:
                    for remaining,_,generation in rows[position+1:]:
                        db.execute(f"UPDATE {self._queue} SET state='pending' WHERE origin_id=? AND digest=? AND state='running'",(remaining,generation))
                break
        return dict(processed=out,max_jobs=max_jobs,work_limit_reached=len(out)>=max_jobs,queue_exhaustiveness='not_assessed',background_service=False,coverage='only completed current origins; inspect state',factual_admission=False)

    def recover_jobs(self,principal,brain,*,writers_stopped=False):
        if writers_stopped is not True:raise ValueError('explicit stopped-writers assertion required')
        h=self.board._open(principal,brain,'write');self.board.security.require(principal,brain,'token_maintain')
        with self._index(h).connect(write=True) as db:
            self._jobs(db,self._queue);count=db.execute(f"UPDATE {self._queue} SET state='pending',reason='offline_recovery' WHERE state='running'").rowcount
        return dict(reset=count,coverage='jobs only; derived vectors revalidated on retry')

    def purge_page(self,principal,brain,*,after='',limit=64):
        """Purge only proven historical origins; access failures never authorize deletion."""
        from . import AccessDenied
        from urdyn import DocumentReference,DocumentError
        if type(after) is not str or len(after)>128 or type(limit) is not int or not 1<=limit<=256:raise ValueError('invalid purge cursor')
        h=self.board._open(principal,brain,'write')
        for op in ('read_history','token_maintain'):self.board.security.require(principal,brain,op)
        index=self._index(h)
        try:
            with index.connect() as db:
                rows=db.execute(f'SELECT origin_id,origin,digest FROM {self._origins} WHERE origin_id>? ORDER BY origin_id LIMIT ?',(after,limit)).fetchall()
        except (OSError,sqlite3.DatabaseError):return dict(purged=0,state='index_unavailable')
        purged=0
        for key,raw,digest in rows:
            try:
                origin=json.loads(raw)
                if set(origin)=={'memory_id'} and key=='memory:'+origin['memory_id']:
                    _,old,_=self.neural._resolve(principal,brain,origin['memory_id'],history=True)
                    obsolete=h.get_memory(origin['memory_id']) is None
                    valid=hashlib.sha256(old.content.encode()).hexdigest()==digest
                elif set(origin)=={'source_reference'}:
                    ref=DocumentReference.from_dict(origin['source_reference'])
                    if key!='source:'+ref.evidence_id:continue
                    observed=h.read_document_source(ref,limit=1,allow_history=True)
                    obsolete=not observed.observation_is_current
                    valid=hashlib.sha256(h.get_evidence(ref.evidence_id).content.encode()).hexdigest()==digest
                else:continue
            except (AccessDenied,KeyError,ValueError,DocumentError):continue
            if not obsolete or not valid:continue
            self.board.security.require(principal,brain,'write');self.board.security.require(principal,brain,'token_maintain')
            with index.connect(write=True) as db:
                db.execute('PRAGMA secure_delete=ON')
                row=db.execute(f'SELECT origin,digest FROM {self._origins} WHERE origin_id=?',(key,)).fetchone()
                if row!=(raw,digest):continue
                db.execute(f'DELETE FROM {self._windows} WHERE origin_id=?',(key,))
                db.execute(f'DELETE FROM {self._origins} WHERE origin_id=?',(key,))
                self._jobs(db,self._queue);db.execute(f'DELETE FROM {self._queue} WHERE origin_id=?',(key,));purged+=1
        return dict(purged=purged,next_cursor=rows[-1][0] if rows else after,page_full=len(rows)==limit,
                    deletion='derived SQLite rows; not forensic erasure or backup deletion',canonical_modified=False)
