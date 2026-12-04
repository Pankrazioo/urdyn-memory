"""Rebuildable episode adjacency. IDs only; canonical memory is authoritative."""
import sqlite3
from contextlib import contextmanager


class EpisodeIndex:
    def __init__(self,path,brain_id):self.path,self.brain_id=path,brain_id

    @contextmanager
    def connect(self,write=False):
        if write:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            db=sqlite3.connect(self.path,timeout=2)
        else:db=sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)
        try:
            with db:
                if write:
                    db.execute('CREATE TABLE IF NOT EXISTS identity (brain_id TEXT PRIMARY KEY, version INTEGER NOT NULL)')
                    db.execute('INSERT OR IGNORE INTO identity VALUES (?,2)',(self.brain_id,))
                    db.execute('CREATE TABLE IF NOT EXISTS members (episode_id TEXT NOT NULL, memory_id TEXT NOT NULL, PRIMARY KEY(episode_id,memory_id))')
                    db.execute('CREATE INDEX IF NOT EXISTS member_lookup ON members(memory_id,episode_id)')
                if db.execute('SELECT brain_id,version FROM identity').fetchall()!=[(self.brain_id,2)]:
                    raise ValueError('incompatible derived episode index')
                yield db
        finally:db.close()

    def publish(self,episode_id,members):
        with self.connect(write=True) as db:
            db.execute('DELETE FROM members WHERE episode_id=?',(episode_id,))
            db.executemany('INSERT INTO members VALUES (?,?)',((episode_id,m) for m in members))

    def lookup(self,memory_id,limit):
        if not self.path.exists():return (), 'absent'
        with self.connect() as db:
            rows=db.execute('SELECT episode_id FROM members WHERE memory_id=? ORDER BY episode_id LIMIT ?', (memory_id,limit+1)).fetchall()
        return tuple(r[0] for r in rows[:limit]),'truncated' if len(rows)>limit else 'available'

    def publish_map(self,observation_id,source_id,digest,payload):
        import json,hashlib
        raw=json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(',',':'))
        with self.connect(write=True) as db:
            db.execute('CREATE TABLE IF NOT EXISTS document_maps (observation_id TEXT PRIMARY KEY, source_id TEXT NOT NULL, digest TEXT NOT NULL, payload TEXT NOT NULL, checksum TEXT NOT NULL)')
            db.execute('INSERT OR REPLACE INTO document_maps VALUES (?,?,?,?,?)',
                (observation_id,source_id,digest,raw,hashlib.sha256(raw.encode()).hexdigest()))

    def load_map(self,observation_id,source_id,digest):
        import json,hashlib
        if not self.path.exists():return None
        with self.connect() as db:
            row=db.execute('SELECT source_id,digest,payload,checksum FROM document_maps WHERE observation_id=?',(observation_id,)).fetchone()
        if row is None:return None
        if row[0]!=source_id or row[1]!=digest or hashlib.sha256(row[2].encode()).hexdigest()!=row[3]:
            raise ValueError('derived document map binding/checksum mismatch')
        return json.loads(row[2])

    def publish_natural_catalog(self,memory_id,digest,payload,*,schedule_token=False):
        """Offsets and extraction metadata only; consumers still resolve canon."""
        import json,hashlib
        if type(schedule_token) is not bool:raise ValueError('boolean token scheduling required')
        raw=json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(',',':'))
        with self.connect(write=True) as db:
            db.execute('CREATE TABLE IF NOT EXISTS natural_catalogs (memory_id TEXT PRIMARY KEY,digest TEXT NOT NULL,payload TEXT NOT NULL,checksum TEXT NOT NULL)')
            db.execute('INSERT OR REPLACE INTO natural_catalogs VALUES (?,?,?,?)',
                (memory_id,digest,raw,hashlib.sha256(raw.encode()).hexdigest()))
            if schedule_token:
                from .token_jobs import TokenJobs
                from .information import encode
                return TokenJobs._enqueue_row(db,'memory:'+memory_id,encode(dict(memory_id=memory_id)),digest)

    def load_natural_catalog(self,memory_id,digest,recipe):
        """Read-only cache lookup; callers authorize and revalidate canonical spans."""
        import json,hashlib
        if not self.path.exists():return None
        with self.connect() as db:
            row=db.execute('SELECT digest,payload,checksum FROM natural_catalogs WHERE memory_id=?',(memory_id,)).fetchone()
        if row is None:return None
        if row[0]!=digest or hashlib.sha256(row[1].encode()).hexdigest()!=row[2]:
            raise ValueError('natural catalog checksum/binding mismatch')
        value=json.loads(row[1])
        if value.get('catalog_recipe')!=recipe:return None
        return value

    def clarification_reset(self,*,writers_stopped=False):
        with self.connect(write=True) as db:
            db.execute('CREATE TABLE IF NOT EXISTS clarification_meta (id INTEGER PRIMARY KEY,ready INTEGER NOT NULL,cursor INTEGER NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS clarifications (proposal_key TEXT PRIMARY KEY,evidence_id TEXT NOT NULL,source_id TEXT NOT NULL,target_id TEXT NOT NULL,recipient TEXT NOT NULL,state TEXT NOT NULL)')
            meta=db.execute('SELECT ready FROM clarification_meta WHERE id=1').fetchone()
            if meta and meta[0]!=1 and not writers_stopped:raise ValueError('explicit offline recovery required')
            db.execute('DELETE FROM clarifications')
            db.execute('INSERT OR REPLACE INTO clarification_meta VALUES (1,0,0)')

    def clarification_meta(self):
        if not self.path.exists():return None
        try:
            with self.connect() as db:return db.execute('SELECT ready,cursor FROM clarification_meta WHERE id=1').fetchone()
        except sqlite3.OperationalError:return None

    def clarification_lock(self,key,previous):
        with self.connect(write=True) as db:
            if db.execute('UPDATE clarification_meta SET ready=-1 WHERE id=1 AND ready=1').rowcount!=1:return False
            row=db.execute('SELECT evidence_id FROM clarifications WHERE proposal_key=?',(key,)).fetchone()
            if (row[0] if row else None)!=previous:
                db.execute('UPDATE clarification_meta SET ready=1 WHERE id=1')
                return False
            return True

    def clarification_publish(self,key,eid,record,*,ready=True,cursor=None):
        import hashlib
        recipient=hashlib.sha256(record['recipient'].encode()).hexdigest()
        with self.connect(write=True) as db:
            db.execute('INSERT OR REPLACE INTO clarifications VALUES (?,?,?,?,?,?)',
                (key,eid,*record['members'],recipient,record['state']))
            if ready:db.execute('UPDATE clarification_meta SET ready=1 WHERE id=1')
            if cursor is not None:db.execute('UPDATE clarification_meta SET cursor=? WHERE id=1',(cursor,))

    def clarification_advance(self,after,cursor,ready):
        with self.connect(write=True) as db:
            changed=db.execute('UPDATE clarification_meta SET cursor=?,ready=? WHERE id=1 AND cursor=? AND ready=0',(cursor,int(ready),after)).rowcount
            if changed!=1:raise ValueError('rebuild cursor changed')

    def clarification_rows(self,*,key=None,recipient=None,endpoint=None,limit=64,active_only=False):
        import hashlib
        if self.clarification_meta() is None:return ()
        with self.connect() as db:
            if key is not None:return db.execute('SELECT proposal_key,evidence_id,state FROM clarifications WHERE proposal_key=?',(key,)).fetchall()
            if recipient is not None:
                states=" AND state IN ('pending','deferred')" if active_only else ''
                return db.execute('SELECT proposal_key,evidence_id,state FROM clarifications WHERE recipient=?'+states+' ORDER BY proposal_key LIMIT ?', (hashlib.sha256(recipient.encode()).hexdigest(),limit)).fetchall()
            return db.execute('SELECT proposal_key,evidence_id,state FROM clarifications WHERE source_id=? OR target_id=? ORDER BY proposal_key LIMIT ?', (endpoint,endpoint,limit)).fetchall()
