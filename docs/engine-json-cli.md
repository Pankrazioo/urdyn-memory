# Engine JSON CLI and canonical Brain transport

Contract **`engine-cli-v1`**, accessed through the installed `urdyn json` command.
Existing human commands and `urdyn documents` (`document-consultation-v1`) are
unchanged. No LLM, service, model download or AI agent is needed for the base path.

## Bind every operation explicitly

`urdyn json OPERATION --brain-path PATH --brain-id EXPECTED_ID` opens only that
location and verifies both manifest/store identity and the expected binding. No
discovery, fallback, watcher supervision or project inference occurs. Creation is
the exception: `create --brain-path PATH [--profile general]` generates and returns
the canonical ID; an input `--brain-id` is refused. `backup-inspect` targets an
explicit `--archive FILE` and expected `--brain-id`, without opening a live Brain.

Creation uses `Urdyn.create`: an explicitly selected, uninitialized project
directory may already exist; existing Brain creation is refused. Transport
`backup-restore` requires a **new destination path**, including refusal of an
existing empty directory. This narrower CLI precondition prevents implicit
replacement or merge. Existing Python backup repair APIs retain their contracts.

Payload is supplied with `--input-json JSON` or `--input FILE`; never both.
Files are preferable for private content, which would otherwise appear in process
arguments. The Engine does not print payloads, canonical content, archive paths
or exception details in diagnostic errors. Requested success data can of course
contain private canonical content: callers own storage and access to that output.

## Operation map and payloads

| Operation | Payload / public API |
|---|---|
| `create` | no payload; `Urdyn.create(path, profile)` |
| `open`, `status` | no payload; verified open; status includes public state/history counts, semantic and search-index state |
| `remember` | `content` required; optional `kind`, `epistemic_state`, `supersedes`, `evidence_ids`, `supporting_evidence_ids`; `Urdyn.remember` |
| `query` | `text` required; optional `kinds`, `limit`, `include_history`; unmodified `Urdyn.query` |
| `state`, `history` | optional `kind`; public state/timeline |
| `evidence-add` | `content` required, optional `kind` |
| `evidence-get` | `evidence_id` required |
| `conflict-add` | `memory_id_a`, `memory_id_b` required; IDs resolved through public timeline before `record_conflict` |
| `conflicts` | optional boolean `open_only` |
| `attempt` | `task`, `approach`, `outcome`; optional `evidence_ids` |
| `preflight`, `context` | `task`; context optionally `budget` |
| `seed` | explicit `paths` array; no discovery |
| `sources`, `skills` | no payload; complete public models |
| `search-index-rebuild` | no payload; explicit public FTS rebuild, not semantic setup |
| `backup-create` | no payload; explicit `--archive FILE` outside Brain |
| `backup-inspect`, `backup-restore` | no payload; explicit `--archive FILE`, expected Brain identity |

Unknown payload fields and wrong JSON types are rejected. Kind/state validation,
Evidence support, idempotence, supersession, conflict semantics and ranking all
belong to Core, not a second CLI model. Supported Memory kinds are note, decision,
lesson, root_cause, pending, question, invariant, environment and invalidation.
Verified memories require explicit qualifying supporting Evidence, exactly as in
the Python API. Historical revisions stay in history and never silently replace
the current state. Source documents and Attempts are not extra Memory kinds.

## JSON contract and errors

Each data operation writes one JSON object on stdout, without human preambles:

```json
{"contract_version":"engine-cli-v1","operation":"state","ok":true,"brain_id":"EXPECTED_ID","data":[]}
```

Errors have `ok:false` and `error:{code,message}`; messages are fixed diagnostics,
not formatted exceptions containing user data. Explicit `--help` is human help
outside this data protocol. Exit codes:

| Exit | Code |
|---:|---|
| 0 | success, including an empty or incomplete query result |
| 2 | `invalid_input`, `response_too_large` |
| 3 | `identity_mismatch` (binding or manifest/store; never empty success) |
| 4 | `not_found` (explicit location or canonical lookup) |
| 5 | `destination_conflict` (already initialized Brain or existing restore path) |
| 6 | `storage_error` (I/O/storage failure; no automatic repair) |
| 7 | `archive_invalid` (corrupt, incomplete or incompatible archive) |
| 8 | `operation_refused` (backup policy or existing recovery state) |

