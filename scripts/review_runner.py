#!/usr/bin/env python3
"""Request a fresh review of a Dev PR from a configured reviewer."""
import argparse
import fcntl
import importlib.util
import io
import os
import re
import selectors
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

# Support Python isolated mode and imports from the workflow and test harness.
def load(name):
    path = Path(__file__).with_name(name + '.py')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


contract = load('review_contract')
legacy = load('local_review')
creation = load('create_review_pr')
require = contract.require
MAX_INPUT = legacy.MAX_INPUT
_CONFORMANCE_FRAMES = {
    '75beb456fe94ee2074cb7eeb8f9a146e764c95015cc7d66d9202cbd087a661c6',
    'a7e519c9be0c8757ba717a7d466ac0cd0453dd14bae2616e06e628b2daa9bf87',
}
SHARED_CONTEXT = ('\nContext format shared-blob/v1: a context row with exactly "base" (text) and '
                  '"shared_blob": true supplies that same regular-file text and mode at BOTH revisions; '
                  'it is not a deletion. A row with exactly "base" (text) and "head_edge_edit": [p, middle, s] '
                  'supplies both texts for a changed regular file with the same mode at both revisions. '
                  'The head is the first p Unicode code points of base, then literal middle, then the last s '
                  'Unicode code points of base (no suffix when s is zero). Counts do not overlap. Do not '
                  'normalize text. An ordinary row supplies only its explicit "base"/"head" sides. '
                  'Do not infer identical modes from equal explicit text. Review all supplied evidence; '
                  'return incomplete coverage if you cannot interpret this format.\n')


def _edge_edit(base, head):
    limit = min(len(base), len(head))
    prefix = suffix = 0
    while prefix < limit and base[prefix] == head[prefix]:
        prefix += 1
    while suffix < limit - prefix and base[-suffix-1] == head[-suffix-1]:
        suffix += 1
    return {'base': base, 'head_edge_edit': [prefix, head[prefix:len(head)-suffix], suffix]}


def expand_context(context):
    require(isinstance(context, dict), 'invalid review context')
    expanded = {}
    for path, row in context.items():
        require(isinstance(row, dict) and row, 'invalid review context row')
        if set(row) == {'base', 'shared_blob'} and row['shared_blob'] is True:
            sides = {'base': row['base'], 'head': row['base']}
        elif set(row) == {'base', 'head_edge_edit'}:
            base, edit = row['base'], row['head_edge_edit']
            require(isinstance(base, str) and isinstance(edit, list) and len(edit) == 3,
                    'invalid review context edge edit')
            prefix, middle, suffix = edit
            require(type(prefix) is type(suffix) is int and isinstance(middle, str)
                    and prefix >= 0 and suffix >= 0 and prefix + suffix <= len(base),
                    'invalid review context edge edit')
            sides = {'base': base, 'head': base[:prefix] + middle + base[len(base)-suffix:]}
        else:
            require(set(row) <= {'base', 'head'}, 'unknown or conflicting review context encoding')
            sides = row
        for value in sides.values():
            require(isinstance(value, str), 'invalid review context text')
            value.encode('utf-8')
        expanded[path] = sides
    return expanded


def status_log(root, **event):
    with (root / 'progress.jsonl').open('ab') as stream:
        stream.write(contract.canonical(dict(event, at=contract.utc())) + b'\n')
        stream.flush()
        os.fsync(stream.fileno())


def private_state(path):
    root = path.resolve()
    root.mkdir(mode=0o700, parents=False, exist_ok=True)
    require(root.is_dir() and root.stat().st_uid == os.getuid()
            and root.stat().st_mode & 0o077 == 0, 'review state must be private')
    return root


