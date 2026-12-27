"""Shared read-side review decision; no provider call, persistence, or delivery."""
from functools import lru_cache
from subprocess import SubprocessError

from native_review_publication import (OBSERVABLE_FALLBACK_SCAN, PRIORITY, PUBLIC_SOURCE_GAPS,
                                       STOCK_REVIEWED_LIMIT, CitationSourceUnavailable, body, marker, project,
                                       stock_retained_identity, stock_reviewed, stock_rows, stock_terminal)
from native_review_scope import ScopeError, UnsupportedScope, blob, discover, need
import review_evidence as evidence


class GitUnavailable(ScopeError):
    pass


def scope_unavailable(binding, policy, history, tip, now, reason):
    try:
        evidence._binding(binding)
        evidence._policy(policy)
        evidence._time(now)
        if binding['policy_sha256'] != evidence.digest(evidence.canonical(policy)):
            raise evidence.Invalid('policy digest mismatch')
        _, _, active = evidence._read_history(history, tip, binding)
    except (ValueError, TypeError, RecursionError, OverflowError):
        return evidence._result('invalid', 'invalid binding, policy or retained history', tip, {})
    return evidence._result('incomplete', reason, tip, active)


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


def observable_origins(history, binding, prior):
    """Select the intact signed sticky sequence, not merely the latest record's new findings."""
    keys = ('repository', 'repository_id', 'pr', 'pr_node_id', 'provider', 'workflow_ref')
    rows, heads, by_source = [], set(), {}
    previous = None
    for raw in history:
        row = evidence.parse_json(raw, max_bytes=evidence.MAX_RECORD_BYTES)
        data = row['evidence']
        publication = data.get('extensions', {}).get('publication', {})
        if (publication.get('fallback_scan') != OBSERVABLE_FALLBACK_SCAN
                or publication.get('summary_id') != prior['id'] or data['source_ref'] != prior['html_url']):
            continue
        old = data['binding']
        link = publication.get('sticky_origin')
        need(evidence._complete(data) and all(old[k] == binding[k] for k in keys)
             and old['workflow_sha'] == old['base_sha'] and old['run_attempt'] == 1
             and old['head_sha'] not in heads and old['head_sha'] != binding['head_sha']
             and publication['created_at'] == prior['created_at']
             and evidence._hex(publication['body_sha256'], 64)
             and evidence._hex(publication['final_observation_sha256'], 64),
             'invalid retained stock publication sequence')
        if previous is None:
            need(link is None, 'missing originating stock publication')
        else:
            need(type(link) is dict and link['body_sha256'] == previous['body_sha256']
                 and link['updated_at'] == previous['updated_at']
                 and evidence._time(previous['updated_at']) <= evidence._time(link['observed_at'])
                 < evidence._time(data['started_at']) <= evidence._time(publication['updated_at']),
                 'missing or out-of-order stock predecessor')
        previous = publication
        heads.add(old['head_sha'])
        rows.append(row)
        for finding in row['findings']:
            need(finding['source_ref'] not in by_source, 'ambiguous originating stock thread')
            by_source[finding['source_ref']] = evidence._active(finding, old)
    need(bool(rows), 'missing retained stock publication')
    return rows, by_source


