# Attempt outcomes in compiled context

An Attempt records what happened, not a recommended instruction. Its outcome
is distinct from a Memory's `epistemic_state` and from `ContextItem.authority`.

Standalone Attempt items carry `ContextItem.outcome`. When an Attempt is
absorbed into a root cause's provenance, its ID remains in `provenance` and
its outcome is retained in `provenance_outcomes`, an ordered tuple of
`(attempt_id, outcome)` pairs. Absorption still avoids duplicating the
Attempt's task and approach as a separate history item.

Local and portable rendering explicitly label the outcome. Failed attempts
also say `not a recommendation`; succeeded and partial outcomes retain their
own values. Old directly constructed items can omit the new fields: their
outcomes are shown as `unreported`, never inferred as failed or succeeded.

These labels are included in the same rendering used to calculate the
character budget. The item, its outcome and any provenance outcome labels
fit together or are omitted together. No canonical record is changed, and
the existing selection of known failures and validation evidence is unchanged.
