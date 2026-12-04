"""Opt-in, rebuildable full-token-coverage index over current canonical origins.

Original Memory/Source text is never stored here. Coverage is an encoding
property, never evidence sufficiency. Legacy retrieval remains unchanged.
"""
import hashlib
import json
import sqlite3
from dataclasses import replace
from .information import encode

RECIPE='token-offset-windows-v2'
VALUE_RECIPE='token-offset-windows-value-v1'


def windows(text,tokenizer,limit):
    offsets=[(a,b) for a,b in tokenizer.encode(text).offsets if b>a]
    width=limit-2;stride=max(1,width-22);out=[]
    if limit<8:raise ValueError('encoder context too small')
    for i in range(0,len(offsets),stride):
        end=min(i+width,len(offsets));a=offsets[i][0];b=offsets[end-1][1]
        while len(tokenizer.encode(text[a:b]).ids)>limit:
            end-=1
            if end<=i:raise ValueError('substring cannot fit encoder')
            b=offsets[end-1][1]
        out.append((a,b))
        if end==len(offsets):break
        if end<i+stride:raise ValueError('tokenization shift would leave a gap')
    cursor=0
    for a,b in out:
        if text[cursor:a].strip():raise ValueError('tokenizer omitted meaningful characters')
        cursor=max(cursor,b)
    if text[cursor:].strip():raise ValueError('tokenizer omitted meaningful suffix')
    return out


def value_windows(text, tokenizer, limit):
    """Add the top-level operational value using offsets into canonical JSON."""
    spans = windows(text, tokenizer, limit)
    try:
        record = json.loads(text)
    except ValueError:
        return spans
    if not isinstance(record, dict) or record.get('schema') != 'urdyn-operational-v1':
        return spans
    if 'value' not in record or encode(record) != text:
        return spans
    preceding = {key: value for key, value in record.items() if key < 'value'}
    start = len(encode(preceding)) - 1 + bool(preceding) + len('"value":')
    literal = encode(record['value'])
    return sorted(set(spans + [
        (start + a, start + b) for a, b in windows(literal, tokenizer, limit)
    ]))


def _prompt_tokens(tokenizer,encoder):
    """Tokens a prompted family adds in front of every window (0 for MiniLM)."""
    family=getattr(encoder,'family',None);prompts=getattr(family,'prompts',())
    return max((len(tokenizer.encode(p,add_special_tokens=False).ids) for _,p in prompts),default=0)


from .token_jobs import TokenJobs


