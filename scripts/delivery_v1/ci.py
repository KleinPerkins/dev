"""Encode and verify the CI aggregate after a repository's required jobs pass."""
import json
import re


MARKER = "DEV_DELIVERY_CI_V1 "
SCHEMA = "dev-delivery-ci/v1"
LOG_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z ")


def optional_ci_layer(rules, rulesets, repository, base_ref, ci_app_id):
    """Recognize one exact extra no-bypass CI layer, not incumbent compatibility."""
    if (type(rules) is not list or type(rulesets) is not list
            or not all(type(row) is dict and type(row.get('ruleset_id')) is int for row in rules)
            or not all(type(row) is dict and type(row.get('id')) is int and row['id'] > 0 for row in rulesets)
            or len({row['id'] for row in rulesets}) != len(rulesets)):
        return None
    rule = {'type': 'required_status_checks', 'parameters': {
        'strict_required_status_checks_policy': True, 'do_not_enforce_on_create': False,
        'required_status_checks': [{'context': 'ci-required', 'integration_id': ci_app_id}],
    }}
    matches = []
    for layer in rulesets:
        id_ = layer['id']
        effective = [row for row in rules if row['ruleset_id'] == id_]
        if (layer.get('target') == 'branch' and layer.get('enforcement') == 'active'
                and layer.get('source_type') == 'Repository' and layer.get('source') == repository
                and layer.get('conditions') == {'ref_name': {'include': [base_ref], 'exclude': []}}
                and layer.get('bypass_actors') == [] and layer.get('rules') == [rule]
                and len(effective) == 1 and effective[0].get('ruleset_source_type') == 'Repository'
                and effective[0].get('ruleset_source') == repository
                and {key: effective[0].get(key) for key in rule} == rule):
            params = effective[0]['parameters']
            declared = layer['rules'][0]['parameters']
            if all(p['strict_required_status_checks_policy'] is True and p['do_not_enforce_on_create'] is False
                   and type(p['required_status_checks'][0]['integration_id']) is int for p in (params, declared)):
                matches.append(id_)
    return matches[0] if len(matches) == 1 else None


def receipt(identity, required_jobs, contract_sha256=None):
    """Supply identity and required job names from trusted GitHub data in the App."""
    fields = {"repository", "repository_id", "event", "revision", "workflow_sha", "run_id",
              "run_attempt", "ref", "head_sha", "base_sha", "workflow_ref", "workflow"}
    if not isinstance(identity, dict) or set(identity) != fields:
        raise ValueError("incomplete CI run identity")
    if not all(isinstance(value, str) for value in identity.values()):
        raise ValueError("invalid CI run identity")
    if not isinstance(required_jobs, (list, tuple)) or not required_jobs:
        raise ValueError("required CI jobs are missing")
    names = list(required_jobs)
    if not names or any(not isinstance(name, str) or not name for name in names):
        raise ValueError("required CI jobs are missing")
    if len(names) != len(set(names)):
        raise ValueError("duplicate required CI job")
    names.sort()
    result = {"schema": SCHEMA, "identity": identity, "jobs": names, "result": "success"}
    if contract_sha256 is not None:
        if not re.fullmatch(r"[0-9a-f]{64}", contract_sha256):
            raise ValueError("invalid CI contract digest")
        result["contract_sha256"] = contract_sha256
    return result


def encode(identity, required_jobs, contract_sha256=None):
    data = receipt(identity, required_jobs, contract_sha256)
    return MARKER + json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)


def verify(log, identity, required_jobs, contract_sha256=None):
    """Require one exact receipt. Call only after independently checking hosted jobs."""
    matches = []
    for line in log.splitlines():
        line = LOG_TIMESTAMP.sub("", line, count=1)
        if line.startswith(MARKER):
            matches.append(line[len(MARKER):])
    if len(matches) != 1:
        raise ValueError("expected exactly one shared CI receipt")
    # The producer owns the encoding. Exact bytes also reject duplicate JSON fields.
    expected = encode(identity, required_jobs, contract_sha256)[len(MARKER):]
    if matches[0] != expected:
        raise ValueError("CI receipt differs from the expected revision, run or jobs")
