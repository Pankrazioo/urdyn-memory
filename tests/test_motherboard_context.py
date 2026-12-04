"""Motherboard profile and the opt-in integrated_context entity gate."""
import pytest

from test_neural_information import lab
from urdyn.system.motherboard_profile import MotherboardProfile, ProfileDenied, entity_sets
from urdyn.system.operational import OperationalBinding, OperationalMemory, encoded


def profile_at(tmp_path, entities):
    profile = MotherboardProfile.create(tmp_path/'mb'/'profile.sqlite', owner='owner', subject_kind='person',
                                        subject_name='Ada')
    ids = profile.introduce('owner', entities)
    return profile, dict(zip((e['name'] for e in entities), ids))


WORLD = [
    dict(name='pentium', kind='device', aliases=['pc fisso', 'desktop pc', 'computer fisso']),
    dict(name='laptop', kind='device', aliases=['portatile', 'thinkpad']),
    dict(name='urdyn', kind='project', aliases=['urdyn memory']),
]


def test_profile_is_owner_declared_and_outside_brains(tmp_path):
    profile, ids = profile_at(tmp_path, WORLD)
    with pytest.raises(ProfileDenied):
        profile.introduce('agent', [dict(name='intruder')])
    with pytest.raises(FileExistsError):
        MotherboardProfile.create(profile.path, owner='owner')
    names = {e['name']: e for e in profile.entities()}
    assert names['pentium']['status'] == 'confirmed' and names['pentium']['source'] == 'introduction'
    assert {a['alias'] for a in names['pentium']['aliases']} == {'pentium', 'pc fisso', 'desktop pc', 'computer fisso'}
    assert 'Ada' in names and names['Ada']['kind'] == 'person'
    reader = MotherboardProfile(profile.path, read_only=True)
    with pytest.raises(ValueError):
        reader.propose('agent', dict(name='x'), source_ref=dict(brain_id='b', memory_id='m', digest='d'))


def test_longest_alias_wins_and_accents_fold(tmp_path):
    profile, ids = profile_at(tmp_path, WORLD + [dict(name='urdyn memory layer', kind='system')])
    mentions = profile.resolve('Sul PC fisso gira Urdyn Memory Layer, non sul portatile.')
    assert [(m['surface'], m['status']) for m in mentions] == [
        ('pc fisso', 'confirmed'), ('urdyn memory layer', 'confirmed'), ('portatile', 'confirmed')]
    assert mentions[0]['entity_ids'] == [ids['pentium']]
    assert profile.resolve('Più veloce del COMPUTER FISSO')[0]['entity_ids'] == [ids['pentium']]


def test_representation_of_entity_is_not_the_entity(tmp_path):
    profile, ids = profile_at(tmp_path, WORLD)
    mentions = profile.resolve('Ho stampato una foto del pentium e un modellino del portatile.')
    assert [m['status'] for m in mentions] == ['depicted', 'depicted']
    assert entity_sets(mentions) == (set(), set())
    assert profile.resolve('the photo shows the pentium')[0]['status'] == 'confirmed'


def test_proposals_ambiguity_review_and_rejection(tmp_path):
    profile, ids = profile_at(tmp_path, WORLD)
    ref = dict(brain_id='b' * 32, memory_id='c' * 32, digest='d' * 64)
    proposed = profile.propose('agent', dict(name='raspberry', kind='device', aliases=['pc fisso']), source_ref=ref)
    mention = profile.resolve('il pc fisso')[0]
    assert mention['status'] == 'ambiguous' and set(mention['entity_ids']) == {ids['pentium'], proposed}
    assert profile.resolve('raspberry')[0]['status'] == 'proposed'
    with pytest.raises(ProfileDenied):
        profile.review('agent', proposed, approve=True)
    profile.review('owner', proposed, approve=False)
    assert profile.resolve('raspberry') == []
    assert profile.resolve('il pc fisso')[0]['entity_ids'] == [ids['pentium']]
    assert [e for e in profile.entities() if e['entity_id'] == proposed][0]['source_ref'] == ref


def assets(lab, profile):
    brain, board = lab
    board.profile = profile
    api = OperationalMemory(board, {'one': OperationalBinding('owner', 'project:home', kind='project', readers=('reader',))})
    return brain, board, api


