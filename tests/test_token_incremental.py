"""Currentness before eligibility quota, bounded work, cooperative recovery and purge."""
import pytest
from pathlib import Path
from test_neural_information import lab
from test_token_index import fake_codec


def prepared(lab,monkeypatch):
    b,board=lab;service=board.token_index();codec=fake_codec()
    monkeypatch.setattr(service,'_codec',lambda h:codec)
    m=b.remember('Early ' * 180+'late evidence');origin=dict(memory_id=m.memory_id)
    service.prepare('owner','one',origin)
    return b,board,service,origin


def orphans(service,b,count):
    # Deliberately corrupt derived rows, not fake canonical records or citations.
    from urdyn.system.information import encode
    with service._index(b).connect(write=True) as db:
        for i in range(count):
            mid='!'+str(i).zfill(31)
            db.execute('INSERT INTO token_origins VALUES (?,?,?,?,?)',('memory:'+mid,encode(dict(memory_id=mid)),'orphan','{}',0))


def test_more_than_256_unavailable_rows_cannot_hide_current_origin(lab,monkeypatch):
    b,board,s,o=prepared(lab,monkeypatch);orphans(s,b,300)
    r=s.search('owner','one','late',origin_scan_limit=1024)
    assert r['matches'][0]['memory_id']==o['memory_id']
    assert r['origin_scan_exhaustive'] is True
    assert r['origin_limit_reason'] is None


def test_raw_work_limit_is_explicit_and_not_reported_as_exhaustive(lab,monkeypatch):
    b,board,s,o=prepared(lab,monkeypatch);orphans(s,b,300)
    r=s.search('owner','one','late',origin_scan_limit=64)
    assert r['matches']==[] and not r['origin_scan_exhaustive']
    assert r['origin_limit_reason']=='origin_scan_work_limit'
    # Raw private/orphan identifiers are never returned as a continuation token.
    assert 'cursor' not in r


def test_repeated_preparation_skips_encoder_work(lab,monkeypatch):
    b,board,s,o=prepared(lab,monkeypatch);codec=fake_codec()
    codec[0].embed=lambda *a:pytest.fail('unchanged complete origin re-embedded')
    monkeypatch.setattr(s,'_codec',lambda h:codec)
    assert s.prepare('owner','one',o)['reused'] is True


def test_job_queue_never_loads_encoder_during_enqueue_and_is_idempotent(lab,monkeypatch):
    b,board=lab;m=b.remember('A complete memory');s=board.token_index()
    monkeypatch.setattr(s,'_codec',lambda *a:pytest.fail('enqueue loaded encoder'))
    a=s.enqueue('owner','one',dict(memory_id=m.memory_id));z=s.enqueue('owner','one',dict(memory_id=m.memory_id))
    assert a['state']==z['state']=='pending' and z['reused']


def test_deferred_job_and_offline_crash_recovery_preserve_canon(lab,monkeypatch):
    b,board=lab;m=b.remember('A complete memory');s=board.token_index();s.enqueue('owner','one',dict(memory_id=m.memory_id))
    monkeypatch.setattr(s,'_codec',lambda h:None)
    assert s.process_jobs('owner','one')['processed'][0]['state']=='deferred'
    s.enqueue('owner','one',dict(memory_id=m.memory_id))
    def crash(*a,**kw):raise RuntimeError('simulated process death')
    original=s.prepare;monkeypatch.setattr(s,'prepare',crash)
    with pytest.raises(RuntimeError):s.process_jobs('owner','one')
    with pytest.raises(ValueError):s.recover_jobs('owner','one')
    assert s.recover_jobs('owner','one',writers_stopped=True)['reset']==1
    monkeypatch.setattr(s,'prepare',original);monkeypatch.setattr(s,'_codec',lambda h:fake_codec())
    assert s.process_jobs('owner','one')['processed'][0]['state']=='ready'
    assert b.get_memory(m.memory_id).content=='A complete memory'


