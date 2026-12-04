# Motherboard context (experimental, profile `integrated_context`)

Status: opt-in retrieval profile. With no profile file, or with any other
retrieval profile, packets and tool sets are unchanged. History:
[v1 design](motherboard-context-experimental-v1.md). Measured on a private
real-world Brain and on synthetic scale tests.

## What it is

One **Motherboard profile** per person or organization, a SQLite file outside
every Brain (schema `urdyn-motherboard-profile-v2`, additive upgrade from v1).
It holds the *base* of the user's world, never Brain contents:

- the **subject** (the person or organization) and the **entities** of their
  world (people, devices, projects, places, systems, terms) with multilingual
  **aliases**;
- owner-declared **links**: `part_of` (transitive) and `uses`, `used_at`,
  `runs`, `works_on`, `located_in`, `member_of`, `related_to` (one hop);
- a **Brain register**: which Brains exist, their label and host device.

Every entity has provenance and a status:
- `confirmed`: owner introduction, dialogue or review;
- `proposed`: learned from a memory, with Brain id, memory id and digest;
- `rejected`.

Only confirmed entries can support an exclusion. The CLI is `urdyn motherboard`
(init, introduce, add, alias, review, list, resolve).

## Request handling

1. **Resolution.** Request words resolve to entities by longest alias match
   after accent and case folding:
   - inflected forms match through light stems (`_lexicon.stem`);
   - a word one edit away from a known alias word matches with status
     `fuzzy`, which never excludes;
   - "a photo / model of X" refers to the depiction, not to X;
   - third-person references ("l'utente", "the owner", "questo computer",
     "this machine") resolve to the subject and to the Brain's host device.
     First person is not resolved, because the requester is usually an agent.
2. **Aboutness.** A record is about the entities its writer declared
   (`memory_write` `entities`), or, without declarations, those its text
   names. A name that only appears in the text is a mention.
3. **Outcomes per candidate:**
   - `same_entity`: the request names an entity the record is about;
   - `related_entity`: the two entities are linked by the owner;
   - `different_entity`: both are confirmed, disjoint and unlinked, and the
     record does not even mention the request's entity. The record is
     excluded and **listed** in the packet;
   - `uncertain`: any other case;
   - `no_context`: the request names nothing the profile knows.

   A request about the subject excludes nothing. Records about a different
   entity are not carried in by declared edges either.
4. **Seeding.** A same-entity record seeds navigation even without shared
   words, unless the shared entity is **broad** (the records of more than
   max(3, 20%) of the pool are about it).
5. **Intent.** Requests for a reason deliver `motivated_by` complements;
   otherwise those are withheld and listed. Role intents add typed records:
   pending → task, decided → decision, results, problems, rules, goals.
   "latest" / "recent" ranks by event time.
6. **Lexical channel.** Function words of it/en/es/fr/de/pt never count as
   topic words. The cue channel (record role, entities, cues) counts a
   shared topic word only: not a function word, and not the project field,
   which every record of the project carries. Person names are removed from the MiniLM query.
7. **Documents.** Seeded Sources are added through `document_context_v2` in
   45% of the budget, after the records, with policy `p4-results-v1`, a
   results page:
   - `items`: the best passage, whole;
   - `more`: up to 10 further results (at most 2 per file), each a pointer
     with `chunk_id`, file, section heading and a 200-character excerpt
     around the request's words;
   - the agent opens any result with the `document_read` tool: the exact
     current text of that file around the passage, `next` or `previous`, under
     the same read authorization; a passage of an outdated observation is
     refused (`not_current`).
   Candidates: Core admits a Source by a strict majority of the request's
   words, which a long question sharing one rare exact term ("Chaquopy",
   "UUIDv7") never reaches, and its semantic channel admits only 2 Sources.
   The document context also admits the best 8 Sources by BM25 (the existing
   FTS5 index) and 8 by semantic similarity ("wide admission"). Passages are
   scored with their Source path words and light stems; rank fusion counts the
   top 64 of each channel (k = 10); heading-only passages are never shown.
   Why a results page: 15 passage selectors (November) and the path policies
   here all hit the same wall, choosing the 4–6 passages that fit ~5000
   characters. Finding the right file among a dozen is far more reliable.
   Measured on fixed queries (file of the answer shown):
   | Policy | Exam facts, fc3e729 / bf52b29 queries | Held-out file / quote (of 36) |
   |---|---|---|
   | `p2-hybrid-v1` | 65 / 79 of 115 | 19 / 9 |
   | `p2-hybrid-path-v2` | 78 / 78 | 24 / 16 |
   | `p4-results-v1` | 95 / 91 | 28 / 19 |
   Of the held-out answers, 10 of 11 misses were Sources never admitted, not
   passages lost in ranking (wide admission: 25 → 30 of 36 in the shortlist).
8. **Vocabulary.** The first answer of a session includes `brain_map`:
   subject, host, area names with their other names, and open work.
   `memory_overview` gives the full map: areas with their latest record, open
   tasks, recent decisions and results.

## Scale

Per-memory entities are stored in a derived **entity index** under the
archive root, keyed by profile identity and revision. Agent writes are
indexed at write time. On an Intel Pentium G3420 desktop, with 20,000 records:
- 0.09 s per request within a session;
- 0.73 s from a new session;
- 15.8 s without the index.

The index never grants access and is rebuildable.

## Limits (measured)

- Single searches vary with phrasing: mean Jaccard overlap 0.32–0.43 across
  slang, dialect, keywords and English with typos. Agents compensate by
  searching again with the vocabulary from `brain_map`.
- MiniLM embeds about 128 tokens per passage. Longer document passages are
  semantically represented by their beginning only; lexical search covers
  them fully.
- Exclusion quality is bounded by the profile: missing links or aliases make
  outcomes `uncertain`, never wrong exclusions, except when a request entity
  is a modifier ("the PC *of the restaurant*") and the owner has not
  declared the link.
- Equal-score record candidates are ordered by IDF-weighted word match, not
  by record id (before, rebuilding a Brain changed which records came out).
- Sources are seeded only inside a Brain's workspace. A Brain spanning many
  folders needs copies, or multi-root sources (not implemented).
