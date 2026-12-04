"""Replaceable synchronous local contracts and concrete Engine adapters.

No source text, model output or association is interpreted as an executable command.
"""
from typing import Protocol
from dataclasses import dataclass
from pathlib import Path
import json
import os
import stat


class BrainPort(Protocol):
    """Trusted host port returning a public Urdyn-compatible handle.

    Consumers require urdyn_id/path, state/query, semantic_setup, remember,
    add_evidence/get_evidence; injected ports must enforce live authorization.
    This is dependency injection, not isolation from hostile plugins.
    """
    def open(self, principal, brain, operation): ...
    def document_candidates(self, principal, brain, task, **limits): ...


class SemanticPort(Protocol):
    def query(self, handle, text, limit): ...
    def prepare(self, handle): ...


class AssociationProvider(Protocol):
    """Optional LOCAL model. Caller owns sandbox/resources. Output is proposals only."""
    def propose(self, text: str) -> list[dict]: ...


class BrainAdapter:
    def __init__(self, router, security):
        self.router, self.security = router, security

    def open(self, principal, brain, operation):
        self.security.require(principal, brain, operation)
        return self.router.resolve(brain)

    def document_candidates(self,principal,brain,task,**limits):
        """Explicit authorized document port; request-local derived projection."""
        from .document_candidates import collect_candidates
        handle=self.open(principal,brain,'read')
        return handle,collect_candidates(handle,task,**limits)


class SemanticEngine:
    """Uses public Engine hybrid query; unavailable semantic channels stay explicit."""
    def __init__(self, *, document_reranker_dir=None):
        # Trusted host configuration only; never taken from agent requests.
        self.document_reranker_dir=document_reranker_dir
        self._document_reranker=None
        self._project_tokens={}
        import threading
        self._project_tokens_lock=threading.Lock()

    def token_index(self,board,*,operational=None,**options):
        from .token_index import TokenIndex
        return TokenIndex(board,operational,**options)

    def project_token_index(self,board,operational,*,value_windows=False):
        """Broker/board lifetime reuse; encoder lifetime remains Core-owned."""
        with self._project_tokens_lock:
            key=(board,operational,value_windows)
            if key not in self._project_tokens:
                from .token_index import VALUE_RECIPE
                options = {'recipe': VALUE_RECIPE} if value_windows else {}
                self._project_tokens[key] = self.token_index(board, operational=operational, **options)
            return self._project_tokens[key]

    def project_candidates(self,board,principal,brain,task,memory_ids,operational,*,minimum_score=.45,value_windows=False):
        """Token candidates on an already-authorized exact pool; no fact admission."""
        service=self.project_token_index(board,operational,**({"value_windows": True} if value_windows else {}))
        try:result=service.search(principal,brain,task,limit=32,memory_ids=list(memory_ids)) if memory_ids else dict(state='ready',matches=[],prepared_memory_ids=[],reason='empty_authorized_pool')
        except Exception as error:
            from . import AccessDenied
            if isinstance(error,AccessDenied):raise
            result=dict(state='deferred',reason='semantic_channel_unavailable',matches=[])
        prepared=set(result.get('prepared_memory_ids',()))
        scores={m['memory_id']:m['score'] for m in result['matches'] if m['memory_id'] in memory_ids and m['score']>=minimum_score}
        complete=(not memory_ids or result['state']=='ready' and prepared==set(memory_ids) and not result.get('work_bound_reached') and not result.get('ranked_candidates_truncated'))
        diagnostics={k:v for k,v in result.items() if k not in {'matches','prepared_memory_ids','detail'}}
        diagnostics.update(requested_origins=len(memory_ids),prepared_origins=len(prepared),index_coverage_complete=complete,
            minimum_score=minimum_score,semantic_status='similarity_only',fallback='authorized lexical/associative candidates when unavailable',factual_admission=False)
        if value_windows:diagnostics["recipe"]=service.recipe
        return scores,diagnostics

    def _get_document_reranker(self):
        if self.document_reranker_dir is None:return None
        if self._document_reranker is None:
            from .document_reranker import CrossEncoder
            self._document_reranker=CrossEncoder(self.document_reranker_dir)
        return self._document_reranker

    def document_rank_features(self,handle,task,passages):
        from .document_rank_signals import materialize
        try:
            return materialize(handle,task,passages,reranker_factory=self._get_document_reranker)
        except Exception as exc:
            from urdyn._documents import DocumentError
            if isinstance(exc,DocumentError):raise
            return None,{'status':'unavailable','reason':'rank_model_unavailable','detail':type(exc).__name__}

    def query(self, handle, text, limit):
        return handle.query(text, limit=limit)

    def prepare(self, handle):
        return handle.semantic_setup()

    def select_document_context(self,task,passages,brain_id,budget,*,policy_id,rank_signals=None):
        """Replaceable pure document policy; never changes canonical admission."""
        from .passage_policy import select
        return select(task,passages,brain_id,budget,policy_id=policy_id,rank_signals=rank_signals)

    def operational_candidates(self, result):
        """Experimental relevance over existing query channels; no admission.

        Compare value text, not repeated JSON envelope vocabulary. Weak semantic
        ties abstain. Thresholds are an explicit heuristic, not qualification.
        """
        from urdyn._relevance import tokens
        pools=[result['canonical'],*result['neuron_queries']]
        selected={}
        for pool in pools:
            query=tokens(pool['text']);rows=[]
            for hit in pool['hits']:
                try:record=json.loads(hit['memory']['content'])
                except (ValueError,TypeError):continue
                if not isinstance(record,dict) or record.get('schema')!='urdyn-operational-v1':continue
                value=record.get('value')
                content=value if isinstance(value,str) else json.dumps(value,ensure_ascii=False)
                overlap=len(query & tokens(content))/max(1,len(query))
                rows.append((hit,overlap,hit['semantic_score'] or 0.0))
            semantic=sorted((r[2] for r in rows),reverse=True)
            peak=semantic[0] if semantic else 0
            margin=peak-(semantic[1] if len(semantic)>1 else 0)
            for hit,overlap,similarity in rows:
                lexical=overlap>=0.25 and len(query & tokens(json.dumps(json.loads(hit['memory']['content'])['value'],ensure_ascii=False)))>=2
                semantic_clear=similarity>=0.55 and similarity==peak and margin>=0.06
                if not lexical and not semantic_clear:continue
                score=overlap+0.2*similarity
                mid=hit['memory']['memory_id']
                proposal=dict(score=score,channel='value_lexical' if lexical else 'semantic_margin',
                              query_decision=hit['decision'],semantic_score=hit['semantic_score'],
                              neuron_expansion=pool is not result['canonical'])
                if mid not in selected or score>selected[mid]['score']:selected[mid]=proposal
        return selected


