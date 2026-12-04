# Explicit Brain routing (0.5.0)

`BrainBinding(brain_id, path)` records an expected canonical identity and location.
`BrainRouter({"explicit-key": binding}).resolve("explicit-key", handle=None)`
opens only that registered path and verifies actual Brain identity. Keys are exact
caller-supplied identifiers, never inferred from query/project text. The mapping
is copied; unknown identifiers, missing/incompatible Brain storage or identity
mismatch raise BrainRoutingError without fallback.

An optional existing Urdyn handle must have the registered identity, canonical
path and actual profile; reopening validates storage before accepting the handle.
Every subsequent query retains the core lifecycle/identity guards. A same-Brain
restore is allowed; replacement by another Brain is refused. Caller maps are an
explicit local allowlist, not a multiuser authentication or authorization system.
This does not isolate content already mixed inside one Brain. Routing never
merges results or silently searches another Brain.
