import base64
import importlib.util
import json
from pathlib import Path
from copy import deepcopy
from datetime import timedelta
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from reviewer_app_fixtures import load_freshness_app


def load(name):
    script = Path(__file__).resolve().parents[1] / 'scripts' / (name + '.py')
    spec = importlib.util.spec_from_file_location(name, script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scope = load('native_review_scope')
local = load('local_review')
sys.modules['native_review_scope'] = scope
for module in ('review_evidence', 'native_review_diff', 'native_review_material'):
    sys.modules[module] = load(module)
E = sys.modules['review_evidence']
diff = sys.modules['native_review_diff']
material_codec = sys.modules['native_review_material']
publication = load('native_review_publication')
sys.modules['native_review_publication'] = publication
readback = load('native_review_readback')
signed_review = load('delivery_v1/review')


class PortablePackageTests(unittest.TestCase):
    def test_exact_inactive_package_has_no_producer_or_preferences(self):
        root = Path(__file__).resolve().parents[1]
        manifest = E.parse_json((root / '.github/native-review-manifest.json').read_bytes())
        self.assertEqual(set(manifest), {'schema', 'activation', 'files'})
        self.assertEqual(manifest['schema'], 'dev-native-review-package/v1')
        self.assertEqual(manifest['activation'], 'inactive')
        expected = [scope.INSTRUCTIONS, 'scripts/native_review_diff.py', 'scripts/native_review_material.py',
                    'scripts/native_review_publication.py', 'scripts/native_review_readback.py',
                    'scripts/native_review_scope.py', 'scripts/review_evidence.py']
        self.assertEqual([row['path'] for row in manifest['files']], expected)
        for row in manifest['files']:
            self.assertEqual(set(row), {'path', 'sha256'})
            self.assertEqual(E.digest((root / row['path']).read_bytes()), row['sha256'])
        self.assertEqual({row['path']: row['sha256'] for row in manifest['files']}[signed_review.NORMALIZER_PATH],
                         signed_review.NORMALIZER_SHA256)


class ImmutableScopeTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        self.writable('init', '-q')

    def writable(self, *args, data=None):
        return subprocess.run(['/usr/bin/git', '-C', self.repo, *args], check=True, input=data,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout

    def read(self, *args):
        return local.git(self.repo, *args)

    def obj(self, kind, data):
        return self.writable('hash-object', '-w', '-t', kind, '--stdin', data=data).strip().decode()

    def commit(self, entries, parent=None, message='Immutable fixture', modes=None, extra_parents=()):
        instructions = self.obj('blob', entries['.github/native-review.md'])
        github = self.tree({'native-review.md': ('100644', 'blob', instructions)})
        files = {p: ((modes or {}).get(p, '100644'), 'blob', self.obj('blob', raw)) for p, raw in entries.items()
                 if not p.startswith('.github/')}
        tree = self.tree(dict(files, **{'.github': ('040000', 'tree', github)}))
        parents = (parent, *extra_parents) if parent else ()
        return self.obj('commit', (f'tree {tree}\n' + ''.join(f'parent {oid}\n' for oid in parents) +
                                   'author Test Fixture <fixture@example.test> 1 +0000\n'
                                   'committer Test Fixture <fixture@example.test> 1 +0000\n\n' +
                                   message + '\n').encode())

    def tree(self, files):
        rows = ''.join(f'{mode} {kind} {oid}\t{name}\n'
                       for name, (mode, kind, oid) in files.items()).encode()
        return self.writable('mktree', data=rows).strip().decode()

    def inputs(self):
        guide = scope.INSTRUCTIONS
        parent = self.commit({guide: b'Trusted base instructions\n', 'old.py': b'value = 3\n',
                              'retired.py': b'def obsolete():\n    return 1\n'})
        base = self.commit({guide: b'Trusted base instructions\n', 'old.py': b'value = 3\n',
                            'retired.py': b'def obsolete():\n    return 1\n', 'base-only.py': b'pass\n'}, parent)
        head = self.commit({guide: b'Untrusted candidate instructions\n', 'new.py': b'value = 3\n',
                            'add.py': b'def active():\n    return 2\n'}, parent)
        return parent, base, head

    def test_full_scope_uses_merge_base_and_only_trusts_instructions_from_base(self):
        parent, base, head = self.inputs()
        (self.repo / 'new.py').write_text('not the committed source')
        plan = scope.discover(self.read, base, head)
        self.assertEqual(plan['merge_base_sha'], parent)
        self.assertEqual(plan['trusted_instructions'], 'Trusted base instructions\n')
        self.assertIn('Untrusted candidate instructions', plan['untrusted_diff'])
        self.assertNotIn('not the committed source', plan['untrusted_diff'])
        self.assertIn('retired.py', plan['source_catalog']['base'])
        self.assertNotIn('retired.py', plan['source_catalog']['head'])
        expected = [(scope.INSTRUCTIONS, 'M', None), ('add.py', 'A', None),
                    ('new.py', 'R', 'old.py'), ('retired.py', 'D', None)]
        self.assertEqual([(f['path'], f['change'], f['previous_path']) for f in plan['paths']], expected)
        rename = plan['paths'][2]
        self.assertEqual(rename['old_blob'], rename['new_blob'])
        self.assertEqual(scope.blob(self.read, rename['new_blob']), 'value = 3\n')
        self.assertEqual(plan['untrusted_diff'].encode(),
                         self.read('--no-replace-objects', 'diff', *scope.DIFF_OPTIONS,
                                   '--binary', '--find-renames', parent, head, '--'))
        self.assertEqual(plan['patches'], {
            scope.INSTRUCTIONS: '@@ -1 +1 @@\n-Trusted base instructions\n+Untrusted candidate instructions',
            'add.py': '@@ -0,0 +1,2 @@\n+def active():\n+    return 2',
            'new.py': '',
            'retired.py': '@@ -1,2 +0,0 @@\n-def obsolete():\n-    return 1',
        })

    def test_git_patch_sections_follow_raw_paths_without_parsing_display_names(self):
        data = {scope.INSTRUCTIONS: b'Guide\n', 'a b.py': b'value = 1\n', 'tré.py': b'value = 2\n'}
        base = self.commit(data)
        data.update({'a b.py': b'value = 3\n', 'tré.py': b'value = 4\n'})
        head = self.commit(data, base)
        plan = scope.discover(self.read, base, head)
        self.assertEqual(plan['patches'], {
            'a b.py': '@@ -1 +1 @@\n-value = 1\n+value = 3',
            'tré.py': '@@ -1 +1 @@\n-value = 2\n+value = 4',
        })

    def test_real_binary_change_and_ambiguous_revision_hold(self):
        _, base, _ = self.inputs()
        bad = self.commit({scope.INSTRUCTIONS: b'Guide\n', 'binary': b'\0binary'}, base)
        with self.assertRaisesRegex(scope.ScopeError, 'binary'):
            scope.discover(self.read, base, bad)
        with self.assertRaisesRegex(scope.ScopeError, 'exact distinct'):
            scope.discover(self.read, 'HEAD', bad)

    def test_unsupported_inventory_preserves_validated_history_without_settling(self):
        prior_payload, criteria = self.publication_input('P1')
        prior = self.use_readback(prior_payload, criteria)
        self.assertEqual(prior['outcome'], 'blocked')
        history = dict(history=(prior['record'],), history_tip=prior['tip'])
        guide = {scope.INSTRUCTIONS: b'Trusted instructions\n'}
        base = prior_payload['binding']['base_sha']
        cases = (
            ('binary', base, self.commit(dict(guide, payload=b'\0fixture\n'), base), 'binary'),
            ('large diff', base, self.commit(dict(guide, payload=b'x' * (scope.MAX_BLOB + 1)), base), 'oversized'),
            ('nonregular', base, self.commit(dict(guide, payload=b'timer.py'), base,
                                             modes={'payload': '120000'}), 'regular'),
            ('non-UTF8 patch', base, self.commit(dict(guide, payload=b'\xff\n'), base), 'non-UTF8'),
        )
        big_guide = {scope.INSTRUCTIONS: b'x' * (scope.MAX_BLOB + 1)}
        guide_base = self.commit(big_guide, base)
        a, b = (self.commit(guide, base, message=label) for label in ('branch A', 'branch B'))
        ambiguous_base = self.commit(guide, a, extra_parents=(b,), message='merge A with B')
        ambiguous_head = self.commit(guide, b, extra_parents=(a,), message='merge B with A')
        cases += (
            ('large trusted blob', guide_base, self.commit(dict(big_guide, payload=b'value = 1\n'), guide_base),
             'oversized source blob'),
            ('empty diff', a, self.commit(guide, a), 'empty review inventory'),
            ('ambiguous merge base', ambiguous_base, ambiguous_head, 'one merge base'),
        )
        for name, selected_base, selected_head, limitation in cases:
            with self.subTest(name=name):
                with self.assertRaisesRegex(scope.UnsupportedScope, limitation):
                    scope.discover(self.read, selected_base, selected_head)
                current = deepcopy(prior_payload)
                current['binding'].update(base_sha=selected_base, head_sha=selected_head, workflow_sha=selected_base)
                held = self.use_readback(current, criteria, **history)
                self.assertEqual((held['outcome'], held['reason'], held['record'], held['tip'], held['open_blockers']),
                                 ('incomplete', 'Git scope is unsupported', None, prior['tip'], prior['open_blockers']))
                self.assertEqual(held.get('provisional_blockers', []), [])
                invalid = self.use_readback(current, criteria, history=history['history'], history_tip=E.GENESIS)
                self.assertEqual((invalid['outcome'], invalid['record'], invalid['open_blockers']),
                                 ('invalid', None, []))

    def test_scope_boundary_rejects_malformed_reads_without_hiding_programming_errors(self):
        payload, criteria = self.publication_input()
        incomplete_binding = deepcopy(payload)
        del incomplete_binding['binding']['head_sha']
        self.assertEqual(self.use_readback(incomplete_binding, criteria)['outcome'], 'invalid')
        for operation, response in (
                ('merge-base', b'not an object id'),
                ('diff', b'truncated bytes'),
                ('ls-tree', b'unknown entry\x00'),
                ('cat-file', b'not an object size')):
            with self.subTest(operation=operation):
                def reader(*args):
                    return response if operation in args else self.read(*args)

                rejected = self.use_readback(payload, criteria, git_reader=reader)
                self.assertEqual((rejected['outcome'], rejected['reason'], rejected['record']),
                                 ('invalid', 'malformed Git scope evidence', None))

        def faulty(*args):
            raise RuntimeError('unrelated discovery implementation error')

        with self.assertRaisesRegex(RuntimeError, 'implementation error'):
            self.use_readback(payload, criteria, git_reader=faulty)

    def test_unsupported_selected_source_keeps_independently_corroborated_provisional_finding(self):
        older_payload, older_criteria = self.publication_input('P1')
        older = self.use_readback(older_payload, older_criteria)
        current, criteria = self.sticky_followup(older_payload, 'P2', test_padding=scope.MAX_BLOB)
        selected = current['scope']['source_catalog']['head']['test_timer.py']
        with self.assertRaisesRegex(scope.UnsupportedScope, 'oversized source blob'):
            scope.blob(self.read, selected)
        result = self.use_readback(current, criteria, history=(older['record'],), history_tip=older['tip'])
        self.assertEqual((result['outcome'], result['record'], result['tip'], result['open_blockers']),
                         ('incomplete', None, older['tip'], older['open_blockers']))
        self.assertEqual([row['finding']['priority'] for row in result['provisional_blockers']], ['P2'])

    def publication_input(self, priority=None, new_value=10, run=123, optional=False, moved=False, comment=11,
                          function=None, passed_source=False, repeated_space=False, pure_rename=False,
                          embedded_separator=None, line_ending='\n', head_final_lf=True,
                          base_mode='100644', head_mode='100644', same_head_new_base=False, test_padding=0,
                          first_line=False, test_path='test_timer.py', other_test_paths=()):
        first = '# The documented timeout is five seconds.'
        if embedded_separator:
            first += embedded_separator + 'unchanged fragment'
        first += '\n'
        if first_line:
            first = ''
        extra = '# A separate annotation.\n' if moved else ''
        changed_line = 2 + int(bool(moved or function)) - int(first_line)
        old = first+'limit = 4\n'
        new = (first + f'def {function}():\n    limit = {new_value}\n' if function
               else extra + first + f'limit = {new_value}\n')
        assertion = 'assert status == "passed"\n' if passed_source else 'assert configured_limit() == 5\n'
        if repeated_space:
            assertion = 'assert value == "two  spaces"\n'
        old = old.replace('\n', line_ending)
        new = new.replace('\n', line_ending)
        if not head_final_lf:
            new = new.removesuffix(line_ending)
        old_path = 'old_timer.py' if pure_rename else 'timer.py'
        data = {scope.INSTRUCTIONS: b'Trusted instructions\n', old_path: old.encode(),
                test_path: assertion.encode() + b'#' * test_padding}
        data.update({p: assertion.encode() for p in other_test_paths})
        base = self.commit(data, modes={old_path: base_mode})
        if pure_rename:
            del data[old_path]
            new = old
            new_value = 4
        head = self.commit(dict(data, **{'timer.py': new.encode()}), base,
                           message=f'Fixture attempt {123 if same_head_new_base else run}',
                           modes={'timer.py': head_mode})
        if same_head_new_base:
            base = self.commit(dict(data, **{old_path: old.encode()}), base, message='Independent base update')
        plan = scope.discover(self.read, base, head)
        policy = dict(scope_sha256='1'*64, max_age_seconds=3599 if same_head_new_base else 3600,
                      required_passes=['candidates', 'validator'],
                      allowed_pairs=[dict(model='independent-model', effort='medium')],
                      excluded_models=['writer-model'], excluded_principals=[], model_aliases={},
                      severity_maps={'factory': {p: {meaning: p} for p, meaning in publication.PRIORITY.items()}})
        binding = dict(repository='Example/product', repository_id=23, pr=4, pr_node_id='PR_fixture',
                       head_sha=head, base_sha=base, workflow_sha=base, provider='factory',
                       instructions_sha256=E.digest(plan['trusted_instructions'].encode()),
                       rubric_sha256='2'*64, policy_sha256=E.digest(E.canonical(policy)),
                       inventory_sha256=E.digest(E.canonical(['timer.py'])),
                       workflow_ref='Example/product/.github/workflows/native.yml@refs/heads/main',
                       run_id=run, run_attempt=1, attempt_id=f'review-{run}')
        begin, time, end = [f'2026-12-16T12:00:0{n}Z' for n in (1, 2, 3)]
        producer = dict(action_sha=publication.ACTION_SHA, binding=deepcopy(binding), publisher_id=123,
                        diff_sha256=plan['diff_sha256'], merge_base_sha=plan['merge_base_sha'],
                        started_at=begin, completed_at=end)
        producer['terminal'] = dict(binding=deepcopy(binding), completed_at=end, status='completed',
                                    conclusion='success')
        summary_url = 'https://github.com/Example/product/pull/4#issuecomment-10'
        pr_url = 'https://github.com/Example/product/pull/4'
        api_url = 'https://api.github.com/repos/Example/product'
        user = dict(type='Bot', id=123)
        material = [dict(kind=kind, at='head', path=filename, line=line, source_line=excerpt,
                         criterion='Review the timeout') for kind, filename, line, excerpt in (
                             ('context', 'timer.py', changed_line, f'limit = {new_value}'),
                             ('test', test_path, 1, assertion.strip()))]
        brief = ('## Goal and intent\nReview timeout forwarding.\n\n'
                 '## Linked specification / design decisions\nThe timer is configured in seconds.\n\n'
                 '## Acceptance criteria\n- Review the timeout\n\n'
                 '## Review context\nInspect configured delay and the assertion.\n\n'
                 '## Validation performed\nNo tests executed by the reviewer.\n')
        covered = dict(checks=[dict(material[0], status='inspected'),
                               dict(material[1], status='inspected-not-run')], limitations=[])
        evidence = publication.rendered(material_codec.encode_assessment(covered))
        state = dict(head=head, base=base, reviewed=[head], findings=[])
        head_line = [publication.CLEAN_VERDICT, f'No issues found in `{head[:7]}`. ' + evidence]
        comments, parents = [], []
        if priority is not None:
            url = pr_url+f'#discussion_r{comment}'
            parent_id = comment + 1
            title = 'Reconcile the declared timeout with its assertion'
            detail = dict(id='timeout', title=title, severity=priority, body='A timer uses a changed default.',
                          why='The existing expectation may no longer hold.',
                          verification='Verify the timeout contract with the timer test.', category='correctness',
                          state='open', path='timer.py', line=changed_line, side='RIGHT', startLine=None, also_at=[],
                          outside_diff=False, threadUrl=url, threadId=comment)
            if optional:
                detail['optionalSuggestion'] = True
            state['findings'] = [dict(id='timeout', sev=priority, finding=detail, state='open',
                                      thread=comment, commentId=comment, url=url)]
            mark = dict(id='timeout', title=title, sev=priority, cat='correctness', head=head)
            comments = [dict(id=comment, user=user, commit_id=head, original_commit_id=head, side='RIGHT',
                             line=changed_line, original_line=changed_line, path='timer.py',
                             pull_request_review_id=parent_id,
                             pull_request_url=api_url+'/pulls/4', html_url=url, created_at=time, updated_at=time,
                             body=f'`{priority}` **{title}**\n\nA timer uses a changed default.\n\n'
                                  f'<!-- droid-finding:v1 {E.canonical(mark).decode()} -->\n'
                                  + publication.INLINE_OWNER)]
            parents = [dict(id=parent_id, user=user, commit_id=head, state='COMMENTED', submitted_at=time,
                            html_url=pr_url+f'#pullrequestreview-{parent_id}',
                            body=f'<!-- droid-review:v1 head={head} -->\n\n**Droid found 1 issue**'
                                 f' (1 {priority}) in `{head[:7]}`. [Summary]({summary_url})')]
            head_line = ['### 🟡 Changes recommended', evidence, f'**1 open finding** · `{priority}: 1`',
                         f'- [{title}]({url})']
        content = [publication.SUMMARY, f'<!-- droid-review-state:v1 {E.canonical(state).decode()} -->',
                   *head_line, f'<!-- droid-review-completed:v1 head={head} run={run} attempt=1 -->']
        summary = dict(id=10, body='\n'.join(content), user=user, issue_url=api_url+'/issues/4',
                       html_url=summary_url, created_at=time, updated_at=end)
        diff = self.read('--no-replace-objects', 'diff', *scope.DIFF_OPTIONS,
                         '--binary', '--find-renames', plan['merge_base_sha'], head, '--').decode()
        _, marker, rest = diff.partition('\n@@ ')
        patch = (marker[1:] + rest).removesuffix('\n')
        added = (2 if moved or function else 1) if patch else 0
        removed = int(bool(patch))
        files = [dict(filename='timer.py', status='modified', additions=added, deletions=removed, changes=added+removed,
                      patch=patch, sha=plan['paths'][0]['new_blob'])]
        if pure_rename:
            files[0].update(status='renamed', previous_filename=old_path, additions=0, deletions=0, changes=0)
            del files[0]['patch']
        producer['threads'] = dict(binding=deepcopy(binding), reviews=[r['id'] for r in parents],
                                   inline=[r['id'] for r in comments], prior=[])
        kwargs = dict(binding=binding, scope=plan, producer=producer, summary=summary, reviews=parents,
                      inline=comments, files=files, material=material, brief_text=brief,
                      source=lambda at, p: scope.context(self.read, head if at == 'head' else plan['merge_base_sha'], p),
                      requested=[dict({'pass': phase}, model='independent-model', effort='medium')
                                 for phase in policy['required_passes']])
        self.configure_scope(kwargs)
        result = dict(version=1, repository=binding['repository'], pr=binding['pr'], head_sha=head,
                      base_ref='main', count=len(comments))
        producer['stock_job_id'] = run + 100
        producer['pass_completion'] = dict(binding=deepcopy(binding), action_sha=publication.ACTION_SHA,
                                           job_id=run + 100, candidates=dict(result, at=begin),
                                           validator=dict(result, at=time, skipped=0))
        self.attest_final(kwargs)
        return kwargs, dict(expected=binding, inventory=['timer.py'], policy=policy, history=(), history_tip=E.GENESIS,
                            now='2026-12-16T12:00:10Z')

    def configure_scope(self, payload):
        payload['producer']['configured_scope_sha256'] = E.digest(E.canonical(
            [payload[k] for k in ('brief_text', 'material', 'requested')]))

    def attest_final(self, payload):
        producer = payload['producer']
        views = [payload[k] for k in ('summary', 'reviews', 'inline', 'files')]
        views += [producer.get('threads'), producer.get('sticky_update')]
        producer['publication_final'] = dict(status='final', binding=deepcopy(payload['binding']),
                                             observation_sha256=E.digest(E.canonical(views)))

    def attest_attribution_case(self, payload):
        original = payload['producer']['publication_final']['observation_sha256']
        self.attest_final(payload)
        digest = payload['producer']['publication_final']['observation_sha256']
        self.assertNotEqual(digest, original)
        self.assertEqual(publication.final_publication(
            payload['producer'], payload['binding'],
            *(payload[key] for key in ('summary', 'reviews', 'inline', 'files'))), digest)

    def assert_attested_coverage_hold(self, payload, criteria, limitation):
        self.attest_final(payload)
        result = self.use_readback(payload, criteria)
        self.assertEqual(result['outcome'], 'incomplete')
        self.assertIsNotNone(result['record'], 'the intended coverage gate must hold settled evidence')
        evidence = E.parse_json(result['record'])['evidence']
        self.assertEqual(evidence['extensions']['publication']['final_observation_sha256'],
                         payload['producer']['publication_final']['observation_sha256'])
        self.assertIn(limitation, evidence['coverage']['limitations'])

    def test_explicit_clean_replay_and_staleness(self):
        payload, criteria = self.publication_input()
        raw = publication.project(**payload)
        first = E.evaluate(raw, **criteria)
        self.assertEqual(first['outcome'], 'pass')
        replay = E.evaluate(raw, **dict(criteria, history=(first['record'],), history_tip=first['tip']))
        self.assertEqual(replay['outcome'], 'duplicate')
        expired = E.evaluate(raw, **dict(criteria, now='2026-12-16T14:00:00Z'))
        self.assertEqual(expired['outcome'], 'invalid')
        payload['summary']['body'] = payload['summary']['body'].replace(publication.CLEAN_VERDICT, '### Changes')
        self.assertEqual(E.evaluate(publication.project(**payload), **criteria)['outcome'], 'incomplete')

    def test_factory_and_alternate_use_the_same_signed_admission_with_retained_blocker(self):
        key = self.repo / 'fixture-key'
        subprocess.run([signed_review.SSH_KEYGEN, '-q', '-t', 'ed25519', '-N', '', '-f', str(key)],
                       check=True, timeout=15)
        public = ' '.join(key.with_suffix('.pub').read_text().split()[:2])
        refs, annotations = [], {}
        root = Path(__file__).resolve().parents[1]
        canonical = (root / signed_review.NORMALIZER_PATH).read_bytes()
        published_sources = {}
        rule = {'id': 12, 'target': 'tag', 'enforcement': 'active',
                'updated_at': '2026-12-16T12:00:00Z',
                'conditions': {'ref_name': {'include': ['refs/tags/dev-review/*/*'], 'exclude': []}},
                'rules': [{'type': name} for name in ('creation', 'update', 'deletion')],
                'bypass_actors': [{'actor_id': 21, 'actor_type': 'Integration', 'bypass_mode': 'always'}]}

        def read(path):
            if path == '/rulesets/12':
                return rule
            if path == '/git/matching-refs/tags/dev-review/4/':
                return refs
            if path in published_sources:
                raw = published_sources[path]
                if raw is None:
                    return {}
                return {'type': 'file', 'path': signed_review.NORMALIZER_PATH, 'size': len(raw),
                        'encoding': 'base64', 'content': base64.b64encode(raw).decode()}
            return annotations[path]

        def enroll(binding, settings):
            selected = {key: binding[key] for key in ('provider', 'workflow_ref', 'instructions_sha256',
                                                       'rubric_sha256', 'policy_sha256')}
            return {'repository_id': binding['repository_id'], 'portable_review': 'v2',
                    'portable_review_signers': {'fixture': public, signed_review.NATIVE_SELECTION:
                                                dict(selected, policy=settings)},
                    'portable_review_tag_ruleset': 12, 'portable_review_tag_writer': 21,
                    'portable_review_tag_ruleset_revision': rule['updated_at']}

        def target(binding, scope, policy):
            return {key: binding[key] for key in ('repository', 'repository_id', 'pr', 'pr_node_id',
                                                   'head_sha', 'base_sha')} | {
                       'merge_base_sha': scope['merge_base_sha'], 'diff_sha256': scope['diff_sha256'],
                       'policy_sha256': E.digest(E.canonical(policy))}

        def publish(prepared, stamp):
            record, sequence = prepared
            name, oid = f'dev-review/4/{sequence}', f'{sequence:040x}'
            body = signed_review._sign_record(record, 'fixture', key, sequence)
            annotations[f'/git/tags/{oid}'] = {
                'sha': oid, 'tag': name, 'tagger': {'date': stamp},
                'message': signed_review.MARKER + signed_review.canonical(body).decode(),
                'object': {'type': 'commit', 'sha': record['tuple']['head_sha']}}
            refs.append({'ref': f'refs/tags/{name}', 'object': {'type': 'tag', 'sha': oid}})

        payload, criteria = self.publication_input('P2')
        binding = payload['binding']
        first_policy = enroll(binding, criteria['policy'])
        current = target(binding, payload['scope'], first_policy)
        now = E._time(criteria['now'])
        consume = lambda history, tip: self.use_readback(payload, criteria, history=history, history_tip=tip)
        prepared = signed_review.prepare_normalized_review(read, first_policy, current, now,
                                                           binding=binding, evaluate=consume, clock=lambda: now)
        blocked, first_sequence = prepared
        self.assertEqual(first_sequence, 1)
        self.assertEqual(blocked['normalized']['outcome'], 'blocked')
        self.assertEqual(blocked['report']['findings'][0]['severity'], 'P2')
        legacy = {key: value for key, value in blocked.items() if key != 'normalized'}
        legacy['route'] = 'existing-broker'
        legacy_policy = dict(first_policy, portable_review_signers={'fixture': public})
        legacy['tuple'] = dict(current, policy_sha256=E.digest(E.canonical(legacy_policy)))
        publish((legacy, 1), criteria['now'])
        with self.assertRaisesRegex(signed_review.Invalid, 'legacy signed blockers'):
            signed_review.check_normalized_intake(read, first_policy, current, now, binding=binding)
        with self.assertRaisesRegex(signed_review.Invalid, 'legacy signed blockers'):
            signed_review.prepare_normalized_review(
                read, first_policy, current, now, binding=binding,
                evaluate=lambda history, tip: self.fail('normalized evaluation ran despite a legacy blocker'),
                clock=lambda: now)
        refs.pop()
        publish(prepared, criteria['now'])
        with self.assertRaisesRegex(signed_review.Invalid, 'blockers'):
            signed_review.admit_signed_review(read, first_policy, current, now)
        self.assertIsNone(signed_review.prepare_normalized_review(read, first_policy, current, now,
                                                                 binding=binding, evaluate=consume, clock=lambda: now))

        successor, fresh = self.sticky_followup(payload)
        alternate = deepcopy(successor['binding'])
        alternate.update(provider='fixture-native', workflow_ref=binding['workflow_ref'].replace('native.yml', 'alt.yml'),
                         rubric_sha256='9' * 64)
        alternate_settings = dict(fresh['policy'], max_age_seconds=300, required_passes=['assessment'],
                                  allowed_pairs=[{'model': 'fixture-model', 'effort': 'high'}],
                                  severity_maps={'fixture-native': {'major': {'material': 'P2'}}})
        alternate['policy_sha256'] = E.digest(E.canonical(alternate_settings))
        alternate_policy = enroll(alternate, alternate_settings)
        new = target(alternate, successor['scope'], alternate_policy)
        now = E._time(fresh['now'])
        prior = E._active(blocked['normalized']['findings'][0], binding)
        resolution = {'id': prior['finding']['id'], 'prior_sha256': prior['finding_sha256'],
                      'head_sha': alternate['head_sha'], 'source_ref': 'https://example.test/verified/new-head',
                      'evidence': 'The new timer value matches the documented five seconds.'}
        data = {'schema': E.SCHEMA, 'binding': alternate, 'source_ref': 'https://example.test/alternate-result',
                'status': 'completed', 'coverage': {'state': 'complete', 'limitations': []},
                'started_at': successor['producer']['started_at'],
                'completed_at': successor['producer']['completed_at'],
                'requested': [{'pass': 'assessment', 'model': 'fixture-model', 'effort': 'high'}],
                'observed': [{'pass': 'assessment', 'model': 'fixture-model', 'effort': 'high'}],
                'findings': [], 'resolutions': []}

        def assess(history, tip, verified=()):
            return E.evaluate(E.canonical(data), expected=alternate, inventory=fresh['inventory'],
                              policy=alternate_settings, history=history, history_tip=tip,
                              now=fresh['now'], verified_resolutions=verified)

        def prepare(evaluate=assess):
            return signed_review.prepare_normalized_review(read, alternate_policy, new, now,
                                                           binding=alternate, evaluate=evaluate, clock=lambda: now)

        # Even a clean alternate publication cannot clear a retained blocker by omission.
        alternative = prepare()
        self.assertEqual(alternative[0]['normalized']['outcome'], 'blocked')
        publish(alternative, fresh['now'])
        with self.assertRaisesRegex(signed_review.Invalid, 'earlier blocking'):
            signed_review.admit_signed_review(read, alternate_policy, new, now)
        refs.pop()
        data['resolutions'] = [resolution]
        self.assertIsNone(prepare())  # Unverified explicit resolutions cannot mint a receipt.
        verified = lambda history, tip: assess(history, tip, [resolution])
        passing = prepare(verified)
        self.assertEqual(passing[1], 2)
        self.assertEqual(passing[0]['normalized']['outcome'], 'pass')
        stale = E.canonical(passing[0]['normalized'])
        start = E._time(data['started_at'])
        with self.assertRaisesRegex(signed_review.Invalid, 'normalized review expired'):
            signed_review.prepare_normalized_review(
                read, alternate_policy, new, start + timedelta(seconds=301), binding=alternate,
                evaluate=lambda history, tip: {'record': stale, 'outcome': 'pass', 'tip': E.digest(stale)},
                clock=lambda: start + timedelta(seconds=301))
        wrong_policy = deepcopy(alternate_policy)
        wrong_policy['portable_review_signers'][signed_review.NATIVE_SELECTION]['policy']['max_age_seconds'] = 301
        with self.assertRaisesRegex(signed_review.Invalid, 'policy digest differs'):
            signed_review.check_normalized_intake(read, wrong_policy, new, now, binding=alternate)
        publish(passing, fresh['now'])
        source_ref = f"/contents/{signed_review.NORMALIZER_PATH}?ref={new['base_sha']}"
        published_sources[source_ref] = canonical
        self.assertEqual(signed_review.admit_signed_review(read, alternate_policy, new, now), passing[0])
        with self.subTest('selected policy freshness at admission'):
            for age in (299, 300):
                self.assertEqual(signed_review.admit_signed_review(
                    read, alternate_policy, new, start + timedelta(seconds=age)), passing[0])
            with self.assertRaisesRegex(signed_review.Invalid, 'normalized review expired'):
                signed_review.admit_signed_review(read, alternate_policy, new,
                                                 start + timedelta(seconds=301))
        self.assert_sparse_normalized_app(read, published_sources, source_ref, canonical, new, now,
                                          alternate_policy, passing[0])
        self.assertIsNone(prepare(verified))
        data['source_ref'] += '?changed'
        self.assertIsNone(prepare(verified))  # Same attempt/run, different bytes.
        self.assertEqual(len(refs), 2)
        with self.assertRaisesRegex(signed_review.Invalid, 'selected protected producer'):
            signed_review.admit_signed_review(read, first_policy, new, now)
        selector = signed_review.NATIVE_SELECTION
        with self.assertRaisesRegex(signed_review.Invalid, 'one exact protected normalized route'):
            signed_review.admit_signed_review(
                read, dict(alternate_policy, portable_review_signers={'fixture': public, selector: []}), new, now)
        with self.assertRaisesRegex(signed_review.Invalid, 'invalid review signing policy'):
            signed_review.admit_signed_review(
                read, dict(alternate_policy, portable_review_signers={selector: {}}), new, now)
        refs.pop(0)
        with self.assertRaisesRegex(signed_review.Invalid, 'history has missing entries'):
            signed_review.admit_signed_review(read, alternate_policy, new, now)

        refs.clear()
        publish((legacy, 1), criteria['now'])
        data['resolutions'] = []
        with self.assertRaisesRegex(signed_review.Invalid, 'legacy signed blockers'):
            prepare()
        legacy_target = dict(new, policy_sha256=E.digest(E.canonical(legacy_policy)))
        legacy_resolved = dict(legacy, id='2' * 32, tuple=legacy_target,
                               started_at=data['started_at'], completed_at=data['completed_at'],
                               report={'coverage': 'complete', 'summary': 'Verified on the new head',
                                       'findings': [], 'resolutions': [
                                           {'id': resolution['id'], 'evidence': resolution['evidence']}]})
        publish((legacy_resolved, 2), fresh['now'])
        self.assertEqual(signed_review.admit_signed_review(read, legacy_policy, legacy_target, now),
                         legacy_resolved)
        signed_review.check_normalized_intake(read, alternate_policy, new, now, binding=alternate)
        allowed = prepare()
        self.assertEqual(allowed[1], 3)
        self.assertEqual(allowed[0]['normalized']['previous'], E.GENESIS)
        publish(allowed, fresh['now'])
        self.assertEqual(signed_review.admit_signed_review(read, alternate_policy, new, now), allowed[0])

        with self.subTest('historical delivery rubric changes without rewriting signed evidence'):
            refs.clear()
            publish(prepared, criteria['now'])
            original_tag = deepcopy(annotations['/git/tags/' + f'{1:040x}'])
            publish(passing, fresh['now'])
            with patch.object(signed_review, 'RUBRIC', 'A new delivery rubric for the follow-up'):
                with self.assertRaisesRegex(signed_review.Invalid, 'review binding differs'):
                    signed_review.admit_signed_review(read, alternate_policy, new, now)
                refs.pop()
                self.assertEqual(prepare()[0]['normalized']['outcome'], 'blocked')
                data['resolutions'] = [resolution]
                self.assertIsNone(prepare())
                revised = prepare(verified)
                self.assertNotEqual(revised[0]['rubric_sha256'], blocked['rubric_sha256'])
                publish(revised, fresh['now'])
                self.assertEqual(signed_review.admit_signed_review(read, alternate_policy, new, now),
                                 revised[0])
                self.assertEqual(annotations['/git/tags/' + f'{1:040x}'], original_tag)

        with self.subTest('signed rename retains findings and requires the exact latest name'):
            def named(original, name):
                return dict(original, repository=name, repository_id=1459458379,
                            workflow_ref=name + '/' + original['workflow_ref'].split('/', 2)[2])

            refs.clear()
            old = named(binding, 'KleinPerkins/dev-temp')
            historic = E.parse_json(publication.project(**payload))
            historic['binding'] = old
            old_policy = enroll(old, criteria['policy'])
            old_target = target(old, payload['scope'], old_policy)
            historical = signed_review.prepare_normalized_review(
                read, old_policy, old_target, E._time(criteria['now']), binding=old,
                evaluate=lambda h, t: E.evaluate(E.canonical(historic), expected=old,
                    inventory=criteria['inventory'], policy=criteria['policy'],
                    history=h, history_tip=t, now=criteria['now']), clock=lambda: E._time(criteria['now']))
            self.assertEqual(historical[0]['normalized']['outcome'], 'blocked')
            publish(historical, criteria['now'])
            original_tag = deepcopy(annotations['/git/tags/' + f'{1:040x}'])

            alternate = named(alternate, 'KleinPerkins/dev')
            alternate_policy = enroll(alternate, alternate_settings)
            new = target(alternate, successor['scope'], alternate_policy)
            data.update(binding=alternate, resolutions=[])
            with self.assertRaisesRegex(signed_review.Invalid, 'review binding differs'):
                signed_review.admit_signed_review(read, alternate_policy, new, now)
            foreign = dict(alternate, repository_id=1459458380)
            foreign_policy = enroll(foreign, alternate_settings)
            with self.assertRaisesRegex(ValueError, 'foreign history'):
                signed_review.check_normalized_intake(
                    read, foreign_policy, target(foreign, successor['scope'], foreign_policy), now,
                    binding=foreign)
            self.assertEqual(prepare()[0]['normalized']['outcome'], 'blocked')
            prior = E._active(historical[0]['normalized']['findings'][0], old)
            resolution = dict(resolution, id=prior['finding']['id'], prior_sha256=prior['finding_sha256'])
            data['resolutions'] = [resolution]
            self.assertIsNone(prepare())
            renamed = prepare(verified)
            self.assertEqual(renamed[1], 2)
            publish(renamed, fresh['now'])
            self.assertEqual(signed_review.admit_signed_review(read, alternate_policy, new, now), renamed[0])
            self.assertEqual(annotations['/git/tags/' + f'{1:040x}'], original_tag)

    def normalized_signing_fixture(self, public, payload, criteria, max_age_seconds):
        data = E.parse_json(publication.project(**payload))
        settings = dict(criteria['policy'], max_age_seconds=max_age_seconds)
        binding = dict(data['binding'], policy_sha256=E.digest(E.canonical(settings)))
        data['binding'] = binding
        selected = {name: binding[name] for name in ('provider', 'workflow_ref', 'instructions_sha256',
                                                     'rubric_sha256', 'policy_sha256')}
        stamp = criteria['now']
        policy = {'schema': 'g1-review-enrollments/v1', 'enabled': True, 'repository_id': binding['repository_id'],
                  'portable_review': 'v2', 'portable_review_tag_ruleset': 12, 'portable_review_tag_writer': 21,
                  'portable_review_tag_ruleset_revision': stamp,
                  'portable_review_signers': {'fixture': public, signed_review.NATIVE_SELECTION:
                                              dict(selected, policy=settings)}}
        policy_bytes = E.canonical(policy)
        current = {name: binding[name] for name in signed_review.NATIVE_TARGET_KEYS} | {
            'merge_base_sha': payload['scope']['merge_base_sha'], 'diff_sha256': payload['scope']['diff_sha256'],
            'policy_sha256': E.digest(policy_bytes)}
        rule = {'id': 12, 'target': 'tag', 'enforcement': 'active', 'updated_at': stamp,
                'conditions': {'ref_name': {'include': ['refs/tags/dev-review/*/*'], 'exclude': []}},
                'rules': [{'type': name} for name in ('creation', 'update', 'deletion')],
                'bypass_actors': [{'actor_id': 21, 'actor_type': 'Integration', 'bypass_mode': 'always'}]}
        return data, policy, policy_bytes, current, rule

    def test_normalized_publication_rechecks_live_scope_and_both_write_deadlines(self):
        key = self.repo / 'fixture-key'
        subprocess.run([signed_review.SSH_KEYGEN, '-q', '-t', 'ed25519', '-N', '', '-f', str(key)],
                       check=True, timeout=15)
        public = ' '.join(key.with_suffix('.pub').read_text().split()[:2])
        payload, criteria = self.publication_input()
        data, policy, policy_bytes, current, rule = self.normalized_signing_fixture(public, payload, criteria, 300)
        binding = data['binding']
        settings = policy['portable_review_signers'][signed_review.NATIVE_SELECTION]['policy']
        stamp = criteria['now']
        old_name, old_oid = 'dev-review/4/1', '7' * 40
        old = {'schema': signed_review.SCHEMA, 'id': 'e' * 32, 'tuple': current, 'route': 'retained-broker',
               'started_at': data['started_at'], 'completed_at': data['completed_at'],
               'rubric_sha256': E.digest(signed_review.RUBRIC.encode()), 'capture_sha256': '4' * 64,
               'report': {'coverage': 'complete', 'summary': 'Authenticated prior result',
                          'findings': [], 'resolutions': []}, 'p3': []}
        original = signed_review.sign_record(old, 'fixture', key, 1)
        updated = signed_review.sign_record(dict(old, id='f' * 32), 'fixture', key, 1)
        first_ref = {'ref': 'refs/tags/' + old_name, 'object': {'type': 'tag', 'sha': old_oid}}
        start = E._time(data['started_at'])
        deadline = start + timedelta(seconds=300)
        real_sign = signed_review._sign_record
        for scenario, error, signs, posts in (
            ('fresh', None, 1, ['tags', 'refs']),
            ('at deadline', None, 1, ['tags', 'refs']),
            ('evaluation delay', 'normalized review expired', 0, []),
            ('final sign read delay', 'normalized review expired', 0, []),
            ('key check delay', 'normalized review expired', 1, []),
            ('signing delay', 'normalized review expired', 1, []),
            ('annotation token refresh', 'normalized review expired', 1, []),
            ('ref token refresh', 'normalized review expired', 1, ['tags']),
            ('changed head', 'target or protected enrollment changed', 0, []),
            ('changed enrollment', 'protected enrollment bytes differ', 0, []),
            ('replaced enrollment', 'target or protected enrollment changed', 0, []),
            ('changed signed prefix', 'signed prefix or sequence changed', 1, ['tags']),
            ('occupied sequence', 'signed prefix or sequence changed', 1, []),
            ('unconfirmed annotation', 'annotation unconfirmed', 1, ['tags']),
            ('uncertain ref reconciles', None, 1, ['tags', 'refs']),
            ('uncertain ref holds', 'ref unconfirmed', 1, ['tags', 'refs']),
        ):
            with self.subTest(scenario):
                observed, requests, handed_deadlines = [], [], []
                age = 300 if scenario == 'at deadline' else 299
                refs = [first_ref] if scenario == 'changed signed prefix' else []
                body = original
                published = {}

                class KeyWithDelay:
                    def stat(self):
                        return key.stat()

                    def is_file(self):
                        nonlocal age
                        age = 301
                        return key.is_file()

                    def __str__(self):
                        return str(key)

                signing_key = KeyWithDelay() if scenario == 'key check delay' else key

                def clock():
                    return start + timedelta(seconds=age)

                def read(path):
                    nonlocal age
                    if path == '/rulesets/12':
                        if scenario == 'final sign read delay' and len(observed) == 2:
                            age = 301
                        return rule
                    if path == '/git/matching-refs/tags/dev-review/4/':
                        return refs
                    if path == '/git/tags/' + old_oid:
                        return {'sha': old_oid, 'tag': old_name, 'tagger': {'date': stamp},
                                'object': {'type': 'commit', 'sha': current['head_sha']},
                                'message': signed_review.MARKER + signed_review.canonical(body).decode()}
                    return published[path]

                def observe():
                    observed.append(clock())
                    if len(observed) == 2 and scenario == 'changed head':
                        return read, policy_bytes, dict(current, head_sha='3' * 40)
                    if len(observed) == 2 and scenario == 'changed enrollment':
                        return read, E.canonical(dict(policy, governance={})), current
                    if len(observed) == 2 and scenario == 'replaced enrollment':
                        changed = E.canonical(dict(policy, governance={}))
                        return read, changed, dict(current, policy_sha256=E.digest(changed))
                    return read, policy_bytes, current

                def evaluate(history, tip):
                    nonlocal age
                    result = E.evaluate(E.canonical(data), expected=binding, inventory=criteria['inventory'],
                                        policy=settings, history=history, history_tip=tip, now=clock().isoformat())
                    self.assertEqual(result['outcome'], 'pass')
                    if scenario == 'evaluation delay':
                        age = 301
                    return result

                def sign(*args, **kwargs):
                    nonlocal age
                    result = real_sign(*args, **kwargs)
                    if scenario == 'signing delay':
                        age = 301
                    return result

                def prepare_post(path, request, *, deadline):
                    nonlocal age, body
                    handed_deadlines.append(deadline)
                    endpoint = path.rsplit('/', 1)[1]
                    self.assertEqual(path, '/repos/' + current['repository'] + '/git/' + endpoint)
                    if scenario == 'annotation token refresh' and endpoint == 'tags':
                        age = 301
                    if scenario == 'ref token refresh' and endpoint == 'refs':
                        age = 301
                    if scenario == 'changed signed prefix' and endpoint == 'refs':
                        body = updated
                    if scenario == 'occupied sequence' and endpoint == 'tags':
                        refs.append(first_ref)

                    def send():
                        requests.append(endpoint)
                        if endpoint == 'tags':
                            if scenario == 'unconfirmed annotation':
                                raise OSError('fixture lost annotation response')
                            self.assertEqual(request['object'], current['head_sha'])
                            decoded = signed_review.decode_record(request['message'], {'fixture': public},
                                                                  2 if refs else 1)
                            self.assertEqual(decoded['normalized']['evidence']['binding'], binding)
                            with self.assertRaisesRegex(signed_review.Invalid, 'protected publication'):
                                signed_review.sign_record(decoded, 'fixture', key, 1)
                            return {'tag': request['tag'], 'sha': '8' * 40, 'message': request['message'],
                                    'object': {'type': 'commit', 'sha': request['object']},
                                    'tagger': {'date': clock().isoformat(timespec='seconds')}}
                        found = {'ref': request['ref'], 'object': {'type': 'tag', 'sha': request['sha']}}
                        if scenario == 'uncertain ref holds':
                            raise OSError('fixture lost ref response')
                        if scenario == 'uncertain ref reconciles':
                            published['/git/ref/tags/' + request['ref'].removeprefix('refs/tags/')] = found
                            raise OSError('fixture lost ref response')
                        return found

                    return send

                with patch.object(signed_review, '_sign_record', side_effect=sign) as signer, \
                     patch.object(signed_review.subprocess, 'run', wraps=subprocess.run) as process:
                    if error:
                        with self.assertRaisesRegex(signed_review.Invalid, error):
                            signed_review.publish_normalized_review(
                                observe, binding=binding, evaluate=evaluate, identity='fixture',
                                private_key=signing_key, prepare_post=prepare_post, clock=clock)
                    else:
                        result = signed_review.publish_normalized_review(
                            observe, binding=binding, evaluate=evaluate, identity='fixture',
                            private_key=signing_key, prepare_post=prepare_post, clock=clock)
                        self.assertEqual(result['ref'], 'refs/tags/dev-review/4/1')
                    self.assertEqual(signer.call_count, signs)
                    self.assertEqual(sum(call.args[0][1:3] == ['-Y', 'sign'] for call in process.call_args_list),
                                     0 if scenario == 'key check delay' else signs)
                self.assertEqual(requests, posts)
                self.assertTrue(all(edge == deadline for edge in handed_deadlines))

    def test_maximum_age_signed_tag_admits_and_replays_at_whole_second_precision(self):
        key = self.repo / 'boundary-key'
        subprocess.run([signed_review.SSH_KEYGEN, '-q', '-t', 'ed25519', '-N', '', '-f', str(key)],
                       check=True, timeout=15)
        public = ' '.join(key.with_suffix('.pub').read_text().split()[:2])
        source = (Path(__file__).resolve().parents[1] / signed_review.NORMALIZER_PATH).read_bytes()
        refs, annotations, posts = [], {}, []
        annotation_problem = None

        def read(path):
            if path == '/rulesets/12':
                return rule
            if path == '/git/matching-refs/tags/dev-review/4/':
                return refs
            if path == f"/contents/{signed_review.NORMALIZER_PATH}?ref={current['base_sha']}":
                return {'type': 'file', 'path': signed_review.NORMALIZER_PATH, 'size': len(source),
                        'encoding': 'base64', 'content': base64.b64encode(source).decode()}
            return annotations[path.removeprefix('/git/tags/')]

        def prepare_post(path, payload, *, deadline):
            self.assertEqual(deadline, E._time(data['started_at']) + timedelta(seconds=86400))

            def send():
                posts.append(path.rsplit('/', 1)[1])
                if path.endswith('/git/tags'):
                    oid = f'{len(annotations)+1:040x}'
                    annotations[oid] = {'sha': oid, 'tag': payload['tag'], 'message': payload['message'],
                                        'object': {'type': 'commit', 'sha': payload['object']},
                                        'tagger': {'date': now.isoformat(timespec='seconds')}}
                    annotation = annotations[oid]
                    if annotation_problem == 'late':
                        annotation['tagger']['date'] = (now + timedelta(seconds=1)).isoformat(timespec='seconds')
                    elif annotation_problem == 'early':
                        annotation['tagger']['date'] = data['started_at']
                    elif annotation_problem == 'missing':
                        del annotation['tagger']
                    elif annotation_problem == 'invalid':
                        annotation['tagger']['date'] = 'not an instant'
                    elif annotation_problem == 'different commit':
                        annotation['object']['sha'] = '8' * 40
                    elif annotation_problem == 'different body':
                        annotation['message'] = annotation['message'].replace('normalized-v1-factory', 'different-route')
                    return annotation
                self.assertTrue(path.endswith('/git/refs'))
                found = {'ref': payload['ref'], 'object': {'type': 'tag', 'sha': payload['sha']}}
                refs.append(found)
                return found

            return send

        def publish(expected, history_size):
            binding = data['binding']
            settings = policy['portable_review_signers'][signed_review.NATIVE_SELECTION]['policy']

            def evaluate(history, tip):
                self.assertEqual(len(history), history_size)
                result = E.evaluate(E.canonical(data), expected=binding, inventory=criteria['inventory'],
                                    policy=settings, history=history, history_tip=tip, now=now.isoformat())
                self.assertEqual(result['outcome'], expected)
                return result

            return signed_review.publish_normalized_review(
                lambda: (read, policy_bytes, current), binding=binding, evaluate=evaluate,
                identity='fixture', private_key=key, prepare_post=prepare_post, clock=lambda: now)

        bad_annotations = ('late', 'early', 'missing', 'invalid', 'different commit', 'different body')
        for run, annotation_problem in enumerate(bad_annotations, 110):
            with self.subTest(annotation_problem=annotation_problem):
                payload, criteria = self.publication_input(run=run)
                data, policy, policy_bytes, current, rule = self.normalized_signing_fixture(
                    public, payload, criteria, 86400)
                now = E._time(data['started_at']) + timedelta(seconds=86400)
                with self.assertRaisesRegex(signed_review.Invalid, 'annotation unconfirmed'):
                    publish('pass', 0)
                self.assertEqual(refs, [])
        self.assertEqual(posts, ['tags'] * len(bad_annotations))

        annotation_problem = None
        payload, criteria = self.publication_input()
        data, policy, policy_bytes, current, rule = self.normalized_signing_fixture(public, payload, criteria, 86400)
        deadline = E._time(data['started_at']) + timedelta(seconds=86400)
        now = deadline
        self.assertEqual(publish('pass', 0)['ref'], 'refs/tags/dev-review/4/1')
        first, admitted_deadline = signed_review.signed_review_admission(read, policy, current, now)
        self.assertEqual(admitted_deadline, deadline)
        self.assertEqual(first['normalized']['evidence'], data)
        with self.assertRaisesRegex(signed_review.Invalid, 'expired'):
            signed_review.signed_review_admission(read, policy, current, deadline + timedelta(microseconds=1))

        first_annotation = annotations[refs[0]['object']['sha']]
        for run, expected in ((124, 'pass'), (125, 'incomplete')):
            payload, criteria = self.publication_input(run=run)
            data, policy, policy_bytes, current, rule = self.normalized_signing_fixture(public, payload, criteria, 86400)
            now = deadline + timedelta(seconds=run - 120, microseconds=500000)
            data['started_at'] = (now - timedelta(seconds=1)).isoformat()
            data['completed_at'] = (now - timedelta(microseconds=250000)).isoformat()
            if expected == 'incomplete':
                data['coverage']['limitations'] = ['The validator could not cover the entire changed scope.']
            self.assertEqual(publish(expected, run - 123)['ref'], f'refs/tags/dev-review/4/{run-122}')
            if expected == 'pass':
                accepted, _ = signed_review.signed_review_admission(read, policy, current, now)
                self.assertEqual(accepted['normalized']['evidence'], data)
                for seconds in (1, -86399):
                    with self.subTest(historical_offset=seconds), patch.dict(
                            first_annotation['tagger'], date=(deadline + timedelta(seconds=seconds)).isoformat()):
                        with self.assertRaisesRegex(signed_review.Invalid, 'expired or future-dated'):
                            signed_review.signed_review_admission(read, policy, current, now)
            else:
                with self.assertRaisesRegex(signed_review.Invalid, 'incomplete'):
                    signed_review.signed_review_admission(read, policy, current, now)
        self.assertEqual(posts, ['tags'] * len(bad_annotations) + ['tags', 'refs'] * 3)

    def assert_sparse_normalized_app(self, read, sources, source_ref, canonical, current, now, policy, record):
        root = Path(__file__).resolve().parents[1]
        workflow = json.loads((root / '.github/workflows/reviewer-app.yml').read_bytes())
        paths = workflow['jobs']['admit']['steps'][0]['with']['sparse-checkout'].splitlines()
        prefix = '/repos/' + current['repository']
        merge_sha = '8' * 40
        repo = {'id': current['repository_id'], 'default_branch': 'main', 'private': False,
                'allow_squash_merge': True, 'allow_merge_commit': False, 'allow_rebase_merge': False,
                'allow_auto_merge': True}
        pr = {'number': current['pr'], 'node_id': current['pr_node_id'], 'state': 'open', 'draft': False,
              'merged': False, 'auto_merge': None, 'mergeable': True, 'mergeable_state': 'clean',
              'user': {'type': 'User', 'id': 49759187}, 'head': {'sha': current['head_sha'],
                        'repo': {'id': current['repository_id']}}, 'base': {'sha': current['base_sha'],
                        'repo': {'id': current['repository_id']}, 'ref': 'main'}}
        case = self

        class Read:
            token = None
            source_calls = []

            def request(self, path):
                case.assertTrue(path.startswith(prefix + '/'), path)
                local = path.removeprefix(prefix)
                if local.startswith('/contents/'):
                    self.source_calls.append(local)
                if local == f"/pulls/{current['pr']}":
                    return pr
                if local == '/git/ref/heads/main':
                    return {'object': {'sha': current['base_sha']}}
                if local == f"/git/ref/pull/{current['pr']}/merge":
                    return {'object': {'sha': merge_sha}}
                if local == f'/git/commits/{merge_sha}':
                    return {'parents': [{'sha': current[key]} for key in ('base_sha', 'head_sha')]}
                if local == '/rules/branches/main':
                    return []
                return read(local)

            def pages(self, path):
                case.assertEqual(path, prefix + '/rulesets?includes_parents=true')
                return []

        with TemporaryDirectory() as directory:
            sparse = Path(directory)
            app = load_freshness_app(sparse, paths)
            self.assertFalse((sparse / signed_review.NORMALIZER_PATH).exists())
            api = Read()
            with (
                patch.object(app, 'REPOSITORY', current['repository']),
                patch.object(app, 'REPOSITORY_ID', current['repository_id']),
                patch.object(app, 'repository_snapshot', return_value=repo),
                patch.object(app, 'validate_controls'),
                patch.object(app, 'git_tuple', return_value=(current['merge_base_sha'], current['diff_sha256'])),
                patch.object(app, 'validate_ci', return_value=(15, 1)) as ci,
            ):
                for response, message in ((None, 'source unavailable'),
                                          (canonical + b'\n', 'source digest differs')):
                    sources[source_ref] = response
                    with self.assertRaisesRegex(ValueError, message):
                        app.snapshot(api, pr['number'], policy, current['policy_sha256'], now)
                    ci.assert_not_called()
                sources[source_ref] = canonical
                accepted = app.snapshot(api, pr['number'], policy, current['policy_sha256'], now)
                self.assertEqual(accepted['receipt'], record)
                self.assertEqual(accepted['ci'], (15, 1))
                settings = policy['portable_review_signers'][signed_review.NATIVE_SELECTION]['policy']
                self.assertEqual(accepted['native_review_deadline'], E._time(record['started_at'])
                                 + timedelta(seconds=settings['max_age_seconds']))
                ci.assert_called_once_with(api, prefix, pr, merge_sha, strict=True)
                self.assertEqual(api.source_calls, [source_ref] * 3)

    def test_producer_completion_and_publication_each_use_their_own_clock(self):
        payload, criteria = self.publication_input()
        for completion, outcome in (
            ('2026-12-16T12:00:02Z', 'incomplete'),  # Summary update follows completion.
            ('2026-12-16T12:00:10Z', 'pass'),
            ('2026-12-16T12:00:11Z', 'invalid'),
            ('2026-12-16T12:00:10', 'incomplete'),  # Completion lacks a time zone.
            ('2026-12-16T12:00:03Z', 'pass'),
        ):
            with self.subTest(completion=completion):
                payload['producer']['completed_at'] = completion
                payload['producer']['terminal']['completed_at'] = completion
                self.assertEqual(self.use_readback(payload, criteria)['outcome'], outcome)
        payload['producer']['completed_at'] = payload['producer']['terminal']['completed_at'] = criteria['now']
        projected = E.parse_json(publication.project(**payload))
        self.assertEqual(projected['completed_at'], criteria['now'])
        self.assertEqual(projected['extensions']['publication']['updated_at'], payload['summary']['updated_at'])

    def test_terminal_success_requires_an_independent_exact_attempt_result(self):
        payload, criteria = self.publication_input()
        original = payload['producer'].pop('terminal')
        self.assertEqual(self.use_readback(payload, criteria)['outcome'], 'incomplete')
        for changes, status in (
            ({'conclusion': 'failure'}, 'failed'),
            ({'conclusion': 'cancelled'}, 'cancelled'),
            ({'conclusion': 'timed_out'}, 'interrupted'),
            ({'conclusion': 'skipped'}, 'skipped'),
            ({'conclusion': None}, 'unknown'),
            ({'status': 'in_progress'}, 'unknown'),
            ({'binding': dict(original['binding'], run_attempt=2)}, 'unknown'),
            ({'binding': dict(original['binding'], run_attempt=True)}, 'unknown'),
            ({'binding': dict(original['binding'], run_id=float(original['binding']['run_id']))}, 'unknown'),
            ({'completed_at': '2026-12-16T12:00:04Z'}, 'unknown'),
            ({'completed_at': 'unknown'}, 'unknown'),
            ({}, 'completed'),
        ):
            with self.subTest(changes=changes):
                payload['producer']['terminal'] = dict(original, **changes)
                raw = E.parse_json(publication.project(**payload))
                self.assertEqual(raw['status'], status)
                self.assertEqual(self.use_readback(payload, criteria)['outcome'],
                                 'pass' if status == 'completed' else 'incomplete')

    def test_typed_stock_assessment_distinguishes_source_literal_from_unverifiable_prose(self):
        payload, criteria = self.publication_input(passed_source=True)
        body = payload['summary']['body']
        self.assertEqual(self.use_readback(payload, criteria)['outcome'], 'pass')
        checks = [dict(payload['material'][0], status='inspected'),
                  dict(payload['material'][1], status='inspected-not-run')]
        record = dict(checks=checks, limitations=[])

        def typed(value):
            return publication.rendered('Factory evidence v1: ' + E.canonical(value).decode())

        contradiction = deepcopy(record)
        contradiction['checks'][0]['statement'] = 'I was not able to inspect the timer path.'
        limitation = dict(record, limitations=[{'criterion': 'Review the timeout',
                                                'reason': 'context-not-inspected'}])
        mismatch = 'Published coverage lacks the exact typed context and inspected test evidence.'
        cases = (
            ('wrong source', body.replace('limit = 10', 'limit = 100'), mismatch),
            ('wrong fields', body.replace(typed(record), typed(contradiction)), mismatch),
            ('declared limitation', body.replace(typed(record), typed(limitation)),
             'Published review declared a material limitation.'),
            ('contradictory prose',
             body.replace(typed(record), typed(record) + '\nI was not able to inspect the timer path.'), mismatch),
            ('unsupported test claim', body.replace('inspected-not-run', 'executed'), mismatch),
            ('missing typed record', body.replace('Factory evidence v1: ', 'Clean because: '), mismatch),
        )
        for name, changed, expected in cases:
            with self.subTest(name=name):
                self.assertNotEqual(body, changed)
                payload['summary']['body'] = changed
                self.assert_attested_coverage_hold(payload, criteria, expected)

    def test_changed_configured_scope_cannot_be_inferred_from_the_result(self):
        payload, criteria = self.publication_input()
        original = payload['brief_text']
        for mutation in ('changed brief', 'changed selected context', 'changed request', 'missing configuration'):
            with self.subTest(mutation=mutation):
                checked = deepcopy(payload)
                if mutation == 'changed brief':
                    checked['brief_text'] = original + 'A different revision.\n'
                if mutation == 'changed selected context':
                    checked['material'][0]['line'] = 1
                if mutation == 'changed request':
                    checked['requested'].reverse()
                if mutation == 'missing configuration':
                    del checked['producer']['configured_scope_sha256']
                result = self.use_readback(checked, criteria)
                self.assertEqual((result['outcome'], result['record']), ('incomplete', None))
        for brief in (original.replace('## Review context', '## Irrelevant'),
                      original.replace('- Review the timeout', '- Assess a different feature')):
            changed = deepcopy(payload)
            changed['brief_text'] = brief
            self.configure_scope(changed)
            self.assertEqual(self.use_readback(changed, criteria)['outcome'], 'incomplete')

    def test_green_job_and_attributed_publication_require_both_original_pass_results(self):
        payload, criteria = self.publication_input()
        self.assertEqual(self.use_readback(payload, criteria)['outcome'], 'pass')
        cases = [
            ('pass_completion', None), ('candidates', None), ('validator', None),
            ('action_sha', '0' * 40), ('job_id', payload['producer']['stock_job_id'] + 1),
            ('binding', dict(payload['binding'], run_attempt=2)),
            ('binding', dict(payload['binding'], base_sha='0' * 40)),
            ('binding', dict(payload['binding'], workflow_sha='0' * 40)),
            ('stock_job_id', None), ('candidates.version', True), ('validator.pr', True),
            ('validator.repository', 'Other/product'), ('validator.head_sha', '0' * 40),
            ('validator.base_ref', 'different'), ('validator.skipped', 1),
            ('validator.count', 1), ('validator.count', False),
            ('candidates.at', '2026-12-16T12:00:00Z'), ('validator.at', '2026-12-16T12:00:04Z'),
            ('validator.at', '2026-12-16T11:59:00Z'),
        ]
        for member, value in cases:
            with self.subTest(member=member, value=value):
                checked = deepcopy(payload)
                producer = checked['producer']
                if member in ('pass_completion', 'stock_job_id'):
                    del producer[member]
                else:
                    phase, _, key = member.partition('.')
                    target = producer['pass_completion']
                    if key:
                        target[phase][key] = value
                    elif value is None:
                        del target[phase]
                    else:
                        target[phase] = value
                # The obsolete, fabricated attestation is never a substitute.
                producer['pass_input_sha256'] = dict.fromkeys(('candidates', 'validator'), '0' * 64)
                self.assert_attested_coverage_hold(
                    checked, criteria, 'Both original stock pass results are not verified for this attempt.')

    def test_parent_summary_must_agree_with_corroborated_findings(self):
        payload, criteria = self.publication_input('P3')
        original = payload['reviews'][0]['body']
        self.assertEqual(self.use_readback(payload, criteria)['outcome'], 'pass')
        for parent_text in (original.replace('1 P3', '1 P1'),
                            original.replace('found 1 issue', 'found 2 issues'),
                            original.replace('1 P3', '1 P3, 1 P3')):
            with self.subTest(parent_text=parent_text):
                payload['reviews'][0]['body'] = parent_text
                self.attest_final(payload)
                self.assertEqual(self.use_readback(payload, criteria)['outcome'], 'incomplete')
        blocking, criteria = self.publication_input('P2')
        parent = blocking['reviews'][0]
        parent['body'] = parent['body'].replace('1 P2', '1 P3')
        self.attest_final(blocking)
        got = self.use_readback(blocking, criteria)
        self.assertEqual((got['outcome'], len(got['open_blockers'])), ('incomplete', 1))

    def test_findings_cannot_also_have_a_clean_summary_lead(self):
        for priority in ('P2', 'P3'):
            payload, criteria = self.publication_input(priority)
            sha = payload['binding']['head_sha']
            for whitespace in (' ', '\n'):
                with self.subTest(priority=priority, whitespace=whitespace):
                    broken = deepcopy(payload)
                    broken['summary']['body'] = payload['summary']['body'].replace(
                        'Factory evidence v1: ', f'No issues found in `{sha[:7]}`.{whitespace}Factory evidence v1: ')
                    self.attest_final(broken)
                    result = self.use_readback(broken, criteria)
                    self.assertEqual((result['outcome'], len(result['open_blockers'])),
                                     ('incomplete', int(priority == 'P2')))

    def test_red_summary_requires_an_attributed_blocker(self):
        for priority, expected in (('P3', 'incomplete'), ('P2', 'blocked')):
            with self.subTest(priority=priority):
                payload, criteria = self.publication_input(priority)
                normal = self.use_readback(payload, criteria)
                self.assertEqual(normal['outcome'], 'pass' if priority == 'P3' else 'blocked')
                body = payload['summary']['body']
                payload['summary']['body'] = body.replace('### 🟡 Changes recommended', '### 🔴 Blocking issues found')
                self.attest_final(payload)
                red = self.use_readback(payload, criteria)
                self.assertEqual((red['outcome'], len(red['open_blockers'])), (expected, int(priority == 'P2')))

    def republish_material(self, payload, **citation):
        payload['material'][0].update(citation)
        material = payload['material']
        self.configure_scope(payload)
        record = dict(checks=[dict(material[0], status='inspected'),
                              dict(material[1], status='inspected-not-run')], limitations=[])
        typed = publication.rendered(material_codec.encode_assessment(record))
        body = payload['summary']['body']
        headline = body.split('Factory evidence v1: ', 1)[0]
        payload['summary']['body'] = headline + typed + '\n' + body.splitlines()[-1]
        self.attest_final(payload)

    def test_selected_context_must_cite_an_exact_changed_locus(self):
        payload, criteria = self.publication_input()
        self.assertEqual(self.use_readback(payload, criteria)['outcome'], 'pass')
        self.republish_material(payload, at='base', line=2, source_line='limit = 4')
        self.assertEqual(self.use_readback(payload, criteria)['outcome'], 'pass')
        self.republish_material(payload, at='head', line=1, source_line='# The documented timeout is five seconds.')
        self.assertEqual(self.use_readback(payload, criteria)['outcome'], 'incomplete')

    def test_provider_context_width_may_differ_when_changed_coordinates_agree(self):
        payload, criteria = self.publication_input()
        self.assertEqual(self.use_readback(payload, criteria)['outcome'], 'pass')
        payload['files'][0]['patch'] = '@@ -2 +2 @@\n-limit = 4\n+limit = 10'
        self.attest_final(payload)
        self.assertEqual(self.use_readback(payload, criteria)['outcome'], 'pass')
        payload['files'][0]['changes'] = 3
        self.assertEqual(self.use_readback(payload, criteria)['outcome'], 'incomplete')

    def test_equivalent_blobs_do_not_prove_different_patch_coordinates(self):
        data = {scope.INSTRUCTIONS: b'Guide\n', 'count.py': b'n = 1\nn = 1\n'}
        base = self.commit(data)
        data['count.py'] = b'n = 1\n'
        head = self.commit(data, base)
        canonical = scope.discover(self.read, base, head)['patches']['count.py']
        row = dict(filename='count.py', status='modified', additions=0, deletions=1, changes=1, patch=canonical)
        def source(at, filename):
            return scope.context(self.read, {'base': base, 'head': head}[at], filename)
        self.assertEqual(diff.loci(row, source, canonical), {('LEFT', 2): 'count.py'})
        row['patch'] = '@@ -1 +0,0 @@\n-n = 1'
        with self.assertRaisesRegex(scope.ScopeError, 'loci differ'):
            diff.loci(row, source, canonical)

    def test_publication_holds_when_exact_git_patch_is_unavailable(self):
        payload, criteria = self.publication_input()
        payload['scope']['patches'] = {}
        result = E.evaluate(publication.project(**payload), **criteria)
        self.assertEqual(result['outcome'], 'incomplete')

    def test_changed_loci_count_only_physical_git_lines(self):
        for separator in ('\f', '\r', '\u2028'):
            with self.subTest(separator=repr(separator)):
                payload, criteria = self.publication_input(embedded_separator=separator)
                exact = self.use_readback(payload, criteria)['outcome']
                self.republish_material(payload, line=2, source_line='unchanged fragment')
                shifted = self.use_readback(payload, criteria)['outcome']
                self.assertEqual((exact, shifted), ('pass', 'incomplete'))

    def test_git_loci_keep_crlf_and_missing_final_lf(self):
        for ending, final in (('\r\n', True), ('\n', False), ('\r\n', False)):
            with self.subTest(ending=repr(ending), final=final):
                payload, criteria = self.publication_input(line_ending=ending, head_final_lf=final)
                actual = payload['source']('head', 'timer.py')
                self.assertEqual(actual, '# The documented timeout is five seconds.' + ending
                                 + 'limit = 10' + (ending if final else ''))
                self.assertEqual(self.use_readback(payload, criteria)['outcome'], 'pass')

    def test_pure_rename_cites_exact_destination_source(self):
        payload, criteria = self.publication_input(pure_rename=True)
        self.assertEqual(self.use_readback(payload, criteria)['outcome'], 'pass')
        self.republish_material(payload, at='base', path='old_timer.py')
        self.assertEqual(self.use_readback(payload, criteria)['outcome'], 'incomplete')

    def test_pure_rename_requires_identical_modes_and_contents(self):
        for old, new, outcome in (
            ('100644', '100644', 'pass'), ('100755', '100755', 'pass'),
            ('100644', '100755', 'incomplete'), ('100755', '100644', 'incomplete'),
        ):
            with self.subTest(old=old, new=new):
                payload, criteria = self.publication_input(pure_rename=True, base_mode=old, head_mode=new)
                row, = payload['scope']['paths']
                self.assertEqual((row['change'], row['old_mode'], row['new_mode']), ('R', old, new))
                self.assertEqual(row['old_blob'], row['new_blob'])
                self.assertEqual(self.use_readback(payload, criteria)['outcome'], outcome)

    def test_changed_git_mode_holds_coverage_with_or_without_source_edits(self):
        payload, criteria = self.publication_input(new_value=4, head_mode='100755')
        self.assertEqual(self.use_readback(payload, criteria)['outcome'], 'incomplete')
        payload, criteria = self.publication_input('P2', head_mode='100755')
        result = self.use_readback(payload, criteria)
        self.assertEqual((result['outcome'], len(result['open_blockers'])), ('incomplete', 1))

    def test_stock_transport_preserves_significant_json_string_whitespace(self):
        payload, criteria = self.publication_input(repeated_space=True)
        self.assertEqual(self.use_readback(payload, criteria)['outcome'], 'pass')
        original = payload['summary']['body']
        payload['summary']['body'] = original.replace(r'two\\u0020\\u0020spaces', 'two spaces')
        self.assertNotEqual(payload['summary']['body'], original)
        self.assert_attested_coverage_hold(
            payload, criteria, 'Published coverage lacks the exact typed context and inspected test evidence.')

    def test_public_rejections_are_joined_to_distinct_candidates(self):
        data, _ = self.publication_input()
        binding, material = data['binding'], data['material']
        assessment = publication.citation_sentence(material)
        meta = dict(repo=binding['repository'], prNumber=binding['pr'], headSha=binding['head_sha'], baseRef='main')
        locus = dict(path='timer.py', line=2, startLine=None, side='RIGHT', commit_id=binding['head_sha'])
        one, two = dict(locus, id='one', body='First defect.'), dict(locus, id='two', body='Second defect.')
        candidate = dict(version=1, meta=dict(meta, generatedAt=data['producer']['started_at']),
                         comments=[one, two], reviewSummary=dict(body=assessment))
        def reject(row):
            return dict(status='rejected', reason='Not independently supported.',
                        candidate={k: v for k, v in row.items() if k != 'id'})
        def join(results):
            validated = dict(version=1, meta=dict(meta, validatedAt=data['summary']['updated_at']),
                             results=results, reviewSummary=dict(body=assessment, filesSkipped=[]))
            return publication.observable_pass_pair(tuple(map(E.canonical, (candidate, validated))), binding,
                                                    publication.rendered(assessment), material, max_bytes=40000,
                                                    fresh={}, retained={})
        self.assertEqual(join([reject(two), reject(one)])['count'], 2)
        with self.assertRaisesRegex(scope.ScopeError, 'candidate/decision mismatch'):
            join([reject(one), reject(one)])
        two['body'] = one['body']
        with self.assertRaisesRegex(scope.ScopeError, 'ambiguous rejection'):
            join([reject(one), reject(two)])

    def public_citations(self, payload, *, state=None):
        if state is None:
            state = self.stock_state(payload)
            for row in state['findings']:
                row['finding']['isNew'] = True
        payload['producer'].update(coverage_format='public-citations/v1',
                                   fallback_scan=publication.OBSERVABLE_FALLBACK_SCAN)
        head, summary = payload['binding']['head_sha'], payload['summary']
        opened = [row['finding'] for row in state['findings'] if row['state'] == 'open']
        sentence = publication.rendered(publication.citation_sentence(payload['material']))
        visible = [publication.CLEAN_VERDICT, f'No issues found in `{head[:7]}`. ' + sentence]
        if opened:
            found, = opened
            link = f"[{found['title']}]({found['threadUrl']})"
            visible = ['### 🟡 Changes recommended', sentence, '**1 open finding** · `P2: 1`']
            if found.get('isNew') is False:
                visible += [f'- `P2` {link}', '<details>', '<summary>Still open from earlier reviews</summary>',
                            f'- `P2` {link}', '</details>']
            else:
                visible.append('- ' + link)
            visible.append('<sub>Reply to a finding with a question, or comment `@droid fix` to apply valid fixes.</sub>')
        for row in state['findings']:
            if row['state'] == 'resolved' and (row['finding']['fixedIn'] == head
                                               or row['finding'].get('pendingThreadAction') == 'resolve'):
                visible += ['<details>', '<summary><strong>1 resolved since last review</strong></summary>',
                            f"- ~~{row['finding']['title']}~~ · fixed in `{row['finding']['fixedIn'][:7]}`", '</details>']
        lines = summary['body'].splitlines()
        summary['body'] = '\n'.join([*lines[:2], *visible, lines[-1]])
        self.store_stock_state(payload, state)

    def test_public_citations_use_exact_git_paths_and_stock_escaping(self):
        cases = (
            ('timer test.py', (), 'timer test.py:1', 'pass'),
            ('timer test.py', (), r'\`timer test.py\`:1', 'pass'),
            ('timer test & note.py', (), r'\`timer test &amp; note.py:1\`', 'pass'),
            ('timer` test.py', (), r'timer\` test.py:1', 'pass'),
            ('timer, test.py', (), r'\`timer, test.py\`:1', 'pass'),
            (' timer-test.py', (), r'\` timer-test.py:1\`', 'pass'),
            ('timer  test.py', (), 'timer test.py:1', 'incomplete'),
            ('timer test.py', ('timer  test.py',), 'timer test.py:1', 'incomplete'),
            ('timer test.py', ('timer\u00a0test.py',), r'\`timer test.py\`:1', 'incomplete'),
            ('timer test.py', ('timer  test.py',), r'\`\` timer test.py \`\`:1', 'incomplete'),
            ('timer-test.py', ('`timer-test.py`',), r'\`timer-test.py\`:1', 'incomplete'),
            ('timer test.py', (), 'Timer test.py:1', 'incomplete'),
            ('timer test.py', (), r'\`timer test.py:1', 'incomplete'),
            ('timer test.py', (), r'\`\`timer test.py\`:1', 'incomplete'),
            ('timer test.py', (), r'\` timer test.py\`:1', 'incomplete'),
        )
        for path, neighbors, reference, expected in cases:
            with self.subTest(path=path, neighbors=neighbors, reference=reference):
                payload, criteria = self.publication_input(test_path=path, other_test_paths=neighbors)
                self.public_citations(payload)
                lines = payload['summary']['body'].splitlines()
                lines[3] = (f"No issues found in `{payload['binding']['head_sha'][:7]}`. "
                            f"Reviewed Review the timeout: timer.py:2, {reference}.")
                payload['summary']['body'] = '\n'.join(lines)
                self.attest_final(payload)
                result = self.use_readback(payload, criteria)
                self.assertEqual(result['outcome'], expected)
                evidence = E.parse_json(result['record'])['evidence']
                self.assertEqual(evidence['coverage']['state'], 'complete' if expected == 'pass' else 'incomplete')
                notes = evidence['extensions']['publication']['assessment']
                self.assertEqual([r['path'] for r in notes], ['timer.py', path] if expected == 'pass' else [])
                self.assertEqual(evidence['resolutions'], [])

    def test_public_and_raw_citations_accept_literal_commonmark_code_spans(self):
        name = 'timer test & note.py'
        cases = (
            (name, '`timer test & note.py`:1', r'\`timer test &amp; note.py\`:1'),
            (name, '``timer test & note.py``:1', r'\`\`timer test &amp; note.py\`\`:1'),
            (name, '` timer test & note.py `:1', r'\` timer test &amp; note.py \`:1'),
            (name, '``` timer test & note.py:1 ```', r'\`\`\` timer test &amp; note.py:1 \`\`\`'),
            ('timer` note.py', '``timer` note.py``:1', r'\`\`timer\` note.py\`\`:1'),
            ('timer`` note.py', '`timer`` note.py`:1', r'\`timer\`\` note.py\`:1'),
            ('`timer note.py`', '`` `timer note.py` ``:1', r'\`\` \`timer note.py\` \`\`:1'),
        )
        for path, raw_ref, public_ref in cases:
            with self.subTest(reference=raw_ref):
                payload, criteria = self.publication_input(test_path=path)
                self.public_citations(payload)
                prefix = 'Reviewed Review the timeout: timer.py:2, '
                assessment = f'{prefix}{public_ref}.'
                binding = payload['binding']
                lines = payload['summary']['body'].splitlines()
                lines[3] = f"No issues found in `{binding['head_sha'][:7]}`. {assessment}"
                payload['summary']['body'] = '\n'.join(lines)
                self.attest_final(payload)
                result = self.use_readback(payload, criteria)
                self.assertEqual(result['outcome'], 'pass')
                notes = E.parse_json(result['record'])['evidence']['extensions']['publication']['assessment']
                self.assertEqual([(row['path'], row['line']) for row in notes], [('timer.py', 2), (path, 1)])

                meta = dict(repo=binding['repository'], prNumber=binding['pr'], headSha=binding['head_sha'],
                            baseRef='main')
                raw = f'{prefix}{raw_ref}.'
                candidate = dict(version=1, meta=dict(meta, generatedAt=payload['producer']['started_at']),
                                 comments=[], reviewSummary=dict(body=raw))
                validator = dict(version=1, meta=dict(meta, validatedAt=payload['summary']['updated_at']),
                                 results=[], reviewSummary=dict(body=raw, filesSkipped=[]))
                passes = publication.observable_pass_pair(tuple(map(E.canonical, (candidate, validator))), binding,
                                                          assessment, payload['material'], max_bytes=40000,
                                                          fresh={}, retained={})
                self.assertEqual(passes['count'], 0)

    def test_public_raw_pass_pair_preserves_exact_reference_spelling(self):
        payload, _ = self.publication_input(test_path='timer  test.py')
        binding, material = payload['binding'], payload['material']
        exact = 'Reviewed Review the timeout: timer.py:2, `timer  test.py`:1.'
        folded = 'Reviewed Review the timeout: timer.py:2, `timer test.py`:1.'
        visible = r'Reviewed Review the timeout: timer.py:2, \`timer  test.py\`:1.'
        meta = dict(repo=binding['repository'], prNumber=binding['pr'], headSha=binding['head_sha'], baseRef='main')
        candidate = dict(version=1, meta=dict(meta, generatedAt=payload['producer']['started_at']),
                         comments=[], reviewSummary=dict(body=exact))
        validator = dict(version=1, meta=dict(meta, validatedAt=payload['summary']['updated_at']),
                         results=[], reviewSummary=dict(body=exact, filesSkipped=[]))

        def read_pair(observed):
            return publication.observable_pass_pair(tuple(map(E.canonical, (candidate, validator))), binding,
                                                    observed, material, max_bytes=40000, fresh={}, retained={})

        self.assertEqual(read_pair(visible)['count'], 0)
        with self.assertRaisesRegex(scope.ScopeError, 'validator assessment differs'):
            read_pair(visible.replace('timer  test', 'timer test'))
        for phase, message in ((candidate, 'candidate reports missing'), (validator, 'validator assessment differs')):
            phase['reviewSummary']['body'] = folded
            with self.assertRaisesRegex(scope.ScopeError, message):
                read_pair(visible)
            phase['reviewSummary']['body'] = exact

    def test_first_public_finding_requires_fresh_state_with_or_without_other_route_history(self):
        previous, criteria = self.publication_input('P1')
        prior = self.use_readback(previous, criteria)
        payload, criteria = self.publication_input('P2', new_value=9, run=124)
        self.public_citations(payload)
        fresh = self.use_readback(payload, criteria)
        self.assertEqual((fresh['outcome'], len(fresh['open_blockers'])), ('blocked', 1))
        replay = self.use_readback(payload, criteria, history=(fresh['record'],), history_tip=fresh['tip'])
        self.assertEqual((replay['outcome'], replay['record'], replay['tip']), ('duplicate', None, fresh['tip']))
        history = dict(history=(prior['record'],), history_tip=prior['tip'])
        mixed = self.use_readback(payload, criteria, **history)
        self.assertEqual((mixed['outcome'], len(mixed['open_blockers'])), ('blocked', 2))
        self.assertIn(prior['open_blockers'][0], mixed['open_blockers'])
        for marker in (False, None, 1, 'true', 'closed', 'pending'):
            with self.subTest(marker=marker):
                invalid = deepcopy(payload)
                state = self.stock_state(invalid)
                wrapper, = state['findings']
                detail = wrapper['finding']
                if marker is None:
                    del detail['isNew']
                elif marker == 'closed':
                    wrapper['state'] = detail['state'] = 'resolved'
                elif marker == 'pending':
                    detail['pendingThreadAction'] = 'reopen'
                else:
                    detail['isNew'] = marker
                self.store_stock_state(invalid, state)
                for retained in ({}, history):
                    held = self.use_readback(invalid, criteria, **retained)
                    self.assertEqual((held['outcome'], held['record'], held['tip'], held['open_blockers']),
                                     ('incomplete', None, retained.get('history_tip', E.GENESIS),
                                      prior['open_blockers'] if retained else []))
                    self.assertFalse(held.get('provisional_blockers'))

    def test_unavailable_public_test_citation_is_provisional_not_a_settled_record(self):
        payload, criteria = self.publication_input('P2')
        self.public_citations(payload)
        blocker = self.use_readback(payload, criteria)
        self.assertEqual(blocker['outcome'], 'blocked')
        oid = payload['scope']['source_catalog']['head']['test_timer.py']
        for failure in (OSError, scope.ScopeError):
            with self.subTest(failure=failure):
                def unavailable(*args):
                    if args[-2:] == ('blob', oid):
                        raise failure('selected fixture unavailable')
                    return self.read(*args)
                held = self.use_readback(payload, criteria, git_reader=unavailable)
                self.assertEqual((held['outcome'], held['record'], held['tip'], held['open_blockers']),
                                 ('incomplete', None, E.GENESIS, []))
                self.assertEqual(held['provisional_blockers'], blocker['open_blockers'])
        def altered(*args):
            value = self.read(*args)
            return (b'X' + value[1:]) if args[-2:] == ('blob', oid) else value
        rejected = self.use_readback(payload, criteria, git_reader=altered)
        self.assertIsNone(rejected['record'])
        self.assertFalse(rejected.get('provisional_blockers'))
        self.assertEqual(self.use_readback(payload, criteria)['record'], blocker['record'])

    def test_public_fresh_findings_are_bounded_by_verified_result_count(self):
        clean, criteria = self.publication_input()
        self.public_citations(clean)
        settled = self.use_readback(clean, criteria)
        self.assertEqual(settled['outcome'], 'pass')
        retained = E.parse_json(settled['record'])['evidence']
        self.assertEqual(retained['extensions']['publication']['pass_completion']['result_counts'], [0, 0])

        payload, criteria = self.publication_input('P2')
        self.public_citations(payload)
        passes = payload['producer']['pass_completion']
        for count in (1, 2):
            with self.subTest(count=count):
                passes['candidates']['count'] = passes['validator']['count'] = count
                result = self.use_readback(payload, criteria)
                self.assertEqual((result['outcome'], len(result['open_blockers'])), ('blocked', 1))
                retained = E.parse_json(result['record'])['evidence']
                self.assertEqual(retained['extensions']['publication']['pass_completion']['result_counts'],
                                 [count, count])

        passes['candidates']['count'] = passes['validator']['count'] = 0
        held = self.use_readback(payload, criteria)
        self.assertEqual((held['outcome'], held['record'], held['tip'], held['open_blockers']),
                         ('incomplete', None, E.GENESIS, []))
        self.assertFalse(held.get('provisional_blockers'))

    def test_public_resolution_requires_retained_stock_publication(self):
        first, criteria = self.publication_input('P2')
        self.public_citations(first)
        prior = self.use_readback(first, criteria)
        self.assertEqual(prior['outcome'], 'blocked')
        current, criteria = self.publication_input(new_value=5, run=124)
        self.public_citations(current)
        history = dict(history=(prior['record'],), history_tip=prior['tip'])
        self.assertEqual(self.use_readback(current, criteria)['outcome'], 'pass')
        retained = self.use_readback(current, criteria, **history)
        self.assertEqual((retained['outcome'], retained['open_blockers']), ('blocked', prior['open_blockers']))
        finding, = prior['open_blockers']
        fix = dict(id=finding['finding']['id'], prior_sha256=finding['finding_sha256'],
                   head_sha=current['binding']['head_sha'], source_ref=current['summary']['html_url'],
                   evidence='The exact new source restores the verified timer limit.')
        held = self.use_readback(current, criteria, verified_resolutions=[fix], **history)
        self.assertEqual((held['outcome'], held['record'], held['tip'], held['open_blockers']),
                         ('incomplete', None, prior['tip'], prior['open_blockers']))

    def test_public_sticky_retains_open_with_or_without_original_inline(self):
        first, criteria = self.publication_input('P2')
        self.public_citations(first)
        one = self.use_readback(first, criteria)
        self.assertEqual(one['outcome'], 'blocked')
        root, = first['inline']
        inline_digest = {str(root['id']): E.digest(E.canonical(root))}
        self.assertEqual(E.parse_json(one['record'])['evidence']['extensions']['publication']['threads']['inline'],
                         inline_digest)
        second, criteria = self.sticky_followup(first, new_value=9)
        state = self.stock_state(second)
        older, = self.stock_state(first)['findings']
        older['threadId'] = 'PRRT_fixture'
        older['finding']['isNew'] = False
        state.update(reviewed=[first['binding']['head_sha'], second['binding']['head_sha']], findings=[older])
        second['reviews'] = deepcopy(first['reviews'])
        self.public_citations(second, state=state)
        history = (one['record'],)

        for inline in ([], [root]):
            with self.subTest(inline_present=bool(inline)):
                candidate = {**second, 'producer': deepcopy(second['producer']), 'inline': inline}
                self.attest_final(candidate)
                two = self.use_readback(candidate, criteria, history=history, history_tip=one['tip'])
                self.assertEqual(two['outcome'], 'blocked', two['reason'])
                self.assertEqual(two['open_blockers'], one['open_blockers'])
                record = E.parse_json(two['record'])
                self.assertEqual(record['previous'], one['tip'])
                self.assertEqual((record['findings'], record['applied_resolutions']), ([], []))
                proof = record['evidence']['extensions']['publication']['threads']
                self.assertEqual(proof, {'reviews': {}, 'inline': inline_digest if inline else {}})
                duplicate = self.use_readback(candidate, criteria, history=(*history, two['record']),
                                              history_tip=two['tip'])
                self.assertEqual((duplicate['outcome'], duplicate['record'], duplicate['tip'],
                                  duplicate['open_blockers']), ('duplicate', None, two['tip'], one['open_blockers']))

        # A later readback must use the true origin, even when the designated predecessor omitted the row.
        two = self.use_readback(second, criteria, history=history, history_tip=one['tip'])
        third, criteria = self.sticky_followup(second, new_value=8, run=125, minute=2)
        state = self.stock_state(third)
        older.update(thread='PRRT_fixture')
        older['finding']['threadId'] = 'PRRT_fixture'
        state.update(reviewed=[*self.stock_state(second)['reviewed'], third['binding']['head_sha']], findings=[older])
        third['inline'], third['reviews'] = deepcopy(first['inline']), deepcopy(first['reviews'])
        self.public_citations(third, state=state)
        three = self.use_readback(third, criteria, history=(*history, two['record']), history_tip=two['tip'])
        self.assertEqual(three['outcome'], 'blocked', three['reason'])
        self.assertEqual(three['open_blockers'], one['open_blockers'])
        self.assertEqual(E.parse_json(three['record'])['previous'], two['tip'])

    def test_public_sticky_counts_only_fresh_inline_with_retained_open(self):
        first, criteria = self.publication_input('P2')
        self.public_citations(first)
        one = self.use_readback(first, criteria)
        self.assertEqual(one['outcome'], 'blocked')
        second, criteria = self.sticky_followup(first, 'P1', new_value=9)
        self.public_citations(second)
        state = self.stock_state(second)
        fresh, = state['findings']
        previous_title = fresh['finding']['title']
        title = 'Cap the timeout before retrying'
        fresh['id'] = 'retry-timeout'
        fresh['finding'].update(id=fresh['id'], title=title)
        row, = second['inline']
        row['body'] = row['body'].replace(previous_title, title).replace('"id":"timeout"', '"id":"retry-timeout"')
        older, = self.stock_state(first)['findings']
        older['threadId'] = 'PRRT_fixture'
        older['finding']['isNew'] = False
        state.update(reviewed=[first['binding']['head_sha'], second['binding']['head_sha']], findings=[older, fresh])
        old_link = f"- `P2` [{older['finding']['title']}]({older['url']})"
        lines = second['summary']['body'].splitlines()
        second['summary']['body'] = '\n'.join([
            *lines[:2], '### 🟡 Changes recommended', r'Reviewed Review the timeout: timer.py:2, test\_timer.py:1.',
            '**2 open findings** · `P1: 1` · `P2: 1`', old_link, f"- `P1` [{title}]({fresh['url']}) · New",
            '<details>', '<summary>Still open from earlier reviews</summary>', old_link, '</details>',
            '<sub>Reply to a finding with a question, or comment `@droid fix` to apply valid fixes.</sub>', lines[-1],
        ])
        second['inline'].extend(first['inline'])
        second['reviews'].extend(first['reviews'])
        self.store_stock_state(second, state)
        two = self.use_readback(second, criteria, history=(one['record'],), history_tip=one['tip'])
        self.assertEqual(two['outcome'], 'blocked', two['reason'])
        self.assertIn(one['open_blockers'][0], two['open_blockers'])
        self.assertEqual(len(two['open_blockers']), 2)
        record = E.parse_json(two['record'])
        self.assertEqual([f['source_ref'] for f in record['findings']], [fresh['url']])
        proof = record['evidence']['extensions']['publication']
        self.assertEqual(proof['pass_completion']['result_counts'], [1, 1])
        self.assertEqual(set(proof['threads']['reviews']), {str(row['pull_request_review_id'])})
        self.assertEqual(set(proof['threads']['inline']), {str(r['id']) for r in second['inline']})

    def test_public_sticky_unchanged_resolved_inline_keeps_original_attribution(self):
        first, criteria = self.publication_input('P2')
        self.public_citations(first)
        one = self.use_readback(first, criteria)
        self.assertEqual(one['outcome'], 'blocked')
        original, = one['open_blockers']
        root, = first['inline']
        root_digest = {str(root['id']): E.digest(E.canonical(root))}
        proof = E.parse_json(one['record'])['evidence']['extensions']['publication']['threads']
        self.assertEqual(proof['inline'], root_digest)

        second, criteria = self.sticky_followup(first)
        state = self.stock_state(second)
        head = second['binding']['head_sha']
        older, = self.stock_state(first)['findings']
        older.update(state='resolved', threadId='PRRT_fixture')
        older['finding'].update(state='resolved', isNew=False, fixedIn=head, pendingThreadAction='resolve')
        state.update(reviewed=[first['binding']['head_sha'], head], findings=[older])
        second['reviews'] = deepcopy(first['reviews'])
        self.public_citations(second, state=state)
        fix = dict(id=original['finding']['id'], prior_sha256=original['finding_sha256'], head_sha=head,
                   source_ref=second['summary']['html_url'], evidence='The configured timer is now five seconds.')
        history = (one['record'],)
        two = self.use_readback(second, criteria, history=history, history_tip=one['tip'], verified_resolutions=[fix])
        self.assertEqual(two['outcome'], 'pass', two['reason'])
        missing_fix = {**second, 'producer': deepcopy(second['producer']), 'inline': [root]}
        self.attest_final(missing_fix)
        held = self.use_readback(missing_fix, criteria, history=history, history_tip=one['tip'])
        self.assertEqual((held['outcome'], held['record'], held['tip'], held['open_blockers']),
                         ('incomplete', None, one['tip'], one['open_blockers']))

        third, later_criteria = self.sticky_followup(second, run=125, minute=2, head_final_lf=False)
        state = self.stock_state(third)
        older = deepcopy(older)
        older['thread'] = older['finding']['threadId'] = 'PRRT_fixture'
        del older['finding']['pendingThreadAction']
        state.update(reviewed=[*self.stock_state(second)['reviewed'], third['binding']['head_sha']], findings=[older])
        third['reviews'] = deepcopy(first['reviews'])
        self.public_citations(third, state=state)
        for stage, payload, prepared, previous, prefix, fixes in (
            ('newly resolved', second, criteria, one, history, [fix]),
            ('previously resolved', third, later_criteria, two, (*history, two['record']), []),
        ):
            for inline in ([], [root]):
                with self.subTest(stage=stage, inline_present=bool(inline)):
                    observation = {**payload, 'producer': deepcopy(payload['producer']), 'inline': inline}
                    self.attest_final(observation)
                    result = self.use_readback(observation, prepared, history=prefix, history_tip=previous['tip'],
                                               verified_resolutions=fixes)
                    self.assertEqual(result['outcome'], 'pass', result['reason'])
                    self.assertEqual(result['open_blockers'], [])
                    record = E.parse_json(result['record'])
                    self.assertEqual((record['previous'], record['findings'], record['applied_resolutions']),
                                     (previous['tip'], [], fixes))
                    proof = record['evidence']['extensions']['publication']['threads']
                    self.assertEqual(proof, {'reviews': {}, 'inline': root_digest if inline else {}})
                    replay = self.use_readback(observation, prepared, history=(*prefix, result['record']),
                                               history_tip=result['tip'], verified_resolutions=fixes)
                    self.assertEqual((replay['outcome'], replay['record'], replay['tip'], replay['open_blockers']),
                                     ('duplicate', None, result['tip'], []))

    def test_public_sticky_resolution_keeps_the_origin_across_a_retained_open_head(self):
        first, criteria = self.publication_input('P2')
        self.public_citations(first)
        one = self.use_readback(first, criteria)
        self.assertEqual(one['outcome'], 'blocked')
        second, criteria = self.sticky_followup(first, new_value=9)
        state = self.stock_state(second)
        older, = self.stock_state(first)['findings']
        older['threadId'] = 'PRRT_fixture'
        older['finding']['isNew'] = False
        state.update(reviewed=[first['binding']['head_sha'], second['binding']['head_sha']], findings=[older])
        self.public_citations(second, state=state)
        two = self.use_readback(second, criteria, history=(one['record'],), history_tip=one['tip'])
        self.assertEqual(two['open_blockers'], one['open_blockers'])
        self.assertEqual(E.parse_json(two['record'])['findings'], [])
        third, criteria = self.sticky_followup(second, run=125, minute=2)
        state = self.stock_state(third)
        head = third['binding']['head_sha']
        older = deepcopy(older)
        older.update(state='resolved', thread='PRRT_fixture')
        older['finding'].update(state='resolved', fixedIn=head, threadId='PRRT_fixture')
        state.update(reviewed=[*self.stock_state(second)['reviewed'], head], findings=[older])
        self.public_citations(third, state=state)
        original, = one['open_blockers']
        fix = dict(id=original['finding']['id'], prior_sha256=original['finding_sha256'], head_sha=head,
                   source_ref=third['summary']['html_url'], evidence='Exact changed source sets the verified delay.')
        history = (one['record'], two['record'])
        three = self.use_readback(third, criteria, history=history, history_tip=two['tip'], verified_resolutions=[fix])
        self.assertEqual(three['outcome'], 'pass', three)
        self.assertEqual(E.parse_json(three['record'])['applied_resolutions'], [fix])
        self.assertEqual(E.parse_json(three['record'])['previous'], two['tip'])
        self.assertEqual((one['tip'], two['tip']), tuple(map(E.digest, history)))

        fourth, criteria = self.sticky_followup(third, new_value=10, run=126, minute=3)
        state = self.stock_state(fourth)
        state.update(reviewed=[*self.stock_state(third)['reviewed'], fourth['binding']['head_sha']],
                     findings=[older])
        self.public_citations(fourth, state=state)
        history += (three['record'],)
        four = self.use_readback(fourth, criteria, history=history, history_tip=three['tip'])
        self.assertEqual(four['outcome'], 'pass', four)
        self.assertEqual(E.parse_json(four['record'])['applied_resolutions'], [])
        older['finding']['fixedIn'] = second['binding']['head_sha']
        self.public_citations(fourth, state=state)
        refused = self.use_readback(fourth, criteria, history=history, history_tip=three['tip'])
        self.assertIsNone(refused['record'])
        self.assertEqual(refused['tip'], three['tip'])

        older['finding']['fixedIn'] = head
        prior_payload, prior_result = third, three
        for run, value in ((126, 10), (127, 11)):
            moved, criteria = self.sticky_followup(prior_payload, new_value=value, moved=True, run=run,
                                                   minute=run-123)
            older['finding']['line'] = 3
            root, = first['inline']
            moved['inline'] = [dict(root, line=3)]
            state = self.stock_state(moved)
            state.update(reviewed=[*self.stock_state(prior_payload)['reviewed'], moved['binding']['head_sha']],
                         findings=[older])
            self.public_citations(moved, state=state)
            observed = self.use_readback(moved, criteria, history=history, history_tip=prior_result['tip'])
            self.assertEqual(observed['outcome'], 'pass', observed)
            row = E.parse_json(observed['record'])
            self.assertEqual(row['applied_resolutions'], [])
            self.assertEqual(row['evidence']['extensions']['publication']['threads']['inline'],
                             {str(root['id']): E.digest(E.canonical(moved['inline'][0]))})
            history += (observed['record'],)
            prior_payload, prior_result = moved, observed

    def test_public_sticky_clean_predecessor_still_needs_authenticated_complete_history(self):
        first, criteria = self.publication_input()
        self.public_citations(first)
        one = self.use_readback(first, criteria)
        self.assertEqual(one['outcome'], 'pass', one)
        second, criteria = self.sticky_followup(first, new_value=9)
        state = self.stock_state(second)
        state['reviewed'] = [first['binding']['head_sha'], second['binding']['head_sha']]
        self.public_citations(second, state=state)
        two = self.use_readback(second, criteria, history=(one['record'],), history_tip=one['tip'])
        self.assertEqual(two['outcome'], 'pass', two)
        self.assertEqual(E.parse_json(two['record'])['previous'], one['tip'])
        self.assertIsNone(self.use_readback(second, criteria)['record'])

    def test_optional_annotation_preserves_only_corroborated_blockers(self):
        for priority in ('P0', 'P1', 'P2'):
            with self.subTest(priority=priority):
                payload, criteria = self.publication_input(priority, optional=True)
                verified = self.use_readback(payload, criteria)
                self.assertEqual((verified['outcome'], len(verified['open_blockers'])), ('blocked', 1))
                missing = deepcopy(payload)
                missing['summary']['body'] = missing['summary']['body'].replace('Factory evidence v1: ', 'Prose: ')
                self.attest_final(missing)
                partial = self.use_readback(missing, criteria)
                self.assertEqual((partial['outcome'], len(partial['open_blockers'])), ('incomplete', 1))
                clean, current_policy = self.publication_input(new_value=5, run=124)
                held = self.use_readback(clean, current_policy, history=(partial['record'],), history_tip=partial['tip'])
                self.assertEqual((held['outcome'], len(held['open_blockers'])), ('blocked', 1))
                payload['inline'][0]['line'] = 1
                invalid = self.use_readback(payload, criteria)
                self.assertEqual((invalid['outcome'], invalid['open_blockers']), ('incomplete', []))

    def test_p3_same_root_deduplicates_but_opaque_id_alone_does_not_rebind(self):
        original, criteria = self.publication_input('P3')
        result = self.use_readback(original, criteria)
        self.assertEqual((result['outcome'], len(result['p3_history'])), ('pass', 1))
        repeated = self.use_readback(original, criteria, history=(result['record'],), history_tip=result['tip'])
        self.assertEqual((repeated['outcome'], len(repeated['p3_history']), repeated['record']), ('duplicate', 1, None))
        same_blob, current = self.publication_input('P3', run=124, comment=17)
        self.assertNotEqual(original['binding']['head_sha'], same_blob['binding']['head_sha'])
        history = dict(history=(result['record'],), history_tip=result['tip'])
        verified = self.use_readback(same_blob, current, **history)
        self.assertEqual((verified['outcome'], len(verified['p3_history'])), ('pass', 1))
        self.assertEqual(result['p3_history'][0]['finding']['id'], verified['p3_history'][0]['finding']['id'])
        self.assertTrue(verified['p3_history'][0]['finding']['source_ref'].endswith('#discussion_r17'))
        first_function, criteria = self.publication_input('P3', function='upload', run=125, comment=19)
        last_function, current = self.publication_input('P3', function='download', run=126, comment=21)
        first = self.use_readback(first_function, criteria)
        kept_both = self.use_readback(last_function, current, history=(first['record'],), history_tip=first['tip'])
        self.assertEqual((kept_both['outcome'], len(kept_both['p3_history'])), ('pass', 2))
        self.assertNotIn('p3', kept_both)
        self.assertNotIn('issues', kept_both)

    def test_priorities_and_unsupported_locus(self):
        for priority in publication.PRIORITY:
            with self.subTest(priority=priority):
                payload, criteria = self.publication_input(priority)
                result = E.evaluate(publication.project(**payload), **criteria)
                self.assertEqual(result['outcome'], 'pass' if priority == 'P3' else 'blocked')
                payload['inline'][0]['line'] = 1
                broken = E.evaluate(publication.project(**payload), **criteria)
                self.assertEqual((broken['outcome'], broken['open_blockers']), ('incomplete', []))

    def test_missing_scope_and_provider_revision_hold(self):
        payload, criteria = self.publication_input()
        for field in ('diff_sha256', 'merge_base_sha', 'action_sha'):
            tampered = deepcopy(payload)
            tampered['producer'][field] = '0' * 40
            with self.assertRaisesRegex(scope.ScopeError, 'exact protected'):
                publication.project(**tampered)
        payload['files'][0]['patch'] = '@@ -1,1 +1,1 @@\n '+payload['source']('base', 'timer.py').splitlines()[0]
        payload['files'][0].update(additions=0, deletions=0, changes=0)
        self.assertEqual(E.evaluate(publication.project(**payload), **criteria)['outcome'], 'incomplete')

    def use_readback(self, payload, criteria, *, git_reader=None, **kwargs):
        review = {key: value for key, value in payload.items() if key not in ('scope', 'source')}
        evaluator = {key: value for key, value in criteria.items() if key not in ('expected', 'inventory')}
        return readback.evaluate(git_reader or self.read, git_unavailable=local.CaptureError,
                                 **review, **dict(evaluator, **kwargs))

    def sticky_followup(self, previous, priority=None, new_value=5, *, run=124, minute=1, **options):
        current, criteria = self.publication_input(priority, new_value=new_value, run=run, comment=15, **options)
        earlier, later = f'T12:{minute-1:02}:', f'T12:{minute:02}:'
        for row in (current['producer'], current['producer']['terminal'], current['summary'],
                    *current['reviews'], *current['inline']):
            for field in ('started_at', 'completed_at', 'created_at', 'updated_at', 'submitted_at'):
                if field in row:
                    row[field] = row[field].replace('T12:00:', later)
        for phase in ('candidates', 'validator'):
            result = current['producer']['pass_completion'][phase]
            result['at'] = result['at'].replace('T12:00:', later)
        criteria['now'] = criteria['now'].replace('T12:00:', later)
        current['summary']['created_at'] = previous['summary']['created_at']
        current['producer']['sticky_update'] = dict(
            binding=deepcopy(current['binding']), observed_before=f'2026-12-16{earlier}40Z',
            previous=[deepcopy(previous['summary'])], current=[deepcopy(current['summary'])])
        self.attest_final(current)
        return current, criteria

    def test_authenticated_sticky_update_preserves_creation_and_can_close_old_blocker(self):
        first, first_criteria = self.publication_input('P1')
        prior = self.use_readback(first, first_criteria)
        self.assertEqual(prior['outcome'], 'blocked')
        current, criteria = self.sticky_followup(first)
        self.assertNotEqual(first['binding']['head_sha'], current['binding']['head_sha'])
        self.assertEqual(first['summary']['id'], current['summary']['id'])
        history = dict(history=(prior['record'],), history_tip=prior['tip'])
        self.assertEqual(self.use_readback(current, criteria, **history)['outcome'], 'blocked')
        finding, = prior['open_blockers']
        fix = dict(id=finding['finding']['id'], prior_sha256=finding['finding_sha256'],
                   head_sha=current['binding']['head_sha'], source_ref=current['summary']['html_url'],
                   evidence='The exact new source restores the verified timer limit.')
        self.assertEqual(self.use_readback(current, criteria, verified_resolutions=[fix], **history)['outcome'],
                         'pass')
        projection = E.parse_json(publication.project(**current))
        meta = projection['extensions']['publication']
        self.assertEqual(meta['sticky_origin']['body_sha256'], E.digest(first['summary']['body'].encode()))
        self.assertEqual(meta['created_at'], first['summary']['created_at'])
        self.assertEqual(meta['updated_at'], current['summary']['updated_at'])
        self.assertEqual(projection['completed_at'], current['producer']['completed_at'])
        current['producer']['terminal']['conclusion'] = 'cancelled'
        held = self.use_readback(current, criteria, verified_resolutions=[fix], **history)
        self.assertEqual((held['outcome'], len(held['open_blockers'])), ('incomplete', 1))
        adverse, adverse_criteria = self.sticky_followup(first, 'P2')
        adverse['producer']['terminal']['conclusion'] = 'failure'
        held = self.use_readback(adverse, adverse_criteria)
        self.assertEqual((held['outcome'], len(held['open_blockers'])), ('incomplete', 1))

    def test_successor_keeps_legacy_blocker_history_without_rewriting_it(self):
        first, criteria = self.publication_input('P1')
        original = E.parse_json(publication.project(**first))
        ext = original['extensions']['publication']
        del ext['configured_scope_sha256'], ext['pass_completion']
        plan = first['scope']
        ext['review_input_sha256'] = E.digest(E.canonical(dict(
            binding=first['binding'], merge_base_sha=plan['merge_base_sha'], diff_sha256=plan['diff_sha256'],
            source_catalog_sha256=E.digest(E.canonical(plan['source_catalog'])),
            brief_sha256=E.digest(first['brief_text'].encode()), material_sha256=E.digest(E.canonical(first['material'])))))
        raw = E.canonical(original)
        self.assertEqual(E.digest(raw), '03fb7c0f55ebdc762fb9536325411fb3e956d6ee26e5fd60d374fdb14ffff7b5')
        prior = E.evaluate(raw, **criteria)
        self.assertEqual((prior['outcome'], prior['tip']),
                         ('blocked', 'f5babb74d0dbed87e8b7e129e4e76530781c3b1e5e6cd61b51b8ccdf1bb21833'))
        clean, criteria = self.sticky_followup(first)
        history = dict(history=[prior['record']], history_tip=prior['tip'])
        self.assertEqual(self.use_readback(clean, criteria, **history)['outcome'], 'blocked')
        finding, = prior['open_blockers']
        fix = dict(id=finding['finding']['id'], prior_sha256=finding['finding_sha256'],
                   head_sha=clean['binding']['head_sha'], source_ref=clean['summary']['html_url'],
                   evidence='The exact new source restores the verified timer limit.')
        missing = deepcopy(clean)
        del missing['producer']['pass_completion']['validator']
        held = self.use_readback(missing, criteria, verified_resolutions=[fix], **history)
        self.assertEqual((held['outcome'], held['open_blockers']), ('incomplete', prior['open_blockers']))
        result = self.use_readback(clean, criteria, verified_resolutions=[fix], **history)
        self.assertEqual((result['outcome'], result['open_blockers']), ('pass', []))
        self.assertEqual(E.parse_json(result['record'])['previous'], prior['tip'])

    def canary_observation(self, original):
        repo = 'KleinPerkins/kp-pr-bot-canary'
        payload = E.parse_json(E.canonical({k: v for k, v in original.items() if k != 'source'})
                               .replace(b'Example/product', repo.encode()))
        payload['source'] = original['source']
        binding, producer = payload['binding'], payload['producer']
        binding.update(repository_id=1297059298, workflow_ref=f'{repo}/.github/workflows/native-review.yml@refs/heads/main')
        for row in (producer, producer['threads'], producer['pass_completion'], producer.get('sticky_update')):
            if row is not None:
                row['binding'] = deepcopy(binding)
        end = producer['completed_at'][:-3]
        producer['terminal'] = dict(binding=deepcopy(binding), status='completed', conclusion='success',
                                    schema='canary-same-attempt-success-observation/v1',
                                    receipt_observed_at=end+'05Z', carrier_closed_at=end+'06Z',
                                    attempt_success_observed_at=end+'07Z', original_sha256='f'*64)
        self.attest_final(payload)
        return payload

    def stock_state(self, payload):
        return publication.marker(payload['summary']['body'].splitlines()[1], 'droid-review-state:v1')

    def store_stock_state(self, payload, state):
        summary = payload['summary']
        lines = summary['body'].splitlines(keepends=True)
        lines[1] = '<!-- droid-review-state:v1 ' + E.canonical(state).decode() + ' -->\n'
        summary['body'] = ''.join(lines)
        if 'sticky_update' in payload['producer']:
            payload['producer']['sticky_update']['current'] = [deepcopy(summary)]
        self.attest_final(payload)

    def retain_stock_fix(self, current, prior):
        state = self.stock_state(current)
        head = current['binding']['head_sha']
        state['reviewed'] = [prior['binding']['head_sha'], head]
        older, = self.stock_state(prior)['findings']
        older.update(state='resolved', threadId='PRRT_fixture')
        older['finding'].update(state='resolved', fixedIn=head, isNew=False)
        state['findings'].append(older)
        self.store_stock_state(current, state)

    def test_canary_success_observation_preserves_blocker_and_requires_exact_fresh_clean(self):
        original, criteria = self.publication_input('P1')
        first = self.canary_observation(original)
        self.assertEqual(self.use_readback(first, criteria)['outcome'], 'incomplete')
        prior = self.use_readback(first, criteria, attempt_observation=True)
        self.assertEqual(prior['outcome'], 'blocked')
        current, criteria = self.sticky_followup(original)
        clean = self.canary_observation(current)
        self.assertNotEqual(first['binding']['head_sha'], clean['binding']['head_sha'])
        history = dict(history=[prior['record']], history_tip=prior['tip'], attempt_observation=True)
        self.assertEqual(self.use_readback(clean, criteria, **history)['outcome'], 'blocked')
        finding, = prior['open_blockers']
        fix = dict(id=finding['finding']['id'], prior_sha256=finding['finding_sha256'],
                   head_sha=clean['binding']['head_sha'], source_ref=clean['summary']['html_url'],
                   evidence='The exact new source restores the verified timer limit.')
        opts = dict(history, verified_resolutions=[fix])
        self.retain_stock_fix(clean, first)
        passed = self.use_readback(clean, criteria, **opts)
        self.assertEqual((passed['outcome'], passed['open_blockers']), ('pass', []))
        stored = E.parse_json(passed['record'])
        data = stored['evidence']
        self.assertEqual(stored['previous'], prior['tip'])
        self.assertEqual(data['completed_at'], clean['producer']['completed_at'])
        self.assertEqual(data['binding'], clean['binding'])
        publication_data = data['extensions']['publication']
        self.assertEqual(publication_data['body_sha256'], E.digest(clean['summary']['body'].encode()))
        self.assertEqual(publication_data['updated_at'], clean['summary']['updated_at'])
        terminal = clean['producer']['terminal']
        self.assertEqual(publication_data['same_attempt_success_observation'],
                         {k: v for k, v in terminal.items() if k not in ('binding', 'status', 'conclusion')})

        bad = {
            'absent': None,
            'missing carrier': {k: v for k, v in terminal.items() if k != 'carrier_closed_at'},
            'untrusted receipt digest': dict(terminal, original_sha256='bad'),
            'legacy finish is not observation': dict(binding=clean['binding'], status='completed',
                                                    conclusion='success', completed_at=clean['producer']['completed_at']),
            'contradictory finish': dict(terminal, completed_at=clean['producer']['completed_at']),
            'failed': dict(terminal, conclusion='failure'),
            'ongoing': dict(terminal, status='in_progress'),
            'wrong attempt': dict(terminal, binding=dict(clean['binding'], run_attempt=2)),
            'wrong run': dict(terminal, binding=dict(clean['binding'], run_id=123)),
            'wrong revision': dict(terminal, binding=dict(clean['binding'], head_sha=first['binding']['head_sha'])),
            'before carrier': dict(terminal, attempt_success_observed_at=terminal['receipt_observed_at']),
            'future': dict(terminal, attempt_success_observed_at='2026-12-16T12:01:11Z'),
        }

        def held(payload, clock=criteria['now']):
            result = self.use_readback(payload, criteria, now=clock, **opts)
            self.assertIn(result['outcome'], ('incomplete', 'invalid'))
            self.assertEqual((result['record'], result['tip'], result['open_blockers']),
                             (None, prior['tip'], prior['open_blockers']))

        for label, observed in bad.items():
            with self.subTest(label=label):
                payload = deepcopy(clean)
                payload['producer']['terminal'] = observed
                held(payload)
        for key in ('publication_final', 'threads'):
            with self.subTest(missing=key):
                payload = deepcopy(clean)
                del payload['producer'][key]
                held(payload)
        held(clean, '2026-12-16T13:01:02Z')
        foreign = deepcopy(current)
        foreign['producer']['terminal'] = dict(terminal, binding=foreign['binding'])
        self.assertEqual(self.use_readback(foreign, criteria, attempt_observation=True)['outcome'], 'incomplete')

    def test_stock_resolution_requires_original_predecessor_and_exact_resolved_wrapper(self):
        first, criteria = self.publication_input('P1')
        prior = self.use_readback(first, criteria)
        old, = prior['open_blockers']
        clean, criteria = self.sticky_followup(first)
        self.retain_stock_fix(clean, first)
        fix = dict(id=old['finding']['id'], prior_sha256=old['finding_sha256'],
                   head_sha=clean['binding']['head_sha'], source_ref=clean['summary']['html_url'],
                   evidence='The exact source restores the verified timer limit.')
        opts = dict(history=[prior['record']], history_tip=prior['tip'], verified_resolutions=[fix])
        self.assertEqual(self.use_readback(clean, criteria, **opts)['outcome'], 'pass')
        for field in ('foreign head', 'missing wrapper', 'changed comment', 'changed prior bytes', 'changed body',
                      'wrong fixed head', 'duplicate', 'still open', 'pending resolution', 'unverified fix',
                      'missing thread node', 'malformed thread node'):
            with self.subTest(field=field):
                checked = deepcopy(clean)
                state = self.stock_state(checked)
                wrapper, = state['findings']
                opts_for_case = dict(opts)
                if field == 'foreign head':
                    state['reviewed'][0] = '0' * 40
                if field == 'missing wrapper':
                    state['findings'].clear()
                if field == 'changed comment':
                    wrapper['commentId'] += 100
                if field == 'changed prior bytes':
                    checked['producer']['sticky_update']['previous'][0]['body'] += '\n'
                if field == 'changed body':
                    wrapper['finding']['body'] += ' Different finding.'
                if field == 'wrong fixed head':
                    wrapper['finding']['fixedIn'] = first['binding']['head_sha']
                if field == 'duplicate':
                    state['findings'].append(deepcopy(wrapper))
                if field == 'still open':
                    wrapper['state'] = wrapper['finding']['state'] = 'open'
                if field == 'pending resolution':
                    wrapper['finding']['pendingThreadAction'] = 'resolve'
                if field == 'unverified fix':
                    opts_for_case['verified_resolutions'] = [dict(fix, prior_sha256='0' * 64)]
                if field == 'missing thread node':
                    del wrapper['threadId']
                if field == 'malformed thread node':
                    wrapper['threadId'] = 'inert malformed thread node'
                self.store_stock_state(checked, state)
                held = self.use_readback(checked, criteria, **opts_for_case)
                self.assertEqual((held['outcome'], held['record'], held['tip'], held['open_blockers']),
                                 ('incomplete', None, prior['tip'], prior['open_blockers']))

        earlier, criteria = self.publication_input('P1')
        earlier_state = self.stock_state(earlier)
        earlier_state['findings'][0]['threadId'] = 'PRRT_original'
        self.store_stock_state(earlier, earlier_state)
        retained = self.use_readback(earlier, criteria)
        self.assertEqual(retained['outcome'], 'blocked')
        followup, criteria = self.sticky_followup(earlier)
        self.retain_stock_fix(followup, earlier)
        finding, = retained['open_blockers']
        confirmed = dict(fix, id=finding['finding']['id'], prior_sha256=finding['finding_sha256'],
                         head_sha=followup['binding']['head_sha'])
        options = dict(history=[retained['record']], history_tip=retained['tip'], verified_resolutions=[confirmed])
        self.assertEqual(self.use_readback(followup, criteria, **options)['outcome'], 'incomplete')
        retained_state = self.stock_state(followup)
        retained_state['findings'][0]['threadId'] = 'PRRT_original'
        self.store_stock_state(followup, retained_state)
        self.assertEqual(self.use_readback(followup, criteria, **options)['outcome'], 'pass')

    def stock_resolution_fixture(self, *, first_line=False):
        first, criteria = self.publication_input('P1', first_line=first_line)
        prior = self.use_readback(first, criteria)
        self.assertEqual(prior['outcome'], 'blocked')
        followup, criteria = self.sticky_followup(first, first_line=first_line)
        self.retain_stock_fix(followup, first)
        finding, = prior['open_blockers']
        fix = dict(id=finding['finding']['id'], prior_sha256=finding['finding_sha256'],
                   head_sha=followup['binding']['head_sha'], source_ref=followup['summary']['html_url'],
                   evidence='The immutable changed line restores the verified timer limit.')
        return prior, followup, criteria, fix

    def test_retained_stock_resolution_replay_uses_original_predecessor(self):
        prior, followup, criteria, fix = self.stock_resolution_fixture()
        before = (prior['record'],)
        accepted = self.use_readback(followup, criteria, history=before, history_tip=prior['tip'],
                                     verified_resolutions=[fix])
        self.assertEqual(accepted['outcome'], 'pass')
        self.assertEqual(E.parse_json(accepted['record'])['applied_resolutions'], [fix])
        records = (*before, accepted['record'])
        supplied = dict(history=records, history_tip=accepted['tip'], verified_resolutions=[fix])
        repeated = self.use_readback(followup, criteria, **supplied)
        self.assertEqual((repeated['outcome'], repeated['record'], repeated['tip'], repeated['open_blockers']),
                         ('duplicate', None, accepted['tip'], []))
        changed = deepcopy(followup)
        changed['summary']['body'] = changed['summary']['body'].replace(
            '\n<!-- droid-review-completed:', '\n\n<!-- droid-review-completed:')
        self.store_stock_state(changed, self.stock_state(changed))
        # The changed exact publication remains valid on its own, but is not the retained attempt.
        fresh = self.use_readback(changed, criteria, **dict(supplied, history=before, history_tip=prior['tip']))
        self.assertEqual(fresh['outcome'], 'pass')
        self.assertNotEqual(fresh['record'], accepted['record'])
        rejected = self.use_readback(changed, criteria, **supplied)
        self.assertEqual((rejected['outcome'], rejected['record'], rejected['tip'], rejected['open_blockers']),
                         ('invalid', None, accepted['tip'], []))
        missing_fix = self.use_readback(followup, criteria, **dict(supplied, verified_resolutions=[]))
        self.assertEqual((missing_fix['outcome'], missing_fix['record'], missing_fix['tip']),
                         ('invalid', None, accepted['tip']))

        newest, newest_criteria = self.publication_input('P2', run=125, comment=17, new_value=6)
        later = self.use_readback(newest, newest_criteria, history=records, history_tip=accepted['tip'])
        self.assertEqual(later['outcome'], 'blocked')
        extended = self.use_readback(followup, criteria, **dict(
            supplied, history=(*records, later['record']), history_tip=later['tip']))
        self.assertEqual((extended['outcome'], extended['record'], extended['tip'], extended['open_blockers']),
                         ('duplicate', None, later['tip'], later['open_blockers']))

    def test_stock_resolution_preserves_immutable_field_types(self):
        prior, followup, criteria, fix = self.stock_resolution_fixture(first_line=True)
        supplied = dict(history=(prior['record'],), history_tip=prior['tip'], verified_resolutions=[fix])
        self.assertEqual(self.use_readback(followup, criteria, **supplied)['outcome'], 'pass')
        for level, key, convert in (('wrapper', 'commentId', float), ('wrapper', 'thread', float),
                                    ('finding', 'threadId', float), ('finding', 'line', bool)):
            with self.subTest(level=level, field=key):
                changed = deepcopy(followup)
                state = self.stock_state(changed)
                wrapper, = state['findings']
                fields = wrapper if level == 'wrapper' else wrapper['finding']
                original = fields[key]
                self.assertIs(type(original), int)
                if key == 'line':
                    self.assertEqual(original, 1)
                fields[key] = convert(original)
                self.store_stock_state(changed, state)
                held = self.use_readback(changed, criteria, **supplied)
                self.assertEqual((held['outcome'], held['record'], held['tip'], held['open_blockers']),
                                 ('incomplete', None, prior['tip'], prior['open_blockers']))

    def test_sticky_update_holds_without_unique_exact_independent_attribution(self):
        previous, first_criteria = self.publication_input('P1')
        older = self.use_readback(previous, first_criteria)
        history = dict(history=(older['record'],), history_tip=older['tip'])
        current, criteria = self.sticky_followup(previous)
        self.assertEqual(self.use_readback(current, criteria)['outcome'], 'pass')
        for case in ('missing', 'foreign-pr', 'foreign-bot', 'foreign-id', 'foreign-attempt',
                     'competing-previous', 'competing-current', 'late-observation',
                     'stale-update', 'future-update', 'stale-marker', 'mixed-markers',
                     'unobserved-current-body'):
            with self.subTest(case=case):
                changed = deepcopy(current)
                witness = changed['producer']['sticky_update']
                prior = witness['previous'][0]
                summary = changed['summary']
                if case == 'missing':
                    del changed['producer']['sticky_update']
                elif case == 'foreign-pr':
                    prior['issue_url'] = prior['issue_url'].removesuffix('4') + '5'
                elif case == 'foreign-bot':
                    prior['user']['id'] += 1
                elif case == 'foreign-id':
                    prior['id'] += 1
                elif case == 'foreign-attempt':
                    witness['binding']['run_id'] -= 1
                elif case == 'competing-previous':
                    witness['previous'].append(dict(prior, id=11))
                elif case == 'competing-current':
                    witness['current'].append(dict(summary, id=11))
                elif case == 'late-observation':
                    witness['observed_before'] = changed['producer']['started_at']
                elif case in ('stale-update', 'future-update'):
                    summary['updated_at'] = ('2026-12-16T12:01:00Z' if case == 'stale-update'
                                             else '2026-12-16T12:01:04Z')
                    witness['current'] = [deepcopy(summary)]
                elif case in ('stale-marker', 'mixed-markers'):
                    earlier = prior['body'].splitlines()[-1]
                    lines = summary['body'].splitlines()
                    lines = lines[:-1] + [earlier] + (lines[-1:] if case == 'mixed-markers' else [])
                    summary['body'] = '\n'.join(lines)
                    witness['current'] = [deepcopy(summary)]
                else:
                    witness['current'][0]['body'] = prior['body']
                self.attest_attribution_case(changed)
                if case in ('stale-update', 'future-update', 'stale-marker', 'mixed-markers'):
                    limitation = 'summary is not the exact current producer publication'
                elif case == 'missing':
                    limitation = 'missing independently observed sticky selection'
                elif case in ('foreign-pr', 'foreign-bot', 'foreign-id', 'late-observation'):
                    limitation = 'previous sticky identity or observation differs'
                else:
                    limitation = 'sticky selection is ambiguous or is not bound to the exact attempt'
                with self.assertRaisesRegex(scope.ScopeError, limitation):
                    publication.project(**changed)
                held = self.use_readback(changed, criteria, **history)
                self.assertEqual((held['outcome'], held['record'], held['tip'], held['open_blockers']),
                                 ('incomplete', None, older['tip'], older['open_blockers']))

    def assert_thread_attribution_hold(self, payload, *, assigned_extra=False, **history):
        self.attest_attribution_case(payload)
        prior = readback.prior_threads(payload['producer'], history.get('history', ()),
                                       history.get('history_tip', E.GENESIS), payload['binding'])
        projected = E.parse_json(publication.project(**payload, prior_history=prior))
        limitation = ('Current publication contains unaccounted inline or parent reviews.' if assigned_extra else
                      'Review threads are missing exact attempt attribution or conflict with independent history.')
        self.assertIn(limitation, projected['coverage']['limitations'])
        self.assertIsNone(projected['extensions']['publication']['final_observation_sha256'])

    def test_current_threads_require_full_assignment_and_preserve_attributed_blockers(self):
        payload, criteria = self.publication_input('P2')
        original = deepcopy(payload['producer']['threads'])
        for field, value in (('base_sha', '0'*40), ('policy_sha256', '0'*64), ('run_id', 999), ('run_attempt', 2)):
            with self.subTest(field=field):
                changed = deepcopy(payload)
                changed['producer']['threads'] = dict(original, binding=dict(original['binding'], **{field: value}))
                self.assert_thread_attribution_hold(changed)
                result = self.use_readback(changed, criteria)
                self.assertEqual((result['outcome'], result['open_blockers']), ('incomplete', []))
        payload['reviews'].append(dict(payload['reviews'][0], id=99))
        self.assert_thread_attribution_hold(payload)
        retained = self.use_readback(payload, criteria)
        self.assertEqual((retained['outcome'], retained['record'], len(retained['provisional_blockers'])),
                         ('incomplete', None, 1))

    def test_same_head_prior_threads_are_retired_only_with_exact_finalized_history(self):
        first, first_criteria = self.publication_input('P2')
        older = self.use_readback(first, first_criteria)
        self.assertEqual(older['outcome'], 'blocked')
        current, criteria = self.sticky_followup(first, new_value=10, same_head_new_base=True)
        self.assertEqual(first['binding']['head_sha'], current['binding']['head_sha'])
        self.assertNotEqual(first['binding']['base_sha'], current['binding']['base_sha'])
        self.assertNotEqual(first['binding']['policy_sha256'], current['binding']['policy_sha256'])
        current['reviews'] = deepcopy(first['reviews'])
        current['inline'] = deepcopy(first['inline'])
        threads = current['producer']['threads']
        threads['prior'] = [dict(binding=deepcopy(first['binding']), completed_at=first['producer']['completed_at'],
                                 reviews=deepcopy(first['reviews']), inline=deepcopy(first['inline']))]
        self.attest_final(current)
        history = dict(history=(older['record'],), history_tip=older['tip'])
        selected = self.use_readback(current, criteria, **history)
        self.assertEqual((selected['outcome'], selected['open_blockers']), ('blocked', older['open_blockers']))
        self.assertEqual(E.parse_json(selected['record'])['evidence']['coverage']['state'], 'complete')
        for case in ('wrong-base', 'edited-prior', 'missing-prior', 'competing-new'):
            with self.subTest(case=case):
                changed = deepcopy(current)
                witness = changed['producer']['threads']['prior'][0]
                if case == 'wrong-base':
                    witness['binding']['base_sha'] = witness['binding']['workflow_sha'] = '0'*40
                elif case == 'edited-prior':
                    for row in (witness['inline'][0], changed['inline'][0]):
                        row['body'] += '\nChanged after first review.'
                elif case == 'missing-prior':
                    changed['producer']['threads']['prior'] = []
                else:
                    changed['reviews'].append(dict(changed['reviews'][0], id=99,
                                                   submitted_at=current['producer']['started_at']))
                    changed['producer']['threads']['reviews'] = [99]
                self.assert_thread_attribution_hold(changed, assigned_extra=case == 'competing-new', **history)
                result = self.use_readback(changed, criteria, **history)
                self.assertEqual((result['outcome'], result['record'], result['tip'], result['open_blockers']),
                                 ('incomplete', None, older['tip'], older['open_blockers']))
        with self.subTest(case='no retained history'):
            projected = E.parse_json(publication.project(**current))
            self.assertIn('Review threads are missing exact attempt attribution or conflict with independent history.',
                          projected['coverage']['limitations'])
            self.assertEqual(self.use_readback(current, criteria)['outcome'], 'incomplete')

    def test_provisional_result_does_not_reserve_attempt_or_replace_finalized_record(self):
        payload, criteria = self.publication_input()
        terminal = payload['producer']['terminal']
        terminal['status'] = 'in_progress'
        preview = self.use_readback(payload, criteria)
        self.assertEqual((preview['outcome'], preview['record'], preview['tip']), ('incomplete', None, E.GENESIS))
        terminal['status'] = 'completed'
        complete = self.use_readback(payload, criteria, history_tip=preview['tip'])
        self.assertEqual(complete['outcome'], 'pass')
        history = dict(history=(complete['record'],), history_tip=complete['tip'])
        self.assertEqual(self.use_readback(payload, criteria, **history)['outcome'], 'duplicate')
        terminal['conclusion'] = 'failure'
        conflict = self.use_readback(payload, criteria, **history)
        self.assertEqual((conflict['outcome'], conflict['record'], conflict['tip']),
                         ('invalid', None, complete['tip']))
        failed = self.use_readback(payload, criteria)
        self.assertEqual(failed['outcome'], 'incomplete')
        self.assertIsNotNone(failed['record'])
        terminal['conclusion'] = 'success'
        conflict = self.use_readback(payload, criteria, history=(failed['record'],), history_tip=failed['tip'])
        self.assertEqual((conflict['outcome'], conflict['record'], conflict['tip']), ('invalid', None, failed['tip']))

    def test_terminal_success_with_unsettled_publication_does_not_consume_attempt(self):
        full, criteria = self.publication_input()
        for case in ('no-receipt', 'foreign-receipt', 'missing-thread-selection', 'missing-files',
                     'missing-patch', 'missing-material-source'):
            with self.subTest(case=case):
                delayed = deepcopy(full)
                reader = self.read
                if case == 'no-receipt':
                    del delayed['producer']['publication_final']
                elif case == 'foreign-receipt':
                    delayed['producer']['publication_final']['binding']['base_sha'] = '0'*40
                elif case == 'missing-thread-selection':
                    del delayed['producer']['threads']
                    self.attest_final(delayed)
                elif case == 'missing-files':
                    delayed['files'] = []
                    self.attest_final(delayed)
                elif case == 'missing-patch':
                    del delayed['files'][0]['patch']
                    self.attest_final(delayed)
                else:
                    absent = full['scope']['source_catalog']['head']['test_timer.py']

                    def reader(*args):
                        if args[-3:] == ('cat-file', 'blob', absent):
                            raise scope.ScopeError('Unchanged test source is not yet observed.')
                        return self.read(*args)
                pending = self.use_readback(delayed, criteria, git_reader=reader)
                self.assertEqual((pending['outcome'], pending['record'], pending['tip']),
                                 ('incomplete', None, E.GENESIS))
                self.assertEqual(self.use_readback(full, criteria, history_tip=pending['tip'])['outcome'], 'pass')

    def test_delayed_inline_and_unsettled_terminal_failure_preserve_independently_supported_blockers(self):
        older_payload, older_criteria = self.publication_input('P1')
        older = self.use_readback(older_payload, older_criteria)
        full, criteria = self.sticky_followup(older_payload, 'P2')
        history = dict(history=(older['record'],), history_tip=older['tip'])
        delayed = deepcopy(full)
        delayed['inline'] = []
        self.attest_final(delayed)
        lost = self.use_readback(delayed, criteria, **history)
        self.assertEqual((lost['outcome'], lost['record'], lost['tip'], lost['open_blockers']),
                         ('incomplete', None, older['tip'], older['open_blockers']))

        failed = deepcopy(full)
        failed['producer']['terminal']['conclusion'] = 'failure'
        final_receipt = failed['producer'].pop('publication_final')
        preview = self.use_readback(failed, criteria, **history)
        self.assertEqual((preview['outcome'], preview['record'], preview['tip'], preview['open_blockers']),
                         ('incomplete', None, older['tip'], older['open_blockers']))
        self.assertEqual([r['finding']['priority'] for r in preview['provisional_blockers']], ['P2'])

        complete = self.use_readback(full, criteria, **history)
        self.assertEqual((complete['outcome'], len(complete['open_blockers'])), ('blocked', 2))
        committed = dict(history=(older['record'], complete['record']), history_tip=complete['tip'])
        unverified = self.use_readback(failed, criteria, **committed)
        self.assertEqual((unverified['outcome'], unverified['record'], unverified['open_blockers']),
                         ('incomplete', None, complete['open_blockers']))
        failed['producer']['publication_final'] = final_receipt
        failure = self.use_readback(failed, criteria, **history)
        self.assertIsNotNone(failure['record'])
        self.assertEqual((failure['outcome'], len(failure['open_blockers'])), ('incomplete', 2))
        conflicting = self.use_readback(failed, criteria, **committed)
        self.assertEqual((conflicting['outcome'], conflicting['record'], conflicting['tip']),
                         ('invalid', None, complete['tip']))

    def test_provisional_blockers_are_visible_without_replacing_retained_history(self):
        first, first_criteria = self.publication_input('P1')
        older = self.use_readback(first, first_criteria)
        current, criteria = self.sticky_followup(first, 'P2')
        current['producer'].pop('terminal')
        observed = self.use_readback(current, criteria, history=(older['record'],), history_tip=older['tip'])
        self.assertEqual((observed['outcome'], observed['record'], observed['tip'], observed['open_blockers']),
                         ('incomplete', None, older['tip'], older['open_blockers']))
        self.assertEqual([r['finding']['priority'] for r in observed['provisional_blockers']], ['P2'])

    def test_typed_wrapper_defect_keeps_only_unambiguous_provisional_blockers(self):
        full, criteria = self.publication_input('P2')
        complete = self.use_readback(full, criteria)
        self.assertEqual(complete['outcome'], 'blocked')
        for case in ('unrelated', 'bad parent', 'unattributed parent', 'wrong base', 'duplicate',
                     'competing nested ID', 'competing REST ID', 'competing inline URL'):
            with self.subTest(case=case):
                payload = deepcopy(full)
                state = self.stock_state(payload)
                valid, = state['findings']
                invalid = dict(id='separate', sev='P1', finding=dict(id='separate', severity='P2',
                                                                   state='open'), state='open')
                if case == 'bad parent':
                    payload['reviews'][0]['body'] = 'Incomplete review declaration.'
                elif case == 'unattributed parent':
                    payload['reviews'][0]['user'] = dict(type='Bot', id=456)
                elif case == 'wrong base':
                    state['base'] = '0' * 40
                elif case == 'duplicate':
                    invalid = deepcopy(valid)
                elif case == 'competing nested ID':
                    invalid['finding']['id'] = valid['id']
                elif case == 'competing REST ID':
                    invalid['commentId'] = valid['commentId']
                elif case == 'competing inline URL':
                    invalid['finding']['threadUrl'] = valid['url']
                state['findings'].insert(0, invalid)
                self.store_stock_state(payload, state)
                held = self.use_readback(payload, criteria)
                self.assertEqual((held['outcome'], held['record'], held['tip'], held['open_blockers']),
                                 ('incomplete', None, E.GENESIS, []))
                self.assertEqual(held.get('provisional_blockers', []),
                                 complete['open_blockers'] if case == 'unrelated' else [])

    def test_unsettled_typed_wrapper_cannot_apply_an_independent_resolution(self):
        first, criteria = self.publication_input('P1')
        prior = self.use_readback(first, criteria)
        self.assertEqual(prior['outcome'], 'blocked')
        current, criteria = self.sticky_followup(first, 'P2')
        finding, = prior['open_blockers']
        fix = dict(id=finding['finding']['id'], prior_sha256=finding['finding_sha256'],
                   head_sha=current['binding']['head_sha'], source_ref=current['summary']['html_url'],
                   evidence='The new source restores the previous timeout limit.')
        history = dict(history=(prior['record'],), history_tip=prior['tip'], verified_resolutions=[fix])
        accepted = self.use_readback(current, criteria, **history)
        self.assertEqual(accepted['outcome'], 'blocked')
        self.assertEqual(E.parse_json(accepted['record'])['applied_resolutions'], [fix])
        state = self.stock_state(current)
        state['findings'].append(None)
        self.store_stock_state(current, state)
        held = self.use_readback(current, criteria, **history)
        self.assertEqual((held['outcome'], held['record'], held['tip'], held['open_blockers']),
                         ('incomplete', None, prior['tip'], prior['open_blockers']))
        self.assertEqual(held['provisional_blockers'], accepted['open_blockers'])

    def test_operational_git_failures_preserve_history_and_allow_the_same_attempt_to_settle(self):
        first, first_criteria = self.publication_input('P1')
        older = self.use_readback(first, first_criteria)
        current, criteria = self.sticky_followup(first, 'P2')
        history = dict(history=(older['record'],), history_tip=older['tip'])
        selected = current['scope']['source_catalog']['head']['test_timer.py']
        for mode in ('-s', 'blob', 'merge-base'):
            with self.subTest(mode=mode):
                failures = []

                def reader(*args):
                    if args[-3:] == ('cat-file', mode, selected) or args[1] == mode == 'merge-base':
                        try:
                            return self.read(*args[:-1], '0'*40)
                        except local.CaptureError as expected:
                            failures.append(type(expected))
                            raise
                    return self.read(*args)

                held = self.use_readback(current, criteria, git_reader=reader, **history)
                self.assertEqual(failures, [local.CaptureError])
                self.assertEqual((held['outcome'], held['record'], held['tip'], held['open_blockers']),
                                 ('incomplete', None, older['tip'], older['open_blockers']))
                if mode != 'merge-base':
                    self.assertEqual([r['finding']['priority'] for r in held['provisional_blockers']], ['P2'])
                else:
                    invalid = self.use_readback(current, criteria, git_reader=reader,
                                                history=history['history'], history_tip=E.GENESIS)
                    self.assertEqual((invalid['outcome'], invalid['record'], invalid['open_blockers']),
                                     ('invalid', None, []))

        def faulty_reader(*args):
            if args[-3:] == ('cat-file', 'blob', selected):
                raise RuntimeError('unrelated reader programming error')
            return self.read(*args)

        with self.assertRaisesRegex(RuntimeError, 'programming error'):
            self.use_readback(current, criteria, git_reader=faulty_reader, **history)
        recovered = self.use_readback(current, criteria, **history)
        self.assertEqual((recovered['outcome'], len(recovered['open_blockers'])), ('blocked', 2))
        self.assertIsNotNone(recovered['record'])

    def test_readback_retains_blocker_until_independent_fix_on_new_head(self):
        payload, criteria = self.publication_input('P1')
        blocked = self.use_readback(payload, criteria)
        current, current_policy = self.publication_input(new_value=5, run=124)
        self.assertEqual(blocked['outcome'], 'blocked')
        latest = dict(history=(blocked['record'],), history_tip=blocked['tip'])
        self.assertEqual(self.use_readback(current, current_policy, **latest)['outcome'], 'blocked')
        finding = blocked['open_blockers'][0]
        fix = dict(id=finding['finding']['id'], prior_sha256=finding['finding_sha256'],
                   head_sha=current['binding']['head_sha'], source_ref=current['summary']['html_url'],
                   evidence='The current exact source restores the prior timer limit.')
        self.assertEqual(self.use_readback(current, current_policy, verified_resolutions=[fix], **latest)['outcome'],
                         'pass')
        current['producer']['terminal']['status'] = 'in_progress'
        provisional = self.use_readback(current, current_policy, verified_resolutions=[fix], **latest)
        self.assertEqual((provisional['outcome'], provisional['record'], provisional['open_blockers']),
                         ('incomplete', None, blocked['open_blockers']))
        current['producer']['terminal']['status'] = 'completed'
        current['producer']['terminal']['conclusion'] = 'failure'
        held = self.use_readback(current, current_policy, verified_resolutions=[fix], **latest)
        self.assertEqual((held['outcome'], len(held['open_blockers'])), ('incomplete', 1))
        payload['producer']['terminal']['conclusion'] = 'cancelled'
        found = self.use_readback(payload, criteria)
        self.assertEqual((found['outcome'], len(found['open_blockers'])), ('incomplete', 1))
        current['producer']['merge_base_sha'] = '0' * 40
        held = self.use_readback(current, current_policy, verified_resolutions=[fix], **latest)
        self.assertEqual((held['outcome'], len(held['open_blockers']), held['record']), ('incomplete', 1, None))
