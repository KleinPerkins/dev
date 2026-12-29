# Install or recover the ordinary Dev reviewer

Use these commands from the **protected Dev release**, not from the PR under
review. This is the existing Personal `bundled-chatgpt-codex` route for
`KleinPerkins/dev` (ID `1459458379`), with the file store, a 360-second timeout,
and no fallback. It does not install Codex, configure an account, or enable
review delivery. Existing explicit runner selections remain available.

## Install and verify

1. Use the already authorized, owner-selected absolute paths to the qualified
   bundled Codex entry point and its existing Personal profile. Verify the
   incumbent provider, account and included-only subscription with no paid
   fallback under the existing owner procedure. For a routine bundled update,
   requalify the actual signed app and embedded executable, version, and
   protected runner's command and output contract offline. Use a disposable,
   network-denied profile for compatibility tests. Do not rely on an old
   executable hash, `PATH`, `CODEX_HOME`, or another review lane's account.
2. Install and check, using those paths in place of the examples:

   ```sh
   bash bootstrap.sh --reviewer install --cli '/absolute/approved/codex' \
     --profile '/absolute/existing/reviewer-profile'
   bash bootstrap.sh --reviewer check
   ```

   This bounded bootstrap route writes only `~/.dev-review/routes.json`, owned
   by the invoking user (directory `0700`, descriptor `0600`). The descriptor
   contains the tracked route constants and two local paths, never credential
   contents. For the existing profile and file store, install checks only
   presence, ownership, file type and Unix mode metadata. It does not inspect
   credential ACLs or contents, verify their effective custody, run Codex, query
   GitHub, or contact a provider. Keep using the owner's existing qualification
   to verify profile and credential custody. Repeat the same command, or
   `bash bootstrap.sh --reviewer install` with an existing valid descriptor,
   to verify without rewriting anything. Ordinary broad bootstrap and
   installed-host `make verify` only report an advisory; they never select a
   reviewer or make it a prerequisite for other Dev setup.
3. The check is a local descriptor and prerequisite check, not evidence of
   account identity, runtime qualification, dispatch, CI, or App delivery.
   Before an actual request apply the normal [review and delivery gates](../github-delivery.md).
   The protected runner discovers the standard descriptor when no `--config`
   is given. To keep using an existing explicit selection, pass its path with
   `--config` to `request`, or use `--reviewer check --config` for an offline
   format and scope check. An explicit bad path never falls back to the
   standard descriptor.

## Recover or reconstruct

- **Descriptor deleted or new approved host:** Re-run the install command with
  the qualified executable and current authorized existing profile on that
  host. Do not recreate JSON from a transcript, copy credentials, or substitute
  a route or account. If the authorized binding is unknown or absent, stop
  until its custodian can identify or restore it under the existing procedure.
- **Existing file invalid, unsafe or different:** Keep it unchanged. Inspect
  ownership, mode and the intended selection privately. Once its owner confirms
  it should be replaced, move only the rejected descriptor aside to private
  storage, then install and check. If the directory is unsafe, resolve that
  separately with its owner. Do not follow a symlink or fix its target in place.
  If it is a working explicit selection, keep using it with `--config`.
- **Standard location rejected:** Check the ownership and writable directories
  along the home path, including alias names and their targets. An owner- or
  system-owned alias through stable ancestry is allowed. A trusted sticky shared
  ancestor is allowed when each used name is protected; writable non-sticky
  ancestry is not. On macOS, the check also refuses ACL grants that could let
  another principal change an ancestor or access the private reviewer path.
  Installation refuses unsafe inheritable grants before creating the affected
  directory or descriptor. Linux uses the POSIX ACL mode mask. If the platform
  cannot report supported access metadata, the standard route stops rather
  than claiming privacy. Do not strip ACLs, change broad home permissions, or
  relocate an existing profile to make the check pass.
- **Executable or file-store prerequisite missing:** Restore or requalify the
  same runtime and approved profile using their existing owner procedures. If a
  qualified update kept both paths, no descriptor rewrite is needed. If a path
  changed, confirm the same route and account before moving the stale descriptor
  aside and running install with the updated binding.
- **Request stopped:** Keep any PR draft. Use `review_runner.py status --state`
  with the original private state directory, and reconcile any uncertain
  dispatch or publication before deciding whether to request anything again.
  A descriptor problem is not proof about an earlier attempt. Do not share the
  descriptor contents, credential data, or private account identifiers.
