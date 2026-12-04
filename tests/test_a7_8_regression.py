"""A7.8 regression: a real acceptance-testing miss, and its fix.

A7 Final acceptance testing failed on a real, spontaneous query typed by
a human tester against a real workspace:

    "I'm running a database migration and I want to make sure that if
    something fails, the system doesn't end up with only part of the
    update applied."

`preflight()` returned nothing, even though a directly relevant
`root_cause` and a `verified` `lesson` -- drawn from the SAME incident,
sharing Evidence -- were on record (a near-wording control query
recovered both immediately, proving this was a retrieval miss, not a
data-loss bug).

Diagnosis: the memory pool's semantic admission
(`_semantic.semantic_admitted_ids`) is single-winner-plus-margin,
treating every candidate as if it competes with every other candidate.
A root cause and the verified lesson drawn from it are not competitors
-- they are the SAME experience described from two angles, and will
structurally score very close to each other against any query genuinely
about that incident, collapsing the margin between them. The existing
attempt-mediated shared-provenance rescue in `build_preflight`
(`_preflight.py`) could not help either: it only fires once the
ATTEMPT itself is independently judged relevant, and the attempt
pool's absolute floor (0.50) was calibrated defensively, never against
a real positive case reachable by ordinary, conversationally-phrased
task wording.

The fix (`Urdyn._preflight_memory_semantic_widen`, in `_workspace.py`)
extends the SAME shared-Evidence trust `build_preflight` already grants
attempt-to-memory rescue to memory-to-memory: candidates are clustered
by shared `evidence_ids`, a cluster competes on margin as a single unit
against the best-scoring candidate OUTSIDE it (never against its own
sibling), and an admitted cluster is admitted in full.

These tests lock in that fix. `test_semantic_real_model.py` and
`test_semantic.py` already cover (unchanged by this fix): the 4 Human
Acceptance queries, the 2 A7.4 holdout paraphrases, the
payment-guard-clause false positive, the CSS hard negative, the
safe/unsafe refresh-token contradiction, and the bn-9 near-floor
negative. This file does not repeat them.
"""

from __future__ import annotations

import os

import numpy as np
import pytest

from urdyn import Urdyn

# ---------------------------------------------------------------------------
# Fast, deterministic tests: the clustering mechanism itself, isolated with
# a fake embedding backend (same technique as test_semantic.py).
# ---------------------------------------------------------------------------

_FAKE_CONCEPTS = ["alpha", "beta", "gamma", "delta", "epsilon"]
_FAKE_NONE_INDEX = len(_FAKE_CONCEPTS)
_FAKE_DIM = len(_FAKE_CONCEPTS) + 1


class _FakeStaticModel:
    def encode(self, texts):
        vectors = np.zeros((len(texts), _FAKE_DIM), dtype=np.float32)
        for i, text in enumerate(texts):
            lowered = text.lower()
            for j, concept in enumerate(_FAKE_CONCEPTS):
                if concept in lowered:
                    vectors[i, j] = 1.0
            if not vectors[i].any():
                vectors[i, _FAKE_NONE_INDEX] = 1.0
        return vectors


@pytest.fixture
def fake_semantic(monkeypatch):
    import urdyn._semantic as semantic
    monkeypatch.setattr(semantic, "default_runtime_available", lambda: True)

    fake_model = _FakeStaticModel()
    monkeypatch.setattr(semantic, "load_model_for_setup", lambda model_id=None: fake_model)
    monkeypatch.setattr(semantic, "load_model_for_retrieval", lambda model_id=None: fake_model)
    monkeypatch.setattr(semantic, "resolve_local_revision", lambda model_id=None: "fake-revision")
    return fake_model


def _verified_lesson(cx, content):
    ev = cx.add_evidence("checked", kind="test_result")
    return cx.learn(content, supporting_evidence=[ev], verified=True)


_DILUTED_QUERY = (
    "totally unrelated wording that still somehow concerns alpha topics here and nothing else"
)


def test_preflight_admits_sibling_root_cause_and_lesson_tied_on_score(tmp_path, fake_semantic):
    """Shared Evidence and tied score preserve separate canonical root/Lesson proposals, not automatic admission; exact shared provenance asserted."""
    cx = Urdyn.init(tmp_path, "dev")
    ev = cx.add_evidence("observed failure", kind="error_observation")
    root_cause = cx.remember("alpha", kind="root_cause", epistemic_state="inferred", evidence=[ev])
    validation = cx.add_evidence("checked", kind="test_result")
    lesson = cx.learn("alpha", evidence=[ev], supporting_evidence=[validation], verified=True)
    cx.semantic_setup()

    result = cx.preflight(_DILUTED_QUERY)

    # Both root-cause-query-v1 and lesson-query-v2 retain exploratory proposals.
    assert result.root_causes == ()
    assert any(d.memory == root_cause and d.decision == "candidate"
               for d in result.root_cause_retrieval.decisions)
    _assert_lesson_proposal(result, lesson)
    assert lesson.evidence_ids == (ev.evidence_id, validation.evidence_id)
    assert root_cause.evidence_ids == (ev.evidence_id,)


