import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
from delivery_v1 import review as shared_review
import review_runner as runner
import review_followups as followups

contract = runner.contract


def target():
    return {'repository': 'KleinPerkins/dev', 'repository_id': 1459458379, 'pr': 2, 'pr_node_id': 'PR_2',
            'head_sha': 'a' * 40, 'base_sha': 'b' * 40, 'merge_base_sha': 'c' * 40,
            'diff_sha256': 'd' * 64, 'policy_sha256': 'e' * 64}


def finding(severity):
    return {'id': 'empty-input', 'path': 'calc.py', 'line': 2, 'severity': severity,
            'title': 'Handle empty input', 'trigger': 'Call calc with an empty list',
            'observed': 'The example prints an unexpected hint',
            'expected': 'The example prints the documented message',
            'consequence': 'The example is confusing', 'acceptance': 'Run the empty-input test'}


def report(severity=None, coverage='complete', resolutions=None):
    return {'coverage': coverage, 'summary': 'Inspected the patch',
            'findings': [finding(severity)] if severity else [], 'resolutions': resolutions or []}


def record(value, current=None):
    return {'schema': contract.SCHEMA, 'id': '1' * 32, 'tuple': current or target(), 'route': 'test',
            'started_at': contract.utc(), 'completed_at': contract.utc(), 'capture_sha256': 'b' * 64,
            'rubric_sha256': contract.digest(contract.RUBRIC.encode()), 'report': value,
            'p3': contract.pending_p3([], value)}


def comment(value, identity):
    stamp = contract.utc()
    return {'id': identity, 'created_at': stamp, 'updated_at': stamp,
            'user': {'id': runner.creation.OWNER_ID, 'type': 'User'},
            'body': contract.MARKER + contract.canonical(value).decode()}


class ConformanceObservationTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        fixture = Path(scratch.name).resolve()
        self.system_scratch = fixture / 'private'
        self.system_scratch.mkdir(mode=0o700)
        external = set(fixture.parents)
        stat_path, lstat_path = Path.stat, Path.lstat

        # Model OS ancestors without depending on the host's temp-directory mode or layout.
        def fixture_stat(path, *args, **kwargs):
            if path in external:
                return SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_uid=0)
            return stat_path(path, *args, **kwargs)

        def fixture_lstat(path):
            if path.parent in external and path != fixture and path not in external:
                raise FileNotFoundError(path)
            return lstat_path(path)

        for guard in (patch.object(runner, '_darwin_user_temp', return_value=self.system_scratch),
                      patch.object(Path, 'stat', fixture_stat),
                      patch.object(Path, 'lstat', fixture_lstat),
                      patch.dict(os.environ, TMPDIR=str(self.system_scratch))):
            guard.start()
            self.addCleanup(guard.stop)
        self.route = dict(kind='codex', repository_id=1459458379, timeout=360, credential_store='file',
                          cli='/inert', profile='/inert-home')
        self.packet = {'tuple': {'repository': 'Synthetic/never-publish'}}
        self.instructions = 'Exact instructions: café\t\\\n'
        self.schema = contract.REPORT_SCHEMA
        self.frame = runner.envelope(self.packet, self.instructions, self.schema)
        pin = patch.object(runner, '_CONFORMANCE_FRAMES', {contract.digest(self.frame)})
        pin.start()
        self.addCleanup(pin.stop)
        self.report = dict(report('P2'), summary='A😀e\u0301\r\nline\t項\\p\nTail\r\n')
        self.final = ('\r\n' + json.dumps(self.report, ensure_ascii=False, indent=2) + '\r\n').encode()
        self.raw = b'\n'.join(map(contract.canonical, [
            {'type': 'thread.started', 'thread_id': 'inert-37'}, {'type': 'turn.started'},
            {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': self.final.decode()}},
            {'type': 'turn.completed'}])) + b'\n'

    def observe(self, compare, route=None, frame=None, pin=None):
        route = self.route if route is None else route
        return runner._observe_conformance(
            route, self.frame if frame is None else frame,
            contract.digest(contract.canonical(route)) if pin is None else pin, compare)

    def transport(self, argv, **options):
        self.scratch = Path(options['cwd'])
        if 'on_exit' in options:
            self.assertEqual(self.scratch.parent, self.system_scratch)
        self.assertEqual(options['input_data'], contract.canonical(self.packet))
        self.assertEqual(options['timeout'], self.route['timeout'])
        self.assertEqual(Path(argv[argv.index('--output-schema') + 1]).read_bytes(),
                         contract.canonical(self.schema))
        instructions = next(s.split('=', 1)[1] for s in argv if s.startswith('model_instructions_file='))
        self.assertEqual(Path(json.loads(instructions)).read_bytes(), self.instructions.encode())
        options['on_start']()
        options['on_chunk'](self.raw)
        Path(argv[argv.index('--output-last-message') + 1]).write_bytes(self.final)
        if 'on_exit' in options:
            options['on_exit'](37, 0)
        return self.raw

    def test_stock_has_same_result_and_no_observer_or_extra_transport_options(self):
        stages = []
        with patch.object(runner, 'run_child', side_effect=self.transport) as child:
            result = runner.invoke(self.route, self.packet, self.instructions, stages.append)
        self.assertEqual(result, (self.report, self.raw))
        self.assertEqual(stages, ['process_started', 'review_turn_started', 'report_returned'])
        self.assertNotIn('on_exit', child.call_args.kwargs)
        self.assertFalse(self.scratch.exists())
        self.assertEqual(contract.pending_p3([], result[0]), [])

    def test_observer_gets_exact_bytes_attributed_to_original_stock_child(self):
        def compare(receipt, raw, final):
            self.assertFalse(self.scratch.exists())
            self.assertEqual((raw, final), (self.raw, self.final))
            self.assertRegex(receipt.pop('attempt'), r'^[0-9a-f]{32}$')
            self.assertEqual(receipt, dict(pid=37, exit_code=0, thread='inert-37',
                route_sha256=contract.digest(contract.canonical(self.route)),
                frame_sha256=contract.digest(self.frame), stdin_sha256=contract.digest(contract.canonical(self.packet)),
                instructions_sha256=contract.digest(self.instructions.encode()),
                schema_sha256=contract.digest(contract.canonical(self.schema)),
                events_sha256=contract.digest(raw), final_sha256=contract.digest(final)))
            return True
        with patch.object(runner, 'run_child', side_effect=self.transport) as child:
            compare = Mock(side_effect=compare)
            self.assertIsNone(self.observe(compare))
        child.assert_called_once()
        compare.assert_called_once()

    def test_rejects_other_frames_routes_and_disabled_use_before_child(self):
        with patch.object(runner, 'run_child') as child:
            compare = Mock()
            for changes in (dict(frame=self.frame + b'\n'), dict(frame=b'x' * (runner.MAX_INPUT + 1)),
                            dict(frame=runner.envelope({'tuple': target()}, self.instructions, self.schema)),
                            dict(pin='0' * 64), dict(route=dict(self.route, kind='agent')),
                            dict(route=dict(self.route, repository_id=1)),
                            dict(route=dict(self.route, credential_store='keyring')),
                            dict(route=dict(self.route, timeout=359))):
                with self.subTest(fields=list(changes)), self.assertRaises(contract.Invalid):
                    self.observe(compare, **changes)
            with self.assertRaises(contract.Invalid):
                self.observe(None)
        child.assert_not_called()
        compare.assert_not_called()

    def test_missing_conflicting_and_failed_evidence_does_not_escape(self):
        for mode in ('exit', 'duplicate', 'nonzero', 'failure', 'missing', 'symlink', 'mismatch', 'oversize'):
            def broken(argv, **options):
                callback = options.pop('on_exit')
                raw = self.transport(argv, **options)
                final = Path(argv[argv.index('--output-last-message') + 1])
                if mode == 'failure':
                    raise subprocess.TimeoutExpired(argv, 1)
                if mode != 'exit':
                    callback(37, 9 if mode == 'nonzero' else 0)
                if mode == 'duplicate':
                    callback(38, 0)
                if mode in ('missing', 'symlink'):
                    final.unlink()
                    if mode == 'symlink':
                        final.symlink_to('/dev/null')
                if mode in ('mismatch', 'oversize'):
                    final.write_bytes(b'{}' if mode == 'mismatch' else b'x' * (runner.legacy.MAX_OUTPUT + 1))
                return raw
            with self.subTest(mode=mode), patch.object(runner, 'run_child', side_effect=broken) as child:
                compare = Mock()
                with self.assertRaises((contract.Invalid, runner.legacy.CaptureError, OSError,
                                        subprocess.TimeoutExpired)):
                    self.observe(compare)
                child.assert_called_once()
                compare.assert_not_called()
                self.assertFalse(self.scratch.exists())

    def test_inconclusive_comparison_has_no_retry(self):
        with patch.object(runner, 'run_child', side_effect=self.transport) as child:
            with self.assertRaisesRegex(contract.Invalid, 'inconclusive'):
                self.observe(lambda *_: False)
        child.assert_called_once()
        self.assertFalse(self.scratch.exists())

    def assert_scratch_refused(self, path, error, message=None):
        with patch.dict(os.environ, TMPDIR=str(path)), patch.object(runner, 'run_child') as child, \
                patch.object(runner.tempfile, 'TemporaryDirectory') as create:
            compare = Mock()
            with (self.assertRaises(error) if message is None else self.assertRaisesRegex(error, message)):
                self.observe(compare)
            create.assert_not_called()
            child.assert_not_called()
            compare.assert_not_called()

    def test_observation_refuses_worktree_bare_and_separate_git_storage(self):
        worktree, bare, separate, admin = (self.system_scratch / name for name in
                                           ('worktree', 'bare', 'separate', 'admin'))
        for args in ((worktree,), ('--bare', bare), ('--separate-git-dir', admin, separate)):
            subprocess.run(['git', 'init', '-q', *args], check=True, capture_output=True, timeout=10)
        self.assertFalse((bare / '.git').exists())
        self.assertFalse((admin / '.git').exists())
        for storage in (worktree, bare, separate, admin):
            path = storage / 'scratch'
            path.mkdir(mode=0o700)
            with self.subTest(storage=storage.name):
                self.assert_scratch_refused(path, contract.Invalid, 'outside Git storage')
                self.assertEqual(list(path.iterdir()), [])

    def test_observation_refuses_unknown_or_nonprivate_temp_scope(self):
        self.assert_scratch_refused(self.system_scratch.parent, contract.Invalid, 'within private Darwin')
        self.assert_scratch_refused('relative', contract.Invalid, 'invalid conformance scratch')
        self.assert_scratch_refused(self.system_scratch / 'missing', FileNotFoundError)
        private = self.system_scratch / 'private'
        private.mkdir(mode=0o700)
        alias = self.system_scratch / 'alias'
        alias.symlink_to(private, target_is_directory=True)
        self.assert_scratch_refused(alias, contract.Invalid, 'within private Darwin')
        private.chmod(0o755)
        self.assert_scratch_refused(private, contract.Invalid, 'not private')
        child = private / 'child'
        child.mkdir(mode=0o700)
        private.chmod(0o775)
        self.assert_scratch_refused(child, contract.Invalid, 'untrusted conformance scratch ancestor')


class ReviewContractTests(unittest.TestCase):
    def test_signed_release_admits_current_report_and_refuses_unsigned(self):
        current = target()
        value = record(report(), current)
        value['rubric_sha256'] = shared_review.digest(shared_review.RUBRIC.encode())
        with tempfile.TemporaryDirectory() as directory:
            key = Path(directory) / 'testkey'
            subprocess.run([shared_review.SSH_KEYGEN, '-q', '-t', 'ed25519', '-N', '', '-f', str(key)],
                           check=True, timeout=15)
            public = ' '.join(key.with_suffix('.pub').read_text().split()[:2])
            policy = {'repository_id': current['repository_id'], 'portable_review': 'v2',
                      'portable_review_signers': {'test': public}}
            row = comment(shared_review.sign_record(value, 'test', key, 1), 1)
            with patch.object(shared_review, 'verify_review_ref_guard') as guard, \
                    patch.object(shared_review, 'signed_records', return_value=[row]):
                read = Mock()
                accepted = shared_review.admit_signed_review(read, policy, current, datetime.now(timezone.utc))
                self.assertEqual(accepted, value)
                guard.assert_called_once_with(read, policy)
                row['body'] = shared_review.MARKER + shared_review.canonical(value).decode()
                with self.assertRaisesRegex(shared_review.Invalid, 'signature'):
                    shared_review.admit_signed_review(read, policy, current, datetime.now(timezone.utc))

    def test_shared_calibration(self):
        for scenario, data, expected in [
            ('clean', report(), 'pass'), ('style only', report(), 'pass'),
            ('minor', report('P3'), 'pass'), ('material', report('P2'), 'fail'),
            ('critical', report('P0'), 'fail'), ('high', report('P1'), 'fail'),
            ('missing context', report(coverage='incomplete'), 'incomplete')]:
            with self.subTest(scenario=scenario):
                self.assertEqual(contract.verdict(contract.validate_report(data)), expected)

    def test_p3_queue_survives_and_can_be_resolved_without_blocking(self):
        first = record(report('P3'))
        second = record(report(), dict(target(), head_sha='9' * 40))
        second['p3'] = first['p3']
        now = datetime.now(timezone.utc)
        chosen, _ = contract.choose_record([comment(first, 1), comment(second, 2)],
                                           second['tuple'], now, runner.creation.OWNER_ID)
        self.assertEqual(chosen['p3'], first['p3'])
        second['report']['resolutions'] = [{'id': 'empty-input', 'evidence': 'The example now matches the guide.'}]
        second['p3'] = []
        chosen, _ = contract.choose_record([comment(first, 1), comment(second, 2)],
                                           second['tuple'], now, runner.creation.OWNER_ID)
        self.assertEqual(chosen['p3'], [])

    def test_finding_must_stand_alone(self):
        data = report('P3')
        data['findings'][0]['acceptance'] = ''
        with self.assertRaises(contract.Invalid):
            contract.validate_report(data)

    def test_blockers_survive_switching_reviewers_and_revisions(self):
        first = record(report('P2'))
        current = dict(target(), head_sha='f' * 40)
        clear = record(report(), current)
        now = datetime.now(timezone.utc)
        with self.assertRaisesRegex(contract.Invalid, 'earlier blocking'):
            contract.choose_record([comment(first, 1), comment(clear, 2)], current, now,
                                   runner.creation.OWNER_ID)
        clear['report']['resolutions'] = [{'id': 'empty-input', 'evidence': 'The new branch handles empty input.'}]
        chosen, blockers = contract.choose_record([comment(first, 1), comment(clear, 2)], current,
                                                   datetime.now(timezone.utc), runner.creation.OWNER_ID)
        self.assertEqual(chosen, clear)
        self.assertEqual(blockers, [])

    def test_rejects_stale_and_untrusted_records(self):
        entry = comment(record(report('P3')), 5)
        with self.assertRaises(contract.Invalid):
            contract.choose_record([entry], dict(target(), base_sha='9' * 40),
                                   datetime.now(timezone.utc), runner.creation.OWNER_ID)
        entry['user']['id'] = 0
        with self.assertRaises(contract.Invalid):
            contract.choose_record([entry], target(), datetime.now(timezone.utc), runner.creation.OWNER_ID)


class ReviewRunnerTests(unittest.TestCase):
    def test_shared_context_exact_closed_rows(self):
        rows = {'equal': {'base': '漢\n\r\n"\\', 'shared_blob': True}, 'empty': {'base': '', 'shared_blob': True},
                'base-only': {'base': ''}, 'head-only': {'head': ''}, 'distinct': {'base': 'a', 'head': 'b'}}
        expected = dict(rows, equal={'base': '漢\n\r\n"\\', 'head': '漢\n\r\n"\\'}, empty={'base': '', 'head': ''})
        self.assertEqual(contract.canonical(runner.expand_context(contract.parse(contract.canonical(rows)))),
                         contract.canonical(expected))
        for row in ({}, {'shared_blob': True}, {'base': None, 'shared_blob': True},
                    {'base': '', 'shared_blob': False}, {'base': '', 'shared_blob': 1},
                    {'base': '', 'head': '', 'shared_blob': True}, {'base': '', 'unknown': True},
                    {'head': '\ud800'}, {'base': '', 'extra': ''}):
            with self.subTest(row=row), self.assertRaises(ValueError):
                runner.expand_context({'file': row})
        with self.assertRaisesRegex(contract.Invalid, 'duplicate JSON field'):
            contract.parse(b'{"file":{"base":"","base":"second","shared_blob":true}}')

    def test_edge_edit_counts_unicode_code_points_and_rejects_invalid_rows(self):
        for base, edit, head in (
                ('e\u0301😃\r\nx\\', [5, '"漢\n', 1], 'e\u0301😃\r\n"漢\n\\'),
                ('ABC', [3, '!', 0], 'ABC!'),
                ('ABC!', [3, '', 0], 'ABC'),
                ('ABC', [0, '!', 3], '!ABC'),
                ('!ABC', [0, '', 3], 'ABC'),
                ('aaa', [2, '', 0], 'aa')):
            row = {'base': base, 'head_edge_edit': edit}
            self.assertEqual(runner.expand_context(contract.parse(contract.canonical({'file': row}))),
                             {'file': {'base': base, 'head': head}})
        for base, edit in (('abc', [2, '', 2]), ('abc', [-1, '', 0]), ('abc', [0, '', -1]),
                           ('abc', [4, '', 0]), ('abc', [0, '', 10**50]), ('abc', [True, '', 0]),
                           ('abc', [0, '', False]), ('abc', [1.0, '', 0]), ('abc', [0, 1, 0]),
                           ('abc', [0, '\ud800', 0]), ('\ud800abc', [0, '', 0]),
                           (None, [0, '', 0]), ('abc', [0, '']), ('abc', [0, '', 0, 0]),
                           ('abc', {'p': 0, 'middle': '', 's': 0})):
            with self.subTest(base=base, edit=edit), self.assertRaises(ValueError):
                runner.expand_context({'file': {'base': base, 'head_edge_edit': edit}})
        for extra in ({'head': 'y'}, {'shared_blob': True}, {'unknown': ''}):
            with self.subTest(extra=extra), self.assertRaises(contract.Invalid):
                runner.expand_context({'file': dict(extra, base='x', head_edge_edit=[0, 'y', 0])})

    def test_preflight_records_where_review_stopped_without_logging_inputs(self):
        api = Mock()
        user = {'id': runner.creation.OWNER_ID, 'type': 'User'}
        api.call.return_value = user
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(runner, 'target', return_value=({'user': user}, 'b' * 40)), \
                 patch.object(runner, 'freeze', side_effect=contract.Invalid('private fixture detail')), \
                 patch.object(runner, 'invoke') as invoke:
                with self.assertRaises(contract.Invalid):
                    runner.capture(api, root, root, 'KleinPerkins/dev', 2, [], [])
            invoke.assert_not_called()
            log = (root / 'progress.jsonl').read_text()
            events = [json.loads(line) for line in log.splitlines()]
            self.assertEqual([event['stage'] for event in events], ['preflight_started', 'preflight_rejected'])
            self.assertEqual(events[-1]['reason'],
                             'Dev could not prepare the exact change and requested context. No reviewer was started.')
            self.assertNotIn('private fixture detail', log)

    def test_command_dispatch_observes_process_and_returns_direct_report(self):
        route = {'kind': 'agent', 'argv': [sys.executable, '-c',
                 'import json,sys; assert "packet" in json.load(sys.stdin); print('
                 + repr(json.dumps(report('P3'))) + ')'], 'timeout': 5}
        stages = []
        result, _ = runner.invoke(route, {}, contract.RUBRIC, stages.append)
        self.assertEqual(result, report('P3'))
        self.assertEqual(stages, ['process_started', 'report_returned'])

    def test_local_adapter_uses_loopback_and_requires_completed_output(self):
        route = {'kind': 'local', 'port': 5123, 'model': 'fixture', 'timeout': 5}
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = contract.canonical({'choices': [
            {'finish_reason': 'stop', 'message': {'content': json.dumps(report())}}]})
        opener = Mock()
        opener.open.return_value = response
        stages = []
        with patch.object(runner.urllib.request, 'build_opener', return_value=opener):
            self.assertEqual(runner.invoke(route, {}, contract.RUBRIC, stages.append)[0], report())
        self.assertEqual(opener.open.call_args.args[0].full_url, 'http://127.0.0.1:5123/v1/chat/completions')
        self.assertEqual(stages, ['local_request_started', 'service_acknowledged', 'report_returned'])
        sent = json.loads(opener.open.call_args.args[0].data)
        self.assertEqual(sent['response_format']['json_schema']['schema'], contract.REPORT_SCHEMA)

    def test_fallback_runs_on_transport_failure_only(self):
        current = target()
        owner = {'id': runner.creation.OWNER_ID, 'type': 'User'}
        api = Mock()
        api.call.side_effect = lambda method, path, payload=None: (
            {'body': payload['body'], 'user': owner} if method == 'POST' else owner)
        routes = [{'name': 'first', 'repository_id': current['repository_id']},
                  {'name': 'second', 'repository_id': current['repository_id']}]
        for attempts, expected, count in [
            ([OSError(), (report('P3'), b'fixture')], 'pass', 2),
            ([(report('P2'), b'fixture')], 'fail', 1),
            ([OSError(), OSError()], 'unavailable', 2)]:
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as tmp,                     patch.object(runner, 'target', return_value=({'user': owner}, current['base_sha'])),                     patch.object(runner, 'freeze', return_value={'tuple': current}.copy()) as freeze,                     patch.object(runner, 'page_comments', return_value=[]),                     patch.object(runner, 'invoke', side_effect=attempts) as invoke:
                freeze.side_effect = lambda *args: {'tuple': current}
                self.assertEqual(runner.capture(api, Path(tmp), None, current['repository'], 2, routes, []),
                                 expected)
                self.assertEqual(invoke.call_count, count)


class SharedContextCaptureTests(unittest.TestCase):
    paths = ('same', 'equal-elsewhere', 'empty', 'changed', 'edge', 'mode', 'edge-mode', 'removed', 'added')
    ordinary_enrollment = dict(repository_id=1459458379, repository_names=['KleinPerkins/dev'],
                               enabled=True, portable_review='v2')
    edge_prefix = 'e\u0301😃\r\n' * 10
    edge_suffix = '漢\n"\\' * 12

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.git('init', '-q')
        self.git('remote', 'add', 'origin', 'https://github.com/KleinPerkins/dev.git')
        self.sink = self.root / 'fixture-sink'
        self.sink.write_text('#!'+sys.executable+' -I\n'+'''import hashlib,json,os,pathlib,stat,sys
args=sys.argv
assert stat.S_ISREG(os.fstat(0).st_mode) and sys.stdin.seekable() and args[-1]=='-'
canon=lambda v:json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
sha=lambda v:hashlib.sha256(v).hexdigest()
raw=sys.stdin.buffer.read()
packet=json.loads(raw)
i=next(x.split('=',1)[1] for x in args if x.startswith('model_instructions_file='))
instructions=pathlib.Path(json.loads(i)).read_text()
schema=json.loads(pathlib.Path(args[args.index('--output-schema')+1]).read_bytes())
if 'shared-blob/v1' in instructions:
    assert all(term in instructions for term in ('not a deletion', 'head_edge_edit',
                                                 'Unicode code points', 'no suffix'))
encoded=sha(canon(dict(packet=packet,instructions=instructions,response_schema=schema)))
for path,row in list(packet['context'].items()):
    if 'shared_blob' in row:
        assert set(row)=={'base','shared_blob'} and row['shared_blob'] is True
        packet['context'][path]=dict(base=row['base'],head=row['base'])
    elif 'head_edge_edit' in row:
        assert set(row)=={'base','head_edge_edit'}
        base=row['base']
        p,middle,s=row['head_edge_edit']
        assert type(p) is type(s) is int and 0<=p and 0<=s and p+s<=len(base)
        suffix=''.join(base[i] for i in range(len(base)-s,len(base)))
        packet['context'][path]=dict(base=base,head=base[:p]+middle+suffix)
    else:
        assert row and set(row)<={'base','head'}
body=pathlib.Path(__file__).with_name('report.json').read_text()
pathlib.Path(args[args.index('--output-last-message')+1]).write_text(body)
for event in (dict(type='thread.started',thread_id='fixture'),dict(type='turn.started'),
              dict(type='item.completed',item=dict(type='agent_message',text=body)),
              dict(type='turn.completed',proof=[len(raw),encoded,sha(canon(packet))])):
    print(json.dumps(event))
''')
        self.sink.chmod(0o700)
        self.route = dict(name='fixture', kind='codex', repository_id=runner.creation.REPOSITORY_ID,
                          timeout=360, cli=str(self.sink), profile=str(self.root/'unused'), credential_store='file')
        self.pin = contract.digest(contract.canonical(self.route))
        self.owner = {'id': runner.creation.OWNER_ID, 'type': 'User'}

    def git(self, *args, data=None):
        env = dict(PATH='/usr/bin:/bin', LANG='C', LC_ALL='C', GIT_CONFIG_NOSYSTEM='1',
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT='0')
        return subprocess.run(['/usr/bin/git', '-C', str(self.repo), '-c', 'core.hooksPath=/dev/null', *args],
                              input=data, env=env, check=True, capture_output=True, timeout=10).stdout

    def obj(self, kind, data):
        return self.git('hash-object', '-w', '-t', kind, '--stdin', data=data).decode().strip()

    def tree(self, files):
        rows = []
        for name, value in sorted(files.items()):
            if isinstance(value, dict):
                mode, kind, ref = '040000', 'tree', self.tree(value)
            else:
                mode, data = value if isinstance(value, tuple) else ('100644', value)
                kind, ref = 'blob', self.obj('blob', data)
            rows.append(f'{mode} {kind} {ref}\t{name}\n')
        return self.git('mktree', data=''.join(rows).encode()).decode().strip()

    def commit_object(self, files, parent=''):
        parent_row = f'parent {parent}\n' if parent else ''
        identity = 'Fixture <fixture@example.invalid> 1 +0000\n'
        return self.obj('commit', (f'tree {self.tree(files)}\n{parent_row}author {identity}'
                                   f'committer {identity}\nFixture only\n').encode())

    def source(self, value, policy='fixture policy', *, enrollment=None):
        raw_enrollment = contract.canonical(self.ordinary_enrollment if enrollment is None else enrollment)
        stable = {'.github': {'review-enrollments.json': raw_enrollment}, '_ops': {'POLICY.md': policy.encode()},
                  'same': value.encode(), 'equal-elsewhere': value.encode(), 'empty': b''}
        before = self.edge_prefix + 'before\r\n' + self.edge_suffix
        after = self.edge_prefix + 'new\n!\n' + self.edge_suffix
        tie = 'p' * 17
        base = self.commit_object(dict(stable, changed=(tie + 'x').encode(), edge=before.encode(),
                                       mode=b'equal\n', removed=b'', **{'edge-mode': before.encode()}))
        head = self.commit_object(dict(stable, changed=(tie + 'y').encode(), edge=after.encode(),
                                       mode=('100755', b'equal\n'), added=b'',
                                       **{'edge-mode': ('100755', after.encode())}), base)
        self.git('checkout', '-q', '--detach', head)
        pr = dict(number=2, node_id='PR_fixture', state='open', draft=True, merged=False, user=self.owner,
                  head=dict(sha=head,repo=dict(id=self.route['repository_id'])),
                  base=dict(sha=base,ref='main',repo=dict(id=self.route['repository_id'])))
        if enrollment is not None:
            return pr
        explicit = runner.freeze(self.repo, 'KleinPerkins/dev', pr, base, self.paths)
        self.assertIn('old mode 100644\nnew mode 100755', explicit['untrusted_candidate_diff'])
        self.assertEqual(explicit['context'], {
            'same': {'base': value, 'head': value}, 'equal-elsewhere': {'base': value, 'head': value},
            'empty': {'base': '', 'head': ''}, 'changed': {'base': tie + 'x', 'head': tie + 'y'},
            'mode': {'base': 'equal\n', 'head': 'equal\n'}, 'removed': {'base': ''}, 'added': {'head': ''},
            'edge': {'base': before, 'head': after}, 'edge-mode': {'base': before, 'head': after}})
        previous = report('P2')
        previous['findings'].append(dict(finding('P3'), id='prior-p3'))
        prior = record(previous, dict(explicit['tuple'],head_sha=base))
        explicit.update(prior_blockers=[dict(previous['findings'][0], reviewed_head=base)], prior_p3=prior['p3'])
        compact = dict(explicit, context=dict(explicit['context']))
        for path in ('same', 'equal-elsewhere', 'empty'):
            compact['context'][path] = dict(base=explicit['context'][path]['base'], shared_blob=True)
        compact['context']['edge'] = dict(base=before, head_edge_edit=[50, 'new\n!', 49])
        return pr, explicit, compact, comment(prior, 101)

    def frame(self, packet):
        return contract.canonical(dict(packet=packet, instructions=contract.RUBRIC+runner.SHARED_CONTEXT,
                                       response_schema=contract.REPORT_SCHEMA))

    def capture_case(self, source, result, *, refusal=None, expected='pass', attestation='exact', drift=False,
                     routes=None, paths=None, repo=None, preflight_only=False, ordinary=False):
        pr, explicit, compact, prior = source
        pr = dict(pr)
        history = [dict(body='unrelated', id=i, user={'id': 1, 'type': 'User'}) for i in range(1,101)]
        if prior is not None:
            history.append(dict(prior))
        reads, posts, proofs, checked = [], [], [], []
        namespace = '/repos/KleinPerkins/dev'

        def api_call(method, path, value=None):
            if method == 'POST':
                self.assertEqual(path, namespace+'/issues/2/comments')
                row = comment(contract.parse(value['body'].removeprefix(contract.MARKER)), 102)
                posts.append(row)
                history.append(row)
                return row
            if path == '/user':
                return self.owner
            if path == namespace:
                return dict(id=self.route['repository_id'], full_name='KleinPerkins/dev', private=False,
                            default_branch='main')
            if path.endswith('/pulls/2'):
                return pr
            if path.endswith('/ref/heads/main'):
                return {'object': {'sha':pr['base']['sha']}}
            page = int(path.rsplit('=',1)[1])
            reads.append(page)
            return [dict(row) for row in history[(page-1)*100:page*100]]

        api = Mock()
        api.call.side_effect = api_call
        (self.root/'report.json').write_bytes(contract.canonical(result))
        run_child = runner.run_child
        wire_packet = explicit if ordinary else compact
        instructions = contract.RUBRIC if ordinary else contract.RUBRIC+runner.SHARED_CONTEXT

        def observe(argv, **kwargs):
            self.assertEqual(argv[0], str(self.sink))
            self.assertEqual(kwargs['input_data'], contract.canonical(wire_packet))
            raw = run_child(argv, **kwargs)
            local = contract.parse(raw.splitlines()[-1])['proof']
            frame = runner.envelope(wire_packet, instructions, contract.REPORT_SCHEMA)
            self.assertEqual(local, [len(kwargs['input_data']), contract.digest(frame),
                                     contract.digest(contract.canonical(explicit))])
            proofs.append((local[1], contract.digest(raw)))
            if drift == 'history':
                history[-1]['updated_at'] = 'changed'
            if drift == 'tuple':
                pr['node_id'] = 'PR_drift'
            return raw

        def attest(attempt, route, frame, raw):
            checked.append(attempt)
            self.assertRegex(attempt, r'^[0-9a-f]{32}$')
            self.assertEqual((route,frame,raw), (self.pin,*proofs[-1]))
            observed = [attempt, self.pin, *proofs[-1]]
            if attestation != 'exact':
                observed[attestation] = 'unattributed'
            return observed == [attempt, route, frame, raw]

        real_freeze = runner.freeze

        def refreeze(*args, **kw):
            packet = real_freeze(*args, **kw)
            if drift == 'context' and proofs:
                packet['context']['edge']['head_edge_edit'][1] += 'drift'
            return packet

        with tempfile.TemporaryDirectory(dir=self.root) as state, \
                patch.object(runner, 'freeze', side_effect=refreeze), \
                patch.object(runner, 'run_child', side_effect=observe) as child:
            args = (api, Path(state), repo or self.repo, 'KleinPerkins/dev', 2,
                    routes or [self.route], paths or self.paths)
            options = {} if ordinary else {'_shared': (self.pin, attest)}
            if refusal:
                with self.assertRaisesRegex(contract.Invalid, refusal):
                    runner.capture(*args, **options)
            else:
                self.assertEqual(runner.capture(*args, **options), expected)
            events = [contract.parse(line) for line in (Path(state)/'progress.jsonl').read_bytes().splitlines()]
            self.assertNotIn('trying_fallback', [row['stage'] for row in events])
            if preflight_only:
                self.assertEqual([row['stage'] for row in events], ['preflight_started', 'preflight_rejected'])
                self.assertTrue(all('attempt' not in row for row in events))
                child.assert_not_called()
                self.assertEqual((reads, posts, proofs, checked), ([], [], [], []))
        if posts:
            self.assertEqual(reads, [1,2,1,2])
            if not ordinary:
                self.assertEqual(contract.parse(posts[0]['body'].removeprefix(contract.MARKER))['id'], checked[0])
        return api, history, posts, proofs, checked

    def test_shared_context_requires_repository_top_level(self):
        source = self.source('same blob')
        pr = source[0]
        compact = runner.freeze(self.repo, 'KleinPerkins/dev', pr, pr['base']['sha'], self.paths, shared=True)
        self.assertEqual(compact['context']['mode'], {'base': 'equal\n', 'head': 'equal\n'})
        self.assertEqual(runner.expand_context(compact['context']), source[1]['context'])
        nested = self.repo / '_ops'
        with patch.object(runner.legacy, 'git', wraps=runner.legacy.git) as git:
            self.capture_case(source, report(), repo=nested, preflight_only=True,
                              refusal='shared context requires the repository top level')
        git.assert_called_once_with(nested, 'rev-parse', '--show-toplevel')

    def test_staged_enrollment_refuses_before_dispatch(self):
        pr = self.source('same blob', enrollment=dict(self.ordinary_enrollment, portable_review='staged'))
        self.capture_case((pr, None, None, None), report(), preflight_only=True,
                          refusal='portable review policy is not active on the base')

    def test_signed_enrollment_refuses_before_dispatch(self):
        for signing in ({'required': True}, None):
            with self.subTest(signing=signing):
                pr = self.source('same blob', enrollment=dict(self.ordinary_enrollment,
                                                              portable_review_signing=signing))
                self.capture_case((pr, None, None, None), report(), preflight_only=True,
                                  refusal='shared context requires ordinary Dev v2')

    def test_default_capture_sends_both_changed_sides_explicitly(self):
        clear = report(resolutions=[dict(id='empty-input', evidence='The changed fixture extends coverage.')])
        with patch.object(runner, '_edge_edit', side_effect=AssertionError('ordinary capture encoded an edge')):
            _, _, posts, proofs, checked = self.capture_case(self.source('same blob'), clear, ordinary=True)
        self.assertEqual((len(posts), len(proofs), len(checked)), (1, 1, 0))

    def test_real_git_transport_and_inclusive_boundary(self):
        overhead = len(self.frame(self.source('tail')[2]))
        clear = report(resolutions=[dict(id='empty-input', evidence='The changed fixture extends coverage.')])
        for token in ('A', '漢😃\r\n"\\'):
            width = 2*(len(contract.canonical(token))-2)
            for delta in (-1,0,1):
                size = runner.MAX_INPUT+delta
                with self.subTest(token=token,size=size):
                    count, fill = divmod(size-overhead,width)
                    src = self.source(token*count+'tail','fixture policy'+'x'*fill)
                    self.assertEqual(len(self.frame(src[2])),size)
                    api, history, posts, proofs, checked = self.capture_case(
                        src,clear,expected='unavailable' if delta>0 else 'pass')
                    self.assertEqual((len(posts),len(proofs),len(checked)), (0,0,0) if delta>0 else (1,1,1))
                    if posts:
                        selected, _ = contract.choose_record(history,src[1]['tuple'],datetime.now(timezone.utc),
                                                             self.owner['id'])
                        self.assertEqual(selected['p3'][0]['id'],'prior-p3')
                    else:
                        with self.assertRaises(contract.Invalid):
                            runner.ready(api,self.repo,'KleinPerkins/dev',2)
                        self.assertEqual(posts,[])

    def test_incomplete_adverse_survives_but_never_admits(self):
        src = self.source('same blob')
        incomplete = report('P2',coverage='incomplete',
                            resolutions=[dict(id='empty-input',evidence='Uncredited claim.'),
                                         dict(id='prior-p3',evidence='Uncredited claim.')])
        incomplete['findings'][0]['id'] = 'current-blocker'
        incomplete['findings'].append(dict(finding('P3'),id='current-p3'))
        api, history, posts, proofs, checked = self.capture_case(src,incomplete,expected='fail')
        self.assertEqual((len(posts),len(proofs),len(checked)),(1,1,1))
        blockers, p3 = runner.inherited(history,src[1]['tuple'],self.owner['id'])
        self.assertEqual({f['id'] for f in blockers},{'empty-input','current-blocker'})
        self.assertEqual({f['id'] for f in p3},{'prior-p3','current-p3'})
        with self.assertRaisesRegex(contract.Invalid, 'blockers or incomplete coverage'):
            runner.ready(api,self.repo,'KleinPerkins/dev',2)
        self.assertEqual(len(posts),1)

    def test_unverified_invalid_or_drift_never_publishes(self):
        src = self.source('same blob')
        for kw, result, outcomes in (
                *((dict(attestation=field,expected='unavailable'),report(),(0,1,1)) for field in range(4)),
                (dict(expected='unavailable'),dict(report(),coverage='unknown'),(0,1,0)),
                (dict(drift='history',refusal='prior findings changed'),report(),(0,1,1)),
                (dict(drift='tuple',refusal='PR, context, or prior findings changed'),report(),(0,1,1)),
                (dict(drift='context',refusal='PR, context, or prior findings changed'),report(),(0,1,1)),
                (dict(routes=[dict(self.route,cli='/unused')],refusal='route or verifier is not qualified'),
                 report(),(0,0,0)),
                (dict(routes=[self.route,self.route],refusal='one qualified Dev route'),report(),(0,0,0)),
                (dict(paths=self.paths+('_ops',),refusal='context must be a regular file'),report(),(0,0,0)),
                (dict(paths=self.paths+('absent',),refusal='absent from both'),report(),(0,0,0))):
            with self.subTest(case=kw):
                _,_,posts,proofs,checked = self.capture_case(src,result,**kw)
                self.assertEqual((len(posts),len(proofs),len(checked)),outcomes)


class P3IssuesTests(unittest.TestCase):
    def test_main_push_selects_a_squashed_pr_even_when_it_is_not_the_tip(self):
        before, merged, revision = 'c' * 40, 'd' * 40, 'e' * 40
        event = {'ref': 'refs/heads/main', 'deleted': False, 'before': before, 'after': revision}
        matching = {'number': 2, 'merged_at': 'now', 'merge_commit_sha': merged,
                    'base': {'ref': 'main'}}
        api = Mock()
        api.pages.side_effect = [
            [{'sha': merged}, {'sha': revision}],
            [matching, matching, dict(matching, number=3, merged_at=None),
             dict(matching, number=4, base={'ref': 'other'})],
            [dict(matching, number=5)],
        ]
        self.assertEqual(followups.pushed_merge_numbers(api, event, revision), [2])
        prefix = '/repos/' + followups.app.REPOSITORY
        self.assertEqual(api.pages.call_args_list[0].args, (prefix + f'/compare/{before}...{revision}',))
        self.assertEqual(api.pages.call_args_list[0].kwargs, {'key': 'commits'})
        self.assertEqual([call.args[0] for call in api.pages.call_args_list[1:]],
                         [prefix + f'/commits/{merged}/pulls', prefix + f'/commits/{revision}/pulls'])

    def test_push_rejects_unbound_refs_and_revisions(self):
        revision = 'e' * 40
        event = {'ref': 'refs/heads/main', 'deleted': False, 'before': 'd' * 40, 'after': revision}
        api = Mock()
        for invalid in (dict(event, ref='refs/heads/other'), dict(event, deleted=True),
                        dict(event, after='f' * 40), dict(event, before='0' * 40)):
            with self.subTest(event=invalid), self.assertRaises(followups.contract.Invalid):
                followups.pushed_merge_numbers(api, invalid, revision)
        api.pages.assert_not_called()

    def test_app_approved_followup_uses_the_rubric_at_approval(self):
        app = followups.app
        approved = record(report('P3'), dict(target(), repository=app.REPOSITORY))
        approved['rubric_sha256'] = contract.digest(b'previous rubric')
        entry = comment(approved, 1)
        approved_at = contract.utc()
        merge_sha = 'f' * 40
        pull = {'number': 2, 'node_id': 'PR_2', 'head': {'sha': 'a' * 40},
                'merged': True, 'merged_at': approved_at, 'merged_by': {'id': app.BOT_ID},
                'merge_commit_sha': merge_sha}
        approval = {'id': 2, 'state': 'APPROVED', 'user': {'id': app.BOT_ID},
                    'commit_id': 'a' * 40, 'submitted_at': approved_at,
                    'body': contract.APPROVAL + contract.digest(contract.canonical(approved))}
        api = Mock()
        api.request.return_value = {'sha': merge_sha, 'parents': [{'sha': 'b' * 40}]}
        api.pages.side_effect = [[approval], [entry]]
        self.assertEqual(followups.approved_record(api, '/repos/' + app.REPOSITORY, pull), approved)

    def test_issue_is_actionable_and_retries_deduplicate_closed_issues(self):
        api = Mock()
        api.request.side_effect = [{'number': 2}, {'number': 42}, {'number': 2}]
        approved = record(report('P3'))
        with patch.object(followups, 'approved_record', return_value=approved),                 patch.object(followups, 'permalink', return_value='https://example.invalid/blob/a/calc.py#L2'):
            api.pages.return_value = []
            self.assertEqual(followups.file_issues(api, 2), 1)
            body = api.request.call_args.args[2]['body']
            self.assertIn('Run the empty-input test', body)
            self.assertIn('When it happens', body)
            self.assertIn('calc.py#L2', body)
            api.pages.return_value = [{'body': body, 'state': 'closed'}]
            self.assertEqual(followups.file_issues(api, 2), 0)


if __name__ == '__main__':
    unittest.main()
