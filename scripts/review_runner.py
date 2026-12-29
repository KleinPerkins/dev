#!/usr/bin/env python3
"""Request a fresh review of a Dev PR from a configured reviewer."""
import argparse
import fcntl
import importlib.util
import os
import re
import selectors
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
MAX_INPUT = 2 * 1024 * 1024
ORDINARY_CONTEXT = ('\nIn context, a row with exactly "base" (text) and "shared_blob": true supplies that same '
                    'regular-file text and mode at BOTH revisions; it is not a deletion. All other context rows '
                    'supply only their explicit "base"/"head" sides; a missing side is absent. Do not normalize '
                    'text or infer identical modes from equal explicit text. Review all supplied evidence; '
                    'return incomplete coverage if you cannot interpret this format.\n')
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


def expand_context(context, *, allow_edge_edits=True):
    require(isinstance(context, dict), 'invalid review context')
    expanded = {}
    for path, row in context.items():
        require(isinstance(row, dict) and row, 'invalid review context row')
        if set(row) == {'base', 'shared_blob'} and row['shared_blob'] is True:
            sides = {'base': row['base'], 'head': row['base']}
        elif allow_edge_edits and set(row) == {'base', 'head_edge_edit'}:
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
    return parse_config(path.read_bytes())


def parse_config(raw):
    value = contract.parse(raw)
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


def run_child(argv, *, cwd, input_data, timeout, env, on_start, on_chunk=None):
    # Bound stdout and stderr together. Only stdout reaches the report parser.
    with tempfile.TemporaryFile() as source, selectors.DefaultSelector() as selector:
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
            require(child.wait(timeout=max(0.1, deadline - time.monotonic())) == 0, 'review process failed')
            return bytes(stdout)
        finally:
            try:
                legacy.stop(child)
            finally:
                child.stdout.close()
                child.stderr.close()


def envelope(packet, instructions, schema):
    return contract.canonical({'instructions': instructions, 'packet': packet, 'response_schema': schema})


def ordinary_logical_frame(packet):
    context = expand_context(packet['context'], allow_edge_edits=False)
    return envelope(dict(packet, context=context), contract.RUBRIC, contract.REPORT_SCHEMA)


def invoke(route, packet, instructions, progress, *, schema=contract.REPORT_SCHEMA):
    return _invoke(route, packet, instructions, progress, schema, envelope(packet, instructions, schema))


def _invoke(route, packet, instructions, progress, schema, data, *, max_input=legacy.MAX_INPUT):
    require(len(data) <= max_input, 'review packet exceeds limit')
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
        with tempfile.TemporaryDirectory(prefix='dev-hosted-review-') as scratch:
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
            raw = run_child(argv, cwd=scratch, input_data=contract.canonical(packet),
                             timeout=route['timeout'], env=env, on_chunk=observe,
                             on_start=lambda: progress('process_started'))
            require(final.is_file() and final.stat().st_size <= legacy.MAX_OUTPUT,
                    'hosted review has no final report')
            _, result = legacy.captured_report(raw, final.read_text(), lambda value: value)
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
    return _freeze(repo, name, pr, base, context, shared=shared)[0]