def put(assets, key, value, role='decision', *, entities=(), relations=()):
    brain, _, api = assets
    evidence = brain.add_evidence('Synthetic source ' + key, kind='user_statement')
    return api.put('owner', 'one', 'owner', key=key, category='decision' if role == 'decision' else 'activity',
                   value=value, origin='declared', evidence_ids=[evidence.evidence_id], authorized=True,
                   organization=dict(project='Home', role=role, entities=list(entities), relations=list(relations)))['memory_id']


def context(assets, task, mode='integrated_context', scores=None):
    _, board, api = assets
    return board.project_context('reader', 'one', 'owner', 'project:home', 'Home', api, task=task, mode=mode,
                                 context_format='full', budget=8000)


@pytest.fixture
def no_semantic(monkeypatch, lab):
    _, board = lab
    scores = {}
    monkeypatch.setattr(type(board.semantic_engine), 'project_candidates',
                        lambda *a, **k: (dict(scores), dict(state='ready', index_coverage_complete=True)))
    return scores


def test_shared_words_count_only_for_the_same_entity(tmp_path, lab, no_semantic):
    profile, _ = profile_at(tmp_path, WORLD)
    data = assets(lab, profile)
    pentium = put(data, 'disk', 'The pentium boot disk is the 512 GB SSD.')
    laptop = put(data, 'laptop-disk', 'The laptop boot disk is a 1 TB NVMe.')
    generic = put(data, 'note', 'Boot disk images are archived every month.')
    no_semantic.update({laptop: .9, generic: .7})  # similar candidates, as MiniLM would return
    packet = context(data, 'Which boot disk does the desktop pc use?')
    delivered = {item['memory_id']: item['relevance']['context'] for item in packet['items']}
    assert delivered == {pentium: 'same_entity', generic: 'uncertain'}
    gate = packet['navigation_retrieval']['context']
    assert gate['excluded_different_entity'] == [laptop]
    assert gate['request_entities'] == ['desktop pc']
    assert packet['sufficiency'] == 'not_verified' and packet['used'] == len(encoded(packet))


def test_entity_channel_seeds_a_paraphrase_without_shared_words(tmp_path, lab, no_semantic):
    profile, _ = profile_at(tmp_path, WORLD)
    data = assets(lab, profile)
    target = put(data, 'ram', 'Pentium: 8 GB DDR3, upgrade planned.')
    put(data, 'other', 'The thinkpad has 16 GB.')
    packet = context(data, 'Quanta memoria ha il computer fisso?')
    assert [item['memory_id'] for item in packet['items']] == [target]


def test_without_profile_the_mode_matches_integrated_value(tmp_path, lab, no_semantic):
    data = assets(lab, None)
    put(data, 'disk', 'The pentium boot disk is the 512 GB SSD.')
    put(data, 'laptop-disk', 'The laptop boot disk is a 1 TB NVMe.')
    task = 'Which boot disk does the pentium use?'
    value, ctx = context(data, task, mode='integrated_value'), context(data, task)
    assert [i['memory_id'] for i in ctx['items']] == [i['memory_id'] for i in value['items']]
    assert 'context' not in ctx['navigation_retrieval']
    # Only the mode label differs, in the packet and in the navigation profile (2 x 2 chars).
    assert ctx['items'] == value['items'] and ctx['used'] == value['used'] + 4


def test_unknown_declared_entity_or_proposal_never_excludes(tmp_path, lab, no_semantic):
    profile, _ = profile_at(tmp_path, WORLD)
    profile.propose('agent', dict(name='nas', kind='device'), source_ref=dict(brain_id='b', memory_id='m', digest='d'))
    data = assets(lab, profile)
    declared = put(data, 'backup', 'The laptop boot disk backup goes to the cellar box.', entities=['cellar box'])
    other = put(data, 'other', 'The laptop boot disk is a 1 TB NVMe.')
    no_semantic.update({declared: .8, other: .7})
    packet = context(data, 'Where is the pentium boot disk backup?')
    outcomes = {item['memory_id']: item['relevance']['context'] for item in packet['items']}
    # The declared "cellar box" is unknown to the profile: never an exclusion.
    assert outcomes == {declared: 'uncertain'}
    assert packet['navigation_retrieval']['context']['excluded_different_entity'] == [other]
    # A request entity that is only proposed cannot exclude anything.
    proposed = context(data, 'Where is the nas backup?')
    assert {i['relevance']['context'] for i in proposed['items']} == {'uncertain'}
    assert proposed['navigation_retrieval']['context']['excluded_different_entity'] == []


