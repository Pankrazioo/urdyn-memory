"""Omission provenance and unknown scores must not claim informational sufficiency."""
import dataclasses
import json
import pytest
from urdyn import Urdyn
from urdyn._chunk import chunk_evidence,chunk_semantic_id
from urdyn._cli import main

@pytest.mark.parametrize('duplicate',[False,True])
@pytest.mark.parametrize('budget',[1,4096])
def test_omission_reasons_and_serialization(tmp_path,duplicate,budget):
    cx=Urdyn.create(tmp_path,'general')
    first='backup archive requires encryption. '*20
    second=first if duplicate else 'backup archive requires offsite replication. '*20
    (tmp_path/'guide.md').write_text(first+'\n\n'+second)
    seeded=cx.seed(['guide.md'])[0]
    ctx=cx.context('backup archive',budget=budget)
    reasons={t.reason for t in ctx.project_evidence}
    assert ('duplicate_text' if duplicate else 'query_token_coverage') in reasons
    assert ('budget' if budget==1 else 'selected') in reasons
    assert ctx.project_evidence_informational_completeness=='not_assessed'
    encoded=json.loads(json.dumps(dataclasses.asdict(ctx)))
    assert encoded['project_evidence_informational_completeness']=='not_assessed'
    for row in encoded['project_evidence']:
        assert row['evidence_id']==seeded.evidence.evidence_id
        assert row['chunk_id']==chunk_semantic_id(row['evidence_id'],row['chunk_index'])
        assert seeded.evidence.content[row['start']:row['end']]
        assert row['semantic_score'] is None
    assert 'informational completeness not assessed' in ctx.render()
    assert 'informational completeness not assessed' in ctx.render_portable()
    assert 'sufficiency=' not in ctx.render()

@pytest.mark.parametrize('observed',[False,True])
def test_zero_score_is_distinct_from_unavailable(tmp_path,monkeypatch,observed):
    cx=Urdyn.create(tmp_path,'general');(tmp_path/'guide.md').write_text('backup archive requires encryption')
    seeded=cx.seed(['guide.md'])[0]
    chunk=chunk_evidence(seeded.evidence)[0]
    scores={chunk_semantic_id(seeded.evidence.evidence_id,chunk.chunk_index):0.0} if observed else {}
    monkeypatch.setattr(Urdyn,'_context_evidence_semantic_admitted',lambda *a,**kw:(frozenset(),scores))
    ctx=cx.context('backup archive');trace=ctx.project_evidence[0]
    assert trace.semantic_score==(0.0 if observed else None)
    item=next(i for s in ctx.sections for i in s.items if i.kind=='evidence')
    assert item.semantic_score==trace.semantic_score


def test_cli_local_and_portable_disclose_unknown_completeness(tmp_path,monkeypatch,capsys):
    cx=Urdyn.create(tmp_path,'general');(tmp_path/'guide.md').write_text('backup archive requires encryption')
    cx.seed(['guide.md']);monkeypatch.chdir(tmp_path)
    assert main(['context','backup archive'])==0
    assert 'informational completeness not assessed' in capsys.readouterr().out
    assert main(['export','backup archive'])==0
    assert 'informational completeness not assessed' in capsys.readouterr().out