def config(path):
    require(path.is_file() and path.stat().st_uid == os.getuid()
            and path.stat().st_mode & 0o077 == 0, 'review configuration must be private')
    value = contract.parse(path.read_bytes())
    require(isinstance(value, dict) and set(value) == {'scope', 'routes'}
            and value['scope'] == 'personal' and isinstance(value['routes'], list)
            and 0 < len(value['routes']) <= 8, 'invalid Personal review configuration')
    names = set()
    for route in value['routes']:
        require(isinstance(route, dict) and contract.matching(route.get('name'), '[A-Za-z0-9_.-]{1,64}')
                and route['name'] not in names, 'invalid or repeated route')
        names.add(route['name'])
        kind = route.get('kind')
        fields = {'name', 'kind', 'repository_id', 'timeout'}
        require(type(route.get('timeout')) is int and 1 <= route['timeout'] <= 3600
                and type(route.get('repository_id')) is int and route['repository_id'] > 0,
                'invalid route scope or deadline')
        if kind == 'local':
            require(set(route) == fields | {'port', 'model'} and type(route['port']) is int
                    and 1 <= route['port'] <= 65535 and contract.bounded_text(route['model'], 200),
                    'invalid local model route')
        elif kind == 'codex':
            require(set(route) == fields | {'cli', 'profile', 'credential_store'}
                    and isinstance(route['cli'], str) and Path(route['cli']).is_absolute()
                    and isinstance(route['profile'], str) and Path(route['profile']).is_absolute()
                    and route['credential_store'] in ('keyring', 'file'), 'invalid hosted Codex route')
        else:
            require(kind == 'agent' and set(route) == fields | {'argv'}
                    and isinstance(route['argv'], list) and route['argv']
                    and all(contract.bounded_text(arg, 4096) for arg in route['argv'])
                    and Path(route['argv'][0]).is_absolute(), 'invalid trusted agent command')
    return value['routes']


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def run_child(argv, *, cwd, input_data, timeout, env, on_start, on_chunk=None, on_exit=None):
    # Bound stdout and stderr together. Only stdout reaches the report parser.
    scratch = {'dir': cwd} if on_exit is not None else {}
    with tempfile.TemporaryFile(**scratch) as source, selectors.DefaultSelector() as selector:
        source.write(input_data)
        source.seek(0)
        child = subprocess.Popen(argv, cwd=cwd, stdin=source, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, env=env, start_new_session=True)
        try:
            on_start()
            for stream in (child.stdout, child.stderr):
                selector.register(stream, selectors.EVENT_READ)
            stdout = bytearray()
            received = 0
            deadline = time.monotonic() + timeout
            while selector.get_map():
                remaining = deadline - time.monotonic()
                require(remaining > 0, 'review process deadline')
                for key, _ in selector.select(remaining):
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    received += len(chunk)
                    require(received <= legacy.MAX_OUTPUT, 'review process output limit')
                    if key.fileobj is child.stdout:
                        stdout.extend(chunk)
                        if on_chunk is not None:
                            on_chunk(chunk)
            exit_code = child.wait(timeout=max(0.1, deadline - time.monotonic()))
            require(exit_code == 0, 'review process failed')
            if on_exit is not None:
                on_exit(child.pid, exit_code)
            return bytes(stdout)
        finally:
            try:
                legacy.stop(child)
            finally:
                child.stdout.close()
                child.stderr.close()


def envelope(packet, instructions, schema):
    return contract.canonical({'instructions': instructions, 'packet': packet, 'response_schema': schema})


def invoke(route, packet, instructions, progress, *, schema=contract.REPORT_SCHEMA):
    return _invoke(route, packet, instructions, progress, schema, envelope(packet, instructions, schema))


def _observe_conformance(route, frame, route_sha256, compare):
    """Deliver one approved synthetic custody pair to a private in-memory comparator."""
    require(type(frame) is bytes and len(frame) <= MAX_INPUT
            and contract.digest(frame) in _CONFORMANCE_FRAMES, 'unapproved conformance frame')
    frozen = contract.parse(frame)
    _invoke(route, frozen['packet'], frozen['instructions'], lambda _: None, frozen['response_schema'],
            frame, _observation=(route_sha256, compare))


