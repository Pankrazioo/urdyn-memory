import pytest
from urdyn import Urdyn, BrainRouter, BrainBinding
from urdyn.system import Motherboard, SecurityAdapter, NeuronExperience, IntegrationAdapter, AccessDenied


def setup(tmp_path):
    b = Urdyn.init(tmp_path / 'brain')
    m = b.remember('The bicycle is stored in the garage.', kind='note')
    grants = {'alice', 'bob'}
    system = Motherboard(BrainRouter({'a': BrainBinding(b.urdyn_id, b.path)}),
                         SecurityAdapter(lambda p,b,o: p in grants), tmp_path / 'neurons')
    return b, m, system, grants


def test_proposal_review_activation_and_revocation(tmp_path):
    b,m,s,grants = setup(tmp_path)
    aid=s.propose('alice','a','bike','bicycle','synonym',m.memory_id)
    assert not s.query('alice','a','bike')['associations']
    with pytest.raises(ValueError): s.review('alice','a',aid,approve=True)
    s.review('bob','a',aid,approve=True)
    out=s.query('alice','a','bike')
    assert out['associations'][0]['memory_id']==m.memory_id
    assert out['neuron_queries'][0]['hits']
    assert not s.query('alice','a','bike',neurons=False)['associations']
    grants.clear()
    with pytest.raises(AccessDenied): s.query('alice','a','bike')


def test_archive_identity_capacity_and_reopen(tmp_path):
    b,m,s,_=setup(tmp_path)
    a=NeuronExperience(tmp_path/'a.db',b.urdyn_id,capacity=1)
    aid=a.propose('bike','bicycle','synonym',m,'alice')
    with pytest.raises(ValueError): a.propose('x','y','relation',m,'alice')
    a.review(aid,'bob',True)
    assert NeuronExperience(tmp_path/'a.db',b.urdyn_id).activate('bike')
    with pytest.raises(ValueError): NeuronExperience(tmp_path/'a.db','wrong')


def test_external_write_injection_and_no_support(tmp_path):
    _,_,s,_=setup(tmp_path)
    with pytest.raises(ValueError): IntegrationAdapter(s).query('alice',{'brain':'a','text':'x','write':True})
    with pytest.raises(ValueError): s.propose('alice','a','x','y','relation','missing')
    with pytest.raises(Exception): s.query('alice','other','x')


def test_supersession_and_distinction_never_expand(tmp_path):
    b,m,s,_=setup(tmp_path)
    aid=s.propose('alice','a','bike','bicycle','synonym',m.memory_id)
    s.review('bob','a',aid,approve=True)
    b.remember('The bicycle is now in the shed.',kind='note',supersedes=m.memory_id)
    assert not s.query('alice','a','bike')['associations']
    fresh=b.state()[0]
    aid=s.propose('alice','a','bank','river bank','distinction',fresh.memory_id)
    s.review('bob','a',aid,approve=True)
    assert not s.query('alice','a','bank')['neuron_queries']


def test_persistence_in_another_process(tmp_path):
    import os, subprocess, sys
    b,m,s,_=setup(tmp_path)
    aid=s.propose('alice','a','bike','bicycle','synonym',m.memory_id)
    s.review('bob','a',aid,approve=True)
    script='from urdyn.system import NeuronExperience; import sys; assert len(NeuronExperience(sys.argv[1],sys.argv[2]).activate("bike")) == 1'
    subprocess.run([sys.executable,'-B','-c',script,str(s._archive(b).path),b.urdyn_id],check=True,env=os.environ.copy())


def test_indexed_bounded_activation(tmp_path):
    b,m,_,_=setup(tmp_path)
    a=NeuronExperience(tmp_path/'many.db',b.urdyn_id)
    for i in range(100): a.propose('trigger'+str(i),'bicycle','synonym',m,'alice')
    with a.connect() as db:
        plan=db.execute('EXPLAIN QUERY PLAN SELECT * FROM associations WHERE trigger=? AND status=? LIMIT 8',('trigger5','approved')).fetchall()
    assert any('activation' in str(row) for row in plan)
    assert not a.activate('not present')
    with pytest.raises(ValueError): a.activate('x',33)


def test_corrupt_archive_degrades(tmp_path):
    b,m,s,_=setup(tmp_path)
    path=s._archive(b).path
    path.write_bytes(b'corrupted')
    result=s.query('alice','a','bicycle')
    assert result['neuron_status']=='unavailable'
    assert result['canonical']['hits']


def test_conflicting_associations_are_preserved_and_bounded(tmp_path):
    b,m,s,_=setup(tmp_path)
    for expansion in ['bicycle','car','train','plane','boat','bus']:
        aid=s.propose('alice','a','transport',expansion,'synonym',m.memory_id)
        s.review('bob','a',aid,approve=True)
    r=s.query('alice','a','transport')
    assert len(r['associations'])==6
    assert not r['neuron_queries']
    assert r['expansion_blocked']
    assert all(not a['authorizes_execution'] for a in r['associations'])


def test_literal_intelligence_stays_proposed(tmp_path):
    from urdyn.system import NeuronIntelligence
    b,_,s,_=setup(tmp_path)
    m=b.remember('bike means bicycle.',kind='note')
    ids=NeuronIntelligence(s).propose_aliases('alice','a',m.memory_id)
    assert len(ids)==1
    assert not s.query('alice','a','bike')['associations']
    neg=b.remember('bike does not mean bicycle.',kind='note')
    assert not NeuronIntelligence(s).propose_aliases('alice','a',neg.memory_id)


def test_two_brains_do_not_share_neurons(tmp_path):
    a=Urdyn.init(tmp_path/'a');b=Urdyn.init(tmp_path/'b')
    m=a.remember('bicycle in garage',kind='note')
    s=Motherboard(BrainRouter({k:BrainBinding(v.urdyn_id,v.path) for k,v in [('a',a),('b',b)]}),SecurityAdapter(lambda *x:True),tmp_path/'neurons')
    aid=s.propose('writer','a','bike','bicycle','synonym',m.memory_id)
    s.review('reviewer','a',aid,approve=True)
    assert s.query('reader','a','bike')['associations']
    assert not s.query('reader','b','bike')['associations']
    with pytest.raises(ValueError): s.propose('writer','b','bike','bicycle','synonym',m.memory_id)


def test_rejected_and_double_review_do_not_activate(tmp_path):
    b,m,s,_=setup(tmp_path)
    aid=s.propose('alice','a','bike','bicycle','synonym',m.memory_id)
    s.review('bob','a',aid,approve=False)
    with pytest.raises(ValueError): s.review('bob','a',aid,approve=True)
    assert not s.query('alice','a','bike')['associations']


def test_archive_transaction_rollback(tmp_path):
    b,m,s,_=setup(tmp_path)
    a=s._archive(b)
    with pytest.raises(RuntimeError):
        with a.connect() as db:
            db.execute('INSERT INTO identity VALUES (?)',('rollback',))
            raise RuntimeError('injected failure')
    assert NeuronExperience(a.path,b.urdyn_id).activate('bike')==()