class TokenIndex(TokenJobs):
    def __init__(self, board, operational=None, *, recipe=RECIPE):
        if recipe not in (RECIPE, VALUE_RECIPE):
            raise ValueError('unknown token recipe')
        self.board = board
        self.neural = board.neural_memory(operational=operational)
        self.recipe = recipe
        suffix = '_value_v1' if recipe == VALUE_RECIPE else ''
        self._origins = 'token_origins' + suffix
        self._windows = 'token_windows' + suffix
        self._queue = 'token_jobs' + suffix

    def _spans(self, text, tokenizer, limit):
        splitter = value_windows if self.recipe == VALUE_RECIPE else windows
        return splitter(text, tokenizer, limit)

    def _index(self,h):return self.neural._episode_index(h)

    def _origin(self,principal,brain,origin):
        from urdyn import DocumentReference
        if type(origin) is not dict or set(origin) not in ({'memory_id'},{'source_reference'}):raise ValueError('exact canonical origin required')
        if 'memory_id' in origin:
            h,m,_=self.neural._resolve(principal,brain,origin['memory_id'])
            if m.kind=='lesson' and m.epistemic_state!='verified':
                from . import AccessDenied
                raise AccessDenied('unadmitted lesson cannot enter token retrieval')
            text=m.content;key='memory:'+m.memory_id
        else:
            ref=DocumentReference.from_dict(origin['source_reference'])
            if ref.chunk_index is not None:raise ValueError('observation root required')
            h=self.board._open(principal,brain,'read');h.read_document_source(ref,offset=0,limit=1)
            text=h.get_evidence(ref.evidence_id).content;key='source:'+ref.evidence_id
        if len(text)>1000000:raise ValueError('token origin size limit exceeded')
        return h,key,text,hashlib.sha256(text.encode()).hexdigest()

    def _codec(self,h):
        from urdyn import _semantic as s
        from urdyn._semantic_store import SemanticIndexStore
        store=SemanticIndexStore.open_if_exists(h._semantic_db_path)
        if store is None:return None
        with store:meta=store.meta()
        if meta is None or meta.status!='ready':return None
        model=h._semantic_model_for_index(meta,s)
        if model is None:return None
        base=getattr(model,'_base',model);tok=getattr(base,'_tokenizer',None)
        if tok is None or tok.truncation is None:return None
        from tokenizers import Tokenizer
        serialized=tok.to_str()
        signature=(id(base),hashlib.sha256(serialized.encode()).hexdigest(),meta.provider,meta.model_id,meta.normalization,meta.dimensions)
        cached=getattr(self,'_audit_cache',None)
        if cached and cached[0]==signature:return s,model,cached[1],dict(cached[2])
        audit=Tokenizer.from_str(serialized);audit.no_truncation();audit.no_padding()
        codec=dict(provider=meta.provider,model_id=meta.model_id,normalization=meta.normalization,
            dimensions=meta.dimensions,limit=tok.truncation['max_length']-_prompt_tokens(audit,base),recipe=self.recipe,
            tokenizer_sha256=hashlib.sha256(audit.to_str().encode()).hexdigest())
        self._audit_cache=(signature,audit,dict(codec))
        return s,model,audit,codec

    def audit(self,principal,brain,origin):
        """Explicit visibility audit of legacy truncation versus full windows."""
        h,key,text,digest=self._origin(principal,brain,origin)
        loaded=self._codec(h)
        if loaded is None:return dict(state='deferred',coverage='not_verified',reason='compatible_encoder_not_prepared')
        _,model,audit,codec=loaded
        full=audit.encode(text);spans=self._spans(text,audit,codec['limit'])
        base=getattr(model,'_base',model)
        legacy=getattr(base,'_tokenizer',None)
        if legacy is None:return dict(state='deferred',coverage='not_verified',reason='legacy_tokenizer_not_inspectable')
        offsets=[(a,b) for a,b in legacy.encode(text).offsets if b>a]
        cursor=0;lost=0
        for a,b in offsets:
            lost+=sum(not c.isspace() for c in text[cursor:a]);cursor=max(cursor,b)
        lost+=sum(not c.isspace() for c in text[cursor:])
        fresh,_,_,current=self._origin(principal,brain,origin)
        if fresh.urdyn_id!=h.urdyn_id or current!=digest:raise ValueError('origin changed during visibility audit')
        return dict(state='audited',canonical_origin=origin,canonical_digest=digest,
                    full_token_count=len(full.ids),encoder_limit=codec['limit'],required_windows=len(spans),
                    legacy_omitted_nonwhitespace=lost,legacy_would_truncate=lost>0,
                    derived_index=self.state(principal,brain,origin),semantic_sufficiency='not_assessed')

    def state(self,principal,brain,origin):
        h,key,text,digest=self._origin(principal,brain,origin)
        try:
            with self._index(h).connect() as db:
                db.execute('BEGIN')
                row=db.execute(f'SELECT digest,codec,window_count FROM {self._origins} WHERE origin_id=?',(key,)).fetchone()
                parts=db.execute(f'SELECT start,end,vector,checksum FROM {self._windows} WHERE origin_id=? ORDER BY start',(key,)).fetchall() if row else []
        except (OSError,ValueError,sqlite3.DatabaseError):row=None;parts=[]
        state='ready' if row and row[0]==digest else 'stale' if row else 'deferred'
        codec=None
        if row:
            try:
                codec=json.loads(row[1])
                if not 0<=row[2]<=4096 or len(parts)!=row[2]:raise ValueError('window count mismatch')
                cursor=0
                for a,b,blob,checksum in parts:
                    if not 0<=a<b<=len(text) or text[cursor:a].strip() or len(blob)!=4*codec['dimensions'] or hashlib.sha256(blob).hexdigest()!=checksum:raise ValueError('invalid token publication')
                    cursor=max(cursor,b)
                if text[cursor:].strip():raise ValueError('uncovered suffix')
            except (OSError,ValueError,KeyError,TypeError,sqlite3.DatabaseError):state='corrupt_rebuild_required'
        fresh,_,_,current=self._origin(principal,brain,origin)
        if fresh.urdyn_id!=h.urdyn_id or current!=digest:raise ValueError('origin changed during coverage inspection')
        return dict(state=state,canonical_origin=origin,recipe=self.recipe,
            window_count=row[2] if row else 0,codec=codec,
            coverage='full_nonwhitespace' if state=='ready' else 'not_verified',
            fallback='existing Core retrieval; token coverage not guaranteed',factual_admission=False)

    def prepare(self,principal,brain,origin,*,batch_size=1):
        if type(batch_size) is not int or not 1<=batch_size<=16:raise ValueError('batch size must be 1..16')
        h,key,text,digest=self._origin(principal,brain,origin);self.board.security.require(principal,brain,'write')
        try:loaded=self._codec(h)
        except Exception as exc:return dict(state='deferred',reason='encoder_unavailable',detail=type(exc).__name__)
        if loaded is None:return dict(state='deferred',reason='compatible_tokenizer_encoder_not_prepared')
        s,model,tok,codec=loaded;codec=dict(codec,window_batch_size=batch_size)
        previous=self.state(principal,brain,origin)
        if previous['state']=='ready' and previous['codec']==codec:return dict(previous,reused=True)
        spans=self._spans(text,tok,codec['limit'])
        if len(spans)>4096:return dict(state='deferred',reason='window_work_bound',required_windows=len(spans))
        import numpy as np
        # No canonical or derived database connection is held during inference.
        batches=[]
        for offset in range(0,len(spans),batch_size):
            batches.append(s.embed(model,[text[a:b] for a,b in spans[offset:offset+batch_size]]))
        vectors=np.concatenate(batches) if batches else np.empty((0,codec['dimensions']),dtype=np.float32)
        if vectors.shape!=(len(spans),codec['dimensions']) or not np.isfinite(vectors).all():raise ValueError('invalid encoder output')
        fresh,fkey,ftext,fdigest=self._origin(principal,brain,origin)
        if (fresh.urdyn_id,fkey,fdigest)!=(h.urdyn_id,key,digest):raise ValueError('canonical origin changed')
        self.board.security.require(principal,brain,'write')
        rows=[]
        for (a,b),vector in zip(spans,vectors):
            blob=np.asarray(vector,dtype='<f4').tobytes();rows.append((key,a,b,blob,hashlib.sha256(blob).hexdigest()))
        with self._index(fresh).connect(write=True) as db:
            db.execute(f'CREATE TABLE IF NOT EXISTS {self._origins} (origin_id TEXT PRIMARY KEY,origin TEXT NOT NULL,digest TEXT NOT NULL,codec TEXT NOT NULL,window_count INTEGER NOT NULL)')
            db.execute(f'CREATE TABLE IF NOT EXISTS {self._windows} (origin_id TEXT NOT NULL,start INTEGER NOT NULL,end INTEGER NOT NULL,vector BLOB NOT NULL,checksum TEXT NOT NULL,PRIMARY KEY(origin_id,start,end))')
            db.execute(f'DELETE FROM {self._windows} WHERE origin_id=?',(key,))
            db.execute(f'INSERT OR REPLACE INTO {self._origins} VALUES (?,?,?,?,?)',(key,encode(origin),digest,encode(codec),len(spans)))
            db.executemany(f'INSERT INTO {self._windows} VALUES (?,?,?,?,?)',rows)
            job_completed=False
            if db.execute(f"SELECT 1 FROM sqlite_master WHERE type='table' AND name='{self._queue}'").fetchone():
                job_completed=db.execute(f"UPDATE {self._queue} SET state='ready',reason=NULL WHERE origin_id=? AND origin=? AND digest=? AND state='running'",(key,encode(origin),digest)).rowcount==1
        # Fresh validation before declaring readiness. A later writer is not excluded.
        self._origin(principal,brain,origin)
        return dict(state='ready',canonical_origin=origin,window_count=len(spans),codec=codec,
            coverage='full_nonwhitespace',reused=False,job_completed=job_completed,factual_admission=False)

    def search(self,principal,brain,query,*,kind='memory',limit=8,scan_limit=4096,origin_scan_limit=4096,eligible_limit=256,memory_ids=None):
        from . import AccessDenied
        from urdyn import DocumentError,DocumentReference
        if kind not in ('memory','source') or type(limit) is not int or not 1<=limit<=32 or type(scan_limit) is not int or not 1<=scan_limit<=4096:raise ValueError('invalid token search bounds')
        if type(query) is not str or not query.strip() or len(query)>8192:raise ValueError('bounded token query required')
        h=self.board._open(principal,brain,'read');index=self._index(h)
        fallback=dict(contract_version='urdyn-token-search-v1',state='deferred',matches=[],
            factual_admission=False,informational_completeness='not_assessed',
            fallback='existing Core retrieval remains available; no token-coverage claim')
        restricted=memory_ids is not None
        suffix='';allowed=()
        if restricted:
            import re
            if kind!='memory' or type(memory_ids) is not list or len(memory_ids)>4096 or any(type(mid) is not str or not re.fullmatch('[0-9a-f]{32}',mid) for mid in memory_ids) or len(set(memory_ids))!=len(memory_ids):raise ValueError('bounded canonical Memory allowlist required')
            allowed=tuple('memory:'+mid for mid in memory_ids)
            if not allowed:return dict(fallback,reason='no_authorized_origins',prepared_memory_ids=[],origin_scan_exhaustive=True,origin_limit_reason=None)
            suffix=' AND origin_id IN ('+','.join('?' for _ in allowed)+')'
        if type(origin_scan_limit) is not int or not 1<=origin_scan_limit<=65536 or type(eligible_limit) is not int or not 1<=eligible_limit<=256:raise ValueError('invalid origin work bounds')
        permitted=[];after='';scanned=0;origin_exhaustive=False;origin_reason=None
        try:
            # Page raw rows, but spend the eligibility quota only on current,
            # authorized origins. Raw work is separately bounded, never hidden.
            while len(permitted)<eligible_limit and scanned<origin_scan_limit:
                take=min(64,origin_scan_limit-scanned)
                with index.connect() as db:
                    if len(allowed)+3>db.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER):return dict(fallback,reason='authorized_pool_sql_limit',prepared_memory_ids=[])
                    roots=db.execute(f'SELECT origin_id,origin,digest,codec,window_count FROM {self._origins} WHERE origin_id LIKE ? AND origin_id>?'+suffix+' ORDER BY origin_id LIMIT ?', (kind+':%',after,*allowed,take)).fetchall()
                if not roots:origin_exhaustive=True;break
                for row in roots:
                    after=row[0];scanned+=1
                    try:fresh,actual,_,current=self._origin(principal,brain,json.loads(row[1]))
                    except (AccessDenied,KeyError,ValueError,DocumentError):continue
                    if fresh.urdyn_id!=h.urdyn_id:raise ValueError('Brain binding changed')
                    if actual!=row[0]:return dict(fallback,reason='origin_identity_mismatch')
                    if current==row[2]:permitted.append(row)
                    if len(permitted)>=eligible_limit:break
                if len(roots)<take and after==roots[-1][0]:origin_exhaustive=True;break
        except (OSError,sqlite3.DatabaseError):return dict(fallback,reason='index_absent_or_unavailable')
        if not origin_exhaustive:origin_reason='eligible_origin_limit' if len(permitted)>=eligible_limit else 'origin_scan_work_limit'
        origin_diagnostic=dict(origin_scan_exhaustive=origin_exhaustive,origin_limit_reason=origin_reason)
        fallback.update(origin_diagnostic)
        if not permitted:return dict(fallback,reason='no_prepared_origins')
        try:loaded=self._codec(h)
        except Exception as exc:return dict(fallback,reason='encoder_unavailable',detail=type(exc).__name__)
        if loaded is None:return dict(fallback,reason='encoder_not_prepared')
        s,model,tok,codec=loaded;qspans=windows(query,tok,codec['limit'])
        if len(qspans)>32:return dict(fallback,reason='query_window_bound')
        try:
            import numpy as np
            view=getattr(model,'for_queries',None);qmodel=view() if callable(view) else model
            q=np.concatenate([s.embed(qmodel,[query[a:b]]) for a,b in qspans])
        except Exception as exc:return dict(fallback,reason='query_encoding_failed',detail=type(exc).__name__)
        import numpy as np
        matches={};examined=0;bounded=not origin_exhaustive;authorized=0;prepared=[];rank_pruned=False
        for oid,raw,digest,stored_codec,count in permitted:
            origin=json.loads(raw)
            try:fresh,actual_key,text,current=self._origin(principal,brain,origin)
            except (AccessDenied,KeyError,ValueError,DocumentError):continue
            if fresh.urdyn_id!=h.urdyn_id:raise ValueError('Brain binding changed')
            if actual_key!=oid:return dict(fallback,reason='origin_identity_mismatch')
            try:stored=json.loads(stored_codec)
            except ValueError:return dict(fallback,reason='invalid_stored_codec')
            if type(stored) is not dict:return dict(fallback,reason='invalid_stored_codec')
            if current!=digest or {k:v for k,v in stored.items() if k!='window_batch_size'}!=codec:continue
            authorized+=1
            epistemic=self.neural._resolve(principal,brain,origin['memory_id'])[1].epistemic_state if kind=='memory' else 'document_observation_not_factual_verification'
            with index.connect() as db:
                db.execute('BEGIN')
                binding=db.execute(f'SELECT digest,codec,window_count FROM {self._origins} WHERE origin_id=?',(oid,)).fetchone()
                if binding!=(digest,stored_codec,count):return dict(fallback,reason='index_generation_changed_during_read')
                rows=db.execute(f'SELECT start,end,vector,checksum FROM {self._windows} WHERE origin_id=? ORDER BY start LIMIT ?',(oid,scan_limit-examined+1)).fetchall()
            partial=len(rows)>scan_limit-examined
            if partial:bounded=True;rows=rows[:scan_limit-examined]
            if not partial and len(rows)!=count:return dict(fallback,reason='incomplete_window_publication')
            source_chunks=None
            if kind=='source':
                from urdyn._chunk import chunk_evidence
                ref=DocumentReference.from_dict(origin['source_reference']);source_chunks=chunk_evidence(fresh.get_evidence(ref.evidence_id))
            cursor=0
            for a,b,blob,checksum in rows:
                if text[cursor:a].strip():return dict(fallback,reason='token_coverage_gap')
                cursor=max(cursor,b)
                if type(a) is not int or type(b) is not int or not isinstance(blob,bytes) or not 0<=a<b<=len(text) or len(blob)!=4*codec['dimensions'] or hashlib.sha256(blob).hexdigest()!=checksum:return dict(fallback,reason='corrupt_window_rebuild_required')
                vector=np.frombuffer(blob,dtype='<f4')
                if not np.isfinite(vector).all():return dict(fallback,reason='corrupt_window_rebuild_required')
                score=float(np.max(q@vector));examined+=1
                if not np.isfinite(score):return dict(fallback,reason='invalid_similarity')
                if kind=='memory':
                    item=dict(memory_id=origin['memory_id'],canonical_origin=origin,canonical_digest=current,start=a,end=b,
                        text=text[a:b],score=score,epistemic_status=epistemic,semantic_status='similarity_only')
                    key=(oid,)
                    if key not in matches or matches[key]['score']<score:matches[key]=item
                else:
                    for chunk in source_chunks:
                        if chunk.start>=b or chunk.end<=a:continue
                        cref=replace(ref,chunk_id=f'{ref.evidence_id}#{chunk.chunk_index}',chunk_index=chunk.chunk_index,chunk_count=chunk.chunk_count,start=chunk.start,end=chunk.end)
                        key=(oid,chunk.chunk_index)
                        item=dict(canonical_origin=origin,canonical_digest=current,reference=cref.to_dict(),text=chunk.text,
                            matched_window=[a,b],score=score,epistemic_status=epistemic,semantic_status='similarity_only')
                        if key not in matches or matches[key]['score']<score:matches[key]=item
                if len(matches)>64:
                    rank_pruned=True
                    keep=sorted(matches,key=lambda k:(-matches[k]['score'],k))[:32];matches={k:matches[k] for k in keep}
            if not partial and text[cursor:].strip():return dict(fallback,reason='token_coverage_gap')
            if not partial and kind=='memory':prepared.append(origin['memory_id'])
            if examined>=scan_limit:bounded=True;break
        if not authorized:return dict(fallback,reason='no_compatible_current_origins')
        chosen=sorted(matches.values(),key=lambda x:-x['score'])[:limit]
        for item in chosen:
            fresh,_,_,digest=self._origin(principal,brain,item['canonical_origin'])
            if fresh.urdyn_id!=h.urdyn_id or digest!=item['canonical_digest']:raise ValueError('origin changed during token retrieval')
        self.board.security.require(principal,brain,'read')
        result=dict(contract_version='urdyn-token-search-v1',state='ready',matches=chosen,
            authorized_windows_examined=examined,work_bound_reached=bounded,
            candidate_ranking='max window per original Memory/chunk; no text identity merging',
            factual_admission=False,informational_completeness='not_assessed',retrieval_exhaustiveness='not_assessed',
            encoder_model=codec['model_id'],**origin_diagnostic)
        if restricted:result.update(prepared_memory_ids=prepared,ranked_candidates_truncated=rank_pruned or len(matches)>limit)
        return result
