# Root-cause query admission (0.5.0)

`Preflight.root_causes` remains a tuple of canonical `Memory` objects. It
contains only current root causes that pass the existing direct lexical or
FTS matching rule for the query. Multiple matches can be admitted together.
Admission is a query-selection decision, not verification that a proposition
is true. `Memory.epistemic_state` and its evidence links remain unchanged.

This intentionally narrows the pre-0.5.0 behavior: semantic similarity,
shared Evidence, an associated Attempt, and root-cause/lesson clusters no
longer independently admit a root cause. Other retrieval pools retain their
existing policies.

`Preflight.root_cause_retrieval` provides a `RootCauseRetrieval`:

- `policy_version`: `root-cause-query-v1`.
- `decisions`: immutable `RootCauseDecision` objects containing the unchanged
  `memory`, `decision` (`admitted` or `candidate`), observed `channels`,
  explanatory `reasons`, available `semantic_score`, and `conflicts_with` IDs.
- `complete` and `incomplete_reasons`: whether the configured channels were
  evaluated without unavailable channels, missing vector coverage, or limited
  results. FTS's existing 200-result admission limit is explicitly reported
  as `fts_shortlist_truncated` when reached with additional results.
- `abstained` and `abstention_reason`: complete search with no admitted root
  cause. An incomplete empty answer is not classified as abstention.

The existing full eligible semantic ranking is retained as **proposals**,
without a new score threshold or winner restriction. This can include
irrelevant memories: candidate presence is not evidence of relevance. A
view lists admitted memories in canonical order, then semantic proposals in
the existing ranking order, then remaining provenance/conflict proposals. A
consumer can inspect scores to explore candidates, but must not present them
as confirmed answers. Missing scores remain `None`, never fabricated zeros.

```python
result = brain.preflight(task)
for memory in result.root_causes:
    handle_admitted_match(memory)

report = result.root_cause_retrieval
if report is None:
    handle_unreported_policy()  # e.g. an older or directly constructed view
else:
    if not report.complete:
        handle_incomplete_search(report.incomplete_reasons)
    for decision in report.decisions:
        if decision.decision == "candidate":
            offer_for_review(decision)  # never an automatic LLM instruction
```

`root_cause_retrieval=None` preserves positional/direct construction of
`Preflight`. It means the admission policy was **not reported**, not that it
was evaluated successfully. Metadata alone does not count as admitted
experience in `Preflight.is_empty()`.

Open conflicts disclose both canonical participants, including a participant
of another kind. Such a participant is only a candidate in the root-cause
view unless it independently qualifies as an admitted root cause.
Superseded memories remain excluded. Candidate-only root conflicts stay in
the diagnostic decisions, with both participant objects and their
`conflicts_with` links. They do not populate `Preflight.open_conflicts` or
make `Preflight.is_empty()` false. Conflicts of admitted items remain visible
in `open_conflicts`, with both actual participants; this never resolves
which side is correct.

The CLI separates admitted root causes from uncorroborated candidates and
reports incomplete search or abstention. `context()` takes only admitted
root causes into LLM history. Its existing atomic budget accounting includes
the conflict marker in the item's cost: a root cause cannot fit while its
known contradiction is silently omitted. The marker names the other
participant; it does not promote that participant into LLM context.