def test_purge_removes_only_proven_old_vectors_not_canonical_history(lab,monkeypatch):
    b,board,s,o=prepared(lab,monkeypatch);old=b.get_memory(o['memory_id'])
    new=b.remember('Corrected current memory',supersedes=old.memory_id)
    s.prepare('owner','one',dict(memory_id=new.memory_id))
    result=s.purge_page('owner','one')
    assert result['purged']==1 and result['canonical_modified'] is False
    assert b.get_memory(old.memory_id,allow_history=True).content==old.content
    assert s.state('owner','one',dict(memory_id=new.memory_id))['state']=='ready'


def test_purge_does_not_delete_on_revocation(lab,monkeypatch):
    from urdyn.system import AccessDenied
    b,board,s,o=prepared(lab,monkeypatch)
    board.security.authorize=lambda *a:False
    with pytest.raises(AccessDenied):s.purge_page('owner','one')
    board.security.authorize=lambda *a:True
    assert s.state('owner','one',o)['state']=='ready'


def test_reconcile_is_paginated_and_scoped(lab,monkeypatch):
    b,board=lab;b.remember('Simple public record');s=board.token_index()
    monkeypatch.setattr(s,'_codec',lambda *a:pytest.fail('reconcile loaded encoder'))
    result=s.reconcile_page('owner','one',limit=1)
    assert result['scheduled']==1 and result['page_full']
    assert s.reconcile_page('owner','one',after=result['next_cursor'])['scheduled']==0


def test_purge_obsolete_source_without_changing_source_history(lab,monkeypatch):
    from urdyn._documents import _reference
    b,board=lab;(b.path/'manual.md').write_text('Original source contents')
    seed=b.seed(['manual.md'])[0];ref=_reference(b.urdyn_id,seed.source,seed.source.latest_observation)
    s=board.token_index();monkeypatch.setattr(s,'_codec',lambda h:fake_codec())
    s.prepare('owner','one',dict(source_reference=ref.to_dict()))
    (b.path/'manual.md').write_text('Revised contents');b.seed(['manual.md'])
    assert s.purge_page('owner','one')['purged']==1
    assert b.read_document_source(ref,allow_history=True).text=='Original source contents'


def test_incremental_acquisition_schedules_without_model_and_keeps_old_profile(lab,monkeypatch):
    from urdyn.system.token_index import TokenIndex
    b,board=lab;monkeypatch.setattr(TokenIndex,'_codec',lambda *a:pytest.fail('catalog loaded model'))
    n=board.incremental_information(semantic_candidates=False)
    r=n.acquire_text('owner','one','Workshop uses instrument Echo.')
    assert r['token_job']['state']=='pending'
    assert r['catalog']['token_index']['state']=='not_inspected'
    assert n.ask('owner','one','Which instrument does Workshop use?')['coverage']==[True]
    assert board.natural_information().ask('owner','one','Which instrument does Workshop use?',typed=True)['coverage']==[True]


def test_motherboard_uses_prepared_token_candidates_without_promoting_similarity(lab,monkeypatch):
    b,board=lab;n=board.incremental_information();r=n.acquire_text('owner','one','Workshop uses instrument Echo.')
    monkeypatch.setattr(n.token,'_codec',lambda h:fake_codec())
    n.token.process_jobs('owner','one')
    # Remove lexical entry points only for this ablation; same canonical pool.
    monkeypatch.setattr(n,'_lexical_ids',lambda *a,**kw:[])
    out=n.ask('owner','one','Which instrument does Workshop use?')
    assert out['coverage']==[True] and out['factual_admission'] is False
    assert out['token_retrieval'][0]['state']=='ready'
    disabled=board.incremental_information(semantic_candidates=False)
    monkeypatch.setattr(disabled,'_lexical_ids',lambda *a,**kw:[])
    assert disabled.ask('owner','one','Which instrument does Workshop use?')['coverage']==[False]


