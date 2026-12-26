"""Offline reducer and provider-boundary tests on invented examples."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

import register_jev as jev


def events(*roles):
    return [dict(id=f"source{i}", kind=kind, text=f"card{i}", at=i)
            for i, kind in enumerate(roles, 1)]


def answers(payload, **choices):
    result = {}
    for key, q in payload["questions"].items():
        criteria = q["criteria"]
        default = next(c for c in ("continue", "none", "no", "unchanged") if c in criteria)
        chosen = choices.pop(key, default)
        result[key] = dict(type="choice", choice=chosen, confidence=1.,
                           probabilities={k: float(k == chosen) for k in criteria})
    if choices:
        raise AssertionError(choices)
    return result


def play(stream, *actions):
    queue = iter(actions)
    tape = jev.collect(stream, "dev", lambda p: answers(p, **next(queue)))
    assert next(queue, None) is None
    with patch.object(jev, "provider", side_effect=AssertionError):
        return list(jev.replay(stream, "dev", json.loads(json.dumps(tape))))


class RegisterJevTests(unittest.TestCase):
    def test_scoped_permissions_and_releases(self):
        rows = play(events("user", "approval", "user", "compact", "approval", "user", "user", "user"),
                    dict(task="new", constraint="yes"), {}, dict(grant="linked", constraint="yes"),
                    {}, dict(grant="linked", constraint="yes"), dict(revoke_0="yes"),
                    dict(release_0="yes"))
        self.assertEqual(rows[2]["state"], rows[3]["state"])
        self.assertEqual(rows[5]["approval_context"], {"source3": "source2", "source6": "source5"})
        self.assertEqual(rows[6]["approval_context"], {"source6": "source5"})
        self.assertEqual(rows[6]["state"]["constraints"], ["source1", "source6"])
        self.assertEqual(rows[7]["state"]["unresolved"], ["source1", "source6"])
        self.assertEqual(rows[7]["state"]["constraints"], ["source6"])

    def test_adoptions_and_completion(self):
        rows = play(events("user", "answer", "user", "answer", "user", "user", "user",
                           "user", "user", "user"),
                    dict(task="new", rejection="yes"), {}, dict(grant="adopt"),
                    {}, dict(grant="adopt"), dict(revoke_0="yes"), dict(revoke_0="yes"),
                    dict(task="complete"), dict(status="resume"), dict(task="new"))
        self.assertEqual(rows[5]["state"]["goal"], ["source4", "source5"])
        self.assertEqual(rows[6]["state"]["goal"], ["source1"])
        self.assertFalse(rows[6]["approval_context"])
        self.assertEqual(rows[7]["state"]["rejected"], ["source1"])
        self.assertFalse(rows[7]["state"]["unresolved"])
        self.assertFalse(rows[8]["state"]["unresolved"])
        self.assertEqual(rows[9]["state"]["unresolved"], ["source10"])
        self.assertFalse(rows[9]["state"]["rejected"])

    def test_warning_evidence_and_pauses(self):
        rows = play(events("user", "user", "user", "commentary", "user", "answer",
                           "user", "answer"), dict(task="new"), dict(rejection="yes"),
                    dict(rejection="yes", constraint="yes"), dict(conflict_1="yes"),
                    dict(status="pause"), dict(status="resume"),
                    dict(scope="yes", proof_gap="yes", open_stop="yes"))
        self.assertEqual(rows[3]["warnings"], [dict(kind="rejected", sources=["source3", "source4"])])
        self.assertFalse(rows[5]["warnings"])
        self.assertEqual(rows[7]["warnings"], [
            dict(kind="scope", sources=["source1", "source8"]),
            dict(kind="proof_gap", sources=["source1", "source8"]),
            dict(kind="open_stop", sources=["source1", "source3", "source8"])])
        for i in (3, 5, 7):
            self.assertEqual(rows[i]["state"], rows[i-1]["state"])

    def test_causal_payloads_and_binding(self):
        stream = events("user", "approval", "user", "answer")
        stream[2]["text"] = '<send_user_message_question_reply>[{"question":"quoted", "answer":"reply"}]</send_user_message_question_reply>'

        def capture(items):
            sent = []

            def post(payload):
                sent.append(deepcopy(payload))
                return answers(payload)

            return jev.collect(items, "private-id", post), sent

        tape, sent = capture(stream)
        for i in range(len(stream)):
            self.assertEqual(capture(stream[:i]), (tape[:i], sent[:i]))
        for marker in ("source", "private-id", "quoted"):
            self.assertNotIn(marker, json.dumps(sent))
        self.assertEqual(sent[2]["state"]["current"]["text"], "reply")
        self.assertNotIn("adopt", sent[2]["questions"]["grant"]["criteria"])
        for attr, value in [("kind", "answer"), ("text", "changed"), ("id", "other"), ("at", 42)]:
            with self.assertRaises(ValueError):
                list(jev.replay([dict(stream[0], **{attr: value}), *stream[1:]], "private-id", tape))
        with self.assertRaises(ValueError):
            list(jev.replay(stream, "wrong", tape))
        altered = deepcopy(tape)
        altered[0]["answers"]["grant"]["confidence"] = .9
        with self.assertRaises(ValueError):
            list(jev.replay(stream, "private-id", altered))

    def test_abstention_and_invalid_choices(self):
        stream = events("user")

        def uncertain(p):
            a = answers(p, grant="direct", constraint="unknown")
            a["grant"]["confidence"] = .50
            return a

        tape = jev.collect(stream, "dev", uncertain)
        self.assertEqual(jev.abstentions(tape), 2)
        row, = jev.replay(stream, "dev", tape)
        self.assertFalse(row["state"]["approvals"])
        self.assertFalse(row["state"]["constraints"])
        for change in (dict(choice="linked"), dict(confidence=True), dict(confidence=float("nan")),
                       dict(choice="none"), dict(probabilities={}), dict(type="free"),
                       dict(extra="text")):
            def bad(p):
                a = uncertain(p)
                a["grant"].update(change)
                return a
            with self.assertRaises(ValueError):
                jev.collect(stream, "dev", bad)
        with self.assertRaises(ValueError):
            jev.collect(stream, "dev", lambda p: {**answers(p), "release_9": {}})
        with self.assertRaises(ValueError):
            jev.collect(events("user", "answer"), "dev",
                        lambda p: {**answers(p), "grant": {}} if "grant" not in p["questions"] else answers(p))
