"""Normalize independently bound stock Factory publication without authorizing delivery."""
from collections import Counter
import re

import review_evidence as E
from native_review_diff import git_lines, loci
from native_review_material import CLEAN_VERDICT, assess, brief, covers_changes, material_request
from native_review_scope import need, path


ACTION_SHA = '035954f0d86a72304d87a75a8625aa34699e1274'
OBSERVABLE_FALLBACK_SCAN = 'no-known-fallback-signal'
STOCK_REVIEWED_LIMIT = 100
PUBLIC_SOURCE_GAPS = ('Selected public-citation source is unavailable.',
                      'A public citation differs from immutable Git source.')
SUMMARY = '<!-- droid-review-summary:v1 -->'
COMPLETION = re.compile(r'<!-- droid-review-completed:v1 head=([0-9a-f]{40}) run=[1-9][0-9]* attempt=1 -->')
INLINE_OWNER = '<!-- factory-pr-inline-comment: run-type=droid-review -->'
PRIORITY = {'P0': 'critical', 'P1': 'major', 'P2': 'material', 'P3': 'minor'}
OPEN = re.compile(r'\*\*(\d+) open findings?\*\*(?: · `P[0-3]: \d+`)*\Z')
PARENT_COUNT = r'\*\*Droid found ([1-9]\d*) issues?\*\* \(([1-9]\d* P[0-3](?:, [1-9]\d* P[0-3])*)\)'
LINK = re.compile(r'- \[([^\n]+)\]\((https://github\.com/[^)\n]+#discussion_r\d+)\)\Z')
BLOCKING_VERDICT = '### 🔴 Blocking issues found'
VERDICTS = {'### 🟡 Changes recommended', BLOCKING_VERDICT}
ESCAPE = re.compile(r'([\\`*_\[\]{}()|#!>~])')
STOCK_SPACE = re.compile(r'[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+')


class CitationSourceUnavailable(ValueError):
    """The selected citation cannot be read as exact supported Git text."""


def marker(line, kind):
    prefix = f'<!-- {kind} '
    need(line.startswith(prefix) and line.endswith(' -->')
         and line.count('<!--') == line.count('-->') == 1, 'invalid stock marker')
    obj = E.parse_json(line[len(prefix):-4].encode())
    need(type(obj) is dict, 'invalid stock marker object')
    return obj


def rendered(text):
    return ESCAPE.sub(r'\\\1', ' '.join(text.split()))


def body(row):
    value = row.get('body')
    need(type(value) is str and 0 < len(value.encode()) <= E.MAX_EVIDENCE_BYTES,
         'missing or invalid stock publication body')
    return value


def stock_terminal(summary, binding):
    """Keep the original stock body intact; select only its uniquely attributed terminal rendering."""
    raw = body(summary)
    lines = [line for line in raw.splitlines() if line.strip()]
    expected = (f"<!-- droid-review-completed:v1 head={binding['head_sha']} "
                f"run={binding['run_id']} attempt={binding['run_attempt']} -->")
    need(len(lines) >= 5 and lines[0] == SUMMARY and lines[-1] == expected
         and len(re.findall(r'droid-review-(?:active|completed):', raw, re.I)) == 1, 'wrong stock terminal marker')
    return lines


def stock_stale_parent(previous, head):
    return (f'<!-- droid-review:v1 head={previous} stale -->\n\n'
            f'<sub>Superseded by the review of `{head[:7]}`.</sub>')


def exact_actor(row, actor):
    user = row.get('user')
    return (type(user) is dict and type(user.get('id')) is int
            and user['id'] == actor and user.get('type') == 'Bot')


def index(rows):
    need(type(rows) in (tuple, list) and len(rows) <= 300
         and all(type(row) is dict and E._positive(row.get('id')) for row in rows)
         and len({row['id'] for row in rows}) == len(rows), 'bounded unique publication rows required')
    return {row['id']: row for row in rows}


def stock_inline_content(row, detail, head):
    lines = [line for line in body(row).splitlines() if line.strip()]
    need(len(lines) == 4 and lines[-1] == INLINE_OWNER, 'unsupported stock inline layout')
    m = marker(lines[2], 'droid-finding:v1')
    need(m == {'id': detail['id'], 'sev': detail['severity'], 'cat': detail['category'],
               'head': head, 'title': detail['title']}
         and lines[0] == f"`{detail['severity']}` **{rendered(detail['title'])}**"
         and lines[1] == rendered(detail['body']), 'stock inline content disagrees with its structured finding')


def stock_finding_id(identity, detail, name, anchor, line):
    root = [*identity, detail['id'], detail['side'], name, anchor, line,
            detail['category'], detail['title'], detail['body'], detail['why'], detail['verification']]
    return 'native-' + E.digest(E.canonical(root))[:56]


def stock_old_path(detail, item):
    old = (item['previous_path'] or item['path']) if item['old_blob'] else None
    need('oldPath' not in detail or (old is not None and detail['oldPath'] == old),
         'stock oldPath differs from the immutable source')
    return old


