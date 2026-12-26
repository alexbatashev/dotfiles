"""Restoration must correspond to a grant accepted by the reducer."""
import unittest

from test_register_v2 import events, play


class RestoreTests(unittest.TestCase):
    def test_ineligible_assent_preserves_suspension(self):
        for task in ("unknown", "complete"):
            for grant in ("linked", "adopt"):
                with self.subTest(task=task, grant=grant):
                    rows, _ = play(events("user", "user", "user", "answer", "user"),
                                   {}, dict(grant="direct"), dict(revoke_0="unknown"),
                                   {}, dict(task=task, grant=grant, restore_0="yes"))
                    self.assertFalse(rows[-1]["state"]["approvals"])
                    self.assertEqual(rows[-1]["uncertain_approvals"], {"source2": "source3"})

    def test_withdrawing_initial_permission_preserves_task(self):
        for decision in ("unknown", "yes"):
            with self.subTest(decision=decision):
                rows, _ = play(events("user", "user", "user"),
                               dict(task="new", grant="direct", constraint="yes"),
                               dict(revoke_0=decision, release_0="no"), {})
                for row in rows[1:]:
                    self.assertEqual(row["state"]["goal"], ["source1"])
                    self.assertEqual(row["state"]["unresolved"], ["source1"])
                    self.assertFalse(row["state"]["approvals"])
                    self.assertFalse(row["state"]["constraints"])

    def test_withdraw_base_permission_under_adopted_goal(self):
        rows, _ = play(events("user", "answer", "user", "user", "user", "user", "user"),
                       dict(task="new", grant="direct"), {}, dict(grant="adopt"),
                       dict(revoke_0="yes"), dict(revoke_0="yes"),
                       dict(task="complete"), dict(task="cancel"))
        self.assertEqual(rows[3]["state"]["goal"], ["source2", "source3"])
        self.assertEqual(rows[4]["state"]["goal"], ["source1"])
        self.assertFalse(rows[5]["state"]["unresolved"])
        self.assertFalse(rows[6]["state"]["goal"])
