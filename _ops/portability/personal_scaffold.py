"""Select a personal scaffold's destination and bind its replay journal."""
import fcntl
from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from personal_scope import absolute_directory, child_directory, operator_home, read_regular

LAYOUT = ("personal", "src", "KleinPerkins")
CAPABILITY_LAYOUT = ("capabilities",)


class ScaffoldMismatch(ValueError):
    """The selection is ineligible or its checkout differs from the creation record."""


def check_new_name(name, *, capability=False):
    reserved_platform = name.casefold() == "repo-platform" and (not capability or name != "repo-platform")
    role = "capability" if capability else "product"
    if (not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,99}", name)
            or name.endswith(".") or name.lower().endswith(".git")
            or reserved_platform or name.casefold() == "dev-main-sync"):
        raise ScaffoldMismatch(f"expected a new personal {role} name")
    # Direct calls to the acquisition helper must honor Dev's excluded and enrolled names.
    policy = Path(__file__).resolve().parents[1] / "baseline/delivery-policy.py"
    disposition = subprocess.check_output(
        [sys.executable, "-I", "-B", str(policy), "classify", f"KleinPerkins/{name}"],
        text=True,
    ).strip()
    if disposition != "unenrolled":
        raise ScaffoldMismatch(f"Dev policy allows personal creation only for an unenrolled {role}")


def check_product_name(name):
    check_new_name(name)


def owner_location(fixture, *, capability=False):
    # Resolve only the system temp alias. Never follow a fixture child link.
    layout = CAPABILITY_LAYOUT if capability else LAYOUT
    if fixture:
        bases = [Path("/tmp")]
        if sys.platform == "darwin":
            bases.append(Path(subprocess.check_output(
                ["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"], text=True).strip()))
        supplied = Path(fixture)
        for base in bases:
            physical = base.resolve(strict=True)
            for prefix in (base, physical):
                if supplied != prefix and supplied.is_relative_to(prefix) and ".." not in supplied.parts:
                    root = physical / supplied.relative_to(prefix)
                    break
            else:
                continue
            break
        else:
            raise ValueError("expected a disposable child of the system temporary directory")
        parts = layout
    else:
        root = operator_home()
        parts = ("dev", *layout)
    return root, parts


def target(name, fixture, resume, *, acquire=False, capability=False, foundation=False):
    check_new_name(name, capability=capability)
    if foundation and name != "repo-platform":
        raise ScaffoldMismatch("expected the repo-platform foundation")
    if capability and acquire and not fixture and not foundation:
        raise ScaffoldMismatch("Personal capability creation requires governed capability enrollment")
    root, parts = owner_location(fixture, capability=capability)
    if any(key in os.environ for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR",
            "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
            "GIT_NAMESPACE", "GIT_QUARANTINE_PATH")):
        raise ValueError("redirected Git storage")
    fd = absolute_directory(root)
    try:
        if os.fstat(fd).st_uid != os.getuid():
            raise ValueError("operator-owned root required")
        owner = child_directory(fd, parts)
        try:
            if acquire:
                if not os.path.samestat(os.stat("."), os.fstat(owner)):
                    raise ValueError("selected owner directory changed")
                if not resume:
                    os.mkdir(name, mode=0o700, dir_fd=owner)
                selected = child_directory(owner, (name,))
                try:
                    if not resume and os.listdir(selected):
                        raise ValueError("new checkout is no longer empty")
                    return node_id(os.fstat(selected))
                finally:
                    os.close(selected)
            if resume:
                checkout = child_directory(owner, (name, ".git"))
                os.close(checkout)
            else:
                try:
                    os.stat(name, dir_fd=owner, follow_symlinks=False)
                except FileNotFoundError:
                    pass
                else:
                    raise ValueError("target already occupied")
        finally:
            os.close(owner)
    finally:
        os.close(fd)
    return root.joinpath(*parts, name)


def node_id(info):
    return f"{info.st_dev}:{info.st_ino}"


def check_checkout(path, expected, *, lock=False):
    selected = absolute_directory(path)
    try:
        info = os.fstat(selected)
        if (node_id(info) != expected or not os.path.samestat(info, os.fstat(9))
                or not os.path.samestat(info, os.stat("."))):
            raise ValueError("selected checkout location changed")
        if lock:
            fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(selected)