class NeuronAdapter:
    def neural_memory(self,board,*,operational=None):
        from .neural import NeuralMemory
        return NeuralMemory(board,operational=operational)

    """Context-scoped indexed selection; distinct outputs block unsafe expansion."""
    def select(self, archive, text, context, limit=8):
        with archive.connect() as db:
            rows = db.execute('''SELECT a.* FROM associations a LEFT JOIN contexts c
                ON a.id=c.association_id WHERE a.trigger=? AND a.status='approved'
                AND COALESCE(c.scope,'')=? ORDER BY a.id LIMIT ?''',
                (text.casefold().strip(), context, limit+1)).fetchall()
        from . import Association
        return tuple(Association(*r) for r in rows[:limit]), len(rows)>limit

    def invalidate(self, archive, association_id, reason):
        if not isinstance(reason,str) or not reason.strip() or len(reason)>512:
            raise ValueError('bounded reason required')
        with archive.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS invalidations (id TEXT PRIMARY KEY, reason TEXT)')
            cursor=db.execute("UPDATE associations SET status='invalidated' WHERE id=? AND status IN ('approved','proposed')",(association_id,))
            if cursor.rowcount!=1: raise ValueError('active association required')
            db.execute('INSERT INTO invalidations VALUES (?,?)',(association_id,reason))


@dataclass(frozen=True)
class DocumentProposal:
    source: str
    sha256: str
    text: str