def _darwin_user_temp():
    require(sys.platform == 'darwin', 'conformance requires private Darwin user scratch')
    raw = subprocess.check_output(['/usr/bin/getconf', 'DARWIN_USER_TEMP_DIR'], timeout=5)
    root = Path(os.fsdecode(raw.rstrip(b'\n'))).resolve(strict=True)
    require(re.fullmatch(r'/private/var/folders/[^/]+/[^/]+/T', str(root)) is not None,
            'unrecognized Darwin user scratch')
    return root


def _conformance_scratch_root():
    system = _darwin_user_temp()
    configured = Path(os.environ.get('TMPDIR', system))
    require(configured.is_absolute(), 'invalid conformance scratch path')
    root = configured.resolve(strict=True)
    require(root.is_relative_to(system) and (configured == root
            or (configured.parts[:2] == ('/', 'var') and Path('/private', *configured.parts[1:]) == root)),
            'conformance scratch must be within private Darwin user scratch')
    uid = os.getuid()
    for path in (root, *root.parents):
        mode = path.stat()
        require(stat.S_ISDIR(mode.st_mode) and mode.st_uid in (0, uid) and not mode.st_mode & 0o022,
                'untrusted conformance scratch ancestor')
        if path in (root, system):
            require(mode.st_uid == uid and not mode.st_mode & 0o077, 'conformance scratch is not private')
        # Bare and separate Git directories can have no .git entry of their own.
        for marker in ('.git', 'HEAD', 'objects', 'refs', 'commondir', 'gitdir'):
            try:
                (path / marker).lstat()
            except FileNotFoundError:
                continue
            raise contract.Invalid('conformance scratch must be outside Git storage')
    return root


