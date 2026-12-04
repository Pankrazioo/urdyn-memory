"""Attempt outcomes survive projection, rendering, absorption and budgeting."""
from datetime import datetime, timezone
import dataclasses
import hashlib

import pytest

from urdyn import Attempt, ContextItem, Memory, Urdyn
from urdyn._cli import main
from urdyn._context import compile_context, _render_item, SECTION_HISTORY


def compile_attempt(attempt, *, budget=10000, roots=()):
    return compile_context(task=attempt.task, budget=budget, invariants=(), invariants_excluded=0,
                           pending=(), lessons=(), decisions=(), root_causes=roots,
                           known_failures=(attempt,), recommended_validation_candidates=(),
                           open_conflicts=[], retrieval=None)


def example(outcome="failed", evidence=()):
    return Attempt("a" * 32, "Refresh authentication", "Reuse the previous refresh token",
                   outcome, datetime.now(timezone.utc), evidence)


def test_public_failed_attempt_keeps_outcome_and_canonical_data(tmp_path):
    cx = Urdyn.create(tmp_path, "general")
    attempt = cx.record_attempt(task="Refresh authentication", approach="Reuse the previous refresh token", outcome="failed")
    before = hashlib.sha256(cx._db_path.read_bytes()).hexdigest()
    pre = cx.preflight(attempt.task)
    ctx = Urdyn.open(cx.path).context(attempt.task)
    item = ctx.sections[0].items[0]
    assert pre.known_failures == (attempt,)
    assert item.outcome == "failed" and item.authority is None
    assert item.content == attempt.task + " -- " + attempt.approach
    assert dataclasses.asdict(item)["outcome"] == "failed"
    for rendered in [ctx.render(), ctx.render_portable()]:
        assert "attempt outcome: failed" in rendered
        assert "not a recommendation" in rendered
        assert attempt.approach in rendered
    assert hashlib.sha256(cx._db_path.read_bytes()).hexdigest() == before


@pytest.mark.parametrize("outcome", ["failed", "succeeded", "partial"])
def test_projection_preserves_each_supplied_outcome_without_inventing_authority(outcome):
    attempt = example(outcome)
    ctx = compile_attempt(attempt)
    item = ctx.sections[0].items[0]
    assert item.outcome == outcome and item.authority is None
    for text in [ctx.render(), ctx.render_portable()]:
        assert f"attempt outcome: {outcome}" in text
        assert ("not a recommendation" in text) == (outcome == "failed")


@pytest.mark.parametrize("outcome", ["failed", "succeeded", "partial"])
def test_absorbed_attempt_retains_outcome_as_provenance_not_memory_authority(outcome):
    attempt = example(outcome, ("evidence",))
    root = Memory("b" * 32, "Refresh authentication requires a current token", "root_cause", "inferred",
                  datetime.now(timezone.utc), evidence_ids=("evidence",))
    ctx = compile_attempt(attempt, roots=(root,))
    assert len(ctx.sections[0].items) == 1  # absorption behavior is preserved
    item = ctx.sections[0].items[0]
    assert item.kind == "root_cause" and item.authority == "inferred" and item.outcome is None
    assert item.provenance == (attempt.attempt_id,)
    assert item.provenance_outcomes == ((attempt.attempt_id, outcome),)
    assert dataclasses.asdict(item)["provenance_outcomes"] == ((attempt.attempt_id, outcome),)
    for text in [ctx.render(), ctx.render_portable()]:
        assert f"from attempt [{attempt.attempt_id}] (outcome: {outcome}" in text


@pytest.mark.parametrize("absorbed", [False, True])
def test_outcome_and_item_are_budgeted_atomically(absorbed):
    attempt = example(evidence=("evidence",))
    root = Memory("b" * 32, "Current token required", "root_cause", "user_asserted",
                  datetime.now(timezone.utc), evidence_ids=("evidence",))
    roots = (root,) if absorbed else ()
    generous = compile_attempt(attempt, roots=roots)
    item = generous.sections[0].items[0]
    cost = len(SECTION_HISTORY) + 1 + len(_render_item(item)) + 1
    exact = compile_attempt(attempt, roots=roots, budget=cost)
    small = compile_attempt(attempt, roots=roots, budget=cost-1)
    assert exact.used == cost and "outcome: failed" in exact.render_portable()
    assert not small.sections and small.used == 0 and small.omitted == 1
    assert attempt.approach not in small.render_portable()
    assert root.content not in small.render_portable()


def test_direct_legacy_items_report_unreported_outcomes_without_assuming_failure():
    item = ContextItem("a" * 32, "attempt", "task -- approach", None)
    assert item.outcome is None and "outcome: unreported" in _render_item(item)
    root = ContextItem("b" * 32, "root_cause", "claim", "inferred", ("a" * 32,))
    assert "outcome: unreported" in _render_item(root)
    assert "failed" not in _render_item(root)


def test_absorbed_outcomes_keep_provenance_order_and_standalone_outcome():
    failed = example("failed", ("evidence",))
    partial = dataclasses.replace(failed, attempt_id="c" * 32, outcome="partial")
    standalone = dataclasses.replace(failed, attempt_id="d" * 32, outcome="succeeded", evidence_ids=())
    root = Memory("b" * 32, "Current token required", "root_cause", "inferred",
                  datetime.now(timezone.utc), evidence_ids=("evidence",))
    ctx = compile_context(task=failed.task, budget=10000, invariants=(), invariants_excluded=0,
                          pending=(), lessons=(), decisions=(), root_causes=(root,),
                          known_failures=(failed, partial, standalone), recommended_validation_candidates=(),
                          open_conflicts=[], retrieval=None)
    linked, independent = ctx.sections[0].items
    assert linked.provenance == (failed.attempt_id, partial.attempt_id)
    assert linked.provenance_outcomes == ((failed.attempt_id, "failed"), (partial.attempt_id, "partial"))
    assert independent.entity_id == standalone.attempt_id and independent.outcome == "succeeded"


def test_public_success_and_partial_are_not_reclassified_as_failures(tmp_path):
    cx = Urdyn.create(tmp_path, "general")
    observed = []
    for outcome in ["failed", "succeeded", "partial"]:
        observed.append(cx.record_attempt(task="Refresh authentication", approach=outcome+" experiment", outcome=outcome))
    before = hashlib.sha256(cx._db_path.read_bytes()).hexdigest()
    assert cx.preflight("Refresh authentication").known_failures == (observed[0],)
    ctx = cx.context("Refresh authentication")
    items = [i for s in ctx.sections for i in s.items if i.kind == "attempt"]
    assert [(i.entity_id, i.outcome) for i in items] == [(observed[0].attempt_id, "failed")]
    assert hashlib.sha256(cx._db_path.read_bytes()).hexdigest() == before


@pytest.mark.parametrize("command", ["context", "export"])
def test_cli_local_and_portable_preserve_failure_outcome(tmp_path, monkeypatch, capsys, command):
    cx = Urdyn.create(tmp_path, "general")
    cx.record_attempt(task="Refresh authentication", approach="Reuse the previous refresh token", outcome="failed")
    monkeypatch.chdir(cx.path)
    assert main([command, "Refresh authentication"]) == 0
    output = capsys.readouterr().out
    assert "attempt outcome: failed; not a recommendation" in output
    assert "Reuse the previous refresh token" in output
