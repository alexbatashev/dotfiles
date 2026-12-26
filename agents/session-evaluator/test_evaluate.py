"""CLI and aggregate checks using temporary, synthetic records only."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import evaluate


class EvaluatorTests(unittest.TestCase):
    def test_denominators(self):
        def task(outcome, count, incomplete):
            return dict(first_attempt=outcome, incomplete=incomplete,
                        **{metric: count for metric in evaluate.METRICS})

        summary = evaluate.summarize([
            task("success", 0, []), task("failure", 3, []),
            task("unknown", 1, ["corrections"]), task("unknown", None, [])])
        self.assertEqual(summary["first_attempt"], dict(yes=1, no=1, unknown=2, rate=0.5))
        self.assertEqual(summary["corrections"], dict(
            total=4, per_inferred_task=1, complete_tasks=2, mean_per_complete_task=1.5))
        self.assertIsNone(evaluate.summarize([])["first_attempt"]["rate"])

    def test_source_coverage(self):
        session = dict(id="sample", sources=["codex", "t3"], incomplete=True,
                       events=[dict(id="u", kind="user", at=1, text="PRIVATE")])
        data = evaluate.report([session], None, "local")
        self.assertEqual(data["summary"]["coverage"]["incomplete_sessions"], 1)
        with redirect_stdout(StringIO()) as out:
            evaluate.show(data)
        self.assertIn("Incomplete source records", out.getvalue())
        self.assertNotIn("PRIVATE", out.getvalue())

    def test_stale_labels(self):
        session = {"id": "sample", "events": [{"id": "u", "kind": "user"}]}
        for labels in ({"other": {}}, {"sample": {"absent": {}}},
                       {"sample": {"u": {"scope": True}}}):
            with self.assertRaises(ValueError):
                evaluate.replay([session], labels)

    def test_live_homes_rejected_before_provider_or_source_access(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in (".codex", ".t3", "fixture"):
                (root / name).mkdir()
            (root / "alias").symlink_to(root / ".codex")
            (root / "fixture" / "userdata").symlink_to(root / ".t3")
            with (patch.object(Path, "home", return_value=root),
                  patch.object(evaluate.judgments, "jev_judge") as provider,
                  patch.object(evaluate.sources, "load") as load,
                  patch("sys.stderr")):
                for options in ([], ["--codex-home", root / ".codex"],
                                ["--t3-home", root / ".t3"], ["--codex-home", root / "alias"],
                                ["--t3-home", root / "fixture"], ["--codex-home", root]):
                    with patch("sys.argv", ["evaluate", "--jev", "--limit", "1", *map(str, options)]):
                        with self.assertRaises(SystemExit) as exc:
                            evaluate.main()
                        self.assertEqual(exc.exception.code, 2)
                load.assert_not_called()
                provider.assert_not_called()

    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cli = [sys.executable, "-B", evaluate.__file__, "--codex-home", tmp]
            sessions = root / "sessions"
            sessions.mkdir()
            rows = [
                ("session_meta", dict(id="sample", cwd="/example", source="cli")),
                ("event_msg", dict(type="item_completed", item=dict(
                    id="u", type="UserMessage", content=[dict(type="text", text="PRIVATE")]))),
                ("event_msg", dict(type="item_completed", item=dict(
                    id="a", type="AgentMessage", phase="final_answer",
                    content=[dict(type="Text", text="PRIVATE")]))),
            ]
            (sessions / "rollout-sample.jsonl").write_text("".join(
                json.dumps(dict(timestamp=f"2026-01-01T00:00:0{i}Z", type=kind, payload=data))
                + "\n" for i, (kind, data) in enumerate(rows)))
            labels = root / "labels.json"
            labels.write_text(json.dumps({"sample": {
                "u": {"relation": "new", "correction": False, "rejection": False,
                      "lost": False, "accepted": False},
                "a": {"premature": False, "scope": False, "unnecessary": False,
                      "pursuing": False}}}))
            for opts in ([], ["--labels", labels]):
                result = subprocess.check_output([*cli, "--json", *opts], text=True)
                self.assertNotIn("PRIVATE", result)
                data = json.loads(result)
                session, = data["sessions"]
                self.assertEqual(session["counts"]["user"], 1)
                self.assertIsNone(data["summary"]["first_attempt"]["rate"])
                if opts:
                    self.assertEqual(data["summary"]["first_attempt"]["unknown"], 1)
                    self.assertEqual(data["summary"]["coverage"]["fully_labeled_events"], 2)
                    self.assertEqual(session["events"][0]["judgment"]["relation"], "new")
            for opts in (["--limit", "0"], ["--jev"], ["--jev", "--labels", labels]):
                result = subprocess.run([*cli, *opts], capture_output=True)
                self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
