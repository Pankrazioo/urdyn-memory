"""Explicit assertion views and conservative requirement joins over canon.

This adapter reads structured declarations, not natural-language entailment.
No model score, text proximity or entity similarity creates factual authority.
"""
import hashlib
import json

SCHEMA='urdyn-explicit-assertions-v1'

def encode(value):return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False)


def validate(claims):
    if type(claims) is not list or not 1<=len(claims)<=32:raise ValueError('1..32 assertions required')
    for c in claims:
        if type(c) is not dict or not {'subject','property','value'}<=set(c) or set(c)-{'subject','property','value','conditions','event_time','polarity'}:raise ValueError('explicit assertion required')
        if any(type(c[k]) is not str or not c[k].strip() or len(c[k])>256 for k in ('subject','property','value')):raise ValueError('bounded literal roles required')
        if c.get('polarity','positive') not in ('positive','negative','possible'):raise ValueError('invalid polarity')
        conditions=c.get('conditions',[])
        if type(conditions) is not list or len(conditions)>16 or any(type(x) is not str or not x or len(x)>128 for x in conditions):raise ValueError('bounded conditions required')
        if c.get('event_time') is not None:
            from .neural import _time
            _time(c['event_time'])


class Information:
    """Read-through derived catalog; the Brain remains the only authority."""
    def __init__(self,board,operational=None):self.board,self.neural=board,board.neural_memory(operational=operational)

    def acquire(self,principal,brain,assertions):
        validate(assertions)
        raw=encode(dict(schema=SCHEMA,assertions=assertions))
        h=self.board._open(principal,brain,'write')
        # Declarations are not observations or verified facts.
        m=h.remember(raw,epistemic_state='inferred')
        self.catalog(principal,brain,m.memory_id)
        return m.memory_id

    def catalog(self,principal,brain,memory_id):
        h,m,_=self.neural._resolve(principal,brain,memory_id)
        digest=hashlib.sha256(m.content.encode()).hexdigest()
        result=dict(contract_version='urdyn-information-catalog-v1',brain_id=h.urdyn_id,
            memory_id=m.memory_id,revision_ref=m.memory_id,canonical_sha256=digest,
            state='unsupported_format',facets=[],epistemic_status=m.epistemic_state,
            extraction='explicit structured declaration; not entailment',factual_admission=False)
        try:data=json.loads(m.content)
        except ValueError:data=None
        if type(data) is dict and set(data)=={'schema','assertions'} and data['schema']==SCHEMA:
            validate(data['assertions'])
            if encode(data)!=m.content:raise ValueError('noncanonical explicit assertion encoding')
            position=0
            for i,c in enumerate(data['assertions']):
                literal=encode(c);start=m.content.index(literal,position);position=start+len(literal);roles={}
                for role in ('subject','property','value','conditions','polarity','event_time'):
                    if role not in c:continue
                    prefix=encode(role)+':';a=start+literal.index(prefix)+len(prefix)
                    roles[role]=[a,a+len(encode(c[role]))]
                result['facets'].append(dict(facet_id=f'{m.memory_id}:{digest}:{i}',roles=roles,
                    support=[[start,position]],verification='syntax_only',confidence=None,
                    relationship_kind='informational_declaration',epistemic_status=m.epistemic_state))
            result['state']='available_explicit_only'
        self.neural._resolve(principal,brain,memory_id)
        return result

    def _rows(self,principal,brain,mid):
        view=self.catalog(principal,brain,mid);_,m,_=self.neural._resolve(principal,brain,mid)
        return [(mid,f,{k:json.loads(m.content[a:b]) for k,(a,b) in f['roles'].items()},m.content) for f in view['facets']]

    def _validate_requirement(self,q):
        if type(q) is not dict or not {'subject','property'}<=set(q) or set(q)-{'subject','property','value'}:raise ValueError('explicit subject/property required')
        if any(type(v) is not str or not v or len(v)>256 for v in q.values()):raise ValueError('bounded requirement literals required')

    def _supports_requirement(self,q,claim,facet):return True

    def plan(self,principal,brain,memory_ids,requirements,*,conditions=(),budget=4000):
        if type(memory_ids) is not list or len(memory_ids)>32 or len(set(memory_ids))!=len(memory_ids):raise ValueError('bounded distinct canonical candidates required')
        if type(requirements) is not list or not 1<=len(requirements)<=8:raise ValueError('1..8 explicit requirements required')
        if type(budget) is not int or not 0<=budget<=16000:raise ValueError('invalid budget')
        if not isinstance(conditions,(list,tuple)) or len(conditions)>16 or any(type(x) is not str for x in conditions):raise ValueError('invalid conditions')
        variables=set()
        for q in requirements:
            self._validate_requirement(q)
            # Dependencies must refer to an earlier bound object, not guess one.
            if q['subject'].startswith('?') and q['subject'] not in variables:raise ValueError('unbound subject requirement')
            if q['property'].startswith('?'):raise ValueError('literal property required')
            if q.get('value','').startswith('?'):variables.add(q['value'])
        rows=[];inapplicable=False
        for mid in memory_ids:
            rows.extend(self._rows(principal,brain,mid))
        # Bounded frontier retains alternate exact bindings. No gold or topic gate.
        states=[({},[],[],False)]
        work=0
        for q in requirements:
            next_states=[]
            for bindings,evidence,coverage,conflict in states:
                subject=bindings.get(q['subject'],q['subject'])
                matches=[r for r in rows if r[2]['subject']==subject and r[2]['property']==q['property'] and self._supports_requirement(q,r[2],r[1])]
                applicable=[r for r in matches if set(r[2].get('conditions',[]))<=set(conditions) and r[2].get('event_time') is None]
                inapplicable|=bool(matches and not applicable)
                values={(r[2]['value'],r[2].get('polarity','positive')) for r in applicable}
                incompatible=len(values)>1
                for mid,f,c,text in applicable:
                    work+=1
                    if work>4096:raise ValueError('requirement work bound exceeded')
                    target=q.get('value');value=c['value'];polarity=c.get('polarity','positive')
                    if target and not target.startswith('?') and target!=value:continue
                    if target and target in bindings and bindings[target]!=value:continue
                    if polarity!='positive':continue
                    bind=dict(bindings)
                    if target and target.startswith('?'):bind[target]=value
                    item=dict(memory_id=mid,facet_id=f['facet_id'],support=[dict(start=a,end=b,text=text[a:b]) for a,b in f['support']],epistemic_status=f['epistemic_status'],support_status='extraction_unverified' if f.get('verification')=='unverified_extraction' else 'explicit_declaration_unverified')
                    if f.get('relationship_attribution'):item['relationship_attribution']=f['relationship_attribution']
                    ev=list(evidence)
                    if not any(x['facet_id']==item['facet_id'] for x in ev):ev.append(item)
                    if incompatible:
                        # Keep all candidate counter-evidence as an atomic group;
                        # differing values do not prove a functional contradiction.
                        for other_mid,other_f,_,other_text in applicable:
                            if any(x['facet_id']==other_f['facet_id'] for x in ev):continue
                            other=dict(memory_id=other_mid,facet_id=other_f['facet_id'],
                                support=[dict(start=a,end=b,text=other_text[a:b]) for a,b in other_f['support']],
                                epistemic_status=other_f['epistemic_status'],support_status='multiple_values_unverified')
                            if other_f.get('relationship_attribution'):other['relationship_attribution']=other_f['relationship_attribution']
                            ev.append(other)
                    next_states.append((bind,ev,coverage+[True],conflict or incompatible))
                # Retain partial paths as evidence can be absent or over budget.
                next_states.append((bindings,evidence,coverage+[False],conflict or incompatible))
            states=sorted(next_states,key=lambda s:(-sum(s[2]),len(encode(s[1])),encode(s[0])))[:128]
        base=dict(contract_version='urdyn-information-plan-v1',brain_id=self.board._open(principal,brain,'read').urdyn_id,
            requirements=requirements,status='insufficient',coverage=[False]*len(requirements),evidence=[],bindings={},
            factual_admission=False,sufficiency='not_verified',conflict_interpretation='multiple values require review; cardinality and units not inferred',interpretation='caller_explicit; not natural-language decomposition')
        feasible=[]
        for bindings,evidence,coverage,conflict in states:
            p=dict(base,bindings=bindings,evidence=evidence,coverage=coverage)
            p['status']='contradictory' if conflict else 'covered_explicit_request' if all(coverage) else 'partial' if any(coverage) else 'not_applicable' if inapplicable else 'insufficient'
            if len(encode(p))<=budget:feasible.append(p)
        if feasible:result=max(feasible,key=lambda p:(sum(p['coverage']),-len(encode(p))))
        else:result=dict(base,status='budget_insufficient')
        for mid in memory_ids:self.neural._resolve(principal,brain,mid)
        self.board.security.require(principal,brain,'read')
        result['used']=len(encode({k:v for k,v in result.items() if k!='used'})) if feasible else 0
        return result
