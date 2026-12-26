#!/usr/bin/env python3
"""Behavior tests through native JSON hooks with fake HTTPS and Stop subprocesses."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parent
FIELDS = ('goal', 'context', 'boundary', 'done')

# Only installed in the hook subprocess's temporary PYTHONPATH. Exercise real
# request construction and response validation without any network access.
HTTPS = r'''
import http.client, json, os, socket

def offline(*args, **kwargs):
    raise AssertionError("Unexpected network access")
socket.create_connection = offline
mode = os.environ.get('FAKE_MODE')
class Connection:
    def __init__(self, host, timeout):
        assert host == 'api.typesafe.ai' and 0 < timeout < 120
        self.status = 503 if mode == 'http' else 200

    def request(self, method, path, body, headers):
        assert (method, path) == ('POST', '/v1/systemone')
        assert headers['Authorization'] == 'Bearer fake-api-key'
        self.payload = json.loads(body)
        with open(os.environ['FAKE_CALLS'], 'a') as f:
            print(json.dumps(self.payload), file=f)
        if mode == 'timeout':
            raise TimeoutError('PRIVATE ERROR fake-api-key')

    def getresponse(self):
        return self

    def read(self, size):
        if mode == 'malformed':
            return b'PRIVATE ERROR'
        result = json.loads(os.environ['FAKE_RESULT'])
        choice = 'unknown' if mode == 'unknown' else result['route']
        options = ['feature', 'outcome-realization', 'none']
        if self.payload['state'].get('active'):
            options += ['continue', 'reset']
        scores = {name: float(name == choice) for name in options}
        answers = {'route': dict(type='choice', choice=choice, confidence=1.0, probabilities=scores)}
        for field in ('goal','context','boundary','done'):
            answers[field] = dict(type='noul', noul=0.01 if field in result['missing'] else 0.99)
        if mode == 'invalid_score':
            answers['context']['noul'] = 1.1
        return json.dumps({'answers': answers}).encode()[:size]

    def close(self):
        pass
http.client.HTTPSConnection = Connection
'''

FAKE = '''#!/usr/bin/env python3
import json, os, pathlib, sys
args = sys.argv[1:]
with open(os.environ['FAKE_CALLS'], 'a') as f:
    print(json.dumps({'args':args, 'request':sys.stdin.read()}), file=f)
pathlib.Path(args[args.index('--output-last-message')+1]).write_text(os.environ['FAKE_RESULT'])
'''


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.agents = self.base / 'agents'
        self.agents.mkdir()
        self.bin = self.base / 'bin'
        self.bin.mkdir()
        for client in ('codex', 'claude'):
            path = self.bin / client
            path.write_text(FAKE)
            path.chmod(0o755)
        (self.base/'sitecustomize.py').write_text(HTTPS)
        self.playbook = 'Feature steps\n1. Identify data.\n2. Verify behavior.\n'
        self.outcome = 'Outcome steps\n1. Refine the prompt.\n'
        books = self.agents/'playbooks'
        books.mkdir()
        (books/'feature.md').write_text(self.playbook)
        (books/'outcome-realization.md').write_text(self.outcome)
        entries = [{'id': value, 'name': value, 'when': 'work', 'path': f'playbooks/{value}.md'}
                   for value in ('feature', 'outcome-realization')]
        entries[0]['requires'] = [{'id':'outcome-realization', 'when_missing':list(FIELDS)}]
        (self.agents / 'playbooks.yaml').write_text(yaml.safe_dump({
            'version': 1, 'instructions': 'playbooks instructions', 'playbooks': entries}))
        self.env = dict(PATH=str(self.bin) + os.pathsep + os.environ['PATH'],
                        HOME=str(self.base), PYTHONPATH=str(self.base), TYPESAFE_API_KEY='fake-api-key',
                        AGENT_ROUTER_ROOT=str(self.agents), AGENT_ROUTER_STATE_DIR=str(self.base/'state'),
                        CODEX_HOME=str(self.base/'codex-config'), FAKE_CALLS=str(self.base/'calls'))
        self.choice('none')
        self.event = {'session_id':'one', 'cwd':str(self.base), 'prompt':'Please implement the feature'}

    def choice(self, route, missing=()):
        self.env['FAKE_RESULT'] = json.dumps({'route': route, 'missing': missing})

    def assert_chain(self, text):
        self.assertEqual(text.count(self.outcome), 1)
        self.assertEqual(text.count(self.playbook), 1)
        self.assertLess(text.index(self.outcome), text.index(self.playbook))

    def state(self):
        snapshot, = self.snapshots().values()
        return json.loads(snapshot)

    def run_hook(self, client='codex', mode='prompt', **changes):
        event = dict(self.event, **changes)
        return subprocess.run([sys.executable, str(ROOT/'route_instructions.py'), client, mode],
                              input=json.dumps(event), text=True, capture_output=True, env=self.env)

    def context(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        if not result.stdout:
            return ''
        body = json.loads(result.stdout)
        self.assertNotIn('decision', body)
        self.assertIs(body.get('continue', True), True)
        if 'hookSpecificOutput' in body:
            return body['hookSpecificOutput']['additionalContext']
        return body.get('additional_context', '')

    def calls(self):
        path = self.base/'calls'
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def snapshots(self):
        return {str(path):path.read_bytes() for path in (self.base/'state').rglob('*.json')}

    def assert_reminder(self, context):
        self.assertIn('Obey every rule in CLAUDE.md and AGENTS.md.', context)
        self.assertIn('These rules are mandatory, not optional guidance.', context)
        self.assertIn('Do not silently skip, weaken, or replace them.', context)

    def test_session_sources_remind_both_clients_without_state_or_classifier(self):
        for client in ('codex', 'claude', 'cursor'):
            for source in ('startup', 'resume', 'fork', 'clear', 'compact'):
                with self.subTest(client=client, source=source):
                    result = self.run_hook(client=client, mode='session', source=source, prompt=None)
                    context = self.context(result)
                    if client != 'cursor':
                        self.assertEqual(json.loads(result.stdout)['hookSpecificOutput']['hookEventName'], 'SessionStart')
                    self.assert_reminder(context)
                    self.assertNotIn(self.playbook, context)
                    self.assertEqual(self.snapshots(), {})
        self.assertEqual(self.calls(), [])

    def test_feature_prerequisites_and_task_changes(self):
        for field in FIELDS:
            with self.subTest(field=field):
                self.choice('feature', [field])
                context = self.context(self.run_hook(prompt=f'Build without {field}'))
                self.assert_chain(context)
                state = self.state()
                self.assertEqual(state['version'], 1)
                self.assertEqual(state['selected_playbook'], 'feature')
                self.assertEqual(state['chain'], ['outcome-realization', 'feature'])
                self.assertEqual(state['missing'], [field])
        self.choice('feature', FIELDS)
        self.assert_chain(self.context(self.run_hook()))
        self.choice('feature')
        context = self.context(self.run_hook())
        self.assertIn(self.playbook, context)
        self.assertNotIn(self.outcome, context)
        self.choice('outcome-realization')
        context = self.context(self.run_hook(prompt='Help refine this task'))
        self.assertIn(self.outcome, context)
        self.assertNotIn(self.playbook, context)
        self.assertEqual(len(self.calls()), 7)

    def test_continuation_resume_and_reset(self):
        self.choice('none')
        self.assertNotIn(self.playbook, self.context(self.run_hook(prompt='hello')))
        self.choice('feature', ['goal'])
        self.assert_chain(self.context(self.run_hook()))
        for choice in ('continue', 'none'):
            self.choice(choice)
            context = self.context(self.run_hook(prompt='Progress?'))
            self.assertNotIn(self.playbook, context)
            self.assertNotIn(self.outcome, context)
            self.assertEqual(self.state()['selected_playbook'], 'feature')
        for source in ('compact', 'resume'):
            context = self.context(self.run_hook(mode='session', source=source))
            self.assert_reminder(context)
            self.assertNotIn(self.playbook, context)
            self.assertNotIn(self.outcome, context)
        self.choice('continue')
        self.assert_chain(self.context(self.run_hook(prompt='Resume the earlier implementation.')))
        self.assertEqual(self.calls()[-1]['state']['active'], 'feature')
        self.outcome += 'Edited after selection.'
        (self.agents/'playbooks/outcome-realization.md').write_text(self.outcome)
        for source in ('compact', 'resume'):
            self.assert_chain(self.context(self.run_hook(mode='session', source=source)))
        self.assertEqual(len(self.calls()), 5)
        self.choice('reset')
        self.assertNotIn(self.playbook, self.context(self.run_hook(prompt='Cancel this task')))
        self.assertNotIn(self.playbook, self.context(self.run_hook(mode='session', source='compact')))
        self.assertIsNone(self.state().get('selected_playbook'))

    def test_session_and_client_isolation(self):
        self.choice('feature')
        self.assertIn(self.playbook, self.context(self.run_hook()))
        for changes in ({'session_id':'two'}, {'client':'claude'}):
            context = self.context(self.run_hook(mode='session', source='resume', **changes))
            self.assertNotIn(self.playbook, context)
            self.assertIn(self.playbook, self.context(self.run_hook(**changes)))
        self.assertEqual(len(self.snapshots()), 3)
        for call in self.calls():
            self.assertNotIn('active', call['state'])
        self.context(self.run_hook(mode='session', source='clear'))
        self.assertNotIn(self.playbook, self.context(self.run_hook(mode='session', source='compact')))

    def test_legacy_state_does_not_latch_selection(self):
        self.choice('feature')
        self.context(self.run_hook())
        path = Path(next(iter(self.snapshots())))
        path.write_text(json.dumps({'version':1, 'selected_playbook':'feature', 'obsolete':True}))
        self.choice('outcome-realization')
        self.assertIn(self.outcome, self.context(self.run_hook()))
        self.assertEqual(self.state()['selected_playbook'], 'outcome-realization')

    def test_legacy_replay_and_first_continuation_require_evidence(self):
        self.choice('feature')
        self.context(self.run_hook())
        path = Path(next(iter(self.snapshots())))
        path.write_text(json.dumps({'version': 1, 'selected_playbook': 'feature'}))
        for source in ('resume', 'compact'):
            self.assert_chain(self.context(self.run_hook(mode='session', source=source)))
        self.assertEqual(len(self.calls()), 1)
        self.choice('continue')
        self.assert_chain(self.context(self.run_hook(prompt='Continue.')))
        self.assertCountEqual(self.state()['missing'], FIELDS)
        self.assertNotIn(self.playbook, self.context(self.run_hook(prompt='Keep going.')))
        for book in ('outcome-realization', 'removed'):
            path.write_text(json.dumps({'version': 1, 'selected_playbook': book}))
            context = self.context(self.run_hook(mode='session', source='resume'))
            self.assertNotIn(self.playbook, context)
            self.assertEqual(self.outcome in context, book == 'outcome-realization')

    def test_concurrent_redelivery_and_new_turn(self):
        self.choice('feature')
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.run_hook, turn_id='same') for _ in range(2)]
            results = [self.context(job.result()) for job in jobs]
        self.assertEqual(sum(self.playbook in text for text in results), 1)
        self.assertEqual(len(self.calls()), 1)
        self.assertIn(self.playbook, self.context(self.run_hook(turn_id='new')))
        self.assertEqual(len(self.calls()), 2)

    def test_invalid_input_and_classifier_failures_never_veto(self):
        self.choice('feature')
        self.context(self.run_hook())
        before = self.snapshots()
        for client in ('claude','codex','cursor'):
            for mode in ('malformed', 'timeout', 'http', 'unknown', 'invalid_score'):
                with self.subTest(mode=mode, client=client):
                    self.env['FAKE_MODE'] = mode
                    result = self.run_hook(client=client, prompt='PRIVATE REQUEST')
                    self.assertIn('routing unavailable', self.context(result))
                    for secret in ('fake-api-key', 'PRIVATE REQUEST', 'PRIVATE ERROR'):
                        self.assertNotIn(secret, result.stdout + result.stderr)
                    self.assertEqual(self.snapshots(), before)
            for session_id in (None, '', 7):
                self.context(self.run_hook(client=client, session_id=session_id))
                self.context(self.run_hook(client=client, mode='session', session_id=session_id))
        self.assertEqual(self.snapshots(), before)

    def test_catalog_errors_are_atomic(self):
        self.choice('feature', ['goal'])
        path = self.agents/'playbooks.yaml'
        baseline = yaml.safe_load(path.read_text())
        outside = self.base/'outside.md'
        outside.write_text('PRIVATE FILE')
        (self.agents/'link.md').symlink_to(outside)
        for change in ({'path':'../outside.md'}, {'path':str(outside)}, {'path':'link.md'},
                       {'path':'missing.md'}, {'requires':[{'id':'feature','when_missing':['goal']}]},
                       {'requires':[{'id':'unknown','when_missing':['goal']}]}):
            with self.subTest(change=change):
                entries = [dict(baseline['playbooks'][0], **change), baseline['playbooks'][1]]
                path.write_text(yaml.safe_dump(dict(baseline, playbooks=entries)))
                result = self.run_hook()
                context = self.context(result)
                self.assertNotIn('PRIVATE FILE', result.stdout + result.stderr)
                self.assertNotIn(self.playbook, context)
                self.assertNotIn(self.outcome, context)
                self.assertEqual(self.snapshots(), {})

    def test_child_guards_do_not_read_state_or_classify(self):
        for guard in ('AGENT_ROUTER_CHILD', 'PLAN_REVIEW_CHILD'):
            self.env[guard] = '1'
            self.assertEqual(self.context(self.run_hook()), '')
            self.env.pop(guard)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.snapshots(), {})

    def test_transcript_and_provider_privacy(self):
        def message(role, text, phase='final_answer'):
            return dict(type='message', role=role, content=text, phase=phase)

        self.write_thread(message('user', 'PRIVATE OLD'),
                          message('assistant', 'PRIVATE OLD ANSWER'),
                          message('user', 'recent question'),
                          message('assistant', 'recent answer'),
                          message('assistant', 'PRIVATE STATUS', 'commentary'),
                          message('user', '# AGENTS.md instructions\nPRIVATE SETUP'),
                          message('user', '<hook_prompt>PRIVATE RETRY</hook_prompt>'),
                          dict(type='function_call_output', output='PRIVATE TOOL OUTPUT'),
                          message('user', 'Do it. Unique current request'))
        self.choice('feature')
        result = self.run_hook(prompt='Do it. Unique current request', model='PRIVATE MODEL',
                               transcript_path=str(self.base/'thread.jsonl'))
        self.assertIn(self.playbook, self.context(result))
        payload, = self.calls()
        request = json.dumps(payload)
        self.assertEqual(request.count('Do it. Unique current request'), 1)
        for text in ('recent question', 'recent answer'):
            self.assertIn(text, request)
        for text in ('PRIVATE', str(self.base), 'fake-api-key', 'Feature steps', 'Outcome steps'):
            self.assertNotIn(text, request)
        for text in ('fake-api-key', 'Do it. Unique current request', 'recent answer'):
            self.assertNotIn(text, result.stdout + result.stderr + str(self.snapshots()))

    def test_claude_cli_and_summary_records_never_displace_proposal(self):
        proposal = 'Should I implement an order export?'
        records = [dict(type='assistant', message=dict(role='assistant', content=[
            dict(type='text', text=proposal),
            dict(type='text', text='<bash-stdout>PRIVATE OUTPUT</bash-stdout>'),
            dict(type='text', text='PRIVATE SUMMARY', isCompactSummary=True),
        ]))]
        for tag in ('local-command-stdout', 'local-command-stderr', 'bash-stdout',
                    'bash-input', 'bash-exit-code', 'ide_opened_file', 'ide_selection',
                    'bash-stderr', 'local-command-caveat', 'command-name',
                    'command-message', 'command-args', 'tool_result', 'system-reminder'):
            records.append(dict(type='user', message=dict(
                role='user', content=f'<{tag}>PRIVATE OUTPUT</{tag}>')))
        records.extend([
            dict(type='user', isCompactSummary=True, message=dict(role='user', content='PRIVATE SUMMARY')),
            dict(type='user', message=dict(role='user', content='This session is being continued from a previous conversation that ran out of context. PRIVATE SUMMARY')),
            dict(type='user', message=dict(role='user', content='<local-command-stdout>PRIVATE OUTPUT</local-command-stdout>')),
        ])
        path = self.base/'claude.jsonl'
        path.write_text('\n'.join(map(json.dumps, records)))
        self.context(self.run_hook(client='claude', prompt='Do it.', transcript_path=str(path)))
        payload, = self.calls()
        self.assertNotIn('PRIVATE', json.dumps(payload))
        self.assertEqual(payload['state']['previous'], [dict(role='assistant', text=proposal)])

    def test_mixed_markup_requests_use_local_catalog_only(self):
        wrapper = '<local-command-stdout>PRIVATE OUTPUT</local-command-stdout>'
        for prompt in ('Build a parser supporting <command-name> markup.',
                       'Build an IDE plugin for <tool_result> annotations.',
                       wrapper + '\nBuild a widget.'):
            context = self.context(self.run_hook(prompt=prompt))
            self.assertIn('playbooks.yaml', context)
            self.assertNotIn('PRIVATE', context)
        self.assertEqual(self.context(self.run_hook(prompt=wrapper)), '')
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.snapshots(), {})

    def test_unrelated_prompt_excludes_history_and_secrets(self):
        self.write_thread(dict(type='message', role='user', content='prior private task'))
        result = self.run_hook(prompt='Build a widget. password=private-value key fake-api-key',
                               transcript_path=str(self.base/'thread.jsonl'))
        payload, = self.calls()
        self.assertIn('Build a widget.', payload['state']['request'])
        self.assertNotIn('previous', payload['state'])
        self.assertTrue(payload['model'].startswith('jev'))
        for secret in ('fake-api-key', 'private-value', 'prior private task'):
            self.assertNotIn(secret, json.dumps(payload) + result.stdout + result.stderr + str(self.snapshots()))

    def test_redact_credentials_without_removing_feature_terms(self):
        task = 'Add token counting and secret scanning'
        self.context(self.run_hook(prompt=f'{task}. Password is hunter!42'))
        payload, = self.calls()
        self.assertIn(task, payload['state']['request'])
        self.assertNotIn('hunter!42', json.dumps(payload))

    def test_short_acceptances_and_standalone_commands(self):
        proposal = 'Should I implement an order export?'
        self.write_thread(dict(type='message', role='assistant', phase='final_answer',
                               content=proposal))
        for prompt, expected in (
            ('Please proceed.', True),
            ('Go for it.', True),
            ('Yes, go ahead.', True),
            ('Okay, please proceed!', True),
            ('Implement this new command: list accounts.', False),
            ('Implement a calendar. Do it in Python.', False),
            ('Yes, add this button to the order page.', False),
        ):
            with self.subTest(prompt=prompt):
                self.context(self.run_hook(prompt=prompt, transcript_path=str(self.base/'thread.jsonl')))
                payload = self.calls()[-1]
                self.assertEqual('previous' in payload['state'], expected)
                self.assertEqual(proposal in json.dumps(payload), expected)

    def test_references_and_redaction_before_truncation(self):
        from jev import needs_context

        review = 'OK, new unrelated task. Review README.'
        choice = 'Go with the second one.'
        self.assertFalse(needs_context(review))
        self.assertTrue(needs_context(choice))
        pem = '-----BEGIN PRIVATE KEY-----\n' + 'SYNTHETICDATA' * 200 + '\n-----END PRIVATE KEY-----'
        self.write_thread(dict(type='message', role='assistant', phase='final_answer',
                               content=pem + '\nOptions: dashboard or chart'))
        transcript = str(self.base/'thread.jsonl')
        self.context(self.run_hook(prompt=review, transcript_path=transcript))
        self.context(self.run_hook(prompt=choice, transcript_path=transcript))
        first, second = self.calls()
        self.assertNotIn('previous', first['state'])
        self.assertIn('dashboard or chart', json.dumps(second['state']['previous']))
        self.assertNotIn('SYNTHETICDATA', json.dumps([first, second]))

    def test_missing_key_and_shell_fallback(self):
        self.env.pop('TYPESAFE_API_KEY')
        shell = self.bin/'zsh'
        shell.write_text('#!/bin/sh\nexit 1\n')
        shell.chmod(0o755)
        self.assertIn('routing unavailable', self.context(self.run_hook()))
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.snapshots(), {})
        shell.write_text('#!/bin/sh\nprintf KEY=fake-api-key\n')
        self.choice('feature')
        self.assertIn(self.playbook, self.context(self.run_hook()))

    def test_initial_prompt_before_transcript_exists(self):
        self.choice('feature')
        for client in ('claude','codex','cursor'):
            context = self.context(self.run_hook(client=client, transcript_path=str(self.base/'absent')))
            self.assertIn(self.playbook, context)
            self.assertFalse(self.calls()[-1]['state'].get('previous'))

    def test_cursor_unmatched_and_duplicate_prompts_continue(self):
        self.choice('none')
        for _ in range(2):
            result = self.run_hook(client='cursor', prompt='Hello', generation_id='stable')
            self.assertFalse(self.context(result))
            self.assertIs(json.loads(result.stdout)['continue'], True)
        self.assertEqual(len(self.calls()), 1)

    def test_cursor_counts_utf16_units_for_books_and_index(self):
        self.choice('feature', ['context'])
        baseline = self.context(self.run_hook(client='cursor'))
        # 9,900 Unicode characters, but 10,100 JavaScript string units.
        padding = 'a' * (9700 - len(baseline)) + '🌍' * 200
        (self.agents/'playbooks/feature.md').write_text(self.playbook + padding)
        index = self.context(self.run_hook(client='cursor'))
        self.assertIn('read each cited source in full', index)
        self.assertNotIn(self.outcome, index)
        self.assertNotIn('🌍', index)
        path = self.agents/'playbooks.yaml'
        catalog = yaml.safe_load(path.read_text())
        catalog['instructions'] += 'a' * (9700 - len(index)) + '🌍' * 200
        path.write_text(yaml.safe_dump(catalog))
        before = self.snapshots()
        fallback = self.context(self.run_hook(client='cursor', turn_id='oversized-index'))
        self.assertIn('routing unavailable', fallback)
        self.assertEqual(self.snapshots(), before)

    def test_cursor_prompt_and_long_chain(self):
        self.choice('feature', ['context'])
        result = self.run_hook(client='cursor', conversation_id='cursor-session', session_id=None)
        self.assertTrue(json.loads(result.stdout)['continue'])
        self.assert_chain(self.context(result))
        (self.agents/'playbooks/feature.md').write_text('a' * 12000)
        context = self.context(self.run_hook(client='cursor', conversation_id='cursor-session', session_id=None))
        self.assertLessEqual(len(context), 10000)
        self.assertIn('read each cited source in full', context)
        self.assertLess(context.index('outcome-realization.md'), context.index('feature.md'))
        self.assertNotIn('a'*100, context)
        self.assertNotIn(self.outcome, context)
        self.assertEqual(self.state()['selected_playbook'], 'feature')

    def test_installer_preserves_other_hooks_modes_and_is_idempotent(self):
        stop = [{'hooks':[{'type':'command','command':'python3 plan_review.py codex stop','timeout':240}]}]
        unrelated = {'hooks':[{'type':'command','command':'unchanged','extra':42}, {'type':'command','command':'python3 /unrelated/instruction_context.py'}]}
        cursor_path = self.base/'.cursor/hooks.json'
        cursor_path.parent.mkdir(exist_ok=True)
        cursor_path.write_text(json.dumps({'version': 1, 'hooks': {
            'sessionStart': [{'command': "bash '/herdr.sh' session"}],
            'preCompact': [{'command': 'unrelated'},
                           {'command': f'python3 {self.base}/dotfiles/agents/hooks/instruction-routing/route_instructions.py cursor compact'}],
            'beforeSubmitPrompt': [
                {'command': 'unchanged-prompt', 'timeout': 5},
                {'command': f'python3 {self.base}/dotfiles/agents/hooks/instruction-routing/route_instructions.py cursor prompt', 'timeout': 1}],
        }}))
        cursor_path.chmod(0o640)
        for client, relative in (('codex','.codex/hooks.json'), ('claude','.claude/settings.json')):
            path = self.base/relative
            path.parent.mkdir(exist_ok=True)
            old_session = {'matcher':'compact', 'extra':'retain-group', 'hooks':[
                {'type':'command', 'command':f'python3 {self.base}/dotfiles/agents/hooks/instruction-routing/route_instructions.py {client} session'},
                {'type':'command', 'command':'another-compact-hook'}]}
            path.write_text(json.dumps({'model':'retain', 'hooks':{'Stop':stop, 'UserPromptSubmit':[unrelated], 'SessionStart':[unrelated, old_session]}}))
            path.chmod(0o640)
        command = [sys.executable, str(ROOT/'install.py'), '--home', str(self.base)]
        first = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(first.returncode, 0, first.stderr)
        installed = self.base/'dotfiles/agents/hooks/instruction-routing'
        self.assertEqual((installed/'jev.py').read_bytes(), (ROOT/'jev.py').read_bytes())
        values = {}
        for relative in ('.codex/hooks.json','.claude/settings.json'):
            path = self.base/relative
            values[relative] = path.read_bytes()
            settings = json.loads(values[relative])
            self.assertEqual(settings['model'], 'retain')
            self.assertEqual(settings['hooks']['Stop'], stop)
            self.assertEqual(settings['hooks']['UserPromptSubmit'][0], unrelated)
            self.assertEqual(settings['hooks']['SessionStart'][0], unrelated)
            self.assertEqual(settings['hooks']['SessionStart'][1], {'matcher':'compact', 'extra':'retain-group', 'hooks':[
                {'type':'command', 'command':'another-compact-hook'}]})
            self.assertEqual(path.stat().st_mode & 0o777, 0o640)
            if relative.startswith('.codex'):
                self.assertEqual(len(settings['hooks']['SessionStart']), 2)
                self.assertEqual(settings['hooks']['UserPromptSubmit'], [unrelated])
            else:
                for event, mode in (('SessionStart', 'session'), ('UserPromptSubmit', 'prompt')):
                    group = settings['hooks'][event][-1]
                    self.assertEqual(group, {'hooks': [{'type': 'command', 'timeout': 120,
                        'command': f'python3 {installed}/route_instructions.py claude {mode}'}]})
        cursor_settings = json.loads(cursor_path.read_bytes())
        self.assertEqual(cursor_settings['version'], 1)
        self.assertEqual(cursor_settings['hooks']['sessionStart'][0]['command'], "bash '/herdr.sh' session")
        self.assertEqual(cursor_settings['hooks']['beforeSubmitPrompt'][0], {'command': 'unchanged-prompt', 'timeout': 5})
        routed = {event: [entry['command'] for entry in cursor_settings['hooks'][event] if 'route_instructions.py' in entry.get('command', '')]
                  for event in ('sessionStart', 'beforeSubmitPrompt')}
        script = f'python3 {self.base}/dotfiles/agents/hooks/instruction-routing/route_instructions.py'
        self.assertEqual(routed['sessionStart'], [f'{script} cursor session'])
        self.assertEqual(routed['beforeSubmitPrompt'], [f'{script} cursor prompt'])
        self.assertEqual(cursor_settings['hooks']['preCompact'], [{'command': 'unrelated'}])
        self.assertEqual(cursor_settings['hooks']['beforeSubmitPrompt'][-1]['timeout'], 120)
        self.assertEqual(cursor_path.stat().st_mode & 0o777, 0o640)
        values['.cursor/hooks.json'] = cursor_path.read_bytes()
        second = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(second.returncode, 0, second.stderr)
        for relative, value in values.items():
            self.assertEqual((self.base/relative).read_bytes(), value)
            backup = self.base/(relative+'.instruction-routing-backup')
            self.assertTrue(backup.exists())
        self.assertIn('"matcher": "compact"', (self.base/'.codex/hooks.json.instruction-routing-backup').read_text())


    def test_cursor_transcript_uses_role_and_message_text(self):
        transcript = self.base/'cursor.jsonl'
        records = [
            {'role': 'user', 'message': {'content': [{'type': 'text', 'text': 'old context'}]}},
            {'role': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'response'}, {'type': 'tool_use', 'name': 'Shell', 'input': {}}]}},
            {'role': 'user', 'message': {'content': [{'type': 'text', 'text': 'recent question'}]}},
            {'role': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'recent answer'}]}},
            {'role': 'tool', 'message': {'content': [{'type': 'text', 'text': 'SECRET TOOL OUTPUT'}]}},
        ]
        transcript.write_text('\n'.join(json.dumps(record) for record in records))
        self.context(self.run_hook(client='cursor', prompt='continue', transcript_path=str(transcript)))
        request = json.dumps(self.calls()[-1]['state'])
        self.assertIn('recent question', request)
        self.assertIn('recent answer', request)
        self.assertNotIn('SECRET TOOL OUTPUT', request)

    def stop(self, **overrides):
        event = dict(self.event, turn_id='turn', last_assistant_message='Done',
                     transcript_path=str(self.base/'thread.jsonl'), stop_hook_active=False)
        event.update(overrides)
        proc = subprocess.run([sys.executable, str(ROOT/'check_completion.py')], env=self.env,
                              text=True, capture_output=True, input=json.dumps(event), check=True)
        return json.loads(proc.stdout or '{}')

    def write_thread(self, *payloads):
        (self.base/'thread.jsonl').write_text(''.join(
            json.dumps({'type': 'response_item', 'payload': payload}) + '\n' for payload in payloads))

    def test_stop_requires_exact_quotes_and_continues_only_once(self):
        messages = ['Please repair the parser.', 'x' * 4000 + 'early constraint' + 'y' * 4000]
        messages += ['correction'] * 40 + ['a' * 4000 + 'private latest request' + 'b' * 4000]
        self.write_thread(
            *({'type': 'message', 'role': 'user', 'content': text} for text in messages),
            {'type': 'message', 'role': 'user', 'content': [
                {'type': 'input_text', 'text': '<hook_prompt>PRIVATE RETRY</hook_prompt>'}]},
            {'type': 'function_call_output', 'output': 'PRIVATE TOOL OUTPUT'},
            {'type': 'function_call', 'arguments': 'PRIVATE TOOL INPUT'},
            {'type': 'message', 'role': 'assistant', 'phase': 'commentary', 'content': 'PRIVATE STATUS'})
        answer = 'I inspected the issue but the parser remains broken.'
        evidence = {'requirement': 'repair the parser', 'unfinished': 'the parser remains broken'}
        self.env['FAKE_RESULT'] = json.dumps(evidence)
        decision = self.stop(last_assistant_message=answer)
        self.assertEqual(decision['decision'], 'block')
        for quote in evidence.values():
            self.assertNotIn(quote, decision['reason'])
        self.assertEqual(self.stop(last_assistant_message=answer, stop_hook_active=True), {})
        request, = self.calls()
        for text in ('Please repair the parser.', 'early constraint', 'private latest request', answer):
            self.assertIn(text, request['request'])
        for text in ('PRIVATE RETRY', 'PRIVATE TOOL', 'PRIVATE STATUS'):
            self.assertNotIn(text, request['request'])
        self.assertIn('read-only', request['args'])
        self.assertIn('hooks', request['args'])

    def test_stop_allows_missing_fabricated_or_misattributed_evidence(self):
        self.write_thread(
            {'type': 'message', 'role': 'user', 'content': 'Repair the parser'},
            {'type': 'message', 'role': 'assistant', 'phase': 'final_answer', 'content': 'Run tests later'})
        for evidence in (
            {'retry': True},
            {'requirement': '', 'unfinished': ''},
            {'requirement': '', 'unfinished': 'still broken'},
            {'requirement': 'Repair the parser', 'unfinished': ' '},
            {'requirement': 'Fix the parser', 'unfinished': 'still broken'},
            {'requirement': 'Repair the parser', 'unfinished': 'not finished'},
            {'requirement': 'Run tests', 'unfinished': 'still broken'},
            {'requirement': 'Repair the parser', 'unfinished': 'Run tests later'},
        ):
            with self.subTest(evidence=evidence):
                self.env['FAKE_RESULT'] = json.dumps(evidence)
                self.assertEqual(self.stop(last_assistant_message='It is still broken'), {})

    def test_stop_errors_and_recursion(self):
        self.assertIn('systemMessage', self.stop())
        transcript = self.base/'thread.jsonl'
        transcript.write_text('invalid')
        self.assertIn('systemMessage', self.stop())
        self.write_thread({'type': 'message', 'role': 'user', 'content': 'Repair the parser'})
        self.assertEqual(self.stop(hook_event_name='SubagentStop'), {})
        for guard in ('AGENT_ROUTER_CHILD', 'PLAN_REVIEW_CHILD'):
            self.env[guard] = '1'
            self.assertEqual(self.stop(), {})
            self.env.pop(guard)
        meta = {'type':'session_meta', 'payload':{'source':{'subagent':{
            'thread_spawn':{'parent_thread_id':'parent', 'agent_path':'/root/review'}}}}}
        transcript.write_text(json.dumps(meta)+'\n'+transcript.read_text())
        self.assertEqual(self.stop(), {})
        self.assertEqual(self.calls(), [])

    def test_codex_cleanup_preserves_unrelated_handlers(self):
        path = self.base/'.codex/hooks.json'
        path.parent.mkdir(exist_ok=True)
        directory = self.base/'dotfiles/agents/hooks/instruction-routing'
        commands = {
            'SessionStart': f'python3 {directory}/route_instructions.py codex session',
            'UserPromptSubmit': f'python3 {directory}/route_instructions.py codex prompt',
            'Stop': f'python3 {directory}/check_completion.py',
        }
        for flags in (['--remove-codex-hooks'], ['--codex-stop-only'], ['--codex-checks-only'], []):
            hooks, expected = {}, {}
            for event, command in commands.items():
                target = {'type': 'command', 'command': command, 'timeout': 120}
                other = dict(target, command=command + ' custom')
                mixed = {'matcher': 'compact', 'hooks': [other, target]}
                hooks[event] = [{'hooks': [target]}, mixed]
                expected[event] = [dict(mixed, hooks=[other])]
            path.write_text(json.dumps({'hooks': hooks}))
            for _ in range(2):
                subprocess.run([sys.executable, str(ROOT/'install.py'), '--home', str(self.base),
                                *flags], capture_output=True, check=True)
                self.assertEqual(json.loads(path.read_text()), {'hooks': expected})
                if flags:
                    self.assertFalse((self.base/'.claude/settings.json').exists())
                    self.assertFalse((self.base/'.cursor/hooks.json').exists())

    def test_codex_install_retires_only_owned_pre_edit_commands(self):
        command = [sys.executable, str(ROOT/'install.py'), '--home', str(self.base)]
        path = self.base/'.codex/hooks.json'
        old = self.base/'dotfiles/agents/hooks/instruction-routing/check_implementation.py'
        subprocess.run(command, capture_output=True, check=True)
        self.assertFalse(path.exists())
        path.parent.mkdir(exist_ok=True)
        fresh = {'hooks': {}}
        self.assertFalse(old.exists())
        owned = {'type': 'command', 'command': f'python3 {old}', 'timeout': 120}
        other = {'type': 'command', 'command': 'python3 /other/check_implementation.py'}
        mixed = {'matcher': 'Bash', 'extra': 42, 'hooks': [other, owned, dict(owned, command=f'python3 {old} custom')]}
        unrelated = {'matcher': 'Edit', 'hooks': [other]}
        fresh['model'] = 'retain'
        fresh['hooks']['PostToolUse'] = [unrelated]
        for flags in (['--codex-checks-only'], []):
            for groups, expected in (
                ([{'hooks': [owned]}], []),
                ([mixed, {'hooks': [owned]}, unrelated], [dict(mixed, hooks=mixed['hooks'][::2]), unrelated]),
            ):
                with self.subTest(flags=flags, groups=groups):
                    path.write_text(json.dumps(dict(fresh, hooks=dict(fresh['hooks'], PreToolUse=groups))))
                    subprocess.run(command + flags, capture_output=True, check=True)
                    hooks = dict(fresh['hooks'])
                    if expected:
                        hooks['PreToolUse'] = expected
                    self.assertEqual(json.loads(path.read_text()), dict(fresh, hooks=hooks))


if __name__ == '__main__':
    unittest.main()
