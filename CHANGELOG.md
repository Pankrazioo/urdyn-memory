# Changelog

## 0.7.1 — 2026-12-10

### License

- Urdyn is now released under the Functional Source License 1.1 with an Apache 2.0 future license
  (FSL-1.1-ALv2): free to use, copy and change, including inside a company for its own work, but
  not to offer as a competing commercial product or service. Two years after each version is
  released, that version is also available under the Apache License 2.0. Versions up to 0.7.0 were
  released under the Apache License 2.0 and remain so. The code is the same as 0.7.0.
- Backups record engine version 0.7.1; 0.7.1 restores archives written by 0.4.0 to 0.7.1.

## 0.7.0 — 2026-12-10

Bigger Brains: several projects share one Brain, each project holds up to 10,000 current
memories, and searches and writes no longer slow down as the Brain grows.

### Bigger Brains

- Several projects share one Brain: agents of each project write and read only that project's
  memories, and the same key can exist in two projects. A Brain holding the memories of one
  project used to refuse writes from any other.
- A project holds up to 10,000 current memories (the ceiling was 5,000 per Brain), and the ceiling
  counts only the project's own current memories: notes, documents and other projects no longer use
  it up (a Brain with more than 5,000 notes refused every agent write). At the ceiling, a new key is
  refused with `record_limit_reached`; changing an existing key still works. Searches see every
  current memory up to the ceiling: before, a project with more than 4,096 memories accepted writes
  and returned empty searches, and every revision of a memory used up room in that bound.
- Searches and writes no longer slow down with every memory added: the full integrity scan of the
  database runs again only when the file has changed (identity, schema and binding checks still run
  on every call), and memories are read in batches. With 600 agent memories in one project, one
  search went from 13.3 s to 0.5 s (1.2 s right after a write) on a 2-core CPU; the memories found
  are the same.
- Agent searches and writes no longer reread every memory of the project: a live view of the current
  memories is brought up to date from the memories recorded since the previous call. With 5,000
  memories in one project on a 2-core CPU, the first search of a new process takes 1.9 s, later
  searches 0.5 s and a write 0.4 s (1.1 s on a rotating disk, mostly the database waiting for the
  disk to confirm the write); with 10,000, searches take 0.9 s and writes 0.5 s (1.3 s on a rotating
  disk).
- The derived navigation index uses a write-ahead log and no longer waits for the disk on every
  commit. It is rebuilt from the memories, so a crash that loses its last commits only means a
  slower first search. Indexes written by 0.6.0 are read as they are and sealed again on the next
  write.

### Remote apps

- `urdyn serve` closes a connection that stays silent for 20 seconds (it was 60), so a client
  that sends a request a byte at a time holds one of the 32 request slots for less time.

### Package

- Backups record engine version 0.7.0; 0.7.0 restores archives written by 0.4.0 to 0.7.0.

## 0.6.0 — 2026-12-09

Urdyn in every AI: ChatGPT and Claude on the web, desktop and phone reach a Brain through a server
that makes them sign in, Claude Code installs Urdyn as a plugin, and more agents connect with one
command.

### Remote apps

- `urdyn serve` serves Brains over MCP Streamable HTTP, one endpoint per Brain
  (`PUBLIC-URL/NAME/mcp`), behind an OAuth 2.1 sign-in: protected resource metadata (RFC 9728),
  authorization server metadata (RFC 8414), client ID metadata documents and dynamic client
  registration (RFC 7591), the authorization code flow with PKCE S256 only, tokens bound to one Brain
  by `resource` (RFC 8707), `iss` in every authorization response (RFC 9207) and revocation
  (RFC 7009). The owner approves each app on a page that asks for the Urdyn password
  (`urdyn serve password`), and can approve it read-only. Access tokens last an hour; refresh tokens
  are replaced at each use and a replaced one presented again closes the connection. Only token hashes
  are stored. The server listens on 127.0.0.1; a tunnel or reverse proxy gives it its HTTPS address.
- `urdyn serve list`, `urdyn serve revoke ID` and `urdyn serve token NAME --brain NAME`: see and close
  connections, and create fixed bearer tokens for clients that send a header.
- Memories an app writes are signed with its name (`chatgpt`, `claude`) and belong to the same project
  as the local agents' memories.