def stock_history(state, origin, *, binding, producer, summary, history, active, fixes):
    """Reconcile the designated original publication with its normalized history."""
    need(bool(history), 'missing retained stock predecessor')
    prior, = producer['sticky_update']['previous']
    observable = producer.get('coverage_format') == 'public-citations/v1'
    if observable:
        chain, by_source = observable_origins(history, binding, prior)
        row = chain[-1]
    else:
        row = evidence.parse_json(history[-1], max_bytes=evidence.MAX_RECORD_BYTES)
    data = row['evidence']
    old = data['binding']
    h, previous = binding['head_sha'], old['head_sha']
    publication = data['extensions']['publication']
    raw = body(prior)
    lines = [line for line in raw.splitlines() if line.strip()]
    if observable:
        stock_terminal(prior, old)
    keys = ('repository', 'repository_id', 'pr', 'pr_node_id', 'provider', 'workflow_ref')
    need(row['outcome'] == 'blocked' and evidence._complete(data)
         and all(old[k] == binding[k] for k in keys)
         and old['workflow_sha'] == old['base_sha'] and old['run_attempt'] == 1
         and old['run_id'] != binding['run_id'] and old['attempt_id'] != binding['attempt_id']
         and h != previous and (observable or state['reviewed'] == [previous, h])
         and (observable or lines[-1] ==
              f"<!-- droid-review-completed:v1 head={previous} run={old['run_id']} attempt=1 -->")
         and data['source_ref'] == prior['html_url'] == summary['html_url']
         and publication['summary_id'] == prior['id'] and publication['created_at'] == prior['created_at']
         and publication['updated_at'] == origin['updated_at']
         and publication['body_sha256'] == origin['body_sha256']
         and evidence._hex(publication['final_observation_sha256'], 64)
         and evidence._time(data['completed_at']) <= evidence._time(origin['observed_at']),
         'stock predecessor differs from the designated retained publication')
    old_state = marker(lines[1], 'droid-review-state:v1')
    need(old_state['head'] == previous and old_state['base'] == old['base_sha'] and type(old_state['findings']) is list
         and len(old_state['findings']) <= evidence.MAX_REPORT_ROWS,
         'unaccounted predecessor findings')
    if observable:
        heads = [entry['evidence']['binding']['head_sha'] for entry in chain]
        need(stock_reviewed(old_state, previous) == heads[-STOCK_REVIEWED_LIMIT:]
             and stock_reviewed(state, h) == (heads + [h])[-STOCK_REVIEWED_LIMIT:],
             'stock reviewed heads differ from retained history')
        predecessors = stock_rows(old_state).values()
        current = stock_rows(state).values()
    else:
        need(0 < len(old_state['findings']) == len(row['findings']), 'unaccounted predecessor findings')
        by_source = {finding['source_ref']: evidence._active(finding, old) for finding in row['findings']}
        predecessors, current = old_state['findings'], state['findings']
    expected, matched = {}, set()
    for wrapper in predecessors:
        detail = wrapper['finding']
        original = by_source[wrapper['url']]
        finding = original['finding']
        ident = finding['id']
        need(wrapper['id'] not in expected and ident not in matched
             and detail['state'] == wrapper['state'] == 'open'
             and active.get(ident) == original, 'predecessor finding is not active')
        if observable:
            need(detail['threadUrl'] == wrapper['url']
                 and detail['threadId'] == wrapper['thread']
                 and wrapper['thread'] in (wrapper['commentId'], wrapper.get('threadId'))
                 and detail['severity'] == finding['source_label']
                 and (detail['path'] == finding['path'] or
                      (detail['side'] == 'LEFT' and detail.get('oldPath') == finding['path']))
                 and all(detail[k] == finding[k] for k in ('line', 'title'))
                 and all(detail[k] == finding['combined_detail'][k] for k in ('body', 'why', 'verification')),
                 'predecessor wrapper differs from its active originating finding')
        expected[wrapper['id']] = wrapper, ident
        matched.add(ident)
    verified = {fix['id']: fix for fix in fixes}
    need(len(verified) == len(fixes) and (verified.keys() <= matched if observable else matched == verified.keys()),
         'stock resolutions are unverified')
    opened = []
    seen = set()
    for wrapper in current:
        ident = wrapper['id']
        need(ident not in seen, 'duplicate stock finding')
        seen.add(ident)
        if ident not in expected:
            need(wrapper['state'] == 'open' and (not observable or wrapper['url'] not in by_source),
                 'unrelated historical stock finding')
            opened.append(wrapper)
            continue
        before, normalized = expected[ident]
        detail = wrapper['finding']
        # Stock fetches thread nodes before posting. The first post has only the REST comment ID.
        stock_retained_identity(wrapper, before, observable=observable)
        if observable and wrapper['state'] == detail['state'] == 'open':
            need(normalized not in verified and detail.get('fixedIn') is None
                 and detail.get('pendingThreadAction') is None, 'open predecessor contradicts verified resolution')
            continue
        fix = verified[normalized]
        evidence._resolution(fix)
        need(fix['head_sha'] == h and fix['prior_sha256'] == active[normalized]['finding_sha256']
             and wrapper['state'] == detail['state'] == 'resolved' and detail['fixedIn'] == h
             and detail.get('pendingThreadAction') in ((None, 'resolve') if observable else (None,)),
             'resolved stock finding lacks independent verification')
    must_see = {ident for ident, (_, normal) in expected.items() if normal in verified} if observable else expected.keys()
    need(must_see <= seen, 'missing resolved stock finding')
    return opened