def test_preflight_does_not_cluster_memories_that_do_not_share_evidence(tmp_path, fake_semantic):
    """Regression safety: an exact tie between two memories that do NOT
    share Evidence must stay rejected by the MEMORY pool exactly as
    before -- clustering must never merge candidates just because they
    happen to tie.

    [A23.1] The assertion that carries that meaning is the ROOT CAUSE
    one: it is admitted here only if the cluster admitted it, and the
    cluster must not have formed. The lesson is no longer a witness to
    the same fact, because verified lessons now have their own set
    admission channel (see A23) that admits them above the absolute
    floor without a margin -- so its presence says nothing about
    clustering either way, and asserting its absence would be asserting
    the A23 defect."""
    cx = Urdyn.init(tmp_path, "dev")
    root_cause = cx.remember("alpha", kind="root_cause", epistemic_state="inferred")
    _verified_lesson(cx, "alpha")  # its own, unrelated evidence
    cx.semantic_setup()

    result = cx.preflight(_DILUTED_QUERY)

    assert result.root_causes == ()
    assert root_cause.memory_id not in {m.memory_id for m in result.verified_lessons}


def test_preflight_admits_low_scoring_sibling_via_cluster_membership(tmp_path, fake_semantic):
    """Shared provenance preserves low-score sibling proposal even though cluster cannot admit it; root proposal and original Evidence links remain."""
    cx = Urdyn.init(tmp_path, "dev")
    ev = cx.add_evidence("observed failure", kind="error_observation")
    # "alpha beta" scores ~0.707 against a pure "alpha" query -- clears the 0.20 floor comfortably
    root_cause = cx.remember("alpha beta", kind="root_cause", epistemic_state="inferred", evidence=[ev])
    # "gamma" alone scores 0.0 against a pure "alpha" query -- well below the memory floor on its own
    validation = cx.add_evidence("checked", kind="test_result")
    lesson = cx.learn("gamma", evidence=[ev], supporting_evidence=[validation], verified=True)
    cx.semantic_setup()

    result = cx.preflight(_DILUTED_QUERY)

    # Both root-cause-query-v1 and lesson-query-v2 retain exploratory proposals.
    assert result.root_causes == ()
    assert any(d.memory == root_cause and d.decision == "candidate"
               for d in result.root_cause_retrieval.decisions)
    _assert_lesson_proposal(result, lesson)
    assert lesson.evidence_ids == (ev.evidence_id, validation.evidence_id)
    assert root_cause.evidence_ids == (ev.evidence_id,)


def test_preflight_cluster_still_loses_to_a_stronger_unrelated_competitor(tmp_path, fake_semantic):
    """Full proposal availability does not mean winner admission: stronger Lesson and clustered root stay candidates; canonical identities and score retained."""
    cx = Urdyn.init(tmp_path, "dev")
    ev = cx.add_evidence("observed failure", kind="error_observation")
    validation = cx.add_evidence("checked", kind="test_result")
    clustered_root_cause = cx.remember(
        "alpha beta", kind="root_cause", epistemic_state="inferred", evidence=[ev]
    )
    cx.learn("alpha beta", evidence=[ev], supporting_evidence=[validation], verified=True)
    # unrelated, exact match on the query's own concept -- strictly stronger, no shared evidence
    strong_unrelated = _verified_lesson(cx, "alpha")
    cx.semantic_setup()

    result = cx.preflight("totally unrelated wording that still somehow concerns alpha and nothing else")

    assert clustered_root_cause.memory_id not in {m.memory_id for m in result.root_causes}
    assert result.root_causes == ()
    _assert_lesson_proposal(result, strong_unrelated)
    root = next(d for d in result.root_cause_retrieval.decisions if d.memory == clustered_root_cause)
    assert root.decision == "candidate"
    assert root.semantic_score is not None


# ---------------------------------------------------------------------------
# Real-model integration test: the actual acceptance-testing failure, fixed.
# Skipped unless the real model is already cached locally -- never
# downloaded by the test suite itself (same policy as
# test_semantic_real_model.py).
# ---------------------------------------------------------------------------

def _real_model_available() -> bool:
    """[A16.3] Whether the pinned ONNX artifacts are ALREADY in the local
    Hugging Face cache. Checked with `local_files_only=True`, so this
    never downloads anything -- asking the question must not be what
    populates the answer."""
    try:
        import huggingface_hub
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401

        from urdyn import _semantic
    except ImportError:
        return False
    for artifact in (_semantic.preferred_artifact(), _semantic.ARTIFACT_PORTABLE):
        try:
            for filename in (artifact, _semantic.TOKENIZER_FILENAME):
                huggingface_hub.hf_hub_download(
                    _semantic.SEMANTIC_MODEL_REPO,
                    filename,
                    revision=_semantic.SEMANTIC_MODEL_REVISION,
                    local_files_only=True,
                )
            return True
        except Exception:
            continue
    return False


