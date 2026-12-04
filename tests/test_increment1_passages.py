"""Carry observed chunk scores and provenance through the public compiler."""
import hashlib
import pytest
from urdyn import Urdyn
from urdyn._chunk import chunk_evidence, chunk_semantic_id


@pytest.mark.parametrize('budget', [1, 12000])
@pytest.mark.parametrize('updated', [False, True])
@pytest.mark.parametrize('tie', [False, True])
def test_semantic_passage_reaches_context_or_has_explicit_budget_omission(tmp_path, monkeypatch, budget, updated, tie):
    cx = Urdyn.create(tmp_path, 'general')
    (tmp_path/'long.md').write_text('# Introduction\n\n' + '\n\n'.join(('Unrelated paragraph number '+str(i)+'. ')*14 for i in range(12)))
    seeded = cx.seed(['long.md'])[0]
    old_id = seeded.evidence.evidence_id
    if updated:
        with (tmp_path/'long.md').open('a') as f:
            f.write('\n\nCurrent observation suffix.')
        seeded = cx.seed(['long.md'])[0]
    chunks = chunk_evidence(seeded.evidence)
    target = chunks[len(chunks)//2]
    scores = {chunk_semantic_id(seeded.evidence.evidence_id,c.chunk_index): (.91 if c==target or (tie and c.chunk_index==target.chunk_index+1) else .1) for c in chunks}
    if updated:
        scores[chunk_semantic_id(old_id, 0)] = .99
    monkeypatch.setattr(Urdyn, '_context_evidence_semantic_admitted', lambda *a, **kw: (frozenset({seeded.evidence.evidence_id}), scores))
    before = hashlib.sha256(cx._db_path.read_bytes()).hexdigest()
    result = cx.context('explain persistent catalog staleness', budget=budget)
    items = [i for s in result.sections for i in s.items if i.kind=='evidence']
    if budget>1:
        assert any(i.content==target.text for i in items)
        item = next(i for i in items if i.content==target.text)
        assert item.chunk_id==chunk_semantic_id(seeded.evidence.evidence_id,target.chunk_index)
        assert (item.start,item.end)==(target.start,target.end)
        assert item.semantic_score==.91
    assert all(t.evidence_id==seeded.evidence.evidence_id for t in result.project_evidence)
    assert all(t.semantic_score==scores[t.chunk_id] for t in result.project_evidence)
    assert any(t.semantic_score==.1 for t in result.project_evidence)
    if tie and budget>1:
        assert any(i.content==chunks[target.chunk_index+1].text for i in items)
    trace = next(t for t in result.project_evidence if t.chunk_index==target.chunk_index)
    assert trace.evidence_id==seeded.evidence.evidence_id
    assert trace.source_id==seeded.source.source_id
    assert trace.semantic_score==.91
    assert trace.reason==('selected' if budget>1 else 'budget')
    assert hashlib.sha256(cx._db_path.read_bytes()).hexdigest()==before
