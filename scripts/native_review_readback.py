"""Shared read-side review decision; no provider call, persistence, or delivery."""
from functools import lru_cache

from native_review_publication import PRIORITY, project
from native_review_scope import ScopeError, blob, discover, need
import review_evidence as evidence


def evaluate(git, *, binding, producer, summary, reviews, inline, files, brief_text, material, requested,
             policy, history, history_tip, now, verified_resolutions=()):
    """Use only data from separately authenticated protected scope and run readers."""
    scope = discover(git, binding['base_sha'], binding['head_sha'])
    inventory = [row['path'] for row in scope['paths']]

    fetch = lru_cache(maxsize=16)(lambda oid: blob(git, oid))

    def source(at, name):
        oid = scope['source_catalog'][at].get(name)
        need(oid is not None, 'exact source context is absent or not a regular file')
        return fetch(oid)

    need(all(policy['severity_maps']['factory'].get(label, {}).get(meaning) == label
             for label, meaning in PRIORITY.items()), 'native policy does not preserve review priorities')
    try:
        raw = project(binding=binding, scope=scope, producer=producer, summary=summary, reviews=reviews,
                      inline=inline, files=files, brief_text=brief_text, material=material, source=source,
                      requested=requested,
                      verified_resolutions=verified_resolutions)
    except (ScopeError, evidence.Invalid, TypeError, KeyError, IndexError, AttributeError):
        raw = None
    result = evidence.evaluate(raw, expected=binding, inventory=inventory, policy=policy, history=history,
                               history_tip=history_tip, now=now, verified_resolutions=verified_resolutions)
    result['p3_history'] = result.pop('p3')
    return result
