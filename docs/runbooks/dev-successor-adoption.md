# Dev successor source adoption

The fresh-history successor has immutable GitHub repository ID **1459458379**.
Its reviewed name phases are `KleinPerkins/dev-temp` during preparation and
`KleinPerkins/dev` after the separately released same-ID rename. A name is never
an alias for the predecessor's identity. Offline configuration is a source claim;
GitHub identity, current name, settings and exact CI/App tuples require fresh
external observation at the relevant delivery gate.

`_ops/policy/dev-successor.json` is a closed source-adoption record. Its accepted
plan digest and private predecessor evidence digest describe provenance. Exact
path, SHA-256 and Git mode bindings identify the retained current policy bytes.
The record does not approve itself: independent bootstrap review and an exact
administrative release bind the final clean tree and seed outside this record.
Source upload, publication, runtime activation and host changes remain excluded
from preparation. Rebinding a digest is a source edit requiring fresh review.

Validate source from the candidate root:

```sh
python3 -I -B _ops/checks/dev-successor.py \
  --repository-id 1459458379 --repository KleinPerkins/dev-temp
python3 -I -B _ops/tests/test_dev_successor.py
```

Validation success means only that the supplied source identity and retained
bytes satisfy this source contract. `runtime_authority` remains false and delivery
remains pending qualification. The caller must obtain live immutable identity and
active name independently before an external action; this command never changes
GitHub, grants publication authority, installs software or enables a writer.

## Readback after a released populated-host adoption

A clean successor checkout is only one part of host acceptance. After the exact
populated-root transaction has been separately released and executed, retain its
private receipt and verify these outcomes independently:

- The active root resolves to the successor's live immutable ID and current name;
  its HEAD, tree, raw index and clean tracked source match the released postimage.
- The retained original and each old linked worktree preserve their recorded
  HEADs, refs, raw indexes, file bytes and modes, including staged and unstaged
  distinctions. Check the repaired common-Git bindings and the retained original's
  endpoint against that transaction's exact postimages.
- Independent nested repositories keep their approved paths and local changes.
  Selected WIP and recovery material remain recoverable; fixed capability source
  objects and installed runtime pointers retain their existing bindings. A source
  validator does not establish runtime qualification or authorize a broad bootstrap.
- The normal development path completes a fresh originating-account independent
  review, exact PR CI and an observed squash merge admitted by the App's own
  approval and current gates. Preserve the accepted concurrent-writer limitation
  in `.github/review-enrollments.json`: successful delivery does not prove
  technical exclusion of other write-capable actors. Positive and seeded local
  review fixtures alone do not prove that delivery path.

Reuse accepted preservation and restoration evidence; repeat only checks affected
by the adoption or an unresolved dependency. Keep machine-specific receipts,
account details and recovery contents private. Host acceptance does not release
original publishing holds or restart paused product work.

## Current documents and predecessor provenance

`.planning/doc-warden.json` has the successor's new repository key and ID.
`.doc-warden.yml` routes current ADR authoring to `docs/adr`; the fresh index starts
empty. Current draft/create/update operations use the existing exact preview,
consent and apply transaction engine. Source tests exercise those real operations
in disposable fresh-history repositories, including refusal of old receipt replay.

Frozen `_ops/adr` documents retain their original bytes and metadata. Their binding
in `historical_provenance` is a read-only relationship, not a new approval. They
are excluded from current artifact discovery. Historical plans and old host/runtime
receipts do not become current accepted plans or installation evidence. The
successor explicitly returns an unbound `approved_plan_digest`; central GSD
plan-dependent authoring fails its existing `authoring_authority_unavailable`
guard until a separate current plan-authority decision is released. Ordinary
artifact create/update remains available through the existing transaction engine. The old
section-zero bootstrap remains hard-bound to its original commit ancestry and
refuses a fresh-history root; it is not the successor adoption route.

An ordinary typed plan freeze records the two exact file digests in the receipt's
`postimages`. The sidecar's `canonical_plan_digest` also binds the plan bytes.
The receipt's separate `bindings.approved_plan_digest` names the central GSD
authoring plan. Doc-warden deliberately leaves that binding at its all-zero
sentinel in this successor, including when a repository-level plan is approved.
The plan-sidecar validator uses the plan and sidecar postimages to verify the
freeze. Central GSD authoring stays gated by its own authority decision.

