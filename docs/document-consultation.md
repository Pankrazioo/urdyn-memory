# Verifiable document consultation

Contract **`document-consultation-v1`** observes one existing `context()` call.
It does not improve retrieval, admission, ranking or automatic selection. Known
composition failures remain failures even when an excluded fact is now readable.

## Python API

```python
from urdyn import Urdyn, DocumentReference

brain = Urdyn.open('/absolute/path/to/brain')
expected_id = brain.urdyn_id  # preferably supplied by the caller's fixed binding
capture = brain.inspect_documents('backup archive', brain_id=expected_id, budget=4000)
page = capture.page(limit=100)
while True:
    for row in page['rows']:
        if not row['trace']['selected']:
            ref = DocumentReference.from_dict(row['reference'])
            print(row['trace']['reason'], brain.read_document(ref).text)
    if page['next_offset'] is None:
        break
    page = capture.page(offset=page['next_offset'], limit=100)
```

`inspect_documents(task, *, brain_id, budget=4000) -> DocumentInspection` invokes
`context()` once. Its immutable result retains the unchanged `CompiledContext`,
the admitted passage trace, observation provenance, and raw channel hits retained
during that same operation. Page calls and canonical reads never rerun retrieval.
`Urdyn.query()` remains a Memory query; Sources and chunks do not become Memory
kinds, verified beliefs or execution authority through consultation.

### Stages, scores and positions

- `capture.context` is the ordinary automatic context, including its defects.
- `capture.candidates` and `page(collection='candidates')` expose the considered
  passage queue from admitted Sources. `admitted=True` means entry in that queue,
  not that each passage independently passed a semantic floor. The trace retains
  admission channels, weighted lexical overlap, observed semantic score,
  `position`, `selected`, legacy `sufficient` and omission `reason`.
- `page(collection='retrieval_hits')` separately exposes retained FTS Source-
  observation hits and semantic chunk hits, including hits which did not lead to
  Source admission. `channel_position` belongs to that channel. It is not fused
  with `position`, which is the original merged, admitted passage-queue position.
  `source_admitted` and `admitted_via_channel` describe actual channel decisions.
  Semantic hits also expose `passage_considered` and `passage_selected`, read
  directly from queue membership and trace; these fields are null for FTS hits
  whose unit is an observation rather than an individual passage.
  Lexical admission is not invented as another ranked retrieval stream.
- FTS numeric scores were not retained by the original pipeline and are `null`.
  Absent semantic scores remain `null`; an observed `0.0` remains zero. A raw hit
  whose canonical relationship is unavailable retains its entity ID with a null
  reference, rather than fabricated provenance.

Reasons remain `selected`, `query_token_coverage`, `duplicate_text` and `budget`.
An exclusion never proves irrelevance. `sufficient` means retained for the budget
scan, not informational sufficiency. Every omitted trace is accessible by paging;
the full context trace is not repeated unbounded inside each page. `counts`,
`total`, `next_offset` and `page_truncated` make partial output explicit.

## Canonical references and history

`DocumentReference` includes explicit Brain, Source, Evidence, observation and
chunk identity, observation digest, exact character interval and chunking version.
Observation ID equals Evidence ID, as in the existing model; no new canonical
entity is introduced. Chunk ID remains `evidence_id#N`. A whole-observation
reference has all chunk/interval fields null.

`read_document(reference, *, allow_history=False) -> DocumentRead` validates Brain,
Source/observation relationship, digest, chunk index/count and exact interval.
The result is an exact slice of canonical Evidence, with path, observation,
timestamp, current/historical flag and current observation ID. No live project
file is read. Python callers can also use the existing `get_evidence()` API.

`read_document_source(reference, *, offset=0, limit=4096, allow_history=False)` pages
the full observation named by a validated reference, including a chunk reference.
Offsets count Unicode characters; `observation.size_bytes` counts UTF-8 bytes.

After `seed()` records a change, old references require explicit
`allow_history=True`. They return the original historical text, never the current
replacement. A file change not yet recorded does not change canonical currency.
Candidate `observation_is_current_at_capture` is distinct from read-time
`observation_is_current`. Source history and Evidence are read in one transaction
under the existing lifecycle guard.

