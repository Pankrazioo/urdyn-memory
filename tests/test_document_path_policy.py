"""p2-hybrid-path-v1: passages carry their Source path words; one file cannot fill the context."""
from urdyn import Urdyn, BrainRouter, BrainBinding
from urdyn.system import Motherboard, SecurityAdapter
from urdyn.system.document_candidates import collect_candidates, path_terms


def setup(tmp_path):
    b = Urdyn.create(tmp_path/'brain', 'general')
    (b.path/'fonti'/'rag-locale').mkdir(parents=True)
    (b.path/'fonti'/'safepark').mkdir(parents=True)
    # The answer never names its project: the folder does.
    (b.path/'fonti'/'rag-locale'/'VALIDAZIONE.md').write_text('Validazione: 41 test superati su 41, ricerca ibrida BM25 e vettori.\n')
    long = '\n\n'.join(f'Sezione {i}: test di validazione della ricerca nel registro decisioni.' for i in range(40))
    (b.path/'fonti'/'safepark'/'DECISION_REGISTER.md').write_text(long)
    b.seed(['fonti/rag-locale/VALIDAZIONE.md', 'fonti/safepark/DECISION_REGISTER.md'])
    s = Motherboard(BrainRouter({'a': BrainBinding(b.urdyn_id, b.path)}),
                    SecurityAdapter(lambda p, br, op: p == 'reader' and br == 'a' and op == 'read'), tmp_path/'reviews')
    return b, s


def test_path_terms_keep_project_and_file_words():
    assert path_terms('fonti/rag-locale/VALIDAZIONE.md') == {'rag', 'locale', 'validazione'}
    assert path_terms('fonti/safepark/docs/PROJECT_STATE.md') == {'safepark', 'project', 'state'}


def test_project_named_only_by_its_folder_is_found_and_one_file_cannot_fill_the_context(tmp_path):
    b, s = setup(tmp_path)
    task = 'validazione test ricerca rag locale'
    result = s.document_context_v2('reader', 'a', task, budget=4000, policy_id='p2-hybrid-path-v1')
    paths = [item['source_path'] for item in result['context']['items']]
    assert 'fonti/rag-locale/VALIDAZIONE.md' in paths
    assert paths.count('fonti/safepark/DECISION_REGISTER.md') <= 2


def test_headers_are_opt_in(tmp_path):
    b, _ = setup(tmp_path)
    task = 'validazione test ricerca rag locale'
    plain = collect_candidates(b, task)
    headed = collect_candidates(b, task, headers=True)
    score = lambda pool: {p.source_path: dict(p.scores)['lexical'] for p in pool.passages
                          if p.source_path.endswith('VALIDAZIONE.md')}
    assert score(headed)['fonti/rag-locale/VALIDAZIONE.md'] > score(plain).get('fonti/rag-locale/VALIDAZIONE.md', 0)


def test_heading_only_passages_state_nothing():
    from urdyn.system.passage_policy import heading_only
    assert heading_only('## 4. Costo sul Pentium')
    assert heading_only('# Titolo\n\n## Sottotitolo\n')
    assert not heading_only('## Esito\nBLT recupera 72 su 213 a b=8.')
    assert not heading_only('Testo senza titolo.')
    assert not heading_only('')


def test_v2_fills_leftover_budget_from_one_document(tmp_path):
    # One report holds every answer: the per-document cap must not leave the
    # context half empty (v1 stops at two passages).
    b = Urdyn.create(tmp_path/'brain', 'general')
    (b.path/'fonti'/'lab').mkdir(parents=True)
    filler = ' '.join(f'Il mondo {j} ha catene in avanti e indietro misurate.' for j in range(14))
    sections = '\n\n'.join(f'## Variante {i}\nLa variante {i} della ricerca recupera {10 * i} esempi su 213 nel report B1BL. {filler}'
                           for i in range(12))
    (b.path/'fonti'/'lab'/'B1BL_REPORT.md').write_text(sections)
    b.seed(['fonti/lab/B1BL_REPORT.md'])
    s = Motherboard(BrainRouter({'a': BrainBinding(b.urdyn_id, b.path)}),
                    SecurityAdapter(lambda p, br, op: p == 'reader' and br == 'a' and op == 'read'), tmp_path/'reviews')
    task = 'quanto recupera ogni variante della ricerca nel report B1BL'
    v1 = s.document_context_v2('reader', 'a', task, budget=9000, policy_id='p2-hybrid-path-v1')['context']['items']
    v2 = s.document_context_v2('reader', 'a', task, budget=9000, policy_id='p2-hybrid-path-v2')['context']['items']
    assert len(v1) <= 2
    assert len(v2) > 2
    assert not any(it['text'].lstrip().startswith('#') and '\n' not in it['text'].strip() for it in v2)