def test_motivations_need_a_reason_request_and_are_listed_otherwise(tmp_path, lab, no_semantic):
    profile, _ = profile_at(tmp_path, WORLD)
    data = assets(lab, profile)
    reason = put(data, 'why', 'Fan noise at night was unbearable.', 'rationale')
    choice = put(data, 'cooler', 'The pentium uses the passive cooler.',
                 relations=[dict(kind='motivated_by', target=reason, certainty='declared')])
    plain = context(data, 'Which cooler does the pentium use?')
    assert [i['memory_id'] for i in plain['items']] == [choice]
    assert plain['navigation_retrieval']['context']['withheld_motivations'] == [reason]
    for task in ('Which cooler does the pentium use and why?', 'Perché il pc fisso usa quel dissipatore?'):
        asked = context(data, task)
        assert {i['memory_id'] for i in asked['items']} == {choice, reason}
        assert asked['navigation_retrieval']['context']['withheld_motivations'] == []


def test_mcp_writer_declares_entities_and_profile_reaches_the_broker(tmp_path, monkeypatch):
    import json
    from urdyn import Urdyn
    from urdyn.system.bridge import Broker, Grant
    from urdyn.system.adapters import SemanticEngine
    profile, _ = profile_at(tmp_path, WORLD)
    brain = Urdyn.create(tmp_path/'Brain', 'general')
    grant = Grant(brain.path, brain.urdyn_id, tmp_path/'reviews', 'session-A', 'host-owner', 'project:home', 'Home',
                  frozenset({'read', 'search', 'context', 'write'}), retrieval_profile='integrated_context',
                  profile_path=profile.path)
    monkeypatch.setattr(SemanticEngine, 'project_candidates',
                        lambda *a, **k: ({}, dict(state='ready', index_coverage_complete=True)))
    b = Broker(grant, tmp_path/'s.sock')

    def call(name, args):
        result, _ = b.rpc(dict(jsonrpc='2.0', id=2, method='tools/call', params=dict(name=name, arguments=args)), True)
        return result['result']
    try:
        assert b.board.profile.read_only
        written = call('memory_write', dict(key='psu', value='Replaced the power supply last week.', role='result',
                                            source='Synthetic agent statement', entities=['pentium', 'pentium']))
        assert not written['isError']
        memory_id = json.loads(written['content'][0]['text'])['memory_id']
        record = json.loads(brain.get_memory(memory_id).content)
        assert record['organization']['entities'] == ['pentium']
        for bad in (['x' * 129], ['ok'] * 17, 'pentium', [3]):
            assert call('memory_write', dict(key='bad', value='v', role='result', source='s', entities=bad))['isError']
            assert call('memory_write', dict(key='bad', value='v', role='result', source='s', cues=bad))['isError']
        # Write-time cues: how people and AIs will ask for it, stored in organization.cues.
        cued = call('memory_write', dict(key='fan', value='Cleaned the CPU fan.', role='result', source='s',
                                         cues=['perché fa rumore il PC?', ' fan noise ', 'fan noise']))
        cued_record = json.loads(brain.get_memory(json.loads(cued['content'][0]['text'])['memory_id']).content)
        assert cued_record['organization']['cues'] == ['perché fa rumore il PC?', 'fan noise']
        schema = next(t for t in b.tools() if t['name'] == 'memory_write')['inputSchema']
        assert schema['properties']['cues']['maxItems'] == 16
        packet = json.loads(call('memory_search', dict(text='Cosa abbiamo cambiato sul computer fisso?'))['content'][0]['text'])
        assert [i['memory_id'] for i in packet['items']] == [memory_id]
        assert packet['items'][0]['relevance']['context'] == 'same_entity'
    finally:
        b.close()