def _invoke(route, packet, instructions, progress, schema, data, *, _observation=None):
    require(len(data) <= MAX_INPUT, 'review packet exceeds limit')
    if _observation is not None:
        route_sha, compare = _observation
        route = dict(route)
        require(data == envelope(packet, instructions, schema) and contract.digest(data) in _CONFORMANCE_FRAMES
                and route.get('kind') == 'codex' and route.get('repository_id') == creation.REPOSITORY_ID
                and route.get('timeout') == 360 and route.get('credential_store') == 'file'
                and contract.digest(contract.canonical(route)) == route_sha and callable(compare),
                'unapproved conformance observation')
        attempt = uuid.uuid4().hex
    if route['kind'] == 'local':
        body = contract.canonical({'model': route['model'], 'stream': False,
                'response_format': {'type': 'json_schema', 'json_schema': {
                    'name': 'dev_review', 'strict': True, 'schema': schema}},
                'messages': [{'role': 'system', 'content': instructions},
                             {'role': 'user', 'content': contract.canonical(packet).decode()}]})
        request = urllib.request.Request(f"http://127.0.0.1:{route['port']}/v1/chat/completions",
                                        data=body, headers={'Content-Type': 'application/json'})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        progress('local_request_started')
        with opener.open(request, timeout=route['timeout']) as response:
            progress('service_acknowledged')
            raw = response.read(legacy.MAX_OUTPUT + 1)
        require(len(raw) <= legacy.MAX_OUTPUT, 'local response exceeds limit')
        choice, = contract.parse(raw)['choices']
        require(choice.get('finish_reason') == 'stop' and not choice['message'].get('tool_calls'),
                'local model did not complete a no-tool report')
        result = contract.parse(choice['message']['content'])
    elif route['kind'] == 'codex':
        scratch_options = {'dir': _conformance_scratch_root()} if _observation is not None else {}
        with tempfile.TemporaryDirectory(prefix='dev-hosted-review-', **scratch_options) as scratch:
            root = Path(scratch)
            instruction_file = root / 'instructions.txt'
            instruction_file.write_text(instructions)
            final = root / 'final.json'
            output_schema = root / 'response-schema.json'
            output_schema.write_bytes(contract.canonical(schema))
            env = {key: os.environ[key] for key in ('PATH', 'HOME', 'USER', 'LANG', 'TMPDIR')
                   if key in os.environ}
            env['CODEX_HOME'] = route['profile']
            argv = [route['cli'], 'exec', '--strict-config', '--ignore-user-config', '--ignore-rules',
                    '--ephemeral', '--json', '--skip-git-repo-check', '--sandbox', 'read-only',
                    '-C', scratch, '-c', 'approval_policy="on-request"', '-c', 'project_doc_max_bytes=0',
                    '-c', 'forced_login_method="chatgpt"', '-c', 'features.shell_tool=false',
                    '-c', 'features.plugins=false', '-c', 'cli_auth_credentials_store='
                    + contract.canonical(route['credential_store']).decode(), '-c',
                    'model_instructions_file=' + contract.canonical(str(instruction_file)).decode(),
                    '--output-schema', str(output_schema), '--output-last-message', str(final), '-']
            buffer = bytearray()
            def observe(chunk):
                buffer.extend(chunk)
                while b'\n' in buffer:
                    line, _, remainder = buffer.partition(b'\n')
                    buffer[:] = remainder
                    try:
                        event = contract.parse(line)
                    except ValueError:
                        continue
                    if isinstance(event, dict) and event.get('type') == 'turn.started':
                        progress('review_turn_started')
            stdin = contract.canonical(packet)
            child_exit = []
            options = {}
            if _observation is not None:
                options['on_exit'] = lambda pid, code: child_exit.append((pid, code))
                instructions_sha = contract.digest(instruction_file.read_bytes())
                schema_sha = contract.digest(output_schema.read_bytes())
            raw = run_child(argv, cwd=scratch, input_data=stdin,
                             timeout=route['timeout'], env=env, on_chunk=observe,
                             on_start=lambda: progress('process_started'), **options)
            if _observation is None:
                require(final.is_file() and final.stat().st_size <= legacy.MAX_OUTPUT,
                        'hosted review has no final report')
                _, result = legacy.captured_report(raw, final.read_text(), lambda value: value)
            else:
                require(len(child_exit) == 1 and child_exit[0][0] > 0 and child_exit[0][1] == 0,
                        'conformance child exit missing or conflicting')
                # Bind the unedited bytes and parser input to a single bounded read.
                with os.fdopen(os.open(final, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
                    require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), 'invalid conformance final report')
                    last = stream.read(legacy.MAX_OUTPUT + 1)
                require(len(last) <= legacy.MAX_OUTPUT, 'hosted review has no final report')
                with io.TextIOWrapper(io.BytesIO(last)) as text:
                    thread, result = legacy.captured_report(raw, text.read(), lambda value: value)
                pid, code = child_exit[0]
                receipt = dict(attempt=attempt, pid=pid, exit_code=code, thread=thread, route_sha256=route_sha,
                               frame_sha256=contract.digest(data), stdin_sha256=contract.digest(stdin),
                               instructions_sha256=instructions_sha, schema_sha256=schema_sha,
                               events_sha256=contract.digest(raw), final_sha256=contract.digest(last))
    else:
        # Commands are configured in a private, trusted environment file. The adapter
        # owns provider auth and must run a fresh no-tool review from the packet alone.
        with tempfile.TemporaryDirectory(prefix='dev-independent-review-') as scratch:
            env = {key: os.environ[key] for key in ('PATH', 'HOME', 'USER', 'LANG', 'TMPDIR',
                                                   'CODEX_HOME') if key in os.environ}
            for key in os.environ:
                if key.startswith('DEV_REVIEW_AUTH_'):
                    env[key] = os.environ[key]
            raw = run_child(route['argv'], cwd=scratch, input_data=data, timeout=route['timeout'],
                             env=env, on_start=lambda: progress('process_started'))
        result = contract.parse(raw)
    progress('report_returned')
    if _observation is not None:
        require(compare(receipt, raw, last) is True, 'conformance comparison is inconclusive')
    return result, raw


