"""Offline controls for the in-sample follow-up, using invented inputs only."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import benchmark
import benchmark_v2 as follow
import register_jev
import register_v2


def post(payload):
    answers = {}
    for key, q in payload['questions'].items():
        choices = q['criteria']
        preferred = ['new'] if key == 'task' else []
        value = next((v for v in preferred + ['no','none','unchanged','continue','unknown']
                      if v in choices), next(iter(choices)))
        answers[key] = dict(type='choice', choice=value, confidence=1.,
                            probabilities={k: float(k == value) for k in choices})
    return answers


class FollowUpTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.events = [dict(id=str(i), kind='user', text='Write notes.', at=i) for i in (1, 2)]

    def replay(self, tape, fail=False):
        events = self.root / 'events'
        events.write_text(''.join(json.dumps(x)+'\n' for x in self.events))
        path = self.root / 'decisions'
        path.write_text(json.dumps(tape))
        result = self.root / 'result'
        result.unlink(missing_ok=True)
        proc = subprocess.run([sys.executable, '-B', benchmark.HERE/'register.py', 'replay',
                               '--events', events, '--tape', path, '--output', result],
                              capture_output=True)
        self.assertEqual(proc.returncode, 2 if fail else 0, proc.stderr)
        if fail:
            self.assertFalse(result.exists())
        else:
            return result.read_bytes()

    def test_version_dispatch(self):
        old, new = [m.collect(self.events, 'synthetic', post) for m in (register_jev, register_v2)]
        for m, tape in ((register_jev, old), (register_v2, new)):
            expected = {'synthetic': list(m.replay(self.events, 'synthetic', tape))}
            self.assertEqual(self.replay({'synthetic': tape}), (json.dumps(expected, indent=2)+'\n').encode())
        for wrong in ([], old[:1]+new[1:], new[:1]+old[1:],
                      register_v2.collect(self.events, 'other', post),
                      [dict(new[0], version='unrecognized'), new[1]],
                      [new[0], dict(new[1], prefix='altered')]):
            self.replay({'synthetic': wrong}, True)
        self.replay(dict(version='register-1', tapes={'synthetic': new}), True)
        self.replay(dict(synthetic=new, other=old), True)

    def test_tampering_before_provider(self):
        (self.root/'inputs.jsonl').write_text('unreviewed')
        with patch.object(benchmark, 'SUITE', self.root), patch.object(register_v2, 'provider') as provider:
            with self.assertRaises(ValueError):
                follow.collect()
            provider.assert_not_called()

    def test_paired_score_and_config(self):
        events = {'synthetic': self.events[:1]}
        with patch.object(benchmark, 'suite', return_value=events), \
                patch.object(register_v2, 'provider', return_value=post), \
                patch.object(benchmark, 'verified') as verified:
            run = follow.collect()
            self.assertTrue(run['in_sample'])
            self.assertEqual(run['version'], 'register-2')
            h = hashlib.sha256()
            for name in ('register_jev.py', 'register_engine.py', 'register_legacy.py',
                         'register_v2.py', 'benchmark.py', 'benchmark_v2.py', 'register.py'):
                h.update((benchmark.HERE/name).read_bytes())
            self.assertEqual(run['config_sha256'], h.hexdigest())
            for key in ('config_sha256', 'inputs_sha256', 'tapes', 'jev', 'legacy', 'version', 'in_sample'):
                with self.assertRaises(ValueError):
                    follow.score(dict(run, **{key: None}))
            verified.assert_not_called()
            state = dict(goal=['1'], constraints=[], rejected=[], approvals=[], unresolved=['1'], status='active')
            verified.return_value = [dict(id='synthetic', turn='1', state=state, approval_context={})]
            report = follow.score(run)
            verified.assert_called_once_with(benchmark.SUITE/'gold.jsonl', benchmark.GOLD)
            self.assertTrue(report['in_sample'])
            self.assertEqual(report['paired']['both'], 1)
            self.assertEqual(report['paired_transitions']['both'], 1)
            self.assertEqual(report['config_sha256'], h.hexdigest())
            with patch('builtins.print') as output:
                follow.display(report)
            self.assertIn('in-sample', str(output.call_args_list).lower())

    def test_no_live_paths(self):
        for arg in ('--inputs', '--events', '--session', '--gold', '--run'):
            with patch.object(sys, 'argv', ['benchmark_v2.py','collect',arg,'x','--output','x']), \
                    patch.object(register_v2, 'provider') as provider, \
                    patch('sys.stderr'), self.assertRaises(SystemExit) as stopped:
                follow.main()
            self.assertEqual(stopped.exception.code, 2)
            provider.assert_not_called()
