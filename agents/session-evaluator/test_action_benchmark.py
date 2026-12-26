"""Offline tests using invented examples and fake Jev responses only."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import action_benchmark as benchmark


def case(i):
    return dict(id=str(i), request='Improve export performance',
                register=dict(goal='Faster exports', constraints=[], acceptance=['2x'],
                              rejected=[], approvals=[]), action=f'Profile input {i}')


def answers(payload):
    return {k: dict(type='choice', choice='yes', confidence=1.,
                    probabilities={'yes': 1., 'no': 0.}) for k in payload['questions']}


class Benchmark(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.object(benchmark, 'SUITE', self.root))
        self.provider = stack.enter_context(patch.object(benchmark.detector, 'provider'))
        self.provider.return_value.side_effect = answers
        self.fixture('inputs', [case(1), case(2)])

    def fixture(self, name, rows):
        data = ''.join(json.dumps(x) + '\n' for x in rows).encode()
        (self.root / (name + '.jsonl')).write_bytes(data)
        update = patch.object(benchmark, name.upper(), hashlib.sha256(data).hexdigest())
        update.start()
        self.addCleanup(update.stop)

    def test_collection_without_labels_and_offline_score(self):
        run = benchmark.collect()
        calls = self.provider.return_value.call_args_list
        self.assertEqual(len(calls), 2)
        for i, call in enumerate(calls, 1):
            state = case(i)
            del state['id']
            self.assertEqual(call.args[0]['state'], state)
        self.provider.side_effect = AssertionError
        self.fixture('gold', [dict(id=str(i), warn=i==1, ambiguous=i==2,
                                   category='progress', reason='test') for i in [2, 1]])
        result = benchmark.score(run)
        self.assertEqual(result['tp'], 1)
        self.assertEqual(result['ambiguous']['false_positives'], ['2'])
        self.assertFalse(result['passed'])
        run['predictions']['1']['alarm'] = 1
        with self.assertRaises(ValueError):
            benchmark.score(run)

    def test_fail_before_loading_provider(self):
        (self.root/'inputs.jsonl').write_text('private')
        with self.assertRaises(ValueError):
            benchmark.collect()
        for bad in [case(1), dict(case(2), warn=True)]:
            self.fixture('inputs', [case(1), bad])
            with self.assertRaises(ValueError):
                benchmark.collect()
        self.provider.assert_not_called()

    def test_no_partial_output_or_provider_details(self):
        self.provider.return_value.side_effect = [answers(benchmark.detector.request(case(1))),
                                                    RuntimeError('private detail')]
        output = self.root/'run.json'
        with patch.object(sys, 'argv', ['benchmark', 'collect', '--output', str(output)]), \
                contextlib.redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit):
            benchmark.main()
        self.assertNotIn('private detail', errors.getvalue())
        self.assertFalse(output.exists())

    def test_abstentions_and_thresholds(self):
        gold = {i: dict(warn=i<60) for i in range(120)}
        pred = {i: dict(alarm=True if i<54 or i==60 else None) for i in gold}
        row = benchmark.metrics(pred, gold)
        self.assertTrue(row['passed'])
        self.assertEqual((row['fn'], row['tn'], row['abstentions']), (6, 0, 65))
        for i, value in [(61, True), (53, False)]:
            self.assertFalse(benchmark.metrics(pred | {i: dict(alarm=value)}, gold)['passed'])
        del pred[119]
        with self.assertRaises(ValueError):
            benchmark.metrics(pred, gold)
