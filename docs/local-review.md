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

For enabled ordinary portable v2 review, the complete explicit-context JSON
envelope may be up to 2 MiB (2,097,152 UTF-8 bytes), inclusive. Count the full
diff, supplied context, trusted policy, review history, rubric and response
schema together. A larger envelope is refused before route dispatch. Do not cut
evidence to fit it. This does not enlarge signed or disabled policy paths, the
separate shared-context path, legacy capture, or full-tree seed review. The
60,000-byte GitHub witness still carries only the review result and its bindings.

After activation, open drafts with ordinary GitHub access. Keep the reviewing
checkout clean and fetch the current base. The [Dev reviewer installation
runbook](runbooks/dev-reviewer-installation.md) installs or reconstructs the
existing single bundled Codex route at `~/.dev-review/routes.json`. The runner
uses that descriptor when `--config` is omitted; an explicit `--config` always
wins and is not modified by installation. An invalid or missing selection does
not switch routes.

For existing explicitly selected routes, the private JSON file's top-level
fields are `scope: personal` and `routes`. Each route has a `name`, `kind`, the
authorized `repository_id`, and a `timeout` in seconds. The selected adapter
supplies these additional fields:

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
python3 -I -B scripts/review_runner.py request --pr 123 --state /private/review-123
python3 -I -B scripts/review_runner.py status --state /private/review-123
python3 -I -B scripts/review_runner.py ready --pr 123
```

Use `--context path` to include another tracked text file from the frozen
revisions when coverage requires it. The CLI still sends each available side
explicitly. The separate `shared-blob/v1` capture path is not enabled by the
CLI or by route configuration. Its single qualified ordinary Dev Codex route
would receive `{ "base": "...", "shared_blob": true }` for an exact same-path
match of regular-file text, mode and blob. The marker supplies both sides, not
a deletion. A same-path regular file with changed text and the same mode can
instead use `{ "base": "...", "head_edge_edit": [p, "middle", s] }` when that
row uses fewer canonical JSON bytes than explicit sides. The head is the
first `p` Unicode code points of the base, the literal middle, then the last
`s` base code points (none when `s` is zero), without overlap or normalization.
Absent and mode-different sides stay explicit, as do changed rows without
byte savings.

This format needs an independently qualified verifier of the exact route,
attempt, canonical input and returned capture. Unverified interpretation
cannot produce a witness. An attributed, valid incomplete report still
preserves adverse findings without admitting the PR. Deliver the producer
through the unchanged legacy packet before any separate format enablement.

Address blockers and request a fresh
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

## Frozen synthetic review inputs

The Dev operator approved these two synthetic test inputs for a bounded
conformance check. An independent verifier computed the lengths and SHA-256
digests from the exact frozen input envelopes.

| Case | Envelope bytes | Envelope SHA-256 |
| --- | ---: | --- |
| Explicit | 9208 | `75beb456fe94ee2074cb7eeb8f9a146e764c95015cc7d66d9202cbd087a661c6` |
| Compact | 9261 | `a7e519c9be0c8757ba717a7d466ac0cd0453dd14bae2616e06e628b2daa9bf87` |