The historical ADR index at `_ops/adr/README.md` explains retained status
wording separately from current authority. ADR 0013's approved metadata and
predecessor applied `accepted_freeze` operation
`0b51b5ba-915a-4c30-b4e2-2e9b7b5a7ef2` at commit
`fa60edb8079ad2a7a8ec8f8094ab0ec6daa7ff42` bind retained file SHA-256
`a82bfb2c751c606be419ac1bba81d963cfad61b64db9668c57f3fcca9159ebb1`.
Its proposed/not-accepted body wording is historical draft-era text preserved
within those frozen bytes, not a new pending decision or current approval.
ADR 0013 amends only its specified ADR 0012 scope. The recorded historical
acceptance is not replayed, and neither record supplies successor plan authority,
D1/D2 restart, host/runtime qualification, registration, migration or retirement
permission. The current source-only adoption scope and all paused-work gates
remain unchanged. Draft-review metadata, including ADR 0017's, must likewise
remain distinct from any separately recorded historical freeze consent.

The verification rollout ledger likewise remains a frozen historical protocol
fixture. Its old genesis and acceptance events confer no successor qualification,
rollout credit, surveillance activation or current source authority. Generic schema
and refusal tests retain the old wire contract independently of that distinction.

## Deferred qualification

The successor does not contain predecessor runtime qualification records. Source
checks report the missing runtime gate explicitly; synthetic fixtures retain digest,
license-inventory, drift and rejection coverage. Runtime source fixtures pass explicit temporary home and data paths to the existing
product API. The pinned product's internal child-process environment remains
unchanged; tests never reassign the caller's `HOME` or `CODEX_HOME`. The actual
install/uninstall fixture confines npm staging/cache/configuration and native
configuration to its temporary root, compares real-host sentinels before/after,
and verifies cleanup. This test evidence is not a host installation or successor
runtime-adoption receipt. Hook tests use explicit `DOC_WARDEN_HOOKS_FILE` and
`XDG_STATE_HOME` fixture paths.

Doc-Warden v2 unfinished work, PAC, AWA, Intent Router and Scheduler remain paused.
This source adoption supplies no runtime release, feature completion or host writer
permission for them. Missing evidence remains a named gate, never a success marker.

## Restart record for central authoring

Owner: the separately released Doc-Warden programme. Before central GSD authoring
or explicit central defect-authority preparation can resume, select and review a
current successor plan, bind it to the new immutable identity, define its permitted
semantic scope, and prove old approval/receipt replay remains refused. That decision
is not supplied by retained predecessor plan prose or by changing a digest to make
a check pass. The ordinary source artifact create/update transaction baseline does
not depend on this future plan-authority gate.

## Retained capability source continuity

Existing installed source keeps its original Git history, local paths and pins.
Clean successor repositories at the original names have separate immutable IDs;
name reuse admits no replacement source, release or installed runtime.

| Installed source | Original GitHub ID | Retained endpoint |
|---|---:|---|
| Skills | 1275604090 | `KleinPerkins/skills-private-original` |
| MCP | 1271164179 | `KleinPerkins/kp-mcp-private-original` |
| Embedded Operator Voice | 1317232260 | `KleinPerkins/operator-voice-private-original` |

On December 5, 2026, GitHub's repository API returned the following immutable
IDs with `private: false`. Use these IDs for the public delivery cohort.

