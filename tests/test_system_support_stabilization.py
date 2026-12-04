"""Known invalid premises degrade; reentrant canonical mutations fail closed."""
import pytest
from test_system_operational_profile import lab,put,experience
from test_system_contextual_priority import ask
from urdyn.system import AccessDenied

@pytest.mark.parametrize('category',['tool','activity','constraint'])
@pytest.mark.parametrize('state',['valid','superseded','revoked','expired','conditions','conflict'])
def test_action_support_contract(lab,monkeypatch,category,state):
    b,_,_,api=lab
    support=put(lab,key='premise',category='procedure',**({'expires_at':'2020-01-01T00:00:00Z'} if state=='expired' else {'conditions':['production']} if state=='conditions' else {}))
    r=put(lab,key='action',category=category,support_ids=[support['memory_id']],**({'required':True,'required_authorized':True} if category=='constraint' else {}))
    if state=='superseded':put(lab,key='premise',category='procedure',expected_revision=support['memory_id'],value='New')
    if state=='revoked':api.withdraw('alice','personal','alice',support['memory_id'],reason='Revoked',authorized=True)
    if state=='conflict':
        counter=put(lab,key='counter');ms={m.memory_id:m for m in b.state()};b.record_conflict(ms[support['memory_id']],ms[counter['memory_id']])
    p=ask(lab,monkeypatch,{r['memory_id']:.9});item=next(i for i in p['items'] if i['memory_id']==r['memory_id'])
    assert item['evidence'] and item['support_ids']==[support['memory_id']]
    if state=='valid':
        assert item['level']==('REQUIRED' if category=='constraint' else 'ADVISORY')
        assert not item.get('support_issues')
    else:
        assert item['level']=='WARNING' and item['applicability']=='support_requirements_unresolved'
        issue=item['support_issues'][0];assert issue['support_id']==support['memory_id'] and issue['brain_id']==b.urdyn_id
        assert issue['reason']=={'superseded':'support_not_current','revoked':'support_not_current','expired':'support_expired','conditions':'support_conditions_not_satisfied','conflict':'support_conflict'}[state]
        if category=='constraint':assert item['declared_required'] and p['unresolved_required']==1
    assert p['search_complete'] if 'search_complete' in p else p['retrieval']['search_complete']
    assert p['composition_complete'] and p['essential_omitted']==0 and not p['truncated']

@pytest.mark.parametrize('category',['tool','activity','constraint'])
@pytest.mark.parametrize('mutation',['supersede','revoke','conflict'])
def test_action_support_mutates_during_composition(lab,monkeypatch,category,mutation):
    b,_,_,api=lab;s=put(lab,key='premise');r=put(lab,key='action',category=category,support_ids=[s['memory_id']],**({'required':True,'required_authorized':True} if category=='constraint' else {}))
    def mutate(trace):
        if mutation=='supersede':put(lab,key='premise',expected_revision=s['memory_id'],value='Changed')
        elif mutation=='revoke':api.withdraw('alice','personal','alice',s['memory_id'],reason='Revoked',authorized=True)
        else:
            c=put(lab,key='counter');ms={m.memory_id:m for m in b.state()};b.record_conflict(ms[s['memory_id']],ms[c['memory_id']])
    with pytest.raises(ValueError,match='canonical support'):ask(lab,monkeypatch,{r['memory_id']:.9},observer=mutate)

def test_reviewed_experience_invalid_support_still_excluded(lab,monkeypatch):
    s=put(lab,key='support');e=experience(lab,support=[s['memory_id']]);lab[3].review_experience('reviewer','personal','alice',e['review_id'],approve=True)
    put(lab,key='support',expected_revision=s['memory_id'],value='New')
    tr=[];p=ask(lab,monkeypatch,{e['memory_id']:.9},tags=['lab'],observer=tr.append)
    assert not p['items'] and next(row for row in tr[0]['records'] if row['memory_id']==e['memory_id'])['reason']=='review_or_support_invalid'

def test_foreign_support_and_denied_access(lab,monkeypatch):
    other=lab[1].remember('Other Brain')
    with pytest.raises(ValueError,match='same-owner'):put(lab,key='bad',category='tool',support_ids=[other.memory_id])
    with pytest.raises(AccessDenied):lab[3].records('bob','personal','alice')