def test_cli_onboarding_dialogue_and_review(tmp_path, capsys):
    import json
    from urdyn._cli import main
    path = str(tmp_path/'mb.sqlite')

    def run(*argv):
        code = main(['motherboard', '--profile', path, *argv])
        out, err = capsys.readouterr()
        return code, json.loads(out) if out else json.loads(err)
    assert run('init', '--owner', 'me', '--kind', 'person', '--name', 'Ada')[0] == 0
    intro = tmp_path/'intro.json'
    intro.write_text(json.dumps({'entities': WORLD}))
    code, created = run('introduce', '--as', 'me', str(intro))
    assert code == 0 and len(created['entity_ids']) == 3
    assert run('introduce', '--as', 'agent', str(intro))[0] == 2
    code, added = run('add', '--as', 'me', 'garage', '--kind', 'place', '--alias', 'box auto')
    pentium = [e for e in run('list')[1] if e['name'] == 'pentium'][0]['entity_id']
    assert run('alias', '--as', 'me', pentium, 'macchina principale')[0] == 0
    code, mentions = run('resolve', 'Ho portato la macchina principale in garage')
    assert [m['names'] for m in mentions] == [['pentium'], ['garage']]
    assert {e['source'] for e in run('list', '--status', 'confirmed')[1]} == {'introduction', 'dialogue'}


# --- v2: hierarchy, specificity, deictic references, role intent, overview ---

def test_part_of_relates_instead_of_excluding(tmp_path, lab, no_semantic):
    profile, ids = profile_at(tmp_path, WORLD + [dict(name='mobile app', kind='project', aliases=['app mobile'],
                                                       part_of=['urdyn'])])
    assert profile.related({ids['urdyn']}) == {ids['mobile app']}
    data = assets(lab, profile)
    app = put(data, 'engine', 'The mobile app runs the engine through Chaquopy on Android.')
    laptop = put(data, 'laptop', 'The laptop runs Android Studio builds.')
    no_semantic.update({app: .8, laptop: .7})
    packet = context(data, 'How does urdyn run on Android?')
    assert {i['memory_id']: i['relevance']['context'] for i in packet['items']} == {app: 'related_entity'}
    assert packet['navigation_retrieval']['context']['excluded_different_entity'] == [laptop]
    with pytest.raises(ValueError):
        profile.link('owner', ids['urdyn'], 'mobile app')  # cycle


def test_an_entity_most_records_mention_does_not_seed(tmp_path, lab, no_semantic):
    profile, _ = profile_at(tmp_path, WORLD)
    data = assets(lab, profile)
    records = [put(data, f'p{i}', f'Pentium note {i}: routine check.') for i in range(5)]
    packet = context(data, 'Quanta memoria ha il computer fisso?')
    assert packet['items'] == []
    assert packet['navigation_retrieval']['context']['broad_entities'] == ['pentium']
    no_semantic.update({records[2]: .8})
    assert [i['memory_id'] for i in context(data, 'Quanta memoria ha il computer fisso?')['items']] == [records[2]]


def test_user_and_this_machine_resolve_to_subject_and_host(tmp_path, lab, no_semantic):
    profile, _ = profile_at(tmp_path, WORLD)
    brain, board = lab
    profile.register_brain('owner', brain.urdyn_id, 'home', host='pentium')
    assert profile.brain(brain.urdyn_id) == dict(label='home', host=profile.subject() and
                                                 [e['entity_id'] for e in profile.entities() if e['name'] == 'pentium'][0])
    data = assets(lab, profile)
    who = put(data, 'who', 'Ada restores old radios on weekends.', 'component')
    disk = put(data, 'disk', 'Pentium disk: 512 GB SSD, 70% used.', 'component')
    put(data, 'other', 'The laptop battery lasts four hours.', 'component')
    user = context(data, "Chi è l'utente e cosa fa?")
    assert [i['memory_id'] for i in user['items']] == [who]
    assert user['navigation_retrieval']['context']['deictic'] == ['utente']
    machine = context(data, 'How full is the disk on this machine?')
    assert [i['memory_id'] for i in machine['items']] == [disk]
    # Without a registered host, "this machine" means nothing to the profile.
    assert profile.resolve('this machine') == []


def test_role_intent_selects_typed_records(tmp_path, lab, no_semantic):
    profile, _ = profile_at(tmp_path, WORLD)
    data = assets(lab, profile)
    task = put(data, 'ups', 'Order a new UPS battery.', 'task')
    decision = put(data, 'backup', 'Backups run every Sunday.', 'decision')
    put(data, 'note', 'The cellar is cold in winter.', 'component')
    pending = context(data, 'Cosa resta da fare?')
    assert [i['memory_id'] for i in pending['items']] == [task]
    assert pending['navigation_retrieval']['context']['request_roles'] == ['task']
    assert [i['memory_id'] for i in context(data, 'What was decided?')['items']] == [decision]
    # Without a profile the mode adds no role channel.
    assert context(assets(lab, None), 'Cosa resta da fare?')['items'] == []


