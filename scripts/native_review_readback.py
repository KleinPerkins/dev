"""Shared read-side review decision; no provider call, persistence, or delivery."""
from functools import lru_cache
from subprocess import SubprocessError

from native_review_diff import changed
from native_review_publication import (OBSERVABLE_FALLBACK_SCAN, PRIORITY, PUBLIC_SOURCE_GAPS,
                                       STOCK_REVIEWED_LIMIT, CitationSourceUnavailable, body, marker,
                                       observable_relocations, observable_transitions, project, stock_finding_id,
                                       stock_line_witness, stock_old_path,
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


def stock_origin_path(detail, finding, binding, publication, origin_scope, fetch):
    name, normalized = detail['path'], finding['path']
    if name == normalized and 'oldPath' not in detail:
        return
    need(origin_scope is not None, 'missing original stock Git scope')
    scope = origin_scope(binding['base_sha'], binding['head_sha'])
    need(scope['diff_sha256'] == publication['diff_sha256']
         and evidence.digest(evidence.canonical([item['path'] for item in scope['paths']]))
         == binding['inventory_sha256'], 'origin Git scope differs from signed stock scope')
    item = next((item for item in scope['paths'] if item['path'] == name), None)
    need(item is not None, 'stock finding is absent from its original Git inventory')
    old = stock_old_path(detail, item)
    side, line = detail['side'], finding['line']
    anchor = item['old_blob'] if side == 'LEFT' else item['new_blob']
    identity = (binding['repository_id'], binding['pr'], binding['pr_node_id'])
    need(side in ('LEFT', 'RIGHT') and anchor is not None
         and normalized == (old if side == 'LEFT' else name)
         and stock_finding_id(identity, detail, normalized, anchor, line) == finding['id'],
         'stock path differs from the signed original locus')
    old_text = fetch(item['old_blob']) if old else ''
    new_text = fetch(item['new_blob']) if item['new_blob'] else ''
    need((side, line) in changed(scope['patches'][name], old_text, new_text),
         'stock finding is not at its original changed locus')


def observable_history(state, old_state, chain, by_source, binding, active, fixes, locations, source,
                       origin_scope, fetch):
    heads = [entry['evidence']['binding']['head_sha'] for entry in chain]
    need(stock_reviewed(old_state, heads[-1]) == heads[-STOCK_REVIEWED_LIMIT:],
         'stock reviewed heads differ from retained history')
    publications = {row['evidence']['binding']['head_sha']: row['evidence']['extensions']['publication']
                    for row in chain}
    bindings = {row['evidence']['binding']['head_sha']: row['evidence']['binding'] for row in chain}

    def signed_location(head, key, row):
        saved = publications[head]['threads']['inline'].get(str(key))
        return saved == evidence.digest(evidence.canonical(row))

    located, consumed = set(), set()
    for ident, before, after, line in observable_relocations(
            state, old_state, lambda row: by_source[row['url']]['finding']['line']):
        original_head = by_source[before['url']]['head_sha']
        key = before['commentId']
        row = locations.get(key)
        need(row is not None and key not in consumed and row['original_commit_id'] == original_head,
             'missing or ambiguous protected stock display location')
        root = stock_line_witness(row, after, line, lambda name: source('head', name))
        need(signed_location(original_head, key, root), 'stock display location has a different origin')
        old_line = before['finding']['line']
        if old_line != line:
            # Rebuild the predecessor's saved location, not its thread's location on this new head.
            need(signed_location(heads[-1], key, dict(root, line=old_line)),
                 'predecessor lacks its own signed stock display location')
        consumed.add(key)
        located.add(ident)
    fresh, _, resolved = observable_transitions(state, binding, old_state, located=located)
    current = stock_rows(state)
    applied = {(fix['id'], fix['prior_sha256']): fix
               for row in chain for fix in row['applied_resolutions']}
    expected, matched = {}, set()
    for ident, wrapper in stock_rows(old_state).items():
        detail = wrapper['finding']
        original = by_source[wrapper['url']]
        finding = original['finding']
        normalized, digest = finding['id'], original['finding_sha256']
        head = original['head_sha']
        stock_origin_path(detail, finding, bindings[head], publications[head], origin_scope, fetch)
        need(normalized not in matched and detail['threadUrl'] == wrapper['url']
             and detail['threadId'] == wrapper['thread']
             and wrapper['thread'] in (wrapper['commentId'], wrapper.get('threadId'))
             and detail['severity'] == finding['source_label']
             and (detail['line'] == finding['line'] or ident in located) and detail['title'] == finding['title']
             and all(detail[k] == finding['combined_detail'][k] for k in ('body', 'why', 'verification')),
             'predecessor wrapper differs from its originating finding')
        if wrapper['state'] == 'resolved':
            fix = applied.get((normalized, digest))
            need(fix is not None and fix['head_sha'] == detail['fixedIn'] and normalized not in active,
                 'historical stock resolution lacks its exact signed canonical resolution')
        else:
            need(wrapper['state'] == 'open' and active.get(normalized) == original,
                 'predecessor finding is not active')
            expected[ident] = (normalized, digest)
        key = wrapper['commentId']
        if ident in current and ident not in located and key in locations:
            row = locations[key]
            need(key not in consumed and row['original_commit_id'] == head
                 and row['html_url'] == wrapper['url'] and row['path'] == detail['path']
                 and row['side'] == detail['side'] and row['line'] == row['original_line'] == finding['line']
                 and signed_location(head, key, row), 'retained stock inline differs from its origin')
            consumed.add(key)
        matched.add(normalized)
    need(consumed == locations.keys(), 'unaccounted historical inline locations')
    active_origins = {(original['finding']['id'], original['finding_sha256'])
                      for original in by_source.values() if active.get(original['finding']['id']) == original}
    need(set(expected.values()) == active_origins, 'active stock finding missing from its signed predecessor')
    verified = {fix['id']: fix for fix in fixes}
    need(len(verified) == len(fixes) and verified.keys() == {expected[k][0] for k in resolved},
         'stock resolutions are unverified or missing')
    for ident in resolved:
        normalized, digest = expected[ident]
        fix = verified[normalized]
        evidence._resolution(fix)
        need(fix['head_sha'] == binding['head_sha'] and fix['prior_sha256'] == digest,
             'resolved stock finding lacks independent verification')
    need(all(wrapper['url'] not in by_source for wrapper in fresh.values()), 'unrelated historical stock finding')
    return list(fresh.values())


def stock_history(state, origin, *, binding, producer, summary, history, active, fixes, locations=None, source=None,
                  origin_scope=None, fetch=None):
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
    need(row['outcome'] in (('blocked', 'pass') if observable else ('blocked',)) and evidence._complete(data)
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
        return observable_history(state, old_state, chain, by_source, binding, active, fixes, locations or {}, source,
                                  origin_scope, fetch)
    need(0 < len(old_state['findings']) == len(row['findings']), 'unaccounted predecessor findings')
    by_source = {finding['source_ref']: evidence._active(finding, old) for finding in row['findings']}
    expected, matched = {}, set()
    for wrapper in old_state['findings']:
        detail = wrapper['finding']
        original = by_source[wrapper['url']]
        finding = original['finding']
        ident = finding['id']
        need(wrapper['id'] not in expected and ident not in matched
             and detail['state'] == wrapper['state'] == 'open'
             and active.get(ident) == original, 'predecessor finding is not active')
        expected[wrapper['id']] = wrapper, ident
        matched.add(ident)
    verified = {fix['id']: fix for fix in fixes}
    need(len(verified) == len(fixes) and matched == verified.keys(), 'stock resolutions are unverified')
    opened = []
    seen = set()
    for wrapper in state['findings']:
        ident = wrapper['id']
        need(ident not in seen, 'duplicate stock finding')
        seen.add(ident)
        if ident not in expected:
            need(wrapper['state'] == 'open', 'unrelated historical stock finding')
            opened.append(wrapper)
            continue
        before, normalized = expected[ident]
        detail = wrapper['finding']
        # Stock fetches thread nodes before posting. The first post has only the REST comment ID.
        stock_retained_identity(wrapper, before)
        fix = verified[normalized]
        evidence._resolution(fix)
        need(fix['head_sha'] == h and fix['prior_sha256'] == active[normalized]['finding_sha256']
             and wrapper['state'] == detail['state'] == 'resolved' and detail['fixedIn'] == h
             and detail.get('pendingThreadAction') is None,
             'resolved stock finding lacks independent verification')
    need(expected.keys() <= seen, 'missing resolved stock finding')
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

    observable = type(producer) is dict and producer.get('coverage_format') == 'public-citations/v1'

    @lru_cache(maxsize=16)
    def fetch(oid):
        def selected(*args):
            try:
                return read(*args)
            except ScopeError as error:
                # Catch reader failures before blob() validates the returned size and content.
                if observable and args in (('--no-replace-objects', 'cat-file', '-s', oid),
                                           ('--no-replace-objects', 'cat-file', 'blob', oid)):
                    raise CitationSourceUnavailable('exact selected Git blob could not be read') from error
                raise
        return blob(selected, oid)

    def source(at, name):
        oid = scope['source_catalog'][at].get(name)
        if oid is None:
            raise CitationSourceUnavailable('exact source context is absent or not a regular file')
        try:
            return fetch(oid)
        except (GitUnavailable, UnsupportedScope) as error:
            raise CitationSourceUnavailable(str(error)) from error

    @lru_cache(maxsize=4)
    def original_scope(base, head):
        return discover(read, base, head)

    need(all(policy['severity_maps']['factory'].get(label, {}).get(meaning) == label
             for label, meaning in PRIORITY.items()), 'native policy does not preserve review priorities')

    stock_replay = False

    def retained(state, origin, locations=None):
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
                             history=prefix, active=active, fixes=verified_resolutions, locations=locations,
                             source=source, origin_scope=original_scope, fetch=fetch)

    relocation_unavailable = False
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
    except CitationSourceUnavailable:
        # History could not establish the current wrappers' attribution, so none are provisional.
        raw, relocation_unavailable = None, True
    except (ScopeError, evidence.Invalid, TypeError, KeyError, IndexError, AttributeError):
        raw = None
    def assess(observation):
        return evidence.evaluate(observation, expected=binding, inventory=inventory, policy=policy, history=history,
                                 history_tip=history_tip, now=now, verified_resolutions=verified_resolutions)

    result = assess(raw)
    if raw is None and result['outcome'] == 'incomplete':
        if relocation_unavailable:
            result['reason'] = 'exact historical stock display source is unavailable'
        elif stock_replay:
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