def evaluate(git, *, binding, producer, summary, reviews, inline, files, brief_text, material, requested,
             policy, history, history_tip, now, verified_resolutions=(), git_unavailable=None,
             attempt_observation=False):
    """Use protected readers; declare a custom operational Git error such as local_review.CaptureError."""
    need(type(attempt_observation) is bool, 'invalid attempt observation mode')
    errors = (OSError, SubprocessError)
    if git_unavailable is not None:
        need(isinstance(git_unavailable, type) and issubclass(git_unavailable, Exception)
             and git_unavailable.__module__ != 'builtins', 'declare only the adapter-specific Git failure type')
        errors += (git_unavailable,)

    def read(*args):
        try:
            return git(*args)
        except errors:
            raise GitUnavailable('exact Git objects could not be read') from None

    try:
        evidence._binding(binding)
        scope = discover(read, binding['base_sha'], binding['head_sha'])
    except (GitUnavailable, UnsupportedScope) as error:
        reason = 'exact Git scope is unavailable' if isinstance(error, GitUnavailable) else 'Git scope is unsupported'
        result = scope_unavailable(binding, policy, history, history_tip, now, reason)
        result['p3_history'] = result.pop('p3')
        return result
    except (ScopeError, evidence.Invalid):
        result = evidence._result('invalid', 'malformed Git scope evidence', history_tip, {})
        result['p3_history'] = result.pop('p3')
        return result
    inventory = [row['path'] for row in scope['paths']]

    fetch = lru_cache(maxsize=16)(lambda oid: blob(read, oid))

    def source(at, name):
        oid = scope['source_catalog'][at].get(name)
        if oid is None:
            raise CitationSourceUnavailable('exact source context is absent or not a regular file')
        try:
            return fetch(oid)
        except (GitUnavailable, UnsupportedScope) as error:
            raise CitationSourceUnavailable(str(error)) from error

    need(all(policy['severity_maps']['factory'].get(label, {}).get(meaning) == label
             for label, meaning in PRIORITY.items()), 'native policy does not preserve review priorities')

    stock_replay = False

    def retained(state, origin):
        nonlocal stock_replay
        attempts, runs, active = evidence._read_history(history, history_tip, binding)
        attempt = attempts.get(evidence._attempt(binding))
        run = runs.get(evidence._run(binding))
        prefix = history
        stock_replay = attempt is not None or run is not None
        if stock_replay:
            need(attempt is not None and attempt == run, 'conflicting stock attempt/run replay')
            for index, entry in enumerate(history):
                row = evidence.parse_json(entry, max_bytes=evidence.MAX_RECORD_BYTES)
                if row['evidence_sha256'] == attempt:
                    # Rebuild only the original projection context. Assess against the full retained chain.
                    prefix = history[:index]
                    _, _, active = evidence._read_history(prefix, row['previous'], binding)
                    break
        return stock_history(state, origin, binding=binding, producer=producer, summary=summary,
                             history=prefix, active=active, fixes=verified_resolutions)

    try:
        observation = {}
        if attempt_observation:
            # Only the protected settlement caller may select the V3 dialect, never the publication.
            evidence._time(now)
            observation['attempt_observation_at'] = now
        raw = project(binding=binding, scope=scope, producer=producer, summary=summary, reviews=reviews,
                      inline=inline, files=files, brief_text=brief_text, material=material, source=source,
                      requested=requested,
                      verified_resolutions=verified_resolutions, stock_history=retained,
                      prior_history=prior_threads(producer, history, history_tip, binding), **observation)
    except (ScopeError, evidence.Invalid, TypeError, KeyError, IndexError, AttributeError):
        raw = None
    def assess(observation):
        return evidence.evaluate(observation, expected=binding, inventory=inventory, policy=policy, history=history,
                                 history_tip=history_tip, now=now, verified_resolutions=verified_resolutions)

    result = assess(raw)
    if stock_replay and raw is None and result['outcome'] == 'incomplete':
        result.update(outcome='invalid', reason='conflicting stock attempt/run replay')
    try:
        projected = evidence.parse_json(raw) if raw is not None else None
    except evidence.Invalid:
        projected = None
    provisional = projected is not None and (
        projected['status'] == 'unknown' or projected['extensions']['publication']['final_observation_sha256'] is None)
    if provisional and not stock_replay:
        retained = assess(None)
        known = {row['finding_sha256'] for row in retained['open_blockers']}
        retained['provisional_blockers'] = [row for row in result['open_blockers'] if row['finding_sha256'] not in known]
        if retained['outcome'] == 'incomplete':
            retained['reason'] = next((g for g in projected['coverage']['limitations'] if g in PUBLIC_SOURCE_GAPS),
                                      'terminal run or final publication collection is unverified')
        result = retained
    result['p3_history'] = result.pop('p3')
    return result
