"""One Motherboard profile per user or organization, stored outside every Brain.

The profile holds only the *base*: the subject and the entities of their world
(people, devices, projects, places, systems, terms) with multilingual aliases,
which entity is part of which, and which Brains exist and where they live. It
never copies Brain contents and never grants access to a Brain.

Every entity carries provenance and a status. Only ``confirmed`` entries can
support an exclusion decision; ``proposed`` entries can only make an outcome
uncertain. Host identity is trusted, not authenticated, as in the rest of the
local Motherboard.
"""
from contextlib import contextmanager
import json
from pathlib import Path
import re
import sqlite3
from unicodedata import normalize
from uuid import uuid4

from urdyn._lexicon import DeletionIndex, stem

SCHEMA = 'urdyn-motherboard-profile-v2'
READABLE = frozenset({'urdyn-motherboard-profile-v1', SCHEMA})
KINDS = frozenset({'person', 'organization', 'device', 'project', 'place', 'system',
                   'artifact', 'event', 'concept', 'other'})
SUBJECTS = frozenset({'person', 'organization'})
STATUSES = frozenset({'confirmed', 'proposed', 'rejected'})
SOURCES = frozenset({'introduction', 'dialogue', 'memory', 'review'})
MAX_ENTITIES = 10000
MAX_ALIASES = 32
MAX_ALIAS_TOKENS = 8
MAX_PARENTS = 8
# Owner-declared links. part_of is hierarchical and transitive; the others
# relate two entities one hop apart. A linked entity is never "different".
LINK_KINDS = frozenset({'part_of', 'uses', 'used_at', 'runs', 'works_on', 'located_in', 'member_of', 'related_to'})
_LEADING = frozenset({'the', 'a', 'an', 'il', 'lo', 'la', 'i', 'gli', 'le', 'l', 'un', 'una', 'uno'})
# "<representation> of <entity>" refers to the representation, not the entity
# (a photo of the PC, a tabletop model of the telescope). Closed EN/IT lists.
_REPRESENTATIONS = frozenset({
    'model', 'models', 'replica', 'replicas', 'mockup', 'mock', 'picture', 'pictures', 'photo', 'photos',
    'photograph', 'drawing', 'diagram', 'poster', 'toy', 'simulator', 'simulation', 'screenshot', 'render',
    'modello', 'modellino', 'modellini', 'replica', 'foto', 'fotografia', 'immagine', 'disegno', 'schema',
    'giocattolo', 'simulatore', 'simulazione'})
_OF = frozenset({'of', 'di', 'del', 'della', 'dello', 'dei', 'degli', 'delle', 'dell'})
# Third-person references to the profile subject and to the machine that hosts
# the Brain. First person is excluded on purpose: requests usually come from an
# agent, for whom "me" is the agent itself. Applied to requests only.
_SUBJECT_WORDS = {
    'person': ('utente', 'user', 'proprietario', 'titolare', 'the owner'),
    'organization': ('azienda', 'organizzazione', 'company', 'organization', 'organisation', 'team', 'squadra'),
}
_DEVICE_WORDS = ('questo computer', 'questo pc', 'questa macchina', 'questo host', 'this computer',
                 'this machine', 'this pc', 'this host')


def fold(text):
    """Accent- and case-insensitive word tokens used for alias matching."""
    folded = normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii').casefold()
    return re.findall(r'\w+', folded)


def _spans(text):
    """Folded words with their character spans in the original text."""
    words = []
    for match in re.finditer(r'\w+', text):
        for word in fold(match.group()):
            words.append((word, match.start(), match.end()))
    return words


def alias_key(alias):
    words = fold(alias)
    while len(words) > 1 and words[0] in _LEADING:
        words = words[1:]
    if not words or len(words) > MAX_ALIAS_TOKENS:
        raise ValueError('alias must contain 1..8 words')
    return ' '.join(words)


def _text(value, name, limit=128):
    if type(value) is not str or not value.strip() or len(value) > limit:
        raise ValueError(f'bounded nonempty {name} required')
    return value.strip()


class ProfileDenied(PermissionError):
    """Only the profile owner can declare or review the base context."""


