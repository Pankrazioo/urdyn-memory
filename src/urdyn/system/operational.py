"""Explicit local operational records over public canonical Engine APIs.

Host-supplied identities/policies are trusted, not authenticated. No automatic
personal-data extraction, factual inference, action execution or physical erase.
"""
import dataclasses
import datetime as dt
import json
import sqlite3
import threading
from uuid import uuid4
from collections.abc import Mapping
from urdyn._lifecycle import lifecycle

SCHEMA='urdyn-operational-v1'
CATEGORIES=frozenset({'identity','role','project','tool','preference','competence','procedure','constraint','decision','temporary','activity','experience'})
PERSONAL=frozenset({'identity','role','preference','competence'})
ORIGINS={'declared':'user_asserted','observed':'verified','inferred':'inferred','hypothesis':'inferred'}
CHECKS=frozenset({'tool_output','command_output','test_result','user_confirmation'})
EXPERIENCE_FIELDS=frozenset({'situation','objective','problem','solution','result','conditions','tools','avoid'})
# The most current records one binding (owner and project) may hold. A
# project's context and overview consider every current record of the project,
# up to this same number (consolidation.project_context), so a project can
# never hold records its searches would not see.
PROJECT_RECORD_LIMIT=10000


def encoded(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)


def timestamp(value):
    if value is None:return None
    if not isinstance(value,str):raise ValueError('timezone-aware ISO date required')
    parsed=dt.datetime.fromisoformat(value)
    if parsed.tzinfo is None:raise ValueError('timezone-aware ISO date required')
    return parsed.astimezone(dt.timezone.utc)


def text(value,name,limit=128):
    if not isinstance(value,str) or not value.strip() or len(value)>limit:raise ValueError('invalid '+name)
    return value


@dataclasses.dataclass(frozen=True)
class OperationalBinding:
    owner: str
    scope: str
    kind: str='personal'
    readers: tuple[str,...]=()

    def __post_init__(self):
        text(self.owner,'owner');text(self.scope,'scope')
        if self.kind not in ('personal','project'):raise ValueError('personal/project Brain required')
        if not isinstance(self.readers,tuple) or len(self.readers)>32:raise ValueError('bounded explicit readers required')
        for reader in self.readers:text(reader,'reader')