def binding(checkout, fixture, repository_id):
    def git(*args):
        return subprocess.check_output(["git", *args], text=True).strip()

    if checkout != Path.cwd() or not os.path.samestat(os.fstat(9), checkout.lstat()):
        raise ValueError("pinned checkout location changed")
    gitdir = checkout / ".git"
    if (git("rev-parse", "--show-toplevel") != str(checkout)
            or git("rev-parse", "--absolute-git-dir") != str(gitdir)
            or git("rev-parse", "--path-format=absolute", "--git-common-dir") != str(gitdir)
            or git("rev-parse", "--path-format=absolute", "--git-path", "hooks") != str(gitdir / "hooks")
            or git("symbolic-ref", "--short", "HEAD") != "main"):
        raise ValueError("expected a primary main checkout with repository-local hooks")
    return checkout_binding(checkout, fixture, repository_id, checkout.lstat(), gitdir.lstat())


def checkout_binding(checkout, fixture, repository_id, checkout_info, git_info):
    """Identity recorded when the personal scaffold first acquires the checkout."""
    identity = [str(checkout), "fixture" if fixture else "personal", repository_id]
    for info in (checkout_info, git_info):
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError("expected an operator-owned checkout")
        identity.extend((info.st_dev, info.st_ino))
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


@contextmanager
def open_created_checkout(name, fixture=None, supplied_id=None):
    """Keep the checkout pinned and compare its creator and Git records again on exit."""
    check_product_name(name)
    if fixture == "" or (supplied_id is not None and
            (not fixture or not re.fullmatch(r"[0-9]+", supplied_id) or not supplied_id.strip("0"))):
        raise ScaffoldMismatch("an explicit fixture repository ID requires a positive ID and --fixture-root")
    def require(operation, reason, *args):
        try:
            return operation(*args)
        except (OSError, ValueError) as error:
            raise ScaffoldMismatch(reason) from error

    root, parts = require(owner_location, "the Personal checkout root selection is invalid", fixture)
    checkout = root.joinpath(*parts, name)
    with ExitStack() as stack:
        def hold(fd):
            stack.callback(os.close, fd)
            return fd

        base = hold(require(absolute_directory, "the Personal checkout root cannot be opened safely", root))
        if os.fstat(base).st_uid != os.getuid():
            raise ScaffoldMismatch("operator-owned root required")
        selected = hold(require(child_directory, "the selected Personal checkout is missing or cannot be opened safely",
                                base, (*parts, name)))
        try:
            fcntl.flock(selected, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ScaffoldMismatch("the selected checkout is busy") from error
        git = hold(require(child_directory, "the selected checkout has no accessible primary Git directory",
                           selected, (".git",)))
        state_name = "doc-warden-new-repo.json"
        saved = require(read_regular, "the creation record is missing or cannot be read safely", git, state_name)
        try:
            state = json.loads(saved)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ScaffoldMismatch("the creation record is unreadable") from error
        slug = "KleinPerkins/" + name
        if (not isinstance(state, dict) or state.get("schema") != "dev-new-repo-operation/v2"
                or state.get("repository") != slug or state.get("test_sharding_required") is not True
                or "github_repository_id" not in state):
            raise ScaffoldMismatch("the creation record does not identify the selected personal product")
        recorded_id = state.get("github_repository_id")
        if recorded_id is not None and (type(recorded_id) is not int or recorded_id <= 0):
            raise ScaffoldMismatch("the creation record has an invalid repository ID")
        # The creator binds the exact fixture argument before a provider ID is recorded.
        # A live checkout always binds the empty fixture argument.
        fixture_id = supplied_id or ""
        if fixture and recorded_id is not None:
            if supplied_id is not None and supplied_id.lstrip("0") != str(recorded_id):
                raise ScaffoldMismatch("the supplied fixture ID differs from the recorded repository ID")
            fixture_id = supplied_id or str(recorded_id)
        expected = checkout_binding(checkout, fixture, fixture_id, os.fstat(selected), os.fstat(git))
        if state.get("personal_checkout") != expected:
            if fixture and supplied_id is None:
                raise ScaffoldMismatch("creation binding does not match. Supply the original --fixture-repository-id if one was used")
            raise ScaffoldMismatch("the creation record does not match this checkout and Git directory")
        config = require(read_regular, "the selected Git config is missing or cannot be read safely", git, "config")
        origin = subprocess.run(
            ["/usr/bin/git", "config", "--no-includes", "--file", "-", "--null", "--get-all", "remote.origin.url"],
            input=config, capture_output=True, timeout=5, cwd="/",
            env={"PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"},
        )
        if origin.returncode or origin.stdout != ("git@github.com:" + slug + ".git\0").encode():
            raise ScaffoldMismatch("the selected Git config must contain the single original scaffold origin")
        yield checkout, selected, saved, recorded_id
        changed = "the selected checkout changed during inspection"
        current = hold(require(absolute_directory, changed, checkout))
        current_git = hold(require(child_directory, changed, current, (".git",)))
        if (not os.path.samestat(os.fstat(current), os.fstat(selected))
                or not os.path.samestat(os.fstat(current_git), os.fstat(git))
                or require(read_regular, changed, current_git, state_name) != saved
                or require(read_regular, changed, current_git, "config") != config):
            raise ScaffoldMismatch(changed)


def stage(checkout, operation, phase, action_digest):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "doc-warden/v2"))
    from doc_warden.operation_store import load_preview
    from doc_warden.scaffold import REQUIRED_BASELINE
    from doc_warden.transactions import verified_applied_paths

    transitions = {"initial": "creation_snapshot", "remote": "projection_update"}
    preview = load_preview(operation, action_digest)
    if preview.repo != checkout.resolve(strict=True) or preview.transition != transitions.get(phase):
        raise ValueError("scaffold operation identity changed")
    owned = verified_applied_paths(preview)
    if phase == "initial":
        owned.update((*REQUIRED_BASELINE, ".github/test-sharding-required.json", ".github/test-shards.json"))
    git = ["git", "-C", str(checkout)]
    paths = subprocess.check_output([*git, "ls-files", "-z", "-m", "-o", "--exclude-standard"])
    paths += subprocess.check_output([*git, "diff", "--cached", "--name-only", "--no-renames", "-z"])
    if {os.fsdecode(p) for p in paths.split(b"\0") if p} - owned:
        raise ValueError("checkout contains unrelated work; preserve it before resuming")
    subprocess.run([*git, "--literal-pathspecs", "add", "--", *sorted(owned)], check=True)


