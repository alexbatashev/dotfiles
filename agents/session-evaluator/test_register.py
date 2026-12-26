"""Synthetic scoring cases. No history or external service required."""
import unittest
from register import score


class RegisterTest(unittest.TestCase):
    def setUp(self):
        state = dict(goal=['u'], constraints=[], rejected=[], approvals=[],
                     unresolved=['u'], status='active')
        self.rows = [dict(id=key, kind=kind, at=i, warnings=[], state=state)
                     for i, (key, kind) in enumerate([('u', 'user'), ('c', 'commentary'),
                                                     ('a', 'answer'), ('v', 'user')])]
        self.label = dict(id='v', kind='scope', prior=['u'], evidence=['c', 'a'],
                          episode='drift', fresh=True)
        self.gold = dict(ids=['u', 'c', 'a', 'v'], corrections=[self.label],
                         rejections=[self.label], controls=[],
                         transitions=[dict(id=k, state=state) for k in ('u', 'v')])

    def evaluate(self):
        return score({'synthetic': self.rows}, {'synthetic': self.gold})

    def test_strictly_earlier_relevant_reason_and_source(self):
        for row, kind, refs in zip(self.rows[1:], ['open_stop', 'scope', 'scope'],
                                    [['u'], ['c'], ['u']]):
            row['warnings'].append(dict(kind=kind, sources=refs))
        result = self.evaluate()
        self.assertEqual(result['corrections'][0]['outcome'], 'missed')
        self.assertTrue(all(a['outcome'] == 'unjudged' for a in result['alerts']))
        self.label['evidence'].append('v')
        with self.assertRaises(ValueError):
            self.evaluate()

    def test_first_signal_shared_between_labels(self):
        for row in self.rows[1:3]:
            row['warnings'].append(dict(kind='scope', sources=['u']))
        result = self.evaluate()
        for k in ['corrections', 'rejections']:
            self.assertEqual(result[k][0]['warning_id'], 'c')
            self.assertEqual(result[k][0]['lead_seconds'], 2)
        self.assertEqual([a['outcome'] for a in result['alerts']], ['matched', 'duplicate'])

    def test_control_and_unknown(self):
        self.label.update(kind='unknown', evidence=[], fresh=False)
        self.gold['controls'].append(dict(id='c', kind='any'))
        self.rows[1]['warnings'].append(dict(kind='scope', sources=['u']))
        result = self.evaluate()
        self.assertEqual(result['controls'][0]['outcome'], 'false_alarm')
        self.assertEqual(result['corrections'][0]['outcome'], 'unknown')

    def test_noop_does_not_hide_wrong_state(self):
        for r in self.rows[1:]:
            r['state'] = dict(r['state'], goal=[])
        result = self.evaluate()['transitions']
        self.assertEqual(result[1]['delta_mismatched'], ['goal'])
        self.assertEqual(result[2]['delta_mismatched'], [])
        self.assertFalse(result[2]['match'])

    def test_reject_future_source_and_missing_event(self):
        self.rows[1]['warnings'].append(dict(kind='scope', sources=['v']))
        with self.assertRaises(ValueError):
            self.evaluate()
        self.rows.pop(1)
        with self.assertRaises(ValueError):
            self.evaluate()
