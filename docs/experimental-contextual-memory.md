# Experimental natural operational context

Opt-in extension, not a replacement for Engine query, document composition or the
explicit-tag Persistent Intelligence packet. No general comprehension, automatic
learning, authentication, semantic entailment or Aster fix is claimed.

`IntegrationAdapter.contextual_memory(principal, request, operational)` accepts:

```json
{"brain":"authorized-host-route","owner":"declared-owner","scope":"bound-scope",
 "task":"What should we check before exporting our calibration results?","budget":8192}
```

`tags` is optional and contains only independently known host assertions. Memory
IDs, record keys, categories and experience IDs are not inputs. Brain/owner/scope
and permissions still come from trusted host configuration; the request does not
discover identities or grant access. Exact request fields are validated; writes
and arbitrary paths are not supported. Response version is
`urdyn-contextual-memory-experimental-v2`. Existing interfaces stay unchanged.

Motherboard checks the operational binding and read policy before retrieval, uses
its existing hybrid query and contextual reviewed Neuron expansions, then reopens
through the Brain port before composing. Read-only archive selection never creates
an absent Neuron archive. SemanticEngine selects operational candidates from the
existing query results. It compares query tokens with the canonical JSON record's
**value**, avoiding common envelope words such as owner/schema. Lexical relevance
requires at least two shared tokens and query-token coverage >=0.25. Semantic-only
selection requires top cosine >=0.55 and a top-versus-second margin >=0.06. Ranking
score is lexical coverage + 0.2*cosine; maximum score wins across allowed query
expansions. These are frozen experimental heuristics, not calibrated probabilities.
Exact-trigger reviewed Neuron synonym expansion supplies relevance candidates,
not fact admission. Evidence/review/support checks remain mandatory afterward.

The existing operational composer performs currentness, expiry, withdrawal,
review, evidence and PI-01/PI-02 checks. A relevant record whose own conditions are
not established is retained as WARNING with `condition_issues`, without inventing
host tags from request words. Reviewed experiences also preserve support_issues,
review IDs and canonical inferred state. Missing review or invalid lifetime still
blocks experience reuse. Semantic query decision and relevance channel are exposed
separately from operational level and epistemic state.

Every current unexpired declared REQUIRED record in the authorized scope is
considered independently of ranking. Its relevance is not certified. If its guard
is unknown it becomes WARNING with `declared_required=true`; this preserves the
explicit constraint without claiming applicability. No inferred record creates a
REQUIRED rule. Applicable REQUIRED and operational warnings precede ordinary task relevance;
within a priority class direct relevance precedes record key. This can trade recall
against precision or budget: omissions and required_omitted are disclosed.

Budget counts complete JSON characters, not model tokens; whole-item admission
includes provenance and diagnostic fields. Informational completeness always stays
not_assessed. Retrieval channel completeness is not a claim that every useful fact
or constraint has been found. Existing query limits apply (up to 1,000 returned hits
per query, at most four expansions); current-record cap 10,000 is not a history scan
bound. This increment handles structured operational records, not arbitrary Source
documents or all unstructured Memory formats. Aster/document selector is untouched.

Neuron Experience/Adapter provide exact reviewed links and lifetime/current-support
checks; Neuron Intelligence remains a restricted literal-alias proposal facility
and optional proposal provider, not a generative reasoning service. Reads never
invoke proposal generation or auto-review. Actual corpus contributions and missing
semantic-only gains must be reported from measurements, not architecture names.

No independent qualification with an external model is implied by local tests
or an own-authored corpus.

See experimental-contextual-priority.md for the v2 composition policy, atomic canonical relations, compact completeness fields and authorized host observer. All warnings are no longer a single presentation tier.
