"""Materialize the ordinary Dev route using owner-selected local Codex paths."""
from contextlib import contextmanager, suppress
import importlib.util
import os
from pathlib import Path
import stat
import uuid


DIRECTORY = '.dev-review'
FILENAME = 'routes.json'
MAX_BYTES = 64 * 1024


_spec = importlib.util.spec_from_file_location('review_storage', Path(__file__).with_name('review_storage.py'))
storage = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(storage)
Invalid = storage.Unsafe


def private_mode(info, kind):
    return kind(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077


@contextmanager
def private_directory(home, *, create=False):
    home = storage.safe_home(home)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    trusted = {0, os.getuid()}
    parent = os.open(home, flags)
    created = fd = None
    try:
        try:
            fd = os.open(DIRECTORY, flags, dir_fd=parent)
        except FileNotFoundError:
            if not create:
                raise
            storage.check_acl(parent, trusted, ancestor=True, creating='directory')
            try:
                os.mkdir(DIRECTORY, mode=0o700, dir_fd=parent)
            except FileExistsError:
                pass
            else:
                created = os.stat(DIRECTORY, dir_fd=parent, follow_symlinks=False)
            fd = os.open(DIRECTORY, flags, dir_fd=parent)
        if not private_mode(os.fstat(fd), stat.S_ISDIR):
            raise Invalid('the reviewer directory must be owner-only')
        storage.check_acl(fd, trusted)
        yield fd
    except BaseException:
        if created is not None:
            # Leave pre-existing directories and concurrent placements alone.
            with suppress(OSError):
                if os.path.samestat(created, os.stat(DIRECTORY, dir_fd=parent, follow_symlinks=False)):
                    os.rmdir(DIRECTORY, dir_fd=parent)
        raise
    finally:
        if fd is not None:
            os.close(fd)
        os.close(parent)


def read_file(directory, name):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, 'rb') as source:
        if not private_mode(os.fstat(source.fileno()), stat.S_ISREG):
            raise Invalid('the reviewer descriptor must be an owner-only regular file')
        storage.check_acl(source.fileno(), {0, os.getuid()})
        raw = source.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise Invalid('the reviewer descriptor is too large')
    return raw


def read(home):
    with private_directory(home) as directory:
        return read_file(directory, FILENAME)


def publish(home, raw):
    with private_directory(home, create=True) as directory:
        storage.check_acl(directory, {0, os.getuid()}, creating='file')
        temp = '.routes-' + uuid.uuid4().hex
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, 'wb') as output:
                info = os.fstat(output.fileno())
                if not private_mode(info, stat.S_ISREG):
                    raise Invalid('the staged reviewer descriptor must be an owner-only regular file')
                storage.check_acl(output.fileno(), {0, os.getuid()})
                if info.st_mode & 0o600 != 0o600:
                    raise Invalid('the staged reviewer descriptor must allow owner read and write')
                output.write(raw)
                output.flush()
                os.fsync(output.fileno())
            # The creating write handle can succeed even when inherited ACLs deny a fresh read.
            try:
                staged = read_file(directory, temp)
            except PermissionError as exc:
                raise Invalid('the staged reviewer descriptor is not readable with its inherited permissions') from exc
            if staged != raw:
                raise Invalid('the staged reviewer descriptor changed before publication')
            # Publish complete bytes without replacing a concurrently selected descriptor.
            os.link(temp, FILENAME, src_dir_fd=directory, dst_dir_fd=directory)
        finally:
            os.unlink(temp, dir_fd=directory)


def template(contract):
    try:
        value = contract.parse(Path(__file__).with_name('dev_review_route.json').read_bytes())
        scope = value['scope']
        route, = value['routes']
        if set(value) != {'scope', 'routes'} or scope != 'personal' or set(route) != {
                'name', 'kind', 'repository_id', 'timeout', 'credential_store'}:
            raise ValueError('invalid template shape')
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        raise Invalid('the protected Dev reviewer template is missing or invalid') from exc
    return scope, route


def validate(raw, parse_config, expected):
    try:
        route, = parse_config(raw)
    except (ValueError, RecursionError) as exc:
        raise Invalid('invalid ordinary Dev reviewer descriptor; existing selection left unchanged') from exc
    fixed = {key: val for key, val in route.items() if key not in ('cli', 'profile')}
    if fixed != expected:
        raise Invalid('descriptor is not the single ordinary Dev route; existing selection left unchanged')
    cli, profile = route['cli'], Path(route['profile'])
    if not os.path.isfile(cli) or not os.access(cli, os.X_OK):
        raise Invalid('the selected Codex executable is missing or not executable')
    try:
        info = profile.stat()
    except FileNotFoundError as exc:
        raise Invalid('the selected Codex profile is missing') from exc
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise Invalid('the Codex profile must be owned by you with no group or other write mode bits')
    try:
        # File-store metadata cannot attest to login, subscription, or account identity.
        auth = (profile / 'auth.json').lstat()
    except FileNotFoundError as exc:
        raise Invalid('the selected Codex profile has no file-store credential') from exc
    if not private_mode(auth, stat.S_ISREG) or auth.st_size == 0:
        raise Invalid('the file-store credential must be a nonempty owned regular file without group or other mode bits')
    return [route]


def install(home, cli, profile, parse_config, contract):
    if (cli is None) != (profile is None):
        raise Invalid('supply both --cli and --profile for the already qualified route')
    try:
        raw = read(home)
    except FileNotFoundError:
        if cli is None:
            raise Invalid('no reviewer descriptor; install with the qualified --cli and --profile paths') from None
    else:
        _, fixed = template(contract)
        route, = validate(raw, parse_config, fixed)
        if cli is not None and (route['cli'], route['profile']) != (cli, profile):
            raise Invalid('a different reviewer binding already exists; no changes made')
        return False
    scope, fixed = template(contract)
    raw = contract.canonical({'scope': scope, 'routes': [dict(fixed, cli=cli, profile=profile)]})
    validate(raw, parse_config, fixed)
    try:
        publish(home, raw)
    except FileExistsError as exc:
        raise Invalid('reviewer placement changed; verify the existing selection before proceeding') from exc
    return True
