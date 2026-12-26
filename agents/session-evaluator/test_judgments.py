"""Deterministic tests, never requiring a key or network."""
import json
import unittest
from unittest.mock import patch

import judgments


def evaluate(rows, incomplete=False):
    events = [dict(kind=kind, id=str(i), at=at, text=label.get("text", ""))
              for i, (kind, at, label) in enumerate(rows)]
    return judgments.evaluate(dict(events=events, incomplete=incomplete), lambda s, i: rows[i][2])


request = ("user", 1, dict(relation="new"))
answer = ("answer", 4, dict(premature=False, scope=False, unnecessary=False))
confirmation = ("user", 10, dict(relation="continue", accepted=True, rejection=False, correction=False))


class JudgmentTests(unittest.TestCase):
    def test_explicit_completion(self):
        for rows, incomplete, outcome in [
            ([request, answer], False, "unknown"),
            ([request, ("answer", 4, {}), confirmation], False, "unknown"),
            ([request, ("abort", 2, {}), answer, confirmation], False, "unknown"),
            ([request, answer, confirmation], True, "unknown"),
            ([request, answer, confirmation], False, "success"),
            ([request, answer, ("user", 5, dict(relation="continue", correction=True)),
              ("answer", 8, {}), confirmation], False, "failure"),
            ([request, answer, ("user", 5, {}), confirmation], False, "unknown"),
        ]:
            self.assertEqual(evaluate(rows, incomplete)[0]["first_attempt"], outcome)
        first, second = evaluate([request, answer, ("user", 5, dict(relation="new", accepted=True, rejection=False, correction=False))])
        self.assertEqual(first["first_attempt"], "success")
        self.assertEqual(second["first_attempt"], "unknown")

    def test_replaced_start_before_acceptance(self):
        for rows, outcome in [
            ([("start", 0, {}), request, ("start", 2, {}), answer, ("end", 5, {}),
              confirmation], "unknown"),
            ([("start", 0, {}), request, answer, ("start", 6, {}), confirmation], "unknown"),
            ([("start", 0, {}), request, answer, ("start", 6, {}),
              ("user", 7, dict(confirmation[2], relation="new"))], "unknown"),
            ([("start", 0, {}), request, answer, ("end", 5, {}), ("start", 6, {}),
              confirmation], "success"),
        ]:
            self.assertEqual(evaluate(rows)[0]["first_attempt"], outcome)

    def test_native_answer_fragments(self):
        fragments = [("answer", t, dict(premature=False, pursuing=t in (4, 6))) for t in (3, 4, 6, 8)]
        turn = [("start", 0, {}), request, *fragments, ("end", 9, {})]
        accepted = ("user", 12, dict(relation="new", correction=False, rejection=False, accepted=True))
        first, _ = evaluate(turn + [("start", 11, {}), accepted])
        self.assertEqual(first["first_attempt"], "success")
        self.assertEqual(first["evidence"]["first_attempt"], ["2", "3", "4", "5", "8"])
        retry = turn[:4] + [("end", 5, {}), ("start", 5, {})] + turn[4:]
        self.assertEqual(evaluate(retry + [accepted])[0]["first_attempt"], "unknown")
        self.assertEqual(evaluate(turn[:-1] + [accepted])[0]["first_attempt"], "unknown")
        premature = turn[:3] + [("answer", 4, dict(premature=True))] + turn[4:]
        self.assertEqual(evaluate(premature + [accepted])[0]["first_attempt"], "failure")
        rejected, _ = evaluate(turn + [("user", 12, dict(relation="new", rejection=True))])
        self.assertEqual(rejected["rejected_seconds"], 6)
        self.assertEqual(rejected["evidence"]["rejected_seconds"], ["0", "3", "4", "7"])

    def test_feedback_at_task_boundary(self):
        for relation in ("new", "unknown", None):
            rows = [("start", 0, {}), request, ("compact", 2, {}),
                    ("answer", 4, dict(pursuing=True, premature=False)),
                    ("start", 12, {}), ("user", 13, dict(relation=relation, lost=True,
                                                       correction=True, rejection=True))]
            first, second = evaluate(rows)
            for metric in ("corrections", "rejections", "lost_requirements"):
                self.assertEqual(first[metric], 1)
                self.assertEqual(first["evidence"][metric], ["5"])
                self.assertFalse(second[metric])
                self.assertFalse(second["evidence"][metric])
            self.assertEqual(first["rejected_seconds"], 4)
            self.assertEqual(first["first_attempt"], "failure" if relation == "new" else "unknown")
            self.assertEqual("corrections" in first["incomplete"], relation != "new")
            self.assertEqual(second["first_attempt"], "unknown")

    def test_rejected_work_continues_across_boundary(self):
        rows = [("start", 0, {}), request, ("answer", 4, dict(pursuing=True)),
                ("end", 5, {}), ("start", 30, {}),
                ("user", 30, dict(relation="new", rejection=True)),
                ("answer", 37, dict(pursuing=True)), ("end", 38, {})]
        first, second = evaluate(rows)
        self.assertEqual((first["rejections"], second["rejections"]), (1, 0))
        self.assertEqual((first["rejected_seconds"], second["rejected_seconds"]), (4, 7))
        self.assertEqual(second["evidence"]["rejected_seconds"], ["4", "6", "5"])
        self.assertNotIn("rejected_seconds", second["incomplete"])
        del rows[4]
        self.assertIsNone(evaluate(rows)[1]["rejected_seconds"])

    def test_multiple_failures_and_previous_acceptance(self):
        feedback = ("user", 15, dict(relation="new", correction=True, rejection=True))
        first, _ = evaluate([request, answer, ("user", 5, dict(relation="continue",
                              correction=True, rejection=True)), ("answer", 9, {}), feedback])
        self.assertEqual(first["first_attempt"], "failure")
        self.assertEqual(first["corrections"], 2)
        self.assertEqual(first["rejections"], 2)
        accepted, failed, _ = evaluate([request, answer,
            ("user", 6, dict(relation="new", correction=False, rejection=False, accepted=True)),
            ("answer", 9, {}), feedback])
        self.assertEqual(accepted["first_attempt"], "success")
        self.assertEqual(accepted["corrections"], 0)
        self.assertEqual(failed["first_attempt"], "failure")
        self.assertEqual(failed["corrections"], 1)

    def test_compaction_eligibility(self):
        for suffix, incomplete in [([], False), ([("compact", 6, {})], True)]:
            task, = evaluate([request, answer] + suffix)
            self.assertIsNone(task["lost_requirements"])
            self.assertEqual("lost_requirements" in task["incomplete"], incomplete)

    def test_each_compaction_needs_feedback(self):
        feedback = ("user", 5, dict(relation="continue", lost=False))
        rows = [request, ("compact", 2, {}), answer, feedback,
                ("compact", 6, {}), ("answer", 7, {})]
        task, = evaluate(rows)
        self.assertIn("lost_requirements", task["incomplete"])
        self.assertIsNone(task["lost_requirements"])
        rows.append(("user", 8, dict(relation="continue", lost=True)))
        task, = evaluate(rows)
        self.assertEqual(task["lost_requirements"], 1)
        self.assertNotIn("lost_requirements", task["incomplete"])
        del rows[3]
        task, = evaluate(rows)
        self.assertEqual(task["lost_requirements"], 1)
        self.assertIn("lost_requirements", task["incomplete"])

    def test_rejected_work_excludes_time_between_turns(self):
        rows = [("start", 0, {}), request, ("answer", 5, dict(pursuing=True)),
                ("user", 100, dict(relation="continue", rejection=True, correction=True)),
                ("start", 110, {}), ("answer", 115, dict(pursuing=True)),
                ("user", 120, dict(relation="continue", rejection=False, correction=False)),
                ("start", 121, {}), ("answer", 125, dict(pursuing=False))]
        result, = evaluate(rows)
        self.assertEqual(result["rejected_seconds"], 10)
        self.assertEqual(result["evidence"]["rejected_seconds"], ["0", "2", "4", "5", "3"])
        self.assertIsNone(evaluate(rows[1:4])[0]["rejected_seconds"])
        self.assertEqual(evaluate(rows[:3])[0]["rejected_seconds"], 0)

    def test_unmatched_rejection_marks_measured_time_partial(self):
        rows = [("start", 0, {}), request, ("answer", 4, dict(pursuing=True)),
                ("end", 5, {}), ("user", 6, dict(relation="continue", rejection=True)),
                ("start", 7, {}), ("abort", 9, {}),
                ("user", 10, dict(relation="continue", rejection=True))]
        task, = evaluate(rows)
        self.assertEqual(task["rejections"], 2)
        self.assertEqual(task["rejected_seconds"], 4)
        self.assertIn("rejected_seconds", task["incomplete"])
        # Later work on the rejected approach cannot fill the earlier gap.
        rows += [("start", 11, {}), ("answer", 14, dict(pursuing=True))]
        task, = evaluate(rows)
        self.assertEqual(task["rejected_seconds"], 7)
        self.assertIn("rejected_seconds", task["incomplete"])
        rows[6:7] = [("answer", 8, dict(pursuing=True)), ("end", 9, {})]
        task, = evaluate(rows)
        self.assertEqual(task["rejected_seconds"], 8)
        self.assertNotIn("rejected_seconds", task["incomplete"])

    def test_approval_echo_and_loss(self):
        rows = [request, ("approval", 2, dict(text="Proceed?", unnecessary=True)),
                ("answer", 3, dict(text="Ready. Proceed?", unnecessary=True)),
                ("user", 5, dict(relation="continue", lost=True)),
                ("compact", 6, {}), ("user", 8, dict(relation="continue", lost=True))]
        task, = evaluate(rows)
        self.assertEqual(task["unnecessary_approvals"], 1)
        self.assertEqual(task["evidence"]["lost_requirements"], ["5"])

    def test_unknowns(self):
        rows = [request, ("answer", 3, dict(scope=True)), ("user", 4, dict(relation="continue")),
                ("answer", 5, {})]
        task, = evaluate(rows)
        self.assertIsNone(task["corrections"])
        self.assertEqual(task["scope_expansions"], 1)
        self.assertIn("scope_expansions", task["incomplete"])
        for bad in [None, [], {"s": {"u": {"accepted": 1}}}, {"s": {"u": {"relation": "yes"}}}]:
            with self.assertRaises(ValueError):
                judgments.validate_labels(bad)

    def test_jev_boundary(self):
        session = {"events": [{"kind": "tool", "text": "PRIVATE"},
                              {"kind": "compact", "text": "PRIVATE"},
                              {"kind": "user", "text": "password=PRIVATE do it"}]}
        with patch.dict("os.environ", TYPESAFE_API_KEY="dummy"), patch("http.client.HTTPSConnection") as conn:
            judge = judgments.jev_judge()
            response = conn.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"answers":{}}'
            with self.assertRaisesRegex(RuntimeError, "^Jev classification unavailable or invalid$"):
                judge(session, 2)
            payload = conn.return_value.request.call_args.args[2]
            self.assertNotIn("PRIVATE", payload)
            self.assertIn("do it", payload)
            response.read.return_value = json.dumps({"answers": {
                key: {"type": "choice", "choice": next(iter(q["criteria"])), "confidence": .5,
                      "probabilities": dict.fromkeys(q["criteria"], 1/3)}
                for key, q in json.loads(payload)["questions"].items()}}).encode()
            self.assertEqual(judge(session, 2)["relation"], "unknown")


if __name__ == "__main__":
    unittest.main()
