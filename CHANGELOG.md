# Changelog

## 0.5.0 — 2026-12-04

First release after 0.4.0: explicit Brain lifecycle, verified backups, versioned JSON interfaces,
semantic retrieval with automatic model choice, the Motherboard user profile, agent memory and
`urdyn mcp` for any MCP client. The package was built offline from a clean tree and qualified in an
empty environment (create, remember, recall, seed, context, MCP handshake, search and write).

### Public Engine interfaces

- General Memory query (`general-query-v1`) with explicit channel availability and completeness.
- Verifiable document consultation (`document-consultation-v1`) and exact canonical passage reads.
- Versioned JSON CLI (`engine-cli-v1`), explicit Brain binding and canonical backup/inspect/restore transport.
- Automatic document composition remains heuristic; the known long-document omission is not resolved.
- `urdyn recall` keeps exact substring matches first; when there are none it falls back to the ranked general
  query, so a natural question ("quando arriva il pane") finds the memory it is about instead of nothing.

### Storage lifecycle

- Explicit Brain lifecycle: `Urdyn.create` / `urdyn create` creates a Brain, also in a non-empty project;
  `init` creates only in an absent or empty directory and otherwise re-opens; `open` never creates or migrates.
  A non-empty directory without a Brain is refused with `UrdynNotFoundError` naming the remedy.
- Creation and restore publish through staging and rename, with `fsync`; interrupted creation is recovered
  explicitly with `Urdyn.recover_creation`.
- Typed, truthful errors: `UrdynStorageUnavailableError`, `UrdynStorageCorruptError`, `UrdynStorageSchemaError`
  (subclasses of `UrdynStorageError`). SQLite and OS errors during store creation are reported as
  `UrdynStorageError` with the original exception as `__cause__`.
- Every operation runs a read-only storage verification (schema, identity, integrity) and is serialized by a
  per-Brain lifecycle lock; lock files live in a self-ignoring `.urdyn-locks/` directory next to the Brain. Paths
  that are not valid UTF-8 are supported.
- Canonical Brain identity: new stores are bound to the manifest's identity (additive, schema version unchanged);
  a store bound to another identity is refused. Stores written by 0.1.0–0.4.0 open unchanged (legacy-unbound).
- Git protection of `.urdyn/` is verified with Git before creating or restoring a Brain.

### Backup and restore

- New `urdyn.backup`: `create_backup`, `inspect_backup`, `restore_backup`, `recover_interrupted_restore` — verified
  archives, staged restore by rename with retained rollback and explicit recovery; identity checks.
- Archives record the engine version that wrote them (`0.5.0`); archives written by 0.4.0 still restore, archives
  from an unknown engine are refused. `inspect_backup` reports the archive's writer version.
- Known limit: `create_backup` accepts only a Brain directory (`.urdyn/` and `.gitignore`); a Brain sharing its
  directory with project files, or holding watcher state, is refused.

### Full-text search index

- New diagnostic `Urdyn.search_index_state()` / `urdyn search-index status` (`missing`, `usable`, `invalid`,
  `unchecked`, plus FTS5 runtime support) and explicit, transactional, validated-before-commit rebuild
  `Urdyn.rebuild_search_index()` / `urdyn search-index rebuild`. `SearchIndexState` is exported.
- New `urdyn.maintenance`: recovers a Brain refused only because its FTS5 index is damaged, with a verified safety
  copy first.
- Opening and reading never repair the index; `Preflight`, `GuardResult` and `CompiledContext` report the index used
  in a new `search_index` field. `urdyn status` prints a `Search index:` line.

### Semantic retrieval

- Public `SemanticBackend` protocol and `SemanticBackendIdentity` for external embedding backends.
- Numeric contract for embeddings (finite values, expected width, robust normalization); indexes written by 0.4.0
  (`"l2"`) are refused and rebuilt, never mixed.
- Verifiable representation identity recorded with each index.
- Inference runs outside the lifecycle lock; refreshes and `semantic setup` publish atomically and only for the state
  they were computed from. Each call reports its own semantic outcome.

### Memory for AI agents (Motherboard and local MCP bridge)

- `urdyn mcp`: serves a Brain to any MCP client over stdio (Claude Code, Claude Desktop, Codex, Cursor); see
  `docs/mcp.md`. The client is not confined: the grant limits what the tools do, not the client process.
- Agents see the memories you save yourself: `memory_search` packets carry `notes` (memories recorded with
  `urdyn remember`/`learn` or the Python API, matched by words or by meaning above the calibrated floor), and
  `memory_read` reads them. `urdyn recall` and the other listings show agent records as text with key and author.
- Local MCP bridge with host-bound project and permissions: `memory_overview` (map of the Brain for a new
  session), `memory_search` / `memory_context` (records and document passages in one budgeted packet),
  `memory_read`, `document_read` (reads more of a document around a delivered passage, with fresh authorization
  and currency checks) and `memory_write` (attributed, unverified agent claims).
- `memory_write` accepts `cues`: questions the memory answers, everyday or dialect wording, English and other
  names. Measured with cues written blind from the records alone: key records delivered 104 -> 113 (MiniLM) and
  116 -> 123 (EmbeddingGemma) of 140 requests; records never found 14 -> 4.
- Motherboard profile per user or organization: owner-declared entities, aliases and links decide which lexical
  matches count (same entity, related, different), outside the Brains.
- Documents arrive as a results page (`p4-results-v1`): the best passage whole, then pointers with a short
  excerpt that the agent opens with `document_read`; Source admission is widened by BM25 and similarity. End to end
  (blind-judged exam of 24 tasks, 115 facts): 78/76 -> 98/96 facts, 0 hallucinations. Two whole passages
  (`p4-results-v2`, available) and an answer guide in the tool descriptions scored 94/89 vs 97/96 in one blind
  batch and are not the default.
- Record packets: `compact` stays the agent default. A `lean` format (agent-facing fields, rank order, up to 12
  records) is available and delivers more key records in the benches, but scored 88/88 vs 94/93 exam facts in one
  blind batch; the cause is open.

### Semantic models

- Second calibrated encoder family: EmbeddingGemma-300m (int8 ONNX, pinned revision and digests), alongside MiniLM.
  Indexes record their family and are always read with it.
- `URDYN_SEMANTIC_MODEL=auto` (default) picks EmbeddingGemma when building the index is estimated to fit 10 minutes
  on the machine, MiniLM otherwise; `minilm` and `embeddinggemma` select one explicitly. See
  `docs/semantic-models.md`, including the Gemma Terms of Use notice. Urdyn does not ship model weights.
- Encoders run on an accelerator when ONNX Runtime offers one (CUDA, CoreML, DirectML, OpenVINO, QNN), with CPU
  fallback if it fails to start; `URDYN_SEMANTIC_ACCELERATOR=off` forces the CPU. The provider is part of the index
  identity, so an index built on one is rebuilt, never mixed, on the other.

### Compatibility

- Development-era Cortex stores (schemas 1–6, never released) are refused with no change, instead of being migrated
  implicitly. See `docs/compatibility.md`.

## 0.4.0

Last release on PyPI.