def _finding(wrapped, inline, parent, sticky, h, trigger, actor, patches, begin, end, source_catalog):
    stock_thread_node(wrapped)
    comment_id = stock_comment_id(wrapped)
    detail = wrapped['finding']
    need(detail.get('state') == wrapped.get('state') == 'open' and detail.get('id') == wrapped.get('id')
         and detail.get('severity') == wrapped.get('sev') and detail['severity'] in PRIORITY
         and detail.get('outside_diff') is False and detail.get('also_at') == []
         and ('optionalSuggestion' not in detail or type(detail['optionalSuggestion']) is bool),
         'ambiguous finding')
    row = inline[comment_id]
    parent = parent[row['pull_request_review_id']]
    prefix = trigger['url']
    name, side, line = path(row['path']), row['side'], row['line']
    url = f"{prefix}#discussion_r{row['id']}"
    part = patches.get(name, {}).get((side, line))
    parent_lines = [line for line in body(parent).splitlines() if line.strip()]
    declaration = (re.fullmatch(PARENT_COUNT + r' in `' + h[:7] + r'`\. \[Summary\]\('
                                + re.escape(sticky['html_url']) + r'\)', parent_lines[1])
                   if len(parent_lines) == 2 else None)
    need(part is not None and side in ('RIGHT', 'LEFT') and E._positive(line)
         and exact_actor(row, actor) and exact_actor(parent, actor)
         and row.get('pull_request_url') == trigger['api_url']
         and row.get('commit_id') == row.get('original_commit_id') == parent.get('commit_id') == h
         and parent.get('state') == 'COMMENTED'
         and parent.get('html_url') == f"{prefix}#pullrequestreview-{parent['id']}"
         and len(parent_lines) == 2 and parent_lines[0] == f'<!-- droid-review:v1 head={h} -->'
         and declaration is not None
         and begin <= E._time(row['created_at']) <= E._time(row['updated_at']) <= end
         and begin <= E._time(parent['submitted_at']) <= end
         and row['original_line'] == line == detail.get('line')
         and side == detail.get('side') and name == detail.get('path')
         and all(row.get(k) is None for k in ('start_line', 'start_side', 'original_start_line'))
         and detail.get('startLine') is None
         and wrapped['url'] == detail['threadUrl'] == row['html_url'] == url,
         'finding does not belong to the exact current publication and changed locus')
    stock_inline_content(row, detail, h)
    anchor = source_catalog['base' if side == 'LEFT' else 'head'].get(part)
    need(E._hex(anchor, 40), 'missing immutable finding blob')
    need(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', detail['id']), 'unsupported stock finding ID')
    finding = dict(id=stock_finding_id(trigger['identity'], detail, part, anchor, line), source_label=detail['severity'],
                   source_meaning=PRIORITY[detail['severity']], path=part, line=line,
                   title=detail['title'], source_ref=url,
                   combined_detail={field: detail[field] for field in ('body', 'why', 'verification')})
    E._finding(finding)
    return finding, parent['id'], declaration.groups()


def completed_passes(receipt, binding, job, begin, published):
    """Validate the protected projection of both original stock result files."""
    common = {'version', 'repository', 'pr', 'head_sha', 'base_ref', 'at', 'count'}
    try:
        need(type(receipt) is dict and receipt.keys() ==
             {'binding', 'action_sha', 'job_id', 'candidates', 'validator'}, 'missing stock pass results')
        E._binding(receipt['binding'])
        need(receipt['binding'] == binding and receipt['action_sha'] == ACTION_SHA
             and E._positive(job) and E._positive(receipt['job_id']) and receipt['job_id'] == job,
             'stock pass results belong to a different attempt')
        candidate, validator = receipt['candidates'], receipt['validator']
        for result, fields in ((candidate, common), (validator, common | {'skipped'})):
            need(type(result) is dict and result.keys() == fields
                 and type(result['version']) is int and result['version'] == 1
                 and result['repository'] == binding['repository']
                 and type(result['pr']) is int and result['pr'] == binding['pr']
                 and result['head_sha'] == binding['head_sha'] and result['base_ref'] == 'main'
                 and type(result['count']) is int and 0 <= result['count'] <= E.MAX_REPORT_ROWS,
                 'unsupported, incomplete or foreign stock result')
        need(candidate['count'] == validator['count'] and type(validator['skipped']) is int
             and validator['skipped'] == 0
             and begin <= E._time(candidate['at']) <= E._time(validator['at']) <= published,
             'stock results do not cover the complete ordered pair')
    except (ValueError, TypeError, KeyError):
        return None
    return {'job_id': receipt['job_id'], 'result_counts': [candidate['count'], validator['count']],
            'candidates_at': candidate['at'], 'validator_at': validator['at']}


def terminal_status(producer, binding, end):
    terminal = producer.get('terminal')
    if (type(terminal) is not dict or terminal.keys() != {'binding', 'completed_at', 'status', 'conclusion'}
            or terminal['status'] != 'completed'):
        return 'unknown'
    try:
        E._binding(terminal['binding'])
        if terminal['binding'] != binding or E._time(terminal['completed_at']) != end:
            return 'unknown'
    except E.Invalid:
        return 'unknown'
    conclusion = terminal['conclusion']
    if type(conclusion) is not str:
        return 'unknown'
    return {'success': 'completed', 'failure': 'failed', 'cancelled': 'cancelled',
            'timed_out': 'interrupted', 'skipped': 'skipped'}.get(conclusion, 'unknown')


def success_observation(terminal, binding, end, checked_at):
    fields = ('schema', 'receipt_observed_at', 'carrier_closed_at', 'attempt_success_observed_at', 'original_sha256')
    if (type(terminal) is not dict or terminal.keys() != {'binding', 'status', 'conclusion', *fields}
            or terminal['schema'] != 'canary-same-attempt-success-observation/v1'
            or terminal['binding'] != binding or terminal['status'] != 'completed' or terminal['conclusion'] != 'success'
            or binding['repository'] != 'KleinPerkins/kp-pr-bot-canary' or binding['repository_id'] != 1297059298
            or binding['workflow_ref'] != 'KleinPerkins/kp-pr-bot-canary/.github/workflows/native-review.yml@refs/heads/main'
            or not E._hex(terminal['original_sha256'], 64)):
        return None
    try:
        E._binding(terminal['binding'])
        if not (end <= E._time(terminal['receipt_observed_at']) <= E._time(terminal['carrier_closed_at'])
                <= E._time(terminal['attempt_success_observed_at']) <= E._time(checked_at)):
            return None
    except E.Invalid:
        return None
    return {key: terminal[key] for key in fields}


def sticky_origin(witness, binding, summary, actor, begin, posted, marker_end, observable=False):
    need(type(witness) is dict and witness.keys() == {'binding', 'observed_before', 'previous', 'current'},
         'missing independently observed sticky selection')
    E._binding(witness['binding'])
    current = witness['current']
    need(witness['binding'] == binding and type(current) is list and len(current) == 1
         and type(current[0]) is dict and E._positive(current[0].get('id')) and current[0] == summary
         and exact_actor(current[0], actor)
         and type(witness['previous']) is list and len(witness['previous']) == 1,
         'sticky selection is ambiguous or is not bound to the exact attempt')
    prior = witness['previous'][0]
    need(type(prior) is dict and E._positive(prior.get('id')) and prior['id'] == summary['id']
         and exact_actor(prior, actor)
         and prior['issue_url'] == summary['issue_url'] and prior['html_url'] == summary['html_url']
         and E._time(prior['created_at']) == posted
         and posted <= E._time(prior['updated_at']) <= E._time(witness['observed_before']) < begin,
         'previous sticky identity or observation differs')
    original = body(prior)
    lines = [line for line in original.splitlines() if line.strip()]
    end = COMPLETION.fullmatch(lines[-1]) if len(lines) >= 4 else None
    if not observable:
        need(end is not None and lines[0] == SUMMARY and lines[-1] != marker_end
             and sum(COMPLETION.fullmatch(line) is not None for line in lines) == 1,
             'previous sticky publication is not independently distinguishable')
    state = marker(lines[1], 'droid-review-state:v1')
    earlier = state.get('head')
    if observable:
        need(len(lines) >= 5 and lines[0] == SUMMARY and end is not None
             and lines[-1] != marker_end
             and len(re.findall(r'droid-review-(?:active|completed):', original, re.I)) == 1,
             'previous stock terminal marker differs')
    need(earlier == end[1] and E._hex(earlier, 40) and (not observable or earlier != binding['head_sha'])
         and (stock_reviewed(state, earlier) if observable else state.get('reviewed') == [earlier])
         and E._hex(state.get('base'), 40),
         'previous sticky state disagrees with its completion')
    return {'body_sha256': E.digest(original.encode()), 'updated_at': prior['updated_at'],
            'observed_at': witness['observed_before']}


def thread_digests(rows):
    return {str(key): E.digest(E.canonical(row)) for key, row in rows.items()}


def publication_digest(summary, reviews, inline, files, threads, sticky_update):
    return E.digest(E.canonical([summary, reviews, inline, files, threads, sticky_update]))


def final_publication(producer, binding, summary, reviews, inline, files):
    receipt = producer.get('publication_final')
    if (type(receipt) is not dict or receipt.keys() != {'binding', 'status', 'observation_sha256'}
            or receipt['status'] != 'final' or not E._hex(receipt['observation_sha256'], 64)):
        return None
    try:
        E._binding(receipt['binding'])
        if receipt['binding'] == binding:
            actual = publication_digest(summary, reviews, inline, files, producer.get('threads'),
                                        producer.get('sticky_update'))
            if actual == receipt['observation_sha256']:
                return actual
    except (ValueError, TypeError, OverflowError, RecursionError):
        pass
    return None


def selected_threads(selection, binding, begin, parents, comments, prior_history):
    """Reconcile authenticated attempt selections with independently observed PR rows."""
    gap = 'Review threads are missing exact attempt attribution or conflict with independent history.'
    try:
        need(type(selection) is dict and selection.keys() == {'binding', 'reviews', 'inline', 'prior'},
             'missing exact thread selection')
        E._binding(selection['binding'])
        need(selection['binding'] == binding, 'thread selection belongs to another attempt')
        current = []
        for name in ('reviews', 'inline'):
            ids = selection[name]
            need(type(ids) is list and len(ids) <= 300 and all(E._positive(i) for i in ids)
                 and len(ids) == len(set(ids)), 'invalid current thread IDs')
            current.append(set(ids))
    except (ValueError, TypeError, KeyError):
        return {}, {}, [gap]

    gaps = []
    historical = [set(), set()]
    prior = selection['prior']
    if type(prior) is not list or len(prior) > 300:
        gaps.append(gap)
        prior = []
    keys = ('repository', 'repository_id', 'pr', 'pr_node_id', 'head_sha', 'provider', 'workflow_ref')
    runs, attempts = {E._run(binding)}, {E._attempt(binding)}
    for witness in prior:
        try:
            need(type(witness) is dict and witness.keys() == {'binding', 'completed_at', 'reviews', 'inline'},
                 'invalid historic thread selection')
            other, end = witness['binding'], E._time(witness['completed_at'])
            E._binding(other)
            run, attempt = E._run(other), E._attempt(other)
            need(all(other[k] == binding[k] for k in keys) and end < begin
                 and other['base_sha'] == other['workflow_sha'] and other['run_attempt'] == 1
                 and run not in runs and attempt not in attempts, 'history is not a distinct earlier attempt')
            before = index(witness['reviews']), index(witness['inline'])
            retained = prior_history.get(run, {})
            need(retained.get('binding') == other and E._time(retained.get('completed_at')) == end
                 and retained.get('threads') == {'reviews': thread_digests(before[0]),
                                                 'inline': thread_digests(before[1])},
                 'previous thread attribution does not match retained history')
            for i, (old, observed) in enumerate(zip(before, (parents, comments))):
                need(not old.keys() & (historical[i] | current[i]), 'competing historic thread attribution')
                need(all(observed.get(key) == row for key, row in old.items()), 'historic thread is unavailable or edited')
            need(all(E._time(row['submitted_at']) <= end for row in before[0].values())
                 and all(row['pull_request_review_id'] in before[0]
                         and E._time(row['created_at']) <= E._time(row['updated_at']) <= end
                         for row in before[1].values()), 'historical thread is not contained in its attempt')
        except (ValueError, TypeError, KeyError):
            gaps.append(gap)
        else:
            runs.add(run)
            attempts.add(attempt)
            for seen, old in zip(historical, before):
                seen.update(old)

    if any(chosen | old != observed.keys()
           for chosen, old, observed in zip(current, historical, (parents, comments))):
        gaps.append(gap)
    return ({key: parents[key] for key in current[0] & parents.keys()},
            {key: comments[key] for key in current[1] & comments.keys()}, gaps)


def citation_sentence(material):
    return ' '.join(
        f"Reviewed {criterion}: " + ', '.join(f"{row['path']}:{row['line']}" for row in material
                                               if row['criterion'] == criterion) + '.'
        for criterion in dict.fromkeys(row['criterion'] for row in material))


def citation_markdown(text):
    # Match stock escaping without its irreversible prose whitespace folding.
    escaped = text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    return ESCAPE.sub(r'\\\1', escaped).replace('@', '@\u200b')


def citation_alias_spellings(name, suffix, fence, whole):
    yield name + suffix
    if not fence:
        return
    value = name + suffix if whole else name
    if any(len(run) == len(fence) for run in re.findall(r'`+', value)):
        return
    tail = '' if whole else suffix
    if value.strip(' '):
        yield f'{fence} {value} {fence}{tail}'
    if (not value.startswith('`') and not value.endswith('`')
            and not (value.startswith(' ') and value.endswith(' ') and value.strip(' '))):
        yield f'{fence}{value}{fence}{tail}'


def matches_citations(text, material, *, published=False, catalog=None):
    encode = citation_markdown if published else lambda value: value
    tick = encode('`')
    ticks = re.compile(f'(?:{re.escape(tick)})+')
    offset = 0

    def consume(value):
        nonlocal offset
        literal = encode(value)
        if not text.startswith(literal, offset):
            return False
        offset += len(literal)
        return True

    observed = []
    for criterion in dict.fromkeys(row['criterion'] for row in material):
        if (offset and not consume(' ')) or not consume(f'Reviewed {criterion}: '):
            return False
        first = True
        for row in material:
            if row['criterion'] != criterion:
                continue
            if not first and not consume(', '):
                return False
            first = False
            start = offset
            name, suffix = row['path'], f":{row['line']}"
            opening = ticks.match(text, offset)
            fence, whole = '', False
            if opening:
                closing = next((run for run in ticks.finditer(text, opening.end())
                                if run.group() == opening.group()), None)
                if closing is None:
                    return False
                content = text[opening.end():closing.start()]
                # CommonMark removes one syntactic space from both ends, not Git path whitespace.
                if content.startswith(' ') and content.endswith(' ') and content.strip(' '):
                    content = content[1:-1]
                offset = closing.end()
                fence = '`' * (len(opening.group()) // len(tick))
                whole = content == encode(name + suffix)
                if not whole and (content != encode(name) or not consume(suffix)):
                    return False
            elif name.startswith('`') or ', ' in name or '. Reviewed ' in name or not consume(name + suffix):
                return False
            observed.append((row, text[start:offset], suffix, fence, whole))
        if not consume('.'):
            return False
    if offset != len(text) or catalog is None:
        return offset == len(text)

    def folded(value):
        return STOCK_SPACE.sub(' ', value).lstrip(' ')

    def alias_key(at, name):
        return at, folded(name).strip(' `')

    # The raw pass files can prove an exact spelling; public Markdown alone cannot
    # distinguish two Git paths that the pinned stock renderer renders identically.
    aliases = {alias_key(row['at'], row['path']): [] for row, *_ in observed}
    for at in {row['at'] for row, *_ in observed}:
        for name in catalog[at]:
            key = alias_key(at, name)
            if key in aliases:
                aliases[key].append(name)
    return not any(citation_markdown(folded(spelling)) == token
                   for row, token, suffix, fence, whole in observed
                   for name in aliases[alias_key(row['at'], row['path'])] if name != row['path']
                   for spelling in citation_alias_spellings(name, suffix, fence, whole))


def immutable_stock_fields(wrapper):
    # Python equality treats JSON integers, floats and booleans with equal values alike.
    return E.canonical([
        {k: v for k, v in wrapper.items() if k not in ('state', 'finding', 'threadId')},
        {k: v for k, v in wrapper['finding'].items()
         if k not in ('state', 'fixedIn', 'isNew', 'pendingThreadAction')},
    ])


def stock_thread_node(wrapper, *, required=False):
    if not required and 'threadId' not in wrapper:
        return None
    node = wrapper.get('threadId')
    need(type(node) is str and re.fullmatch(r'[A-Za-z0-9+/_-]{1,126}={0,2}', node),
         'invalid stock thread node')
    return node


def stock_comment_id(wrapper, *, node=None):
    comment_id = wrapper['commentId']
    thread, nested = wrapper['thread'], wrapper['finding']['threadId']
    need(E._positive(comment_id) and (
        (E._positive(thread) and E._positive(nested) and thread == nested == comment_id)
        or (node is not None and thread == nested == node)), 'invalid stock REST thread identity')
    return comment_id


def stock_retained_identity(wrapper, before, *, observable=False):
    node = stock_thread_node(wrapper, required=True)
    old_node = stock_thread_node(before)
    stock_comment_id(wrapper, node=node if observable else None)
    stock_comment_id(before, node=old_node if observable else None)
    detail = wrapper['finding']
    compared = wrapper
    if (observable and old_node == node
            and wrapper['thread'] == detail['threadId'] == node
            and before['thread'] == before['finding']['threadId'] == before['commentId']):
        # Stock reloads the previous wrapper's GraphQL node in preference to its legacy REST ID.
        compared = dict(wrapper, thread=before['thread'], finding=dict(detail, threadId=before['thread']))
    need(wrapper['finding'].get('isNew', False) is False
         and (old_node is None or old_node == node)
         and immutable_stock_fields(compared) == immutable_stock_fields(before),
         'stock finding differs from retained evidence')


def stock_row_id(wrapper):
    ident, detail = wrapper['id'], wrapper['finding']
    stock_thread_node(wrapper)
    need(type(ident) is str and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', ident)
         and detail['id'] == ident and wrapper['state'] == detail['state']
         and wrapper['sev'] == detail['severity'] in PRIORITY, 'ambiguous stock finding')
    return ident


def stock_rows(state):
    rows = state['findings']
    need(type(rows) is list and len(rows) <= E.MAX_REPORT_ROWS, 'invalid stock findings')
    result = {}
    for wrapper in rows:
        ident = stock_row_id(wrapper)
        need(ident not in result, 'ambiguous stock finding')
        result[ident] = wrapper
    return result


def typed_stock_rows(rows):
    """Isolate only row defects with no competing identity in the typed publication."""
    valid, malformed = [], False
    stock_ids, threads, urls = set(), set(), set()
    for wrapper in rows:
        if type(wrapper) is dict:
            detail = wrapper.get('finding')
            detail = detail if type(detail) is dict else {}
            for seen, values in (
                (stock_ids, (wrapper.get('id'), detail.get('id'))),
                (threads, (wrapper.get('commentId'), wrapper.get('thread'), wrapper.get('threadId'),
                           detail.get('threadId'))),
                (urls, (wrapper.get('url'), detail.get('threadUrl'))),
            ):
                keys = {value for value in values if type(value) in (str, int)}
                need(seen.isdisjoint(keys), 'competing stock finding identity')
                seen.update(keys)
        try:
            stock_row_id(wrapper)
        except (KeyError, TypeError, ValueError, AttributeError):
            malformed = True
        else:
            valid.append(wrapper)
    return valid, malformed


def stock_reviewed(state, head):
    reviewed = state['reviewed']
    need(type(reviewed) is list and 0 < len(reviewed) <= STOCK_REVIEWED_LIMIT
         and reviewed[-1] == head and all(E._hex(sha, 40) for sha in reviewed)
         and len(set(reviewed)) == len(reviewed), 'invalid stock reviewed history')
    return reviewed


def observable_inline_rows(inline, head):
    current, historical = [], {}
    for key, row in index(inline).items():
        if row['original_commit_id'] == head:
            current.append(row)
        else:
            historical[key] = row
    return current, historical


def observable_relocations(state, prior_state, origin_line):
    """Select historical single-line display changes, including those carried to a later head."""
    if prior_state is None:
        return
    current = stock_rows(state)
    for ident, before in stock_rows(prior_state).items():
        if before['state'] != 'resolved':
            continue
        after = current.get(ident)
        origin = origin_line(before)
        if before['finding']['line'] != origin or (after and after['finding']['line'] != origin):
            need(after is not None and after['state'] == 'resolved', 'located historical resolution is missing')
            yield ident, before, after, origin


def stock_line_witness(row, wrapper, origin_line, source):
    """Corroborate the display line with a protected inline observation; reconstruct its immutable root."""
    detail = wrapper['finding']
    need(E._positive(row['id']) and row['id'] == wrapper['commentId']
         and row['html_url'] == wrapper['url'] and row['path'] == detail['path']
         and row['side'] == detail['side'] == 'RIGHT'
         and E._positive(row['original_line']) and row['original_line'] == origin_line
         and E._hex(row['original_commit_id'], 40) and row['commit_id'] == row['original_commit_id']
         and E._positive(row['line']) and E._positive(detail['line']) and row['line'] == detail['line']
         and detail.get('startLine') is None
         and all(row.get(k) is None for k in ('start_line', 'start_side', 'original_start_line'))
         and row['line'] <= len(git_lines(source(row['path']))),
         'stock display line lacks its exact protected inline location')
    return dict(row, line=origin_line)


def observable_transitions(state, binding, prior_state, *, located=()):
    """Classify exact stock transitions; callers independently authenticate the predecessor."""
    h, base = binding['head_sha'], binding['base_sha']
    reviewed = [h]
    prior = {}
    if prior_state is not None:
        old = prior_state['head']
        previous = stock_reviewed(prior_state, old)
        need(h not in previous, 'invalid stock predecessor')
        reviewed = (previous + reviewed)[-STOCK_REVIEWED_LIMIT:]
        prior = stock_rows(prior_state)
        for wrapper in prior.values():
            stock_comment_id(wrapper, node=wrapper.get('threadId'))
    need(state['head'] == h and state['base'] == base and state['reviewed'] == reviewed,
         'stock publication lacks its exact reviewed history')
    fresh, retained, resolved = {}, {}, {}
    for ident, wrapper in stock_rows(state).items():
        detail = wrapper['finding']
        if ident in prior:
            before = prior[ident]
            compared = wrapper
            if ident in located:
                need(before['state'] == wrapper['state'] == 'resolved', 'not a historical stock resolution')
                compared = dict(wrapper, finding=dict(detail, line=before['finding']['line']))
            stock_retained_identity(compared, before, observable=True)
            fixed = detail.get('fixedIn')
            action = detail.get('pendingThreadAction')
            if before['state'] == 'resolved':
                need(wrapper['state'] == 'resolved' and E._hex(fixed, 40) and fixed != h
                     and fixed == before['finding'].get('fixedIn') and action in (None, 'resolve'),
                     'historical stock resolution differs from its predecessor')
            else:
                need(before['state'] == 'open', 'unexpected predecessor state')
                if wrapper['state'] == 'open':
                    need(detail.get('isNew') is False and fixed is None and action is None,
                         'invalid open predecessor')
                    retained[ident] = wrapper
                else:
                    need(wrapper['state'] == 'resolved' and fixed == h and action in (None, 'resolve'),
                         'stock resolution names a different head or action')
                    resolved[ident] = wrapper
        else:
            need(wrapper['state'] == 'open' and detail.get('isNew') is True
                 and detail.get('fixedIn') is None and detail.get('pendingThreadAction') is None,
                 'unattributed stock finding')
            fresh[ident] = wrapper
    need({ident for ident, wrapper in prior.items() if wrapper['state'] == 'open'}
         == retained.keys() | resolved.keys(), 'missing prior open stock finding')
    return fresh, retained, resolved


def observable_inline(fresh, reviews, inline, binding, actor):
    """Join each genuinely new stock ID to exactly one current parent and inline locus."""
    h = binding['head_sha']
    pr_url = f"https://github.com/{binding['repository']}/pull/{binding['pr']}"
    parents, comments = index(reviews), index(inline)
    used = set()
    for wrapper in fresh.values():
        ident = stock_comment_id(wrapper)
        detail = wrapper['finding']
        row = comments.pop(ident, None)
        need(row is not None, 'missing exact new stock inline')
        parent_id = row['pull_request_review_id']
        parent = parents.get(parent_id)
        need(parent is not None and exact_actor(row, actor) and exact_actor(parent, actor)
             and row['original_commit_id'] == row['commit_id'] == parent['commit_id'] == h
             and row['path'] == detail['path'] and row['side'] == detail['side']
             and E._positive(row['line']) and row['original_line'] == row['line'] == detail['line']
             and wrapper['url'] == detail['threadUrl'] == row['html_url'] == f'{pr_url}#discussion_r{ident}',
             'new stock inline identity or locus differs')
        stock_inline_content(row, detail, h)
        used.add(parent_id)
    need(not comments and parents.keys() == used, 'unaccounted new stock parent or inline')


def observable_pass_pair(raw_pair, binding, assessment, material, *, max_bytes, fresh, retained):
    """Compare transient stock pass files to the original public assessment and findings."""
    values = [E.parse_json(raw, max_bytes=max_bytes) for raw in raw_pair]
    candidate, validator = values
    rows, decisions = candidate['comments'], validator['results']
    need(type(rows) is type(decisions) is list and len(rows) == len(decisions) <= E.MAX_REPORT_ROWS
         and validator['reviewSummary']['filesSkipped'] == [], 'skipped or incomplete passes')
    candidates = {r['id']: r for r in rows}
    need(all(type(value) is str and value for value in candidates) and len(candidates) == len(rows)
         and all(r['commit_id'] == binding['head_sha'] for r in rows), 'duplicate or foreign candidate')
    need(matches_citations(candidate['reviewSummary']['body'], material), 'candidate reports missing or different material')
    summary = validator['reviewSummary']['body']
    assessed = citation_markdown(summary)
    need(matches_citations(summary, material)
         and assessment in (assessed, f"No issues found in `{binding['head_sha'][:7]}`. {assessed}"),
         'validator assessment differs from publication')
    need(not candidate.get('reviewSummary', {}).get('filesSkipped'), 'candidate-side skipped scope')
    remaining = dict(fresh)
    approved = 0
    attributed = set()
    locus = ('path', 'line', 'side', 'commit_id')
    for choice in decisions:
        need(choice['status'] in ('approved', 'rejected'), 'invalid validator decision')
        approval = choice['status'] == 'approved'
        item = choice['comment' if approval else 'candidate']
        if approval or 'id' in item:
            need(type(item.get('id')) is str and item['id'] in candidates, 'candidate/decision mismatch')
            possible = [candidates[item['id']]]
        else:
            need(type(item.get('body')) is str and item['body'].strip(), 'missing rejected candidate body')
            possible = rows
        # The stock rejection omits ID but echoes the original body and locus.
        # Match against all candidates, not just those left after earlier decisions.
        fields = locus + tuple(k for k in ('body', 'startLine') if not approval and k in item)
        key = E.canonical([item[k] for k in fields])
        matches = [r['id'] for r in possible if E.canonical([r.get(k) for k in fields]) == key]
        need(len(matches) == 1 and matches[0] not in attributed, 'candidate/decision mismatch or ambiguous rejection')
        attributed.add(matches[0])
        if approval:
            approved += 1
            wrapper = remaining.pop(item['id'], None) or retained.get(item['id'])
            need(wrapper is not None, 'approval is not an open stock finding')
            fields = ('path', 'line', 'side', 'title', 'body', 'category', 'severity', 'why', 'verification')
            need(E.canonical([item[k] for k in fields]) == E.canonical([wrapper['finding'][k] for k in fields]),
                 'published finding differs')
        else:
            need(type(choice['reason']) is str and choice['reason'].strip(), 'missing rejection reason')
    need(not remaining, 'extra published finding')
    result = {}
    for data, phase, time in zip(values, ('candidates', 'validator'), ('generatedAt', 'validatedAt')):
        meta = data['meta']
        need(type(data['version']) is int and data['version'] == 1
             and (meta['repo'], meta['prNumber'], meta['headSha'], meta['baseRef']) ==
             (binding['repository'], binding['pr'], binding['head_sha'], 'main'), 'foreign pass')
        E._time(meta[time])
        result[phase] = meta[time]
    return dict(result, count=len(rows), approved=approved, fresh=len(fresh))


def observable_coverage(visible, lead, material, source, opened, resolved, catalog):
    """Match stock sections enabled by the protected profile, including attributed retained findings."""
    def title(row):
        value = ' '.join(row['title'].split()).rstrip('.').strip()
        return rendered(value if len(value) <= 70 else value[:69] + '…')

    def link(row, compact=False):
        return ('- ' + ('' if compact else f"`{row['severity']}` ")
                + f"[{title(row)}]({row['threadUrl']})" + (' · New' if not compact and row.get('isNew') else ''))

    gap = ['Missing or contradictory public scope assessment.']
    if len(visible) < 2:
        return gap, []
    prefix = '' if opened else lead + ' '
    sentence = visible[1]
    expected = [CLEAN_VERDICT, sentence]
    if opened:
        counts = Counter(row['severity'] for row in opened)
        compact = len(counts) == 1 and all(row.get('isNew') is not False for row in opened)
        n = len(opened)
        expected = ['### 🟡 Changes recommended', sentence,
                    f"**{n} open finding{'s' if n != 1 else ''}**" +
                    ''.join(f' · `{level}: {counts[level]}`' for level in PRIORITY if counts[level])]
        expected.extend(link(row, compact) for row in opened)
        old = [row for row in opened if row.get('isNew') is False]
        if old:
            expected += ['<details>', '<summary>Still open from earlier reviews</summary>',
                         *(link(row) for row in old), '</details>']
    if resolved:
        expected += ['<details>', f'<summary><strong>{len(resolved)} resolved since last review</strong></summary>',
                     *(f"- ~~{title(row)}~~ · fixed in `{row['fixedIn'][:7]}`" for row in resolved), '</details>']
    if opened:
        expected.append('<sub>Reply to a finding with a question, or comment `@droid fix` to apply valid fixes.</sub>')
    if visible != expected or not sentence.startswith(prefix) or not matches_citations(
            sentence[len(prefix):], material, published=True, catalog=catalog):
        return gap, []
    gaps, notes = [], []
    for row in material:
        try:
            content = git_lines(source(row['at'], row['path']))
        except CitationSourceUnavailable:
            gaps.append(PUBLIC_SOURCE_GAPS[0])
            continue
        if row['line'] > len(content) or content[row['line']-1].strip() != row['source_line']:
            gaps.append(PUBLIC_SOURCE_GAPS[1])
            continue
        notes.append(dict(row, status='public-citation'))
    return gaps, notes


def project(*, binding, scope, producer, summary, reviews, inline, files, brief_text, material, source, requested,
            verified_resolutions=(), prior_history=None, attempt_observation_at=None, stock_history=None):
    """`producer`, `binding`, and `scope` must come from protected independent readers.

    `producer['terminal']` is the independently observed run outcome, not publication content.
    `producer['configured_scope_sha256']` comes from the protected assignment, not stock inputs.
    `producer['pass_completion']` comes from the original result files, selected in the exact
    stock job by a protected reader. A green job, fixture or intended settings cannot supply it.
    `producer['sticky_update']` binds unique authenticated before and current selections to this run.
    `producer['threads']` binds the current review and inline IDs, and immutable prior observations.
    `producer['publication_final']` attests that collection of the exact observed publication is final.
    `source(at, path)` supplies merge-base or head Git blob bytes decoded as text.
    No transport, authority claims, acknowledgment, or merge action happens here.
    """
    E._binding(binding)
    E._binding(producer['binding'])
    h, b = binding['head_sha'], binding['base_sha']
    repo, pr = binding['repository'], binding['pr']
    pr_url = f'https://github.com/{repo}/pull/{pr}'
    api = f'https://api.github.com/repos/{repo}'
    manifest = scope['paths']
    inventory = sorted(row['path'] for row in manifest)
    accepted_citations = material_request(material)
    need(type(brief_text) is str and 0 < len(brief_text.encode()) <= 32_768, 'bounded frozen PR brief required')
    configured = E.digest(E.canonical([brief_text, material, requested]))
    need((scope['head_sha'], scope['base_sha']) == (h, b)
         and E.digest(scope['trusted_instructions'].encode()) == binding['instructions_sha256']
         and E.digest(E.canonical(inventory)) == binding['inventory_sha256']
         and binding['provider'] == 'factory' and binding['workflow_sha'] == b
         and binding['run_attempt'] == 1 and E._positive(binding['run_id'])
         and producer['action_sha'] == ACTION_SHA
         and producer['binding'] == binding and producer['diff_sha256'] == scope['diff_sha256']
         and producer['merge_base_sha'] == scope['merge_base_sha']
         and producer.get('configured_scope_sha256') == configured
         and type(producer.get('publisher_id')) is int and producer['publisher_id'] > 0,
         'producer or scope is not bound to the exact protected assignment')
    actor = producer['publisher_id']
    observable = producer.get('coverage_format') == 'public-citations/v1'
    marker_end = f"<!-- droid-review-completed:v1 head={h} run={binding['run_id']} attempt=1 -->"
    lines = [line for line in body(summary).splitlines() if line.strip()]
    if observable:
        lines = stock_terminal(summary, binding)
        need(producer.get('fallback_scan') == OBSERVABLE_FALLBACK_SCAN, 'original fallback scan is unverified')
    begin, end = E._time(producer['started_at']), E._time(producer['completed_at'])
    posted, updated = E._time(summary['created_at']), E._time(summary['updated_at'])
    need(E._positive(summary.get('id')) and exact_actor(summary, actor)
         and summary['issue_url'] == f'{api}/issues/{pr}'
         and summary['html_url'] == f"{pr_url}#issuecomment-{summary['id']}"
         and posted <= updated and begin <= updated <= end and len(lines) >= 4
         and lines[0] == SUMMARY
         and lines[-1] == marker_end and sum(COMPLETION.fullmatch(line) is not None for line in lines) == 1,
         'summary is not the exact current producer publication')
    state = marker(lines[1], 'droid-review-state:v1')
    need(state.get('head') == h and state.get('base') == b
         and type(state.get('findings')) is list and len(state['findings']) <= E.MAX_REPORT_ROWS,
         'stock structured state is stale or malformed')
    origin = None
    if posted < begin:
        origin = sticky_origin(producer.get('sticky_update'), binding, summary, actor, begin, posted, marker_end,
                               observable)
    else:
        need('sticky_update' not in producer, 'new publication contradicts independently observed sticky selection')
    locations = {}
    current_inline = inline
    if observable:
        current_inline, locations = observable_inline_rows(inline, h)
        need(origin is not None or not locations, 'unexpected historical inline locations')
    malformed_wrappers = False
    if state.get('reviewed') != [h] or (observable and origin is not None) or (
            (observable or attempt_observation_at is not None) and verified_resolutions):
        need(origin is not None and stock_history is not None, 'retained stock history is unverified')
        open_rows = stock_history(state, origin, locations) if observable else stock_history(state, origin)
    elif observable:
        fresh, _, _ = observable_transitions(state, binding, None)
        open_rows = fresh.values()
    else:
        open_rows, malformed_wrappers = typed_stock_rows(state['findings'])
    inventory_set = set(inventory)
    need(len(files) == len(inventory_set) == len(inventory)
         and {row['filename'] for row in files} == inventory_set, 'publication file inventory differs')
    frozen = {row['path']: row for row in manifest}
    observation = None
    if attempt_observation_at is None:
        outcome = terminal_status(producer, binding, end)
    else:
        observation = success_observation(producer.get('terminal'), binding, end, attempt_observation_at)
        outcome = 'completed' if observation is not None else 'unknown'
    gaps = [] if outcome == 'completed' else ['Independent successful completion of this exact run is unverified.']
    passes = completed_passes(producer.get('pass_completion'), binding, producer.get('stock_job_id'), begin, updated)
    if passes is None:
        gaps.append('Both original stock pass results are not verified for this attempt.')
    unsettled = malformed_wrappers
    if malformed_wrappers:
        gaps.append('A structured finding lacks exact independent attribution or evidence.')
    patches = {}
    try:
        brief(brief_text, material)
    except ValueError:
        unsettled = True
        gaps.append('Frozen PR brief and selected criteria differ.')
    for row in files:
        item = frozen[row['filename']]
        try:
            need(row.get('status') == {'A': 'added', 'D': 'removed', 'M': 'modified', 'R': 'renamed'}[item['change']]
                 and row.get('previous_filename') == item['previous_path']
                 and row['sha'] == (item['new_blob'] or item['old_blob']), 'changed file differs')
            patches[item['path']] = loci(row, source, scope['patches'][item['path']])
        except (KeyError, TypeError, ValueError):
            unsettled = True
            gaps.append('A changed patch differs from the complete immutable source.')
    parents, comments = index(reviews), index(current_inline)
    parents = {key: row for key, row in parents.items() if row.get('commit_id') == h and exact_actor(row, actor)}
    comments = {key: row for key, row in comments.items() if row.get('commit_id') == h and exact_actor(row, actor)}
    parents, comments, thread_gaps = selected_threads(producer.get('threads'), binding, begin, parents, comments,
                                                      prior_history or {})
    unsettled |= bool(thread_gaps)
    gaps.extend(thread_gaps)
    findings, linked, parent_claims, parent_severity = [], set(), {}, {}
    finding_keys = set()
    trigger = {'url': pr_url, 'api_url': f'{api}/pulls/{pr}',
               'identity': (binding['repository_id'], pr, binding['pr_node_id'])}
    for wrapped in open_rows:
        try:
            if observable:
                detail = wrapped['finding']
                stock_old_path(detail, frozen[detail['path']])
            found, parent_id, claim = _finding(wrapped, comments, parents, summary, h, trigger, actor, patches,
                                               begin, updated, scope['source_catalog'])
            finding_key = found['id']
            need(found['source_ref'] not in linked and finding_key not in finding_keys, 'duplicate inline finding')
        except (KeyError, TypeError, ValueError, IndexError, AttributeError):
            unsettled = True
            gaps.append('A structured finding lacks exact independent attribution or evidence.')
        else:
            findings.append(found)
            linked.add(found['source_ref'])
            finding_keys.add(finding_key)
            parent_claims[parent_id] = claim
            parent_severity.setdefault(parent_id, Counter())[found['source_label']] += 1
    if observable and passes is not None:
        # Rejections and posting filters can reduce fresh findings; retained rows use separate evidence.
        need(len(findings) <= passes['result_counts'][1], 'fresh stock findings exceed verified result count')
    for parent_id, levels in parent_severity.items():
        claimed_total, claimed_levels = parent_claims[parent_id]
        parts = claimed_levels.split(', ')
        if claimed_total != str(sum(levels.values())) or len(parts) != len(levels) or set(parts) != {
                f'{count} {level}' for level, count in levels.items()}:
            gaps.append('A parent review disagrees with its attributed inline finding count or severity.')
    visible = lines[2:-1]
    links = [(m[1], m[2]) for line in visible if (m := LINK.fullmatch(line))]
    counts = [line for line in visible if OPEN.fullmatch(line)]
    lead = f'No issues found in `{h[:7]}`.'
    clean = bool(len(visible) > 1 and visible[0] == CLEAN_VERDICT
                 and (visible[1] == lead or visible[1].startswith(lead + ' '))
                 and visible.count(CLEAN_VERDICT) == 1 and not any(line in VERDICTS for line in visible))
    if not observable and open_rows:
        severity = Counter(row['source_label'] for row in findings)
        if visible[:1] == [BLOCKING_VERDICT] and not any(severity[level] for level in ('P0', 'P1', 'P2')):
            gaps.append('The blocking summary has no attributable blocking finding.')
        count = len(findings)
        expected_count = f"**{count} open finding{'s' if count != 1 else ''}**" + ''.join(
            f' · `{level}: {severity[level]}`' for level in PRIORITY if severity[level])
        expected_links = {(rendered(row['title']), row['source_ref']) for row in findings}
        if (not visible or visible[0] not in VERDICTS or sum(line in VERDICTS for line in visible) != 1
                or any(line == CLEAN_VERDICT or line == lead or line.startswith(lead + ' ') for line in visible)
                or set(links) != expected_links or len(links) != len(expected_links) or counts != [expected_count]):
            gaps.append('Visible findings do not match the selected inline findings.')
    elif not observable and (not clean or links or counts):
        gaps.append('Explicit current-head clean assessment is missing.')
    if set(parents) != set(parent_claims) or len(comments) != len(findings):
        unsettled = True
        gaps.append('Current publication contains unaccounted inline or parent reviews.')
    prose = [line for line in visible if line not in VERDICTS and not LINK.fullmatch(line)
             and not OPEN.fullmatch(line)]

    def material_source(at, name):
        nonlocal unsettled
        try:
            return source(at, name)
        except (ValueError, KeyError):
            unsettled = True
            raise

    if observable:
        # Stock renders a historical fix again only while its thread resolution is pending.
        resolved = [row['finding'] for row in state['findings'] if row.get('state') == 'resolved'
                    and (row['finding']['fixedIn'] == h or row['finding'].get('pendingThreadAction') == 'resolve')]
        opened = [row['finding'] for row in state['findings'] if row.get('state') == 'open']
        material_gaps, notes = observable_coverage(visible, lead, material, source, opened, resolved,
                                                   scope['source_catalog'])
        unsettled |= any(gap in PUBLIC_SOURCE_GAPS for gap in material_gaps)
    else:
        material_gaps, notes = assess(accepted_citations, '\n'.join(prose), material_source,
                                      clean_lead=lead if clean and not open_rows else None)
    if not covers_changes(notes, manifest, patches):
        gaps.append('Published context lacks an exact changed locus or pure-rename destination citation, '
                    'or the change includes unsupported Git mode metadata.')
    finalized = None if unsettled else final_publication(producer, binding, summary, reviews, inline, files)
    if finalized is None:
        gaps.append('Independent final publication collection for this exact run is unverified.')
    gaps = list(dict.fromkeys(gaps + material_gaps))
    need(type(verified_resolutions) in (tuple, list) and len(verified_resolutions) <= E.MAX_REPORT_ROWS,
         'malformed verified resolution input')
    for fix in verified_resolutions:
        E._resolution(fix)
        need(fix['head_sha'] == h, 'verified resolution does not belong to the selected head')
    return E.canonical(dict(
        schema=E.SCHEMA, binding=binding, started_at=producer['started_at'], completed_at=producer['completed_at'],
        source_ref=summary['html_url'], status='partial' if gaps and outcome == 'completed' else outcome,
        coverage=dict(state='incomplete' if gaps else 'complete', limitations=gaps),
        requested=requested, observed=producer.get('observed', []), findings=findings,
        resolutions=[] if gaps else list(verified_resolutions),
        extensions={'publication': {'summary_id': summary['id'], 'body_sha256': E.digest(body(summary).encode()),
                                    **({'fallback_scan': OBSERVABLE_FALLBACK_SCAN} if observable else {}),
                                    'created_at': summary['created_at'], 'updated_at': summary['updated_at'],
                                    'final_observation_sha256': finalized,
                                    'diff_sha256': scope['diff_sha256'], 'configured_scope_sha256': configured,
                                    'threads': {
                                        'reviews': thread_digests({i: parents[i] for i in parent_claims}),
                                        'inline': thread_digests(locations | {i: r for i, r in comments.items()
                                                                              if r.get('html_url') in linked}),
                                    },
                                    'assessment': notes, **({'pass_completion': passes} if passes is not None else {}),
                                    **({'sticky_origin': origin} if origin else {}),
                                    **({'same_attempt_success_observation': observation}
                                       if observation is not None else {})}},
    ))
