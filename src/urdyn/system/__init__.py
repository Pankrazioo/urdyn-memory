"""Experimental local orchestration. Associations propose; canonical query decides."""
from __future__ import annotations
import hashlib
import os
import sqlite3
import subprocess
from dataclasses import dataclass
from contextlib import contextmanager
from pathlib import Path
from typing import Callable
from uuid import uuid4
from urdyn import BrainRouter


class AccessDenied(PermissionError):
    pass


class SecurityAdapter:
    """Caller-supplied identity; policy checked for every operation (no authentication)."""
    def __init__(self, authorize: Callable[[str, str, str], bool]):
        self.authorize = authorize

    def require(self, principal, brain, operation):
        if not self.authorize(principal, brain, operation):
            raise AccessDenied((brain, operation))


@dataclass(frozen=True)
class Association:
    id: str
    trigger: str
    expansion: str
    relation: str
    memory_id: str
    digest: str
    proposer: str
    reviewer: str | None
    status: str


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


class NeuronExperience:
    """Brain-bound derived archive, indexed exact contextual triggers; bounded reads."""
    def __init__(self, path: Path, brain_id: str, capacity=10000):
        if type(capacity) is not int or capacity < 1:
            raise ValueError('positive capacity required')
        self.path, self.brain_id, self.capacity = Path(path), brain_id, capacity
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS identity (id TEXT PRIMARY KEY)')
            ids = db.execute('SELECT id FROM identity').fetchall()
            if ids and ids != [(brain_id,)]:
                raise ValueError('archive belongs to another Brain')
            db.execute('INSERT OR IGNORE INTO identity VALUES (?)', (brain_id,))
            db.execute('CREATE TABLE IF NOT EXISTS associations (id TEXT PRIMARY KEY, trigger TEXT, expansion TEXT, relation TEXT, memory_id TEXT, digest TEXT, proposer TEXT, reviewer TEXT, status TEXT)')
            db.execute('CREATE INDEX IF NOT EXISTS activation ON associations(trigger,status)')
            db.execute('CREATE TABLE IF NOT EXISTS contexts (association_id TEXT PRIMARY KEY, scope TEXT NOT NULL)')

    @classmethod
    def open_existing(cls, path, brain_id):
        """Read-only review lookup: never creates an archive or runs DDL."""
        obj=cls.__new__(cls)
        obj.path,obj.brain_id,obj.capacity=Path(path),brain_id,10000
        obj.read_only=True
        with obj.connect() as db:
            if db.execute('SELECT id FROM identity').fetchall()!=[(brain_id,)]:
                raise ValueError('archive belongs to another Brain')
        return obj

    @contextmanager
    def connect(self):
        db = (sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro', uri=True, timeout=2)
              if getattr(self,'read_only',False) else sqlite3.connect(self.path, timeout=2))
        try:
            with db:
                yield db
        finally:
            db.close()

    def propose(self, trigger, expansion, relation, memory, proposer, *, context=""):
        if not isinstance(context,str) or len(context)>128:
            raise ValueError("bounded context required")
        if relation not in {'synonym', 'distinction', 'exception', 'relation'}:
            raise ValueError('unknown relation')
        if any(not isinstance(x, str) or not x.strip() or len(x) > 256 for x in (trigger, expansion, proposer)):
            raise ValueError('bounded nonempty strings required')
        row = Association(uuid4().hex, trigger.casefold().strip(), expansion, relation,
                          memory.memory_id, digest(memory.content), proposer, None, 'proposed')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT count(*) FROM associations').fetchone()[0] >= self.capacity:
                raise ValueError('archive capacity reached')
            db.execute('INSERT INTO associations VALUES (?,?,?,?,?,?,?,?,?)', tuple(row.__dict__.values()))
            db.execute('INSERT INTO contexts VALUES (?,?)',(row.id,context))
        return row.id

    def review(self, association_id, reviewer, approve):
        if type(approve) is not bool:
            raise ValueError('approve must be bool')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT proposer,status FROM associations WHERE id=?', (association_id,)).fetchone()
            if row is None or row[0] == reviewer or row[1] != 'proposed':
                raise ValueError('separate reviewer and pending proposal required')
            db.execute('UPDATE associations SET reviewer=?,status=? WHERE id=?',
                       (reviewer, 'approved' if approve else 'rejected', association_id))

    def get(self, association_id):
        """Return (association, operational scope), or None; no canonical verdict."""
        with self.connect() as db:
            row=db.execute("SELECT a.*,COALESCE(c.scope,'') FROM associations a LEFT JOIN contexts c ON a.id=c.association_id WHERE a.id=?",(association_id,)).fetchone()
        return (Association(*row[:-1]),row[-1]) if row is not None else None

    def activate(self, text, limit=8):
        """Diagnostic raw approved rows only: no scope, currentness or completeness.

        Not an activation authorization; Motherboard uses contextual selection.
        """
        if type(limit) is not int or not 1 <= limit <= 32:
            raise ValueError('activation limit must be 1..32')
        with self.connect() as db:
            return tuple(Association(*r) for r in db.execute(
                'SELECT * FROM associations WHERE trigger=? AND status=? ORDER BY id LIMIT ?',
                (text.casefold().strip(), 'approved', limit)))


