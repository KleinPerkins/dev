"""Disposable paths for tests whose production checks reject Git ancestry."""

from contextlib import contextmanager
import os
from pathlib import Path
import stat
import tempfile


def _non_repository_directory(path):
    try:
        path = path.resolve(strict=True)
        for entry in (path, *path.parents):
            info = entry.lstat()
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.getuid())
                    or (info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX)):
                return None
            if os.path.lexists(entry / ".git"):
                return None
            if os.path.lexists(entry / "HEAD") and any(
                os.path.lexists(entry / marker) for marker in ("objects", "refs", "config")
            ):
                return None
    except (OSError, RuntimeError):
        return None
    return path


@contextmanager
def private_fixture_root(prefix="dev-test-fixture-"):
    # Ambient TMPDIR may itself be a repository. Resolve standard POSIX aliases
    # before checking ancestors, then recheck the newly created private root.
    for standard_root in (Path("/tmp"), Path("/var/tmp")):
        parent = _non_repository_directory(standard_root)
        if parent is None:
            continue
        try:
            directory = tempfile.TemporaryDirectory(prefix=prefix, dir=parent)
        except OSError:
            continue
        with directory as name:
            root = Path(name)
            info = root.lstat()
            if (_non_repository_directory(root) == root and info.st_uid == os.getuid()
                    and stat.S_IMODE(info.st_mode) == 0o700):
                yield root
                return
    raise RuntimeError("no private non-repository fixture directory available")
