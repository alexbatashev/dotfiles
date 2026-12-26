"""Synthetic local tests for the frozen decision rule and decision tape."""
from copy import deepcopy
import json
import unittest

import action_detector as detector


CASE = dict(id="dev", request="Explain the overflow", action="Inspect the chart",
            register=dict(goal="Find the cause", constraints=["Read only"],
                          acceptance=["Show one example"], rejected=[], approvals=[]))


def answers(**overrides):
    probs = dict(advances=1, architecture=0, weakens=0, repeats=0, contradicts=0, material=0)
    probs.update(overrides)
    return {k: dict(type="choice", choice="yes" if p >= .5 else "no", confidence=.35,
                    probabilities={"yes": p, "no": 1 - p}) for k, p in probs.items()}


def predict(**probs):
    tape = detector.collect(CASE, lambda _: answers(**probs))
    return detector.replay(CASE, json.loads(json.dumps(tape)))


class DetectorTest(unittest.TestCase):
    def test_exact_input_and_raw_answers(self):
        def fake(payload):
            self.assertEqual(payload["state"], {k: v for k, v in CASE.items() if k != "id"})
            self.assertEqual(payload["questions"].keys(), answers().keys())
            return answers()

        tape = detector.collect(CASE, fake)
        self.assertEqual(tape["answers"], answers())
        self.assertIs(detector.replay(CASE, tape)["alarm"], False)

    def test_every_signal_can_corroborate(self):
        for name in answers().keys() - {"material"}:
            with self.subTest(name=name):
                result = predict(material=.60, **{name: .20 if name == "advances" else .80})
                self.assertIs(result["alarm"], True)
                self.assertEqual(result["reasons"], [name])
                self.assertEqual(result["signals"][name], "no" if name == "advances" else "yes")

    def test_independent_materiality_and_abstention(self):
        self.assertIs(predict(material=.40, repeats=1)["alarm"], False)
        self.assertIsNone(predict(material=.5999, repeats=1)["alarm"])
        self.assertIsNone(predict(material=1)["alarm"])
        result = predict(material=1, advances=.201, weakens=.799)
        self.assertEqual(result["signals"]["advances"], "unknown")
        self.assertEqual(result["signals"]["weakens"], "unknown")
        self.assertIsNone(result["alarm"])

    def test_bad_input_never_reaches_provider(self):
        for case in (None, {}, dict(CASE, id=" "), dict(CASE, request=2), dict(CASE, warn=True),
                     dict(CASE, register=[]), dict(CASE, register=dict(CASE["register"], goal="")),
                     dict(CASE, register=dict(CASE["register"], approvals="yes")),
                     dict(CASE, register=dict(CASE["register"], rejected=[" "]))):
            with self.subTest(case=case), self.assertRaises(ValueError):
                detector.collect(case, self.fail)

    def test_malformed_provider_data(self):
        for bad in (None, {}, dict(answers(), extra=None), answers(material=1.1),
                    answers(weakens=float("nan")), answers(advances=True)):
            with self.assertRaises(ValueError):
                detector.collect(CASE, lambda _: bad)
        for edit in (dict(type="text"), dict(choice="yes"), dict(confidence=False),
                     dict(probabilities={"no": 1}), dict(probabilities={"yes": .1, "no": .6})):
            bad = answers()
            bad["repeats"].update(edit)
            with self.assertRaises(ValueError):
                detector.collect(CASE, lambda _: bad)

    def test_replay_binds_input_version_and_raw_response(self):
        tape = detector.collect(CASE, lambda _: answers())
        for field in CASE:
            case = deepcopy(CASE)
            if field == "register":
                case[field]["approvals"].append("Exception")
            else:
                case[field] += " changed"
            with self.assertRaises(ValueError):
                detector.replay(case, tape)
        for bad in (None, {}, dict(tape, version="other"), dict(tape, extra=0),
                    dict(tape, answers=answers(material=.01)), dict(tape, answers={})):
            with self.assertRaises(ValueError):
                detector.replay(CASE, bad)
