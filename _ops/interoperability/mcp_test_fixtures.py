"""Disposable, non-repository homes for tests of MCP's writer barrier."""

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys


PATHS_SPEC = importlib.util.spec_from_file_location("fixture_paths", Path(__file__).resolve().parents[1] / "fixture_paths.py")
fixture_paths = importlib.util.module_from_spec(PATHS_SPEC)
PATHS_SPEC.loader.exec_module(fixture_paths)


def private_fixture_root():
    return fixture_paths.private_fixture_root("dev-interop-fixture-")


def fixture_tool(name, env):
    if sys.platform == "darwin" and name in ("git", "make"):
        # Even xcrun --no-cache can touch the OS user temp root. Read the
        # selected developer directory and invoke the installed binary directly.
        selected = subprocess.run(["/usr/bin/xcode-select", "--print-path"], env=env,
                                  capture_output=True, text=True, check=True, timeout=15)
        developer = Path(selected.stdout.strip())
        launcher = Path("/usr/bin", name).resolve()
        found = next((str(tool) for directory in ("usr/bin", "Toolchains/XcodeDefault.xctoolchain/usr/bin")
                      if (tool := developer / directory / name).is_absolute() and tool.is_file()
                      and os.access(tool, os.X_OK) and tool.resolve() != launcher), None)
    else:
        found = shutil.which(name, path=os.defpath)
    if not found or not Path(found).is_absolute() or not Path(found).is_file() or not os.access(found, os.X_OK):
        raise RuntimeError(f"fixture tool unavailable: {name}")
    return found


def fixture_environment(home, tools):
    (tools / "python3").symlink_to(sys.executable)
    temp = home / "tmp"
    temp.mkdir(mode=0o700)
    env = {
        "HOME": str(home),
        "XDG_STATE_HOME": str(home / ".local/state"),
        "XDG_DATA_HOME": str(home / ".local/share"),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "TMPDIR": str(temp),
        "PATH": str(tools),
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_ALLOW_PROTOCOL": "",
    }
    # A missing stub or a noexec mount must fail, never fall through to a live tool.
    for name in ("awk", "bash", "dirname", "env", "touch"):
        (tools / name).symlink_to(fixture_tool(name, env))
    return env
