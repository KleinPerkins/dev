# Successor source delivery

This source targets the fresh repository ID `1459458379`. The only reviewed name
phases are `KleinPerkins/dev-temp` and `KleinPerkins/dev`. Live metadata, workflow
event, token scope, PR origin, review tuple and CI identity must agree on the one
current phase. Old ID `1278387789` is never an alias. A rename requires external
writer-OFF fencing, separately released administration and fresh final-name
qualification; the presence of both names in source authorizes none of that.

Eight source shards cover every baseline test module and added delivery tests:
owner contracts, Doc-Warden, scaffold retirement, host-overlay fixtures,
interoperability/portability, context measurement, review admission and CI negative
cases. `.github/test-shards.json` is the single membership manifest using the
existing `dev-test-sharding/v1` schema. `.github/ci-contract.json` binds command
ownership and the 97-module baseline floor. `make verify-ci` runs their full local
union; `--ci-group GROUP` selects the identical group. Installed host state is a
separate verification mode. The worktree command uses `--source-only`: synthetic
overlay lifecycle, binding-refusal, degraded-guard and copy-contract checks still
run, while installed kernel UATs, live engine smoke and sibling-backed proof are
withheld. Runtime roots are disposable and absent; source success cannot qualify
an installed release. Default `worktree-verify.sh` keeps release-binding validation
and host checks, including failure on an invalid installed binding. Standard `macos-15` executes the Darwin synthetic
transport tests; it does not qualify an installed capability or account. That lane
uses the exact integrity-checked Python `3.12.12` Darwin standalone build `20260127`
(the same build used for local source verification), because `actions/python-versions` provides
no Darwin artifact for that patch. The standalone build/hash is fixed by the
[UV release metadata](https://github.com/astral-sh/uv/blob/0.9.28/crates/uv-python/download-metadata.json). The Doc-Warden lane pins Node `v24.22.3`
with its [published SHA-256](https://nodejs.org/dist/v24.22.3/SHASUMS256.txt)
so the isolated GSD lifecycle fixture exercises its
required Node 24 runtime. Both runtimes are job-local; no host installation is claimed. The Darwin runtime
is outside actual HOME, and the inert transport peer is copied byte-for-byte into
its allowed scope; the production HOME/network/fork/write deny rules stay active.

Source workflows use contents-read only, pinned checkout/setup actions, no
credential persistence, full ancestry, bounded standard hosted jobs and a hashed
PyYAML dependency lock. The host-overlay scanner parity lane installs the exact
Ubuntu Noble `ripgrep` package `14.1.0-1` only after verifying its published SHA-256
([package integrity](https://packages.ubuntu.com/noble/amd64/ripgrep/download)); it
does not resolve a mutable package candidate. The always-run `ci-required` aggregator rejects missing,
extra, failed, skipped, cancelled and stale shard evidence. Each receipt binds
repository/name, merge parents, revision, workflow, run/attempt, command inventory,
contract digest, measured case count/ID digest and explicit skips. A green local
run proves neither hosted execution nor installed-host qualification.

The CI workflow also exposes a no-input `workflow_dispatch` for the separately
released first-current-main administrative bootstrap. The accepted seed is
uploaded with Actions OFF. Enabling Actions does not establish a run for that
existing commit; after the publication and Actions-enablement gates, an authorized
administrative agent dispatches the real `CI` workflow at `main`. This is not a
per-PR review, a request for a human technical gate, or permission granted by this
document. Do not make a dummy commit or synthesize a check to obtain bootstrap CI.

For the reviewed `KleinPerkins/dev-temp` phase, the exact API operation is:

```sh
gh api --method POST repos/KleinPerkins/dev-temp/actions/workflows/ci.yml/dispatches --input - <<'JSON'
{"ref":"main"}
JSON
```

Use the `KleinPerkins/dev` endpoint only after the separately released rename and
fresh final-name qualification. Before dispatch, recheck immutable repository ID
`1459458379`, its current reviewed name, default branch `main`, the approved seed
at current main, Actions state and workflow source. The dispatch has no inputs.
GitHub requires the workflow file on the default branch; the dispatched branch or
tag determines `GITHUB_REF` and `GITHUB_SHA` ([event reference](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_dispatch),
[dispatch API](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event)).
Here only `refs/heads/main` is admitted. PR head/base fields must be empty,
checkout and workflow SHA must equal the actual tested revision, and the workflow
path/ref/name must agree. A non-main dispatch cannot produce a successful source
receipt; the always-run aggregate still refuses it. Contents-read permissions,
pinned actions, standard hosted runners, all eight closed shards and exact-run
aggregation are identical for this event.

API acceptance is not completion evidence. Observe the actual run/attempt for the
approved current-main SHA, all nine successful jobs and their Actions check-suite
bindings, and the unique real aggregate record before claiming hosted CI.
Current-main read-only App qualification accepts `push` or `workflow_dispatch`
only with that exact current SHA, main branch, repository/workflow and contract
bindings. It considers the newest returned current-main run and refuses a failed
newer run. Recheck current main and controls around qualification. A dispatched
main run cannot substitute for PR CI: ordinary admission still requires a
`pull_request` run with the exact PR/base/head/merge tuple. App readiness, first
ordinary admission, independent review and App-owned native squash merge remain
separate gates.

The privileged Reviewer App workflow checks out only its trusted workflow SHA
and current-main policy. Candidate code is never executed there. It verifies
App `4217367`, bot `299927791`, repository-scoped token, originating-account
creation witness, fresh passing local review, strict `ci-required` from Actions
`15368`, every exact-run CI job/check-suite and the unique aggregate log record.
The aggregate contract digest is checked against raw contract files from the
actual tested revision. Retired `pr-automation /` blockers are rejected from the
first successor qualification; there is no legacy-bootstrap mode.

The separate Reviewer App `workflow_dispatch` is read-only (`receipt` or `app-current`). Live App
qualification requires `REVIEWER_APP_QUALIFY=true` and the writer flag OFF.
Ordinary App writes require both trusted enrollment enabled and the separately
released external `REVIEWER_APP_ENABLED=true`. The App rechecks mutable gates
before and after approval. It alone requests native squash for an observed
merge-ready PR or arms native squash auto-merge for an eligible blocked PR.
Failure/ambiguity never authorizes a fallback merge or blind retry.

The initial disabled empty enrollment registry intentionally blocks ordinary
admission. It must contain both genuinely qualified producers before the exact
seed is frozen. Canary account receipts, GitHub installations and old controller
checks do not transfer. Initial full-tree review uses the separate bootstrap
capture described in `bootstrap-review.md`; it is never an ordinary PR receipt.
No source upload, publication, settings change, activation, host installation or
rename is authorized by these source files.

## Evidence ladder and the ordinary delivery trigger

Use the smallest claim supported by the observed operation:

| Observation | Claim supported | Still required |
|---|---|---|
| Exact current-main CI run and aggregate pass | That main revision passed source CI | Actual PR CI, creation/review admission and ordinary delivery |
| Successful read-only `receipt` dispatch for an actual PR | The observed PR tuple passed receipt/CI/control admission | A permitted ordinary event and actual App-owned merge |
| `REVIEWER_APP_ENABLED=true` read back | Ordinary writer configuration is enabled | A triggering event, fresh mutable gates and observed merge outcome |
| Actual App review and native squash merge observed | That specific PR was delivered | Fresh qualification for later changed tuples |

A variable update is not an event subscribed to by this workflow. After a
separately authorized writer enablement, the coordinator uses a fresh passing
receipt for the current originating-account/head/base/policy tuple and publishes
its unedited authenticated receipt comment. That `issue_comment:created` event
is an explicit ordinary trigger; a later successful PR CI `workflow_run` can
also trigger admission. `workflow_dispatch` remains read-only even when the
writer variable is true. Never replay the unique creation witness or operate
auto-merge to compensate for a missing ordinary trigger.

Turning the writer OFF inhibits the later write path; it is not cancellation
or proof that already queued/in-flight App work and native merge requests have
settled. Any separately released rename or host transition must observe that
settlement under its owner procedure before proceeding.

## Portable review cutover

A repository activates portable review by changing `portable_review` from
`staged` to `v2` in the protected enrollment policy after the hosted and local
outage canaries pass. Recheck the immutable repository ID and live default
branch, retain the preimage, and refresh the review of open PRs after activation.
The legacy receipt and origin witness apply to historical merges under their
original policy.

With v2 active, review success clears readiness and the App uses the current
review and CI evidence to approve and squash. If another GitHub condition still
blocks the merge, rerun admission after it clears so the App checks the current
base again. P3 filing runs with separate issue-writing permissions and can be
retried using the Review follow-ups workflow.

Use the ordinary protected delivery path for activation. If that path cannot
admit the migration, hold writes for a separately authorized exact-revision
migration. Roll back through a protected revert to the staged policy and verify
the live review and CI gates, or keep delivery held if that path is unavailable.

## Troubleshoot an unavailable review

1. Keep the PR draft. Identify the repository ID, PR, head, base, route, UTC
   request window and original attempt ID if recorded. Use the original requester
   status and exit result. For ordinary Dev review, use `review_runner.py status`
   with the existing `--state` directory. For a descriptor problem use
   `bash bootstrap.sh --reviewer check` (add `--config` for an explicit selection)
   and the [reviewer installation runbook](runbooks/dev-reviewer-installation.md).
   Record a failure stage or rule only
   when authorized evidence identifies it. A confirmed preflight rejection can
   show no dispatch. An `unavailable` response is not a timeout or proof of a
   particular failure stage; an absent or incomplete receipt can leave the result
   unknown.
2. Recheck the current PR, head, base and protected review policy read-only. For
   signed review, use the existing authorized reader for the PR's protected
   `dev-review/<PR>/` tag history and verify the annotation, signature and tuple
   under the enrolled policy. For ordinary review, read the original owner
   witness and paginated comment history and verify authorship, freshness and
   the exact tuple. Reconcile any possible publication with the original attempt.
   Empty history does not prove no attempt or write. A verified incomplete
   record is not a pass; retain it and any outstanding findings.
3. Preserve the original result and any uncertainty. Correct a known preflight
   problem within existing authority. For a genuine source fix, use a fresh
   eligible changed-head review with full context and history. Do not resend an
   attempted or uncertain request, switch routes, bypass a gate, or manually
   duplicate a witness. A retry needs a separate decision after reconciliation.
4. If the next fact needs operator-only access, stop and identify the exact
   request and missing fact. Ask for only an authorized, sanitized readback of
   the last confirmed stage, failed rule if known, and whether output or
   publication was attempted or observed. Mark unknowns explicitly. Do not
   request broader logs, prompt or output contents, or credentials.

## Native review source package

`.github/native-review-manifest.json` inventories the inactive native review
source package. The distribution package owns only those paths and its
manifest. Verify their bytes from an approved protected release before copying
them. Never treat a candidate copy of the manifest or instructions as trust.
Update only verified managed bytes; a modified managed file is a conflict.
Rollback restores the previous exact managed bytes, or removes only the
package's paths if it was newly installed. Verify the incumbent review and CI
gates afterward. Keep existing review routes and preferences unchanged.

`scripts/native_review_readback.py` is the read-side entry. It takes the current
run, publication, and assignment from separate authenticated readers. It
recomputes the textual diff and Git object inventory, indexes unchanged source,
and verifies typed source excerpts and inline anchors. The protected assignment
fixes the brief, selected material, and requested settings. The protected
reader must also verify both original result files from the exact pinned stock
job, including matching candidate and validator result counts and no skipped
validation. It passes only bounded result metadata from that job, not prompt
files, raw result bodies, or digests of internal pass inputs. A green job does
not establish that the validator ran. Coverage uses exact typed citations and
explicit structured limitations, never free-form confidence or test-execution
claims. The authenticated producer reader must supply an independently observed terminal
status and conclusion bound to the exact attempt and its completion time.
Publication alone does not prove success, and nonpassing terminal evidence
cannot clear a blocker. A reused summary requires the independent reader to
bind the unique authenticated comment before the attempt and the unique
current summary to the exact run. The comment's creation time stays historical;
only its independently observed current update must fall inside that run.
On the changed-head stock replay, a retained reviewed head and resolved
finding must match the designated preceding publication and its exact retained
bytes. Stock may add a thread node ID on the follow-up; the original comment
ID and URL still bind the finding. Only independent verification for that
finding on the new head can clear it. A missing, changed, or still-open
wrapper is not a resolution. Immutable fields must also keep their JSON
types. Replaying an identical retained resolution does not append a record
or change the current history tip.
The independent reader binds parent review and inline IDs to the full
current attempt. Same-head historical rows can be excluded only when they
match authenticated snapshots and the retained evidence of distinct prior
attempts. Other unaccounted rows hold coverage. Independently authenticated
terminal run status does not prove observation of the final publication. The
independent reader must also bind the exact settled summary, thread selection,
and file collection to the full attempt. Unresolved attribution or unavailable
material leaves collection open. A provisional observation can show credible
findings in `provisional_blockers`, separate from retained history. It returns
no appendable record and leaves the history tip unchanged.
An object reader with a custom operational exception must declare that type
at the readback boundary. For example, pass
`git_unavailable=local_review.CaptureError` with the protected local Git
reader. An unavailable object holds the attempt without discarding retained
blockers; unrelated implementation errors are not translated.
Line citations do not establish coverage of Git mode
changes; identical-blob renames qualify only when the mode also matches.
The caller must retain trusted history and verify the current revisions and
history tip again before acting. An identical replay adds no record. A finding
can retain its identity across heads only when the PR, source path, side, exact
Git blob, line and corroborated issue material match. A changed blob has no
proven finding correspondence and its historical P3 is not an issue request.
The read-side result returns P3 history for audit, not an issue queue.
Unsupported output is incomplete, not approval. P0–P2 remain open until
independently verified at a new head. No post-merge native P3 issue writer is
included here.

This package installs no workflow, provider, credentials, transport, publisher,
or merge authority. Do not wire native readback into the protected gate without
a separately verified producer that binds actual source consumption to
immutable revisions and isolates candidate content. Do not use native as a
fallback when the incumbent independent review is unavailable.

For opt-in signed admission, the protected enrollment reserves `@native-v1`
inside `portable_review_signers`. It is a selection, not a signer identity
or key, and selects one `provider`, `workflow_ref`,
`instructions_sha256`, `rubric_sha256` and canonical evidence `policy_sha256`.
Include the exact evidence `policy` in that protected selection; its
canonical digest must match `policy_sha256`. Do not source it from the PR or
allow the signer and App to use different freshness settings.
It requires the existing v2 signer and tag guard. The workflow ref must name
that repository's protected workflow on `main`, with its actual source SHA
equal to the current base and the original run attempt. The separate signed
delivery tuple still binds the raw enrollment, exact base and head, PR,
merge base and diff.

Before selecting the normalized route for an existing PR, use
`check_normalized_intake` against the independently read current assignment
and complete signed prefix. If legacy signed blockers remain, keep this
transition off that PR. Resolve them under the existing selected procedure on a
different verified head before transitioning; never retry a failed normalized
review on a backup route or translate an old finding into new evidence.

The existing protected signer uses `publish_normalized_review` with a live
tuple and raw protected enrollment reader, the selected adapter and Dev
evaluator, and the existing writer. The evaluator takes the verified history
and tip from protected signed tags. `prepare_normalized_review` is only a
read-only preview; the legacy signer refuses raw normalized records. The
publication boundary binds the canonical record, authenticated deadline,
enrollment, exact signed prefix and unused sequence. It rechecks them before
signing and at both write edges. The writer prepares each request, including
its token refresh, before returning a synchronous one-shot send. The signer
checks live UTC after preparation and protected reads, immediately before the
annotation POST and again before the ref POST. If time runs out after the
annotation, do not create a ref. Before the ref POST, also verify that the
returned annotation preserves the signed envelope and commit and its server
timestamp meets both the authenticated deadline and historical replay checks.
For an uncertain write, hold or reconcile the
exact ref without replay. The existing consumer must preserve that hold across
restarts. Neither the producer nor a retry may supply a substitute deadline.
If full evidence does not fit the existing tag limit, hold rather than truncate
it. The signer loads the byte-pinned local
Dev normalizer. The App uses its existing repository-scoped reader to load
the same canonical source from the exact verified protected base, checks the
release digest before loading it, and refuses missing or different bytes.
It does not read an alternate ref or candidate code. The App verifies the
selected producer, exact projection and retained normalized chain before its
existing CI and squash checks. Legacy signed findings are still checked by
the v2 gate.
The selected policy's `max_age_seconds` bounds the current result from the
start of the review before signing, at App admission, and immediately before
the App sends either approval or squash. The App samples a fresh clock at each
normalized admission snapshot and checks the admitted deadline again after
its final reads. A signed review never arms deferred merge. The latest signed
projection must match the current delivery rubric and exact current tuple,
including the current repository name. Older projections retain their signed
rubric and repository name and keep unresolved findings across rubric and
repository name changes. Historical ownership is bound to the immutable
repository ID, PR number and PR node. For a normalized tag, historical age is
checked against the start of its recorded UTC second, and completion must
precede that second's end. The timestamp precision allowance never extends
the live signing, publication or App deadline.
The bridge issues no credential and does not start a review, establish a
transport or activate any repository.

If reverting the freshness-aware App while the normalized route is dormant,
restore the prior App bytes through ordinary protected delivery. Keep the
published provenance entries for both App revisions so Doc Warden can still
verify releases delivered under either one. Do not revert this deadline
enforcement while the normalized route is active.

### Operator-only manual squash exception

Only the repository owner may decide to use the existing PR-only owner
capability and personally squash a specific PR into protected `main`. Bind the
decision to the immutable repository ID, PR number and node, exact current
head SHA, current protected `main` commit (not just the PR merge base), and
expected squash tree for that base and head. Recheck the binding before marking
the selected draft ready, if needed, and again immediately before squash. On
any drift, stop and reconcile; obtain a new owner decision for the exact
binding before proceeding. Only the owner may personally mark the selected
draft ready. Readiness can trigger normal CI; it does not create a signed
review. No agent may invoke the exception, mark a PR ready for it, approve,
merge, arm auto-merge, bypass controls, or change protections.

CI stays available on its normal triggers. The owner may choose to use CI, but
neither a run nor a pass is required for this exception. Preserve actual check
states, original review attempts and findings on their exact revisions. Keep
unresolved findings visible. Read back the resulting squash commit and record
its actual parent, tree, and signature verification separately from the owner
decision. An owner squash, even with a verified commit signature, is not
signed-review, Reviewer App delivery, or Factory qualification evidence and
cannot satisfy those separate release requirements.
Ordinary delivery still requires the incumbent independent review, exact
required CI, and Reviewer App approval and squash.

This contract grants no capability and changes no live controls. A PR proposing
this transition cannot authorize its own merge. Before it takes effect, the
owner must expressly adopt the transition for that exact binding, superseding
the incumbent independent-CI requirement for that personal action only, and
personally squash the PR using the existing capability.

The controls diagnostic remains observational. From trusted source, run
`python3 -I -B scripts/review_controls_diagnostic.py`
with a JSON object on stdin containing the independently captured `repository`
(merge settings included), effective branch `rules`, and detailed `rulesets`.
The offline command rejects duplicate JSON fields. Its `controls_sha256` is the
digest of canonical, unfiltered `[repository, rules, rulesets]`, not raw stdin.
`manual_squash_independent_ci_layer` identifies a proven extra, non-bypassable
CI-only ruleset if incumbent controls still pass without it. With compatible
incumbent controls and no proven extra layer it reports `null`; incompatible
controls fail. This result is not an owner-path prerequisite, merge authority,
or proof of CI execution or success. Output from unauthenticated input is not
evidence of live configuration. The diagnostic changes neither the App nor any
rules.