pytestmark = pytest.mark.real_model
_SKIP_REASON = (
    "the real ONNX semantic model is not cached locally (and/or the 'semantic' "
    "extra is not installed) -- run 'urdyn semantic setup' in a scratch "
    "workspace once to populate the Hugging Face cache, then re-run this file; "
    "never downloaded automatically by the test suite itself"
)
skip_without_model = pytest.mark.skipif(not _real_model_available(), reason=_SKIP_REASON)


def _offline():
    class _Offline:
        def __enter__(self):
            self._previous = os.environ.get("HF_HUB_OFFLINE")
            os.environ["HF_HUB_OFFLINE"] = "1"
            return self

        def __exit__(self, *exc_info):
            if self._previous is None:
                os.environ.pop("HF_HUB_OFFLINE", None)
            else:
                os.environ["HF_HUB_OFFLINE"] = self._previous

    return _Offline()


def _build_database_migration_experience(cx):
    """Verbatim content from the real acceptance-testing workspace
    (verified via Urdyn's own public API during A7.8 diagnosis), not
    reworded or simplified for this test."""
    failure_evidence = cx.add_evidence(
        "A database schema upgrade failed halfway through and left part of the new "
        "structure applied while the remaining changes were missing.",
        kind="error_observation",
    )
    cx.record_attempt(
        task="Upgrade the persisted database schema safely",
        approach="Apply the schema changes sequentially without one enclosing transaction",
        outcome="failed",
        evidence=[failure_evidence],
    )
    root_cause = cx.remember(
        "The database upgrade was not atomic, so a failure could leave partially "
        "applied persistent state.",
        kind="root_cause",
        epistemic_state="inferred",
        evidence=[failure_evidence],
    )
    validation = cx.add_evidence(
        "A forced failure during the transactional upgrade rolled back every schema "
        "change and preserved the previous database state.",
        kind="test_result",
    )
    lesson = cx.learn(
        "Persistent schema upgrades should execute atomically so that a failure "
        "cannot leave only part of the migration applied.",
        evidence=[failure_evidence],
        supporting_evidence=[validation],
        verified=True,
    )
    cx.promote(
        lesson,
        name="Perform safe persistent schema upgrades",
        purpose="Evolve persisted storage without leaving a partially upgraded database after failure.",
        steps=[
            "Run the upgrade inside an explicit transaction.",
            "Force a failure path and verify complete rollback.",
            "Verify the previous schema remains usable after rollback.",
        ],
    )
    return root_cause, lesson


@skip_without_model
def test_human_spontaneous_database_migration_query_now_recovers_useful_experience(tmp_path):
    """Frozen spontaneous text unchanged; root and Lesson remain available with exact identities/provenance; useful Attempt path keeps preflight nonempty."""
    with _offline():
        cx = Urdyn.init(tmp_path, "dev")
        root_cause, lesson = _build_database_migration_experience(cx)
        cx.semantic_setup()

        result = cx.preflight(
            "I'm running a database migration and I want to make sure that if "
            "something fails, the system doesn't end up with only part of the "
            "update applied."
        )

        assert not result.is_empty(), "this is the real acceptance-testing miss -- must not regress to empty"
        # Recovery is distinct from admission in the 0.5.0 query contract.
        assert any(d.memory == root_cause for d in result.root_cause_retrieval.decisions)
        _assert_lesson_proposal(result, lesson)
        assert cx.get_evidence(lesson.evidence_ids[0]).evidence_id == lesson.evidence_ids[0]


@skip_without_model
def test_human_spontaneous_query_control_still_recovers_known_failure_too(tmp_path):
    """Control still recovers known failed Attempt; root/Lesson available diagnostically with exact provenance, without provenance-only Lesson admission."""
    with _offline():
        cx = Urdyn.init(tmp_path, "dev")
        root_cause, lesson = _build_database_migration_experience(cx)
        cx.semantic_setup()

        result = cx.preflight(
            "Prevent a database schema upgrade from leaving partially applied "
            "state when the upgrade fails."
        )

        assert not result.is_empty()
        assert len(result.known_failures) == 1
        # Recovery is distinct from admission in the 0.5.0 query contract.
        assert any(d.memory == root_cause for d in result.root_cause_retrieval.decisions)
        _assert_lesson_proposal(result, lesson)
        assert cx.get_evidence(lesson.evidence_ids[0]).evidence_id == lesson.evidence_ids[0]


def _assert_lesson_proposal(result, lesson):
    """lesson-query-v2 preserves identity/provenance without indirect admission."""
    view = result.lesson_retrieval
    assert view.policy_version == "lesson-query-v2"
    decision = next(d for d in view.decisions if d.memory.memory_id == lesson.memory_id)
    assert decision.memory == lesson
    assert decision.memory.evidence_ids == lesson.evidence_ids
    assert decision.decision == "candidate"
    assert lesson.memory_id not in {m.memory_id for m in result.verified_lessons}
    return decision
