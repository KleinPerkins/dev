"""Configure only the Dev-owned standalone repo-platform command."""

import argparse
from functools import partial
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine import FileLock, PortabilityError
from neutral_repo_platform import bind_index, index, index_path, pinned_release, prepare_dependencies
from personal_core import (SkillEntry, configure_entry, install_profile_entries, owns_slot,
                           prepare_release, withdraw_profile_entries)
from personal_dev_skills import DevSkillRelease
from personal_package_files import physical_path, seal_directories, verify_skill_tree


MODULES = """checkout_git_config checkout_selection engine github_checkout_provider issue_checkout_evidence
native_checkout_project neutral_repo_platform personal_checkout_inventory personal_core
personal_dev_skills personal_index_package personal_local_jobs personal_package_files
personal_repo_platform personal_repo_platform_launch personal_scope physical_checkout_binding
refresh_after_lifecycle skills_index_runtime skills_inventory_projection""".split()
PINS = """authoring-skills design-skills dev-skills index-runtime isokit local-jobs
pr-steward repo-platform-runtime save-game""".split()
ENTRY = "_ops/portability/neutral_repo_platform.py"
FILES = sorted(["_ops/portability/" + name + ".py" for name in MODULES] +
               ["_ops/portability/personal-" + name + ".json" for name in PINS] +
               ["_ops/baseline/delivery-policy.json", "_ops/baseline/delivery-policy.py"])


def source_files(root):
    files = {}
    for relative in FILES:
        path = physical_path(root / relative)
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 4 * 1024 * 1024:
            raise ValueError("invalid Dev runtime source " + relative)
        mode = "100755" if relative == ENTRY else "100644"
        files[relative] = (mode, info.st_size, sha256(path.read_bytes()).hexdigest())
    return files


def package_id(files):
    return sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def entry(home, key, files, source=None):
    root = physical_path(home / ".local/share/dev-repo-platform/launchers" / key / "runtime")
    slot = physical_path(home / ".local/bin") / "repo-platform"
    control = physical_path(home / ".local/state/dev-repo-platform-install/releases" / key)

    def populate(stage):
        for name, (mode, _, _) in files.items():
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(physical_path(source / name).read_bytes())
            path.chmod(0o500 if mode == "100755" else 0o400)
        seal_directories(stage, files)

    verify = partial(verify_skill_tree, root, files)
    prepare = partial(prepare_release, root, populate, lambda stage: verify_skill_tree(stage, files))
    return SkillEntry(slot, root / ENTRY, control, "repo-platform command", prepare, verify)


def current_entry(home, slot):
    """Only the witnessed active entry may be upgraded or withdrawn."""
    if not os.path.lexists(slot):
        return None
    if not slot.is_symlink():
        raise ValueError("the repo-platform command slot is occupied")
    target = Path(os.readlink(slot))
    packages = physical_path(home / ".local/share/dev-repo-platform/launchers")
    if not target.is_relative_to(packages):
        raise ValueError("the repo-platform command belongs to another installation")
    parts = target.relative_to(packages).parts
    if len(parts) != 5 or not re.fullmatch("[0-9a-f]{64}", parts[0]) or parts[1:] != ("runtime", *Path(ENTRY).parts):
        raise ValueError("the repo-platform command points outside the selected release")
    key = parts[0]
    files = source_files(packages / key / "runtime")
    if package_id(files) != key:
        raise ValueError("installed Dev launcher digest differs from its release")
    installed = entry(home, key, files)
    if not owns_slot(slot, installed.control / slot.name, installed.release):
        raise ValueError("the live slot lacks its original Dev ownership witness")
    installed.verify()
    return installed


def configure(home, action, *, source):
    release = pinned_release()
    files = source_files(source)
    selected = entry(home, package_id(files), files, source)
    if action == "check":
        configure_entry(selected, "check")
        release.open(home)
        index.verify(index_path(home))
        DevSkillRelease("dev-new-repo", home).verify()
        return "Verified the standalone command, repo-platform, Skills index and Dev creator."
    control = physical_path(home / ".local/state/dev-repo-platform-install")
    control.mkdir(mode=0o700, parents=True, exist_ok=True)
    with FileLock(control / "installer.lock"):
        prior = current_entry(home, selected.slot)
        previous = {selected.slot: prior} if prior and prior.release != selected.release else {}
        if action == "withdraw":
            if prior is not None:
                withdraw_profile_entries([prior], {})
            return "Verified withdrawal of the standalone command."
        prepare_dependencies(home, release)
        install_profile_entries([selected], previous)
        configure_entry(selected, "check")
        return "Installed and verified " + str(selected.slot)


