# Experimental local operational memory

This facade adds explicit scoped profile records and reviewed operational experience over existing canonical Engine Memory/Evidence. It is opt-in; it does not change `Urdyn.query`, `context`, retention or document selection. Existing Aster/general semantic quality limits still apply. This increment has no independent qualification.

## Trust and scope

Use only in a trusted local host. `SecurityAdapter` evaluates host-supplied identities; it does not authenticate a person or process. `OperationalBinding` separately binds Brain, owner, personal/project kind and explicit readers. Both that binding and the existing host policy must allow an operation. Read/write/history/delete/propose/review are separate host operations. Never expose unrestricted Core handles as a multiuser security boundary. The same OS user can read the archive directly; these APIs do not stop that.

A project Brain rejects implicit collection of identity, roles, preferences or competence; owner-provided `share_personal=True` explicitly permits such a record. No cross-Brain profile aggregation occurs. Bind scopes narrowly. Personal information requires `authorized=True` at collection; calling this flag is host authorization, not proof of consent from an untrusted remote caller.

## Small public-API example

```python
from pathlib import Path
from urdyn import Urdyn, BrainBinding, BrainRouter
from urdyn.system import Motherboard, SecurityAdapter, IntegrationAdapter
from urdyn.system.operational import OperationalBinding, OperationalMemory

brain = Urdyn.create(Path('/tmp/my-isolated-demo-brain'), 'general')
router = BrainRouter({'personal': BrainBinding(brain.urdyn_id, brain.path)})
policy = SecurityAdapter(lambda principal, key, operation:
    principal == 'owner' or
    principal == 'reader' and operation == 'read' or
    principal == 'reviewer' and operation in {'read', 'review'})
board = Motherboard(router, policy, Path('/tmp/my-isolated-demo-neurons'))
api = OperationalMemory(board, {
    'personal': OperationalBinding('owner', 'project:demo', readers=('reader', 'reviewer'))
})
evidence = brain.add_evidence('Owner explicitly requests isolated test environments.',
                              kind='user_statement')
receipt = api.put('owner', 'personal', 'owner', key='test-environment',
    category='constraint', value='Use an isolated environment for tests.',
    origin='declared', evidence_ids=[evidence.evidence_id],
    conditions=['testing'], required=True, required_authorized=True,
    authorized=True)
packet = IntegrationAdapter(board).operational_context('reader', {
    'brain': 'personal', 'owner': 'owner', 'task': 'Prepare the test run.',
    'tags': ['testing'], 'budget': 8192
}, api)
```

For another process use `Urdyn.open(existing_path)` and reconstruct the same explicit routing, policy and binding. The local Python protocol is not a verified ChatGPT/Claude/MCP integration.

## Record contract

`put` stores one bounded JSON Memory envelope with `schema=urdyn-operational-v1`, stable `record_id`, increasing version, Brain ID, owner, scope/kind, category/key/value, origin, status, proposer, collection authorization, conditions, expiry and canonical support IDs. Values are at most 4,096 rendered JSON characters; at most eight canonical Evidence references and eight support Memory IDs are allowed. Categories: identity, role, project, tool, preference, competence, procedure, constraint, decision, temporary, activity, experience.

`declared` maps to canonical `user_asserted`; only owner actions can declare user facts. `observed` maps to `verified` only with designated tool/command/test/user-confirmation Evidence. This is structural provenance validation, not semantic entailment or an independent real-world fact check. `inferred` and `hypothesis` remain canonical `inferred`, rendered as WARNING. Unknown claims cannot become REQUIRED: only explicit owner-declared, authorized constraints qualify. Open canonical conflicts are exposed and downgrade affected items to WARNING rather than selecting a truth.

Update via `expected_revision=<current Memory ID>`. Stale revisions and implicit overwrite fail. The stable logical ID and canonical `supersedes` retain lineage; an explicit key rename is allowed within the same category. Nonowners cannot overwrite established owner facts with their own inference. A tool may refresh its own observation with new check Evidence. `records(..., history=True)` requires a separate history authorization.

