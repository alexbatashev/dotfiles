"""Small independent controls, without the held-out corpus or a live provider."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import benchmark


def row(turn, kind='user', grant=None):
    state = dict(goal=['1'], constraints=[], rejected=[], approvals=['4'] if grant else [],
                 unresolved=['1'], status='active')
    context = {'4': grant} if grant else {}
    return dict(id=str(turn), kind=kind, state=state, approval_context=context)


class BenchmarkTest(unittest.TestCase):
    def setUp(self):
        def rows(grant):
            return [row(1), row(2, 'answer'), row(3, 'approval'), row(4, grant=grant),
                    row(5, grant=grant)]
        self.run = dict(jev={'case': rows('3')}, legacy={'case': rows('2')}, tapes={})
        self.labels = [dict(r, id='case', turn=r['id']) for r in rows('3') if r['kind']=='user']

    def test_persistent_wrong_link_despite_exact_noop(self):
        report = benchmark.compare(self.run, self.labels)
        self.assertEqual(report['paired'], {'both': 1, 'jev_only': 2, 'legacy_only': 0, 'neither': 0})
        self.assertEqual(report['paired_transitions']['both'], 2)
        self.assertEqual(report['paired_transitions']['jev_only'], 1)
        self.assertEqual(report['legacy']['exact'], 3)
        self.assertEqual(report['legacy']['exact_with_links'], 1)
        self.assertEqual(report['legacy']['approval_context'], 1)
        self.assertEqual(report['legacy']['transitions'], 2)
        self.assertEqual(report['legacy']['changed_exact'], 1)
        self.assertEqual(report['jev']['changed_exact'], 2)
        self.assertEqual(report['scenarios']['case'], dict(jev=3, legacy=1, users=3))

    def test_reject_label_misalignment(self):
        for labels in (self.labels[:-1], self.labels[::-1], self.labels * 2):
            with self.assertRaises(ValueError):
                benchmark.compare(self.run, labels)

    def test_fixture_substitution_stops_before_provider(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(benchmark, 'SUITE', Path(tmp)), \
                patch.object(benchmark.jev, 'provider') as provider:
            Path(tmp, 'inputs.jsonl').write_text('{"id":"substituted","messages":[]}\n')
            with self.assertRaises(ValueError):
                benchmark.collect()
            provider.assert_not_called()

    def test_collect_uses_inputs_only(self):
        data = b'{"id":"demo","messages":[{"role":"user","content":"Draft it."}]}'
        with tempfile.TemporaryDirectory() as tmp, patch.object(benchmark, 'SUITE', Path(tmp)), \
                patch.object(benchmark, 'INPUTS', benchmark.hashlib.sha256(data).hexdigest()), \
                patch.object(benchmark.jev, 'provider', return_value=object()), \
                patch.object(benchmark.jev, 'collect', return_value=[]) as collect, \
                patch.object(benchmark, 'predictions') as predict:
            Path(tmp, 'inputs.jsonl').write_bytes(data)
            benchmark.collect()
            events = [dict(id='1', kind='user', text='Draft it.', at=1)]
            self.assertEqual(collect.call_args.args[:2], (events, 'demo'))
            predict.assert_called_once_with({'demo': events}, {'demo': []})
