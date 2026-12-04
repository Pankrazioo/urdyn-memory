# Contextual utility priority — experimental natural context v2

Motherboard coordinates the existing authorized retrieval and operational composer.
Canonical Engine, MiniLM ranking, Brain format and explicit-tag PI v1 remain
unchanged. Natural context now returns urdyn-contextual-memory-experimental-v2.
No new Adapter, profile store or learned priority model is introduced.

The policy separates interpretation from presentation. REQUIRED/WARNING/ADVISORY,
origin, epistemic state, conditions, support issues and provenance do not change
merely to make an item fit. Presentation uses three explicit stages:

1. Applicable explicit REQUIRED constraints.
2. Operational warnings: explicit required constraints with unresolved applicability,
   necessary support issues, and action-related conditions/conflicts on decisions,
   procedures, experiences, constraints, activities or tools.
3. Other admitted task information competes by the existing relevance score, with
   owner declaration/review only as a deterministic tie-break. Observations
   remain distinct and do not receive the confirmation tie-break. No fixed category ladder
   places every experience, decision or hypothesis ahead of another. A highly
   relevant hypothesis can win, but remains inferred WARNING; a lower-relevance
   hypothesis does not automatically displace a current relevant decision.

This is not a weighted sum of importance, urgency and certainty. Importance is only
explicit for owner-authorized scope constraints; otherwise it is not asserted.
Confirmed personal declarations are identified separately from observed use.
Neither similarity, usage counts, repeated behavior nor silence confirms a personal
preference. Profiles enter by task relevance like other canonical records. No
priority learning or canonical fact promotion occurs during a read.

Canonical conflict/support links between admitted items form presentation units
when an operational obligation is involved. No text similarity creates a link.
Reserve self-contained applicable REQUIRED members across all units first, then
operational WARNING members across all units. Only then try optional complements
of each unit together. An accessory linked to one rule cannot displace another
fit-capable independent REQUIRED. If an essential member could not fit, no optional
member of that unit is emitted. Full diagnostics stay intact on essential members. An unqualified
ADVISORY action is not emitted alone as a partial relational unit. Missing essentials
and incomplete units set context_insufficient. This is conservative disclosure,
not a proof that any admitted action is safe.

Natural-v2 decisions/procedures with explicit necessary support_ids also carry
support warnings even when the premise is outside the relevance shortlist. An
already-unavailable premise is disclosed as unavailable (no history contents pulled);
a new reentrant change still fails closed. Experiences keep their stricter existing
review/lifetime gate: invalid supports exclude them. PI v1 behavior is preserved.

New packet fields are compact, within the same character budget:

- composition_complete: no admitted candidate lost for budget; not total knowledge.
- essential_omitted: applicable REQUIRED and operational warnings lost for budget.
- context_insufficient: such loss, partial relational unit, or unavailable necessary
  support in a selected action. False does not establish applicability or truth.

omitted, required_omitted and truncated retain distinct counts. search_complete
continues to describe retrieval, not composition. informational_completeness stays
not_assessed. Whole Evidence and warning metadata are never stripped to fit.

For detailed observability the trusted host may pass keyword observer=callable to
Motherboard.contextual_memory or IntegrationAdapter.contextual_memory. It is not
an accepted untrusted JSON request field. The authorized-scope trace includes
current operational IDs, initial retrieval presence, pre-budget admission, outcome
(selected/excluded/budget), reason, category/version, level, separate dimensions,
canonical relations and unit completeness. Policy contextual-utility-v2 adds
tie_break_basis: owner_declaration, reviewed_experience or unconfirmed. Observed
and inferred records share the unconfirmed tie class; reliability still distinguishes
their origins and Evidence. Review is not owner confirmation or factual promotion. Unsupported/stale initial records are
counted without disclosing their IDs. No full private value text is copied to the
trace. The trace is outside the agent's packet budget; hosts must account for their
own logging/prompt budgets and avoid exposing it to other callers.

The observer receives a detached copy. Callbacks are trusted host code, not a sandbox
or access grant. Revalidation follows the callback: an API failure means no final
packet was delivered, even if a preliminary trace was observed. Scope/policy failure
emits no trace. Cooperative canonical locks do not isolate hostile SQL writers.

The policy uses dictionary/union-find canonical grouping and sorting, not all-pairs
semantic comparisons. It is opt-in through the experimental natural endpoint. The
prior explicit PI endpoint and its qualified contracts remain intact. The old external-reader
launcher pins old Source hashes and will deliberately refuse new Source: do not edit
its frozen handoff/results to bypass that guard. New reader handoffs require a new
artifact when authorized.

Reservations are deterministic, not an optimal knapsack solver: a genuinely
insufficient budget can still omit obligations. Incomplete groups and missing
essentials remain explicit. This closure does not imply independent approval.

Stabilization: natural-v2 support validation now covers tool, activity and constraint
records as well as decisions/procedures. A known obsolete/revoked/expired premise
is reported inline as WARNING, with explicit support provenance. A declared REQUIRED
with unresolved support increments unresolved_required and is never marked satisfied.
Current supports that change during assembly still fail closed; reviewed experiences
with invalid lifetime support remain excluded. Explicit PI v1 is unchanged.
