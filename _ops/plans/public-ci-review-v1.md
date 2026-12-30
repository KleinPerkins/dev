# Public CI and independent review rollout

**Version:** v1
**Status:** DRAFT — 2026-12-07. <!-- TODO: author — update status to ACCEPTED once operator-approved -->
**Date:** 2026-12-07
**Owning repository:** `KleinPerkins/dev` (`~/dev`)
**Plan-type:** standard
**Review provenance:** Draft recovered from staged checkout `bleep/shared-ci-review-v1` at protected base `938c3cca57052e31dde74018af8a252b82504feb`; revised with doc-warden v2 governance, POLICY.md §2 taxonomy, §9 archival, and §12 conventions.

**Goal:** Give an agent one ordinary delivery path — draft, independent review, blocker fix, passing signed review, green hosted CI, and App-owned squash merge — using the shared CI and review framework released from protected Dev main.
**Architecture:** Release the shared framework (CI receipt codec, signed review admission, App merge guard) as one immutable pin from protected Dev main. Distinguish framework readiness from live signer enrollment, rollout, and protected bootstrap. Each target repository uses its next meaningful Factory PR as the live check.
**Tech stack:** GitHub Actions, GitHub App (Chaos Scheduler, ID 4217367), Python 3.12+ on hosted runners, Doc-Warden v2 governance, `dev-ci-aggregate/v1` and `DEV_DELIVERY_CI_V1` receipt schemas.

---

## Global Constraints

- One worker at a time; honor existing Workstream assignments.
- Preserve all source, native tests, and original staged checkout.
- Never change git identity, live enrollment, GitHub settings, push, open a PR, or merge from protected Dev main.
- Protected main must pass its own hosted CI before any pin is claimed.
- Prior owner authorization covers repository-scoped signing publishers and exact review-tag protection for Dev (1459458379) and KP MCP (1460922143) only.
- The old draft is reusable input, not authority. This revision is the approved plan.
- Plans are byte-identical-forever once ACCEPTED; a revision is a new `-v2` with a `Supersedes:` pointer.

## 1. Purpose

The shared CI and review framework consolidates three previously separate concerns — CI aggregate verification, signed independent review, and App-owned delivery — into a single release path from protected Dev main. This plan describes the rollout sequence: release from Dev, prove on the public canary, migrate KP MCP, then deploy to the remaining confirmed public cohort. It distinguishes framework readiness (code released, tests passing, pin established) from live signer enrollment, repository activation, and protected bootstrap.

## 2. Scope and non-goals

**In scope:**
- Release the shared framework from protected Dev main, pinning the protected merge SHA.
- Prove the pin on KleinPerkins/kp-pr-bot-canary: reject stale CI and unsigned review, then take one real Factory PR through a blocker, a fix, a fresh signed pass, green hosted CI, App squash, and green protected main.
- Migrate KP MCP (1460922143) with its existing Factory writer, all six native test groups, and producer-to-verifier regression tests.
- Roll the same pin across the remaining confirmed public cohort, ready repositories first.
- Record the pin and corresponding evidence in the rollout ledger.

**Non-goals:**
- Changing private/no-CI, retired, or excluded repositories.
- Modifying branch protection, signing, release, or deployment protections.
- Installing or repairing the canary broker (host-level privilege required).
- Activating protected bootstrap or signer enrollment as part of this plan.
- Replacing repositories' native test commands or required CI jobs.
- Installing host-level tooling or making system configuration changes.

## 3. Background and context

- **Protected Dev base:** `938c3cca57052e31dde74018af8a252b82504feb` at the audit. The live Dev repository is already enabled with existing `portable_review: v2` and protected main. PR #74 is ordinary protected delivery precedent (draft → review → CI → App squash merge, green push CI). The existing protected ordinary path is the release candidate path; if it cannot admit the candidate, report a blocker.
- **Staged source, preserved:** Seven staged paths in `bleep/shared-ci-review-v1`: `_ops/plans/README.md`, `_ops/plans/public-ci-review-v1.md`, `scripts/delivery_v1/{ci,review}.py`, `scripts/verify.py`, `tests/test_ci.py`, `tests/test_portable_review.py`.
- **Framework readiness:** The shared CI receipt codec (`scripts/delivery_v1/ci.py`), signed review contract (`scripts/delivery_v1/review.py`), App-side integration (`scripts/reviewer_app.py`), and verification (`scripts/verify.py`) are all implemented and tested. 127+ focused tests pass on an isolated scratch checkout.
- **Canary blocker:** The launch service exited 1 and the broker socket refused connections. The model service was running. The owner-only startup log requires privileged access. The canary already had protected review tags. This is a host-level issue, not a framework issue.
- **Protected cohort:** 13 public KleinPerkins repositories listed in `_ops/baseline/delivery-policy.json`. Excluded: Chaos Scheduler, repo-platform's separate enrollment, private/no-CI, and retired.
- **Doc-Warden governance:** This plan follows the POLICY.md §2 taxonomy (Plan), §9 archival rules, and the plan-header template. It is DRAFT and not yet byte-frozen.

## 4. Approach

### Phase 1: Release from protected Dev main