Wrong Brain references fail. Existing identity/path guards and `BrainRouter`
bindings remain available; this surface is not multiuser authentication or
dynamic authorization and does not retroactively isolate mixed Brain content.

## Public CLI JSON

The installed `urdyn` command uses explicit path and expected Brain identity,
without discovery or watcher supervision:

```bash
urdyn documents inspect 'backup archive' \
  --brain-path /absolute/path/to/brain --brain-id EXPECTED_ID \
  --budget 4000 --limit 100 --snapshot-out /tmp/capture.json

urdyn documents page --brain-path /absolute/path/to/brain --brain-id EXPECTED_ID \
  --snapshot /tmp/capture.json --offset 100 --limit 100

# REFERENCE_JSON is json.dumps(row['reference']) from a returned candidate or hit.
urdyn documents read --brain-path /absolute/path/to/brain --brain-id EXPECTED_ID \
  --reference-json "$REFERENCE_JSON"

urdyn documents source --brain-path /absolute/path/to/brain --brain-id EXPECTED_ID \
  --reference-json "$REFERENCE_JSON" --offset 0 --limit 4096
```

`read` and `source` accept `--allow-history`. `inspect` and `page` accept
`--collection candidates|retrieval_hits`. Every data operation emits one JSON
object on stdout, including errors. No consumer parses human output or imports
private modules. Explicit `--help` remains human CLI help outside this protocol.

```json
{"contract_version":"document-consultation-v1","ok":false,"error":{"code":"not_current","message":"Observation is historical; allow_history=True required"}}
```

Success has `ok:true` and `data`.

| Exit | Error code |
|---:|---|
| 0 | Success |
| 2 | `invalid_argument`, `invalid_reference`, `invalid_snapshot`, `response_too_large` |
| 3 | `wrong_brain` |
| 4 | `not_found` |
| 5 | `not_current` |
| 6 | `storage_error`, including unreadable paths and failed exports |

`--snapshot-out` exclusively creates a caller-requested JSON export; existing
files are not overwritten. This is a transient derived result, not a canonical
database, index or Engine-managed archive. The export contains potentially private
context and metadata. `page` uses that exact capture without inference and checks
the explicit Brain. Snapshots are not signed attestations: loaded pages declare
`snapshot_authenticated:false`. Canonical reads independently validate references
and never trust text or scores from a modified snapshot. Python equivalent:
`DocumentInspection.from_dict(capture.to_dict())`.

## Limits and completeness

- Pages contain 1–200 rows, default 100. Offset starts at zero. Captures retain all
  considered traces; pagination bounds output, not retrieval. Continue CLI paging
  from a saved capture; another `inspect` is explicitly another operation.
- Inspect budget is 1–1,000,000 characters, excluding bool. Existing `context()`
  behavior is unchanged. Source pages contain 1–16,384 characters. A direct whole-
  observation read exceeding that bound fails and requires source pagination.
  Chunk reads remain exact; no text is silently clipped.
- CLI snapshots are capped at 64 MiB; reference JSON at 16,384 characters. Oversize
  exports count actual UTF-8 output bytes incrementally and stop at the limit.
  Export uses a same-directory 0600 temporary file, removed on failure, and
  publishes only a complete snapshot via exclusive, no-overwrite hard link.
  Filesystems without hard-link support return a storage error without publishing.
- Snapshot import validates nested field shapes and types before construction.
  JSON value depth greater than 32 (root depth zero) is rejected as
  `invalid_snapshot`, exit 2, before recursive conversion/serialization. Valid
  existing v1 snapshots retain the same JSON schema; no authentication is added.
- The original FTS admission bound remains 200. Reaching it reports possible
  truncation, not proven exhaustion. Semantic availability and coverage remain in
  the captured retrieval state. Only signals retained by this operation are
  exposed, not an invented exhaustive account of internal search steps.
- `retrieval_exhaustiveness` and `informational_completeness` are `not_assessed`;
  `search_complete` is null here. Ready indexes, empty pages or complete pagination
  do not prove that enough information was delivered to answer the question.

Executable public API and subprocess example:

```bash
python examples/document_consultation_client.py --root /tmp/new-document-demo --cli urdyn
```

It demonstrates Memory query → limited automatic context → candidates → excluded
passage → canonical source, and checks that consultability has not changed which
passage the automatic context delivered.