class OperationalMemory:
    """A scoped facade, not another store. Keys may be explicitly renamed on
    correction; record_id and Memory.supersedes preserve the logical lineage.
    Reads never expire, delete or supersede canonical data. state() is a full
    Engine history projection; the current-record cap is not a scan-cost bound.
    """
    def __init__(self, motherboard, bindings, *, clock=None):
        if not isinstance(bindings,Mapping) or any(not isinstance(v,OperationalBinding) for v in bindings.values()):raise ValueError('explicit operational bindings required')
        self.system=motherboard;self.bindings=dict(bindings)
        self.clock=clock or (lambda:dt.datetime.now(dt.timezone.utc))
        self._views={};self._views_guard=threading.Lock()

    def _open(self,principal,brain,owner,op):
        from . import AccessDenied
        binding=self.bindings.get(brain)
        if binding is None or owner!=binding.owner:raise AccessDenied('owner/binding mismatch')
        if principal!=owner and principal not in binding.readers:raise AccessDenied('no explicit sharing grant')
        return self.system.brain_adapter.open(principal,brain,op),binding

    def _decode(self,m,handle,binding):
        try:r=json.loads(m.content)
        except (ValueError,TypeError):return None
        if not isinstance(r,dict) or r.get('schema')!=SCHEMA:return None
        # A Brain may hold the records of several owners and scopes (projects):
        # each binding reads only its own. A record of this binding written for
        # another Brain is a copy, and is refused.
        if (r.get('owner'),r.get('scope'),r.get('brain_kind'))!=(binding.owner,binding.scope,binding.kind):return None
        if r.get('brain_id')!=handle.urdyn_id:raise ValueError('operational record identity mismatch')
        if r.get('category') not in CATEGORIES or r.get('origin') not in ORIGINS or r.get('status') not in ('active','revoked','deleted'):raise ValueError('invalid operational record')
        if m.epistemic_state!=ORIGINS[r['origin']]:raise ValueError('epistemic state mismatch')
        if r.get('required') and (r['category']!='constraint' or r['origin']!='declared' or r.get('proposer')!=binding.owner or not r.get('required_authorized')):raise ValueError('unauthorized required record')
        return r

    # A new key is refused at the ceiling, a revision of a current one is not.
    # Notes, documents and the records of other projects do not count.
    MAX_CURRENT_RECORDS=PROJECT_RECORD_LIMIT

    def _view(self,handle,binding):
        """The live view of this Brain and binding's current records (see operational_view)."""
        from .operational_view import OperationalView
        key=(str(handle.path),handle.urdyn_id,binding)
        with self._views_guard:
            return self._views.setdefault(key,OperationalView())

    def _current(self,handle,binding,*,state=None):
        """Current records of the binding, in event order. Without `state`, from the
        live view; with it, by decoding that state (the full scan)."""
        if state is None:return self._view(handle,binding).current(self,handle,binding)
        records=[];seen=set()
        for m in state:
            r=self._decode(m,handle,binding)
            if r is None:continue
            key=(r['category'],r['key'])
            if key in seen:raise ValueError('conflicting current keys require explicit correction')
            seen.add(key);records.append((m,r))
        return records

    @staticmethod
    def _support_issues(support_ids,current,now,*,tags=None,conflicts=None):
        """Direct operational dependencies, not historical Evidence tags.

        Review checks lifetime only; a review has no target task and cannot
        extend applicability. Reuse also checks guards and current conflicts.
        """
        issues=[]
        for mid in dict.fromkeys(support_ids):
            pair=current.get(mid)
            if pair is None or pair[1]['status']!='active':
                issues.append({'support_id':mid,'reason':'support_not_current'});continue
            record=pair[1]
            if record['expires_at'] is not None and timestamp(record['expires_at'])<=now:
                issues.append({'support_id':mid,'reason':'support_expired'});continue
            if conflicts is not None and mid in conflicts:
                issues.append({'support_id':mid,'reason':'support_conflict','conflicts_with':conflicts[mid]})
            if tags is not None and (missing:=sorted(set(record['conditions'])-set(tags))):
                issues.append({'support_id':mid,'reason':'support_conditions_not_satisfied',
                               'required_conditions':record['conditions'],'missing_conditions':missing})
        return issues

    @staticmethod
    def _conflict_map(handle,current_ids):
        conflicts={}
        for conflict in handle.open_conflicts():
            members=[mid for mid in conflict.memory_ids if mid in current_ids]
            if len(members)!=len(conflict.memory_ids):continue
            for mid in members:conflicts.setdefault(mid,set()).update(x for x in members if x!=mid)
        return {mid:sorted(others) for mid,others in conflicts.items()}

    def put(self,principal,brain,owner,*,key,category,value,origin,evidence_ids,
            conditions=(),required=False,required_authorized=False,expires_at=None,
            expected_revision=None,authorized=False,share_personal=False,support_ids=(),organization=None):
        handle,binding=self._open(principal,brain,owner,'propose' if category=='experience' else 'write')
        if authorized is not True:raise ValueError('explicit useful/authorized collection required')
        text(key,'key')
        if category not in CATEGORIES or origin not in ORIGINS:raise ValueError('unknown category/origin')
        if type(required) is not bool or type(required_authorized) is not bool or type(share_personal) is not bool:raise ValueError('boolean controls required')
        if origin=='declared' and principal!=owner:raise ValueError('declared user facts require owner action')
        if required and not (category=='constraint' and origin=='declared' and principal==owner and required_authorized):raise ValueError('only explicit owner-authorized constraints can be REQUIRED')
        if binding.kind=='project' and category in PERSONAL and not (share_personal and principal==owner):raise ValueError('personal data cannot be implicitly shared with project Brain')
        if not isinstance(conditions,(list,tuple)) or len(conditions)>16:raise ValueError('bounded conjunctive conditions required')
        for tag in conditions:text(tag,'condition',64)
        timestamp(expires_at)
        if not isinstance(evidence_ids,(list,tuple)) or not 1<=len(evidence_ids)<=8:raise ValueError('1..8 canonical Evidence references required')
        evidence=[handle.get_evidence(eid) for eid in evidence_ids]
        if origin=='observed' and not any(e.kind in CHECKS for e in evidence):raise ValueError('observed record requires designated check Evidence')
        if not isinstance(support_ids,(list,tuple)) or len(support_ids)>8:raise ValueError('bounded canonical support links required')
        if category=='experience':
            if origin!='inferred' or not isinstance(value,dict) or set(value)!=EXPERIENCE_FIELDS:raise ValueError('structured experience proposal required; no automatic factual promotion')
        if len(encoded(value))>4096:raise ValueError('bounded record value required')
        if organization is not None:
            from .consolidation import validate_organization
            self._open(principal,brain,owner,'read')
            organization=validate_organization(organization,principal,owner)
        with lifecycle(handle.path):
            records=self._current(handle,binding);by_id={m.memory_id:(m,r) for m,r in records}
            old=None
            if expected_revision is not None:
                old=by_id.get(expected_revision)
                if old is None or old[1]['category']!=category:raise ValueError('current matching revision required')
                if principal!=owner and not (old[1]['proposer']==principal and (old[1]['origin'] in ('inferred','hypothesis') or old[1]['origin']=='observed' and origin=='observed')):raise ValueError('owner must authorize correction of established profile')
            if any(r['category']==category and r['key']==key and (old is None or m.memory_id!=old[0].memory_id) for m,r in records):raise ValueError('explicit current revision required for correction')
            if old is None and len(records)>=self.MAX_CURRENT_RECORDS:raise ValueError('current-record limit reached; revise or withdraw a record')
            for mid in support_ids:
                if mid not in by_id or by_id[mid][1]['status']!='active':raise ValueError('current same-owner/scope canonical support required')
            if organization is not None:
                for relation in organization['relations']:
                    target=by_id.get(relation['target'])
                    if target is None or target[1]['status']!='active' or target[1].get('organization',{}).get('project')!=organization['project']:
                        raise ValueError('current same-project relation target required')
            record={'schema':SCHEMA,'record_id':old[1]['record_id'] if old else uuid4().hex,
                'version':old[1]['version']+1 if old else 1,'brain_id':handle.urdyn_id,
                'owner':owner,'scope':binding.scope,'brain_kind':binding.kind,'category':category,
                'key':key,'value':value,'origin':origin,'status':'active','proposer':principal,
                'conditions':list(dict.fromkeys(conditions)),'required':required,
                'required_authorized':required_authorized,'expires_at':expires_at,
                'sharing':'explicit_project' if share_personal else binding.kind,
                'collection_authorized':True,'consent_actor':principal,
                'support_ids':list(support_ids)}
            if organization is not None:record['organization']=organization
            kind='lesson' if category=='experience' else 'decision' if category=='decision' else 'note'
            memory=handle.remember(encoded(record),kind=kind,epistemic_state=ORIGINS[origin],
                supersedes=expected_revision,evidence=evidence,
                supporting_evidence=[e for e in evidence if e.kind in CHECKS] if origin=='observed' else ())
            receipt={'memory_id':memory.memory_id,'record_id':record['record_id'],'version':record['version']}
            if category=='experience':
                receipt['review_id']=self.system.experience_archive(handle).propose('experience:'+memory.memory_id,key,'relation',memory,principal,context=binding.scope)
            if organization is not None:
                from .consolidation import publish, rebuild_page
                from . import AccessDenied
                try:
                    publish(self,handle,binding,memory,record)
                    rebuild_page(self,principal,brain,owner)
                    receipt['consolidation_state']='available_derived'
                except AccessDenied:raise
                except Exception:
                    receipt['consolidation_state']='pending_rebuild'
            return receipt

    def review_experience(self,principal,brain,owner,review_id,*,approve):
        handle,binding=self._open(principal,brain,owner,'review');archive=self.system.experience_archive(handle)
        with lifecycle(handle.path):
            row=archive.get(review_id)
            if row is None:raise ValueError('unknown experience proposal')
            association,scope=row
            current={m.memory_id:(m,r) for m,r in self._current(handle,binding)}
            pair=current.get(association.memory_id)
            if pair is None or pair[1]['category']!='experience' or pair[1]['status']!='active':raise ValueError('current experience required')
            from . import digest
            if association.digest!=digest(pair[0].content) or association.trigger!='experience:'+association.memory_id or association.relation!='relation' or scope!=binding.scope or association.expansion!=pair[1]['key']:raise ValueError('invalid experience review binding')
            if approve:
                if not any(handle.get_evidence(eid).kind in CHECKS for eid in pair[0].evidence_ids):raise ValueError('actual check support required for reuse')
                if self._support_issues(pair[1]['support_ids'],current,self.clock()):raise ValueError('support no longer current')
            # Existing Neuron review enforces separate reviewer, pending state,
            # boolean approval and canonical Brain-bound derived archive.
            archive.review(review_id,principal,approve)
        return {'review_id':review_id,'approved':approve,'canonical_promotion':False}

    def withdraw(self,principal,brain,owner,memory_id,*,reason,mode='revoke',authorized=False):
        handle,binding=self._open(principal,brain,owner,'delete' if mode=='delete' else 'write')
        if principal!=owner or authorized is not True or mode not in ('revoke','delete'):raise ValueError('explicit owner withdrawal required')
        text(reason,'reason',512)
        with lifecycle(handle.path):
            current={m.memory_id:(m,r) for m,r in self._current(handle,binding)}
            if memory_id not in current:raise ValueError('current record required')
            m,r=current[memory_id];new=dict(r,value=None,status='deleted' if mode=='delete' else 'revoked',origin='declared',proposer=principal,required=False,required_authorized=False,version=r['version']+1)
            evidence=handle.add_evidence(reason,kind='user_statement')
            tomb=handle.remember(encoded(new),kind='invalidation',supersedes=m.memory_id,evidence=[evidence])
        return {'memory_id':tomb.memory_id,'mode':mode,'physical_erasure':False,'history_retained':True}

    def records(self,principal,brain,owner,*,history=False):
        if type(history) is not bool:raise ValueError('history must be boolean')
        handle,binding=self._open(principal,brain,owner,'history' if history else 'read')
        if not history:
            pairs=self._view(handle,binding).current(self,handle,binding,check_keys=False)
            return [dict(record=r,memory_id=m.memory_id,current=True,evidence_ids=list(m.evidence_ids)) for m,r in pairs]
        current={m.memory_id for m in handle.state()}
        return [dict(record=r,memory_id=m.memory_id,current=m.memory_id in current,evidence_ids=list(m.evidence_ids)) for m in handle.timeline() if (r:=self._decode(m,handle,binding)) is not None]

    def packet(self,principal,brain,owner,task,*,tags=(),budget=8192):
        handle,binding=self._open(principal,brain,owner,'read')
        with lifecycle(handle.path):
            return self._packet(handle,binding,owner,task,tags=tags,budget=budget)

    @staticmethod
    def _context_priority(item):
        """Safety obligations first; otherwise relevance, not epistemic level.

        No frequency, inferred personal importance or learned priority weights.
        Owner declaration/review is only a tie-break, never factual promotion.
        Observed use is not confirmation; its Evidence remains distinct.
        """
        action=item['category'] in {'decision','procedure','experience','constraint','activity','tool'}
        operational=item['level']=='WARNING' and (item.get('declared_required') or
            bool(item.get('support_issues')) or action and
            (bool(item['conflicts_with']) or bool(item.get('condition_issues'))))
        tier=0 if item['level']=='REQUIRED' else 1 if operational else 2
        tie_basis='owner_declaration' if item['origin']=='declared' else 'reviewed_experience' if item['review_id'] else 'unconfirmed'
        confirmed=tie_basis!='unconfirmed'
        dimensions={'importance':'explicit_scope_constraint' if item.get('declared_required') else 'not_asserted',
            'profile_declared_confirmed':item['category'] in PERSONAL and item['origin']=='declared',
            'relevance':item['relevance'],
            'urgency':'explicit_constraint' if tier==0 else 'operational_warning' if tier==1 else 'not_established',
            'reliability':item['origin'],'reviewed':bool(item['review_id']),
            'tie_break_basis':tie_basis,
            'applicability':item['applicability']}
        return (tier,-item['relevance'].get('score',0),not confirmed,item['key']),dimensions

    def _compose_context(self,packet,items,budget,trace):
        """Explicit canonical relationships only, near-linear grouping.

        An oversized unit may expose self-contained WARNING members, never a
        naked ADVISORY action without its linked warning. Missing essentials
        are disclosed; diagnostics are not stripped from any accepted item.
        """
        byid={i['memory_id']:i for i in items};parent={mid:mid for mid in byid}
        priorities={};dimensions={}
        for mid,item in byid.items():priorities[mid],dimensions[mid]=self._context_priority(item)
        def find(mid):
            while parent[mid]!=mid:parent[mid]=parent[parent[mid]];mid=parent[mid]
            return mid
        def join(a,b):
            a,b=find(a),find(b)
            if a!=b:parent[b]=a
        relations=[];seen_relations=set()
        for mid,item in byid.items():
            for other in set(item['conflicts_with'])|set(item['support_ids']):
                if other in byid and (priorities[mid][0]<2 or priorities[other][0]<2):
                    join(mid,other)
                    kind='conflict' if other in item['conflicts_with'] else 'canonical_support'
                    identity=(kind,*sorted((mid,other)))
                    if identity not in seen_relations:
                        relations.append({'from':mid,'to':other,'kind':kind});seen_relations.add(identity)
        groups={}
        for mid in byid:groups.setdefault(find(mid),[]).append(mid)
        ordered=[sorted(g,key=lambda mid:priorities[mid]) for g in groups.values()]
        ordered.sort(key=lambda g:min(priorities[mid] for mid in g))
        packet.update(composition_complete=True,essential_omitted=0,context_insufficient=False)
        outcomes={};units=[]
        def fits(members):
            packet['items'].extend(byid[mid] for mid in members)
            accepted=len(encoded(packet))<=budget-128
            if not accepted:del packet['items'][-len(members):]
            return accepted
        # Reserve applicable obligations across ALL units before admitting any
        # optional complement. Otherwise a low-value support of the first rule
        # could consume the space needed by an independent applicable rule.
        # Essentials are self-contained: their full guards/conflict/support
        # diagnostics travel even when the related text cannot fit.
        for mid in sorted(byid,key=lambda mid:priorities[mid]):
            if priorities[mid][0]<2:
                outcomes[mid]='selected' if fits([mid]) else 'budget'
        for group in ordered:
            optional=[mid for mid in group if priorities[mid][0]==2]
            essentials_present=all(outcomes.get(mid)=='selected' for mid in group if priorities[mid][0]<2)
            # No unqualified partial ADVISORY action from an incomplete safety
            # unit. Only add optional members together, after all reservations.
            accepted=bool(optional) and essentials_present and fits(optional)
            for mid in optional:outcomes[mid]='selected' if accepted else 'budget'
            units.append({'members':group,'complete':all(outcomes[mid]=='selected' for mid in group)})
        omitted=[mid for mid,result in outcomes.items() if result=='budget']
        packet['omitted']=len(omitted)
        packet['required_omitted']=sum(bool(byid[mid].get('declared_required')) for mid in omitted)
        packet['essential_omitted']=sum(priorities[mid][0]<2 for mid in omitted)
        packet['composition_complete']=not omitted
        packet['context_insufficient']=bool(packet['essential_omitted'] or any(not u['complete'] and len(u['members'])>1 for u in units) or
            any(issue['reason'] in ('support_not_current','support_expired') for item in packet['items'] for issue in item.get('support_issues',())))
        trace.update(policy='contextual-utility-v2',relations=relations,units=units)
        for row in trace['records']:
            mid=row['memory_id']
            if mid in outcomes:row.update(admitted=True,outcome=outcomes[mid],reason='budget' if outcomes[mid]=='budget' else 'operational_utility',dimensions=dimensions[mid])

    def _packet(self,handle,binding,owner,task,*,tags,budget,retrieval=None,observer=None):
        text(task,'task',8192)
        if type(budget) is not int or not 1024<=budget<=32768:raise ValueError('budget must be 1024..32768 rendered JSON characters')
        if not isinstance(tags,(list,tuple)) or len(tags)>32:raise ValueError('bounded explicit context tags required')
        for tag in tags:text(tag,'tag',64)
        now=self.clock()
        if now.tzinfo is None:raise ValueError('aware host clock required')
        state=handle.state()
        records=self._current(handle,binding,state=state);current={m.memory_id:(m,r) for m,r in records}
        conflicts=self._conflict_map(handle,{m.memory_id for m in state})
        packet={'contract_version':'urdyn-operational-context-v1','brain_id':handle.urdyn_id,
            'owner':owner,'scope':binding.scope,'brain_kind':binding.kind,'evaluated_at':now.isoformat(),
            'items':[],'omitted':0,'required_omitted':0,'unresolved_required':0,'expired':0,
            'unreviewed_experiences':0,'unavailable':[],'informational_completeness':'not_assessed',
            'executes_actions':False,'authentication':'trusted_host_assertion','semantic_candidates':'not_requested'}
        applicable=[];trace={'brain_id':handle.urdyn_id,'scope':binding.scope,'budget':budget,'records':[]}
        if retrieval is not None:
            trace['stale_or_unsupported_initial_count']=len(set(retrieval.get('initial_ids',()))-set(current))
            packet['contract_version']='urdyn-contextual-memory-experimental-v2'
            packet['retrieval']={k:v for k,v in retrieval.items() if k not in ('candidates','initial_ids')}
            packet['relevance_excluded']=0
            packet['conditions_inferred']=False
            packet['semantic_candidates']='separate_relevance_not_factual_admission'
        for m,r in records:
            row={'memory_id':m.memory_id,'category':r['category'],'version':r['version'],'retrieved':m.memory_id in retrieval.get('initial_ids',()) if retrieval is not None else False,'admitted':False,'outcome':'excluded','reason':'not_active'}
            if retrieval is not None:trace['records'].append(row)
            if r['status']!='active':continue
            if r['expires_at'] is not None and timestamp(r['expires_at'])<=now:
                row['reason']='expired';packet['expired']+=1;continue
            missing=sorted(set(r['conditions'])-set(tags))
            if retrieval is not None and not r['required'] and m.memory_id not in retrieval['candidates']:
                row['reason']='relevance';packet['relevance_excluded']+=1;continue
            if missing:
                if r['required']:packet['unresolved_required']+=1
                if retrieval is None:row['reason']='conditions';continue
            review=None;support_issues=[]
            if r['category']=='experience':
                try:
                    archive=self.system.experience_archive(handle,read_only=True)
                    approved,truncated=self.system.neuron_adapter.select(archive,'experience:'+m.memory_id,binding.scope)
                except (OSError,sqlite3.Error):
                    row['reason']='review_unavailable'
                    if 'experience_review' not in packet['unavailable']:packet['unavailable'].append('experience_review')
                    continue
                from . import digest
                valid=[a for a in approved if a.memory_id==m.memory_id and a.digest==digest(m.content) and a.relation=='relation']
                support_issues=self._support_issues(r['support_ids'],current,now,tags=tags,conflicts=conflicts)
                if truncated or len(valid)!=1 or not any(handle.get_evidence(eid).kind in CHECKS for eid in m.evidence_ids) or any(i['reason'] in ('support_not_current','support_expired') for i in support_issues):
                    row['reason']='review_or_support_invalid'
                    packet['unreviewed_experiences']+=1;continue
                review=valid[0].id
            elif retrieval is not None and r['category'] in ('decision','procedure','tool','activity','constraint') and r['support_ids']:
                # A current action may cite a premise outside the relevance
                # shortlist. Carry its explicit warning inline rather than
                # presenting the action as safe without that premise.
                support_issues=self._support_issues(r['support_ids'],current,now,tags=tags,conflicts=conflicts)
            if retrieval is not None and r['required'] and support_issues and not missing:
                packet['unresolved_required']+=1
            level='REQUIRED' if r['required'] else 'WARNING' if r['origin'] in ('inferred','hypothesis') else 'ADVISORY'
            if review:level='ADVISORY'
            if m.memory_id in conflicts or support_issues or missing:level='WARNING'
            row['level']=level
            evidence=[]
            for eid in m.evidence_ids:
                e=handle.get_evidence(eid)
                evidence.append({'evidence_id':e.evidence_id,'kind':e.kind,'recorded_at':e.recorded_at.isoformat(),
                    'content':e.content[:512],'content_complete':len(e.content)<=512,'content_chars':len(e.content)})
            item={'memory_id':m.memory_id,'record_id':r['record_id'],'version':r['version'],
                'category':r['category'],'key':r['key'],'value':r['value'],'origin':r['origin'],
                'epistemic_state':m.epistemic_state,'scope':r['scope'],'level':level,
                'applicability':'explicit_conditions_satisfied','conditions':r['conditions'],
                'channel':'experience_derived_reviewed' if review else 'canonical_record',
                'review_id':review,'support_ids':r['support_ids'],'conflicts_with':conflicts.get(m.memory_id,[]),
                'evidence':evidence,'source_authority':'host_declared_support_not_entailment'}
            if support_issues:
                item['applicability']='support_requirements_unresolved'
                item['support_issues']=[dict(issue,brain_id=handle.urdyn_id,
                    support_evidence_ids=list(current[issue['support_id']][0].evidence_ids) if issue['support_id'] in current else [],
                    support_epistemic_state=current[issue['support_id']][0].epistemic_state if issue['support_id'] in current else 'unavailable')
                    for issue in support_issues]
            if retrieval is not None:
                item['declared_required']=r['required']
                item['relevance']=retrieval['candidates'].get(m.memory_id,{'channel':'scope_constraint_safety_net','score':0})
                if missing:
                    item['condition_issues']={'reason':'record_conditions_not_established','missing_conditions':missing}
                    item['applicability']='record_conditions_unresolved'
                if r['required']:item['constraint_relevance']='not_certified; considered throughout authorized scope'
            priority=0 if level=='REQUIRED' else 1 if level=='WARNING' else 2 if review else 3
            rank=-item.get('relevance',{}).get('score',0)
            applicable.append((priority,(rank,r['key']),item))
        if retrieval is not None:
            self._compose_context(packet,[item for _,_,item in applicable],budget,trace)
        else:
            for _,_,item in sorted(applicable,key=lambda row:row[:2]):
                packet['items'].append(item)
                if len(encoded(packet))>budget-128:
                    packet['items'].pop();packet['omitted']+=1
                    if item['level']=='REQUIRED':packet['required_omitted']+=1
        if observer is not None:
            trace.update(composition_complete=packet.get('composition_complete'),essential_omitted=packet.get('essential_omitted'),context_insufficient=packet.get('context_insufficient'))
            observer(json.loads(encoded(trace)))
        fresh={m.memory_id for m in handle.state()}
        def unavailable_declared(item,mid):
            return retrieval is not None and mid not in current and any(
                issue['support_id']==mid and issue['reason']=='support_not_current'
                for issue in item.get('support_issues',()))
        if any(i['memory_id'] not in fresh or any(mid not in fresh and not unavailable_declared(i,mid) for mid in i['support_ids']) for i in packet['items']):
            raise ValueError('canonical support changed during context assembly')
        watched={mid for i in packet['items'] if i['review_id'] for mid in i['support_ids']}
        if retrieval is not None:
            watched.update(i['memory_id'] for i in packet['items'])
            watched.update(mid for i in packet['items'] for mid in i['support_ids'] if mid in current)
        if watched:
            fresh_conflicts=self._conflict_map(handle,fresh)
            if any(conflicts.get(mid,[])!=fresh_conflicts.get(mid,[]) for mid in watched):
                raise ValueError('canonical support conflicts changed during context assembly')
        packet['truncated']=packet['omitted']>0
        if len(encoded(packet))>budget:raise ValueError('budget too small for context metadata')
        return packet