_TABLES = (
    'CREATE TABLE IF NOT EXISTS links (entity_id TEXT NOT NULL, kind TEXT NOT NULL, target_id TEXT NOT NULL,'
    ' source TEXT NOT NULL, author TEXT NOT NULL, PRIMARY KEY (entity_id, kind, target_id))',
    'CREATE TABLE IF NOT EXISTS brains (brain_id TEXT PRIMARY KEY, label TEXT NOT NULL,'
    ' host_entity_id TEXT, author TEXT NOT NULL)',
)


class MotherboardProfile:
    """SQLite store; one file per Motherboard, never placed inside a Brain."""

    def __init__(self, path, *, read_only=False):
        self.path, self.read_only = Path(path), read_only
        self._cache = None
        with self.connect() as db:
            meta = dict(db.execute('SELECT key,value FROM meta'))
            if meta.get('schema') not in READABLE:
                raise ValueError('not a Motherboard profile')
            if meta['schema'] != SCHEMA and not read_only:
                # v1 -> v2 is additive: part-of links and the Brain register.
                for statement in _TABLES:
                    db.execute(statement)
                db.execute("UPDATE meta SET value=? WHERE key='schema'", (SCHEMA,))
            self._v2 = bool(db.execute(
                "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='links'").fetchone()[0])
        self.owner, self.subject_kind = meta['owner'], meta['subject_kind']

    @classmethod
    def create(cls, path, *, owner, subject_kind='person', subject_name=None):
        path = Path(path)
        _text(owner, 'owner')
        if subject_kind not in SUBJECTS:
            raise ValueError('profile subject must be a person or an organization')
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            raise FileExistsError('profile already exists')
        db = sqlite3.connect(path)
        try:
            with db:
                db.execute('CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
                db.execute('CREATE TABLE entities (entity_id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL,'
                           ' description TEXT NOT NULL, status TEXT NOT NULL, source TEXT NOT NULL,'
                           ' source_ref TEXT, author TEXT NOT NULL, reviewer TEXT)')
                db.execute('CREATE TABLE aliases (entity_id TEXT NOT NULL, alias TEXT NOT NULL, alias_key TEXT NOT NULL,'
                           ' status TEXT NOT NULL, source TEXT NOT NULL, PRIMARY KEY (entity_id, alias_key))')
                db.execute('CREATE INDEX alias_lookup ON aliases(alias_key)')
                for statement in _TABLES:
                    db.execute(statement)
                db.executemany('INSERT INTO meta VALUES (?,?)', [
                    ('schema', SCHEMA), ('owner', owner), ('subject_kind', subject_kind), ('revision', '0'),
                    ('profile_id', uuid4().hex)])
        finally:
            db.close()
        profile = cls(path)
        if subject_name is not None:
            [subject] = profile.introduce(owner, [dict(name=subject_name, kind=subject_kind, aliases=[])])
            with profile.connect() as db:
                db.execute("INSERT INTO meta VALUES ('subject_entity', ?)", (subject,))
        return profile

    @contextmanager
    def connect(self):
        db = (sqlite3.connect(self.path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)
              if self.read_only else sqlite3.connect(self.path, timeout=2))
        try:
            with db:
                yield db
        finally:
            db.close()

    def _require_owner(self, principal):
        if principal != self.owner:
            raise ProfileDenied('only the profile owner can declare or review entities')

    def _require_writable(self):
        if self.read_only:
            raise ValueError('read-only profile')

    def _bump(self, db):
        db.execute("UPDATE meta SET value=CAST(value AS INTEGER)+1 WHERE key='revision'")

    def _find(self, db, name):
        """Active entity ids whose name or alias folds to the given text."""
        key = alias_key(name)
        return sorted({row[0] for row in db.execute(
            "SELECT a.entity_id FROM aliases a JOIN entities e USING(entity_id)"
            " WHERE a.alias_key=? AND e.status!='rejected'", (key,))})

    def _insert(self, db, principal, entity, status, source, source_ref=None):
        name = _text(entity.get('name'), 'name')
        kind = entity.get('kind', 'other')
        if kind not in KINDS:
            raise ValueError('unknown entity kind')
        description = entity.get('description', '')
        if type(description) is not str or len(description) > 512:
            raise ValueError('bounded description required')
        aliases = entity.get('aliases', [])
        if type(aliases) not in (list, tuple) or len(aliases) > MAX_ALIASES:
            raise ValueError('bounded alias list required')
        if set(entity) - {'name', 'kind', 'description', 'aliases', 'part_of', 'links'}:
            raise ValueError('unknown entity field')
        if db.execute('SELECT count(*) FROM entities').fetchone()[0] >= MAX_ENTITIES:
            raise ValueError('profile capacity reached')
        same = db.execute(
            "SELECT count(*) FROM entities e JOIN aliases a USING(entity_id) WHERE a.alias_key=? AND e.kind=?"
            " AND e.status!='rejected' AND lower(e.name)=lower(?)", (alias_key(name), kind, name)).fetchone()[0]
        if same:
            # The same name and kind twice makes every mention ambiguous; a
            # second spelling is an alias, a different referent needs its own name.
            raise ValueError(f'entity already declared: {name}')
        entity_id = uuid4().hex
        db.execute('INSERT INTO entities VALUES (?,?,?,?,?,?,?,?,?)',
                   (entity_id, kind, name, description, status, source,
                    json.dumps(source_ref, sort_keys=True) if source_ref else None, principal, None))
        for alias in dict.fromkeys([name, *(_text(a, 'alias') for a in aliases)]):
            db.execute('INSERT OR IGNORE INTO aliases VALUES (?,?,?,?,?)',
                       (entity_id, alias, alias_key(alias), status, source))
        return entity_id

    def _link(self, db, principal, entity_id, parent, source, kind='part_of'):
        if kind not in LINK_KINDS:
            raise ValueError('unknown link kind')
        if not self._v2:
            raise ValueError('profile needs a writable open to upgrade before linking')
        targets = [parent] if db.execute('SELECT 1 FROM entities WHERE entity_id=?', (parent,)).fetchone() \
            else self._find(db, _text(parent, 'parent'))
        if len(targets) != 1:
            raise ValueError(f'link target must name exactly one entity: {parent}')
        target = targets[0]
        if target == entity_id or kind == 'part_of' and entity_id in self._ancestors(db, target):
            raise ValueError('part_of would create a cycle')
        if db.execute('SELECT count(*) FROM links WHERE entity_id=?', (entity_id,)).fetchone()[0] >= 4 * MAX_PARENTS:
            raise ValueError('too many links')
        db.execute('INSERT OR IGNORE INTO links VALUES (?,?,?,?,?)', (entity_id, kind, target, source, principal))

    @staticmethod
    def _ancestors(db, entity_id):
        seen, frontier = set(), [entity_id]
        while frontier:
            for (parent,) in db.execute("SELECT target_id FROM links WHERE entity_id=? AND kind='part_of'",
                                        (frontier.pop(),)):
                if parent not in seen:
                    seen.add(parent)
                    frontier.append(parent)
        return seen

    def introduce(self, principal, entities, *, source='introduction'):
        """Owner declaration (onboarding or dialogue): confirmed entities.

        ``part_of`` names entities declared earlier or in the same call.
        """
        self._require_owner(principal)
        if source not in {'introduction', 'dialogue'}:
            raise ValueError('owner declarations come from introduction or dialogue')
        self._require_writable()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            ids = [self._insert(db, principal, entity, 'confirmed', source) for entity in entities]
            for entity_id, entity in zip(ids, entities):
                parents = entity.get('part_of', [])
                if type(parents) not in (list, tuple):
                    raise ValueError('part_of must be a list')
                for parent in parents:
                    self._link(db, principal, entity_id, parent, source)
                links = entity.get('links', [])
                if type(links) not in (list, tuple) or any(type(l) is not dict or set(l) != {'kind', 'target'} for l in links):
                    raise ValueError('links must be a list of {kind, target}')
                for link in links:
                    self._link(db, principal, entity_id, link['target'], source, link['kind'])
            self._bump(db)
        return ids

    def propose(self, principal, entity, *, source_ref):
        """Entity learned from a memory: usable only for uncertain outcomes."""
        if type(source_ref) is not dict or set(source_ref) != {'brain_id', 'memory_id', 'digest'}:
            raise ValueError('memory provenance required')
        if 'part_of' in entity or 'links' in entity:
            raise ValueError('only the owner declares links')
        self._require_writable()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            entity_id = self._insert(db, principal, entity, 'proposed', 'memory', source_ref)
            self._bump(db)
        return entity_id

    def link(self, principal, entity_id, parent, kind='part_of'):
        """Owner declares a link: part of, uses, used at, runs, works on, located in..."""
        self._require_owner(principal)
        self._require_writable()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute("SELECT 1 FROM entities WHERE entity_id=? AND status!='rejected'", (entity_id,)).fetchone():
                raise ValueError('active entity required')
            self._link(db, principal, entity_id, parent, 'dialogue', kind)
            self._bump(db)

    def register_brain(self, principal, brain_id, label, *, host=None):
        """Owner records a Brain and, optionally, the device that hosts it."""
        self._require_owner(principal)
        self._require_writable()
        if type(brain_id) is not str or not re.fullmatch(r'[0-9a-f]{32}', brain_id):
            raise ValueError('canonical brain id required')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            host_id = None
            if host is not None:
                found = self._find(db, _text(host, 'host'))
                if len(found) != 1 or db.execute('SELECT kind FROM entities WHERE entity_id=?', found).fetchone()[0] != 'device':
                    raise ValueError('host must name exactly one device entity')
                host_id = found[0]
            db.execute('INSERT OR REPLACE INTO brains VALUES (?,?,?,?)',
                       (brain_id, _text(label, 'label'), host_id, principal))
            self._bump(db)

    def add_aliases(self, principal, entity_id, aliases):
        """Owner adds confirmed aliases, e.g. a translation learned in dialogue."""
        self._require_owner(principal)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT status FROM entities WHERE entity_id=?', (entity_id,)).fetchone()
            if row is None or row[0] == 'rejected':
                raise ValueError('active entity required')
            present = db.execute('SELECT count(*) FROM aliases WHERE entity_id=?', (entity_id,)).fetchone()[0]
            if present + len(aliases) > MAX_ALIASES + 1:
                raise ValueError('alias capacity reached')
            for alias in aliases:
                db.execute('INSERT OR REPLACE INTO aliases VALUES (?,?,?,?,?)',
                           (entity_id, _text(alias, 'alias'), alias_key(alias), 'confirmed', 'dialogue'))
            self._bump(db)

    def review(self, principal, entity_id, *, approve):
        if type(approve) is not bool:
            raise ValueError('approve must be bool')
        self._require_owner(principal)
        status = 'confirmed' if approve else 'rejected'
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT status FROM entities WHERE entity_id=?', (entity_id,)).fetchone()
            if row is None or row[0] != 'proposed':
                raise ValueError('pending proposal required')
            db.execute('UPDATE entities SET status=?,reviewer=? WHERE entity_id=?', (status, principal, entity_id))
            db.execute("UPDATE aliases SET status=? WHERE entity_id=? AND status='proposed'", (status, entity_id))
            self._bump(db)

    def entities(self, *, status=None):
        if status is not None and status not in STATUSES:
            raise ValueError('unknown status')
        query = 'SELECT entity_id,kind,name,description,status,source,source_ref,author,reviewer FROM entities'
        with self.connect() as db:
            rows = db.execute(query + (' WHERE status=?' if status else '') + ' ORDER BY name,entity_id',
                              (status,) if status else ()).fetchall()
            aliases, parents = {}, {}
            for entity_id, alias, state in db.execute('SELECT entity_id,alias,status FROM aliases ORDER BY alias'):
                aliases.setdefault(entity_id, []).append(dict(alias=alias, status=state))
            links = {}
            if self._v2:
                for entity_id, kind, target in db.execute("SELECT entity_id,kind,target_id FROM links"):
                    if kind == 'part_of':
                        parents.setdefault(entity_id, []).append(target)
                    else:
                        links.setdefault(entity_id, []).append(dict(kind=kind, target=target))
        fields = ('entity_id', 'kind', 'name', 'description', 'status', 'source', 'source_ref', 'author', 'reviewer')
        result = []
        for row in rows:
            entity = dict(zip(fields, row))
            entity['source_ref'] = json.loads(entity['source_ref']) if entity['source_ref'] else None
            entity['aliases'] = aliases.get(entity['entity_id'], [])
            entity['part_of'] = sorted(parents.get(entity['entity_id'], []))
            entity['links'] = sorted(links.get(entity['entity_id'], []), key=lambda l: (l['kind'], l['target']))
            result.append(entity)
        return result

    def _table(self):
        with self.connect() as db:
            meta = dict(db.execute('SELECT key,value FROM meta'))
            if self._cache is not None and self._cache['revision'] == meta['revision']:
                return self._cache
            table, kinds, names, parents, brains, peers = {}, {}, {}, {}, {}, {}
            for entity_id, key, status in db.execute(
                    "SELECT a.entity_id,a.alias_key,a.status FROM aliases a JOIN entities e USING(entity_id)"
                    " WHERE a.status!='rejected' AND e.status!='rejected'"):
                table.setdefault(tuple(key.split()), {})[entity_id] = status
            for entity_id, kind, name, status in db.execute(
                    "SELECT entity_id,kind,name,status FROM entities WHERE status!='rejected'"):
                kinds[entity_id], names[entity_id] = kind, name
            if self._v2:
                for entity_id, kind, target in db.execute("SELECT entity_id,kind,target_id FROM links"):
                    if entity_id in kinds and target in kinds:
                        if kind == 'part_of':
                            parents.setdefault(entity_id, set()).add(target)
                        else:
                            peers.setdefault(entity_id, set()).add(target)
                            peers.setdefault(target, set()).add(entity_id)
                for brain_id, label, host in db.execute('SELECT brain_id,label,host_entity_id FROM brains'):
                    brains[brain_id] = dict(label=label, host=host if host in kinds else None)
        subject = meta.get('subject_entity')
        stems = {}
        for key, found in table.items():
            stems.setdefault(tuple(stem(w) for w in key), {}).update(found)
        typos = DeletionIndex({w for key in table for w in key})
        identity = meta.get('profile_id') or str(self.path.resolve())
        self._cache = dict(revision=meta['revision'], key=f"{identity}:{meta['revision']}", aliases=table, stems=stems, typos=typos, kinds=kinds,
                           names=names, parents=parents, peers=peers, brains=brains,
                           subject=subject if subject in kinds else None)
        return self._cache

    def snapshot(self):
        """One consistent view of the profile for a whole request (one DB read)."""
        return self._table()

    def subject(self):
        """Entity id of the person or organization the profile describes."""
        return self._table()['subject']

    def brain(self, brain_id):
        """Registered label and host device of a Brain, or None."""
        return self._table()['brains'].get(brain_id)

    def aliases(self, entity_id, limit=4):
        """Other names of an entity (not its canonical name), for an agent's vocabulary."""
        with self.connect() as db:
            rows = db.execute("SELECT a.alias FROM aliases a JOIN entities e USING(entity_id) WHERE a.entity_id=?"
                              " AND a.status!='rejected' AND a.alias!=e.name ORDER BY a.alias LIMIT ?",
                              (entity_id, limit)).fetchall()
        return [row[0] for row in rows]

    def name(self, entity_id):
        return self._table()['names'].get(entity_id)

    def kind(self, entity_id):
        return self._table()['kinds'].get(entity_id)

    def related(self, entity_ids):
        """Entities connected to the given ones by part_of, in either direction."""
        parents = self._table()['parents']
        children = {}
        for child, ups in parents.items():
            for up in ups:
                children.setdefault(up, set()).add(child)
        found = set()
        for graph in (parents, children):
            frontier = list(entity_ids)
            while frontier:
                for other in graph.get(frontier.pop(), ()):
                    if other not in found:
                        found.add(other)
                        frontier.append(other)
        state = self._table()
        for entity_id in set(entity_ids) | found:
            found |= state['peers'].get(entity_id, set())
        return found - set(entity_ids)

    def resolve(self, text, *, brain_id=None, typos=None, state=None):
        """Greedy longest alias match over folded words; no inference beyond aliases.

        A longer alias consumes its words, so "a tabletop model of the imaging
        telescope" resolves to the model, not to the telescope it depicts. With
        ``brain_id`` (requests only), third-person references to the user and
        to this machine resolve to the subject and to the Brain's host device.
        Inflected forms match through light stems; with ``typos`` (requests
        only, on by default with ``brain_id``) a word one edit away from a
        known alias word matches with status ``fuzzy``, which never excludes.
        """
        typos = brain_id is not None if typos is None else typos
        if type(text) is not str:
            raise ValueError('text required')
        state = state or self._table()
        table = state['aliases']
        deictic = {}
        if brain_id is not None:
            if state['subject'] is not None:
                for phrase in _SUBJECT_WORDS[self.subject_kind]:
                    deictic[tuple(phrase.split())] = state['subject']
            host = (state['brains'].get(brain_id) or {}).get('host')
            if host is not None:
                for phrase in _DEVICE_WORDS:
                    deictic[tuple(phrase.split())] = host
        spans = _spans(text)
        words = [word for word, _, _ in spans]
        stems = [stem(word) for word in words]
        fixed = list(words)
        if typos:
            for i, word in enumerate(words):
                candidates = state['typos'].lookup(word)
                if len(candidates) == 1:
                    fixed[i] = next(iter(candidates))
        mentions, index = [], 0
        while index < len(words):
            for size in range(min(MAX_ALIAS_TOKENS, len(words) - index), 0, -1):
                key = tuple(words[index:index + size])
                if key in deictic:
                    mentions.append(dict(entity_ids=[deictic[key]], start=index, end=index + size,
                                         surface=' '.join(key), status='confirmed', deictic=True,
                                         span=(spans[index][1], spans[index + size - 1][2])))
                    index += size
                    break
                found, fuzzy = table.get(key), False
                if not found:
                    found = state['stems'].get(tuple(stems[index:index + size]))
                if not found and typos and fixed[index:index + size] != words[index:index + size]:
                    found, fuzzy = table.get(tuple(fixed[index:index + size])), True
                if found:
                    confirmed = all(status == 'confirmed' for status in found.values())
                    before = words[max(0, index - 3):index]
                    if before and before[-1] in _LEADING:
                        before = before[:-1]
                    depicted = len(before) >= 2 and before[-1] in _OF and before[-2] in _REPRESENTATIONS
                    mentions.append(dict(entity_ids=sorted(found), start=index, end=index + size,
                                         surface=' '.join(key),
                                         status='depicted' if depicted else 'ambiguous' if len(found) > 1 else
                                         'fuzzy' if fuzzy else 'confirmed' if confirmed else 'proposed',
                                         span=(spans[index][1], spans[index + size - 1][2])))
                    index += size
                    break
            else:
                index += 1
        return mentions

    def mask(self, text, kinds=frozenset({'person'})):
        """Text with mentions of the given entity kinds removed.

        Proper names carry identity, which the entity gate already handles;
        removed from a similarity query they stop outweighing the topic.
        """
        state = self._table()
        cut = [m['span'] for m in self.resolve(text)
               if m['status'] != 'depicted' and all(state['kinds'].get(e) in kinds for e in m['entity_ids'])]
        for start, end in sorted(cut, reverse=True):
            text = text[:start] + text[end:]
        return re.sub(r'\s{2,}', ' ', text).strip()


def entity_sets(mentions):
    """(confirmed unambiguous ids, every id referred to) for a list of mentions.

    Depicted mentions refer to a representation, so they count for neither set.
    """
    confirmed = {m['entity_ids'][0] for m in mentions if m['status'] == 'confirmed'}
    mentioned = {entity_id for m in mentions if m['status'] != 'depicted' for entity_id in m['entity_ids']}
    return confirmed, mentioned
