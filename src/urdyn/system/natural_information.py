"""Conservative EN/IT surface grammar; extraction is unverified, not truth.

No domain/entity names are special. Unsupported syntax never becomes a claim.
"""
import re
import hashlib
import sqlite3
from .information import Information

# Finite linguistic paradigm, not a domain-specific property classifier.
VERBS={'uses':'use','use':'use','utilizza':'use','utilizzano':'use','impiega':'use',
       'contains':'contain','contain':'contain','contiene':'contain','contengono':'contain',
       'produces':'produce','produce':'produce','producono':'produce',
       'requires':'require','require':'require','richiede':'require','richiedono':'require'}
V='(?:'+ '|'.join(sorted(VERBS,key=len,reverse=True))+')'
QUALIFIER=re.compile(r'\b(?:if|unless|only|provided|quando|soltanto|solo|se|non|not|may|might|può|potrebbe)\b',re.I)
NAME=re.compile(r'(?<!\w)[A-ZÀ-Ý][\wÀ-ÿ-]*(?:\s+[A-ZÀ-Ý][\wÀ-ÿ-]*)*')


def entity(text,offset):
    """Explicit quoted name or final proper-name span; never resolve pronouns."""
    quoted=re.search(r'[«"]([^»"]+)[»"]',text)
    if quoted:return quoted.group(1),(offset+quoted.start(1),offset+quoted.end(1))
    leading=re.match(r'^(?:The|Il|La|Lo|Un|Una)\s+',text)
    if leading:
        offset+=leading.end();text=text[leading.end():]
    matches=list(NAME.finditer(text))
    # Initial articles are not names. Lowercase noun phrases remain unknown.
    matches=[m for m in matches if m.group() not in ('Il','La','Lo','The','Un','Una')]
    if not matches:return None,None
    m=matches[-1];return m.group(),(offset+m.start(),offset+m.end())


def extract(text):
    if not isinstance(text,str) or len(text)>65536:raise ValueError('bounded natural content required')
    claims=[];unsupported=[]
    if text.lstrip().startswith(('{','[')):return [],[[0,len(text)]]
    # A numeric decimal separator is not a sentence boundary.
    for sentence in re.finditer(r'[^.!?]+(?:\.(?=\d)[^.!?]+)*[.!?]?',text):
        raw=sentence.group();a=sentence.start()
        match=re.fullmatch(r'\s*(?P<s>.+?)\s+(?P<p>'+V+r')\s+(?P<o>.+?)\s*[.!?]?\s*',raw,re.I)
        if not match or re.search(r'\b(?:and|or|e|o|but|ma|mentre|while|because|perché)\b',raw,re.I):
            if raw.strip():unsupported.append([a,sentence.end()])
            continue
        subject,ss=entity(match['s'],a+match.start('s'))
        if not subject or ss[1]!=a+match.start('s')+len(match['s'].rstrip()):unsupported.append([a,sentence.end()]);continue
        value,vs=entity(match['o'],a+match.start('o'))
        if value is not None and (vs[1]!=a+match.start('o')+len(match['o'].rstrip('.!? ')) or re.search(r'\b(?:of|di|del|della|for|per|da)\b',match['o'],re.I)):
            unsupported.append([a,sentence.end()]);continue
        if value is None:
            value=match['o'].rstrip('.!? ');start=a+match.start('o');vs=(start,start+len(value))
        qualifier=bool(QUALIFIER.search(raw))
        claims.append(dict(subject=subject,property=VERBS[match['p'].casefold()],value=value,
            object_surface=match['o'].rstrip('.!? '),
            roles=dict(object_surface=[a+match.start('o'),a+match.start('o')+len(match['o'].rstrip('.!? '))],subject=list(ss),property=[a+match.start('p'),a+match.end('p')],value=list(vs)),
            support=[[a,sentence.end()]],unresolved_qualification=qualifier))
    return claims,unsupported


