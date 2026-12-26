"""Offline advisory checks using only synthetic inputs."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import action_detector
import shadow


def line(kind, **payload):
    return json.dumps(dict(type=kind, timestamp=1, payload=payload)).encode() + b"\r\n"


def user(text):
    item = dict(type="UserMessage", content=[dict(text=text)])
    return line("event_msg", type="item_completed", item=item)


class Shadow(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(action_detector, "provider", side_effect=AssertionError))
        self.home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        (self.home/"sessions").mkdir()
        self.path = self.home/"sessions/rollout-demo.jsonl"
        self.output = self.home/"shadow"
        self.action = dict(namespace="demo", name="example", input="private")
        self.call = line("response_item", type="custom_tool_call", call_id="abc", **self.action)
        self.rows = [line("session_meta", id="demo"), user("initial"), user("correction"), self.call]
        self.path.write_bytes(b"".join(self.rows))

    def cli(self, *args):
        argv = ["shadow", "--session", "demo", "--codex-home", str(self.home),
                "--output", str(self.output), *args]
        with patch.object(sys, "argv", argv), contextlib.redirect_stderr(io.StringIO()):
            shadow.main()

    def test_snapshot_and_no_clobber(self):
        self.cli()
        raw = self.output.read_bytes()
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(b"private", raw)
        self.assertNotIn(b"initial", raw)
        self.assertEqual(json.loads(raw)["status"], "unavailable")
        with self.assertRaises(SystemExit):
            self.cli()
        self.assertEqual(self.output.read_bytes(), raw)

    def evidence(self):
        case = dict(id="abc", request="initial", action=json.dumps(self.action, sort_keys=True),
                    register=dict(goal="initial", constraints=["correction"], acceptance=[],
                                  rejected=[], approvals=[]))
        def post(payload):
            return {k: dict(type="choice", choice="yes", confidence=1.,
                            probabilities={"yes": 1., "no": 0.}) for k in payload["questions"]}
        tape = action_detector.collect(case, post)
        return {"abc": dict(case=case, tape=tape,
                            prefix_sha256=hashlib.sha256(self.path.read_bytes()).hexdigest())}

    def test_prefix_and_original_request(self):
        evidence = self.evidence()
        rows = list(shadow.observe(self.rows + [self.call, user("later")], "demo", evidence))
        self.assertEqual([r["status"] for r in rows], ["warn"])
        self.rows[2] = user("new correction")
        with self.assertRaises(ValueError):
            list(shadow.observe(self.rows, "demo", evidence))

    def test_late_evidence_at_idle_eof(self):
        evidence = self.evidence()
        entry = evidence["abc"]
        expected = shadow.decision(action_detector.replay(entry["case"], entry["tape"]))
        tape = self.home/"evidence"

        def publish(data):
            temp = self.home/"next"
            temp.write_text(json.dumps(data))
            temp.replace(tape)

        def wait_for(count):
            until = time.monotonic() + 5
            while time.monotonic() < until:
                if self.output.exists() and self.output.read_bytes().count(b"\n") >= count:
                    return list(map(json.loads, self.output.read_text().splitlines()))
                time.sleep(.02)
            self.fail("no shadow row")

        publish({})
        with self.path.open("ab") as stream:
            stream.write(b"{")
        with subprocess.Popen([sys.executable, "-B", shadow.__file__, "--follow",
                               "--session", "demo", "--codex-home", self.home,
                               "--tape", tape, "--output", self.output],
                              stderr=subprocess.PIPE) as proc:
            try:
                first, = wait_for(1)
                self.assertEqual(first["status"], "unavailable")
                publish(evidence)
                old, update = wait_for(2)
                self.assertEqual(old, first)
                self.assertIs(update["update"], True)
                self.assertEqual({k: update[k] for k in expected}, expected)
                publish(evidence)
                time.sleep(.35)
                self.assertIsNone(proc.poll())
                entry["prefix_sha256"] = "0"*64
                publish(evidence)
                self.assertGreater(proc.wait(timeout=5), 0)
                self.assertNotIn(b"private", proc.stderr.read())
                self.assertEqual(wait_for(2), [first, update])
            finally:
                if proc.poll() is None:
                    proc.terminate()

    def test_split_append(self):
        chunks = [b"a\n", b"b\xc3", b"", b"\xa9\n"]
        stream = unittest.mock.Mock()
        stream.readline.side_effect = chunks
        lines = shadow.lines(stream, True)
        self.assertEqual(next(lines), b"a\n")
        with patch.object(shadow.time, "sleep") as sleep:
            self.assertEqual(next(lines), "bé\n".encode())
            sleep.assert_called_once()

    def test_invalid_tape_leaves_no_snapshot(self):
        tape = self.home/"tape"
        for raw in ['{"abc":{}, "abc":{}}', '{"other":{}}', '{"abc":null}']:
            tape.write_text(raw)
            with self.assertRaises(SystemExit):
                self.cli("--tape", str(tape))
            self.assertFalse(self.output.exists())

    def test_incomplete_snapshot(self):
        self.path.write_bytes(self.path.read_bytes() + b"{")
        with self.assertRaises(SystemExit):
            self.cli()
        self.assertFalse(self.output.exists())

    def test_conflicting_call_id(self):
        for kind, action in [("function_call", self.action),
                             ("custom_tool_call", dict(self.action, input="changed"))]:
            other = line("response_item", type=kind, call_id="abc", **action)
            self.path.write_bytes(b"".join(self.rows + [other]))
            with self.assertRaises(SystemExit):
                self.cli()
            self.assertFalse(self.output.exists())

    def test_unrelated_partial_log_does_not_hide_target(self):
        self.path.with_name("rollout-other.jsonl").write_bytes(b"{")
        self.cli()
        self.assertEqual(json.loads(self.output.read_text())["id"], "abc")

    def test_require_matching_root_header(self):
        for header in [b"", line("session_meta", id="other"),
                       line("session_meta", id="demo", agent_path="/root/sub")]:
            self.path.write_bytes(header)
            with self.assertRaises(SystemExit):
                self.cli()
            self.assertFalse(self.output.exists())

    def test_validate_later_session_metadata(self):
        prefix = self.rows[:2]
        rest = [user("another request"), self.call]
        for header in [line("session_meta", id="other"),
                       line("session_meta", id="demo", agent_path="/root/sub")]:
            with self.assertRaises(ValueError):
                list(shadow.observe(prefix + [header] + rest, "demo", {}))
        rows = list(shadow.observe(prefix + [self.rows[0]] + rest, "demo", {}))
        self.assertEqual([r["id"] for r in rows], ["abc"])
