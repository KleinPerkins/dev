"""Shared read-side review decision; no provider call, persistence, or delivery."""
from functools import lru_cache

from native_review_publication import PRIORITY, project
from native_review_scope import ScopeError, blob, discover, need
import review_evidence as evidence


def prior_threads(producer, history, tip, binding):
    selection = producer.get('threads')
    prior = selection.get('prior') if type(selection) is dict else None
    if type(prior) is not list or not 0 < len(prior) <= 300:
        return {}
    evidence._read_history(history, tip, binding)
    result = {}
    for raw in history:
        data = evidence.parse_json(raw, max_bytes=evidence.MAX_RECORD_BYTES)['evidence']
        selected = data['binding']
        publication = data.get('extensions', {}).get('publication')
        if (selected['head_sha'] == binding['head_sha'] and selected['provider'] == binding['provider']
                and data['status'] != 'unknown' and type(publication) is dict
                and evidence._hex(publication.get('final_observation_sha256'), 64)):
            result[evidence._run(selected)] = {
                'binding': selected, 'completed_at': data['completed_at'],
                'threads': publication.get('threads'),
            }
    return result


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
                      verified_resolutions=verified_resolutions,
                      prior_history=prior_threads(producer, history, history_tip, binding))
    except (ScopeError, evidence.Invalid, TypeError, KeyError, IndexError, AttributeError):
        raw = None
    def assess(observation):
        return evidence.evaluate(observation, expected=binding, inventory=inventory, policy=policy, history=history,
                                 history_tip=history_tip, now=now, verified_resolutions=verified_resolutions)

    result = assess(raw)
    try:
        projected = evidence.parse_json(raw) if raw is not None else None
    except evidence.Invalid:
        projected = None
    provisional = projected is not None and (
        projected['status'] == 'unknown' or projected['extensions']['publication']['final_observation_sha256'] is None)
    if provisional:
        retained = assess(None)
        known = {row['finding_sha256'] for row in retained['open_blockers']}
        retained['provisional_blockers'] = [row for row in result['open_blockers'] if row['finding_sha256'] not in known]
        if retained['outcome'] == 'incomplete':
            retained['reason'] = 'terminal run or final publication collection is unverified'
        result = retained
    result['p3_history'] = result.pop('p3')
    return result