1. Verify the exact base commit (`938c3cca57052e31dde74018af8a252b82504feb`) and all eight staged paths.
2. Run `make verify-ci` from a canonical nonsymlinked temp path on the current protected base with CI-pinned dependencies.
3. Confirm all eight source shards pass: owner contracts, Doc-Warden, scaffold retirement, host-overlay fixtures, interoperability/portability, context measurement, review admission, and CI negative cases.
4. Push the staged changes through the existing protected ordinary delivery path (PR → review → CI → App squash merge). If the existing path cannot admit the candidate, report a blocker.
5. Pin the real protected merge SHA only after its main CI passes. This pin is the immutable reference for all downstream repos.

### Phase 2: Prove on kp-pr-bot-canary

1. Verify the canary's signer, tag rules, App configuration, and CI setup.
2. Exercise one real Factory PR through the full path: blocker, fix, fresh signed pass, green hosted CI, App squash, green protected main.
3. Test rejection of stale CI and unsigned review.
4. Scope Codex isolation to the acceptance process, not a system-wide configuration change.
5. Record evidence in the rollout ledger.

### Phase 3: Activate KP MCP

1. Recheck lead ownership and preserve existing branches.
2. Port the known producer-to-verifier regression tests to the shared contract.
3. Retain six native groups: `bootstrap`, `google`, `snow`, `widget`, `workspace`, `delivery` plus hosted `ci-required`.
4. Verify the publisher, review tags, and App controls.
5. Prove the prepared dependency update (`b22198a8299e99566c019ea9b84e8530178da80c`) as an ordinary Factory change after activation.
6. Preserve Dependabot #3.

### Phase 4: Roll out serially

1. Refresh protected enrollment, visibility, immutable IDs, and track holds in the rollout ledger.
2. Match each active track to its writer.
3. For eligible repositories, confirm differences in native producer output, jobs, signer, and App config.
4. Validate a real merge and green protected main per repo.
5. If the framework needs a fix, release once in Dev, repeat affected canary evidence, and propagate the corrected immutable pin.
6. Do not call a held or blocked repo complete.

### Framework readiness vs. live enrollment

This plan distinguishes three concerns that are often conflated:

- **Framework readiness:** The shared code is released from protected Dev main, pinned by commit SHA, and tested. This is a code artifact. It does not enroll any repository or activate any signer. Dev already has `portable_review: v2` and protected main active; PR #74 is ordinary protected delivery precedent.
- **Protected bootstrap:** The empty-genesis seed is NOT a prerequisite or bypass for this release. Use the existing protected ordinary path for the release candidate; if it cannot admit the candidate, report a blocker.
- **Signed-mode activation:** A repository activates portable review via explicit protected signing-field enrollment after exact prerequisites are met. This is not a universal `staged` → `v2` transition. It is a per-repository action, not a framework release.

## 5. Work items

- **WI-1 — Draft plan with doc-warden v2 governance.** Author `public-ci-review-v1.md` from the recovered draft, add doc-warden header metadata (version, status, date, owning repository, plan-type, review provenance), and add an index row to `_ops/plans/README.md`. DoD: file present, header conformant, README index includes the plan, `doc-warden repair --dry-run` reports clean.
- **WI-2 — Release from protected Dev main.** Push all eight staged paths through the existing protected delivery path (PR → review → CI → App squash merge). Pin the protected merge SHA after main CI passes. DoD: protected merge SHA recorded, main CI green, pin documented in the rollout ledger.
- **WI-3 — Prove on canary.** Exercise the full path on kp-pr-bot-canary: reject stale CI, reject unsigned review, one real PR through blocker → fix → signed pass → green CI → App squash → green main. DoD: canary evidence recorded, ledger updated, rejection tests documented.
- **WI-4 — Migrate KP MCP.** Port producer-to-verifier regression tests, retain six native groups, verify publisher/review tags/App controls, prove dependency update `b22198a`. DoD: KP MCP green on protected main, Dependabot #3 untouched, evidence recorded.
- **WI-5 — Serial rollout.** Refresh enrollment, match writers, validate per-repo merges and green protected main. DoD: all eligible repos migrated, ledger complete, held/blocked repos clearly identified.

## 6. Acceptance criteria

- `make verify-ci` passes all eight shards from a canonical nonsymlinked temp path on protected base `938c3cca57052e31dde74018af8a252b82504feb`.
- All eight staged paths are released from protected Dev main and pinned by a real protected merge SHA.
- kp-pr-bot-canary passes the full path: stale CI rejected, unsigned review rejected, one real Factory PR through blocker → fix → signed pass → green hosted CI → App squash → green protected main.
- KP MCP migrates with all six native test groups, producer-to-verifier regression tests, and the prepared dependency update (`b22198a`).
- The rollout ledger records the pin, current status, and links to verified merges or specific blockers for each repository.
- Private/no-CI, retired, and excluded repositories are not touched.
- The plan header conforms to doc-warden v2 plan-header template; the README index includes the plan.

## 7. Rollback

- Framework release: revert the merge commit on protected Dev main. Existing protected enrollment and repository configurations are unaffected.
- Canary/KP MCP migration: revert the repository's enrollment policy to `staged`, re-verify existing review and CI gates.
- Serial rollout: revert per-repository enrollment one at a time. Each rollback restores the previous protected pin.
- Plan revision: create a new `public-ci-review-v2.md` with a `Supersedes:` pointer; the prior version is never modified.