def target(api, name, number):
    prefix = '/repos/' + name
    repository = api.call('GET', prefix)
    require(repository.get('full_name') == name and repository.get('id') == creation.REPOSITORY_ID
            and repository.get('private') is False and repository.get('default_branch') == 'main',
            'repository identity is outside this release')
    pr = api.call('GET', prefix + f'/pulls/{number}')
    repository_id = repository['id']
    require(pr.get('state') == 'open' and pr.get('merged') is False
            and pr.get('number') == number and pr['base']['ref'] == 'main'
            and all(pr[k]['repo']['id'] == repository_id for k in ('head', 'base')),
            'PR is outside the supported review scope')
    base = api.call('GET', prefix + '/git/ref/heads/main')['object']['sha']
    require(pr['base']['sha'] == base, 'PR base changed')
    return pr, base


def page_comments(api, prefix, number):
    result = []
    for page in range(1, 101):
        rows = api.call('GET', prefix + f'/issues/{number}/comments?per_page=100&page={page}')
        require(isinstance(rows, list), 'invalid review comment response')
        result.extend(rows)
        if len(rows) < 100:
            return result
    raise contract.Invalid('review comment page limit')


def freeze(repo, name, pr, base, context, *, shared=False):
    git = lambda *args: legacy.git(repo, *args)
    if shared:
        top = Path(os.fsdecode(git('rev-parse', '--show-toplevel').removesuffix(b'\n')))
        require(Path(repo).resolve() == top.resolve(), 'shared context requires the repository top level')
    head = pr['head']['sha']
    raw_policy = git('show', base + ':.github/review-enrollments.json')
    policy = contract.parse(raw_policy)
    require(policy.get('repository_id') == creation.REPOSITORY_ID and name in policy['repository_names']
            and policy.get('portable_review') == 'v2', 'portable review policy is not active on the base')
    if shared:
        require(name == 'KleinPerkins/dev' and policy.get('enabled') is True
                and not any(key.startswith('portable_review_') for key in policy),
                'shared context requires ordinary Dev v2')
    merge = git('merge-base', base, head).decode().strip()
    diff = git('diff', '--no-ext-diff', '--no-textconv', '--no-color', '--binary', base + '...' + head, '--')
    core = {'repository': name, 'repository_id': creation.REPOSITORY_ID, 'head_sha': head, 'base_sha': base,
            'merge_base_sha': merge, 'diff_sha256': contract.digest(diff), 'policy_sha256': contract.digest(raw_policy)}
    packet = legacy.frozen_input(repo, dict(core, origin_account='portable-review'), raw_policy)
    packet.pop('trusted_policy')
    packet['tuple'] = contract.validate_tuple(dict(core, pr=pr['number'], pr_node_id=pr['node_id']))
    packet['trusted_policy'] = git('show', base + ':_ops/POLICY.md').decode()
    packet['context'] = {}
    for path in context:
        require(contract.matching(path, '[A-Za-z0-9_./-]+') and not path.startswith(('/', '-'))
                and all(part not in ('.', '..', '') for part in path.split('/')), 'invalid context path')
        revisions = {}
        entries = {}
        for side, revision in [('head', head), ('base', base)]:
            entry = git('ls-tree', revision, '--', path)
            if entry:
                require(entry.startswith((b'100644 blob ', b'100755 blob ')), 'context must be a regular file')
                if shared:
                    require(re.fullmatch(rb'100(?:644|755) blob [a-f0-9]{40}\t' + re.escape(path.encode()) + rb'\n',
                                         entry) is not None, 'context must identify one exact regular path')
                    entries[side] = entry
                revisions[side] = git('show', revision + ':' + path).decode()
        require(bool(revisions), 'context file is absent from both revisions')
        if shared and entries.get('base') == entries.get('head'):
            require(revisions['base'] == revisions['head'], 'same context blob returned different text')
            revisions = {'base': revisions['base'], 'shared_blob': True}
        elif (len(entries) == 2 and entries['base'][:6] == entries['head'][:6]
              and revisions['base'] != revisions['head']):
            edge = _edge_edit(revisions['base'], revisions['head'])
            if len(contract.canonical(edge)) < len(contract.canonical(revisions)):
                revisions = edge
        packet['context'][path] = revisions
    return packet