`withdraw(..., authorized=True, mode='revoke'|'delete', reason=...)` is an owner-controlled logical withdrawal using canonical supersession and an invalidation tombstone. It removes the value from current operational context. The receipt explicitly says `physical_erasure=False` and `history_retained=True`. Old content and Evidence remain readable to authorized history/Core access. **Secure erasure, GDPR-style physical deletion and deletion across backups are NOT IMPLEMENTED.**

Ranking never deletes records. Expiry suppresses current context eligibility without changing canonical state or history. A clock can be injected for reproducible tests; production should supply an aware trusted clock. `expires_at=None` is not a guarantee that a fact remains true forever.

## Controlled experience lifecycle

An experience is a canonical inferred `lesson` with exactly eight structured fields: situation, objective, problem, solution, result, conditions, tools, avoid. The caller supplies the structure and source Evidence; no automatic extractor or new generative provider is implemented. Existing optional `NeuronIntelligence` provider proposals remain separate.

`put(category='experience', origin='inferred', ...)` creates a proposal linked to its canonical Memory in the existing NeuronExperience archive. The receipt carries `review_id`. A different authorized principal calls `review_experience(..., approve=True)`. Approval checks current Brain-bound canonical content, indexed proposal identity/context, designated check Evidence, and current unexpired support IDs. Reuse rechecks these conditions and approved state each time. Proposer self-approval is rejected by the existing review contract. A logical second identity supplied by one host is not an independent factual audit.

Approved reuse appears as `channel=experience_derived_reviewed`, with review/support IDs and ADVISORY level. The canonical lesson stays inferred. Existing `Motherboard.invalidate` revokes review; canonical supersession, expired support or logical withdrawal prevents reuse. Missing archives degrade explicitly without being created during reads; corrupt identity bindings fail closed.

Canonical write and derived proposal creation are not one database transaction. An archive failure can leave an unreviewed canonical proposal, which cannot be silently reused. Recovery/transactional outbox automation is not implemented. Engine-only backup does not automatically include the external Neuron SQLite review archive: preserve the Brain **and** the archive root and host bindings/policies. Portable signed review receipts are not implemented.

## Preventive packet and limits

`operational_context` accepts exactly brain/owner/task/tags/budget and returns `urdyn-operational-context-v1`. It performs no action, executes no stored content and accepts no write operation. Conditions are bounded conjunctive positive tags supplied by the host. They are not language-model deductions. A task string alone does not infer tags or rank relevance within an eligible group: this first version is explicit applicability filtering, not general semantic task understanding.

Applicable REQUIRED constraints come first, then warnings, approved experiences and other records. Within each class keys provide deterministic ordering, not a semantic ranking. No blanket Brain dump or cross-owner read is performed. Absent context tags leave required records counted as unresolved; absence of a suggestion never proves there are no applicable constraints. `informational_completeness` is always `not_assessed`.

Budget is **rendered JSON characters**, from 1,024 through 32,768 including metadata. Whole items are kept or omitted; counters expose truncation and required omissions. Evidence has at most 512 characters per preview, original character count and completeness flag; full text remains accessible via canonical Evidence APIs. No exact tokenizer accounting is provided. Canonical records, reviewed derived experience, explicit warnings and semantic candidates retain separate contracts; this packet does not request semantic candidates. Existing `IntegrationAdapter.query` and semantic/document APIs remain separately available.

Reads use a live view of the binding's current records, kept per process and brought up to date from the canonical events recorded since its last read, and revalidate selected canonical IDs before returning. The first read of a process still reads the whole event history; the view starts again when the storage files are replaced or restored. The cap of 10,000 current records per binding (owner and project; a new key is refused at the cap, a revision is not) is also the number of records a project's context and overview consider; it does not bound history scan cost. The lifecycle lock coordinates cooperating canonical API operations; it is not a distributed transaction with arbitrary direct SQLite writers or the separate review archive. No broad scalability claim is made.