Input is capped at 1 MiB. Successful JSON responses are staged incrementally in
a temporary file, capped at 64 MiB of UTF-8 JSON, before stdout publication;
oversize is an explicit error rather than clipped JSON. This bounds output
serialization, not the memory of public state/history results already collected.
No response is guaranteed after process termination or an unwritable output pipe.
A failed response after a write does not imply the canonical operation was rolled
back; use the existing Core idempotence contract rather than blindly retrying
non-idempotent Evidence/Attempt creation.

`query` returns the original `general-query-v1` data in `data`, including channels,
availability, truncation, history, provenance, conflicts, admission and candidate
decisions. Zero hits, technically incomplete search, unavailable semantic channel
and wrong identity are distinct. Without a configured/cached backend the lexical
and FTS path works; empty incomplete searches do not become complete abstentions.
Informational completeness remains `not_assessed`, independently of technical
`search_complete`. No optional semantic dependency is needed by a base install.

## Reproducible offline cycle

```bash
urdyn json create --brain-path /tmp/new-brain-a > /tmp/created.json
ID=$(python -c 'import json; print(json.load(open("/tmp/created.json"))["brain_id"])')
urdyn json open --brain-path /tmp/new-brain-a --brain-id "$ID"
urdyn json remember --brain-path /tmp/new-brain-a --brain-id "$ID" \
  --input-json '{"content":"Orion runtime requires Python313","kind":"environment"}'
urdyn json query --brain-path /tmp/new-brain-a --brain-id "$ID" \
  --input-json '{"text":"Orion runtime","include_history":true}'
urdyn json backup-create --brain-path /tmp/new-brain-a --brain-id "$ID" --archive /tmp/brain-a.zip
urdyn json backup-inspect --brain-id "$ID" --archive /tmp/brain-a.zip
urdyn json backup-restore --brain-path /tmp/new-restored-brain --brain-id "$ID" --archive /tmp/brain-a.zip
```

Run the final commands using the second installation's console executable to
exercise transport. The complete stdlib/subprocess consumer is
`examples/engine_json_transport_client.py`: supply `--cli-a`, `--cli-b`,
`--python-b` and a new `--root` directory. It does not import private Engine
modules and clears PYTHONPATH. It checks all nine kinds, Evidence, history,
supersession, Source observations, conflicts, exact canonical file hashes,
query equality and failure/recovery paths. Synthetic fixture file removal before
backup is explicit in the example, not automatic behaviour of the backup API.

Public Python equivalents remain:

```python
from urdyn import Urdyn
from urdyn.backup import create_backup, inspect_backup, restore_backup
import json

brain = Urdyn.open('/absolute/path/to/brain')
result = brain.query('Orion runtime', include_history=True)
create_backup(brain.path, '/absolute/path/to/brain.zip')
metadata = json.loads(inspect_backup('/absolute/path/to/brain.zip'))
assert metadata['brain_id'] == brain.urdyn_id
restore_backup('/absolute/path/to/new-location', '/absolute/path/to/brain.zip')
```

## Backup scope, consistency and limits

The existing `urdyn.backup` archive format v1, file hashes, compatibility check
(`urdyn_memory` currently `0.4.0`), canonical schema and restore algorithm are
unchanged. Package version and archive compatibility identifier are distinct.
The only Python API addition is `brain_id`/`profile` in the JSON diagnostic result
of `inspect_backup`, read from the fully validated canonical Brain, without
changing archive members or metadata. Existing result fields remain.

The CLI inspects/restores a private bounded copy of the input archive so that a
caller replacing the original file cannot change the already checked identity
between inspection and activation. Destination preconditions share the existing
lifecycle lock set with restore. Backup creation verifies identity under the same
source lifecycle lock. No lock or authorization scheme replaces the Engine's.

Canonical roots containing live project files, symlinks or SQLite sidecars are
refused by existing backup policy. The CLI never silently removes them. Archive
output must be outside the Brain. Read [backup-and-recovery.md](backup-and-recovery.md)
for exact supported members, staging, rollback and interrupted-creation recovery.

Restore does not transport a semantic index or model. FTS content in the canonical
DB and explicit `search-index-rebuild` follow the existing derived-index contract;
semantic setup remains a separate opt-in operation. Recovery is available through
the existing public Python `recover_interrupted_restore` and `recover_creation`
APIs. Interrupted or ambiguous staging is not automatically discarded by this CLI.
Before activation, recovery may restore the prior root; after activation, recovery
validates the activated Brain while prior data remains in rollback. Filesystem
rename/fsync tests are not a guarantee against power loss or all filesystems.

This is local identity verification, not multiuser authentication or data merging.
The known automatic-document composition failure remains open. No Android, MCP,
new semantic adapter or final cross-platform Engine certification is implied.
