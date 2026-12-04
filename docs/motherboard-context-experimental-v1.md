# Motherboard context (experimental v1)

Status: experimental, opt-in retrieval profile `integrated_context`.
Default profiles and stored Brains are unchanged.

## Problem

`retrieval_navigation.compose` admits a candidate when it shares words with the
request, when MiniLM scores it as similar, or when a declared edge reaches it.
None of these signals knows *what the words refer to for this user*. In the
installed closure comparison (dev13 vs `0bdaa85`, reproduced 2026-12-01 with
identical per-query results) the current candidate delivers 10/11 expected
items with 6 extras:

- 4 extras share words with the request but describe a different referent
  (a tabletop *model* of the telescope, a *training simulator* with a demo radio);
- 2 extras are declared motivations reached through `motivated_by` when the
  request did not ask for a reason;
- 1 omission is an Italian paraphrase of an English record with no seed.

Earlier experiments are not repeated here: rank-only selection and the
logistic passage ranker traded precision for recall and
deliberately used no entity identifiers; reviewed synonym associations exist
per Brain (`NeuronExperience`) but are not used by project context.

## Design

### One Motherboard profile, outside the Brains

A user or an organization has exactly one profile (`MotherboardProfile`, one
SQLite file under the Motherboard root, never inside a Brain). It holds the
*base* only: who the subject is and the entities of their world (people,
devices, projects, places, systems, terms) with names and multilingual aliases.
It does not copy Brain contents. There may be many Brains; all share it.

Every entity and alias carries provenance and a status:

- `confirmed`: declared by the owner (introduction, later dialogue in the
  desktop/mobile apps) or a reviewed proposal;
- `proposed`: learned from a memory (Brain id, memory id, content digest);
  usable only to produce *uncertain* outcomes, never an exclusion;
- `rejected`: kept for audit, never used.

### Entity view of each Brain

The Brain-side component is a derived, rebuildable view: for each current
record, the profile entities it mentions (declared `organization.entities`
plus longest-match alias resolution over the canonical value). v1 computes it
per request from the authorized pool; a persisted per-Brain index keyed by
revision digest and recipe is the next step for large Brains. It is never
canonical and never grants access.

### Three outcomes, never a silent drop

For a request with resolved entities Q and a candidate with entities M:

| Condition | Outcome | Effect |
|---|---|---|
| Q empty (profile says nothing) | `no_context` | unchanged behaviour |
| Q ∩ M confirmed | `same_entity` | admitted; also seeds the candidate (entity channel) |
| M confirmed, Q confirmed, disjoint | `different_entity` | excluded from seeds, **listed** in the packet diagnostics |
| anything else (M empty, proposed or ambiguous aliases) | `uncertain` | admitted and flagged |

Shared words therefore count only when they resolve to the same thing. A
shared date, place or word alone never establishes identity.

### Request intent for structural complements

`motivated_by` complements are delivered when the request asks for a reason
(why/reason/motivation, perché/motivo/come mai). Otherwise they are withheld
and listed by id, so an agent can still `memory_read` them. `corrects`,
`result_of` and `depends_on` are unchanged.

### Writers declare what a memory is about

MCP `memory_write` accepts `entities` (names the agent used). Declared names
resolve through the profile; unknown names can become `proposed` entities.
`memory_context` can return the confirmed vocabulary relevant to the request,
so agents in different sessions reuse the same canonical names.

## Non-goals and limits

No entailment, causality or factual admission. Profile quality bounds the
gate: an entity missing from the profile yields `no_context`/`uncertain`,
not exclusion. Exposing profile content through MCP is a separate owner
decision; packets contain only outcome labels and surface forms already
present in the request or the record.

## Evaluation

1. Closure fixture with a profile written for it: functional check only
   (the author has seen the gold).
2. Existing corpora without a profile: must be identical to `integrated_value`.
3. New requests and a real profile written by the owner: the actual test.