def inherited(comments, current, sender_id):
    candidates = [comment for comment in comments if isinstance(comment.get('body'), str)
                  and comment['body'].startswith(contract.MARKER)
                  and (comment.get('user') or {}).get('id') == sender_id
                  and (comment.get('user') or {}).get('type') == 'User']
    if not candidates:
        return [], []
    latest = max(candidates, key=lambda comment: comment['id'])
    anchor = contract.parse(latest['body'].removeprefix(contract.MARKER))['tuple']
    require(all(anchor[k] == current[k] for k in ('repository_id', 'pr', 'pr_node_id')), 'prior PR binding differs')
    prior, blockers = contract.choose_record(comments, anchor, datetime.now(timezone.utc), sender_id,
                                            passing=False, historical=True)
    return blockers, prior['p3']


def capture(api, root, repo, name, number, routes, context, *, _shared=None):
    status_log(root, stage='preflight_started')
    check = 'verify GitHub access and the PR'
    try:
        options = {}
        if _shared is not None:
            # The CLI cannot supply an independently qualified attempt verifier.
            route_sha, attest = _shared
            require(name == 'KleinPerkins/dev' and len(routes) == 1, 'shared context requires one qualified Dev route')
            route = dict(routes[0])
            require(route.get('repository_id') == creation.REPOSITORY_ID and route.get('kind') == 'codex'
                    and route.get('timeout') == 360 and route.get('credential_store') == 'file'
                    and contract.digest(contract.canonical(route)) == route_sha and callable(attest),
                    'shared context route or verifier is not qualified')
            routes = [route]
            options['shared'] = True
        creation.owner(api.call('GET', '/user'))
        pr, base = target(api, name, number)
        creation.owner(pr['user'])
        check = 'prepare the exact change and requested context'
        packet = freeze(repo, name, pr, base, context, **options)
        instructions = contract.RUBRIC
        if options:
            require(set(packet['context']) == set(context), 'incomplete review context')
            expand_context(packet['context'])
            instructions += SHARED_CONTEXT
        current = packet['tuple']
        check = 'load prior review records'
        prefix = '/repos/' + name
        comments = page_comments(api, prefix, number)
        packet['prior_blockers'], packet['prior_p3'] = inherited(comments, current, creation.OWNER_ID)
        check = 'verify that the configured routes are allowed for this repository'
        for route in routes:
            require(route['repository_id'] == current['repository_id'], 'route not authorized for this repository')
        shared_input = envelope(packet, instructions, contract.REPORT_SCHEMA) if options else None
    except (ValueError, TypeError, KeyError, OSError, legacy.CaptureError, subprocess.SubprocessError):
        status_log(root, stage='preflight_rejected', reason=f'Dev could not {check}. No reviewer was started.')
        raise
    for route in routes:
        attempt = uuid.uuid4().hex
        progress = lambda stage: status_log(root, attempt=attempt, route=route['name'], stage=stage)
        started = contract.utc()
        progress('dispatch')
        try:
            if shared_input is None:
                report, raw = invoke(route, packet, instructions, progress)
            else:
                report, raw = _invoke(route, packet, instructions, progress, contract.REPORT_SCHEMA, shared_input)
            contract.validate_report(report)
            require({row['id'] for row in report['resolutions']}
                    <= {row['id'] for row in packet['prior_blockers'] + packet['prior_p3']}, 'unknown resolution')
            if shared_input is not None:
                require(attest(attempt, route_sha, contract.digest(shared_input), contract.digest(raw)) is True,
                        'shared context interpretation is unverified')
        except (ValueError, OSError, KeyError, TypeError, legacy.CaptureError, subprocess.SubprocessError):
            progress('failed_to_return_a_usable_report')
            if route is not routes[-1]:
                progress('trying_fallback')
            continue
        progress('validated')
        record = {'schema': contract.SCHEMA, 'id': attempt, 'tuple': current, 'route': route['name'],
                  'started_at': started, 'completed_at': contract.utc(), 'report': report,
                  'p3': contract.pending_p3(packet['prior_p3'], report),
                  'rubric_sha256': contract.digest(contract.RUBRIC.encode()), 'capture_sha256': contract.digest(raw)}
        body = contract.MARKER + contract.canonical(record).decode()
        require(len(body.encode()) <= contract.MAX_RECORD, 'review record exceeds publication limit')
        # Recheck both frozen bytes and remote identity before publishing any review.
        fresh, fresh_base = target(api, name, number)
        require(freeze(repo, name, fresh, fresh_base, context, **options) == {k: v for k, v in packet.items()
                if k not in ('prior_blockers', 'prior_p3')} and page_comments(api, prefix, number) == comments,
                'PR, context, or prior findings changed during review')
        posted = api.call('POST', prefix + f'/issues/{number}/comments', {'body': body})
        require(posted.get('body') == body and posted['user']['id'] == creation.OWNER_ID,
                'review publication is unconfirmed')
        progress('published')
        remaining = {row['id'] for row in packet['prior_blockers']}
        if report['coverage'] == 'complete':
            remaining.difference_update(row['id'] for row in report['resolutions']
                                        if any(prior['id'] == row['id'] and prior['reviewed_head'] != current['head_sha']
                                               for prior in packet['prior_blockers']))
        return 'fail' if remaining else contract.verdict(report)
    status_log(root, stage='all_review_routes_unavailable')
    return 'unavailable'


