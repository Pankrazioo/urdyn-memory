"""Progressive canonical views and explicit episodes; no independent memory store."""
import dataclasses
import datetime as dt
import json
import sqlite3
from .neural_read import read_scope,current_scope

CONTRACT = 'urdyn-neuron-experimental-v1'
EPISODE = 'urdyn-episode-experimental-v1'


def _time(value):
    if value is None:return None
    if not isinstance(value,str):raise ValueError('ISO timestamp required')
    parsed=dt.datetime.fromisoformat(value)
    if parsed.tzinfo is None:raise ValueError('timezone-aware timestamp required')
    return parsed.astimezone(dt.timezone.utc)


def _record(memory):
    try:value=json.loads(memory.content)
    except ValueError:return None
    return value if isinstance(value,dict) else None


class NeuralMemory:
    """Brain-scoped read-through service. Host policy is not authentication.

    Identity is the canonical revision ID. Logical operational record IDs remain
    separate. Literal catalog excerpts never claim to be verified summaries.
    """
    def __init__(self,board,*,operational=None):
        if operational is not None and operational.system is not board:
            raise ValueError('same Motherboard required')
        self.board,self.operational=board,operational

    def _resolve(self,principal,brain,memory_id,history=False,*,_path=(),_budget=None):
        from . import AccessDenied
        if _budget is None:_budget=[256]
        _budget[0]-=1
        if _budget[0]<0 or memory_id in _path or len(_path)>8:raise ValueError('episode traversal bound/cycle')
        handle=self.board._open(principal,brain,'read')
        if history:self.board.security.require(principal,brain,'read_history')
        m=handle.get_memory(memory_id,allow_history=history)
        if m is None:raise KeyError('canonical revision unavailable')
        r=_record(m)
        if r and r.get('schema')=='urdyn-operational-v1':
            if self.operational is None:raise AccessDenied('operational scope binding required')
            authorized,binding=self.operational._open(principal,brain,r.get('owner'),'history' if history else 'read')
            if authorized.urdyn_id!=handle.urdyn_id:raise AccessDenied('Brain binding changed')
            if self.operational._decode(m,handle,binding) is None:raise ValueError('operational record identity mismatch')
            scope=current_scope(self,principal,brain)
            if scope is not None:current=scope.records(self.operational,handle,binding).get(r.get('record_id'))
            else:current=next((record for _,record in self.operational._current(handle,binding) if record.get('record_id')==r.get('record_id')),None)
            if current is None or current.get('status')!='active':raise AccessDenied('logical record withdrawn')
            if r.get('status')!='active':raise AccessDenied('operational record withdrawn')
            if r.get('category')=='experience':
                # Existing reviewed/current experience gate remains authoritative.
                packet=self.operational.packet(principal,brain,r['owner'],r['key'])
                if memory_id not in {i.get('memory_id') for i in packet.get('items',[])}:
                    raise AccessDenied('experience not admitted by operational gate')
        if r and r.get('schema')==EPISODE:
            if not isinstance(r.get('description'),str) or not 1<=len(r['description'])<=1024:raise ValueError('invalid episode description')
            _time(r.get('event_time'))
            if r.get('brain_id')!=handle.urdyn_id or not isinstance(r.get('members'),list) or len(r['members'])>128:
                raise ValueError('invalid episode binding')
            for mid in r['members']:
                self._resolve(principal,brain,mid,history,_path=(*_path,memory_id),_budget=_budget)
        return handle,m,r

    def inspect(self,principal,brain,memory_id,*,depth=0,allow_history=False):
        if type(depth) is not int or not 0<=depth<=4 or type(allow_history) is not bool:
            raise ValueError('invalid depth/history')
        h,m,r=self._resolve(principal,brain,memory_id,allow_history)
        result=dict(contract_version=CONTRACT,brain_id=h.urdyn_id,neuron_id=m.memory_id,
            canonical_ref={'brain_id':h.urdyn_id,'memory_id':m.memory_id},memory_kind=m.kind,
            epistemic_status=m.epistemic_state,status='current' if h.get_memory(m.memory_id) else 'historical',depth=depth)
        if depth>=1:
            value=r.get('value') if r and r.get('schema')=='urdyn-operational-v1' else m.content
            literal=value if isinstance(value,str) else json.dumps(value,ensure_ascii=False,sort_keys=True)
            result['catalog']=dict(recorded_at=m.recorded_at.isoformat(),event_time=r.get('event_time') if r and r.get('schema')==EPISODE else None,
                excerpt=literal[:256],excerpt_is_literal=isinstance(value,str),excerpt_basis='canonical value' if r and r.get('schema')=='urdyn-operational-v1' else 'canonical content',knowledge_category=r.get('category') if r and r.get('schema')=='urdyn-operational-v1' else None,topic=r.get('key') if r and r.get('schema')=='urdyn-operational-v1' else None,
                context_ref=r.get('scope') if r and r.get('schema')=='urdyn-operational-v1' else None,
                importance=None,importance_basis=None,recording_reason=None,
                conditions=r.get('conditions') if r and r.get('schema')=='urdyn-operational-v1' else None,
                canonical_provenance_count=len(m.evidence_ids),index_state='canonical_view',
                logical_record_id=r.get('record_id') if r and r.get('schema')=='urdyn-operational-v1' else None)
            if r and r.get('organization'):
                org=r['organization']
                result['catalog'].update(project=org['project'],information_role=org['role'],activity_status=org['status'],
                    importance=org['importance'],importance_basis='explicit_owner_declaration' if org['importance']!='normal' else 'not_asserted')
        if depth>=2:
            edges=[]
            if m.supersedes:
                from . import AccessDenied
                try:self._resolve(principal,brain,m.supersedes,True)
                except (AccessDenied,KeyError):result['relations_omitted']=True
                else:edges.append(dict(type='supersedes',target={'brain_id':h.urdyn_id,'memory_id':m.supersedes},basis='canonical_explicit',provenance=m.memory_id))
            for eid in m.evidence_ids:
                edges.append(dict(type='supported_by' if eid in m.supporting_evidence_ids else 'references',target={'brain_id':h.urdyn_id,'evidence_id':eid},basis='canonical_explicit',provenance=m.memory_id))
            if r and r.get('schema')==EPISODE:
                if r.get('brain_id')!=h.urdyn_id or not isinstance(r.get('members'),list) or len(r['members'])>128:
                    raise ValueError('invalid episode binding')
                for mid in r['members']:
                    # Recheck target permissions; no raw hidden endpoint emitted.
                    self._resolve(principal,brain,mid,allow_history)
                    edges.append(dict(type='episode_member',target={'brain_id':h.urdyn_id,'memory_id':mid},basis='inferred_unreviewed' if m.epistemic_state=='inferred' else 'explicit_declared',provenance=m.memory_id))
            if r and r.get('schema')=='urdyn-operational-v1':
                for mid in r.get('support_ids',[]):
                    from . import AccessDenied
                    try:self._resolve(principal,brain,mid,allow_history)
                    except (AccessDenied,KeyError):result['relations_omitted']=True
                    else:edges.append(dict(type='experience_support' if r.get('category')=='experience' else 'depends_on',
                        target={'brain_id':h.urdyn_id,'memory_id':mid},basis='canonical_explicit',
                        provenance=m.memory_id,applicability='use existing operational guards'))
                for relation in r.get('organization',{}).get('relations',[]):
                    from . import AccessDenied
                    try:self._resolve(principal,brain,relation['target'],allow_history)
                    except (AccessDenied,KeyError):result['relations_omitted']=True
                    else:edges.append(dict(type=relation['kind'],target={'brain_id':h.urdyn_id,'memory_id':relation['target']},
                        basis='inferred_unreviewed' if relation['certainty']=='hypothesis' else 'explicit_declared',
                        provenance=m.memory_id,author=r['proposer'],certainty=relation['certainty'],verification='consumer declaration; not independent verification'))
            for link in self.board.clarifications(operational=self.operational).supports(principal,brain,m.memory_id,allow_history=allow_history):
                provenance=link['provenance']
                edges.append(dict(type='contextual_support',target={'brain_id':h.urdyn_id,'memory_id':provenance['target_memory_id']},
                    basis='user_declared',provenance=provenance['evidence_id'],
                    verification='user_statement; not independent verification',relation_scope={'source_span':link['source_span'],'target_span':provenance['target_span'],'property':link['property']}))
            result['relations']=edges
        if depth>=3:
            result['canonical']=dataclasses.asdict(m)
            result['canonical']['recorded_at']=m.recorded_at.isoformat()
        if depth>=4:
            result['contextual_reconstruction']=dict(episode=r if r and r.get('schema')==EPISODE else None,
                related_episodes=self.episode_context(principal,brain,m.memory_id,allow_history=allow_history),
                explanation=None,causal_inference=False,completeness='not_assessed')
        # Recheck policy, scope and currency after all materialization.
        fresh,_,_=self._resolve(principal,brain,m.memory_id,allow_history)
        if fresh.urdyn_id!=h.urdyn_id:raise ValueError('Brain binding changed')
        self.board.security.require(principal,brain,'read')
        return result

    def episode(self,principal,brain,description,members,*,event_time=None,evidence_ids=(),origin="inferred"):
        if not isinstance(description,str) or not description.strip() or len(description)>1024:
            raise ValueError('bounded declared description required')
        if not isinstance(members,(list,tuple)) or not 1<=len(members)<=128 or len(set(members))!=len(members):
            raise ValueError('bounded distinct canonical members required')
        if origin not in ("inferred","declared"):raise ValueError("invalid episode origin")
        if origin=="declared":self.board.security.require(principal,brain,"declare")
        moment=_time(event_time)
        h=self.board._open(principal,brain,'write')
        # Reserve the new root's visit/depth so admission and later reads use
        # exactly the same aggregate authorization bounds across shared trees.
        traversal_budget=[255]
        for mid in members:
            target,_,_=self._resolve(principal,brain,mid,
                _path=('pending_episode',),_budget=traversal_budget)
            if target.urdyn_id!=h.urdyn_id:raise ValueError('Brain binding changed')
        if not isinstance(evidence_ids,(list,tuple)) or len(evidence_ids)>16:raise ValueError('bounded Evidence required')
        evidence=[h.get_evidence(eid) for eid in evidence_ids]
        record=dict(schema=EPISODE,brain_id=h.urdyn_id,description=description,members=list(members),
                    event_time=moment.isoformat() if moment else None,time_precision='instant' if moment else 'unknown',origin=origin,author=principal)
        self.board.security.require(principal,brain,'write')
        m=h.remember(json.dumps(record,ensure_ascii=False,sort_keys=True,separators=(',',':')),evidence=evidence,epistemic_state='user_asserted' if origin=='declared' else 'inferred')
        try:
            self._episode_index(h).publish(m.memory_id,members);index_state='available'
        except (OSError,ValueError,sqlite3.DatabaseError):index_state='pending_rebuild'
        return {'brain_id':h.urdyn_id,'neuron_id':m.memory_id,'epistemic_status':m.epistemic_state,'index_state':index_state}

    def chronos(self,principal,brain,*,after=0,limit=32,recorded_before=None):
        """Bounded acquisition history; event time is separate and never guessed."""
        before=_time(recorded_before);h=self.board._open(principal,brain,'read');rows=h.memory_refs(after=after,limit=limit)
        items=[]
        from . import AccessDenied
        for sequence,mid,kind,state,recorded,supersedes,old in rows:
            if before and _time(recorded)>before:continue
            try:item=self.inspect(principal,brain,mid,depth=1,allow_history=True)
            except (AccessDenied,KeyError):continue
            item['sequence']=sequence;items.append(item)
        self.board.security.require(principal,brain,'read')
        return dict(contract_version='urdyn-chronos-experimental-v1',brain_id=h.urdyn_id,items=items,
            next_cursor=rows[-1][0] if rows else after,page_full=len(rows)==limit,
            time_basis='canonical recording time; event sequence for traversal',
            historical_query=True,as_of_state_reconstruction=False,completeness='page_only')

    def query(self,principal,brain,text,*,limit=20,temporal=False):
        """Use catalog views on normal Core hits; no admission via navigation."""
        if type(limit) is not int or not 1<=limit<=64 or type(temporal) is not bool:
            raise ValueError('bounded neural query required')
        result=self.board.query(principal,brain,text,neurons=False,limit=limit)
        from . import AccessDenied
        items=[]
        for hit in result['canonical']['hits']:
            try:items.append(self.inspect(principal,brain,hit['memory']['memory_id'],depth=2))
            except (KeyError,AccessDenied):continue
        response=dict(contract_version=CONTRACT,items=items,retrieval='existing Core; catalog and explicit relations',
            informational_completeness='not_assessed',factual_admission=False)
        if temporal:response['chronos']=self.chronos(principal,brain,limit=min(limit,32))
        self.board.security.require(principal,brain,'read')
        return response

    def _build_document_map(self,principal,brain,reference,*,allow_history=False):
        """Exact derived hierarchy; map intervals are not canonical chunk IDs."""
        import hashlib,re
        from urdyn._chunk import chunk_evidence
        h=self.board._open(principal,brain,'read')
        if allow_history:self.board.security.require(principal,brain,'read_history')
        h.read_document_source(reference,offset=0,limit=1,allow_history=allow_history)
        evidence=h.get_evidence(reference.evidence_id);text=evidence.content
        if len(text)>1000000:raise ValueError('document map size bound exceeded')
        nodes=[];heading=None
        for match in re.finditer(r'\S[\s\S]*?(?=\n\s*\n|\Z)',text):
            if len(nodes)>=4096:raise ValueError('document map node bound exceeded')
            span=match.group();is_heading=span.startswith('#')
            node=dict(map_node_id=f'{evidence.evidence_id}:{match.start()}:{match.end()}',
                type='heading' if is_heading else 'paragraph',start=match.start(),end=match.end(),parent=heading)
            nodes.append(node)
            if is_heading:heading=node['map_node_id']
        chunks=[dict(chunk_index=c.chunk_index,start=c.start,end=c.end) for c in chunk_evidence(evidence)]
        # All accesses use canonical observation and live authorization again.
        h=self.board._open(principal,brain,'read')
        h.read_document_source(reference,offset=0,limit=1,allow_history=allow_history)
        return dict(contract_version='urdyn-document-map-experimental-v1',brain_id=h.urdyn_id,
            canonical_ref=reference.to_dict(),observation_digest=hashlib.sha256(text.encode()).hexdigest(),
            nodes=nodes,canonical_chunks=chunks,retrieval_profile=dict(structural=True,
                semantic='not_assessed',index_state='derived_request_local',format='paragraph-offsets-v1'),
            relations_basis='deterministic textual structure; not operational complementarity')

    def _episode_index(self,handle):
        import hashlib
        from .neural_index import EpisodeIndex
        path=self.board.archive_root/('neural-'+hashlib.sha256(handle.urdyn_id.encode()).hexdigest()+'.sqlite')
        return EpisodeIndex(path,handle.urdyn_id)

    def episode_context(self,principal,brain,memory_id,*,limit=16,allow_history=False):
        if type(limit) is not int or not 1<=limit<=32:raise ValueError('bounded episode lookup required')
        h,_,_=self._resolve(principal,brain,memory_id,allow_history)
        import sqlite3
        try:ids,status=self._episode_index(h).lookup(memory_id,limit)
        except (OSError,ValueError,sqlite3.DatabaseError):ids,status=(),'unavailable_rebuild_required'
        from . import AccessDenied
        episodes=[]
        for eid in ids:
            try:_,m,r=self._resolve(principal,brain,eid,allow_history)
            except (KeyError,AccessDenied,ValueError):continue
            if not r or r.get('schema')!=EPISODE or memory_id not in r['members']:continue
            episodes.append(dict(neuron_id=m.memory_id,description=r.get('description'),event_time=r.get('event_time'),
                recorded_at=m.recorded_at.isoformat(),epistemic_status=m.epistemic_state,origin=r.get('origin','unknown')))
        self.board.security.require(principal,brain,'read')
        return dict(episodes=episodes,index_state=status,coverage='service-published or explicitly rebuilt episodes; not all context',causal_inference=False)

    def rebuild_episode_page(self,principal,brain,*,after=0,limit=64,allow_history=False):
        """Idempotent bounded recovery after crash; no canonical changes."""
        if type(allow_history) is not bool:raise ValueError('boolean history required')
        h=self.board._open(principal,brain,'write');rows=h.memory_refs(after=after,limit=limit);count=0
        if allow_history:self.board.security.require(principal,brain,'read_history')
        from . import AccessDenied
        for _,mid,_,_,_,_,old in rows:
            if old:continue
            try:_,m,r=self._resolve(principal,brain,mid,allow_history)
            except (KeyError,AccessDenied):continue
            if r and r.get('schema')==EPISODE:
                self._episode_index(h).publish(mid,r['members']);count+=1
        self.board.security.require(principal,brain,'write')
        return dict(published=count,next_cursor=rows[-1][0] if rows else after,page_full=len(rows)==limit)

    def evidence(self,principal,brain,memory_id,evidence_id,*,offset=0,limit=4096,allow_history=False):
        """Read a bounded excerpt of canonical provenance attached to this node."""
        if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=16384:
            raise ValueError('invalid Evidence page')
        h,m,_=self._resolve(principal,brain,memory_id,allow_history)
        if evidence_id not in m.evidence_ids:
            from . import AccessDenied
            raise AccessDenied('Evidence not attached to authorized neuron')
        e=h.get_evidence(evidence_id)
        if offset>len(e.content):raise ValueError('Evidence offset outside content')
        import hashlib
        result=dict(brain_id=h.urdyn_id,memory_id=m.memory_id,evidence_id=e.evidence_id,
            kind=e.kind,recorded_at=e.recorded_at.isoformat(),sha256=hashlib.sha256(e.content.encode()).hexdigest(),
            start=offset,end=min(len(e.content),offset+limit),text=e.content[offset:offset+limit])
        self._resolve(principal,brain,memory_id,allow_history)
        return result

    def document_map(self,principal,brain,reference,*,allow_history=False):
        """Use acquired structural metadata; canon always validates currentness."""
        if type(allow_history) is not bool:raise ValueError('boolean history required')
        h=self.board._open(principal,brain,'read')
        if allow_history:self.board.security.require(principal,brain,'read_history')
        h.read_document_source(reference,offset=0,limit=1,allow_history=allow_history)
        try:cached=self._episode_index(h).load_map(reference.evidence_id,reference.source_id,reference.observation_digest)
        except (OSError,ValueError,sqlite3.DatabaseError):cached=None
        if cached is not None:
            # The cache is a navigation hint, never permission or factual evidence.
            h=self.board._open(principal,brain,'read')
            h.read_document_source(reference,offset=0,limit=1,allow_history=allow_history)
            cached['retrieval_profile']['index_state']='derived_persisted'
            return cached
        return self._build_document_map(principal,brain,reference,allow_history=allow_history)

    def prepare_document_map(self,principal,brain,reference):
        self.board._open(principal,brain,'write')
        view=self._build_document_map(principal,brain,reference)
        h=self.board._open(principal,brain,'write')
        h.read_document_source(reference,offset=0,limit=1)
        self._episode_index(h).publish_map(reference.evidence_id,reference.source_id,reference.observation_digest,view)
        return {'canonical_ref':reference.to_dict(),'map_state':'available','map_version':'paragraph-offsets-v1'}

    def seed_documents(self,principal,brain,paths):
        """Authorized Core observation first, reconstructible catalog second."""
        if not isinstance(paths,(list,tuple)) or not 1<=len(paths)<=32:raise ValueError('bounded explicit Source paths required')
        h=self.board._open(principal,brain,'write');results=h.seed(paths);receipts=[]
        from urdyn._documents import _reference,DocumentError
        for result in results:
            ref=_reference(h.urdyn_id,result.source,result.source.latest_observation)
            try:receipt=self.prepare_document_map(principal,brain,ref)
            except (OSError,ValueError,DocumentError,sqlite3.DatabaseError):receipt={'canonical_ref':ref.to_dict(),'map_state':'pending_rebuild'}
            receipts.append(dict(receipt,observation_status=result.status,factual_admission=False))
        return receipts

    def rebuild_incoming_page(self,principal,brain,*,after=0,limit=64):
        if self.operational is None:raise ValueError('operational binding required')
        binding=self.operational.bindings.get(brain)
        if binding is None:raise ValueError('operational binding required')
        from .consolidation import rebuild_page
        return rebuild_page(self.operational,principal,brain,binding.owner,after=after,limit=limit)

    @read_scope
    def navigate(self,principal,brain,memory_id,*,max_depth=1,max_nodes=32,fanout=16,
                 allow_history=False,include_provisional=False,mode='bfs',allowed_memory_ids=None):
        """Bounded typed traversal; inferred links require explicit inclusion."""
        if type(max_depth) is not int or not 0<=max_depth<=3 or type(max_nodes) is not int or not 1<=max_nodes<=128 or type(fanout) is not int or not 1<=fanout<=32 or type(include_provisional) is not bool or type(allow_history) is not bool or type(mode) is not str or mode not in {'bfs','blt','bltf'}:
            raise ValueError('invalid traversal bounds')
        allowed=None
        if allowed_memory_ids is not None:
            import re
            if type(allowed_memory_ids) is not list or len(allowed_memory_ids)>4096 or any(type(mid) is not str or not re.fullmatch('[0-9a-f]{32}',mid) for mid in allowed_memory_ids):raise ValueError('bounded canonical allowlist required')
            allowed=set(allowed_memory_ids)
            if memory_id not in allowed:
                from . import AccessDenied
                raise AccessDenied('root outside host candidate pool')
        import heapq,itertools
        tie=itertools.count();queue=[(0,0,next(tie),memory_id)];visited={};nodes=[];truncated=False;unavailable=set();incoming=None
        while queue and len(nodes)<max_nodes:
            hops,depth,_,mid=heapq.heappop(queue) if mode=='bltf' else queue.pop(0)
            if allowed is not None and mid not in allowed:continue
            if mid in visited:
                if depth<visited[mid]:truncated=True  # A depth-bound alternative was not expanded.
                continue
            visited[mid]=depth
            from . import AccessDenied
            try:node=self.inspect(principal,brain,mid,depth=2,allow_history=allow_history)
            except (KeyError,AccessDenied):
                if mid==memory_id:raise
                unavailable.add(mid);truncated=True
                continue
            nodes.append(node)
            if allowed is not None:
                node['relations']=[e for e in node.get('relations',[]) if 'memory_id' not in e['target'] or e['target']['memory_id'] in allowed]
            if node.get('relations_omitted'):truncated=True
            if mode!='bfs' and incoming is None:
                from .neural_incoming import load
                incoming=load(self,principal,brain,memory_id,allow_history)
            if depth>=max_depth:continue
            candidates=[e for e in node.get('relations',[]) if 'memory_id' in e['target'] and
                (e['basis']!='inferred_unreviewed' or include_provisional) and
                (e['type']!='supersedes' or allow_history)]
            if len(candidates)>fanout:truncated=True
            def enqueue(target,k):
                item=(k,depth+1,next(tie),target)
                if mode=='bltf':heapq.heappush(queue,item)
                else:queue.append(item)
            for edge in candidates[:fanout]:enqueue(edge['target']['memory_id'],hops)
            if incoming is not None:
                from .neural_incoming import edges
                previous=edges(self,principal,brain,incoming,mid,include_provisional)
                if allowed is not None:previous=[mid for mid in previous if mid in allowed]
                if len(previous)>fanout:truncated=True
                for source in previous[:fanout]:enqueue(source,hops+1)
        if unavailable:
            for node in nodes:
                node['relations']=[edge for edge in node.get('relations',[]) if edge['target'].get('memory_id') not in unavailable]
        for node in nodes:self._resolve(principal,brain,node['neuron_id'],allow_history)
        self.board.security.require(principal,brain,'read')
        remaining=bool(queue) if mode=='bfs' else any(mid not in visited or depth<visited[mid] for _,depth,_,mid in queue)
        incomplete=truncated or remaining or incoming is not None and not incoming['complete']
        result=dict(contract_version=CONTRACT,nodes=nodes,truncated=bool(incomplete),navigation_complete=not incomplete,
                    coverage='authorized visible relations within requested bounds; not complete Brain graph',
                    max_depth=max_depth,factual_admission=False,causal_inference=False)
        if incoming is not None:result.update(mode=mode,incoming_index_state=incoming['state'])
        return result