| Public repository | GitHub ID | Provider record |
|---|---:|---|
| `KleinPerkins/kp-mcp` | 1460922143 | [Repository metadata](https://api.github.com/repositories/1460922143) |
| `KleinPerkins/operator-voice` | 1460922064 | [Repository metadata](https://api.github.com/repositories/1460922064) |
| `KleinPerkins/skills` | 1461925043 | [Repository metadata](https://api.github.com/repositories/1461925043) |

Dev bootstrap resolves a missing Skills/MCP source and Snow release access through
GitHub's original numeric ID. Read-only `gh api --hostname github.com /repositories/{id}` must report
that exact ID, private visibility and its exact current or retained endpoint.
Unavailable access, an unexpected name or a successor ID stops resolution. Explicit
clone URL overrides must match the observed original endpoint. The existing Snow
repository pin is translated only within this fixed original-ID mapping; its
`snow-kit-v0.2.0` tag and `7594346fbb09161749d21624b35cf5a173c84958` commit stay fixed.
No old tag is recreated in clean history.

General bootstrap already consumed the existing local checkout without selecting
a new HEAD or ref. This compatibility change adds original-source continuity and
consumed-source preflight; it keeps the already owner-selected source/version in
place. The anchors witness history continuity, not execution-version approval.
Preserving an older checkout does not activate it or approve its revision,
vulnerability level or runtime. Existing exact-pin consumers below keep their
stronger operation-specific admission; the general bootstrap predicate does not
replace any exact revision, tree, package, payload or qualification check.

Existing local bootstrap, migration and native dispatch source verification stays
offline. It accepts only exact original/retained endpoints, checks configured fetch
and push URLs, rejects effective origin URL rewrites to other identities, and
requires the original Git object. The migration's existing tree, package, payload,
primary/worktree and qualification checks still apply. Local object checks are
history continuity evidence under the established owner-approved local Git/export
trust boundary. They do not authenticate a GitHub repository ID or defend against
an actor deliberately rewriting that trusted local history or source. An actor
who deliberately reparents successor content onto the original anchor can satisfy
ancestry and raw-HEAD consistency; this offline check makes no authenticity claim
against that action. Only live remote resolution establishes the immutable GitHub
ID. The released cutover separately requires fresh ID/endpoint readback before
remote rewrite and name reuse. Local checks grant no permission to push. Bootstrap execution additionally requires an original-history relationship
between HEAD and the fixed original anchor, plus exact raw HEAD blobs, executable
modes and index state for every consumed source file. Callers must honor the
existing one-writer rule and keep the selected checkout and its path stable for
the entire bootstrap. Verification is a preflight over trusted local source, not
an atomic execution binding: it acquires no source lock or immutable snapshot and
makes no protection claim against concurrent path/content replacement. A direct
symlink checkout root refuses without changing the alias or target. Skills covers `bootstrap.sh`,
`scripts/`, `global/` and `local/`; MCP covers its workspace and kit source tree.
Modified, staged, missing, untracked, ignored or linked source is preserved and
refused before use, including unverified code caches. Two existing runtime roles
stay separate from reviewed Git source. Skills permits only its three exact
local-jobs dashboard view paths: generated TSX must reproduce the verified tracked
template with canonical dashboard JSON, and the two JSON sidecars must be objects;
all must be regular non-executable files. MCP permits only the ordinary root
`.venv/` directory established by its verified tracked uv virtual-workspace
configuration and lock. That environment remains a host-owned dependency: this
check neither reads nor qualifies its contents, installs/rebuilds it, nor changes
its runtime versions. Kit-local or arbitrary ignored source is not exempt, and
uv project/environment redirects outside the established root contract refuse.
Existing environment bytes remain untouched by source verification. Source
bootstrap suppresses new Python bytecode caches.
Runtime pin overrides cannot become repository-history anchors. A pre-use Skills
source refusal also stops the root bootstrap before it could execute the rejected
AWA installer. The root validates an explicit overlay source override before any
capability runs and rechecks the actual source before overlay use. Ordinary
post-use reconcile failures, including a child status 78, keep their repair barrier.
Exact-object migration and dispatch readers continue to consume only their old
verified objects, without authorizing a checkout merely because it imported them. The released name transaction must independently read back all immutable
IDs and rewrite original remotes before reusing any slug; source compatibility
never performs that host transaction.

Dispatch remains pinned to `bc58eb77f442307ab4f124ab5aeec3f99571cb21` and payload
`4cfb6f107e5a26dbea73c83bf35d4c918dbc73e0ba26498d2605de9ac71a5ba3`.
Historical source exports, qualification receipts and their recorded owner labels
are unchanged. The separate immutable work-dispatch export consumer has no live
remote resolver: its accepted registry, closed receipt and byte checks stay intact.
MCP migration keeps `a34a0f73b93650e4a6abe9c9dff9a2e3eced94cb` and maintenance keeps
`3c1f05e596dc3cbd24d99334686193e172edb464`, including every existing hash/version check.
Embedded Voice lookup belongs to Skills; Dev does not rewrite its payload or
provenance. Neither Voice version split nor active runtime changes here.

Only source fixtures and source generation qualify this change. Installation,
remote rewrites, name swaps, public disclosure and runtime adoption retain their
separate accepted transaction gates. Previously sealed operation directories keep
their original implementation digest and bytes; a new implementation does not
silently reauthorize an old preview.