def _freeze(repo, name, pr, base, context, *, shared=False):
    git = lambda *args: legacy.git(repo, *args)
    head = pr['head']['sha']
    require(name in creation.NAME_PHASES and all(contract.matching(sha, '[0-9a-f]{40}') for sha in (base, head)),
            'invalid review repository or revision')
    if shared:
        top = Path(os.fsdecode(git('rev-parse', '--show-toplevel').removesuffix(b'\n')))
        require(Path(repo).resolve() == top.resolve(), 'shared context requires the repository top level')
    raw_policy = git('show', base + ':.github/review-enrollments.json')
    policy = contract.parse(raw_policy.decode('utf-8-sig'))
    require(policy.get('repository_id') == creation.REPOSITORY_ID and name in policy['repository_names']
            and policy.get('portable_review') == 'v2', 'portable review policy is not active on the base')
    ordinary = policy.get('enabled') is True and not any(key.startswith('portable_review_') for key in policy)
    if shared:
        require(name == 'KleinPerkins/dev' and ordinary, 'shared context requires ordinary Dev v2')
    dedup = shared or (name == 'KleinPerkins/dev' and ordinary)
    if dedup and not shared:
        # A nested cwd can hide tracked gitlinks or narrow the diff despite root-relative context.
        repo = Path(os.fsdecode(git('rev-parse', '--show-toplevel').removesuffix(b'\n')))
    max_input = MAX_INPUT if ordinary and not shared else legacy.MAX_INPUT
    remote = git('remote', 'get-url', 'origin').decode().strip()
    require(remote in (f'git@github.com:{name}.git', f'https://github.com/{name}.git', f'https://github.com/{name}'),
            'repository remote mismatch')
    require(git('rev-parse', 'HEAD').decode().strip() == head, 'current HEAD mismatch')
    require(not any(row.startswith(b'160000 ') for row in git('ls-files', '--stage', '-z').split(b'\0')),
            'submodule review unsupported')
    require(not git('status', '--porcelain', '--untracked-files=all', '--ignore-submodules=all'), 'dirty repository')
    merge = git('merge-base', base, head).decode().strip()
    diff = git('diff', '--no-ext-diff', '--no-textconv', '--no-color', '--binary', base + '...' + head, '--')
    # Preserve both incumbent checks whenever the enlarged ordinary envelope does not apply.
    if max_input == legacy.MAX_INPUT:
        require(len(diff)+len(raw_policy) <= legacy.MAX_INPUT, 'empty or oversized review input')
    require(diff and re.search(rb'^(?:GIT binary patch|Binary files .+ differ)$', diff, re.MULTILINE) is None,
            'empty or binary review input')
    core = {'repository': name, 'repository_id': creation.REPOSITORY_ID, 'head_sha': head, 'base_sha': base,
            'merge_base_sha': merge, 'diff_sha256': contract.digest(diff), 'policy_sha256': contract.digest(raw_policy)}
    packet = {'tuple': contract.validate_tuple(dict(core, pr=pr['number'], pr_node_id=pr['node_id'])),
              'untrusted_candidate_diff': diff.decode(), 'trusted_policy': git('show', base + ':_ops/POLICY.md').decode(),
              'context': {}}
    for path in context:
        require(contract.matching(path, '[A-Za-z0-9_./-]+') and not path.startswith(('/', '-'))
                and all(part not in ('.', '..', '') for part in path.split('/')), 'invalid context path')
        revisions = {}
        entries = {}
        for side, revision in [('head', head), ('base', base)]:
            entry = git('ls-tree', revision, '--', path)
            if entry:
                require(entry.startswith((b'100644 blob ', b'100755 blob ')), 'context must be a regular file')
                if dedup:
                    require(re.fullmatch(rb'100(?:644|755) blob [a-f0-9]{40}\t' + re.escape(path.encode()) + rb'\n',
                                         entry) is not None, 'context must identify one exact regular path')
                    entries[side] = entry
                revisions[side] = git('show', revision + ':' + path).decode()
        require(bool(revisions), 'context file is absent from both revisions')
        if len(entries) == 2 and entries['base'] == entries['head']:
            require(revisions['base'] == revisions['head'], 'same context blob returned different text')
            revisions = {'base': revisions['base'], 'shared_blob': True}
        elif (shared and len(entries) == 2 and entries['base'][:6] == entries['head'][:6]
              and revisions['base'] != revisions['head']):
            edge = _edge_edit(revisions['base'], revisions['head'])
            if len(contract.canonical(edge)) < len(contract.canonical(revisions)):
                revisions = edge
        packet['context'][path] = revisions
    return packet, max_input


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
        packet, max_input = _freeze(repo, name, pr, base, context, **options)
        instructions = contract.RUBRIC
        if options:
            require(set(packet['context']) == set(context), 'incomplete review context')
            expand_context(packet['context'])
            instructions += SHARED_CONTEXT
        elif context and any('shared_blob' in row for row in packet['context'].values()):
            instructions += ORDINARY_CONTEXT
        current = packet['tuple']
        check = 'load prior review records'
        prefix = '/repos/' + name
        comments = page_comments(api, prefix, number)
        packet['prior_blockers'], packet['prior_p3'] = inherited(comments, current, creation.OWNER_ID)
        check = 'verify that the configured routes are allowed for this repository'
        for route in routes:
            require(route['repository_id'] == current['repository_id'], 'route not authorized for this repository')
        check = f'keep the complete review packet within {max_input:,} bytes'
        data = envelope(packet, instructions, contract.REPORT_SCHEMA)
        require(len(data) <= max_input, 'review packet exceeds limit')
    except (ValueError, TypeError, KeyError, OSError, legacy.CaptureError, subprocess.SubprocessError):
        status_log(root, stage='preflight_rejected', reason=f'Dev could not {check}. No reviewer was started.')
        raise
    for route in routes:
        attempt = uuid.uuid4().hex
        progress = lambda stage: status_log(root, attempt=attempt, route=route['name'], stage=stage)
        started = contract.utc()
        progress('dispatch')
        try:
            report, raw = _invoke(route, packet, instructions, progress, contract.REPORT_SCHEMA, data,
                                  max_input=max_input)
            contract.validate_report(report)
            require({row['id'] for row in report['resolutions']}
                    <= {row['id'] for row in packet['prior_blockers'] + packet['prior_p3']}, 'unknown resolution')
            if options:
                require(attest(attempt, route_sha, contract.digest(data), contract.digest(raw)) is True,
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
        require(_freeze(repo, name, fresh, fresh_base, context, **options) ==
                ({k: v for k, v in packet.items() if k not in ('prior_blockers', 'prior_p3')}, max_input)
                and page_comments(api, prefix, number) == comments,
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


def local_configuration(action, config_path, repository, cli=None, profile=None):
    if config_path is not None and action != 'install-config':
        if action == 'request':
            return config(config_path)
        try:
            routes = config(config_path)
            require(all(route['repository_id'] == creation.REPOSITORY_ID for route in routes),
                    'route is outside Dev')
        except (OSError, ValueError, RecursionError) as exc:
            raise contract.Invalid('explicit reviewer descriptor is invalid, inaccessible or outside Dev') from exc
        print('Explicit reviewer descriptor is valid. Runtime and account are not verified.')
        return None

    installation = load('review_installation')
    require(repository == 'KleinPerkins/dev' and config_path is None,
            'standard reviewer installation is for KleinPerkins/dev only; use --config for an explicit request')
    try:
        home = Path.home()
        if action == 'install-config':
            installed = installation.install(home, cli, profile, parse_config, contract)
            print('Installed the Dev reviewer descriptor.' if installed else 'Dev reviewer descriptor unchanged.')
            return None
        raw = installation.read(home)
        _, fixed = installation.template(contract)
        routes = installation.validate(raw, parse_config, fixed)
    except FileNotFoundError as exc:
        raise contract.Invalid('no standard Dev reviewer descriptor; see bootstrap.sh --reviewer install') from exc
    except installation.Invalid as exc:
        raise contract.Invalid(str(exc)) from exc
    except (OSError, RuntimeError, ValueError) as exc:
        raise contract.Invalid('cannot use the private reviewer location or the selected prerequisites') from exc
    if action == 'check-config':
        print('Dev reviewer descriptor and local prerequisites are present. Runtime and account are not verified.')
        return None
    return routes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('request', 'status', 'ready', 'check-config', 'install-config'))
    parser.add_argument('--state', type=Path)
    parser.add_argument('--config', type=Path)
    parser.add_argument('--cli', help='already qualified Codex executable for install-config')
    parser.add_argument('--profile', help='existing approved Codex profile for install-config')
    parser.add_argument('--repo', type=Path, default=Path.cwd())
    parser.add_argument('--repository', choices=creation.NAME_PHASES, default='KleinPerkins/dev')
    parser.add_argument('--pr', type=int)
    parser.add_argument('--context', action='append', default=[])
    args = parser.parse_args()
    os.umask(0o077)
    if args.action != 'install-config' and (args.cli is not None or args.profile is not None):
        parser.error('--cli and --profile are only for install-config')
    if args.action in ('check-config', 'install-config'):
        try:
            local_configuration(args.action, args.config, args.repository, args.cli, args.profile)
            return 0
        except contract.Invalid as exc:
            print(f'Review configuration stopped: {exc}.', file=sys.stderr)
            return 1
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
        require(args.pr and args.pr > 0, 'request requires a PR number')
        with (root / 'lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                routes = local_configuration(args.action, args.config, args.repository)
            except (ValueError, OSError, RecursionError):
                status_log(root, stage='preflight_rejected',
                           reason='Dev could not load the reviewer descriptor. No reviewer was started.')
                raise
            result = capture(creation.Github(), root, args.repo, args.repository, args.pr, routes, args.context)
        print(result)
        return 0 if result == 'pass' else 1
    except (ValueError, TypeError, KeyError, OSError, RecursionError, legacy.CaptureError, subprocess.SubprocessError):
        print('Review stopped. Check the private progress record and verify the PR, route configuration, and access.',
              file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
