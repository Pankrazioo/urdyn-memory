"""Coverage, deferred states and exact token-window boundaries."""
import pytest
from test_neural_information import lab
from urdyn.system.token_index import windows


class Encoding:
    def __init__(self,offsets):self.offsets=offsets;self.ids=[0]*(len(offsets)+2)


class Words:
    def encode(self,text):
        import re
        return Encoding([(m.start(),m.end()) for m in re.finditer(r'\S+',text)])


def test_window_coverage_and_limit_without_character_heuristics():
    text=' '.join('word'+str(i) for i in range(400));tok=Words()
    spans=windows(text,tok,128)
    assert len(spans)>1
    assert all(len(tok.encode(text[a:b]).ids)<=128 for a,b in spans)
    cursor=0
    for a,b in spans:assert not text[cursor:a].strip();cursor=max(cursor,b)
    assert cursor==len(text)


def test_missing_optional_encoder_is_explicitly_deferred(lab):
    b,board=lab;m=b.remember('Some complete original text')
    service=board.token_index()
    assert service.prepare('owner','one',{'memory_id':m.memory_id})['state']=='deferred'
    assert service.state('owner','one',{'memory_id':m.memory_id})['coverage']=='not_verified'
    assert service.search('owner','one','original')['state']=='deferred'
    assert b.get_memory(m.memory_id).content=='Some complete original text'


def test_token_index_rejects_unadmitted_lessons_and_bad_limits(lab):
    from urdyn.system import AccessDenied
    b,board=lab;m=b.remember('Unreviewed lesson',kind='lesson',epistemic_state='inferred')
    with pytest.raises(AccessDenied):board.token_index().prepare('owner','one',{'memory_id':m.memory_id})
    with pytest.raises(ValueError):board.token_index().search('owner','one','x',scan_limit=True)


def test_evidence_reference_cursor_is_bounded_and_resettable(lab):
    b,board=lab;e=b.add_evidence('First statement')
    page=b.evidence_refs(limit=1)
    assert page[0][1]==e.evidence_id and b.evidence_tail()==page[0][0]
    assert b.evidence_refs(after=page[0][0])==()
    with pytest.raises(ValueError):b.evidence_refs(after=2**63)


def fake_codec():
    import types
    np=pytest.importorskip('numpy')
    semantic=types.SimpleNamespace(embed=lambda model,texts:np.array([[1.,0.] for _ in texts],dtype=np.float32))
    codec=dict(provider='unit-test-only',model_id='not-a-semantic-quality-proxy',normalization='unit',dimensions=2,limit=128,recipe='token-offset-windows-v1',tokenizer_sha256='test')
    return semantic,None,Words(),codec


def test_changed_index_generation_is_not_mixed_with_old_codec(lab,monkeypatch):
    from urdyn.system.information import encode
    b,board=lab;m=b.remember('word '*200+'tail')
    service=board.token_index();codec=fake_codec();monkeypatch.setattr(service,'_codec',lambda h:codec)
    service.prepare('owner','one',{'memory_id':m.memory_id})
    def changed(h):
        with service._index(h).connect(write=True) as db:
            db.execute('UPDATE token_origins SET codec=?',(encode(dict(codec[3],model_id='changed')),))
        return codec
    monkeypatch.setattr(service,'_codec',changed)
    result=service.search('owner','one','word')
    assert result['state']=='deferred' and result['reason']=='index_generation_changed_during_read'


def test_private_origins_are_authorized_before_encoder_access(lab,monkeypatch):
    from urdyn.system.operational import OperationalMemory,OperationalBinding
    b,board=lab;op=OperationalMemory(board,{'one':OperationalBinding('owner','private')})
    e=b.add_evidence('Owner declaration')
    record=op.put('owner','one','owner',key='private',category='preference',value='Private value',origin='declared',evidence_ids=[e.evidence_id],authorized=True)
    service=board.token_index(operational=op);monkeypatch.setattr(service,'_codec',lambda h:fake_codec())
    service.prepare('owner','one',{'memory_id':record['memory_id']})
    monkeypatch.setattr(service,'_codec',lambda h:pytest.fail('private origin triggered encoder'))
    result=service.search('viewer','one','private')
    assert result['matches']==[] and result['reason']=='no_prepared_origins'


def test_readiness_detects_missing_window_and_rebuild_is_idempotent(lab,monkeypatch):
    b,board=lab;m=b.remember('word '*200+'tail');service=board.token_index()
    monkeypatch.setattr(service,'_codec',lambda h:fake_codec())
    origin={'memory_id':m.memory_id};first=service.prepare('owner','one',origin)
    assert service.prepare('owner','one',origin)['window_count']==first['window_count']
    with service._index(b).connect(write=True) as db:db.execute('DELETE FROM token_windows WHERE origin_id=? AND start=0',('memory:'+m.memory_id,))
    assert service.state('owner','one',origin)['state']=='corrupt_rebuild_required'
    service.prepare('owner','one',origin)
    assert service.state('owner','one',origin)['state']=='ready'