class Motherboard:
    """Local main adapter. Neuron results stay separate from canonical admission."""
    def __init__(self, router: BrainRouter, security: SecurityAdapter, archive_root: Path, *, brain_adapter=None, semantic_engine=None, neuron_adapter=None, profile=None):
        self.router, self.security, self.archive_root = router, security, Path(archive_root)
        # One user/organization profile outside every Brain; None keeps all
        # existing behaviour. Used only by the opt-in integrated_context profile.
        self.profile = profile
        from .adapters import BrainAdapter, SemanticEngine, NeuronAdapter
        self.brain_adapter = brain_adapter or BrainAdapter(router, security)
        self.semantic_engine = semantic_engine or SemanticEngine()
        self.neuron_adapter = neuron_adapter or NeuronAdapter()

    def incremental_information(self, *, operational=None, **options):
        from .incremental_information import IncrementalInformation
        return IncrementalInformation(self,operational,**options)

    def project_context(self,principal,brain,owner,scope,project,operational,**controls):
        from .consolidation import project_context
        return project_context(self,principal,brain,owner,scope,project,operational,**controls)

    def project_overview(self,principal,brain,owner,scope,project,operational,**controls):
        from .consolidation import project_overview
        return project_overview(self,principal,brain,owner,scope,project,operational,**controls)

    def prepare_project_semantics(self,principal,brain,owner,scope,project,operational,**controls):
        from .consolidation import prepare_semantic_page
        return prepare_semantic_page(self,principal,brain,owner,scope,project,operational,**controls)

    def token_index(self, *, operational=None):
        return self.semantic_engine.token_index(self,operational=operational)

    def clarifications(self, *, operational=None, **options):
        from .clarification import Clarification
        return Clarification(self,operational,**options)

    def natural_information(self, *, operational=None,declared_relations=True):
        from .natural_information import NaturalInformation
        return NaturalInformation(self,operational,declared_relations=declared_relations)

    def information(self, *, operational=None):
        from .information import Information
        return Information(self,operational)

    def neural_memory(self, *, operational=None):
        """Explicit progressive navigation service over canonical memory."""
        return self.neuron_adapter.neural_memory(self, operational=operational)

    def neural_document_context(self,principal,brain,task,*,budget=4000,mode='coverage',observer=None):
        """Opt-in structural set planning; legacy document policies unchanged."""
        from .neural_selection import compose
        return compose(self,principal,brain,task,budget=budget,mode=mode,observer=observer)

    def neural_context_plan(self,principal,brain,owner,scope,task,operational,*,budget=8192,mode='coverage',tags=()):
        """Reserve the existing operational packet before structural documents."""
        from .neural_selection import MODES
        from .document_context import compose_unified
        if mode not in MODES:raise ValueError('unknown neural mode')
        def documents(board,principal,brain,task,*,budget,policy_id):
            packet=board.neural_document_context(principal,brain,task,budget=budget,mode=mode)
            packet['status']='selected' if packet['context'] and packet['context']['items'] else 'no_selection'
            return packet
        return compose_unified(self,principal,brain,owner,scope,task,operational,budget=budget,
            policy_id='neural-'+mode+'-experimental-v1',tags=tags,document_composer=documents)

    def _open(self, principal, brain, operation):
        return self.brain_adapter.open(principal, brain, operation)

    def _archive(self, handle):
        return self.experience_archive(handle)

    def experience_archive(self, handle, *, read_only=False):
        """Archive for an already authorized Brain handle; not an access grant."""
        factory=NeuronExperience.open_existing if read_only else NeuronExperience
        return factory(self.archive_root / (digest(handle.urdyn_id) + '.sqlite'), handle.urdyn_id)

    def propose(self, principal, brain, trigger, expansion, relation, memory_id, *, context=""):
        handle = self._open(principal, brain, 'propose')
        memory = next((m for m in handle.state() if m.memory_id == memory_id), None)
        if memory is None:
            raise ValueError('current canonical supporting memory required')
        archive=self._archive(handle)
        aid=archive.propose(trigger, expansion, relation, memory, principal,context=context)
        return aid

    def review(self, principal, brain, association_id, *, approve):
        handle = self._open(principal, brain, 'review')
        self._archive(handle).review(association_id, principal, approve)

    def query(self, principal, brain, text, *, neurons=True, limit=20, context="", read_only_archive=False):
        if type(neurons) is not bool or type(read_only_archive) is not bool or not isinstance(context,str) or len(context)>128:
            raise ValueError("invalid neuron mode/context")
        handle = self._open(principal, brain, 'read')
        baseline = self.semantic_engine.query(handle, text, limit)
        result = {'canonical': baseline.to_dict(), 'associations': [], 'neuron_queries': [],
                  'neuron_status': 'disabled' if not neurons else 'available',
                  'association_semantics': 'reviewed proposals; support link is not entailment',
                  'neuron_expansion_limit': 4, 'neuron_expansions_truncated': False,
                  'informational_completeness': 'not_assessed'}
        if not neurons:
            return result
        try:
            archive=self.experience_archive(handle,read_only=True) if read_only_archive else self._archive(handle)
            activated, truncated = self.neuron_adapter.select(archive,text,context)
            result["activation_truncated"] = truncated
        except (OSError, sqlite3.Error) as exc:
            result['neuron_status'] = 'unavailable'
            result['neuron_error'] = type(exc).__name__
            return result
        # Revalidate revision and content; superseded support never reactivates.
        current = {m.memory_id: m for m in handle.state()} if activated else {}
        activated = tuple(r for r in activated if r.memory_id in current
                          and digest(current[r.memory_id].content) == r.digest)
        expansions={r.expansion.strip().casefold() for r in activated if r.relation=='synonym'}
        blocked=truncated or any(r.relation in {'distinction','exception'} for r in activated) or len(expansions)>1
        result['expansion_blocked'] = blocked
        result['expansion_block_reason'] = ('incomplete_group' if truncated else 'current_guard_or_conflict' if blocked else None)
        queried = set()
        for row in activated:
            result['associations'].append(dict(row.__dict__, brain_id=handle.urdyn_id,
                                               authorizes_execution=False))
            if row.relation == 'synonym' and not blocked:
                target=row.expansion.strip().casefold()
                if target in queried: continue
                queried.add(target)
                if len(result['neuron_queries']) >= 4:
                    result['neuron_expansions_truncated'] = True
                    continue
                self.security.require(principal, brain, 'read')
                result['neuron_queries'].append(self.semantic_engine.query(handle, row.expansion, limit).to_dict())
        return result


    def document_context(self, principal, brain, task, *, budget=4000):
        """Authorized, bounded document-only composition; canonical API unchanged."""
        from .composition import document_context
        return document_context(self._open(principal, brain, 'read'), task, budget)

    def document_context_v2(self,principal,brain,task,*,budget=4000,policy_id='p2-hybrid-v1',observer=None):
        """Opt-in v2; budget covers the complete context JSON, trace is host-side."""
        from .document_context import compose
        return compose(self,principal,brain,task,budget=budget,policy_id=policy_id,observer=observer)

    def document_read(self, principal, brain, passage, *, direction='around', window=3000):
        """Read the current text of a document around a passage it was given.

        `passage` is a delivered passage's chunk id (`<evidence_id>#<index>`).
        Only the CURRENT observation of a Source in this Brain is readable, under
        the same 'read' authorization as document context; a passage of an older
        observation is refused, so nothing outdated is presented as current.
        'around' starts a third of the window before the passage, 'next' at its
        end, 'previous' one window before its start. Exact text with offsets;
        provenance, not verified facts.
        """
        import re
        from urdyn._chunk import chunk_evidence
        from urdyn._documents import DocumentError, DocumentReference
        match = re.fullmatch(r'([0-9a-f]{32})#(\d{1,6})', passage) if isinstance(passage, str) else None
        if match is None or direction not in ('around', 'next', 'previous') or type(window) is not int or not 256 <= window <= 8000:
            raise DocumentError('invalid_argument', 'passage <evidence_id>#<index>, direction and window required')
        handle = self._open(principal, brain, 'read')
        evidence_id, index = match.group(1), int(match.group(2))
        source = next((s for s in handle.sources() if s.latest_observation.evidence_id == evidence_id), None)
        if source is None:
            raise DocumentError('not_current', 'Not a passage of a current document in this Brain')
        observation = source.latest_observation
        whole = DocumentReference(handle.urdyn_id, source.source_id, evidence_id, evidence_id, observation.digest)
        # Validates Brain, Source, current observation and digest before any chunking.
        total = handle.read_document_source(whole, offset=0, limit=1).total_characters
        from urdyn._store import MemoryStore
        with MemoryStore.open_existing(handle._db_path, brain_id=handle.urdyn_id) as store:
            evidence = store.get_evidence(evidence_id)
        chunks = chunk_evidence(evidence)
        if index >= len(chunks):
            raise DocumentError('invalid_reference', 'Chunk index out of range')
        chunk = chunks[index]
        start = {'around': max(0, chunk.start - window // 3), 'next': chunk.end,
                 'previous': max(0, chunk.start - window)}[direction]
        if start >= total:
            return dict(source_path=source.path, start=total, end=total, total_characters=total, text='',
                        next_offset=None, current=True)
        page = handle.read_document_source(whole, offset=start, limit=window)
        return dict(source_path=source.path, start=page.start, end=page.end, total_characters=page.total_characters,
                    text=page.text, next_offset=page.next_offset, current=True,
                    basis='exact current text of the file; provenance, not verified facts')

    def context_plan(self,principal,brain,owner,scope,task,operational,*,budget=8192,policy_id='p2-hybrid-v1',tags=()):
        from .document_context import compose_unified
        return compose_unified(self,principal,brain,owner,scope,task,operational,
            budget=budget,policy_id=policy_id,tags=tags)

    def contextual_memory(self, principal, brain, owner, scope, task, operational, *, budget=8192, tags=(), observer=None):
        """Opt-in natural operational context; relevance never establishes guards."""
        from .operational import text
        text(task,'task',8192)
        if observer is not None and not callable(observer):raise ValueError('callable host observer required')
        if operational.system is not self:raise ValueError('same Motherboard required')
        handle,binding=operational._open(principal,brain,owner,'read')
        if scope!=binding.scope:raise AccessDenied('scope mismatch')
        if type(budget) is not int or not 1024<=budget<=32768:raise ValueError('invalid budget')
        if not isinstance(tags,(list,tuple)) or len(tags)>32:raise ValueError('invalid tags')
        for tag in tags:text(tag,'tag',64)
        result=self.query(principal,brain,task,limit=1000,context=scope,read_only_archive=True)
        selected=self.semantic_engine.operational_candidates(result)
        retrieval=dict(candidates=selected,search_complete=result['canonical']['search_complete'],
                       incomplete_reasons=result['canonical']['incomplete_reasons'],
                       neuron_status=result['neuron_status'],neuron_associations=len(result['associations']),
                       neuron_expansions=len(result['neuron_queries']))
        retrieval['initial_ids']={h['memory']['memory_id'] for pool in [result['canonical'],*result['neuron_queries']] for h in pool['hits']}
        # Re-open through policy after retrieval; packet rechecks revisions and review.
        handle,binding=operational._open(principal,brain,owner,'read')
        from urdyn._lifecycle import lifecycle
        with lifecycle(handle.path):
            return operational._packet(handle,binding,owner,task,tags=tags,budget=budget,retrieval=retrieval,observer=observer)

    def prepare_semantic(self, principal, brain):
        handle=self._open(principal,brain,'configure')
        return self.semantic_engine.prepare(handle)

    def invalidate(self, principal, brain, association_id, reason):
        handle=self._open(principal,brain,'review')
        self.neuron_adapter.invalidate(self._archive(handle),association_id,reason)


class IntegrationAdapter:
    """Bounded JSON protocol; explicit write endpoints still require host policy."""
    def __init__(self, motherboard):
        self.motherboard = motherboard

    def project_context(self,principal,request,operational):
        required={'brain','owner','scope','project'}
        optional={'task','budget','mode','tags','scan_limit','context_format'}
        if type(request) is not dict or not required<=set(request) or set(request)-required-optional:
            raise ValueError('exact project context request required')
        return self.motherboard.project_context(principal,request['brain'],request['owner'],request['scope'],request['project'],
            operational,**{k:v for k,v in request.items() if k in optional})

    def project_overview(self,principal,request,operational):
        required={'brain','owner','scope','project'}
        if type(request) is not dict or not required<=set(request) or set(request)-required-{'budget'}:
            raise ValueError('exact project overview request required')
        return self.motherboard.project_overview(principal,request['brain'],request['owner'],request['scope'],
            request['project'],operational,**{k:v for k,v in request.items() if k=='budget'})

    def consolidate_record(self,principal,request,operational):
        required={'brain','owner','key','category','value','origin','evidence_ids','organization'}
        optional={'conditions','expires_at','expected_revision','support_ids'}
        if type(request) is not dict or not required<=set(request) or set(request)-required-optional:
            raise ValueError('exact consolidation request required')
        if operational.system is not self.motherboard:raise ValueError('same Motherboard required')
        # Host invokes this method only with an existing write grant. Owner
        # declarations and importance still require the existing owner identity.
        return operational.put(principal,request['brain'],request['owner'],authorized=True,
            **{k:v for k,v in request.items() if k not in {'brain','owner'}})

    def consolidation_rebuild(self,principal,request,operational):
        required={'brain','owner','after','limit'}
        if type(request) is not dict or set(request)!=required:raise ValueError('exact rebuild request required')
        if operational.system is not self.motherboard:raise ValueError('same Motherboard required')
        from .consolidation import rebuild_page
        return rebuild_page(operational,principal,request['brain'],request['owner'],after=request['after'],limit=request['limit'])

    def neural_document_context(self,principal,request):
        if type(request) is not dict or set(request)!={'brain','task','budget','mode'}:
            raise ValueError('exact neural document request required')
        return self.motherboard.neural_document_context(principal,request['brain'],request['task'],
            budget=request['budget'],mode=request['mode'])

    def neural_context_plan(self,principal,request,operational):
        required={'brain','owner','scope','task','budget','mode'}
        if type(request) is not dict or not required<=set(request) or set(request)-required-{'tags'}:
            raise ValueError('exact neural context plan request required')
        return self.motherboard.neural_context_plan(principal,request['brain'],request['owner'],
            request['scope'],request['task'],operational,budget=request['budget'],mode=request['mode'],tags=request.get('tags',()))

    def document_context_v2(self,principal,request):
        if type(request) is not dict or set(request)!={'brain','task','budget','policy_id'}:
            raise ValueError('exact document v2 request required')
        return self.motherboard.document_context_v2(principal,request['brain'],request['task'],
            budget=request['budget'],policy_id=request['policy_id'])

    def context_plan(self,principal,request,operational):
        required={'brain','owner','scope','task','budget','policy_id'}
        if type(request) is not dict or not required<=set(request) or set(request)-required-{'tags'}:
            raise ValueError('exact context plan request required')
        return self.motherboard.context_plan(principal,request['brain'],request['owner'],
            request['scope'],request['task'],operational,budget=request['budget'],
            policy_id=request['policy_id'],tags=request.get('tags',()))

    def incremental_natural_information(self,principal,request,*,operational=None):
        if type(request) is not dict or set(request)!={'brain','question','limit','budget'}:raise ValueError('exact incremental request required')
        return self.motherboard.incremental_information(operational=operational).ask(principal,request['brain'],request['question'],limit=request['limit'],budget=request['budget'])

    def token_jobs(self,principal,request,*,operational=None):
        if type(request) is not dict or set(request)!={'brain','max_jobs','retry_deferred'}:raise ValueError('exact token job request required')
        return self.motherboard.token_index(operational=operational).process_jobs(principal,request['brain'],max_jobs=request['max_jobs'],retry_deferred=request['retry_deferred'])

    def token_reconcile(self,principal,request,*,operational=None):
        if type(request) is not dict or set(request)!={'brain','after','limit'}:raise ValueError('exact token reconcile request required')
        return self.motherboard.token_index(operational=operational).reconcile_page(principal,request['brain'],after=request['after'],limit=request['limit'])

    def token_purge(self,principal,request,*,operational=None):
        if type(request) is not dict or set(request)!={'brain','after','limit'}:raise ValueError('exact token purge request required')
        return self.motherboard.token_index(operational=operational).purge_page(principal,request['brain'],after=request['after'],limit=request['limit'])

    def token_search_v2(self,principal,request,*,operational=None):
        fields={'brain','query','kind','limit','scan_limit','origin_scan_limit','eligible_limit'}
        if type(request) is not dict or set(request)!=fields:raise ValueError('exact bounded token search request required')
        return self.motherboard.token_index(operational=operational).search(principal,request['brain'],request['query'],kind=request['kind'],limit=request['limit'],scan_limit=request['scan_limit'],origin_scan_limit=request['origin_scan_limit'],eligible_limit=request['eligible_limit'])

    def token_audit(self,principal,request,*,operational=None):
        if type(request) is not dict or set(request)!={'brain','origin'}:raise ValueError('exact token audit request required')
        return self.motherboard.token_index(operational=operational).audit(principal,request['brain'],request['origin'])

    def token_enqueue(self,principal,request,*,operational=None):
        if type(request) is not dict or set(request)!={'brain','origin'}:raise ValueError('exact token enqueue request required')
        return self.motherboard.token_index(operational=operational).enqueue(principal,request['brain'],request['origin'])

    def token_search(self,principal,request,*,operational=None):
        if type(request) is not dict or set(request)!={'brain','query','kind','limit','scan_limit'}:
            raise ValueError('exact token search request required')
        return self.motherboard.token_index(operational=operational).search(principal,request['brain'],request['query'],kind=request['kind'],limit=request['limit'],scan_limit=request['scan_limit'])

    def clarification_suggest(self,principal,request,*,operational=None):
        if type(request) is not dict or set(request)!={'brain','question','recipient','limit','budget'}:
            raise ValueError('exact clarification suggestion request required')
        return self.motherboard.clarifications(operational=operational).suggest(principal,request['brain'],request['question'],request['recipient'],limit=request['limit'],budget=request['budget'])

    def clarification_pending(self,principal,request,*,operational=None):
        if type(request) is not dict or set(request)!={'brain','limit','include_deferred'}:
            raise ValueError('exact clarification pending request required')
        return self.motherboard.clarifications(operational=operational).pending(principal,request['brain'],limit=request['limit'],include_deferred=request['include_deferred'])

    def clarification_answer(self,principal,request,*,operational=None):
        if type(request) is not dict or set(request)!={'brain','proposal_id','expected_revision','answer','correction'}:
            raise ValueError('exact clarification answer request required')
        return self.motherboard.clarifications(operational=operational).answer(principal,request['brain'],request['proposal_id'],request['expected_revision'],request['answer'],correction=request['correction'])

    def supported_natural_information(self,principal,request,*,operational=None):
        if type(request) is not dict or set(request)!={'brain','question','limit','budget'}:
            raise ValueError('exact supported natural question request required')
        return self.motherboard.natural_information(operational=operational).ask(principal,request['brain'],request['question'],limit=request['limit'],budget=request['budget'],typed=True)

    def natural_information(self,principal,request,*,operational=None):
        if type(request) is not dict or set(request)!={'brain','question','limit','budget'}:
            raise ValueError('exact natural question request required')
        return self.motherboard.natural_information(operational=operational).ask(principal,request['brain'],request['question'],limit=request['limit'],budget=request['budget'])

    def information_catalog(self,principal,request,*,operational=None):
        if type(request) is not dict or set(request)!={'brain','memory_id'}:
            raise ValueError('exact information catalog request required')
        return self.motherboard.information(operational=operational).catalog(principal,request['brain'],request['memory_id'])

    def information_plan(self,principal,request,*,operational=None):
        if type(request) is not dict or set(request)!={'brain','memory_ids','requirements','conditions','budget'}:
            raise ValueError('exact information plan request required')
        return self.motherboard.information(operational=operational).plan(principal,request['brain'],request['memory_ids'],request['requirements'],conditions=request['conditions'],budget=request['budget'])

    def inspect_neuron(self,principal,request,*,operational=None):
        if type(request) is not dict or set(request)!={'brain','memory_id','depth','allow_history'}:
            raise ValueError('exact neuron inspection request required')
        return self.motherboard.neural_memory(operational=operational).inspect(
            principal,request['brain'],request['memory_id'],depth=request['depth'],allow_history=request['allow_history'])

    def navigate_neurons(self,principal,request,*,operational=None):
        required={'brain','memory_id'}
        controls={'max_depth','max_nodes','fanout','allow_history','include_provisional','mode'}
        if type(request) is not dict or not required<=set(request) or set(request)-required-controls:
            raise ValueError('exact neuron navigation request required')
        return self.motherboard.neural_memory(operational=operational).navigate(
            principal,request['brain'],request['memory_id'],**{k:request[k] for k in controls if k in request})

    def neuron_evidence(self,principal,request,*,operational=None):
        if type(request) is not dict or set(request)!={'brain','memory_id','evidence_id','offset','limit','allow_history'}:
            raise ValueError('exact neuron Evidence request required')
        return self.motherboard.neural_memory(operational=operational).evidence(
            principal,request['brain'],request['memory_id'],request['evidence_id'],
            offset=request['offset'],limit=request['limit'],allow_history=request['allow_history'])

    def chronos(self,principal,request,*,operational=None):
        if type(request) is not dict or set(request)!={'brain','after','limit','recorded_before'}:
            raise ValueError('exact Chronos request required')
        return self.motherboard.neural_memory(operational=operational).chronos(
            principal,request['brain'],after=request['after'],limit=request['limit'],recorded_before=request['recorded_before'])

    @staticmethod
    def information_capabilities():
        return dict(contract_version='urdyn-information-capabilities-v3',
            natural_input='bounded EN/IT surface grammar; other syntax remains unsupported',
            acquisition='canonical admission first; derived offsets second; failed publication is pending_rebuild',
            watcher='proposals only; no autonomous admission or confirmation',
            clarification=dict(canonical_authority='Brain Evidence',default='disabled unless explicitly requested',
                answers=['yes','no','unknown','correct','defer'],proposal_limit=1,pending_default=8,
                authorization=['read','write','clarify_index','clarify_propose','clarify_receive','clarify_answer','clarify_relation_read','declare'],
                retention='canonical history retained; physical purge not implemented'),
            token_index=dict(recipe='token-offset-windows-v2',preparation='cooperative jobs or explicit batch; compatible existing encoder required',
                origin_limits='authorization/currentness before eligibility quota; separate raw-work limit reported',
                retention='explicit authorized historical purge; no forensic-erasure claim',
                legacy='truncation emits sanitized SemanticTruncationWarning; audit available; no global coverage guarantee',
                coverage='full nonwhitespace for ready current origins, not semantic sufficiency',rebuild='from canonical text; derived index only'),
            qualification='experimental; independent validation required',authentication='host_asserted_not_authenticated')

    @staticmethod
    def neural_capabilities():
        return {'contract_version':'urdyn-neural-capabilities-experimental-v1',
            'neuron_contract':'urdyn-neuron-experimental-v1',
            'chronos_contract':'urdyn-chronos-experimental-v1',
            'navigation_modes':['bfs','blt','bltf'],
            'qualification':'foundation_only; not complete architecture or Aster qualification',
            'authentication':'host_asserted_not_authenticated'}

    @staticmethod
    def capabilities():
        from .passage_policy import CONTRACT,POLICIES
        from .reliability import _implementation
        from importlib.metadata import version,PackageNotFoundError
        try:installed_version=version('urdyn-memory')
        except PackageNotFoundError:installed_version=None
        return {'contract_version':'urdyn-capabilities-experimental-v1',
            'installed_distribution_version':installed_version,
            'implementation_sha256':_implementation(),'source_reference':'host-supplied; not inferred from package metadata',
            'quality_generalization':'not_qualified','legacy_defaults_unchanged':True,
            'document_contract':CONTRACT,'document_policies':list(POLICIES),
            'context_plan_contract':'urdyn-context-plan-experimental-v3',
            'project_context_contracts':['urdyn-project-context-experimental-v1','urdyn-project-context-compact-v1'],
            'document_budget_unit':'context_json_characters','max_document_budget':16000,
            'max_document_candidates':256,'max_enumerated_chunks':20000,
            'chunking_version':'paragraph-chunks-v1','cross_brain':False,
            'authentication':'NOT PROVIDED','continuation':'manual canonical consultation v1',
            'capture':'urdyn-payload-receipt-v1','backup':'urdyn-operational-backup-v1'}

    def query(self, principal, request):
        if not isinstance(request, dict) or set(request) != {'brain', 'text'}:
            raise ValueError('exact brain/text query request required')
        if not isinstance(request['text'], str) or len(request['text']) > 8192:
            raise ValueError('text exceeds integration bound')
        return self.motherboard.query(principal, request['brain'], request['text'])

    def operational_context(self, principal, request, operational):
        """Read-only local protocol; host identity is not authentication."""
        if operational.system is not self.motherboard or not isinstance(request,dict) or set(request)!={'brain','owner','task','tags','budget'}:
            raise ValueError('exact operational context request and same Motherboard required')
        return operational.packet(principal,request['brain'],request['owner'],request['task'],tags=request['tags'],budget=request['budget'])

    def contextual_memory(self, principal, request, operational, *, observer=None):
        if not isinstance(request,dict) or not {'brain','owner','scope','task','budget'}<=set(request) or set(request)-{'brain','owner','scope','task','budget','tags'}:
            raise ValueError('exact contextual memory request required')
        return self.motherboard.contextual_memory(principal,request['brain'],request['owner'],request['scope'],request['task'],operational,budget=request['budget'],tags=request.get('tags',()),observer=observer)

    @staticmethod
    def capture_payload(raw, destination, *, authorized=False):
        """Explicit host persistence of exact JSON bytes; never automatic."""
        from .reliability import capture_payload
        return capture_payload(raw,destination,authorized=authorized)

    @staticmethod
    def verify_payload(root, *, expected_receipt_sha256):
        from .reliability import verify_payload
        return verify_payload(root,expected_receipt_sha256=expected_receipt_sha256)

    def capture_context(self, principal, request, operational, destination, *, authorized=False):
        """Serialize the API response once at host boundary, no LLM rewriting."""
        from .reliability import capture_payload, encode, IntegrityError
        if authorized is not True:raise IntegrityError('explicit persistence authorization required')
        handle,_=operational._open(principal,request['brain'],request['owner'],'read')
        if any(Path(destination).resolve().is_relative_to(p.resolve()) for p in (handle.path,self.motherboard.archive_root)):raise IntegrityError('capture must be outside Brain and review store')
        packet=self.contextual_memory(principal,request,operational)
        return capture_payload(encode(packet),destination,authorized=True)

    def backup_operational(self, principal, brain, owner, operational, destination, **controls):
        from .reliability import create_operational_backup
        return create_operational_backup(self,principal,brain,owner,operational,destination,**controls)

    @staticmethod
    def restore_operational(source, destination, **controls):
        from .reliability import restore_operational_backup
        return restore_operational_backup(source,destination,**controls)

    @staticmethod
    def git_receipt(repository):
        """Read-only commit and dirty receipt; no remote access or hook execution."""
        root = Path(repository).resolve()
        env = {k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_SYSTEM='/dev/null',
                   GIT_CONFIG_GLOBAL='/dev/null', GIT_TERMINAL_PROMPT='0')
        def git(*args):
            return subprocess.run(['/usr/bin/git', '--no-optional-locks',
                                   '-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=/dev/null',
                                   '-c', 'submodule.recurse=false', '-C', str(root), *args],
                                  env=env, check=True, capture_output=True, text=True, timeout=5).stdout.strip()
        top = Path(git('rev-parse', '--show-toplevel')).resolve()
        if top != root:
            raise ValueError('explicit repository worktree root required')
        # Refreshing status may run configured clean/process filters even without
        # a shell in our subprocess. Reject those repositories before status.
        try:
            git('config', '--name-only', '--get-regexp', r'^filter\..*\.(clean|smudge|process)$')
        except subprocess.CalledProcessError as exc:
            if exc.returncode != 1: raise
        else:
            raise ValueError('Git receipts do not support configured external filters')
        stat = root.stat()
        return {'head': git('rev-parse', 'HEAD'),
                'status': git('status', '--porcelain', '--ignore-submodules=all'),
                'repository': str(root), 'git_dir': git('rev-parse', '--absolute-git-dir'),
                'device': stat.st_dev, 'inode': stat.st_ino,
                'scope': 'point-in-time local observation; submodules excluded; no publication attested'}



class NeuronIntelligence:
    """Propose literal aliases from canonical sentences; never auto-approve.

    Restricted grammar is an experiment, not a general relation extractor.
    Canonical text remains untrusted data, including strings containing commands.
    """
    def __init__(self, motherboard):
        self.motherboard = motherboard

    def propose_aliases(self, principal, brain, memory_id):
        import re
        handle = self.motherboard._open(principal, brain, 'propose')
        memory = next((m for m in handle.state() if m.memory_id == memory_id), None)
        if memory is None:
            raise ValueError('current supporting memory required')
        # Whole sentence grammar only; does not interpret negation or modality.
        match = re.fullmatch(r'([\w -]{1,64}) means ([\w -]{1,64})\.', memory.content)
        if not match:
            return []
        left,right = (p.strip() for p in match.groups())
        return [self.motherboard.propose(principal,brain,left,right,'synonym',memory_id)]