def ready(api, repo, name, number):
    creation.owner(api.call('GET', '/user'))
    pr, base = target(api, name, number)
    creation.owner(pr['user'])
    require(pr['draft'] is True, 'PR is already ready')
    current = freeze(repo, name, pr, base, [])['tuple']
    prefix = '/repos/' + name
    contract.choose_record(page_comments(api, prefix, number), current,
                           datetime.now(timezone.utc), creation.OWNER_ID)
    latest, live_base = target(api, name, number)
    require(latest['head']['sha'] == current['head_sha'] and live_base == base
            and latest['node_id'] == current['pr_node_id'] and latest['draft'] is True,
            'PR changed before requesting readiness')
    response = api.call('POST', '/graphql', {
        'query': 'mutation($id:ID!){markPullRequestReadyForReview(input:{pullRequestId:$id})'
                 '{pullRequest{id isDraft headRefOid baseRefOid}}}',
        'variables': {'id': current['pr_node_id']}})
    value = response['data']['markPullRequestReadyForReview']['pullRequest']
    require(value == {'id': current['pr_node_id'], 'isDraft': False, 'headRefOid': current['head_sha'],
                     'baseRefOid': base}, 'readiness changed concurrently or is unconfirmed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('request', 'status', 'ready'))
    parser.add_argument('--state', type=Path)
    parser.add_argument('--config', type=Path)
    parser.add_argument('--repo', type=Path, default=Path.cwd())
    parser.add_argument('--repository', choices=creation.NAME_PHASES, default='KleinPerkins/dev')
    parser.add_argument('--pr', type=int)
    parser.add_argument('--context', action='append', default=[])
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.action == 'ready':
            require(args.pr and args.pr > 0, 'ready requires a PR number')
            ready(creation.Github(), args.repo, args.repository, args.pr)
            print('PR marked ready for review.')
            return 0
        require(args.state is not None, 'request and status require a private state directory')
        root = private_state(args.state)
        if args.action == 'status':
            path = root / 'progress.jsonl'
            print(path.read_text() if path.exists() else 'No review attempt recorded.')
            return 0
        require(args.config and args.pr and args.pr > 0, 'request requires review configuration and PR number')
        with (root / 'lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = capture(creation.Github(), root, args.repo, args.repository, args.pr,
                             config(args.config), args.context)
        print(result)
        return 0 if result == 'pass' else 1
    except (ValueError, TypeError, KeyError, OSError, legacy.CaptureError, subprocess.SubprocessError):
        print('Review stopped. Check the private progress record and verify the PR, route configuration, and access.',
              file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
