"""Candidate-only conflicts must not turn abstention into admitted experience."""
from datetime import datetime, timezone
import hashlib

from urdyn import Urdyn
from urdyn._conflict import Conflict
from urdyn._cli import main
from test_root_cause_retrieval import memory, view, decision
from test_representation_identity import lab  # noqa: F401


def test_root_only_abstention_keeps_conflict_in_diagnostics_not_legacy_result():
    a = memory("a", "Aster logs are retained for 30 days.")
    b = memory("b", "Aster logs are retained for 90 days.")
    conflict = Conflict(("a", "b"), datetime.now(timezone.utc))
    result = view([a, b], "What is the capital of Mars?", open_conflicts=[conflict],
                  root_cause_semantic_scores=(("a", .7), ("b", .6)))
    assert result.root_causes == ()
    assert result.root_cause_retrieval.complete and result.root_cause_retrieval.abstained
    assert result.open_conflicts == ()
    assert result.is_empty()
    assert decision(result, "a").memory is a and decision(result, "b").memory is b
    assert decision(result, "a").conflicts_with == ("b",)
    assert decision(result, "b").conflicts_with == ("a",)
    assert all(d.decision == "candidate" for d in result.root_cause_retrieval.decisions)


def test_admitted_lesson_still_discloses_conflict_with_candidate_root():
    root = memory("a", "unrelated observation")
    lesson = memory("b", "database migration", kind="lesson", state="verified")
    result = view([root], "database migration", verified_lesson_memories=[lesson],
                  root_cause_semantic_scores=(("a", .7),),
                  open_conflicts=[Conflict(("a", "b"), datetime.now(timezone.utc))],
                  conflict_participants={"a": root, "b": lesson})
    assert result.root_causes == () and result.verified_lessons == (lesson,)
    assert result.open_conflicts[0].memories == (root, lesson)
    assert not result.is_empty()
    assert decision(result, "a").decision == "candidate"


def test_public_negative_reopen_does_not_alter_canonical_conflicts(lab, tmp_path):
    cx = Urdyn.create(tmp_path, "general")
    a = cx.remember("Aster logs are retained for 30 days.", kind="root_cause")
    b = cx.remember("Aster logs are retained for 90 days.", kind="root_cause")
    conflict = cx.record_conflict(a, b)
    cx.semantic_setup()
    before = hashlib.sha256(cx._db_path.read_bytes()).hexdigest()
    negative = Urdyn.open(cx.path).preflight("What is the capital of Mars?")
    assert negative.is_empty() and negative.open_conflicts == ()
    assert len(negative.root_cause_retrieval.decisions) == 2
    positive = cx.preflight("Aster logs")
    assert positive.root_causes == (a, b)
    assert positive.open_conflicts[0].conflict == conflict
    assert cx.open_conflicts() == [conflict] and cx.conflicts() == [conflict]
    assert hashlib.sha256(cx._db_path.read_bytes()).hexdigest() == before


def test_cli_does_not_render_candidate_only_conflicts_as_admitted(tmp_path, monkeypatch, capsys):
    cx = Urdyn.create(tmp_path, "general")
    a, b = memory("a", "log retention 30 days"), memory("b", "log retention 90 days")
    result = view([a, b], open_conflicts=[Conflict(("a", "b"), datetime.now(timezone.utc))],
                  root_cause_semantic_scores=(("a", .7), ("b", .6)))
    monkeypatch.setattr(Urdyn, "preflight", lambda *args: result)
    monkeypatch.chdir(cx.path)
    assert main(["preflight", "unrelated query"]) == 0
    output = capsys.readouterr().out
    assert "UNCORROBORATED FOR THIS QUERY" in output
    assert "CONFLICTS WITH" in output  # diagnostic relation remains visible
    assert "OPEN CONFLICTS" not in output
    assert "No admitted experience found." in output