def private_owner_input(path):
    from lib.contracts import INPUT_MAX, Refusal
    from lib.io_safe import directory, outside_repositories, private_dir, read_at

    physical_path(path)
    try:
        outside_repositories(str(path.parent))
        with directory(str(path.parent)) as fd:
            private_dir(fd)
            return read_at(fd, path.name, INPUT_MAX, True)
    except Refusal as error:
        raise ValueError(f"private Dev owner input was refused ({error.code})") from error


def prepare_owner(args, home):
    """Reissue evidence for an already admitted scope from private Dev-owner inputs."""
    import time
    release = pinned_release()
    release.open(home)
    bind_index(home)
    from lib.contracts import INPUT_MAX, Refusal, json_load
    from issue_checkout_evidence import issue_path_evidence
    from personal_checkout_inventory import Inventory
    from personal_repo_platform import _owner_root, preview_owner_session, install_owner_session
    from personal_repo_platform_launch import _owner_readers
    from physical_checkout_binding import OwnerPhysicalBinding, OwnerPhysicalBindings

    root = _owner_root(home)
    inventory = Inventory(root / "inventory")
    with FileLock(root / "owner-evidence-renew.lock"):
        _, version = inventory.snapshot()
        bindings = inventory.owner_observation_scope(version, args.operation, args.checkout,
                                                    deadline=time.monotonic() + 2)
        settings = private_owner_input(args.settings)
        try:
            raw = json_load(private_owner_input(args.physical), INPUT_MAX)
        except Refusal as error:
            raise ValueError("invalid physical checkout proof") from error
        if not isinstance(raw, list) or len(raw) != len(bindings):
            raise ValueError("select one physical proof for each admitted checkout")
        fields = {"provider", "repository_id", "clone_id", "worktree_id", "locations"}
        proofs = []
        for row in raw:
            if not isinstance(row, dict) or row.keys() != fields or not isinstance(row["locations"], list):
                raise ValueError("invalid physical checkout proof")
            if any(not isinstance(role, list) or len(role) != 4
                   or not all(isinstance(value, str) for value in role[:2])
                   or not all(type(value) is int and value > 0 for value in role[2:])
                   for role in row["locations"]):
                raise ValueError("invalid physical checkout location")
            locations = tuple(tuple(role) for role in row["locations"])
            proofs.append(OwnerPhysicalBinding(**(row | {"locations": locations})))
        physical = OwnerPhysicalBindings(tuple(proofs))
        for binding in bindings:
            physical.find(binding)
        read_hosting, _ = _owner_readers(home)
        issue_path_evidence(inventory, version, args.operation, args.checkout, physical=physical,
                            read_hosting=read_hosting, deadline=time.monotonic() + 30)
        plan = preview_owner_session(home, None, args.operation, settings=settings, physical=physical)
        install_owner_session(home, None, args.operation, settings=settings, physical=physical,
                              expected_digest=plan.digest())
        return "Verified the Dev owner session for " + args.operation


def main():
    parser = argparse.ArgumentParser(prog="bootstrap.sh --repo-platform")
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("install", "check", "withdraw"):
        commands.add_parser(action)
    renew = commands.add_parser("prepare-owner", help="renew Dev evidence for previously admitted checkouts")
    renew.add_argument("--operation", required=True)
    renew.add_argument("--checkout", action="append", required=True)
    renew.add_argument("--physical", type=Path, required=True)
    renew.add_argument("--settings", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.action == "prepare-owner":
            print(prepare_owner(args, Path.home()))
        else:
            print(configure(Path.home(), args.action, source=Path(__file__).resolve().parents[2]))
        return 0
    except (OSError, ValueError, PortabilityError) as error:
        print(f"Dev could not {args.action} repo-platform. {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