def _report(tmp_path, sections=12):
    b = Urdyn.create(tmp_path/'brain', 'general')
    (b.path/'fonti'/'lab').mkdir(parents=True)
    filler = ' '.join(f'Il mondo {j} ha catene in avanti e indietro misurate.' for j in range(14))
    text = '\n\n'.join(f'## Variante {i}\nLa variante {i} recupera {10 * i} esempi su 213. {filler}' for i in range(sections))
    (b.path/'fonti'/'lab'/'B1BL_REPORT.md').write_text(text)
    b.seed(['fonti/lab/B1BL_REPORT.md'])
    s = Motherboard(BrainRouter({'a': BrainBinding(b.urdyn_id, b.path)}),
                    SecurityAdapter(lambda p, br, op: p == 'reader' and br == 'a' and op == 'read'), tmp_path/'reviews')
    return b, s, text


def test_document_read_pages_the_current_file_around_a_delivered_passage(tmp_path):
    b, s, text = _report(tmp_path)
    items = s.document_context_v2('reader', 'a', 'quanto recupera la variante 5', budget=4000,
                                  policy_id='p2-hybrid-path-v2')['context']['items']
    passage = items[0]['reference']['chunk_id']
    around = s.document_read('reader', 'a', passage)
    assert around['current'] and around['source_path'] == 'fonti/lab/B1BL_REPORT.md'
    assert items[0]['text'] in around['text'] and around['text'] == text[around['start']:around['end']]
    after = s.document_read('reader', 'a', passage, direction='next')
    assert after['start'] == items[0]['reference']['end'] and after['text'] == text[after['start']:after['end']]
    before = s.document_read('reader', 'a', passage, direction='previous')
    assert before['end'] <= items[0]['reference']['start'] + 3000 and before['text'] == text[before['start']:before['end']]


def test_document_read_refuses_outdated_foreign_and_malformed_passages(tmp_path):
    import pytest
    from urdyn._documents import DocumentError
    from urdyn.system import AccessDenied
    b, s, text = _report(tmp_path, sections=3)
    passage = s.document_context_v2('reader', 'a', 'quanto recupera la variante 1', budget=4000,
                                    policy_id='p2-hybrid-path-v2')['context']['items'][0]['reference']['chunk_id']
    with pytest.raises(AccessDenied):
        s.document_read('stranger', 'a', passage)
    for bad in ('nope', passage.split('#')[0] + '#999999', 'f' * 32 + '#0'):
        with pytest.raises(DocumentError):
            s.document_read('reader', 'a', bad)
    (b.path/'fonti'/'lab'/'B1BL_REPORT.md').write_text(text + '\n\nNuova sezione.')
    b.seed(['fonti/lab/B1BL_REPORT.md'])
    with pytest.raises(DocumentError) as outdated:
        s.document_read('reader', 'a', passage)
    assert outdated.value.code == 'not_current'


def test_document_read_tool_only_with_the_motherboard_profile(tmp_path):
    from dataclasses import replace
    from urdyn.system.bridge import Broker, Grant
    brain = Urdyn.create(tmp_path/'Brain', 'general')
    grant = Grant(brain.path, brain.urdyn_id, tmp_path/'reviews', 'session-A', 'host-owner', 'project:home', 'Home',
                  frozenset({'read', 'search', 'context'}), retrieval_profile='integrated_value', context_budget=4000)
    plain = Broker(grant, tmp_path/'p.sock')
    try:
        assert 'document_read' not in {t['name'] for t in plain.tools()}
    finally:
        plain.close()


def test_results_page_gives_one_whole_passage_and_pointers_document_read_opens(tmp_path):
    b, s, text = _report(tmp_path)
    result = s.document_context_v2('reader', 'a', 'quanto recupera la variante 5 nel report', budget=4000,
                                   policy_id='p4-results-v1')
    page = result['context']
    assert result['status'] == 'selected' and result['used'] <= 4000
    assert len(page['items']) == 1 and page['more'] and 'document_read' in page['usage']
    shown = [page['items'][0]['reference']['chunk_id']] + [m['chunk_id'] for m in page['more']]
    assert len(set(shown)) == len(shown) and len(page['more']) + 1 <= 2  # one file: at most 2 results
    for m in page['more']:
        assert len(m['excerpt']) <= 202 and m['excerpt'].rstrip(' …') in ' '.join(text.split())
        opened = s.document_read('reader', 'a', m['chunk_id'])
        assert opened['text'] == text[opened['start']:opened['end']]


def test_results_page_v2_gives_two_whole_passages_from_two_files(tmp_path):
    b, s, text = _report(tmp_path)
    second = '\n\n'.join(f'## Prova {i}\nLa variante {i} della prova recupera {7 * i} esempi nel secondo report.'
                         for i in range(8))
    (b.path/'fonti'/'lab'/'B2_REPORT.md').write_text(second)
    b.seed(['fonti/lab/B2_REPORT.md'])
    v1 = s.document_context_v2('reader', 'a', 'quanto recupera la variante 5', budget=6000, policy_id='p4-results-v1')
    v2 = s.document_context_v2('reader', 'a', 'quanto recupera la variante 5', budget=6000, policy_id='p4-results-v2')
    assert len(v1['context']['items']) == 1
    whole = v2['context']['items']
    assert len(whole) == 2 and len({i['source_path'] for i in whole}) == 2  # whole passages come from distinct files
    assert v2['used'] <= 6000 and 'document_read' in v2['context']['usage']