def test_profile_upgrade_duplicates_and_name_masking(tmp_path):
    import sqlite3
    profile, ids = profile_at(tmp_path, WORLD)
    with pytest.raises(ValueError):
        profile.introduce('owner', [dict(name='Pentium', kind='device')])
    with pytest.raises(ValueError):
        MotherboardProfile.create(tmp_path/'dup.sqlite', owner='o', subject_name='Ada').introduce(
            'o', [dict(name='Ada', kind='person')])
    assert profile.mask('What did Ada decide about the pentium?') == 'What did decide about the pentium?'
    with sqlite3.connect(profile.path) as db:
        db.execute('DROP TABLE links')
        db.execute('DROP TABLE brains')
        db.execute("UPDATE meta SET value='urdyn-motherboard-profile-v1' WHERE key='schema'")
    old = MotherboardProfile(profile.path, read_only=True)
    assert old.related({ids['urdyn']}) == set() and old.resolve('pentium')[0]['status'] == 'confirmed'
    upgraded = MotherboardProfile(profile.path)
    upgraded.link('owner', ids['laptop'], 'pentium')
    assert upgraded.related({ids['pentium']}) == {ids['laptop']}


def test_overview_tool_maps_the_brain_for_a_new_session(tmp_path, monkeypatch):
    import json
    from dataclasses import replace
    from urdyn import Urdyn
    from urdyn.system.bridge import Broker, Grant
    from urdyn.system.adapters import SemanticEngine
    profile, _ = profile_at(tmp_path, WORLD)
    brain = Urdyn.create(tmp_path/'Brain', 'general')
    profile.register_brain('owner', brain.urdyn_id, 'home lab', host='pentium')
    grant = Grant(brain.path, brain.urdyn_id, tmp_path/'reviews', 'session-A', 'host-owner', 'project:home', 'Home',
                  frozenset({'read', 'search', 'context', 'write'}), retrieval_profile='integrated_context',
                  profile_path=profile.path, context_budget=4000)
    monkeypatch.setattr(SemanticEngine, 'project_candidates',
                        lambda *a, **k: ({}, dict(state='ready', index_coverage_complete=True)))
    plain = Broker(replace(grant, retrieval_profile='integrated_value', profile_path=None), tmp_path/'p.sock')
    try:
        assert 'memory_overview' not in {t['name'] for t in plain.tools()}
    finally:
        plain.close()
    b = Broker(grant, tmp_path/'s.sock')
    assert {'memory_overview', 'document_read'} <= {t['name'] for t in b.tools()}

    def call(name, args):
        result, _ = b.rpc(dict(jsonrpc='2.0', id=2, method='tools/call', params=dict(name=name, arguments=args)), True)
        assert not result['result']['isError'], result
        return json.loads(result['result']['content'][0]['text'])
    try:
        for key, value, role, entities in (
                ('psu', 'Replaced the pentium power supply.', 'result', ['pentium']),
                ('fan', 'Clean the pentium fan before summer.', 'task', ['pentium']),
                ('sync', 'Urdyn memory sync stays local.', 'decision', ['urdyn'])):
            call('memory_write', dict(key=key, value=value, role=role, source='Synthetic agent statement',
                                      entities=entities))
        overview = call('memory_overview', {})
        assert overview['subject'] == dict(name='Ada', kind='person')
        assert overview['brain'] == dict(label='home lab', host='pentium')
        assert overview['memories'] == 3 and overview['roles'] == dict(decision=1, result=1, task=1)
        assert [(a['name'], a['memories']) for a in overview['areas']] == [('pentium', 2), ('urdyn', 1)]
        assert [t['key'] for t in overview['open_tasks']] == ['fan']
        assert [d['key'] for d in overview['recent_decisions']] == ['sync']
        assert overview['used'] == len(encoded(overview)) <= 4000 and not overview['factual_admission']
    finally:
        b.close()


# --- v3: lexical adapter, owner links, aboutness, subject, gated complements ---