class LocalDocumentAdapter:
    """Explicit file allowlist root, bounded read, separate controlled recording."""
    def __init__(self, motherboard, root, max_bytes=65536):
        if type(max_bytes) is not int or max_bytes < 1: raise ValueError('positive size bound required')
        self.system, self.root, self.max_bytes=motherboard,Path(root).resolve(),max_bytes
        self._root_fd=os.open(self.root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)

    def close(self):
        if self._root_fd is not None:
            os.close(self._root_fd);self._root_fd=None

    def __del__(self):
        if getattr(self,'_root_fd',None) is not None: self.close()

    def inspect(self, relative_path):
        from . import digest
        path=Path(relative_path)
        if path.is_absolute() or not path.parts or any(p in ('..','.') for p in path.parts):
            raise ValueError('document outside allowlist')
        fd=os.dup(self._root_fd)
        try:
            for part in path.parts[:-1]:
                child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
                os.close(fd);fd=child
            source=os.open(path.parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
            try:
                before=os.fstat(source)
                if not stat.S_ISREG(before.st_mode): raise ValueError('regular document required')
                chunks=[];remaining=self.max_bytes+1
                while remaining:
                    chunk=os.read(source,min(remaining,65536))
                    if not chunk:break
                    chunks.append(chunk);remaining-=len(chunk)
                raw=b''.join(chunks);after=os.fstat(source)
                if (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_size,after.st_mtime_ns,after.st_ctime_ns):
                    raise ValueError('document changed during read')
            finally:os.close(source)
        except OSError as exc:
            raise ValueError('document cannot be opened inside allowlist') from exc
        finally:os.close(fd)
        if len(raw)>self.max_bytes: raise ValueError('document too large')
        text=raw.decode('utf-8')
        return DocumentProposal(str(self.root/path),digest(text),text)

    def record(self, principal, brain, proposal):
        from . import digest
        handle=self.system._open(principal,brain,'write')
        if not isinstance(proposal,DocumentProposal) or not isinstance(proposal.text,str) or len(proposal.text.encode('utf-8'))>self.max_bytes or digest(proposal.text)!=proposal.sha256:
            raise ValueError('invalid proposal digest/size')
        try: relative=Path(proposal.source).relative_to(self.root)
        except ValueError as exc: raise ValueError('proposal outside allowlist') from exc
        if self.inspect(relative)!=proposal: raise ValueError('proposal no longer matches inspected source')
        evidence=handle.add_evidence(json.dumps({'source':proposal.source,'sha256':proposal.sha256,
                                                'untrusted_text':proposal.text},ensure_ascii=False))
        return handle.remember(proposal.text,kind='note',evidence=[evidence])


class AgentContinuityAdapter:
    """Persist original task receipt; compare point-in-time observations.

    No cross-resource transaction or exclusion of concurrent Git writers is promised.
    Host-authorized canonical access can forge records; this is not authentication.
    """
    def __init__(self, motherboard, repository):
        self.system,self.repository=motherboard,Path(repository)

    def begin(self, principal, brain, task):
        from . import IntegrationAdapter, digest
        handle=self.system._open(principal,brain,'write')
        context=self.system.query(principal,brain,task)
        receipt=IntegrationAdapter.git_receipt(self.repository)
        if receipt['status']: raise ValueError('clean Git state required')
        envelope={'protocol':'urdyn-task-v1','brain_id':handle.urdyn_id,
                  'task_digest':digest(task),'receipt':receipt}
        evidence=handle.add_evidence(json.dumps(envelope,sort_keys=True))
        memory=handle.remember(task,kind='pending',evidence=[evidence])
        return {'memory_id':memory.memory_id,'receipt':receipt,'context':context}

    def finish(self, principal, brain, task_id, result, expected_head):
        from . import IntegrationAdapter, digest
        handle=self.system._open(principal,brain,'write')
        task=next((m for m in handle.state() if m.memory_id==task_id and m.kind=='pending'),None)
        if task is None: raise ValueError('current pending task required')
        bindings=[]
        for eid in task.evidence_ids:
            try: data=json.loads(handle.get_evidence(eid).content)
            except (ValueError,TypeError): continue
            if isinstance(data,dict) and data.get('protocol')=='urdyn-task-v1': bindings.append(data)
        if len(bindings)!=1: raise ValueError('unique originating task receipt required')
        bound=bindings[0]
        if bound.get('brain_id')!=handle.urdyn_id or bound.get('task_digest')!=digest(task.content):
            raise ValueError('invalid task receipt identity/integrity')
        receipt=IntegrationAdapter.git_receipt(self.repository)
        if bound.get('receipt')!=receipt or receipt['head']!=expected_head or receipt['status']:
            raise ValueError('Git differs from originating task receipt')
        # Observation at this point, not an atomic lock spanning Git and SQLite.
        evidence=handle.add_evidence(json.dumps(bound,sort_keys=True))
        return handle.remember(result,kind='note',supersedes=task_id,evidence=[evidence])


class ExperienceLearning:
    """Controlled proposal generation/consolidation; provider cannot approve itself."""
    def __init__(self, motherboard, provider: AssociationProvider):
        self.system,self.provider=motherboard,provider

    def learn(self, principal, brain, memory_id):
        handle=self.system._open(principal,brain,'propose')
        memory=next((m for m in handle.state() if m.memory_id==memory_id),None)
        if memory is None: raise ValueError('current support required')
        proposals=self.provider.propose(memory.content)
        if not isinstance(proposals,list) or len(proposals)>8: raise ValueError('provider proposal bound')
        for p in proposals:
            if not isinstance(p,dict) or set(p)!={'trigger','expansion','relation','context'}:
                raise ValueError('invalid provider output')
            if any(not isinstance(v,str) or len(v)>128 for v in p.values()) or any(not p[k].strip() for k in ('trigger','expansion','relation')): raise ValueError('invalid provider field')
            if p['relation'] not in {'synonym','relation','distinction','exception'}: raise ValueError('invalid relation')
        return [self.system.propose(principal,brain,memory_id=memory_id,**p) for p in proposals]

    def consolidate(self, principal, brain, text, context=''):
        handle=self.system._open(principal,brain,'review')
        archive=self.system._archive(handle)
        rows,truncated=self.system.neuron_adapter.select(archive,text,context,limit=32)
        if truncated: raise ValueError('consolidation requires complete bounded group')
        seen=set();removed=[]
        for row in rows:
            key=(row.expansion,row.relation,row.memory_id,row.digest)
            if key in seen:
                self.system.neuron_adapter.invalidate(archive,row.id,'duplicate reviewed association consolidated')
                removed.append(row.id)
            seen.add(key)
        return removed
