"""Frozen offline decision tests for pending proposals and uncertain permissions."""
import unittest
from copy import deepcopy

import register_jev as v1
import register_v2 as v2
from test_register_jev import answers, events


def play(stream, *actions):
    choices = iter(actions)
    sent = []

    def post(payload):
        sent.append(deepcopy(payload))
        return answers(payload, **next(choices))

    tape = v2.collect(stream, "dev", post)
    assert next(choices, None) is None
    return list(v2.replay(stream, "dev", tape)), sent


class RegisterV2Tests(unittest.TestCase):
    def test_v1_frozen(self):
        stream = events("user", "approval", "user", "user")
        tape = v1.collect(stream, "dev", answers)
        self.assertEqual(tape[-1]["prefix"], "17e0083366b4f49adc839678b1e5c283b1d11eec72c5b1ecc97312b9386eb83e")
        self.assertEqual(len(list(v1.replay(stream, "dev", tape))), 4)
        with self.assertRaises(ValueError):
            list(v2.replay(stream, "dev", tape))

    def test_delayed_assent(self):
        rows, sent = play(events("user", "approval", "user", "compact", "user"),
                          {}, {}, dict(grant="clarify"), dict(grant="linked"))
        self.assertFalse(rows[2]["state"]["approvals"])
        self.assertEqual(rows[-1]["approval_context"], {"source5": "source2"})
        self.assertEqual(sent[-1]["state"]["pending"]["text"], "card2")
        self.assertNotIn("adopt", sent[-1]["questions"]["grant"]["criteria"])

    def test_explanation_and_replacement(self):
        for action, target in [("clarify", "source2"), ("new", "source4")]:
            rows, _ = play(events("user", "answer", "user", "answer", "user"),
                           {}, {}, dict(grant="clarify"), dict(pending_action=action),
                           dict(grant="adopt"))
            self.assertEqual(rows[-1]["state"]["goal"], [target, "source5"])
            self.assertEqual(rows[-1]["approval_context"], {"source5": target})

    def test_expire_proposals(self):
        for stop in (dict(task="new"), dict(task="cancel"), dict(task="complete"),
                     dict(rejection="yes"), dict(grant="none"), dict(grant="unknown")):
            rows, sent = play(events("user", "approval", "user", "user"),
                              {}, {}, {"grant": "clarify", **stop}, {})
            self.assertNotIn("linked", sent[-1]["questions"]["grant"]["criteria"])
            self.assertFalse(rows[-1]["approval_context"])
        rows, _ = play(events("user", "answer", "user"), {}, {}, dict(task="new", grant="adopt"))
        self.assertFalse(rows[-1]["state"]["approvals"])
        self.assertEqual(rows[-1]["state"]["goal"], ["source3"])

    def test_suspend_specific_grant_then_fresh_authorization(self):
        stream = events("user", "user", "answer", "user", "user", "user", "user")
        rows, sent = play(stream, {}, dict(grant="direct", constraint="yes"), {},
                          dict(grant="adopt", constraint="yes"), dict(revoke_1="unknown"),
                          dict(restore_0="yes"), dict(restore_0="yes", grant="direct"))
        self.assertEqual(rows[3]["approval_context"], {"source4": "source3"})
        for row in rows[4:6]:
            self.assertEqual(row["uncertain_approvals"], {"source4": "source5"})
            self.assertEqual(row["state"]["goal"], ["source1"])
            self.assertEqual(row["state"]["approvals"], ["source2"])
            self.assertEqual(row["state"]["constraints"], ["source2"])
            self.assertFalse(row["approval_context"])
        self.assertIn("card3", str(sent[-1]["state"]))
        self.assertNotIn("source4", str(sent))
        self.assertFalse(rows[-1]["uncertain_approvals"])
        self.assertEqual(rows[-1]["state"]["approvals"], ["source2", "source7"])
        self.assertEqual(rows[-1]["state"]["constraints"], ["source2"])

    def test_low_confidence_and_prefix_integrity(self):
        stream = events("user", "user", "user")

        def post(p):
            a = answers(p, grant="direct" if p["state"]["current"]["text"] == "card2" else "none")
            if "revoke_0" in a:
                a["revoke_0"]["confidence"] = .1
            return a

        tape = v2.collect(stream, "dev", post)
        self.assertEqual(v2.abstentions(tape), 1)
        self.assertEqual(list(v2.replay(stream, "dev", tape))[-1]["uncertain_approvals"],
                         {"source2": "source3"})
        self.assertEqual(tape[:2], v2.collect(stream[:2], "dev", post))
        for bad in (tape[:-1], tape[::-1], tape + tape[-1:], [dict(tape[0], prefix="bad"), *tape[1:]]):
            with self.assertRaises(ValueError):
                list(v2.replay(stream, "dev", bad))
        with self.assertRaises(ValueError):
            v2.collect(stream, "dev", lambda p: {**post(p), "restore_1": {}})