def publish_pinned_main(checkout, selected, expected_origin, *, verify_creation):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "doc-warden/v2"))
    from doc_warden.canonical import atomic_write, canonical_json, contained_path, parse_json_object

    checkout = checkout.resolve(strict=True)
    main = "refs/heads/main"
    tracking = "refs/remotes/origin/main"
    expected = f"{selected}\t{main}\n".encode()
    journal_path = ".git/doc-warden-new-repo.json"
    journal = parse_json_object(contained_path(checkout, journal_path).read_bytes())
    attempted = journal.get("publication_commit")
    phase = journal.get("phase")
    intent = journal["replay_intent"]
    name = intent.get("name")
    repository = f"KleinPerkins/{name}"
    recorded = journal.get("github_repository_id")
    operation = journal.get("remote_operation_id")
    if (not re.fullmatch("[0-9a-f]{40}", selected)
            or journal.get("publication_head") != selected
            or not isinstance(intent.get("review_package"), dict)
            or intent["origin"] != expected_origin
            or not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", name)
            or journal.get("repository") != repository or intent.get("repository") != repository
            or intent.get("visibility") not in ("private", "public")
            or not isinstance(intent.get("description"), str)
            or not operation or intent.get("marker") != f"https://doc-warden.invalid/operations/{operation}"
            or intent.get("initial_commit_message") != f"init: scaffold {repository} (born v2)"
            or type(recorded) is not int or recorded <= 0
            or (phase, attempted) not in (("second-committed", None), ("publication-attempted", selected))):
        raise ValueError("pinned publication does not match the creation journal")
    verify_creation(checkout, selected, journal)

    def git(*args, check=True):
        return subprocess.run(
            ["git", "-C", str(checkout), *args], check=check, capture_output=True, timeout=60,
            env={**os.environ, "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1"},
        )

    def config(key):
        result = git("config", "--null", "--get-all", key, check=False)
        if result.returncode == 1 and not result.stdout:
            return b""
        result.check_returncode()
        return result.stdout

    def check_origin():
        origin = (expected_origin + "\n").encode()
        keys = git("config", "--null", "--name-only", "--get-regexp", r"^remote\.").stdout
        if (set(keys.rstrip(b"\0").split(b"\0")) != {b"remote.origin.url", b"remote.origin.fetch"}
                or config("remote.origin.url") != expected_origin.encode() + b"\0"
                or config("remote.origin.fetch") != b"+refs/heads/*:refs/remotes/origin/*\0"
                or git("remote", "get-url", "--all", "origin").stdout != origin
                or git("remote", "get-url", "--push", "--all", "origin").stdout != origin
                or git("ls-remote", "--get-url", "--", expected_origin).stdout != origin
                or git("remote", "get-url", "--all", expected_origin, check=False).returncode != 2):
            raise ValueError("origin transport or fetch mapping differs; refusing pinned publication or tracking")

    def check_main_and_origin():
        if (git("symbolic-ref", "HEAD").stdout != (main + "\n").encode()
                or git("rev-parse", "--verify", main).stdout != (selected + "\n").encode()):
            raise ValueError("local main changed; refusing pinned publication or tracking")
        check_origin()

    def check_local_tracking():
        remote, merge = config("branch.main.remote"), config("branch.main.merge")
        if (remote, merge) not in {(b"", b""), (b"origin\0", (main + "\0").encode())}:
            raise ValueError("existing local main tracking differs; refusing pinned publication or tracking")
        if git("symbolic-ref", "--quiet", tracking, check=False).returncode != 1:
            raise ValueError("local tracking ref is not a direct ref; refusing pinned publication or tracking")
        existing = git("rev-parse", "--verify", "--quiet", tracking, check=False)
        if existing.returncode == 0 and existing.stdout == (selected + "\n").encode():
            return remote, True
        if existing.returncode == 1 and not existing.stdout:
            return remote, False
        raise ValueError("existing local tracking ref differs; refusing pinned publication or tracking")

    check_main_and_origin()
    check_local_tracking()
    metadata = json.loads(subprocess.check_output(
        ["gh", "api", "--hostname", "github.com", f"repos/{repository}"], stderr=subprocess.DEVNULL, timeout=60,
    ))
    if (not isinstance(metadata, dict)
            or type(metadata.get("id")) is not int or metadata["id"] != recorded
            or not isinstance(metadata.get("full_name"), str)
            or metadata["full_name"].casefold() != repository.casefold()
            or metadata.get("visibility") != intent["visibility"]
            or ("" if metadata.get("description") is None else metadata["description"]) != intent["description"]
            or metadata.get("homepage") not in (None, "")):
        raise ValueError("remote creation identity is inconsistent")
    observed = git("ls-remote", "--quiet", "--refs", "--", expected_origin, main).stdout
    if not observed and attempted is None:
        check_main_and_origin()
        check_local_tracking()
        # Use a push-only remote: Git may apply origin's fetch mapping to a literal URL.
        name = "doc-warden-publish"
        push_config = ("-c", f"remote.{name}.url={expected_origin}")
        if git(*push_config, "ls-remote", "--get-url", "--", name).stdout != (expected_origin + "\n").encode():
            raise ValueError("push-only remote differs from the pinned destination")
        # An ambiguous transfer can be observed again, but never retried blindly.
        journal.update(phase="publication-attempted", publication_commit=selected)
        atomic_write(checkout, journal_path, canonical_json(journal))
        try:
            result = git(*push_config, "push", "--no-follow-tags", f"--force-with-lease={main}:",
                         "--", name, f"{selected}:{main}", check=False)
            if result.returncode:
                print("dev-new-repo: push reported an error; verifying destination", file=sys.stderr)
        except subprocess.TimeoutExpired:
            print("dev-new-repo: push timed out; verifying destination", file=sys.stderr)
        check_origin()
        observed = git("ls-remote", "--quiet", "--refs", "--", expected_origin, main).stdout
    if observed != expected:
        raise ValueError("pinned publication remains pending; resume only verifies the attempted destination"
                         if not observed else "destination main differs from the verified commit")
    check_main_and_origin()
    remote, tracking_exists = check_local_tracking()
    if not tracking_exists:
        git("update-ref", "--no-deref", tracking, selected, "")
    if not remote:
        check_main_and_origin()
        if config("branch.main.remote") or config("branch.main.merge"):
            raise ValueError("verified publication; preserved newly configured local main tracking")
        git("branch", f"--set-upstream-to={tracking}", "main")


