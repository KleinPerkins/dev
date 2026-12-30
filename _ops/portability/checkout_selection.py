"""Stable Dev checkout and recovery identity across client entry points."""

from hashlib import sha256
import json

from native_checkout_project import selection_digest
from personal_checkout_inventory import Refused

V1 = "dev-checkout-owner-evidence/v1"
V2 = "dev-checkout-owner-evidence/v2"


def checkout_selection_digest(binding):
    identity = ["dev-checkout-selection/v2", binding.provider, binding.repository_id,
                binding.clone_id, binding.worktree_id, binding.checkout,
                binding.git_directory, binding.common_directory]
    return sha256(json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def recovery_identity(binding, history):
    """Preserve the one durable recovery slot across renewed owner observations."""
    neutral = checkout_selection_digest(binding)
    keys = set()
    for schema, row in history:
        if row.get("repository_id") != binding.repository_id:
            raise Refused("the historical selection has a different repository identity")
        if schema == V1:
            project, thread = row.get("project_id"), row.get("native_thread_id")
            key = row.get("native_selection_digest")
        elif schema == V2 and row.get("checkout_selection_digest") == neutral:
            project, thread = row.get("legacy_project_id"), row.get("legacy_thread_id")
            key = row.get("recovery_key")
        else:
            raise Refused("the historical checkout evidence schema or identity is unsupported")
        if project is None:
            if schema != V2 or thread is not None or key != neutral:
                raise Refused("the historical checkout recovery key is unverified")
        elif (key != selection_digest(project, binding.checkout, thread)
              or bool(binding.linked_metadata()) != (thread is not None)):
            raise Refused("the historical Codex selection is inconsistent with its checkout")
        keys.add((key, project, thread))
    if len(keys) > 1:
        raise Refused("multiple historical recovery selections identify this checkout")
    return next(iter(keys), (neutral, None, None))
