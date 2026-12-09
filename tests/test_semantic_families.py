"""[A60] A second calibrated encoder family (EmbeddingGemma-300m, int8 ONNX).

MiniLM stays the default and byte-identical; another family is chosen only
for NEW indexes, through URDYN_SEMANTIC_MODEL, and an existing index is
always read with the family and artifact it recorded. The real-model test
at the end runs only when the pinned Gemma files are already cached.
"""
from __future__ import annotations

import os

import numpy as np
import pytest

import urdyn._semantic as semantic
from urdyn._semantic_store import SemanticMeta


def meta(model_id, dimensions=768):
    return SemanticMeta(provider=semantic.SEMANTIC_PROVIDER, model_id=model_id, model_revision=None,
                        dimensions=dimensions, normalization=semantic.SEMANTIC_NORMALIZATION,
                        created_at="2026-01-01T00:00:00+00:00", status="ready")


def test_the_default_is_automatic_and_minilm_identity_is_unchanged(monkeypatch):
    monkeypatch.delenv(semantic.SEMANTIC_FAMILY_ENV, raising=False)
    assert semantic.selected_family() is None  # automatic, time-budgeted choice
    assert semantic.preferred_artifact("x86_64") == semantic.ARTIFACT_X86_64
    monkeypatch.setenv(semantic.SEMANTIC_FAMILY_ENV, "minilm")
    assert semantic.selected_family() is semantic.MINILM_FAMILY
    assert semantic.model_identity_for(semantic.ARTIFACT_PORTABLE) == (
        f"{semantic.SEMANTIC_MODEL_REPO}@{semantic.SEMANTIC_MODEL_REVISION}#{semantic.ARTIFACT_PORTABLE}")
    section = semantic._onnx_encoder_section(semantic.ARTIFACT_PORTABLE, model_sha256="0" * 64,
                                             tokenizer_sha256="0" * 64, inputs=["input_ids"], dimensions=384)
    assert section["recipe"]["pooling"] == semantic.ONNX_POOLING
    assert section["recipe"]["truncation"]["max_length"] == semantic.SEMANTIC_MAX_SEQ_LENGTH
    assert section["recipe"]["batch"]["size"] == semantic.SEMANTIC_ENCODE_BATCH_SIZE


def test_the_environment_selects_gemma_for_new_indexes_on_every_architecture(monkeypatch):
    monkeypatch.setenv(semantic.SEMANTIC_FAMILY_ENV, "embeddinggemma")
    for machine in ("x86_64", "aarch64", "riscv64"):
        assert semantic.preferred_artifact(machine) == semantic.ARTIFACT_GEMMA
    monkeypatch.setenv(semantic.SEMANTIC_FAMILY_ENV, "e5")
    with pytest.raises(semantic.SemanticUnavailable):
        semantic.selected_family()


def test_an_index_is_routed_to_the_family_it_recorded_whatever_is_selected(monkeypatch):
    gemma = semantic.model_identity_for(semantic.ARTIFACT_GEMMA)
    assert gemma == f"{semantic.GEMMA_MODEL_REPO}@{semantic.GEMMA_MODEL_REVISION}#{semantic.ARTIFACT_GEMMA}"
    for selected in ("minilm", "embeddinggemma"):
        monkeypatch.setenv(semantic.SEMANTIC_FAMILY_ENV, selected)
        assert semantic.artifact_for_index(meta(gemma)) == semantic.ARTIFACT_GEMMA
        minilm = semantic.model_identity_for(semantic.ARTIFACT_ARM64)
        assert semantic.artifact_for_index(meta(minilm, 384)) == semantic.ARTIFACT_ARM64
    # A MiniLM artifact name under Gemma's repository, a Gemma artifact under
    # MiniLM's, or another Gemma revision: unreadable, never reinterpreted.
    for bogus in (f"{semantic.GEMMA_MODEL_REPO}@{semantic.GEMMA_MODEL_REVISION}#{semantic.ARTIFACT_PORTABLE}",
                  f"{semantic.SEMANTIC_MODEL_REPO}@{semantic.SEMANTIC_MODEL_REVISION}#{semantic.ARTIFACT_GEMMA}",
                  f"{semantic.GEMMA_MODEL_REPO}@{'0' * 40}#{semantic.ARTIFACT_GEMMA}"):
        assert semantic.artifact_for_index(meta(bogus)) is None


