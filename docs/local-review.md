# Automatic originating-account review

The authoring agent coordinates fresh independent review before ready PR creation,
and again after the head, current main/base, merge-base or raw enrollment policy
changes. Prefer a qualified route on the PR-creation account; when no such cloud
route exists use this qualified local capture. Unknown account identity or runtime
blocks delivery. The operator is not the technical reviewer.

`scripts/local_review.py` captures one fresh no-tool Codex turn. It verifies the
actual account before and after, the explicitly enrolled credential store/profile
and CLI version, exact source tuple, clean worktree, raw policy and textual diff.
It retains the one-MiB ordinary input limit. Binary, empty, oversized or incomplete
input refuses; no earlier report can substitute for the current report. The CLI
ignores candidate rules and user configuration, uses frozen reviewer instructions,
and runs in a private disposable directory. All child processes have time/output
bounds and their process groups are terminated and reaped.

The tuple binds immutable repository ID `1459458379`, exactly one observed phase
(`KleinPerkins/dev-temp` or `KleinPerkins/dev`), head/base/merge-base, diff digest,
raw policy digest and opaque originating account. A `dev-temp` receipt is stale
after rename. Predecessor ID `1278387789` never qualifies under either name.

The result is `g1-local-review/v1`, an operationally trusted local capture, not a
provider signature or protection from an owner with equivalent privileges. It
cannot establish the PR's originating account. `scripts/create_review_pr.py`
captures that independently during actual PR creation. Publish the unedited
receipt after fixing findings and recapturing the final tuple.

The registry binds the two enrolled account routes to their qualified CLI,
credential store, capture/creation adapters, reviewer instructions and observed
startup notices. Any change to these bindings requires fresh qualification.
Do not copy canary qualification. The preparation record must include actual
positive and seeded-defect captures from each account and their independent
review. These ordinary captures do not establish full-tree bootstrap review,
actual PR creation, hosted checks or App readiness. Enabled source entries alone
do not activate a writer: publication and the privileged App remain separately
gated by the exact administrative release and live qualification.

## Portable review

The portable framework uses one protected runner and a versioned rubric. The
reviewer returns evidence about coverage and findings. Dev accepts complete
coverage with zero P0–P2 findings. The runner records each attempt in a private
progress file. The App uses the published result to verify the current PR, head,
base, diff and policy before it approves and merges.

After activation, open drafts with ordinary GitHub access. Keep the reviewing
checkout clean and fetch the current base. Put the selected route and fallbacks
in order in a private JSON file with mode 0600. The top-level fields are
`scope: personal` and `routes`. Each route has a `name`, `kind`, the authorized
`repository_id`, and a `timeout` in seconds. Add the fields for the chosen adapter.

| Adapter | Additional fields |
| --- | --- |
| `local` | `port` and `model` for an OpenAI-compatible service on this machine |
| `codex` | Absolute `cli` and `profile` paths and `credential_store` |
| `agent` | `argv` beginning with the absolute path to a trusted adapter program |

The agent adapter receives one JSON packet on standard input with the review
instructions and input. It must open a fresh, no-tool review session and return
the direct JSON result on standard output. Treat the adapter as trusted local
tooling. Credentials and model configuration belong to the environment running
the reviewer. Set routes only for repositories whose code that reviewer is
authorized to see.

```sh
python3 -I -B scripts/review_runner.py request --pr 123 --config /private/review-routes.json --state /private/review-123
python3 -I -B scripts/review_runner.py status --state /private/review-123
python3 -I -B scripts/review_runner.py ready --pr 123
```

Use `--context path` to include another tracked text file from the frozen
revisions when coverage requires it. Address blockers and request a fresh
review. A reviewer reporting a resolved blocker must supply the same finding ID
and supporting evidence. If the base or policy moves, capture against the new
base. If a ready PR becomes stale, refresh the review and CI before merge.

If Dev rejects the review before dispatch, the private progress record identifies
the check that stopped it. For example, if the exact change or requested context
could not be prepared, the record confirms that no reviewer started and omits
the underlying error and review inputs.

P3 issues use the evidence in the App-approved report for the merged revision.
The follow-up job runs after merge and reconciles missed writes independently.
Each issue includes the expected behavior, affected code, triggering scenario
and acceptance check.

Run the review tooling from the protected base checkout or its verified
installation and point `--repo` at the clean candidate checkout. Keep the
reviewer's configuration and GitHub publication credentials under the control
of the trusted runner. The current operational trust model assumes the
authoring environment and runner follow this boundary.

### Signed review enrollment

Source staging supplies the broker and verification support. A protected
enrollment activates signing by recording the runner's Ed25519 public keys
in `portable_review_signers`, the dedicated publishing App ID in
`portable_review_tag_writer`, and the active tag ruleset ID and GitHub
`updated_at` value in `portable_review_tag_ruleset` and
`portable_review_tag_ruleset_revision`. All fields belong to the protected
base. Allow only the broker App to bypass creation, update, and deletion in
`refs/tags/dev-review/*/*`. The owner must verify the bypass list before
pinning the GitHub ruleset revision. Read-only consumers compare that revision
and verify the bypass list whenever GitHub provides it.

Install the protected runner source under a dedicated non-root Unix account.
Only that account can read the signing key, the publishing App private key,
and the reviewer configuration. The author account runs Factory or another
client and may reach the Unix socket. Configure the broker with the author
UID, exact repository, and dedicated socket group containing only the author
and broker. Use separate protected directories for its source,
private state, key files, and socket. The broker verifies the peer UID and
pulls the PR from the fixed public repository, checks its installed source
against protected main, and obtains a fresh report through an enrolled
hosted or local route. Signed local HTTP review uses a Unix socket with a
verified service UID outside the author account. Unauthenticated loopback
HTTP is a legacy transport. The author can send a PR number and optionally choose
among vetted routes. The request format has no report submission field.

An author invokes `review_runner.py request --broker-socket PATH --state PATH
--pr NUMBER`, then uses the existing `ready` command once a signed review
passes. The broker signs the record, including its exact PR tuple and history
sequence, and appends it as a protected Git tag. In signed mode the App and
readiness use this history, including earlier blockers. GitHub comment
permissions grant no authority over signed admission. The follow-up workflow
uses the record covered by the App approval on the merged revision.

Prove the canary with separate runner and author accounts and an owner-read
tag ruleset. Run Factory with the Codex executable and configuration denied.
Verify that the author cannot read either key, create a protected review ref,
or clear the gate with a comment. Then verify the broker's accepted signature,
exact hosted CI, App squash and any resulting P3 issue on the public canary.
