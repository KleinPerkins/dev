"""Check an authenticated controls capture offline; never grant merge authority."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys


_spec = importlib.util.spec_from_file_location('incumbent_reviewer_app', Path(__file__).with_name('reviewer_app.py'))
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)


def qualify(repo, rules, rulesets):
    repository = repo['full_name']
    app.require(repository in app.NAME_PHASES and type(repo.get('id')) is int
                and repo['id'] == app.REPOSITORY_ID, 'repository phase/immutable identity mismatch')
    extra = app._shared_receipt_helper().optional_ci_layer(
        rules, rulesets, repository, 'refs/heads/main', app.CI_APP_ID)
    # The extra layer cannot satisfy any incumbent requirement, including required CI.
    baseline_rules = rules if extra is None else [row for row in rules if row['ruleset_id'] != extra]
    baseline_rulesets = rulesets if extra is None else [row for row in rulesets if row['id'] != extra]
    app.REPOSITORY = repository
    app.validate_controls(repo, baseline_rules, baseline_rulesets)
    return {
        'controls_sha256': app.digest(app.canonical([repo, rules, rulesets])),
        'bypass_visibility': {
            str(row['id']): 'visible' if 'bypass_actors' in row else 'redacted-or-unavailable'
            for row in rulesets
        },
        'manual_squash_independent_ci_layer': extra,
    }


if __name__ == '__main__':
    try:
        capture = app.contract.parse(sys.stdin.buffer.read())
        app.require(type(capture) is dict and set(capture) == {'repository', 'rules', 'rulesets'},
                    'expected repository, rules and rulesets')
        print(app.canonical(qualify(capture['repository'], capture['rules'], capture['rulesets'])).decode('utf-8'))
    except (app.Rejected, KeyError, TypeError, ValueError) as exc:
        sys.exit(f'controls diagnostic refused: {exc}')
