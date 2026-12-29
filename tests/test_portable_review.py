import codecs
import json
import os
import pwd
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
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
                 patch.object(runner, '_freeze', side_effect=contract.Invalid('private fixture detail')), \
                 patch.object(runner, '_invoke') as invoke:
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

    def test_unscoped_invoke_retains_incumbent_capacity(self):
        packet = {'fixture': 'x' * 1_048_576}
        with patch.object(runner, 'run_child', return_value=b'{}') as child, self.assertRaisesRegex(
                contract.Invalid, 'review packet exceeds limit'):
            runner.invoke({'kind': 'agent', 'argv': ['/unreachable'], 'timeout': 5}, packet,
                          contract.RUBRIC, lambda stage: None)
        child.assert_not_called()

    def frozen_ordinary_fixture(self, current, **values):
        def freeze(*args, on_ordinary=None):
            if on_ordinary is not None:
                on_ordinary()
            return dict(tuple=current, **values), runner.MAX_INPUT
        return freeze

    def assert_unavailable(self, root, route, failure_code, stages, **measurements):
        current = target()
        owner = {'id': runner.creation.OWNER_ID, 'type': 'User'}
        api = Mock()
        api.call.return_value = owner
        route = dict(route, name='inert', repository_id=current['repository_id'])
        state = root / 'state'
        state.mkdir(mode=0o700)
        freeze = (self.frozen_ordinary_fixture(current, fixture='private-input') if failure_code is not None
                  else lambda *args, **kwargs: ({'tuple': current}, runner.legacy.MAX_INPUT))
        with patch.object(runner, 'target', return_value=({'user': owner}, current['base_sha'])), \
             patch.object(runner, '_freeze', side_effect=freeze), \
             patch.object(runner, 'page_comments', return_value=[]):
            self.assertEqual(runner.capture(api, state, root, current['repository'], 2, [route], []),
                             'unavailable')
        api.call.assert_called_once_with('GET', '/user')
        log = (state / 'progress.jsonl').read_text()
        events = [json.loads(line) for line in log.splitlines()]
        self.assertEqual([row['stage'] for row in events],
                         ['preflight_started', 'dispatch', *stages,
                          'failed_to_return_a_usable_report', 'all_review_routes_unavailable'])
        failure = events[-2]
        keys = {'at', 'attempt', 'route', 'stage'}
        if failure_code is not None:
            keys |= {'failure_code', 'elapsed_ms', 'envelope_bytes', 'last_stage',
                     'turn_observed', 'usable_result', 'publication_attempted', 'publication_confirmed'}
            self.assertEqual(failure['last_stage'], (stages or ['dispatch'])[-1])
            self.assertIs(failure['turn_observed'], 'review_turn_started' in stages)
            self.assertIs(failure['usable_result'], False)
            self.assertIs(failure['publication_attempted'], False)
            self.assertIs(failure['publication_confirmed'], False)
            self.assertGreater(failure['envelope_bytes'], 0)
            self.assertGreaterEqual(failure['elapsed_ms'], 0)
            self.assertEqual({key: failure[key] for key in measurements}, measurements)
        self.assertEqual(set(failure) - {'exit_status', 'input_bytes', 'output_bytes', 'final_report_bytes'}, keys)
        if failure_code is None:
            self.assertEqual(set(failure), keys)
        self.assertEqual(failure.get('failure_code'), failure_code)
        self.assertEqual((failure['attempt'], failure['route']), (events[1]['attempt'], 'inert'))
        self.assertTrue(all('failure_code' not in row for row in events[:-2] + events[-1:]))
        self.assertNotIn('private-', log)
        self.assertNotIn(str(root), log)
        return log

    def inert_codex(self, root, source):
        cli = root / 'private-child'
        if source is not None:
            cli.write_text('#!' + sys.executable + ' -I\n' + source)
            cli.chmod(0o700)
        return {'kind': 'codex', 'cli': str(cli), 'profile': str(root / 'private-profile'),
                'credential_store': 'file', 'timeout': 1}

    def test_unavailable_distinguishes_known_child_failures(self):
        cases = (
            (None, 'child_start_failed', [], {}),
            ("import sys; sys.stderr.write('private-stderr'); sys.exit(7)", 'child_nonzero',
             ['process_started'], {'exit_status': 7, 'output_bytes': len('private-stderr')}),
            ("import os; os.write(2, b'private-stderr' + b'x' * (2 * 1024 * 1024))",
             'output_limit', ['process_started'], {}),
            ('import time; time.sleep(30)', 'deadline', ['process_started'], {'output_bytes': 0}),
            ('import os,time; os.close(1); os.close(2); time.sleep(30)', 'deadline', ['process_started'], {}),
        )
        for source, code, stages, measurements in cases:
            with self.subTest(code=code, source=source), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                log = self.assert_unavailable(root, self.inert_codex(root, source), code, stages, **measurements)
                status = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS / 'review_runner.py'), 'status',
                                         '--state', str(root / 'state')], capture_output=True, text=True,
                                        check=True, timeout=10)
                self.assertEqual((status.stdout, status.stderr), (log + '\n', ''))

    def test_unavailable_distinguishes_missing_capture_and_report_rejection(self):
        setup = ("import json,pathlib,sys\n"
                 "final=pathlib.Path(sys.argv[sys.argv.index('--output-last-message')+1])\n")
        payload = json.dumps({'private-report': 'invalid schema'})
        events = [{'type': 'thread.started', 'thread_id': 'private-thread'}, {'type': 'turn.started'},
                  {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': payload}},
                  {'type': 'turn.completed'}]
        stream = '\n'.join(json.dumps(row) for row in events)
        uncompleted = '\n'.join(json.dumps(row) for row in events[:-1])
        del events[2]['item']['text']
        missing_text = '\n'.join(json.dumps(row) for row in events)
        cases = (
            ('pass', 'final_report_missing', ['process_started']),
            (setup + "with final.open('wb') as handle: handle.truncate(2 * 1024 * 1024 + 1)",
             'output_limit', ['process_started']),
            (setup + f'final.write_text({payload!r}); print("private-invalid-stream")',
             'invalid_event_stream', ['process_started']),
            (setup + f'final.write_text({payload!r}); print({missing_text!r})',
             'invalid_event_stream', ['process_started', 'review_turn_started']),
            (setup + f'final.write_text({payload!r}); print({uncompleted!r})',
             'output_incomplete', ['process_started', 'review_turn_started']),
            (setup + f'final.write_text({payload!r}); print({stream!r})',
             'report_rejected', ['process_started', 'review_turn_started', 'report_returned']),
        )
        for source, code, stages in cases:
            with self.subTest(code=code), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self.assert_unavailable(root, self.inert_codex(root, source), code, stages, exit_status=0)

    def test_ordinary_preflight_reports_oversized_envelope_without_dispatch(self):
        current = target()
        owner = {'id': runner.creation.OWNER_ID, 'type': 'User'}
        api = Mock()
        api.call.return_value = owner
        size = runner.MAX_INPUT + 1
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(runner, 'target', return_value=({'user': owner}, current['base_sha'])), \
             patch.object(runner, '_freeze', side_effect=self.frozen_ordinary_fixture(current)), \
             patch.object(runner, 'page_comments', return_value=[]), \
             patch.object(runner, 'envelope', return_value=b'x' * size), \
             patch.object(runner, '_invoke') as invoke:
            root = Path(tmp)
            with self.assertRaisesRegex(contract.Invalid, 'review packet exceeds limit'):
                runner.capture(api, root, root, current['repository'], 2, [], [])
            invoke.assert_not_called()
            row = json.loads((root / 'progress.jsonl').read_bytes().splitlines()[-1])
        self.assertEqual(row['stage'], 'preflight_rejected')
        self.assertEqual(row['failure_code'], 'preparation_rejected')
        self.assertEqual(row['envelope_bytes'], size)

    def test_ordinary_publication_does_not_reroll_a_valid_completed_result(self):
        current = target()
        owner = {'id': runner.creation.OWNER_ID, 'type': 'User'}
        routes = [{'name': name, 'repository_id': current['repository_id']} for name in ('first', 'second')]
        for effect, posted, stage, code in (
            ('stale', False, 'publication_stopped', 'publication_failed'),
            ('transport', True, 'publication_stopped', 'publication_unconfirmed'),
            ('github_command', True, 'publication_stopped', 'publication_unconfirmed'),
            ('unconfirmed', True, 'publication_stopped', 'publication_unconfirmed'),
            ('confirmed', True, 'published', None),
        ):
            failures = {'transport': OSError('private-transport'),
                        'github_command': runner.creation.review.CaptureError('private-command')}

            def request(method, path, payload=None):
                if method == 'GET':
                    return owner
                if effect in failures:
                    raise failures[effect]
                return {'user': owner, 'body': payload['body'] if effect == 'confirmed' else 'private-ambiguous'}

            api = Mock()
            api.call.side_effect = request
            with self.subTest(effect=effect), tempfile.TemporaryDirectory() as tmp, \
                 patch.object(runner, 'target', return_value=({'user': owner}, current['base_sha'])), \
                 patch.object(runner, '_freeze', side_effect=self.frozen_ordinary_fixture(current)), \
                 patch.object(runner, 'page_comments', side_effect=[[], [{}] if effect == 'stale' else []]), \
                 patch.object(runner, '_invoke', return_value=(report('P2'), b'private-capture')) as invoke:
                root = Path(tmp)
                if effect == 'confirmed':
                    self.assertEqual(runner.capture(api, root, root, current['repository'], 2, routes, []), 'fail')
                else:
                    expected = type(failures[effect]) if effect in failures else contract.Invalid
                    with self.assertRaises(expected) as stopped:
                        runner.capture(api, root, root, current['repository'], 2, routes, [])
                    if effect in failures:
                        self.assertIs(stopped.exception, failures[effect])
                invoke.assert_called_once()
                log = (root / 'progress.jsonl').read_text()
                self.assertNotIn('private-', log)
                row = json.loads(log.splitlines()[-1])
                self.assertEqual(row['stage'], stage)
                self.assertEqual(row.get('failure_code'), code)
                self.assertEqual(row['last_stage'], 'validated')
                self.assertIs(row['usable_result'], True)
                self.assertIs(row['turn_observed'], False)
                self.assertIs(row['publication_attempted'], posted)
                self.assertIs(row['publication_confirmed'], stage == 'published')
                self.assertEqual([call.args[0] for call in api.call.call_args_list],
                                 ['GET', 'POST'] if posted else ['GET'])

    def test_unavailable_records_only_known_local_and_agent_failure_codes(self):
        local = {'kind': 'local', 'port': 5123, 'model': 'fixture', 'timeout': 5}
        opener = Mock()
        opener.open.side_effect = runner.urllib.error.URLError('private-response-error')
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(runner.urllib.request, 'build_opener', return_value=opener):
            self.assert_unavailable(Path(tmp), local, 'unknown', ['local_request_started'])
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b'{"private-invalid-response":true}'
        opener.open.side_effect = None
        opener.open.return_value = response
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(runner.urllib.request, 'build_opener', return_value=opener):
            self.assert_unavailable(Path(tmp), local, 'capture_rejected',
                                    ['local_request_started', 'service_acknowledged'])
        response.read.return_value = contract.canonical({'choices': [
            {'finish_reason': 'length', 'message': {'content': 'private-partial-response'}}]})
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(runner.urllib.request, 'build_opener', return_value=opener):
            self.assert_unavailable(Path(tmp), local, 'output_incomplete',
                                    ['local_request_started', 'service_acknowledged'],
                                    output_bytes=len(response.read.return_value))
            with self.assertRaisesRegex(contract.Invalid, 'local model did not complete a no-tool report'):
                runner.invoke(local, {}, contract.RUBRIC, lambda stage: None)
        agent = {'kind': 'agent', 'argv': [sys.executable, '-c', 'print("private-nonjson-result")'], 'timeout': 5}
        with tempfile.TemporaryDirectory() as tmp:
            self.assert_unavailable(Path(tmp), agent, 'capture_rejected', ['process_started'])

    def test_unavailable_leaves_incumbent_cap_journal_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assert_unavailable(root, self.inert_codex(root, 'raise SystemExit(7)'), None,
                                    ['process_started'])

    def test_unscoped_invoke_preserves_transport_exception_types(self):
        with self.subTest(boundary='spawn'), tempfile.TemporaryDirectory() as tmp:
            missing = {'kind': 'agent', 'argv': [str(Path(tmp) / 'absent')], 'timeout': 5}
            stages = []
            with self.assertRaises(FileNotFoundError):
                runner.invoke(missing, {}, contract.RUBRIC, stages.append)
            self.assertEqual(stages, [])

        agent = {'kind': 'agent', 'argv': [sys.executable, '-I', '-B', '-c', 'print("not json")'], 'timeout': 5}
        with self.subTest(boundary='agent JSON'), self.assertRaises(json.JSONDecodeError):
            runner.invoke(agent, {}, contract.RUBRIC, lambda stage: None)

        local = {'kind': 'local', 'port': 5123, 'model': 'fixture', 'timeout': 5}
        opener = Mock()
        response = opener.open.return_value
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b'{}'
        with self.subTest(boundary='local response'):
            with patch.object(runner.urllib.request, 'build_opener', return_value=opener), \
                 self.assertRaises(KeyError) as stopped:
                runner.invoke(local, {}, contract.RUBRIC, lambda stage: None)
            self.assertEqual(stopped.exception.args, ('choices',))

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
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as tmp, \
                 patch.object(runner, 'target', return_value=({'user': owner}, current['base_sha'])), \
                 patch.object(runner, '_freeze', side_effect=lambda *args, **kwargs: ({'tuple': current}, 1_048_576)), \
                 patch.object(runner, 'page_comments', return_value=[]), \
                 patch.object(runner, '_invoke', side_effect=attempts) as invoke:
                self.assertEqual(runner.capture(api, Path(tmp), None, current['repository'], 2, routes, []),
                                 expected)
                self.assertEqual(invoke.call_count, count)


class ReviewInstallationTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix='dev-review-install-fixture-')
        self.addCleanup(work.cleanup)
        self.home = Path(work.name).resolve()
        self.profile = self.home / 'existing profile'
        self.profile.mkdir(mode=0o700)
        self.auth = self.profile / 'auth.json'
        self.auth.write_bytes(b'synthetic preimage, must not be parsed or copied\n')
        self.auth.chmod(0o600)
        self.cli = self.home / 'approved executable'
        self.marker = self.home / 'executable-started'
        self.cli.write_text('#!/bin/sh\nprintf started > "$HOME/executable-started"\nexit 77\n')
        self.cli.chmod(0o700)
        self.directory = self.home / '.dev-review'
        self.descriptor = self.directory / 'routes.json'
        self.args = ('--cli', str(self.cli), '--profile', str(self.profile))
        self.initial_auth = self.snapshot(self.auth)
        self.addCleanup(self.verify_custody)

    def snapshot(self, path):
        info = path.stat()
        return path.read_bytes(), info.st_ino, info.st_mtime_ns, info.st_uid, stat.S_IMODE(info.st_mode)

    def verify_custody(self):
        self.assertEqual(self.snapshot(self.auth), self.initial_auth)
        self.assertFalse(self.marker.exists(), 'setup or diagnostics executed the selected reviewer')

    def bootstrap(self, *args, rc=0, says=None, home=None):
        env = {'HOME': str(self.home if home is None else home),
               'PATH': os.pathsep.join((str(Path(sys.executable).parent), os.defpath)),
               'CODEX_HOME': str(self.home / 'unapproved-env-profile'),
               'GH_TOKEN': 'synthetic-must-not-be-used'}
        out = subprocess.run(['/bin/bash', str(SCRIPTS.parent / 'bootstrap.sh'), '--reviewer', *args],
                             env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(out.returncode, rc, (out.stdout, out.stderr))
        if says:
            self.assertIn(says, out.stdout + out.stderr)
        self.assertNotIn(str(self.home), out.stdout + out.stderr)
        self.assertNotIn('synthetic', out.stdout + out.stderr)

    def add_acl(self, path, entry):
        subprocess.run(['/bin/chmod', '+a', entry, str(path)], env={}, check=True, timeout=10)

    def acl_metadata(self, path):
        return subprocess.run(['/bin/ls', '-blde', str(path)], env={'LC_ALL': 'C'},
                              check=True, capture_output=True, timeout=10).stdout

    def posix_acl(self, path, kind, grant, *, owner=7):
        # Linux POSIX ACL xattr v2: owner, named user, group, access mask, other.
        nobody = 65534 if os.getuid() != 65534 else 65533
        undefined = 0xffffffff
        data = struct.pack('<I', 2) + b''.join(
            struct.pack('<HHI', tag, perms, uid)
            for tag, perms, uid in [(1, owner, undefined), (2, grant, nobody), (4, 0, undefined),
                                    (16, grant, undefined), (32, 0, undefined)])
        key = 'system.posix_acl_' + kind
        os.setxattr(path, key, data)
        return os.getxattr(path, key)

    def expected(self):
        return [dict(name='bundled-chatgpt-codex', kind='codex', repository_id=1459458379,
                     timeout=360, credential_store='file', cli=str(self.cli), profile=str(self.profile))]

    def test_fresh_repeat_deleted_leaf_and_directory(self):
        self.bootstrap('check', rc=1, says='no standard Dev reviewer descriptor')
        self.assertFalse(self.directory.exists())
        self.bootstrap('install', *self.args, says='Installed')
        self.bootstrap('check', says='Runtime and account are not verified')
        self.assertEqual(runner.config(self.descriptor), self.expected())
        self.assertEqual(self.directory.stat().st_uid, os.getuid())
        self.assertEqual(stat.S_IMODE(self.directory.stat().st_mode), 0o700)
        original = self.snapshot(self.descriptor)
        self.assertEqual(original[-2:], (os.getuid(), 0o600))
        self.assertNotIn(self.initial_auth[0].strip(), original[0])
        for args in (self.args, ()):
            self.bootstrap('install', *args, says='unchanged')
            self.assertEqual(self.snapshot(self.descriptor), original)
        for remove_directory in (False, True):
            self.descriptor.unlink()
            if remove_directory:
                self.directory.rmdir()
            self.bootstrap('check', rc=1, says='no standard Dev reviewer descriptor')
            self.bootstrap('install', *self.args, says='Installed')
            self.assertEqual(self.descriptor.read_bytes(), original[0])
            self.assertEqual(set(self.directory.iterdir()), {self.descriptor})

    def test_preserves_bound_profile_and_does_not_pin_executable_bytes(self):
        self.bootstrap('install', *self.args)
        existing = self.snapshot(self.descriptor)
        other = self.home / 'other profile'
        other.mkdir()
        self.bootstrap('install', '--cli', str(self.cli), '--profile', str(other),
                       rc=1, says='different reviewer binding')
        self.cli.write_text('#!/bin/sh\nexit 42\n')
        self.bootstrap('check', says='Runtime and account are not verified')
        self.bootstrap('install', *self.args, says='unchanged')
        self.assertEqual(self.snapshot(self.descriptor), existing)
        self.assertEqual(list(other.iterdir()), [])

    def test_concurrent_placement_preserves_winning_descriptor(self):
        installation = runner.load('review_installation')
        link = os.link
        original = b'{"scope":"personal", "routes":' + contract.canonical(self.expected()) + b'}\n'

        def concurrent_selection(*args, **kwargs):
            self.descriptor.write_bytes(original)
            self.descriptor.chmod(0o600)
            return link(*args, **kwargs)

        with patch.object(installation.os, 'link', side_effect=concurrent_selection):
            with self.assertRaisesRegex(installation.Invalid, 'placement changed'):
                installation.install(self.home, str(self.cli), str(self.profile), runner.parse_config, contract)
        self.assertEqual(self.descriptor.read_bytes(), original)
        self.assertEqual(set(self.directory.iterdir()), {self.descriptor})
        self.bootstrap('install', *self.args, says='unchanged')

    def test_refuses_missing_and_invalid_prerequisites_before_writing(self):
        self.bootstrap('install', rc=1, says='no reviewer descriptor')
        self.bootstrap('install', '--cli', str(self.cli), rc=1, says='supply both')
        self.bootstrap('install', '--cli', 'codex', '--profile', str(self.profile),
                       rc=1, says='invalid ordinary Dev reviewer descriptor')
        self.bootstrap('install', '--cli', str(self.cli) + '/', '--profile', str(self.profile),
                       rc=1, says='missing or not executable')
        self.cli.chmod(0o600)
        self.bootstrap('install', *self.args, rc=1, says='missing or not executable')
        self.cli.chmod(0o700)
        self.bootstrap('install', '--cli', str(self.cli), '--profile', str(self.home / 'absent'),
                       rc=1, says='profile is missing')
        empty = self.home / 'empty'
        empty.mkdir()
        alternate = ('--cli', str(self.cli), '--profile', str(empty))
        self.bootstrap('install', *alternate, rc=1, says='has no file-store credential')
        (empty / 'auth.json').symlink_to(self.auth)
        self.bootstrap('install', *alternate, rc=1, says='nonempty owned regular file')
        self.assertFalse(self.directory.exists())

    def test_standard_home_protects_ancestor_and_alias_names(self):
        shared = self.home / 'shared'
        shared.mkdir()
        shared.chmod(0o777)
        nested = shared / 'nested'
        nested.mkdir(mode=0o700)
        alias = self.home / 'alias'
        alias.symlink_to(nested)
        for path in (nested, alias):
            self.bootstrap('install', *self.args, home=path, rc=1, says='writable non-sticky ancestor')
            self.assertFalse((nested / '.dev-review').exists())
        shared.chmod(0o1777)
        alias.unlink()
        alias.symlink_to('shared/nested')
        inside = shared / 'inner-alias'
        inside.symlink_to('../alias')
        self.bootstrap('install', *self.args, home=inside, says='Installed')
        dest = nested / '.dev-review' / 'routes.json'
        original = self.snapshot(dest)
        self.bootstrap('check', home=alias, says='Runtime and account are not verified')
        self.bootstrap('install', *self.args, home=nested, says='unchanged')
        shared.chmod(0o777)
        # A valid target cannot rescue an alias whose own name is unprotected.
        target = self.home / 'safe-target'
        target.mkdir()
        self.bootstrap('install', *self.args, home=target, says='Installed')
        external = shared / 'alias-to-safe-target'
        external.symlink_to(target)
        self.bootstrap('check', home=external, rc=1, says='writable non-sticky ancestor')
        self.bootstrap('check', home=nested, rc=1, says='writable non-sticky ancestor')
        self.assertEqual(self.snapshot(dest), original)

    def test_refuses_inherited_acl_before_creating_directory_or_staging_file(self):
        if sys.platform == 'linux':
            original = self.posix_acl(self.home, 'default', 7)
            self.bootstrap('install', *self.args, says='Installed')
            for path in (self.directory, self.descriptor):
                self.assertEqual(path.stat().st_mode & 0o077, 0)
                entries = os.getxattr(path, 'system.posix_acl_access')[4:]
                self.assertIn((16, 0, 0xffffffff), struct.iter_unpack('<HHI', entries))
            self.assertEqual(os.getxattr(self.home, 'system.posix_acl_default'), original)
            self.bootstrap('check', says='Runtime and account are not verified')
            return
        grant = 'everyone allow list,search,readattr,file_inherit,directory_inherit'
        self.add_acl(self.home, grant)
        home_acl = self.acl_metadata(self.home)
        self.bootstrap('install', *self.args, rc=1, says='inheritable ACL grant')
        self.assertFalse(self.directory.exists())
        self.assertEqual(self.acl_metadata(self.home), home_acl)
        # Keep the second fixture on a separate ancestry so the first grant cannot propagate.
        with tempfile.TemporaryDirectory(prefix='dev-review-acl-stage-') as alternate:
            other = Path(alternate).resolve()
            directory = other / '.dev-review'
            directory.mkdir(mode=0o700)
            self.add_acl(directory, 'everyone allow read,file_inherit,only_inherit')
            original = self.acl_metadata(directory)
            self.bootstrap('install', *self.args, home=other, rc=1, says='inheritable ACL grant')
            self.assertEqual(list(directory.iterdir()), [])
            self.assertEqual(self.acl_metadata(directory), original)

    def test_preserves_existing_acl_and_refuses_excess_access(self):
        self.bootstrap('install', *self.args)
        if sys.platform == 'linux':
            for path in (self.descriptor, self.directory):
                original = self.posix_acl(path, 'access', 5)
                self.bootstrap('check', rc=1, says='owner-only')
                self.bootstrap('install', *self.args, rc=1, says='owner-only')
                self.assertEqual(os.getxattr(path, 'system.posix_acl_access'), original)
            return
        # An ancestor ACL that cannot mutate a name, and a deny ACL, are not custody failures.
        self.add_acl(self.home, 'everyone allow list,search')
        self.add_acl(self.directory, 'everyone deny writesecurity')
        self.add_acl(self.auth, 'everyone allow read')
        old_credential_acl = self.acl_metadata(self.auth)
        self.bootstrap('check', says='Runtime and account are not verified')
        self.add_acl(self.descriptor, 'everyone allow read')
        prior = self.snapshot(self.descriptor)
        descriptor_acl = self.acl_metadata(self.descriptor)
        for action in ('check', 'install'):
            self.bootstrap(action, rc=1, says='ACL grant that does not protect its custody')
        self.assertEqual(self.snapshot(self.descriptor), prior)
        self.assertEqual(self.acl_metadata(self.descriptor), descriptor_acl)
        self.add_acl(self.directory, 'everyone allow search')
        directory_acl = self.acl_metadata(self.directory)
        self.bootstrap('install', *self.args, rc=1, says='ACL grant that does not protect its custody')
        self.assertEqual(self.acl_metadata(self.directory), directory_acl)
        self.assertEqual(self.acl_metadata(self.descriptor), descriptor_acl)
        self.assertEqual(self.acl_metadata(self.auth), old_credential_acl)

    def test_inherited_acl_cannot_leave_an_unreadable_descriptor(self):
        self.directory.mkdir(mode=0o700)
        if sys.platform == 'linux':
            key = 'system.posix_acl_default'
            previous = self.posix_acl(self.directory, 'default', 7, owner=2)
            read_acl = lambda: os.getxattr(self.directory, key)
        else:
            self.add_acl(self.directory, 'everyone deny read,file_inherit,only_inherit')
            read_acl = lambda: self.acl_metadata(self.directory).splitlines()[1:]
            previous = read_acl()
        self.bootstrap('install', *self.args, rc=1, says='staged reviewer descriptor')
        self.assertEqual(list(self.directory.iterdir()), [])
        self.assertEqual(read_acl(), previous)
        self.bootstrap('check', rc=1, says='no standard Dev reviewer descriptor')

    def test_restrictive_inheritance_does_not_leave_a_new_unusable_directory(self):
        if sys.platform == 'linux':
            previous = self.posix_acl(self.home, 'default', 7, owner=3)
            read_acl = lambda: os.getxattr(self.home, 'system.posix_acl_default')
        else:
            self.add_acl(self.home, 'everyone deny list,directory_inherit,only_inherit')
            read_acl = lambda: self.acl_metadata(self.home).splitlines()[1:]
            previous = read_acl()
        self.bootstrap('install', *self.args, rc=1, says='cannot use the private reviewer location')
        self.assertFalse(self.directory.exists())
        self.assertEqual(read_acl(), previous)

    def test_darwin_cleanup_denials_refuse_before_placement(self):
        if sys.platform != 'darwin':
            return
        owner = pwd.getpwuid(os.geteuid()).pw_name
        for kind, subject, rights in (
                ('file', 'everyone', 'delete,file_inherit,only_inherit'),
                ('file', 'everyone', 'read,delete,file_inherit,only_inherit'),
                ('directory', 'everyone', 'list,delete,directory_inherit,only_inherit'),
                ('file', 'everyone', 'delete_child'),
                ('file', f'user:{owner}', 'delete_child')):
            with self.subTest(kind=kind, rights=rights), tempfile.TemporaryDirectory(prefix='dev-review-cleanup-') as root:
                home = Path(root).resolve()
                directory = home / '.dev-review'
                parent = home
                if kind == 'file':
                    directory.mkdir(mode=0o700)
                    parent = directory
                self.add_acl(parent, f'{subject} deny {rights}')
                before = self.acl_metadata(parent).splitlines()[1:]
                self.bootstrap('install', *self.args, home=home, rc=1,
                               says=f'ACL may prevent removing a newly created {kind}')
                self.bootstrap('check', home=home, rc=1, says='no standard Dev reviewer descriptor')
                if kind == 'file':
                    self.assertEqual(list(directory.iterdir()), [])
                else:
                    self.assertFalse(directory.exists())
                self.assertEqual(self.acl_metadata(parent).splitlines()[1:], before)

    def test_darwin_unrelated_named_user_does_not_block_cleanup(self):
        if sys.platform != 'darwin':
            return
        self.assertNotIn(pwd.getpwnam('nobody').pw_uid, (os.getuid(), os.geteuid()))
        for rights in ('delete,file_inherit,only_inherit', 'delete_child'):
            with self.subTest(rights=rights), tempfile.TemporaryDirectory(prefix='dev-review-named-deny-') as root:
                home = Path(root).resolve()
                directory = home / '.dev-review'
                directory.mkdir(mode=0o700)
                self.add_acl(directory, f'user:nobody deny {rights}')
                acl = self.acl_metadata(directory).splitlines()[1:]
                self.bootstrap('install', *self.args, home=home, says='Installed')
                self.bootstrap('check', home=home, says='Runtime and account are not verified')
                descriptor = directory / 'routes.json'
                before = self.snapshot(descriptor)
                self.assertEqual(runner.config(descriptor), self.expected())
                self.bootstrap('install', *self.args, home=home, says='unchanged')
                self.assertEqual(self.snapshot(descriptor), before)
                self.assertEqual(list(directory.iterdir()), [descriptor])
                self.assertEqual(self.acl_metadata(directory).splitlines()[1:], acl)

    def test_darwin_unknown_acl_uuid_is_not_treated_as_a_named_user(self):
        if sys.platform == 'darwin':
            storage = runner.load('review_installation').storage
            self.assertFalse(storage.unrelated_named_user(storage.darwin_acl(), uuid.uuid4().bytes))

    def test_cleanup_acl_distinguishes_children_and_preserves_existing_selection(self):
        self.directory.mkdir(mode=0o700)
        if sys.platform == 'darwin':
            self.add_acl(self.directory, 'everyone deny delete,directory_inherit,only_inherit')
        self.bootstrap('install', *self.args, says='Installed')
        before = self.snapshot(self.descriptor)
        if sys.platform == 'darwin':
            self.add_acl(self.directory, 'everyone deny delete,file_inherit,only_inherit')
        self.bootstrap('check', says='Runtime and account are not verified')
        self.bootstrap('install', *self.args, says='unchanged')
        self.assertEqual(self.snapshot(self.descriptor), before)
        self.assertEqual(list(self.directory.iterdir()), [self.descriptor])

    def test_ancestor_acl_that_can_change_names_is_not_safe_with_private_mode(self):
        parent = self.home / 'ancestor'
        parent.mkdir(mode=0o700)
        nested = parent / 'nested'
        nested.mkdir(mode=0o700)
        if sys.platform == 'linux':
            prior = self.posix_acl(parent, 'access', 3)
            self.bootstrap('install', *self.args, home=nested, rc=1, says='writable non-sticky ancestor')
            self.assertFalse((nested / '.dev-review').exists())
            self.assertEqual(os.getxattr(parent, 'system.posix_acl_access'), prior)
            return
        self.add_acl(parent, 'everyone allow delete_child')
        prior = self.acl_metadata(parent)
        self.bootstrap('install', *self.args, home=nested, rc=1, says='ACL grant that does not protect its custody')
        self.assertFalse((nested / '.dev-review').exists())
        self.assertEqual(self.acl_metadata(parent), prior)

    def test_unverifiable_platform_reports_without_creating(self):
        installation = runner.load('review_installation')
        with patch.object(installation.storage.sys, 'platform', 'unsupported-fixture'):
            with self.assertRaisesRegex(installation.Invalid, 'cannot verify.*platform'):
                installation.install(self.home, str(self.cli), str(self.profile), runner.parse_config, contract)
        self.assertFalse(self.directory.exists())

    def test_staging_checks_acl_before_writing_and_removes_rejected_artifact(self):
        installation = runner.load('review_installation')
        open_file = os.open
        staged = []

        def new_staging_acl(path, flags, *args, **kwargs):
            fd = open_file(path, flags, *args, **kwargs)
            if isinstance(path, str) and path.startswith('.routes-') and flags & os.O_EXCL:
                staged.append(os.fstat(fd).st_size)
                if sys.platform == 'darwin':
                    self.add_acl(self.directory / path, 'everyone allow read')
                else:
                    self.posix_acl(self.directory / path, 'access', 4)
            return fd

        with patch.object(installation.os, 'open', side_effect=new_staging_acl):
            with self.assertRaisesRegex(installation.Invalid, 'ACL grant|owner-only'):
                installation.install(self.home, str(self.cli), str(self.profile), runner.parse_config, contract)
        self.assertEqual(staged, [0])
        self.assertFalse(self.directory.exists())

    def test_refuses_invalid_and_unsafe_existing_state_without_replacement(self):
        self.directory.mkdir(mode=0o700)
        for raw in (b'not JSON', b'{"scope":"personal","scope":"personal","routes":[]}',
                    contract.canonical({'scope': 'personal', 'routes': self.expected() * 2}),
                    contract.canonical({'scope': 'personal', 'routes': [dict(self.expected()[0], timeout=90)]})):
            self.descriptor.write_bytes(raw)
            self.descriptor.chmod(0o600)
            prior = self.snapshot(self.descriptor)
            self.bootstrap('check', rc=1, says='descriptor')
            self.bootstrap('install', *self.args, rc=1, says='descriptor')
            self.assertEqual(self.snapshot(self.descriptor), prior)
        raw = contract.canonical({'scope': 'personal', 'routes': self.expected()})
        self.descriptor.write_bytes(raw)
        self.descriptor.chmod(0o644)
        self.bootstrap('install', *self.args, rc=1, says='owner-only regular file')
        self.assertEqual(stat.S_IMODE(self.descriptor.stat().st_mode), 0o644)
        self.descriptor.unlink()
        other = self.home / 'unchanged'
        other.write_bytes(raw)
        other.chmod(0o600)
        before = self.snapshot(other)
        self.descriptor.symlink_to(other)
        self.bootstrap('install', *self.args, rc=1, says='cannot use the private reviewer location')
        self.assertTrue(self.descriptor.is_symlink())
        self.assertEqual(self.snapshot(other), before)
        self.descriptor.unlink()
        self.directory.chmod(0o755)
        self.bootstrap('install', *self.args, rc=1, says='directory must be owner-only')
        self.assertFalse(self.descriptor.exists())
        self.directory.rmdir()
        self.directory.symlink_to(self.profile)
        self.bootstrap('install', *self.args, rc=1, says='cannot use the private reviewer location')
        self.assertTrue(self.directory.is_symlink())
        self.assertEqual(set(self.profile.iterdir()), {self.auth})

    def test_request_discovery_and_explicit_precedence_without_github_or_provider(self):
        self.bootstrap('install', *self.args)
        explicit = self.home / 'existing selection.json'
        selected = [dict(name='previous-selection', kind='local', repository_id=1459458379,
                         timeout=18, port=40123, model='fixture-only')]
        explicit.write_bytes(contract.canonical({'scope': 'personal', 'routes': selected}))
        explicit.chmod(0o600)
        prior = self.snapshot(explicit)
        self.bootstrap('check', '--config', str(explicit), says='Explicit reviewer descriptor is valid')
        state = self.home / 'state'

        def request(*args):
            with patch.dict(os.environ, {'HOME': str(self.home)}), \
                    patch.object(sys, 'argv', ['review_runner.py', 'request', '--pr', '2',
                                               '--state', str(state), *args]):
                previous = os.umask(0o077)
                try:
                    return runner.main()
                finally:
                    os.umask(previous)

        with patch.object(runner.creation, 'Github') as github, \
                patch.object(runner, 'capture', return_value='pass') as capture:
            self.assertEqual(request(), 0)
            self.assertEqual(capture.call_args.args[5], self.expected())
            self.assertEqual(request('--config', str(explicit)), 0)
            self.assertEqual(capture.call_args.args[5], selected)
            capture.reset_mock()
            github.reset_mock()
            self.assertEqual(request('--config', str(self.home / 'missing explicit')), 1)
            self.directory.chmod(0o755)
            self.assertEqual(request(), 1)
            capture.assert_not_called()
            github.assert_not_called()
            self.assertEqual(request('--config', str(explicit)), 0)
            self.assertEqual(capture.call_args.args[5], selected)
            capture.reset_mock()
            github.reset_mock()
            self.directory.chmod(0o700)
            self.descriptor.unlink()
            self.assertEqual(request(), 1)
            capture.assert_not_called()
            github.assert_not_called()
        self.assertEqual(self.snapshot(explicit), prior)
        rows = [contract.parse(line) for line in (state / 'progress.jsonl').read_bytes().splitlines()]
        self.assertEqual([row['stage'] for row in rows], ['preflight_rejected'] * 3)
        self.assertTrue(all('No reviewer was started.' in row['reason'] for row in rows))


class SharedContextCaptureTests(unittest.TestCase):
    paths = ('same', 'equal-elsewhere', 'empty', 'changed', 'edge', 'mode', 'edge-mode', 'removed', 'added')
    ordinary_enrollment = dict(repository_id=1459458379, repository_names=['KleinPerkins/dev'],
                               enabled=True, portable_review='v2')
    signing_policy = dict(portable_review_tag_ruleset=17, portable_review_tag_writer=13,
                          portable_review_tag_ruleset_revision='2026-01-01T00:00:00Z',
                          portable_review_signers={'fixture': 'not-used'})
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

    def frame(self, packet, *, ordinary=False):
        return contract.canonical(dict(packet=packet, instructions=contract.RUBRIC + ('' if ordinary else runner.SHARED_CONTEXT),
                                       response_schema=contract.REPORT_SCHEMA))

    def request_and_status(self, pr, context, *, malformed=False):
        fixture_state = self.root / 'state'
        config = self.root / 'explicit.json'
        marker = self.root / 'unexpected-fallback'
        fallback = dict(name='fallback', kind='agent', repository_id=self.route['repository_id'],
                        timeout=5, argv=[sys.executable, '-c', f'open({str(marker)!r}, "w").close()'])
        config.write_bytes(contract.canonical(dict(scope='personal', routes=[self.route, fallback])))
        config.chmod(0o600)
        api = Mock()
        replies = {
            '/user': self.owner,
            '/repos/KleinPerkins/dev': dict(id=self.route['repository_id'], full_name='KleinPerkins/dev',
                                          private=False, default_branch='main'),
            '/repos/KleinPerkins/dev/pulls/2': pr,
            '/repos/KleinPerkins/dev/git/ref/heads/main': {'object': {'sha': pr['base']['sha']}},
            '/repos/KleinPerkins/dev/issues/2/comments?per_page=100&page=1': [],
        }

        def reply(method, path):
            self.assertEqual(method, 'GET')
            return replies[path]

        api.call.side_effect = reply
        argv = [str(SCRIPTS / 'review_runner.py'), 'request', '--repo', str(self.repo), '--pr', '2',
                '--state', str(fixture_state), '--config', str(config), '--context', context]
        with patch.object(sys, 'argv', argv), patch.object(runner.creation, 'Github', return_value=api):
            previous_umask = os.umask(0o077)
            try:
                if malformed:
                    with self.assertRaises(AttributeError) as original:
                        runner.main()
                    self.assertEqual((original.exception.name, original.exception.obj), ('strip', 7))
                else:
                    self.assertEqual(runner.main(), 1)
            finally:
                os.umask(previous_umask)
        self.assertFalse(marker.exists())
        status = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS / 'review_runner.py'), 'status',
                                 '--state', str(fixture_state)], capture_output=True, text=True, check=True, timeout=10)
        self.assertEqual(status.stderr, '')
        self.assertNotIn('private-result', status.stdout)
        self.assertNotIn(str(self.root), status.stdout)
        return [contract.parse(line) for line in status.stdout.splitlines() if line]

    def test_status_keeps_proven_ordinary_policy_after_real_context_preflight_failure(self):
        for signed in (True, False):
            with self.subTest(signed=signed):
                enrollment = dict(self.ordinary_enrollment, **(self.signing_policy if signed else {}))
                pr = self.source('fixture', enrollment=enrollment)
                rows = self.request_and_status(pr, 'not-present')
                self.assertEqual([r['stage'] for r in rows], ['preflight_started', 'preflight_rejected'])
                self.assertEqual(rows[-1].get('failure_code'), None if signed else 'preparation_rejected')
                self.assertIn('prepare the exact change', rows[-1]['reason'])
                self.assertNotIn('envelope_bytes', rows[-1])
                (self.root / 'state' / 'progress.jsonl').unlink()

    def test_status_records_numeric_codex_text_then_preserves_original_error(self):
        source = self.sink.read_text()
        malformed = source.replace('text=body', 'text=7')
        self.assertNotEqual(malformed, source)
        self.sink.write_text(malformed)
        (self.root / 'report.json').write_text('private-result')
        for signed in (True, False):
            with self.subTest(signed=signed):
                enrollment = dict(self.ordinary_enrollment, **(self.signing_policy if signed else {}))
                pr = self.source('fixture', enrollment=enrollment)
                rows = self.request_and_status(pr, 'same', malformed=True)
                stages = ['preflight_started', 'dispatch', 'process_started', 'review_turn_started']
                self.assertEqual([r['stage'] for r in rows],
                                 stages if signed else stages + ['failed_to_return_a_usable_report'])
                if not signed:
                    row = rows[-1]
                    self.assertEqual(row['failure_code'], 'invalid_event_stream')
                    self.assertEqual(row['last_stage'], 'review_turn_started')
                    self.assertEqual(row['exit_status'], 0)
                    self.assertGreater(row['output_bytes'], 0)
                    self.assertGreater(row['input_bytes'], 0)
                    self.assertGreaterEqual(row['elapsed_ms'], 0)
                    self.assertEqual(row['final_report_bytes'], len('private-result'))
                    self.assertIs(row['turn_observed'], True)
                    self.assertIs(row['usable_result'], False)
                    self.assertIs(row['publication_attempted'], False)
                    self.assertIs(row['publication_confirmed'], False)
                (self.root / 'state' / 'progress.jsonl').unlink()

    def capture_case(self, source, result, *, refusal=None, expected='pass', attestation='exact', drift=False,
                     routes=None, paths=None, repo=None, preflight_only=False, preflight_history=False,
                     ordinary=False, cap=2_097_152, refusal_type=contract.Invalid):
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

        real_freeze = runner._freeze

        def refreeze(*args, **kw):
            packet, limit = real_freeze(*args, **kw)
            if drift == 'context' and proofs:
                packet['context']['edge']['head_edge_edit'][1] += 'drift'
            return packet, limit

        with tempfile.TemporaryDirectory(dir=self.root) as state, \
                patch.object(runner, '_freeze', side_effect=refreeze), \
                patch.object(runner, 'run_child', side_effect=observe) as child:
            args = (api, Path(state), repo or self.repo, 'KleinPerkins/dev', 2,
                    routes or [self.route], self.paths if paths is None else paths)
            options = {} if ordinary else {'_shared': (self.pin, attest)}
            if refusal:
                with self.assertRaisesRegex(refusal_type, refusal):
                    runner.capture(*args, **options)
            else:
                self.assertEqual(runner.capture(*args, **options), expected)
            events = [contract.parse(line) for line in (Path(state)/'progress.jsonl').read_bytes().splitlines()]
            self.assertNotIn('trying_fallback', [row['stage'] for row in events])
            if preflight_only:
                self.assertEqual([row['stage'] for row in events], ['preflight_started', 'preflight_rejected'])
                self.assertTrue(all('attempt' not in row for row in events))
                child.assert_not_called()
                self.assertEqual((reads, posts, proofs, checked), ([1, 2] if preflight_history else [], [], [], []))
                if preflight_history:
                    self.assertIn(f'{cap:,} bytes', events[-1]['reason'])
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

    def test_signed_or_disabled_policy_retains_incumbent_envelope_limit(self):
        def source(policy, value, trusted='fixture policy'):
            pr = self.source(value, trusted, enrollment=dict(self.ordinary_enrollment, **policy))
            packet = runner.freeze(self.repo, 'KleinPerkins/dev', pr, pr['base']['sha'], self.paths)
            packet.update(prior_blockers=[], prior_p3=[])
            return pr, packet, None, None

        overhead = len(self.frame(source(self.signing_policy, 'tail')[1], ordinary=True))
        cases = [(self.signing_policy, 1_048_576), ({'enabled': False}, 1_048_577),
                 *[({key: None}, 1_048_577) for key in self.signing_policy]]
        for policy, size in cases:
            with self.subTest(policy=policy, size=size):
                count, fill = divmod(size-overhead, 4)
                src = source(policy, 'x'*count+'tail', 'fixture policy'+'x'*fill)
                self.assertEqual(len(self.frame(src[1], ordinary=True)), size)
                oversize = size > 1_048_576
                _, _, posts, proofs, _ = self.capture_case(
                    src, report(), ordinary=True, preflight_only=oversize, preflight_history=oversize,
                    refusal='review packet exceeds limit' if oversize else None, cap=1_048_576)
                self.assertEqual((len(posts), len(proofs)), (0, 0) if oversize else (1, 1))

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
                size = 1_048_576+delta
                with self.subTest(token=token,size=size):
                    count, fill = divmod(size-overhead,width)
                    src = self.source(token*count+'tail','fixture policy'+'x'*fill)
                    self.assertEqual(len(self.frame(src[2])),size)
                    api, history, posts, proofs, checked = self.capture_case(
                        src, clear, preflight_only=delta>0, preflight_history=delta>0,
                        refusal='review packet exceeds limit' if delta>0 else None, cap=1_048_576)
                    self.assertEqual((len(posts),len(proofs),len(checked)), (0,0,0) if delta>0 else (1,1,1))
                    if posts:
                        selected, _ = contract.choose_record(history,src[1]['tuple'],datetime.now(timezone.utc),
                                                             self.owner['id'])
                        self.assertEqual(selected['p3'][0]['id'],'prior-p3')
                    else:
                        with self.assertRaises(contract.Invalid):
                            runner.ready(api,self.repo,'KleinPerkins/dev',2)
                        self.assertEqual(posts,[])

    def test_ordinary_full_frame_boundary_with_history(self):
        _, sample, _, _ = self.source('tail')
        overhead = len(self.frame(sample, ordinary=True))
        clear = report(resolutions=[dict(id='empty-input', evidence='The changed fixture extends coverage.')])
        for token in ('Z', '漢😃\r\n"\\'):
            width = 4*(len(contract.canonical(token))-2)
            for size in (2_097_151, 2_097_152, 2_097_153):
                with self.subTest(token=token, size=size):
                    count, fill = divmod(size-overhead, width)
                    src = self.source(token*count+'tail','fixture policy'+'x'*fill)
                    self.assertEqual(len(self.frame(src[1], ordinary=True)), size)
                    oversize = size > 2_097_152
                    _, _, posts, proofs, checked = self.capture_case(
                        src, clear, ordinary=True, preflight_only=oversize, preflight_history=oversize,
                        refusal='review packet exceeds limit' if oversize else None)
                    self.assertEqual((len(posts), len(proofs), checked), (0, 0, []) if oversize else (1, 1, []))
                    if posts:
                        published = contract.parse(posts[0]['body'].removeprefix(contract.MARKER))
                        self.assertEqual(published['p3'][0]['id'], 'prior-p3')

    def minimal_pr(self, raw_enrollment, data):
        files = {'.github': {'review-enrollments.json': raw_enrollment}, '_ops': {'POLICY.md': b'fixture policy'}}
        base = self.commit_object(files)
        head = self.commit_object(dict(files, added=data), base)
        self.git('checkout', '-q', '--detach', head)
        identity = {'id': self.route['repository_id']}
        return dict(number=2, node_id='PR_fixture', state='open', draft=True, merged=False, user=self.owner,
                    head=dict(sha=head, repo=identity), base=dict(sha=base, ref='main', repo=identity))

    def test_enrollment_requires_utf8_and_preserves_exact_raw_hash(self):
        text = json.dumps(self.ordinary_enrollment, indent=2) + '\n'
        for encoded in (text.encode('utf-16'), text.encode('utf-32')):
            pr = self.minimal_pr(encoded, b'source\n')
            self.capture_case((pr, None, None, None), report(), ordinary=True, paths=(), preflight_only=True,
                              refusal='invalid start byte', refusal_type=UnicodeDecodeError)
        utf8 = codecs.BOM_UTF8 + text.encode('utf-8')
        pr = self.minimal_pr(utf8, b'source\n')
        frozen = runner.freeze(self.repo, 'KleinPerkins/dev', pr, pr['base']['sha'], [])
        self.assertEqual(frozen['tuple']['policy_sha256'], contract.digest(utf8))
        self.assertNotEqual(frozen['tuple']['policy_sha256'], contract.digest(contract.canonical(self.ordinary_enrollment)))
        duplicate = codecs.BOM_UTF8 + text.replace('"enabled": true', '"enabled": true, "enabled": true').encode()
        pr = self.minimal_pr(duplicate, b'source\n')
        with self.assertRaisesRegex(contract.Invalid, 'duplicate JSON field'):
            runner.freeze(self.repo, 'KleinPerkins/dev', pr, pr['base']['sha'], [])

    def test_signed_policy_retains_incumbent_raw_diff_limit(self):
        policy = contract.canonical(dict(self.ordinary_enrollment, **self.signing_policy))
        pr = self.minimal_pr(policy, (b'x'*120+b'\n')*9000)
        base = pr['base']['sha']
        self.assertGreater(len(self.git('diff', '--binary', base+'...'+pr['head']['sha'], '--')), 1_048_576)
        self.capture_case((pr, None, None, None), report(), ordinary=True, paths=(), preflight_only=True,
                          refusal='empty or oversized review input')

    def test_ordinary_does_not_use_legacy_diff_cap(self):
        pr = self.minimal_pr(contract.canonical(self.ordinary_enrollment), (b'x'*120+b'\n')*9000)
        base = pr['base']['sha']
        diff = self.git('diff', '--binary', base+'...'+pr['head']['sha'], '--')
        self.assertGreater(len(diff), 1_048_576)
        packet = runner.freeze(self.repo, 'KleinPerkins/dev', pr, base, [])
        self.assertEqual(packet['untrusted_candidate_diff'].encode(), diff)
        self.assertEqual(packet['tuple']['diff_sha256'], contract.digest(diff))
        packet.update(prior_blockers=[], prior_p3=[])
        self.assertLess(len(self.frame(packet, ordinary=True)), 2_097_152)
        _, _, posts, proofs, _ = self.capture_case(
            (pr, packet, None, None), report(), ordinary=True, paths=())
        self.assertEqual((len(posts), len(proofs)), (1, 1))

    def test_portable_freezer_preserves_source_refusals(self):
        pr, _, _, _ = self.source('unchanged')
        base = pr['base']['sha']
        freeze = lambda candidate=pr: runner.freeze(self.repo, 'KleinPerkins/dev', candidate, base, [])
        untracked = self.repo/'untracked'
        untracked.write_text('dirty')
        with self.assertRaisesRegex(contract.Invalid, 'dirty repository'):
            freeze()
        untracked.unlink()
        self.git('remote', 'set-url', 'origin', 'https://example.invalid/dev')
        with self.assertRaisesRegex(contract.Invalid, 'repository remote mismatch'):
            freeze()
        self.git('remote', 'set-url', 'origin', 'https://github.com/KleinPerkins/dev.git')
        same = dict(pr, head=dict(pr['head'], sha=base))
        with self.assertRaisesRegex(contract.Invalid, 'current HEAD mismatch'):
            freeze(same)
        self.git('checkout', '-q', '--detach', base)
        with self.assertRaisesRegex(contract.Invalid, 'empty or binary review input'):
            freeze(same)
        self.git('update-index', '--add', '--cacheinfo', '160000,'+base+',submodule')
        with self.assertRaisesRegex(contract.Invalid, 'submodule review unsupported'):
            freeze(same)
        self.git('update-index', '--force-remove', 'submodule')
        files = {'.github': {'review-enrollments.json': contract.canonical(self.ordinary_enrollment)},
                 '_ops': {'POLICY.md': b'fixture policy'}}
        for data, error, message in ((b'\0', contract.Invalid, 'empty or binary review input'),
                                     (b'\xff', UnicodeDecodeError, 'invalid start byte')):
            with self.subTest(data=data):
                head = self.commit_object(dict(files, invalid=data), base)
                self.git('checkout', '-q', '--detach', head)
                with self.assertRaisesRegex(error, message):
                    freeze(dict(pr, head=dict(pr['head'], sha=head)))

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