See the accompanying experiment report for tests, independently authored small corpus, real local agent handoff, raw metrics and reproduction commands. Neither this module nor those experiments solve Aster, establish multiuser authentication, autonomous learning, external-model integration or broad retrieval quality.

## Direct support and applicability contract (PI-01 / PI-02 correction)

`support_ids` names **direct necessary operational premises**, tied to exact current
Memory revisions in the same owner/scope/Brain. It is not a bag of historical
citations, and review does not certify entailment. Historical observations should
be cited through canonical Evidence and described in the experience value. No
recursive dependency-graph reasoning or automatic extraction is implied.

Three notions remain separate:

1. The experience's outer `conditions` are its declared applicability guard.
2. Each operational support's outer `conditions` are that premise's own declared
   applicability guard. All those tags must also be asserted in the current task
   for an unqualified ADVISORY reuse. Missing tags produce WARNING, not an implicit
   staging-to-production transfer. Empty conditions mean no guard declared, not
   verification in all environments.
3. Conditions of historical observation/testing belong in the supporting Evidence
   or narrative `value.conditions`. The latter is descriptive and never executed.
   Such historical tags are not automatically turned into universal preconditions.
   The host must encode necessary operational restrictions in the outer guard.

Tags are positive, conjunctive host assertions for the **same task context**.
Missing tags are unknown/not established, rather than proof of the opposite.
Arbitrary names have no built-in exclusivity, ontology or special staging/production
rule: supplying contradictory host assertions is not detected here. Matching tags
checks the declared contract, not the truth or generalizability of a procedure.

An ordinary review checks the proposal binding, check Evidence and support lifetime;
it has no target task and does not broaden guards. An authorized, documented
extension uses the existing explicit correction workflow: revise the support with
`expected_revision`, record authorization and what was actually checked in its
Evidence (use observed + designated check for a claimed observation), declare the
new guard, revise the experience to cite the **new** support Memory ID, then obtain
a separate review. The old experience cannot silently follow the new revision:
supersession blocks its reuse. This is not a new automatic verification mechanism;
Evidence content and positive outcomes still require real host/reviewer scrutiny.

For an applicable reviewed experience, current direct-support conflicts or unmet
support guards yield `level=WARNING`,
`applicability=support_requirements_unresolved`, and `support_issues`. Each issue
has `support_id`, `reason`, Brain identity, canonical `support_evidence_ids` and
support epistemic state. Conflict issues include the counterpart Memory IDs;
condition issues include required and missing tags. Canonical conflicts are
identified by the Memory pair, not a fabricated conflict ID. They are queried
freshly at every packet, including conflicts introduced after review.

`conflicts_with` on the experience continues to describe **only its own canonical
conflicts**. A conflict in a premise is not recorded as a canonical conflict of the
inference. The experience stays `inferred` and `experience_derived_reviewed`, with
its original review ID and source-authority disclaimer. Resolving a support
conflict by canonical supersession stops the corresponding warning on the next
read; this is not proof of truth. Superseded, withdrawn or expired supports still
block reuse, and policy/Brain identity checks remain unchanged.

Warnings and their provenance are budgeted as a whole item; diagnostics are never
stripped to fit an ADVISORY item. If it does not fit, the existing omitted/truncated
counters disclose the omission. These additive warning fields leave the v1
read-only request contract and the existing plain ADVISORY/REQUIRED path intact.
A reentrant change to watched support conflicts during assembly fails closed,
like the existing canonical-revision guard. Cooperative lifecycle locking is not
a transaction with arbitrary direct database writers or the separate review DB.

Implementation boundary: review lookup belongs to `NeuronExperience.get`;
`Motherboard.experience_archive` opens the archive for an **already authorized**
handle, and is not an authorization grant. The operational facade uses the public
Brain port. A shared helper checks support lifetime at review and adds guards and
conflicts at reuse; proposal creation still validates link identity/current status
without claiming that the proposed experience is reusable.