def test_indexes_built_with_the_original_gemma_file_stay_readable_but_are_never_built_again(monkeypatch):
    legacy = semantic.model_identity_for(semantic.ARTIFACT_GEMMA_LEGACY)
    assert legacy == (f"{semantic.GEMMA_LEGACY_MODEL_REPO}@{semantic.GEMMA_LEGACY_MODEL_REVISION}"
                      f"#{semantic.ARTIFACT_GEMMA_LEGACY}")
    for selected in ("minilm", "embeddinggemma"):
        monkeypatch.setenv(semantic.SEMANTIC_FAMILY_ENV, selected)
        assert semantic.artifact_for_index(meta(legacy)) == semantic.ARTIFACT_GEMMA_LEGACY
    monkeypatch.setenv(semantic.SEMANTIC_FAMILY_ENV, "embeddinggemma")
    assert semantic.preferred_artifact() == semantic.ARTIFACT_GEMMA
    assert semantic.GEMMA_LEGACY_FAMILY not in semantic.SEMANTIC_FAMILIES.values()
    monkeypatch.setenv(semantic.SEMANTIC_FAMILY_ENV, "embeddinggemma-legacy")
    with pytest.raises(semantic.SemanticUnavailable):
        semantic.selected_family()
    # The two files never stand in for each other: each artifact only under its own repository.
    for bogus in (f"{semantic.GEMMA_LEGACY_MODEL_REPO}@{semantic.GEMMA_LEGACY_MODEL_REVISION}#{semantic.ARTIFACT_GEMMA}",
                  f"{semantic.GEMMA_MODEL_REPO}@{semantic.GEMMA_MODEL_REVISION}#{semantic.ARTIFACT_GEMMA_LEGACY}"):
        assert semantic.artifact_for_index(meta(bogus)) is None
    # Same calibrated recipe (prompts, pooling, output), different pinned files.
    assert semantic.family_recipe_tag(semantic.GEMMA_LEGACY_FAMILY) == semantic.family_recipe_tag(semantic.GEMMA_FAMILY)
    assert semantic.GEMMA_FAMILY.data_files == () and semantic.GEMMA_LEGACY_FAMILY.data_files


def test_both_gemma_files_get_the_gemma_lean_floor():
    from urdyn.system.consolidation import LEAN_SEMANTIC_FLOORS, lean_floor

    for artifact in (semantic.ARTIFACT_GEMMA, semantic.ARTIFACT_GEMMA_LEGACY):
        model = semantic.model_identity_for(artifact)
        assert semantic.is_gemma_model(model)
        assert lean_floor({"encoder_model": model}) == LEAN_SEMANTIC_FLOORS["embeddinggemma"]
    minilm = semantic.model_identity_for(semantic.ARTIFACT_PORTABLE)
    assert not semantic.is_gemma_model(minilm)
    assert lean_floor({"encoder_model": minilm}) == LEAN_SEMANTIC_FLOORS["minilm"]


def test_runtime_telemetry_is_switched_off_where_the_runtime_offers_the_switch():
    calls = []

    class WithSwitch:
        @staticmethod
        def disable_telemetry_events():
            calls.append("off")

    semantic._disable_runtime_telemetry(WithSwitch)
    semantic._disable_runtime_telemetry(object())  # an older build without the switch
    assert calls == ["off"]


def test_the_gemma_descriptor_names_prompts_output_and_a_different_vector_space():
    kwargs = dict(model_sha256="0" * 64, tokenizer_sha256="0" * 64, inputs=["attention_mask", "input_ids"])
    gemma = semantic._onnx_encoder_section(semantic.ARTIFACT_GEMMA, dimensions=768, **kwargs)
    minilm = semantic._onnx_encoder_section(semantic.ARTIFACT_PORTABLE, dimensions=384, **kwargs)
    assert gemma["assets"]["repository"] == semantic.GEMMA_MODEL_REPO
    assert gemma["recipe"]["truncation"]["max_length"] == semantic.GEMMA_MAX_SEQ_LENGTH
    assert gemma["recipe"]["batch"]["size"] == semantic.GEMMA_ENCODE_BATCH_SIZE
    assert gemma["recipe"]["pooling"].startswith(semantic.GEMMA_POOLING + ";output=sentence_embedding;prompts=")
    assert semantic._expected_static_fingerprint(semantic.ARTIFACT_GEMMA) != \
        semantic._expected_static_fingerprint(semantic.ARTIFACT_PORTABLE)
    assert minilm["recipe"]["pooling"] == semantic.ONNX_POOLING