def test_lexicon_function_words_stems_and_typos():
    from urdyn._lexicon import FUNCTION_WORDS, DeletionIndex, content_words, stem
    assert {'che', 'del', 'usa', 'the', 'de', 'und', 'les'} <= FUNCTION_WORDS
    assert content_words(['che', 'database', 'usa', 'il', 'gestionale']) == {'database', 'gestionale'}
    assert stem('ristoranti') == stem('ristorante') and stem('pentiums') == 'pentium' and stem('pc') == 'pc'
    index = DeletionIndex({'pentium', 'osteria', 'pc'})
    assert index.lookup('pentuim') == {'pentium'} and index.lookup('osteira') == {'osteria'}
    assert index.lookup('pentium') == set() and index.lookup('pd') == set()


def test_inflections_and_typos_resolve_but_typos_never_exclude(tmp_path):
    profile, ids = profile_at(tmp_path, WORLD)
    assert [m['entity_ids'] for m in profile.resolve('i due laptops')] == [[ids['laptop']]]
    assert profile.resolve('il pentuim', typos=False) == []
    [typo] = profile.resolve('il pentuim', typos=True)
    assert typo['status'] == 'fuzzy' and entity_sets([typo]) == (set(), {ids['pentium']})


def test_owner_links_make_entities_related(tmp_path, lab, no_semantic):
    profile, ids = profile_at(tmp_path, WORLD + [dict(name='osteria', kind='organization', aliases=['ristorante'])])
    profile.link('owner', ids['pentium'], 'osteria', 'used_at')
    assert profile.related({ids['osteria']}) == {ids['pentium']}
    with pytest.raises(ValueError):
        profile.link('owner', ids['pentium'], 'osteria', 'loves')
    data = assets(lab, profile)
    cpu = put(data, 'cpu', 'Pentium G3420, two cores.', 'component', entities=['pentium'])
    no_semantic.update({cpu: .7})
    packet = context(data, 'Che processore ha il pc del ristorante?')
    assert {i['memory_id']: i['relevance']['context'] for i in packet['items']} == {cpu: 'related_entity'}


def test_declared_entities_define_aboutness_and_gate_complements(tmp_path, lab, no_semantic):
    profile, ids = profile_at(tmp_path, WORLD)
    data = assets(lab, profile)
    idea = put(data, 'idea', 'Example: the pentium is the desktop pc of the house.', 'decision', entities=['urdyn'])
    impl = put(data, 'impl', 'Urdyn gate implemented.', 'result', entities=['urdyn'],
               relations=[dict(kind='result_of', target=idea, certainty='declared')])
    disk = put(data, 'disk', 'Pentium disk is a 512 GB SSD.', 'component', entities=['pentium'])
    no_semantic.update({idea: .9, disk: .8})
    packet = context(data, 'How big is the pentium disk?')
    outcomes = {i['memory_id']: i['relevance']['context'] for i in packet['items']}
    # The idea only mentions the pentium: uncertain, not same entity; its
    # urdyn complement is about another entity and is listed, not carried.
    assert outcomes[disk] == 'same_entity' and outcomes.get(idea) == 'uncertain' and impl not in outcomes
    assert impl in packet['navigation_retrieval']['context']['excluded_different_entity']


def test_a_request_about_the_subject_excludes_nothing(tmp_path, lab, no_semantic):
    profile, ids = profile_at(tmp_path, WORLD)
    data = assets(lab, profile)
    laptop = put(data, 'laptop', 'The laptop is for travel.', 'component', entities=['laptop'])
    no_semantic.update({laptop: .7})
    packet = context(data, 'What does the user do with the laptop and the pentium?')
    assert packet['navigation_retrieval']['context']['excluded_different_entity'] == []


def test_entity_index_persists_and_follows_profile_revisions(tmp_path):
    from urdyn.system import entity_index
    from urdyn.system.entity_index import EntityIndex
    from urdyn.system.retrieval_navigation import context_outcomes
    profile, ids = profile_at(tmp_path, WORLD)
    mapped = {'a' * 32: (None, dict(value='The pentium disk is full.', organization=dict(entities=['pentium']))),
              'b' * 32: (None, dict(value='The laptop is new.', organization=dict(entities=[])))}
    plain, _ = context_outcomes(profile, 'pentium disk?', mapped)
    index = EntityIndex(tmp_path/'derived', 'c' * 32)
    indexed, details = context_outcomes(profile, 'pentium disk?', mapped, index=index)
    assert indexed == plain and details['entity_index'] == 'persistent'
    entity_index._MEMORY.clear()
    key = profile.snapshot()['key']
    assert set(EntityIndex(tmp_path/'derived', 'c' * 32).lookup(key, list(mapped))) == set(mapped)
    # A profile change is a new key: old entries are not reused.
    profile.add_aliases('owner', ids['laptop'], ['portable'])
    assert profile.snapshot()['key'] != key
    assert EntityIndex(tmp_path/'derived', 'c' * 32).lookup(profile.snapshot()['key'], list(mapped)) == {}
    # An unwritable location only disables persistence.
    assert EntityIndex(None, 'c' * 32).state == 'memory_only'


