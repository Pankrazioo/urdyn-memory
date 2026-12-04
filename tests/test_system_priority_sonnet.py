"""Frozen closure cases: obligations reserve space before optional relations."""
import pytest
from test_system_contextual_priority import ask
from test_system_operational_profile import lab,put,experience
from urdyn.system.operational import OperationalMemory,encoded

@pytest.mark.parametrize('linked',[False,True])
def test_sonnet_independent_required_not_displaced_by_optional_support(lab,monkeypatch,linked):
    big=put(lab,key='big',category='competence',value='filler '+'x'*300)
    a=put(lab,key='a-rule',category='constraint',required=True,required_authorized=True,value='R1',support_ids=[big['memory_id']] if linked else [])
    z=put(lab,key='z-rule',category='constraint',required=True,required_authorized=True,value='R2 critical '+'y'*320)
    trace=[];p=ask(lab,monkeypatch,{big['memory_id']:.9},budget=3300,observer=trace.append)
    assert {a['memory_id'],z['memory_id']} <= {i['memory_id'] for i in p['items']}
    assert p['required_omitted']==0 and len(encoded(p))<=3300
    if linked:
        assert p['omitted']==1 and p['context_insufficient']
        assert any(not u['complete'] and big['memory_id'] in u['members'] for u in trace[0]['units'])


def test_required_and_linked_operational_warning_before_accessory(lab,monkeypatch):
    w=put(lab,key='warning',category='procedure',conditions=['production'],value='Must verify target')
    r=put(lab,key='rule',category='constraint',required=True,required_authorized=True,support_ids=[w['memory_id']])
    big=put(lab,key='big',category='competence',value='x'*2500,support_ids=[r['memory_id']])
    p=ask(lab,monkeypatch,{w['memory_id']:.1,big['memory_id']:.99},budget=4400)
    assert {i['memory_id'] for i in p['items']}=={r['memory_id'],w['memory_id']}
    assert next(i for i in p['items'] if i['memory_id']==w['memory_id'])['level']=='WARNING'
    assert p['essential_omitted']==0 and p['context_insufficient']


def test_decision_conflict_never_becomes_unqualified_when_unit_is_partial(lab,monkeypatch):
    d=put(lab,key='a-decision',category='decision',value='Choose mode A')
    w=put(lab,key='z-counter',category='decision',value='Choose mode B '+'x'*2500)
    memories={m.memory_id:m for m in lab[0].state()};lab[0].record_conflict(memories[d['memory_id']],memories[w['memory_id']])
    trace=[];p=ask(lab,monkeypatch,{d['memory_id']:.9,w['memory_id']:.1},budget=2400,observer=trace.append)
    assert [i['memory_id'] for i in p['items']]==[d['memory_id']]
    assert p['items'][0]['level']=='WARNING' and p['items'][0]['conflicts_with']==[w['memory_id']]
    assert p['items'][0]['evidence'] and p['essential_omitted']==1 and p['context_insufficient']
    assert not trace[0]['units'][0]['complete']


def test_essential_only_insufficient_is_explicit(lab,monkeypatch):
    for n in range(2):put(lab,key=str(n),category='constraint',required=True,required_authorized=True,value='x'*1800)
    p=ask(lab,monkeypatch,{},budget=1024)
    assert p['items']==[] and p['required_omitted']==p['essential_omitted']==2
    assert p['truncated'] and p['context_insufficient'] and not p['composition_complete']


def test_declared_confirmed_but_observed_not_preferred_to_inference_on_tie(lab,monkeypatch):
    inferred=put(lab,key='aa-inferred',origin='inferred')
    e=lab[0].add_evidence('Observed use',kind='tool_output')
    observed=lab[3].put('tool','personal','alice',key='zz-observed',category='preference',value='Observed use only',origin='observed',evidence_ids=[e.evidence_id],authorized=True)
    declared=put(lab,key='zzz-declared')
    trace=[];p=ask(lab,monkeypatch,{r['memory_id']:.5 for r in (inferred,observed,declared)},budget=8192,observer=trace.append)
    assert [i['memory_id'] for i in p['items']]==[declared['memory_id'],inferred['memory_id'],observed['memory_id']]
    rows={r['memory_id']:r['dimensions'] for r in trace[0]['records']}
    assert rows[observed['memory_id']]['tie_break_basis']=='unconfirmed'
    assert rows[declared['memory_id']]['tie_break_basis']=='owner_declaration'
    assert not rows[observed['memory_id']]['profile_declared_confirmed']


def test_reviewed_experience_is_distinct_from_owner_confirmation(lab,monkeypatch):
    exp=experience(lab);lab[3].review_experience('reviewer','personal','alice',exp['review_id'],approve=True)
    trace=[];p=ask(lab,monkeypatch,{exp['memory_id']:.5},tags=['lab'],budget=8192,observer=trace.append)
    item=p['items'][0];dims=trace[0]['records'][0]['dimensions']
    assert item['epistemic_state']=='inferred' and item['review_id']
    assert dims['tie_break_basis']=='reviewed_experience' and not dims['profile_declared_confirmed']