def test_another_prompt_is_another_representation(monkeypatch):
    before = semantic.family_recipe_tag(semantic.GEMMA_FAMILY)
    changed = semantic.dataclasses.replace(semantic.GEMMA_FAMILY, prompts=(("query", "q: "), ("document", "d: ")))
    assert semantic.family_recipe_tag(changed) != before


def test_a_gemma_load_failure_never_falls_back_to_minilm(monkeypatch):
    monkeypatch.setenv(semantic.SEMANTIC_FAMILY_ENV, "embeddinggemma")
    built = []

    def refuse(artifact, *, local_files_only):
        built.append(artifact)
        raise OSError("not cached")

    monkeypatch.setattr(semantic, "_build_encoder", refuse)
    with pytest.raises(semantic.SemanticUnavailable, match="embeddinggemma-300m-int8-mobile"):
        semantic.load_model_for_setup()
    assert built == [semantic.ARTIFACT_GEMMA]


class _Session:
    """A stand-in ONNX session: records what it was fed, returns one row per text."""

    def __init__(self):
        self.fed = []

    def get_inputs(self):
        return [type("N", (), {"name": n})() for n in ("input_ids", "attention_mask")]

    def run(self, names, feed, *rest):
        self.fed.append(names)
        rows = feed["input_ids"].shape[0]
        return [np.tile(np.arange(1, 5, dtype=np.float32), (rows, 1))]


class _Tokenizer:
    def __init__(self):
        self.seen = []

    def encode_batch(self, texts):
        self.seen.extend(texts)
        return [type("E", (), {"ids": [1, 2], "attention_mask": [1, 1], "overflowing": ()})() for _ in texts]


def test_stored_texts_and_queries_get_their_own_prompt_and_the_graph_output():
    session, tokenizer = _Session(), _Tokenizer()
    encoder = semantic._OnnxTextEncoder(session, tokenizer, semantic.ARTIFACT_GEMMA)
    stored = encoder.encode(["la cucina chiude alle 22"])
    asked = semantic.query_encoder(encoder).encode(["a che ora chiude la cucina?"])
    assert tokenizer.seen == ["title: none | text: la cucina chiude alle 22",
                              "task: search result | query: a che ora chiude la cucina?"]
    assert session.fed == [["sentence_embedding"], ["sentence_embedding"]]
    assert stored.shape == asked.shape == (1, 4)  # the graph's pooled output, not a mean over tokens
    assert semantic.query_encoder(encoder).identity == encoder.identity


def test_minilm_encodes_queries_and_stored_texts_identically():
    session, tokenizer = _Session(), _Tokenizer()
    encoder = semantic._OnnxTextEncoder(session, tokenizer, semantic.ARTIFACT_PORTABLE)
    assert semantic.query_encoder(encoder) is encoder
    encoder.encode(["testo"])
    assert tokenizer.seen == ["testo"] and session.fed == [None]


def test_encoders_without_families_are_used_as_they_are():
    class Plain:
        def encode(self, texts):
            return np.ones((len(texts), 3), dtype=np.float32)

    plain = Plain()
    assert semantic.query_encoder(plain) is plain


def test_colocated_files_are_links_in_one_directory(tmp_path):
    hub = tmp_path / "hub" / "models--x" / "snapshots" / "rev" / "onnx"
    hub.mkdir(parents=True)
    blobs = tmp_path / "hub" / "models--x" / "blobs"
    (blobs / "a").mkdir(parents=True)
    (blobs / "b").mkdir()
    (blobs / "a" / "graph").write_bytes(b"graph")
    (blobs / "b" / "weights").write_bytes(b"weights")
    (hub / "model_quantized.onnx").symlink_to(blobs / "a" / "graph")
    (hub / "model_quantized.onnx_data").symlink_to(blobs / "b" / "weights")
    graph, data = semantic._colocated(str(hub / "model_quantized.onnx"),
                                      [(str(hub / "model_quantized.onnx_data"), "d")], semantic.ARTIFACT_GEMMA_LEGACY)
    assert os.path.dirname(graph) == os.path.dirname(data[0][0])
    assert not os.path.islink(graph) and open(graph, "rb").read() == b"graph"
    assert open(data[0][0], "rb").read() == b"weights" and data[0][1] == "d"
    again, _ = semantic._colocated(str(hub / "model_quantized.onnx"),
                                   [(str(hub / "model_quantized.onnx_data"), "d")], semantic.ARTIFACT_GEMMA_LEGACY)
    assert again == graph