def test_agent_writes_are_indexed_at_write_time(tmp_path, monkeypatch):
    from urdyn import Urdyn
    from urdyn.system import entity_index
    from urdyn.system.bridge import Broker, Grant
    from urdyn.system.adapters import SemanticEngine
    import json
    profile, _ = profile_at(tmp_path, WORLD)
    brain = Urdyn.create(tmp_path/'Brain', 'general')
    grant = Grant(brain.path, brain.urdyn_id, tmp_path/'reviews', 'session-A', 'host-owner', 'project:home', 'Home',
                  frozenset({'read', 'search', 'context', 'write'}), retrieval_profile='integrated_context',
                  profile_path=profile.path)
    monkeypatch.setattr(SemanticEngine, 'project_candidates',
                        lambda *a, **k: ({}, dict(state='ready', index_coverage_complete=True)))
    b = Broker(grant, tmp_path/'s.sock')
    try:
        result, _ = b.rpc(dict(jsonrpc='2.0', id=2, method='tools/call', params=dict(name='memory_write', arguments=dict(
            key='psu', value='New pentium power supply.', role='result', source='Synthetic agent statement',
            entities=['pentium']))), True)
        memory_id = json.loads(result['result']['content'][0]['text'])['memory_id']
        entity_index._MEMORY.clear()
        stored = entity_index.EntityIndex(tmp_path/'reviews', brain.urdyn_id).lookup(profile.snapshot()['key'], [memory_id])
        assert stored[memory_id][0] == {e['entity_id'] for e in profile.entities() if e['name'] == 'pentium'}
    finally:
        b.close()


def test_search_adds_document_passages_with_their_source(tmp_path, monkeypatch):
    import json
    from urdyn import Urdyn
    from urdyn.system.bridge import Broker, Grant
    from urdyn.system.adapters import SemanticEngine
    from urdyn.system.operational import encoded
    profile, _ = profile_at(tmp_path, WORLD)
    brain = Urdyn.create(tmp_path/'Brain', 'general')
    (tmp_path/'Brain'/'notes.md').write_text('# Pentium\n\nThe pentium backup disk is mounted on /srv/backup every night.\n')
    brain.seed([tmp_path/'Brain'/'notes.md'])
    grant = Grant(brain.path, brain.urdyn_id, tmp_path/'reviews', 'session-A', 'host-owner', 'project:home', 'Home',
                  frozenset({'read', 'search', 'context'}), retrieval_profile='integrated_context',
                  profile_path=profile.path, context_budget=6000)
    monkeypatch.setattr(SemanticEngine, 'project_candidates',
                        lambda *a, **k: ({}, dict(state='ready', index_coverage_complete=True)))
    b = Broker(grant, tmp_path/'s.sock')
    try:
        result, _ = b.rpc(dict(jsonrpc='2.0', id=2, method='tools/call',
                               params=dict(name='memory_search', arguments=dict(text='Where is the pentium backup disk mounted?'))), True)
        packet = json.loads(result['result']['content'][0]['text'])
        assert packet['document_status'] == 'selected', packet['document_status']
        assert '/srv/backup' in json.dumps(packet['documents'])
        assert packet['used'] == len(encoded(packet)) <= 6000
        assert packet['brain_map']['subject'] == dict(name='Ada', kind='person')
        again, _ = b.rpc(dict(jsonrpc='2.0', id=3, method='tools/call',
                              params=dict(name='memory_search', arguments=dict(text='backup disk'))), True)
        assert 'brain_map' not in json.loads(again['result']['content'][0]['text'])
    finally:
        b.close()