def test_strict_consumer_job_contracts_and_revocation(lab):
    from urdyn.system import IntegrationAdapter,AccessDenied
    b,board=lab;api=IntegrationAdapter(board)
    n=board.incremental_information(semantic_candidates=False);n.acquire_text('owner','one','Workshop uses instrument Echo.')
    out=api.token_jobs('owner',dict(brain='one',max_jobs=1,retry_deferred=False))
    assert out['processed'][0]['state']=='deferred'
    with pytest.raises(ValueError):api.token_jobs('owner',dict(brain='one',max_jobs=True,retry_deferred=False))
    board.security.authorize=lambda *a:False
    with pytest.raises(AccessDenied):api.token_reconcile('owner',dict(brain='one',after=0,limit=1))


def test_concurrent_workers_claim_each_origin_once(lab,monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    b,board=lab;m=b.remember('Current origin');s=board.token_index();s.enqueue('owner','one',dict(memory_id=m.memory_id))
    entered=threading.Event();release=threading.Event();calls=[]
    def prepare(*a,**kw):
        calls.append(1);entered.set();assert release.wait(5);return dict(state='ready')
    monkeypatch.setattr(s,'prepare',prepare)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first=pool.submit(s.process_jobs,'owner','one',max_jobs=1)
        assert entered.wait(5)
        second=pool.submit(s.process_jobs,'owner','one',max_jobs=1)
        assert second.result(timeout=5)['processed']==[]
        release.set();assert first.result(timeout=5)['processed'][0]['state']=='ready'
    assert len(calls)==1


def test_restore_reconciles_derivatives_from_canonical_memory(lab,tmp_path,monkeypatch):
    from urdyn.system import IntegrationAdapter
    from urdyn.system.operational import OperationalMemory,OperationalBinding
    b,board=lab;n=board.incremental_information(semantic_candidates=False)
    r=n.acquire_text('owner','one','Observatory uses instrument Helios.')
    op=OperationalMemory(board,{'one':OperationalBinding('owner','synthetic')});api=IntegrationAdapter(board)
    snap=api.backup_operational('owner','one','owner',op,tmp_path/'backup',authorized=True,writers_stopped=True,source_reference='incremental-synthetic',policy_reference='test policy')
    rb,_,report=api.restore_operational(tmp_path/'backup',tmp_path/'restore',expected_manifest_sha256=snap['manifest_sha256'],expected_source_reference='incremental-synthetic',security=board.security)
    assert report['status']=='RESTORED_AND_VERIFIED'
    token=rb.token_index();token.reconcile_page('owner','one')
    monkeypatch.setattr(token,'_codec',lambda h:fake_codec())
    assert token.process_jobs('owner','one')['processed'][0]['state']=='ready'
    assert token.state('owner','one',dict(memory_id=r['memory_id']))['coverage']=='full_nonwhitespace'


def test_derivatives_cannot_be_opened_as_another_brain(lab,tmp_path,monkeypatch):
    import shutil
    from urdyn import Urdyn,BrainBinding,BrainRouter
    from urdyn.system import Motherboard
    b,board,s,o=prepared(lab,monkeypatch)
    second=Urdyn.create(tmp_path/'other','general');other=Motherboard(BrainRouter({'one':BrainBinding(second.urdyn_id,second.path)}),board.security,tmp_path/'other-reviews').token_index()
    import sqlite3
    dest=other._index(second).path;dest.parent.mkdir(parents=True)
    monkeypatch.setattr(other,'_codec',lambda h:pytest.fail('wrong Brain loaded encoder'))
    # The index keeps recent commits in its write-ahead log: a copy of the main
    # file alone holds part of it, a backup holds all of it. Neither is read as
    # this Brain's index.
    shutil.copyfile(s._index(b).path,dest)
    try:result=other.search('owner','one','late')
    except ValueError as exc:assert 'incompatible derived' in str(exc)
    else:assert not result.get('items') and not result.get('hits'),result
    for suffix in ('','-wal','-shm'):Path(str(dest)+suffix).unlink(missing_ok=True)
    source,target=sqlite3.connect(s._index(b).path),sqlite3.connect(dest)
    with target:source.backup(target)
    source.close();target.close()
    with pytest.raises(ValueError,match='incompatible derived'):other.search('owner','one','late')


def test_state_and_search_reject_malformed_codec_without_false_readiness(lab,monkeypatch):
    b,board,s,o=prepared(lab,monkeypatch)
    with s._index(b).connect(write=True) as db:db.execute("UPDATE token_origins SET codec='[]'")
    assert s.state('owner','one',o)['state']=='corrupt_rebuild_required'
    assert s.search('owner','one','late')['reason']=='invalid_stored_codec'


def test_incremental_query_never_triggers_legacy_semantic_refresh(lab,monkeypatch):
    from urdyn import Urdyn
    b,board=lab;n=board.incremental_information(semantic_candidates=False)
    n.acquire_text('owner','one','Observatory uses instrument Helios.')
    monkeypatch.setattr(Urdyn,'query',lambda *a,**kw:pytest.fail('legacy semantic refresh invoked'))
    assert n.ask('owner','one','Which instrument does Observatory use?')['coverage']==[True]


def test_lexical_fallback_does_not_admit_unverified_lesson(lab):
    b,board=lab;b.remember('Observatory uses instrument Helios.',kind='lesson',epistemic_state='inferred')
    out=board.incremental_information(semantic_candidates=False).ask('owner','one','Which instrument does Observatory use?')
    assert out['evidence']==[]


def test_readiness_never_mixes_two_complete_index_generations(lab,monkeypatch):
    import sqlite3,hashlib,json
    from contextlib import contextmanager
    from urdyn.system.neural_index import EpisodeIndex
    from urdyn.system.information import encode
    b,board,s,o=prepared(lab,monkeypatch);path=s._index(b).path
    original=EpisodeIndex.connect;changed=[False]
    with sqlite3.connect(path) as db:db.execute('PRAGMA journal_mode=WAL')
    def publish_successor():
        with sqlite3.connect(path) as db:
            raw=db.execute('SELECT codec FROM token_origins').fetchone()[0]
            codec=dict(json.loads(raw),model_id='successor-model',limit=512)
            blob=db.execute('SELECT vector FROM token_windows LIMIT 1').fetchone()[0]
            db.execute('DELETE FROM token_windows')
            db.execute('INSERT INTO token_windows VALUES (?,?,?,?,?)',('memory:'+o['memory_id'],0,len(b.get_memory(o['memory_id']).content),blob,hashlib.sha256(blob).hexdigest()))
            db.execute('UPDATE token_origins SET codec=?,window_count=1',(encode(codec),))
    class Reader:
        def __init__(self,db):self.db=db
        def execute(self,sql,*args):
            cursor=self.db.execute(sql,*args)
            if sql.startswith('SELECT digest,codec') and not changed[0]:
                row=cursor.fetchone();changed[0]=True;publish_successor()
                class Captured:
                    def fetchone(self):return row
                return Captured()
            return cursor
    @contextmanager
    def connect(index,write=False):
        with original(index,write=write) as db:yield db if write else Reader(db)
    monkeypatch.setattr(EpisodeIndex,'connect',connect)
    first=s.state('owner','one',o);second=s.state('owner','one',o)
    # Both publications are complete; mixing an old count with new windows would
    # falsely report corruption. The snapshot must report either whole version.
    assert first['state']==second['state']=='ready'
    assert first['codec']['model_id']!='successor-model'
    assert second['codec']['model_id']=='successor-model'


@pytest.mark.parametrize('text,question',[
 ('Lyra uses sensor Mira.','Which sensor does Lyra not use?'),
 ('Mira produces measurements daily.','What measurements does Mira fail to produce?'),
 ('Lince utilizza il sensore Zefiro.','Quale sensore utilizza Lince in condizioni aride?'),
 ('Zefiro produce misurazioni stabili.','Quali misurazioni produce Zefiro quando piove?'),
])
def test_opt_in_interpreter_does_not_discard_unparsed_subject_material(lab,text,question):
    b,board=lab;n=board.incremental_information(semantic_candidates=False)
    n.acquire_text('owner','one',text)
    result=n.ask('owner','one',question)
    assert result['evidence']==[]
    assert result['interpretation']=='unconsumed_subject_material'
    # The previous experimental profile is a visible control, not silently changed.
    assert board.natural_information().ask('owner','one',question,typed=True)['evidence']


def test_catalog_and_job_rollback_together_while_canonical_memory_survives(lab,monkeypatch):
    from urdyn.system.token_jobs import TokenJobs
    b,board=lab;n=board.incremental_information(semantic_candidates=False)
    first=n.acquire_text('owner','one','Seed uses instrument Alpha.')
    def fail(*args,**kwargs):raise OSError('injected second insert failure')
    monkeypatch.setattr(TokenJobs,'_enqueue_row',fail)
    receipt=n.acquire_text('owner','one','Observatory uses instrument Helios.')
    assert receipt['index_state']=='pending_rebuild' and receipt['token_job']['state']=='pending_reconciliation'
    assert b.get_memory(receipt['memory_id']).content=='Observatory uses instrument Helios.'
    with n.token._index(b).connect() as db:
        assert db.execute('SELECT memory_id FROM natural_catalogs WHERE memory_id=?',(receipt['memory_id'],)).fetchall()==[]
        assert db.execute('SELECT origin_id FROM token_jobs WHERE origin_id=?',('memory:'+receipt['memory_id'],)).fetchall()==[]
        assert db.execute('SELECT memory_id FROM natural_catalogs WHERE memory_id=?',(first['memory_id'],)).fetchone()


def test_complete_literal_request_avoids_semantic_work_without_claiming_sufficiency(lab,monkeypatch):
    b,board=lab;n=board.incremental_information()
    n.acquire_text('owner','one','Observatory uses instrument Helios.')
    monkeypatch.setattr(n.token,'search',lambda *a,**kw:pytest.fail('unnecessary semantic work'))
    out=n.ask('owner','one','Which instrument does Observatory use?')
    assert out['coverage']==[True] and out['semantic_stage']=='skipped_after_literal_coverage'
    assert out['sufficiency']=='not_verified' and out['retrieval_exhaustiveness']=='not_assessed'


def test_missing_shared_encoder_releases_unattempted_batch_claims(lab,monkeypatch):
    b,board=lab;s=board.token_index()
    for text in ('One uses Two.','Three uses Four.'):
        m=b.remember(text);s.enqueue('owner','one',dict(memory_id=m.memory_id))
    monkeypatch.setattr(s,'_codec',lambda h:None)
    assert len(s.process_jobs('owner','one',max_jobs=4)['processed'])==1
    with s._index(b).connect() as db:
        assert sorted(r[0] for r in db.execute('SELECT state FROM token_jobs'))==['deferred','pending']


def test_committed_vectors_and_job_survive_interruption_before_receipt(lab,monkeypatch):
    b,board=lab;s=board.token_index();m=b.remember('A complete current memory')
    s.enqueue('owner','one',dict(memory_id=m.memory_id));monkeypatch.setattr(s,'_codec',lambda h:fake_codec())
    original=s.prepare
    def interrupted(*a,**kw):
        original(*a,**kw);raise RuntimeError('simulated lost receipt after commit')
    monkeypatch.setattr(s,'prepare',interrupted)
    with pytest.raises(RuntimeError):s.process_jobs('owner','one')
    assert s.state('owner','one',dict(memory_id=m.memory_id))['state']=='ready'
    assert s.recover_jobs('owner','one',writers_stopped=True)['reset']==0
    assert s.process_jobs('owner','one')['processed']==[]
