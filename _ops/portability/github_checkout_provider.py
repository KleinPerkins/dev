"""Read GitHub checkout authority by immutable repository ID."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from math import ceil
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.parse import quote, unquote

from personal_checkout_inventory import Refused
from personal_package_files import verified_executable_copy
from personal_scope import operator_home


MAX_RESPONSE_BYTES = 256 * 1024
READ_ROUTE = re.compile(r"/repositories/[1-9][0-9]*(?:/branches/([A-Za-z0-9_.~%-]+))?")
FORBIDDEN_REF_CHARACTERS = re.compile(r"[\x00-\x20\x7f~^:?*\[\\]")
TRANSPORT_RETRY_DELAYS = (2, 5)
PUBLIC_REQUEST_TIMEOUT_SECONDS = 15
PUBLIC_RESPONSE_FOOTER = (
    "\n%{http_code}\n%header{x-ratelimit-remaining}\n%header{x-ratelimit-reset}\n%header{retry-after}"
)
# curl: DNS, connect, partial transfer, timeout, empty response, send, receive, and HTTP/2 stream errors.
TRANSIENT_TRANSPORT_STATUSES = frozenset({6, 7, 18, 28, 52, 55, 56, 92})


class TransientProviderRead(Refused):
    """The fixed endpoint could not complete a transport exchange."""


class GitHubRateLimited(Refused):
    """GitHub throttled an admitted repository read."""

    def __init__(self, status, retry_at):
        self.retry_at = retry_at
        message = f"GitHub rate limit reached for this public repository read (HTTP {status})."
        if retry_at is None:
            message += " GitHub supplied no usable reset time."
        else:
            reset = datetime.fromtimestamp(retry_at, timezone.utc)
            message += f" Retry after {reset:%Y-%m-%d %H:%M:%S UTC}."
        super().__init__(message)


@dataclass(frozen=True)
class GitHubRepositoryObservation:
    repository_id: int
    full_name: str
    default_branch: str
    default_head: str
    private: bool
    branch_protected: bool
    identity_observed_at: int
    ref_observed_at: int


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON field")
        obj[key] = value
    return obj


def validate_branch_name(value):
    """Validate a literal GitHub branch name without resolving revision syntax."""
    # The branch API reads a literal name under refs/heads/. Branch creation
    # rules and CLI shorthand rules do not apply to this read.
    if (not isinstance(value, str) or not value or len(value) > 1024
            or value.endswith(".") or ".." in value or "@{" in value or FORBIDDEN_REF_CHARACTERS.search(value)
            or any(not part or part.startswith(".") or part.endswith(".lock") for part in value.split("/"))):
        raise Refused("GitHub returned an invalid default branch")
    try:
        length = len(value.encode("utf-8"))
    except UnicodeError as error:
        raise Refused("GitHub returned an invalid default branch") from error
    if length > 1024:
        raise Refused("GitHub returned an invalid default branch")
    return value


def _public_response(output):
    # curl appends four bounded fields after the response body, including on
    # HTTP errors. Split from the end so formatted JSON stays intact.
    fields = (output or b"").rsplit(b"\n", 4)
    if len(fields) != 5 or re.fullmatch(rb"[0-9]{3}", fields[1]) is None:
        return b"", b"", b"", b"", b""
    return fields


def _rate_limit(status, remaining, reset, retry_after):
    if status not in {b"403", b"429"}:
        return None
    retry_seconds = int(retry_after) if re.fullmatch(rb"[0-9]{1,9}", retry_after) else None
    exhausted = remaining == b"0"
    if status != b"429" and not exhausted and retry_seconds is None:
        return None
    now = ceil(time.time())
    times = []
    if exhausted and re.fullmatch(rb"[0-9]{1,10}", reset) and int(reset) >= now:
        times.append(int(reset))
    if retry_seconds is not None:
        times.append(now + retry_seconds)
    if status == b"429" and not times and not exhausted:
        # GitHub's minimum wait for throttling with no reported reset.
        times.append(now + 60)
    return GitHubRateLimited(status.decode("ascii"), max(times) if times else None)


def public_github_get(path, *, deadline):
    """Use the fixed GitHub HTTPS endpoint without borrowing account credentials."""
    route = READ_ROUTE.fullmatch(path) if isinstance(path, str) else None
    if route is None:
        raise Refused("the GitHub request is outside the repository read interface")
    encoded_branch = route[1]
    if encoded_branch and quote(validate_branch_name(unquote(encoded_branch)), safe="") != encoded_branch:
        raise Refused("the GitHub branch request is outside the repository read interface")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise Refused("the GitHub repository read exceeded its deadline")
    # Leave time in the overall budget to retry a stalled exchange.
    timeout = min(PUBLIC_REQUEST_TIMEOUT_SECONDS, remaining)
    command = [
        "/usr/bin/curl", "-q", "--silent", "--fail", "--noproxy", "*", "--proto", "=https",
        "--request", "GET", "--max-time", f"{max(0.001, timeout):.3f}",
        "--max-filesize", str(MAX_RESPONSE_BYTES), "--write-out", PUBLIC_RESPONSE_FOOTER,
        "--header", "Accept: application/vnd.github+json",
        "--header", "Cache-Control: no-cache",
        "--header", "X-GitHub-Api-Version: 2022-11-28",
        "--user-agent", "KleinPerkins-dev-checkout-authority",
        "https://api.github.com" + path,
    ]
    try:
        response = subprocess.run(command, env={"PATH": "/usr/bin:/bin"}, capture_output=True,
                                  timeout=timeout, check=True)
        payload, status, _, _, _ = _public_response(response.stdout)
        if status != b"200" or len(payload) > MAX_RESPONSE_BYTES:
            raise ValueError("unaccepted GitHub response")
        return json.loads(payload, object_pairs_hook=_unique_object)
    except subprocess.TimeoutExpired as error:
        raise TransientProviderRead("the GitHub transport timed out during the repository read") from error
    except subprocess.CalledProcessError as error:
        _, status, remaining, reset, retry_after = _public_response(error.stdout)
        limited = _rate_limit(status, remaining, reset, retry_after)
        if limited is not None:
            raise limited from error
        if error.returncode in TRANSIENT_TRANSPORT_STATUSES and status in {b"", b"000", b"200"}:
            raise TransientProviderRead("the GitHub transport did not complete the repository read") from error
        if len(status) == 3 and status.isdigit() and status >= b"400":
            raise Refused(f"the GitHub repository response is unavailable (HTTP {status.decode('ascii')})") from error
        raise Refused("the GitHub repository response is unavailable") from error
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError) as error:
        raise Refused("the GitHub repository response is unavailable") from error


def _identity(reply, repository_id):
    if not isinstance(reply, dict) or type(reply.get("id")) is not int or reply["id"] != repository_id:
        raise Refused("GitHub did not confirm the admitted repository ID")
    full_name = reply.get("full_name")
    if (not isinstance(full_name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", full_name)
            or any(part in {".", ".."} for part in full_name.split("/"))):
        raise Refused("GitHub returned an invalid repository name")
    default = validate_branch_name(reply.get("default_branch"))
    private = reply.get("private")
    if type(private) is not bool:
        raise Refused("GitHub did not report the repository visibility")
    return full_name, default, private


def read_github_repository(repository_id, *, deadline, get=public_github_get):
    """Read the repository and ref using one immutable GitHub ID.

    For private repositories the caller supplies the owner-authorized GitHub
    GET transport for the same endpoint. Confirm the default branch selection
    after reading the branch without trusting a potentially reused slug.
    """
    if type(repository_id) is not int or not 0 < repository_id < 2**63:
        raise Refused("an immutable GitHub repository ID is required")
    for delay in (*TRANSPORT_RETRY_DELAYS, None):
        try:
            return _read_repository_once(repository_id, deadline, get)
        except (TransientProviderRead, GitHubRateLimited) as error:
            if delay is None:
                raise
            if isinstance(error, GitHubRateLimited):
                if error.retry_at is None:
                    raise
                delay = max(delay, error.retry_at - time.time())
            if delay >= deadline - time.monotonic():
                raise
            time.sleep(delay)


def _read_repository_once(repository_id, deadline, get):
    # Re-read the entire identity/ref/identity tuple after a transient failure.
    # A partially observed tuple does not carry across attempts.

    def fetch(path):
        if time.monotonic() >= deadline:
            raise Refused("the GitHub repository read exceeded its deadline")
        reply = get(path, deadline=deadline)
        if time.monotonic() >= deadline:
            raise Refused("the GitHub repository read exceeded its deadline")
        return reply

    root = f"/repositories/{repository_id}"
    full_name, default, private = _identity(fetch(root), repository_id)
    branch_path = f"{root}/branches/{quote(default, safe='')}"
    branch = fetch(branch_path)
    ref_time = int(time.time())
    if not isinstance(branch, dict) or branch.get("name") != default:
        raise Refused("GitHub did not confirm the selected default branch")
    commit = branch.get("commit")
    head = commit.get("sha") if isinstance(commit, dict) else None
    protected = branch.get("protected")
    if not isinstance(head, str) or not re.fullmatch(r"[0-9a-f]{40}", head) or type(protected) is not bool:
        raise Refused("GitHub returned invalid default branch evidence")
    if _identity(fetch(root), repository_id) != (full_name, default, private):
        raise Refused("the GitHub repository changed during the default branch read")
    return GitHubRepositoryObservation(repository_id, full_name, default, head, private, protected,
                                       int(time.time()), ref_time)


PERSONAL_ACCOUNT_CONFIG = b"github.com:\n    user: KleinPerkins\n    users:\n        KleinPerkins: {}\n"


@contextmanager
def _sealed_config():
    root = Path("/tmp").resolve(strict=True)
    info = root.stat()
    if info.st_uid != 0 or not (info.st_mode & stat.S_ISVTX):
        raise Refused("the Personal GitHub reader requires the protected system temporary directory")
    with TemporaryDirectory(prefix="dev-personal-gh-", dir=root) as temporary:
        location = Path(temporary)
        fd = os.open(location / "hosts.yml", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400)
        with os.fdopen(fd, "wb") as snapshot:
            snapshot.write(PERSONAL_ACCOUNT_CONFIG)
        location.chmod(0o500)
        try:
            yield location
        finally:
            location.chmod(0o700)


def _admitted_path(path, repository):
    if path in ("/user", repository):
        return True
    prefix = repository + "/branches/"
    if not path.startswith(prefix):
        return False
    encoded = path.removeprefix(prefix)
    return quote(validate_branch_name(unquote(encoded)), safe="") == encoded


def _bounded_command(argv, *, env, cwd, deadline, maximum):
    """Drain both pipes together and stop retaining bytes at the combined limit."""
    with (subprocess.Popen(argv, env=env, cwd=cwd, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True) as child,
          selectors.DefaultSelector() as ready):
        stdout = bytearray()
        stderr = bytearray()
        try:
            ready.register(child.stdout, selectors.EVENT_READ, stdout)
            ready.register(child.stderr, selectors.EVENT_READ, stderr)
            while ready.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(argv, 0)
                for key, _ in ready.select(remaining):
                    space = maximum - len(stdout) - len(stderr)
                    chunk = os.read(key.fd, min(65536, space + 1))
                    if len(chunk) > space:
                        raise Refused("the Personal GitHub response exceeded its read limit")
                    if chunk:
                        key.data.extend(chunk)
                    else:
                        ready.unregister(key.fileobj)
            code = child.wait(timeout=max(0, deadline - time.monotonic()))
            if code:
                raise subprocess.CalledProcessError(code, argv, stderr=bytes(stderr))
            return bytes(stdout)
        finally:
            if ready.get_map() or child.poll() is None:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


@dataclass(frozen=True)
class PersonalGitHubClient:
    binary: Path
    length: int
    digest: str

    def read(self, home, repository_id, expected_name, *, deadline):
        if type(repository_id) is not int or not 0 < repository_id < 2**63:
            raise Refused("an immutable GitHub repository ID is required")
        if time.monotonic() >= deadline:
            raise Refused("the private GitHub read exceeded its deadline")
        try:
            if home != operator_home():
                raise Refused("the Personal GitHub profile must belong to the current operator")
            with (verified_executable_copy(self.binary, self.length, self.digest) as executable,
                  _sealed_config() as config):
                return self._read(executable, home, config, repository_id, expected_name, deadline=deadline)
        except Refused:
            raise
        except (OSError, ValueError):
            raise Refused("the pinned Personal GitHub client or account configuration is unavailable") from None

    def _read(self, executable, home, config, repository_id, expected_name, *, deadline):
        environment = {"HOME": str(home), "GH_CONFIG_DIR": str(config), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                       "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "GH_NO_EXTENSION_UPDATE_NOTIFIER": "1",
                       "GH_TELEMETRY": "false"}

        def command(args, env, limit, maximum=MAX_RESPONSE_BYTES):
            remaining = limit - time.monotonic()
            if remaining <= 0:
                raise Refused("the private GitHub read exceeded its deadline")
            try:
                return _bounded_command([str(executable), *args], env=env, cwd=config,
                                        deadline=min(limit, time.monotonic() + PUBLIC_REQUEST_TIMEOUT_SECONDS),
                                        maximum=maximum)
            except subprocess.TimeoutExpired:
                raise TransientProviderRead("the Personal GitHub read timed out") from None
            except subprocess.CalledProcessError as error:
                if re.search(rb"\(HTTP (?:429|502|503|504)\)", error.stderr or b""):
                    raise TransientProviderRead("the Personal GitHub transport is temporarily unavailable") from None
                raise Refused("the enrolled Personal GitHub account could not complete the read") from None

        credential = command(["auth", "token", "--hostname", "github.com", "--user", "KleinPerkins", "--no-refresh"],
                             environment, deadline, maximum=8192).strip()
        if not re.fullmatch(rb"[!-~]{1,4096}", credential):
            raise Refused("the enrolled Personal GitHub credential is unavailable")
        authenticated = {**environment, "GH_TOKEN": credential.decode("ascii")}

        def request(path, *, deadline):
            if not _admitted_path(path, f"/repositories/{repository_id}"):
                raise Refused("the private GitHub read is outside the selected repository")
            raw = command(["api", "--hostname", "github.com", "--method", "GET",
                           "--header", "Accept: application/vnd.github+json",
                           "--header", "Cache-Control: no-cache",
                           "--header", "X-GitHub-Api-Version: 2022-11-28", path], authenticated, deadline)
            try:
                return json.loads(raw, object_pairs_hook=_unique_object)
            except (ValueError, RecursionError):
                raise Refused("the Personal GitHub metadata response is unavailable") from None

        def confirm_account():
            account = request("/user", deadline=deadline)
            if (not isinstance(account, dict) or type(account.get("id")) is not int
                    or (account["id"], account.get("login")) != (49759187, "KleinPerkins")):
                raise Refused("the enrolled KleinPerkins Personal GitHub account is required")

        confirm_account()
        result = read_github_repository(repository_id, deadline=deadline, get=request)
        confirm_account()
        if not result.private or result.full_name != expected_name:
            raise Refused("the observed private GitHub repository differs from Dev's delivery policy")
        return result