def test_equal_scores_rank_by_match_strength_not_record_id(tmp_path, lab, no_semantic):
    profile, _ = profile_at(tmp_path, WORLD)
    data = assets(lab, profile)
    fillers = [put(data, f'n{i}', f'Osteria gestionale: nota di servizio {i}.') for i in range(10)]
    target = put(data, 'stack', 'Il gestionale usa il database PostgreSQL.')
    packet = context(data, "Che database usa il gestionale dell'osteria?")
    delivered = [i['memory_id'] for i in packet['items']]
    assert target in delivered and len(delivered) == 4 and set(delivered) - {target} <= set(fillers)
    # "dell'" is an elided article, not a topic word: all 11 records match.
    assert packet['navigation_retrieval']['seed_candidates'] == 11


def test_cue_channel_needs_a_topic_word_not_a_function_word_or_the_project(tmp_path, lab, no_semantic):
    # Every record carries the project and many cues share "di", "con", "che":
    # a question about Kaggle must not seed the restaurant's records through them.
    profile, _ = profile_at(tmp_path, WORLD)
    data = assets(lab, profile)
    brain, _, api = data

    def cued(key, value, cues):
        evidence = brain.add_evidence('Synthetic source ' + key, kind='user_statement')
        return api.put('owner', 'one', 'owner', key=key, category='decision', value=value, origin='declared',
                       evidence_ids=[evidence.evidence_id], authorized=True,
                       organization=dict(project='Home', role='decision', entities=[], relations=[], cues=cues))['memory_id']
    others = [cued(f'o{i}', f'Il menu {i} cambia ogni settimana.', ['cucina di casa', 'menu con piatti']) for i in range(6)]
    target = cued('kaggle', 'vLLM gira su Kaggle con due GPU T4 e contesto 8192.', ['kaggle', 'inferenza'])
    for task in ('Con che limiti gira vLLM su Kaggle?', 'Con che limiti gira vLLM su Kaggle nel progetto Home?'):
        packet = context(data, task)
        delivered = {i['memory_id'] for i in packet['items']}
        assert target in delivered and not set(others) & delivered, task


def lean(assets, task, budget=8000):
    _, board, api = assets
    return board.project_context('reader', 'one', 'owner', 'project:home', 'Home', api, task=task,
                                 mode='integrated_context', context_format='lean', budget=budget)


def test_lean_packets_fill_the_budget_in_rank_order_and_keep_what_an_agent_needs(tmp_path, lab, no_semantic):
    profile, _ = profile_at(tmp_path, WORLD)
    data = assets(lab, profile)
    weak = [put(data, f'w{i}', f'Gestionale osteria: appunto di servizio numero {i}.') for i in range(9)]
    strong = put(data, 'db', 'Il gestionale osteria usa il database PostgreSQL con backup notturno.')
    no_semantic[strong] = 0.8
    for rank, mid in enumerate(weak):
        no_semantic[mid] = 0.6 - rank / 100
    packet = lean(data, 'Che database usa il gestionale osteria e come fa i backup?')
    items = packet['items']
    assert packet['contract_version'] == 'urdyn-project-context-lean-v1'
    assert items[0]['memory_id'] == strong and items[0]['similarity'] == 0.8
    # More than the four roots of compact packets, each with only agent-facing fields.
    assert len(items) > 4 and {i['memory_id'] for i in items} <= set(weak) | {strong}
    for item in items:
        assert {'memory_id', 'role', 'value'} <= set(item)
        assert not {'record_id', 'evidence_ids', 'canonical_sha256', 'recorded_at', 'relevance'} & set(item)
    assert packet['used'] <= 8000


def test_lean_keeps_every_trust_warning_visible(tmp_path, lab, no_semantic):
    from urdyn.system.consolidation import lean_item
    item = dict(memory_id='m', record_id='r', role='decision', status='open', value='v', epistemic_state='proposed',
                applicability='not_established', support_issues=[dict(reason='expired')], conflicts_with=['x'],
                unresolved_conditions=['rain'], evidence_ids=['e'], relevance=dict(semantic=dict(score=0.512)))
    lean_item(item)
    assert item == dict(memory_id='m', role='decision', status='open', value='v', epistemic_state='proposed',
                        applicability='not_established', support_issues=[dict(reason='expired')],
                        conflicts_with=['x'], unresolved_conditions=['rain'], similarity=0.51)
    plain = dict(memory_id='m', role='fact', value='v', epistemic_state='user_asserted',
                 applicability='conditions_established_not_truth')
    lean_item(plain)
    assert plain == dict(memory_id='m', role='fact', value='v')