- Checked with the official MCP Python SDK 2.3 client: 29 of 29 checks (sign-in discovered from the
  401 challenge, registration, approval, PKCE, refresh, static token, both handshakes). Not yet
  checked against the ChatGPT and Claude apps themselves. See `docs/remote.md`.

### Agents

- Every tool has a title and behaviour hints (`readOnlyHint`, `destructiveHint`, `idempotentHint`,
  `openWorldHint`), which apps use to decide when to ask the user before a call.
- Claude Code plugin and marketplace in the repository (`/plugin marketplace add
  Pankrazioo/urdyn-memory`, then `/plugin install urdyn@urdyn-memory`): the MCP server, the
  session-start brief and a skill on when to search and when to save.
- `urdyn connect gemini` (Gemini CLI) and `urdyn connect opencode`. `docs/integrations.md` covers each
  client, Hermes Agent and OpenClaw included.

### Package

- The project links on PyPI point to the GitHub repository `Pankrazioo/urdyn-memory`.
- The command is also installed as `urdyn-memory`, the package name, so `uvx urdyn-memory mcp`
  works; `server.json` describes the MCP server for the MCP Registry, and `llms.txt` links
  work outside the repository.

### Faster EmbeddingGemma

- New EmbeddingGemma indexes use the same weights in a file that runs in int8 on the CPU
  (`Pankrazio/embeddinggemma-300m-int8-mobile`, pinned revision and SHA-256). On a 2-thread CPU
  without AVX: peak memory 1,496 -> 752 MiB, one query 445 -> 114 ms, encoding 223 -> 143 ms per
  text; the work Brain delivers the same 123 of 140 key records. See `docs/semantic-models.md`.
- Brains indexed with the original file keep working with it; `urdyn semantic setup` rebuilds them
  with the new one, and now also encodes again the windows of the records agents wrote through
  `urdyn mcp` or `urdyn serve`: search ignores windows of another model, so before this they were
  no longer found by meaning after a model change.
- ONNX Runtime telemetry is switched off before any session is created.

## 0.5.1 — 2026-12-05

Agents and backups, after testing Claude Code, Codex and Antigravity CLI working on one project
through one Brain: connect each client once, agents correct each other's memories, and every
session starts with the rules in force.

### Agents over MCP

- Refused calls say what is wrong: a stable `error` code, the `field` and a fixed `hint`
  (`missing_argument`, `invalid_argument`, `revision_conflict`, ...), never an argument value or
  internal detail. Every `memory_write` field has a description. See `docs/mcp.md`.
  `memory_search` and `memory_context` also accept `query` for their text, the name agents try first.
- `urdyn mcp` sends agents a slim packet: memories, notes and passages with the ids needed for
  follow-up calls; retrieval diagnostics stay on the host (`--diagnostics` sends them). Selection is
  unchanged. Over 24 tasks on a real work Brain the median packet goes from 6,362 to 2,379 characters
  (records only) and from 10,647 to 6,418 (with documents).
- `urdyn connect CLIENT` connects Claude Code, Codex, Antigravity CLI, Cursor or Claude Desktop once:
  each session then uses the Brain of its folder, a Brain inside the project or one chosen with
  `urdyn link FOLDER --brain DIR`; other folders get no memory tools. `--brain` ties a client to one
  Brain. It shows a diff first, changes files only with `--apply`, keeps a backup and touches only
  Urdyn's entries. `urdyn disconnect` reverses it.
- Session hook for Claude Code and Codex: `urdyn hook session-start` gives each new or compacted
  session a short brief of its folder's Brain (rules and corrections in force, open tasks, recent
  decisions and results, areas).
- An agent can correct or complete another agent's memory (`relation_kind` `corrects` or
  `completes`) without overwriting it: the original keeps its author and is marked `corrected_by` /
  `completed_by`, the replacement travels with it, and the overview stops listing it.

### Backup

- A Brain inside a project directory can be backed up and restored: only `.urdyn/` is archived and
  replaced; project files are never moved, read or rewritten. The previous Brain is kept next to the
  directory. A running dev watcher or an open SQLite journal refuses the backup with a clear message.
- Archives written by 0.4.0, 0.5.0 and 0.5.1 restore.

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
