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

For an enabled ordinary review, use `status` to read `failure_code` on a
stopped attempt. Once the protected policy confirms ordinary review, a later
preflight failure records its code even if the envelope could not be built.
Before policy confirmation, use the preflight explanation.

| Code | What to check |
| --- | --- |
| `preparation_rejected` | No reviewer started. Check the preflight reason and, if present, the complete envelope size. |
| `child_start_failed` | The local launch failed. Check the approved executable and local prerequisites. |
| `child_nonzero` | The local child exited unsuccessfully. Read `exit_status`; it does not establish a provider cause. |
| `deadline` | The runner reached its child I/O or final-wait deadline. This does not establish child lifetime or a provider timeout. |
| `output_limit` | Child output, the final report, or a local response exceeded its output limit. This is not the input limit. |
| `final_report_missing` | The Codex child exited successfully without an available regular final report file. |
| `output_incomplete` | Required result or completion evidence was absent, or the local response explicitly reported `finish_reason: length`. |
| `invalid_event_stream` | The event parser found malformed, invalid or out-of-order events. Check adapter compatibility. |
| `capture_rejected` | The returned capture failed the adapter's checks without a more specific diagnosis. |
| `report_rejected` | The parsed report failed Dev's schema or referred to a finding resolution outside the inherited history. |
| `publication_failed` | A validated result exists but publication stopped before the POST. Recheck the frozen inputs, history and record. |
| `publication_unconfirmed` | Publication was attempted without a matching authenticated acknowledgment. Reconcile the original attempt with hosted history before any further action. |
| `unknown` | The runner did not identify a more specific failure. Do not infer a provider, account, or size cause. |

Failed and published attempt rows include the last recorded stage, elapsed
local attempt time in milliseconds, complete envelope size and indicators for
observed turn, usable result, publication attempt and confirmation. Actual
adapter input bytes, output bytes read, final report file size and child exit
status appear only when known. Child output counts stdout and stderr together
and may be partial. Elapsed time includes local setup and, if reached, the
publication recheck. Missing facts are not evidence that an event did not occur.

The codes do not expose child output or exception text, establish provider
receipt, or authorize a retry. The absence of a turn marker is not evidence that
no provider request occurred. Keep the draft and follow
[the unavailable-review procedure](github-delivery.md#troubleshoot-an-unavailable-review).

P3 issues use the evidence in the App-approved report for the merged revision.
The follow-up job runs after merge and reconciles missed writes independently.
Each issue includes the expected behavior, affected code, triggering scenario
and acceptance check.

Run the review tooling from the protected base checkout or its verified
installation and point `--repo` at the clean candidate checkout. Keep the
reviewer's configuration and GitHub publication credentials under the control
of the trusted runner. The current operational trust model assumes the
authoring environment and runner follow this boundary.