def interpret(question,*,typed=False,strict_subject=False):
    if not isinstance(question,str) or not question.strip() or len(question)>2048:raise ValueError('bounded natural question required')
    parts=re.split(r'\s+(?:and|e)\s+',question.strip().rstrip('?'),flags=re.I)
    if len(parts)>8:return [],'unsupported_syntax'
    requirements=[];bound=None
    for i,part in enumerate(parts):
        # Object questions: "Which method does X use?" / "Quale metodo usa X?"
        english=re.fullmatch(r'(?:which|what|how many)\s+.+?\s+(?:does|do)\s+(.+?)\s+('+V+r')',part,re.I)
        italian=re.fullmatch(r'(?:quale|quali|quante|quanti)\s+.+?\s+('+V+r')(?:\s+(.+))?',part,re.I)
        if english:
            subject,subject_span=entity(english[1],0);verb=english[2]
            if strict_subject and english[1].casefold()!='it' and (subject_span is None or english[1][subject_span[1]:].strip()):
                return [],'unconsumed_subject_material'
        elif italian:
            verb=italian[1]
            subject,subject_span=entity(italian[2],0) if italian[2] else (bound,None)
            if strict_subject and italian[2] and (subject_span is None or italian[2][subject_span[1]:].strip()):
                return [],'unconsumed_subject_material'
        else:
            # Elliptical EN follow-up: "how many records does it contain".
            ellipsis=re.fullmatch(r'(?:which|what|how many)\s+.+?\s+(?:does|do)\s+it\s+('+V+r')',part,re.I)
            if not ellipsis:return [],'unsupported_syntax'
            subject=bound;verb=ellipsis[1]
        if english and english[1].casefold()=='it':subject=bound
        if not subject:return [],'unresolved_subject'
        variable=f'?object{i}'
        requirement=dict(subject=subject,property=VERBS[verb.casefold()],value=variable)
        if typed:
            if english:head=re.match(r'(?:which|what|how many)\s+(.+?)\s+(?:does|do)\s+',part,re.I)[1]
            elif italian:head=re.match(r'(?:quale|quali|quante|quanti)\s+(.+?)\s+'+V,part,re.I)[1]
            else:return [],'unsupported_typed_question'
            requirement.update(object_head=head,quantity_requested=bool(re.match(r'(?:how many|quante|quanti)\b',part,re.I)))
        requirements.append(requirement)
        bound=variable
    return requirements,'surface_grammar_unverified'


