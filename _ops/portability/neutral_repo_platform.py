#!/usr/bin/env -S python3 -I -B
"""Dev-owned, client-independent entry point for a selected personal checkout."""

import argparse
from functools import partial
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine import PortabilityError
from personal_core import prepare_release, read_url
from personal_dev_skills import DevSkillRelease
import personal_index_package as index
from personal_repo_platform_launch import _owner_readers, _run_owner, profile_release, run_cli
from skills_index_runtime import bind_index_runtime


def index_path(home):
    return home / ".local/share/personal-portability/releases" / ("ecosystem-index-" + index.RELEASE["revision"]) / "ecosystem-index"


def bind_index(home):
    root = index_path(home)
    index.verify(root)
    bind_index_runtime(root, index.index_digests(), parser_digests=index.parser_digests(), reuse=True)


def pinned_release():
    pin = json.loads(Path(__file__).resolve().with_name("personal-repo-platform-runtime.json").read_bytes())
    if pin.get("checkout_selection") != "dev-checkout-selection/v2":
        raise ValueError("this Dev release has not pinned a client-independent repo-platform runtime")
    return profile_release(include_client=False)[0]


def prepare_dependencies(home, release):
    release.prepare(home)
    prepare_release(index_path(home), partial(index.stage, read_url=read_url), index.verify)
    DevSkillRelease("dev-new-repo", home).prepare()


def create(home, args):
    parser = argparse.ArgumentParser(prog="repo-platform create", allow_abbrev=False)
    parser.add_argument("name")
    parser.add_argument("--desc")
    visibility = parser.add_mutually_exclusive_group()
    visibility.add_argument("--public", action="store_true")
    visibility.add_argument("--private", action="store_true")
    for flag in ("--dry-run", "--resume", "--no-push"):
        parser.add_argument(flag, action="store_true")
    selected = parser.parse_args(args)
    if not selected.name or selected.name.startswith("-"):
        parser.error("supply the repository name")
    # Keep the installed creator's writer check, operation journal and arguments.
    creator = DevSkillRelease("dev-new-repo", home)
    creator.verify()
    script = creator.root / "_ops/bin/dev-new-repo.sh"
    command = ["/bin/bash", str(script), "--personal-codex", selected.name]
    if selected.desc is not None:
        command.extend(["--desc", selected.desc])
    for flag in ("public", "private", "dry_run", "resume", "no_push"):
        if getattr(selected, flag):
            command.append("--" + flag.replace("_", "-"))
    os.execv("/bin/bash", command)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv == ["--help"]:
        print("Usage: repo-platform {preview CHECKOUT | adopt CHECKOUT | create NAME} [options]")
        return 0 if argv else 2
    try:
        home = Path.home()
        release = pinned_release()
        if argv[0] == "create":
            return create(home, argv[1:])
        if argv[0] not in {"preview", "adopt"}:
            raise ValueError("choose preview, adopt or create")
        read_hosting, read_delivery = _owner_readers(home)
        if any(arg.partition("=")[0] in {"--project-id", "--thread-id", "--expected-title"} for arg in argv):
            codex_home = Path(os.environ.get("CODEX_HOME") or home / ".codex")
            _, client = profile_release()
            return run_cli(argv, home=home, codex_home=codex_home, release=release, client=client,
                           read_hosting=read_hosting, read_delivery=read_delivery)
        return _run_owner(argv, home=home, codex_home=None, release=release, observe=None,
                          read_hosting=read_hosting, read_delivery=read_delivery)
    except (OSError, ValueError, PortabilityError) as error:
        print(f"Repo-platform could not continue. {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
