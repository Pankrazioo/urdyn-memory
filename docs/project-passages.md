# Current document passages (0.5.0)

Public [document consultation](document-consultation.md) exposes the observed
candidate trace and exact canonical reads independently of which passages the
automatic context delivered. It preserves the selection behavior described below.

`context()` preserves observed semantic chunk identity through selection. Source
admission still uses the maximum current chunk score and existing thresholds;
that maximum is no longer attributed to every chunk. The existing lexical/score/
path/index ordering key remains in use. Semantic winning passages (including
exact ties) survive lexical zero-overlap and token sufficiency pruning.

Evidence ContextItems carry `chunk_id`, exact character `start`/`end`, the observed
`semantic_score`, and `source_id`. `entity_id` remains the canonical Evidence ID,
which identifies the current Source observation. Chunks remain derived slices,
not new canonical entities. `content == evidence.content[start:end]`.

`CompiledContext.project_evidence` contains immutable `ProjectEvidenceTrace`
records for considered chunks, including identity, channels, scores and the
selection reason: `selected`, `query_token_coverage`, `duplicate_text` or `budget`. A budget omission is
reported even when the winning passage cannot be delivered. Diagnostic metadata
is not rendered as LLM evidence or counted as delivered content. Local and
portable rendering continue to contain only selected exact excerpts.

A `query_token_coverage` omission measures lexical vocabulary coverage only; it
does not prove that the omitted passage adds no information. `duplicate_text`
means exact identical text was already retained in the same Source observation,
not semantic equivalence across contexts. No new deduplication or selection rule
is applied. The legacy `sufficient` boolean means retained for the budget scan,
not informationally sufficient. Excluded passages remain resolvable by Evidence
ID and exact intervals and are not rendered as LLM evidence.

`semantic_score=null` means unavailable; an observed `0.0` remains zero. Scores
are recorded even for lexical-only admission; only semantic-admitted Sources use
them in the existing ordering key. This does not change ordering or thresholds.
`project_evidence_informational_completeness` is `not_assessed`. Both local/CLI
and portable rendering explicitly state this and summarize omission reasons.
This fixed diagnostic footer, like the existing selection footer, is outside the
character budget for selected sections/items. The prefix compiler is unchanged.

The long-document probe remains a functional failure: the inventory passage
(about 0.439 cosine) ranks above the expected fact (about 0.358). More precise
provenance does not recover that fact or certify informational completeness.
