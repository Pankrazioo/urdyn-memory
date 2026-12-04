# Semantic models

Urdyn's semantic channel runs a local ONNX encoder. Two calibrated families
exist; an index records the family and exact artifact it was built with and
is always read with that same artifact (a different one is refused and the
Brain falls back to lexical/FTS retrieval until `urdyn semantic setup`).

| Family | Artifact | Size | Vectors | Licence |
|---|---|---|---|---|
| MiniLM (`paraphrase-multilingual-MiniLM-L12-v2`) | official ONNX, quantized per CPU | ~120 MB | 384 | Apache-2.0 |
| EmbeddingGemma-300m | `onnx-community/embeddinggemma-300m-ONNX` int8, pinned revision and digests | ~330 MB | 768 | Gemma Terms of Use |

## Which family a new index uses

`URDYN_SEMANTIC_MODEL` selects it: `minilm`, `embeddinggemma`, or `auto`
(the default).

`auto` picks EmbeddingGemma when building the index fits a time budget
(`GEMMA_SETUP_BUDGET_SECONDS`, 10 minutes) on this machine, and MiniLM
otherwise. MiniLM encodes a sample of the Brain's texts; the measured time is
scaled to the whole pool and by the measured cost ratio (x10). If Gemma
cannot be downloaded, `auto` keeps MiniLM; an explicit `embeddinggemma`
fails instead.

Why: on a frozen private real-world Brain EmbeddingGemma delivers more key records
(lean packets 106 -> 116 of 140), reaches more document facts (fact text
37 -> 48 of 115, average of two query sets) and is far more stable across
Brains with the same records (101 vs 72 of 120 identical sets). It costs
about ten times more to index: 5325 document chunks took 200 s with MiniLM
and 2084 s with Gemma on an i3-1115G4. Queries stay fast (~0.3 s).

Known limit: the choice is made when the index is built. Documents seeded
later are encoded with the chosen family, so a very large archive added to
a Gemma Brain afterwards takes long to refresh. A background upgrade
(start with MiniLM, rebuild with Gemma while idle) is planned.

## Accelerators

New encoders use the first execution provider ONNX Runtime reports among
CUDA, CoreML, DirectML, OpenVINO and QNN, then the CPU. A provider that fails
to start is not retried in that process and the encoder runs on the CPU.
`URDYN_SEMANTIC_ACCELERATOR=off` forces the CPU. The providers are recorded in
the index identity: an index built on an accelerator is refused on the CPU and
rebuilt, so vectors from different hardware are never mixed. Install the
ONNX Runtime package for your accelerator (for example `onnxruntime-gpu`).

## EmbeddingGemma licence notice

Urdyn does not ship model weights; setup downloads them. EmbeddingGemma is
provided under and subject to the Gemma Terms of Use found at
ai.google.dev/gemma/terms, including the Gemma Prohibited Use Policy
(ai.google.dev/gemma/prohibited_use_policy). Using the `embeddinggemma`
family means accepting those terms.