if __name__ == "__main__":
    try:
        action, name, fixture, option, *extra = sys.argv[1:]
        if len(extra) != (1 if action == "stage" else 0):
            raise ValueError("invalid personal scaffold arguments")
        if action in {"target", "acquire", "capability-target", "capability-acquire", "capability-foundation"}:
            foundation = action == "capability-foundation"
            print(target(name, fixture, option == "1", acquire=foundation or action.endswith("acquire"),
                         capability=action.startswith("capability-"), foundation=foundation))
        elif action in {"check", "lock"}:
            check_checkout(Path(name), fixture, lock=action == "lock")
        elif action == "binding":
            print(binding(Path(name), fixture, option))
        elif action == "stage":
            stage(Path(name), fixture, option, extra[0])
        elif action == "publish-pinned":
            authority = Path(__file__).resolve().parents[2]
            sys.path.insert(0, str(authority / "_ops/doc-warden/v2"))
            from doc_warden.canonical import canonical_json
            from doc_warden.scaffold import verify_publication_package

            def verify_creation(checkout, commit, journal):
                intent = journal["replay_intent"]
                if intent["origin"] != f"git@github.com:{journal.get('repository')}.git":
                    raise ValueError("pinned publication origin mismatch")
                verify_publication_package(
                    checkout, authority, intent["name"], canonical_json(intent["review_package"]).decode(),
                    commit, journal["repository_key"], journal["greenfield_operation_id"],
                )

            publish_pinned_main(Path(name), fixture, option, verify_creation=verify_creation)
        else:
            raise ValueError("unknown personal scaffold action")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"dev-new-repo: {error}")
