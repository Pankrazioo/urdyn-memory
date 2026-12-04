"""[A63] Accelerators: used when ONNX Runtime offers them, CPU otherwise, and
always part of the representation identity (never mixed with CPU vectors)."""
import types

import pytest

import urdyn._semantic as semantic


@pytest.fixture
def runtime(monkeypatch):
    import onnxruntime
    offered = {"providers": ["CPUExecutionProvider"]}
    monkeypatch.setattr(onnxruntime, "get_available_providers", lambda: list(offered["providers"]))
    monkeypatch.setattr(semantic, "_failed_accelerators", set())
    monkeypatch.delenv(semantic.SEMANTIC_ACCELERATOR_ENV, raising=False)
    return offered


def test_cpu_only_machines_are_unchanged(runtime):
    assert semantic.session_providers() == semantic.ONNX_PROVIDERS
    assert semantic._onnx_runtime_section()["providers"] == ["CPUExecutionProvider"]


def test_an_offered_accelerator_is_used_first_with_the_cpu_as_fallback(runtime):
    runtime["providers"] = ["OpenVINOExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider"]
    assert semantic.session_providers() == ("CUDAExecutionProvider", "CPUExecutionProvider")
    cpu = semantic._expected_static_fingerprint(semantic.ARTIFACT_PORTABLE)
    assert semantic._onnx_runtime_section()["providers"] == ["CUDAExecutionProvider", "CPUExecutionProvider"]
    runtime["providers"] = ["CPUExecutionProvider"]
    # Another provider is another representation: a CUDA index is not read on the CPU.
    assert semantic._expected_static_fingerprint(semantic.ARTIFACT_PORTABLE) != cpu


def test_the_cpu_can_be_forced_and_a_failed_accelerator_is_not_retried(runtime, monkeypatch):
    runtime["providers"] = ["DmlExecutionProvider", "CPUExecutionProvider"]
    monkeypatch.setenv(semantic.SEMANTIC_ACCELERATOR_ENV, "off")
    assert semantic.session_providers() == semantic.ONNX_PROVIDERS
    monkeypatch.delenv(semantic.SEMANTIC_ACCELERATOR_ENV)
    assert semantic.session_providers()[0] == "DmlExecutionProvider"
    semantic._failed_accelerators.add("DmlExecutionProvider")
    assert semantic.session_providers() == semantic.ONNX_PROVIDERS


def test_construction_falls_back_to_the_cpu_when_the_accelerator_fails(runtime, monkeypatch, tmp_path):
    import onnxruntime
    runtime["providers"] = ["CUDAExecutionProvider", "CPUExecutionProvider"]
    requested = []

    class Session:
        def __init__(self, path, providers):
            requested.append(list(providers))
            if providers[0] == "CUDAExecutionProvider":
                raise RuntimeError("CUDA driver missing")
            self.providers = list(providers)

        def get_providers(self):
            return self.providers

        def get_outputs(self):
            return [types.SimpleNamespace(name="last_hidden_state", shape=["b", "t", 384])]

        def get_inputs(self):
            return [types.SimpleNamespace(name="input_ids"), types.SimpleNamespace(name="attention_mask")]

    model = tmp_path / "model.onnx"
    model.write_bytes(b"onnx")
    monkeypatch.setattr(onnxruntime, "InferenceSession", Session)
    monkeypatch.setattr(semantic, "_artifact_path", lambda name, *, local_files_only: str(model))
    monkeypatch.setattr(semantic, "_family_file", lambda family, name, *, local_files_only: str(model))

    class Tok:
        truncation = dict(semantic._EXPECTED_TRUNCATION)
        padding = dict(length=None, pad_to_multiple_of=None, pad_token="<pad>", direction="right")

        @staticmethod
        def from_str(text):
            return Tok()

        def enable_truncation(self, max_length):
            pass

        def token_to_id(self, token):
            return 1

        def enable_padding(self, pad_id, pad_token):
            pass

    import tokenizers
    monkeypatch.setattr(tokenizers, "Tokenizer", Tok)
    encoder = semantic._construct_encoder(semantic.ARTIFACT_PORTABLE, local_files_only=True)
    assert requested == [["CUDAExecutionProvider", "CPUExecutionProvider"], ["CPUExecutionProvider"]]
    assert semantic.representation_of(encoder).descriptor["encoder"]["runtime"]["providers"] == ["CPUExecutionProvider"]
    assert "CUDAExecutionProvider" in semantic._failed_accelerators
