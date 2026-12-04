# Experimental opt-in document relevance

`p3-rank-v1` is a research candidate, not qualified general retrieval. It keeps
`p2-hybrid-v1` and `p2-critical-coverage-v1` unchanged. Original canonical chunks,
Source observation digests, offsets and Evidence identities remain the payload;
no inferred fact, temporal supersession or authorization is created by ranking.

The host may construct `SemanticEngine(document_reranker_dir=assets)` and inject
it into `Motherboard(..., semantic_engine=engine)`. Request the new selector with
`document_context_v2(..., policy_id='p3-rank-v1')` or `context_plan` using the same
policy. The manual JSON client accepts host startup option
`--document-reranker-dir`; agent request JSON still accepts only its existing
fields and cannot configure paths, identities, grants or model assets.

Requirements are the existing semantic optional dependencies, the exact cached
multilingual MiniLM index representation, and host-supplied local ONNX/tokenizer
assets for `cross-encoder/ms-marco-MiniLM-L6-v2`, revision
`eeed17e3bfc6fa06a790f2d12a9501fec587fccf`. The AVX2 quantized ONNX artifact
(`onnx/model_quint8_avx2.onnx`, locally `model.onnx`) is 23,200,716 bytes.
Both model and tokenizer digests are pinned in `document_reranker.py`.
No runtime download, new service or new mandatory Python dependency is added.
This reranker is English; the multilingual bi-encoder does not establish
multilingual reranker quality.

The selector uses a bounded union of passage BM25, dense and existing fusion
candidates, reranks at most16 pairs with256 tokens on one CPU thread, then applies
a calibrated lightweight tree model and full-budget document packing. It may
replace optional document selections. The complete operational plan is composed
first: REQUIRED, operational WARNING, conditions, reviews and scope remain under
the existing operational policy. Canonical resolution and live host authorization
are checked again before emission. The host still supplies identities; no new
authentication boundary is provided.

If the index, representation, optional dependencies or verified assets are
unavailable, `diagnostics.rank` declares the reason and
`effective_policy='p2-hybrid-v1'`. The outer `policy_id` records the requested
policy. Check the effective policy when evaluating the experiment. No reranker
is loaded for an absent/incompatible index. Host diagnostics remain outside the
context budget and are not prompt material by default.

Scores indicate retrieval utility only. A currently admitted observation can
contain a historical statement. A short canonical chunk can contain unrelated
clauses; selecting that chunk returns those clauses too. Completeness remains
`not_assessed`, factual admission remains false. A new independent review with
real ONNX, bilingual paraphrases, scope/temporal negatives and fixed budgets is
required before considering promotion. Measurements and unsuccessful alternatives
are kept with the development records.