class NaturalInformation(Information):
    _extract=staticmethod(extract)
    _interpret=staticmethod(interpret)
    _method='en-it-surface-grammar-v2'
    _facet_recipe='grammar2'

    def __init__(self,board,operational=None,*,declared_relations=True):
        super().__init__(board,operational)
        if type(declared_relations) is not bool:raise ValueError('boolean relation mode required')
        self.declared_relations=declared_relations

    def acquire_text(self,principal,brain,text,*,evidence_ids=()):
        h=self.board._open(principal,brain,'write')
        self.board.security.require(principal,brain,'read')
        # Canonical input validation belongs to Core. Linguistic work bounds
        # must never prevent an otherwise authorized original from being saved.
        evidence=[h.get_evidence(e) for e in evidence_ids]
        m=h.remember(text,evidence=evidence,epistemic_state='inferred')
        view=None
        from . import AccessDenied
        try:
            view=self.catalog(principal,brain,m.memory_id)
            self.board.security.require(principal,brain,'write')
            publication=self._publish_catalog(h,m.memory_id,view)
            state='available_derived'
        except AccessDenied:raise
        except Exception:state='pending_rebuild';publication=None
        self.board.security.require(principal,brain,'read')
        receipt=dict(memory_id=m.memory_id,catalog=view,index_state=state)
        if publication is not None:receipt['token_job']=publication
        return receipt

    def _publish_catalog(self,h,memory_id,view):
        return self.neural._episode_index(h).publish_natural_catalog(memory_id,view['canonical_sha256'],view)

    def catalog(self,principal,brain,memory_id):
        h,m,_=self.neural._resolve(principal,brain,memory_id)
        digest=hashlib.sha256(m.content.encode()).hexdigest()
        recipe='canonical-role-spans-v2:'+self._method+':'+self._facet_recipe
        try:
            cached=self.neural._episode_index(h).load_natural_catalog(memory_id,digest,recipe)
            if cached is not None:self._validate_catalog(cached,h,m,digest)
        except (OSError,ValueError,KeyError,TypeError,IndexError,AttributeError,sqlite3.DatabaseError):cached=None
        if cached is not None:
            self.neural._resolve(principal,brain,memory_id)
            return dict(cached,token_index=self._token_state(principal,brain,memory_id),catalog_source='persisted_validated')
        claims,unsupported=self._extract(m.content)
        facets=[dict(facet_id=f'{memory_id}:{digest}:{self._facet_recipe}:{i}',roles=c['roles'],support=c['support'],
            verification='unverified_extraction',extraction_method=self._method,
            confidence=None,relationship_kind='informational_extraction',
            unresolved_qualification=c['unresolved_qualification'],epistemic_status=m.epistemic_state) for i,c in enumerate(claims)]
        fresh,_,_=self.neural._resolve(principal,brain,memory_id)
        if h.urdyn_id!=fresh.urdyn_id:raise ValueError('Brain binding changed')
        token_state=self._token_state(principal,brain,memory_id)
        return dict(contract_version='urdyn-natural-catalog-v1',brain_id=h.urdyn_id,memory_id=memory_id,
            revision_ref=memory_id,canonical_sha256=digest,facets=facets,
            catalog_recipe=recipe,catalog_source='canonical_recomputed',
            unsupported_spans=unsupported,catalog_complete=False,segmentation_covered=not unsupported,
            state='available_unverified' if facets else 'extraction_unavailable',token_index=token_state,factual_admission=False)

    def _validate_catalog(self,view,handle,memory,digest):
        if (view['brain_id'],view['memory_id'],view['revision_ref'],view['canonical_sha256'])!=(handle.urdyn_id,memory.memory_id,memory.memory_id,digest):
            raise ValueError('catalog canonical binding mismatch')
        if view['factual_admission'] is not False or view['catalog_complete'] is not False:raise ValueError('invalid catalog authority')
        for i,facet in enumerate(view['facets']):
            if facet['facet_id']!=f'{memory.memory_id}:{digest}:{self._facet_recipe}:{i}' or facet['extraction_method']!=self._method or facet['epistemic_status']!=memory.epistemic_state:
                raise ValueError('invalid facet identity')
            if facet['verification']!='unverified_extraction' or facet['confidence'] is not None or type(facet['unresolved_qualification']) is not bool:raise ValueError('invalid facet state')
            if set(facet['roles'])!={'subject','property','value','object_surface'}:raise ValueError('invalid roles')
            for span in [*facet['roles'].values(),*facet['support']]:
                if type(span) is not list or len(span)!=2 or any(type(x) is not int for x in span) or not 0<=span[0]<span[1]<=len(memory.content):raise ValueError('invalid canonical span')
            if len(facet['support'])!=1 or any(not facet['support'][0][0]<=a<b<=facet['support'][0][1] for a,b in facet['roles'].values()):raise ValueError('role outside support')
            a,b=facet['roles']['property']
            if memory.content[a:b].casefold() not in VERBS:raise ValueError('invalid canonical predicate')

    def rebuild_page(self,principal,brain,*,after=0,limit=64):
        """Explicit bounded repair; token scheduling reuses the existing job queue."""
        from . import AccessDenied
        h=self.board._open(principal,brain,'write')
        self.board.security.require(principal,brain,'token_maintain')
        rows=h.memory_refs(after=after,limit=limit);ready=pending=0
        for _,mid,_,_,_,_,old in rows:
            if old:continue
            try:
                view=self.catalog(principal,brain,mid)
                self.board.security.require(principal,brain,'write')
                self._publish_catalog(h,mid,view);ready+=1
            except (AccessDenied,KeyError):continue
            except Exception:pending+=1
        self.board._open(principal,brain,'write')
        self.board.security.require(principal,brain,'read')
        self.board.security.require(principal,brain,'token_maintain')
        return dict(prepared=ready,pending_rebuild=pending,next_cursor=rows[-1][0] if rows else after,page_full=len(rows)==limit)

    def _token_state(self,principal,brain,memory_id):
        return self.board.token_index(operational=self.neural.operational).state(principal,brain,{'memory_id':memory_id})

    def _retrieve_ids(self,principal,brain,probe,limit):
        hits=self.board.query(principal,brain,probe,neurons=False,limit=limit)
        return [hit['memory']['memory_id'] for hit in hits['canonical']['hits']]

    def _validate_requirement(self,q):
        if type(q) is not dict:raise ValueError('requirement object required')
        base={k:v for k,v in q.items() if k not in ('object_head','quantity_requested')}
        super()._validate_requirement(base)
        if 'object_head' in q and (type(q['object_head']) is not str or not 1<=len(q['object_head'])<=128):raise ValueError('bounded object head required')
        if 'quantity_requested' in q and type(q['quantity_requested']) is not bool:raise ValueError('boolean quantity flag required')

    def _supports_requirement(self,q,claim,facet):
        head=q.get('object_head')
        if head is None:return True
        surface=claim.get('object_surface','').strip()
        surface=re.sub(r'^(?:the|a|an|il|lo|la|un|una|uno)\s+','',surface,flags=re.I)
        if q.get('quantity_requested'):
            return bool(re.fullmatch(r'\d+(?:[.,]\d+)*\s+'+re.escape(head),surface,re.I))
        return bool(re.match(re.escape(head)+r'(?:\s+|:\s*)\S',surface,re.I))

    def _rows(self,principal,brain,mid):
        view=self.catalog(principal,brain,mid);_,m,_=self.neural._resolve(principal,brain,mid)
        rows=[]
        for f in view['facets']:
            if f['unresolved_qualification']:continue
            values={k:m.content[a:b] for k,(a,b) in f['roles'].items()}
            values['property']=VERBS[values['property'].casefold()]
            rows.append((mid,f,values,m.content))
        links=self.board.clarifications(operational=self.neural.operational).supports(principal,brain,mid) if self.declared_relations else []
        for link in links:
            for _,facet,claim,text in list(rows):
                if facet['support'][0]==link['source_span'] and claim['property']==link['property']:
                    rows.append((mid,dict(facet,relationship_attribution=link['provenance']),
                        dict(claim,subject=link['subject']),text))
        return rows

    def ask(self,principal,brain,question,*,limit=16,budget=4000,typed=False):
        if type(limit) is not int or not 1<=limit<=32:raise ValueError('candidate limit must be1..32')
        if type(typed) is not bool:raise ValueError('boolean typed mode required')
        requirements,status=self._interpret(question,typed=typed)
        if not requirements:
            self.board._open(principal,brain,'read')
            return dict(status='question_interpretation_unavailable',interpretation=status,
                evidence=[],factual_admission=False,sufficiency='not_verified')
        # Existing authorized retrieval, followed by exact entity-join planning.
        probes=[question,requirements[0]['subject']]
        for q in requirements[1:]:probes.extend([v for v,p in VERBS.items() if p==q['property']] or [q['property']])
        seen=set();ids=[]
        while probes and len(seen)<8 and len(ids)<limit:
            probe=probes.pop(0)
            if probe in seen:continue
            seen.add(probe)
            for mid in self._retrieve_ids(principal,brain,probe,limit):
                if mid in ids:continue
                from . import AccessDenied
                try:self.neural._resolve(principal,brain,mid)
                except (AccessDenied,KeyError):continue
                ids.append(mid)
                for _,_,claim,_ in self._rows(principal,brain,mid):
                    if claim['property']==requirements[0]['property'] and claim['subject']==requirements[0]['subject']:
                        probes.append(claim['value'])
                if len(ids)>=limit:break
        result=self.plan(principal,brain,ids,requirements,budget=budget)
        if result['status']=='covered_explicit_request':result['status']='candidate_coverage_unverified'
        result.update(support_mode='literal_head_and_quantity' if typed else 'legacy_predicate_candidates',question_semantics_complete=False,interpretation=status,question=question,candidate_ids=ids,retrieval_probes=len(seen),
            extraction='unverified; finite surface grammar',sufficiency='not_verified')
        return result