def _gemma_cached(artifact=semantic.ARTIFACT_GEMMA) -> bool:
    family = semantic.family_of(artifact)
    try:
        for name in (artifact, *(data for _, (data, _) in family.data_files), semantic.TOKENIZER_FILENAME):
            semantic._family_file_path(family, name, local_files_only=True)
        import onnxruntime  # noqa: F401
        return True
    except Exception:
        return False


# Same reason as every real-model skip, so the release gate recognises it.
_REAL_MODEL_SKIP = (
    "the real ONNX semantic model is not cached locally (and/or the 'semantic' extra is not installed) -- run 'urdyn semantic setup' in a scratch workspace once to populate the Hugging Face cache, then re-run this file; never downloaded automatically by the test suite itself"
)


@pytest.mark.parametrize("artifact", [
    pytest.param(semantic.ARTIFACT_GEMMA, marks=pytest.mark.skipif(not _gemma_cached(), reason=_REAL_MODEL_SKIP)),
    pytest.param(semantic.ARTIFACT_GEMMA_LEGACY,
                 marks=pytest.mark.skipif(not _gemma_cached(semantic.ARTIFACT_GEMMA_LEGACY), reason=_REAL_MODEL_SKIP)),
])
def test_real_gemma_finds_the_restaurant_for_a_dialect_question(monkeypatch, artifact):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    encoder = semantic.load_model_for_retrieval(artifact)
    assert semantic.representation_of(encoder).assurance == "core-verified"
    stored = semantic.embed(encoder, [
        "La trattoria è in Località Poggiolo, comune di Borgo Fittizio; telefono 000 1234567.",
        "Il notebook Kaggle usa vLLM con il backend TRITON_ATTN su GPU T4.",
        "Il gestionale usa PostgreSQL 18 e Django.",
    ])
    asked = semantic.embed(semantic.query_encoder(encoder), ["o' bimbo, ndo l'è i'ristorante e che numero c'ha?"])
    scores = stored @ asked[0]
    assert stored.shape[1] == 768 and int(np.argmax(scores)) == 0


class _TimedEncoder:
    """A MiniLM stand-in whose encode takes `seconds_per_char` per character."""

    def __init__(self, seconds_per_char):
        self.rate = seconds_per_char
        self.calls = []

    def encode(self, texts):
        self.calls.append(list(texts))
        import time
        time.sleep(self.rate * sum(map(len, texts)))
        return np.ones((len(texts), 4), dtype=np.float32)


def test_automatic_choice_takes_gemma_when_it_fits_the_budget_and_minilm_otherwise(monkeypatch):
    monkeypatch.setattr(semantic, "GEMMA_SETUP_BUDGET_SECONDS", 60.0)
    fast = _TimedEncoder(1e-6)
    small = ["una memoria breve"] * 50
    assert semantic.choose_family(small, fast) is semantic.GEMMA_FAMILY
    assert len(fast.calls[0]) <= semantic.AUTO_SAMPLE_TEXTS
    assert semantic.LAST_FAMILY_CHOICE["family"] == "embeddinggemma"
    huge = ["x" * 1200] * 200_000  # ~240 MB of text: sampled, never fully encoded
    slow = _TimedEncoder(1e-6)
    assert semantic.choose_family(huge, slow) is semantic.MINILM_FAMILY
    assert semantic.LAST_FAMILY_CHOICE["gemma_estimate_seconds"] > 60.0
    assert sum(map(len, slow.calls)) <= semantic.AUTO_SAMPLE_TEXTS
    assert semantic.choose_family([], fast) is semantic.GEMMA_FAMILY  # an empty Brain costs nothing


def test_automatic_setup_keeps_minilm_when_gemma_cannot_be_fetched(monkeypatch):
    monkeypatch.delenv(semantic.SEMANTIC_FAMILY_ENV, raising=False)
    minilm = _TimedEncoder(0.0)
    monkeypatch.setattr(semantic, "_load_minilm_for_setup", lambda: minilm)

    def offline(artifact, *, local_files_only):
        raise OSError("offline")

    monkeypatch.setattr(semantic, "_build_encoder", offline)
    assert semantic.load_model_for_setup(["breve"]) is minilm
    assert semantic.LAST_FAMILY_CHOICE["gemma_unavailable"] == "OSError"
