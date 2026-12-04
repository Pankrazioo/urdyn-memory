"""Query admission is distinct from semantic proposals and canonical truth."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import pytest

from urdyn import Memory, Preflight, RootCauseDecision, RootCauseRetrieval, SemanticState, Urdyn
from urdyn._conflict import Conflict
from urdyn._preflight import build_preflight
from urdyn._retrieval import _FTS_CANDIDATE_LIMIT
from test_representation_identity import lab  # noqa: F401


def memory(mid, text, kind="root_cause", evidence=(), state="inferred"):
    return Memory(mid, text, kind, state, datetime.now(timezone.utc), evidence_ids=evidence)


def view(roots, task="unrelated query", **kwargs):
    options = dict(attempts=[], root_cause_memories=roots, verified_lesson_memories=[],
                   evidence_lookup=lambda _: pytest.fail("unexpected evidence lookup"),
                   retrieval=SemanticState("ready"), search_index="unchecked",
                   root_cause_semantic_incomplete=None,
                   conflict_participants={m.memory_id: m for m in roots})
    options.update(kwargs)
    return build_preflight(task, **options)


def decision(result, mid):
    return next(d for d in result.root_cause_retrieval.decisions if d.memory.memory_id == mid)


INDEPENDENT = json.loads((Path(__file__).parent / "data/root_cause_retrieval_independent.json").read_text())


@pytest.mark.parametrize("query", INDEPENDENT["queries"], ids=lambda q: q["id"])
def test_frozen_independent_admission_expectations(query):
    roots = [memory(row["id"], row["text"]) for row in INDEPENDENT["memories"]]
    result = view(roots, query["text"],
                  memory_fts_candidates=[(m.memory_id, m.content) for m in roots],
                  root_cause_semantic_scores=tuple((m.memory_id, .9) for m in roots))
    assert sorted(m.memory_id for m in result.root_causes) == sorted(query["admitted"])
    assert set(query["relevant"]) <= {d.memory.memory_id for d in result.root_cause_retrieval.decisions}


@pytest.mark.parametrize("state", ["inferred", "verified", "user_asserted"])
def test_similarity_and_legacy_provenance_do_not_admit_even_verified_memories(state):
    root = memory("root", "database incident", evidence=("ev",), state=state)
    result = view([root], memory_semantic_admitted=frozenset({"root"}),
                  root_cause_semantic_scores=(("root", 1.0),))
    assert result.root_causes == ()
    d = decision(result, "root")
    assert d.memory is root and d.decision == "candidate" and d.semantic_score == 1.0
    assert d.memory.epistemic_state == state
    assert result.root_cause_retrieval.abstained


def test_multiple_direct_matches_and_semantic_candidate_coexist():
    roots = [memory("a", "database backup failed"), memory("b", "database backup stalled"),
             memory("c", "certificate expiry")]
    result = view(roots, "database backup", root_cause_semantic_scores=(("c", .99), ("a", .7), ("b", .7)))
    assert result.root_causes == tuple(roots[:2])
    assert decision(result, "c").decision == "candidate"
    assert decision(result, "a").channels == ("lexical", "semantic")
    assert not result.root_cause_retrieval.abstained


def test_semantic_proposals_keep_the_existing_rank_order():
    roots = [memory(mid, "different finding " + mid) for mid in ("a", "b", "c")]
    result = view(roots, root_cause_semantic_scores=(("c", .9), ("a", .5), ("b", -.1)))
    assert [d.memory.memory_id for d in result.root_cause_retrieval.decisions] == ["c", "a", "b"]
    assert result.root_causes == ()


def test_existing_fts_direct_rule_can_admit_without_lexical_majority():
    root = memory("a", "amber copper")
    result = view([root], "amber copper silver gold", memory_fts_candidates=[("a", root.content)])
    assert result.root_causes == (root,)
    assert decision(result, "a").reasons == ("direct_fts_match",)


def test_candidates_retain_both_conflict_participants_without_promoting_either():
    a, b = memory("a", "old observation"), memory("b", "opposing observation", kind="lesson")
    conflict = Conflict(("a", "b"), datetime.now(timezone.utc))
    result = view([a], root_cause_semantic_scores=(("a", .9),), open_conflicts=[conflict],
                  conflict_participants={"a": a, "b": b})
    assert result.root_causes == ()
    assert decision(result, "b").decision == "candidate"
    assert decision(result, "b").channels == ("conflict",)
    assert result.open_conflicts == () and result.is_empty()
    assert decision(result, "a").conflicts_with == ("b",)
    assert decision(result, "b").memory is b


def test_admitted_root_keeps_its_nonmatching_conflict_partner_a_candidate():
    a, b = memory("a", "database backup"), memory("b", "opposite finding")
    result = view([a, b], "database backup", open_conflicts=[Conflict(("a", "b"), datetime.now(timezone.utc))])
    assert result.root_causes == (a,)
    assert decision(result, "b").decision == "candidate"
    assert result.open_conflicts[0].memories == (a, b)


@pytest.mark.parametrize("kwargs,reason", [
    ({"search_index": "missing"}, "fts_unavailable"),
    ({"retrieval": SemanticState("unavailable")}, "semantic_unavailable"),
    ({"root_cause_semantic_incomplete": "semantic_results_limited"}, "semantic_results_limited"),
    ({"retrieval": None}, "semantic_not_reported"),
])
def test_incomplete_search_is_not_abstention(kwargs, reason):
    result = view([memory("a", "different text")], **kwargs)
    assert not result.root_cause_retrieval.complete
    assert reason in result.root_cause_retrieval.incomplete_reasons
    assert not result.root_cause_retrieval.abstained
    assert result.root_cause_retrieval.abstention_reason is None


def test_fts_shortlist_limit_is_declared_and_does_not_change_its_matching_rule():
    root = memory("last", "amber copper")
    hits = [(str(i), "unrelated") for i in range(_FTS_CANDIDATE_LIMIT)] + [(root.memory_id, root.content)]
    result = view([root], "amber copper silver gold", memory_fts_candidates=hits)
    assert result.root_causes == ()
    assert "fts_shortlist_truncated" in result.root_cause_retrieval.incomplete_reasons


def test_direct_construction_does_not_claim_an_evaluated_policy():
    assert Preflight("task", (), (), (), ()).root_cause_retrieval is None
    assert not RootCauseRetrieval().complete


def test_real_lifecycle_keeps_superseded_rows_out_and_preserves_canonical(lab, tmp_path):
    cx = Urdyn.create(tmp_path, "general")
    old = cx.remember("database backup old finding", kind="root_cause")
    cx.semantic_setup()
    new = cx.remember("database backup new finding", kind="root_cause", supersedes=old.memory_id)
    before = hashlib.sha256(cx._db_path.read_bytes()).hexdigest()
    result = cx.preflight("database backup")
    assert result.root_causes == (new,)
    assert old.memory_id not in {d.memory.memory_id for d in result.root_cause_retrieval.decisions}
    assert hashlib.sha256(cx._db_path.read_bytes()).hexdigest() == before


def test_limited_semantic_ranking_is_reported(lab, tmp_path, monkeypatch):
    from urdyn import _semantic as semantic
    cx = Urdyn.create(tmp_path, "general")
    for text in ("amber", "copper", "gold"):
        cx.remember(text, kind="root_cause")
    cx.semantic_setup()
    original = semantic.semantic_rank_eligible
    monkeypatch.setattr(semantic, "semantic_rank_eligible", lambda *a, **kw: original(*a, **kw)[:1])
    result = cx.preflight("entirely different wording")
    assert "semantic_results_limited" in result.root_cause_retrieval.incomplete_reasons
    assert not result.root_cause_retrieval.abstained


def test_candidates_are_not_automatically_injected_into_context(lab, tmp_path):
    cx = Urdyn.create(tmp_path, "general")
    root = cx.remember("amber copper", kind="root_cause")
    cx.semantic_setup()
    result = cx.preflight("entirely different wording")
    assert decision(result, root.memory_id).decision == "candidate"
    assert root.memory_id not in cx.context("entirely different wording", budget=10000).render()


@pytest.mark.parametrize("proposal_path", ["cluster", "corroboration"])
def test_attempt_and_mixed_cluster_cannot_indirectly_promote_root(lab, tmp_path, monkeypatch, proposal_path):
    cx = Urdyn.create(tmp_path, "general")
    ev = cx.add_evidence("a previous check passed", kind="test_result")
    root = cx.remember("amber copper", kind="root_cause", evidence=[ev])
    lesson = cx.learn("gold silver", verified=True, supporting_evidence=[ev])
    attempt = cx.record_attempt(task="bronze alloy", approach="prior experiment", outcome="failed", evidence=[ev])
    cx.semantic_setup()
    from urdyn._retrieval import ENTITY_ATTEMPT
    original = Urdyn._semantic_widen

    def widen(self, task, entity_type, **kwargs):
        if entity_type == ENTITY_ATTEMPT:
            return frozenset({attempt.attempt_id})
        return original(self, task, entity_type, **kwargs)

    monkeypatch.setattr(Urdyn, "_semantic_widen", widen)
    proposed = frozenset({root.memory_id, lesson.memory_id})
    monkeypatch.setattr(Urdyn, "_preflight_memory_semantic_widen",
                        lambda *a, **kw: proposed if proposal_path == "cluster" else frozenset())
    monkeypatch.setattr(Urdyn, "_preflight_corroboration_admitted", lambda *a, **kw: proposed)
    before = hashlib.sha256(cx._db_path.read_bytes()).hexdigest()
    result = cx.preflight("entirely different wording")
    assert attempt in result.known_failures
    assert lesson not in result.verified_lessons
    assert any(d.memory == lesson and d.decision == "candidate" for d in result.lesson_retrieval.decisions)
    assert result.root_causes == ()
    assert decision(result, root.memory_id).decision == "candidate"
    assert "attempt_evidence" in decision(result, root.memory_id).channels
    assert root.evidence_ids == (ev.evidence_id,) and root.epistemic_state == "user_asserted"
    assert hashlib.sha256(cx._db_path.read_bytes()).hexdigest() == before


def test_context_cannot_fit_root_without_its_conflict_disclosure(lab, tmp_path):
    cx = Urdyn.create(tmp_path, "general")
    a = cx.remember("database backup", kind="root_cause")
    b = cx.remember("opposite finding", kind="root_cause")
    cx.record_conflict(a, b)
    for budget in (1, 40, 100, 200, 1000):
        rendered = cx.context("database backup", budget=budget).render()
        if a.memory_id in rendered:
            assert "CONFLICTS WITH" in rendered and b.memory_id in rendered


def test_cli_labels_candidates_and_incompleteness(tmp_path, monkeypatch, capsys):
    from urdyn._cli import main
    cx = Urdyn.create(tmp_path, "general")
    root = cx.remember("different text", kind="root_cause")
    result = view([root], root_cause_semantic_scores=((root.memory_id, .9),), search_index="missing")
    monkeypatch.setattr(Urdyn, "preflight", lambda *args: result)
    monkeypatch.chdir(tmp_path)
    assert main(["preflight", "unrelated query"]) == 0
    out = capsys.readouterr().out
    assert "UNCORROBORATED FOR THIS QUERY" in out and "SEARCH INCOMPLETE" in out
    assert "ROOT CAUSES\n" not in out
