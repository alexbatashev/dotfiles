"""Small, synthetic histories only."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from compression import zstd

from sources import load, PREFIX


class SourcesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "sessions").mkdir()

    def rollout(self, uid, rows, compressed=False, source="cli"):
        path = self.root / "sessions" / f"rollout-{uid}.jsonl"
        payload = [("session_meta", dict(id=uid, source=source))] + rows
        data = "".join(json.dumps(dict(timestamp=f"2026-01-01T00:00:{i:02}Z",
                                       type=kind, payload=p)) + "\n"
                       for i, (kind, p) in enumerate(payload)).encode()
        if compressed:
            path = path.with_suffix(".jsonl.zst")
            data = zstd.compress(data)
        path.write_bytes(data)
        return path

    def test_compressed_and_mirrors(self):
        rows = [
            ("event_msg", dict(type="task_started")),
            ("response_item", dict(type="message", role="user", content=[dict(text="ask")])),
            ("event_msg", dict(type="user_message", message="ask")),
            ("response_item", dict(type="function_call", call_id="q", name="request_user_input_async",
                                   arguments=json.dumps(dict(questions=[dict(title="permission?")])))),
            ("event_msg", dict(type="item_completed", item=dict(id="q", type="AgentMessage",
                               phase="final_answer", content=[dict(text="permission?")]))),
            ("response_item", dict(type="custom_tool_call_output", call_id="d",
                                   output="Command blocked by PreToolUse hook: private")),
            ("compacted", dict(message="private")),
            ("event_msg", dict(type="agent_message", message="answer")),
            ("event_msg", dict(type="task_complete")),
        ]
        self.rollout("c", rows, compressed=True)
        self.rollout("child", rows, source={"subagent": {}})
        session, = load(self.root, None)
        events = session["events"]
        self.assertEqual([e["kind"] for e in events],
                         ["start", "user", "approval", "denial", "compact", "answer", "end"])
        self.assertEqual(events[1]["id"], "line-4")
        self.assertEqual(events[-1]["at"] - events[0]["at"], 8)
        self.assertNotIn("private", str(events))
        self.assertFalse(session["incomplete"])
        self.assertEqual(list(load(self.root, None, since=events[-1]["at"]+1)), [])

    def test_fallback_and_partial(self):
        def message(role, text, phase=None):
            return "response_item", dict(type="message", role=role, phase=phase,
                                         content=[dict(type="input_text", text=text)])
        path = self.rollout("a", [message("user", "# AGENTS.md instructions"),
                                  message("user", "ask"), message("assistant", "status", "commentary"),
                                  message("assistant", "answer", "final_answer")])
        with path.open("ab") as f:
            f.write(b'{"truncated"')
        session, = load(self.root, None)
        self.assertEqual([e["text"] for e in session["events"]], ["ask", "answer"])
        self.assertTrue(session["incomplete"])

    def test_t3_alias_and_requests(self):
        self.rollout("native", [("event_msg", dict(type="user_message", message="ask"))])
        db = sqlite3.connect(self.root / "statev2.sqlite")
        db.executescript(f"""
            CREATE TABLE {PREFIX}provider_threads(thread_id,provider,payload_json);
            INSERT INTO {PREFIX}provider_threads VALUES('t','codex','{{"nativeThreadRef":{{"nativeId":"native"}}}}');
            CREATE TABLE {PREFIX}messages(thread_id,message_id,role,created_at,payload_json,streaming,run_id);
            INSERT INTO {PREFIX}messages VALUES('t','m','user',1767225601,'{{"text":"ask","createdBy":"user"}}',0,'r');
            INSERT INTO {PREFIX}messages VALUES('t','n','user',1767225602,'{{"text":"ignore","createdBy":"agent"}}',0,'r');
            CREATE TABLE {PREFIX}runtime_requests(thread_id,runtime_request_id,created_at,resolved_at,payload_json);
            INSERT INTO {PREFIX}runtime_requests VALUES('t','q',1767225603,1767225604,'{{"decision":"decline"}}');
        """)
        db.close()
        session, = load(self.root, self.root, session_id=["t", "native"], limit=1)
        self.assertEqual(session["sources"], ["codex", "t3"])
        self.assertEqual([e["kind"] for e in session["events"]], ["user", "approval", "denial"])
        self.assertEqual(list(load(None, self.root, session_id="missing")), [])
        self.assertEqual(list(load(None, self.root))[0]["events"][0]["id"], "m")

    def test_multiple_rollouts_and_partial_mirrors(self):
        for sid in ("a", "b"):
            self.rollout(sid, [
                ("event_msg", dict(type="task_started")),
                ("event_msg", dict(type="user_message", message=sid)),
                ("response_item", dict(type="message", role="user", content=[dict(text=sid)])),
                ("response_item", dict(type="message", role="user", content=[dict(text="again")])),
                ("event_msg", dict(type="task_complete")),
            ])
        db = sqlite3.connect(self.root / "statev2.sqlite")
        db.executescript(f"""
            CREATE TABLE {PREFIX}provider_threads(thread_id,provider,payload_json);
            INSERT INTO {PREFIX}provider_threads VALUES('t','codex','{{"nativeThreadRef":{{"nativeId":"a"}}}}');
            INSERT INTO {PREFIX}provider_threads VALUES('t','codex','{{"nativeThreadRef":{{"nativeId":"b"}}}}');
            CREATE TABLE {PREFIX}messages(thread_id,message_id,role,created_at,payload_json,streaming,run_id);
            INSERT INTO {PREFIX}messages VALUES('t','m','user',1767225602,'{{"text":"a","createdBy":"user"}}',0,'r');
            INSERT INTO {PREFIX}messages VALUES('t','n','user',1767225606,'{{"text":"fix","createdBy":"user"}}',0,'r');
            INSERT INTO {PREFIX}messages VALUES('t','p','assistant',1767225607,'{{"text":"progress"}}',0,'r');
            INSERT INTO {PREFIX}messages VALUES('t','f','assistant',1767225608,'{{"text":"done"}}',0,'r');
            CREATE TABLE {PREFIX}runs(thread_id,run_id,requested_at,completed_at,status);
            INSERT INTO {PREFIX}runs VALUES('t','r',1767225601,1767225609,'completed');
        """)
        db.close()
        s, = load(self.root, self.root, session_id="b")
        self.assertCountEqual([e["text"] for e in s["events"] if e["kind"] == "user"],
                              ["a", "b", "again", "again", "fix"])
        self.assertEqual(len([e for e in s["events"] if e["kind"] == "start"]), 2)
        t3, = load(None, self.root)
        self.assertTrue(t3["incomplete"])
        self.assertEqual([e["text"] for e in t3["events"] if e["kind"] == "answer"], ["done"])

    def test_t3_wrappers_and_repeated_prompt(self):
        from sources import unmatched, event
        native = [
            event("1", "user", 10, 'inspect\n\n[Attached image "a.png" is saved at: /example/a.png]\n'),
            event("2", "user", 60, "This thread's goal is already set. Do not call create_goal. "
                  "Start working on it now: check"),
            event("3", "user", 90, "see [File: a.rs; ref=123]\n\n<t3_context id='1'>...</t3_context>"),
        ]
        projected = [event("t1", "user", 1, "inspect"), event("t2", "user", 50, "/goal check"),
                     event("t3", "user", 80, "see [a.rs](t3-context://file/123)"),
                     event("t4", "user", 91, "inspect"), event("t5", "user", 92, "check")]
        self.assertEqual(unmatched(native, projected, mixed=True), projected[3:])

    def test_later_t3_only_run(self):
        self.rollout("a", [("event_msg", dict(type="user_message", message="do it")),
                           ("event_msg", dict(type="agent_message", message="done"))])
        db = sqlite3.connect(self.root / "statev2.sqlite")
        db.executescript(f"""
            CREATE TABLE {PREFIX}provider_threads(thread_id,provider,payload_json);
            INSERT INTO {PREFIX}provider_threads VALUES('t','codex','{{"nativeThreadRef":{{"nativeId":"a"}}}}');
            CREATE TABLE {PREFIX}messages(thread_id,message_id,role,created_at,payload_json,streaming,run_id);
            INSERT INTO {PREFIX}messages VALUES('t','m','user',1767225801,'{{"text":"do it","createdBy":"user"}}',0,'r');
            INSERT INTO {PREFIX}messages VALUES('t','f','assistant',1767225802,'{{"text":"retry"}}',0,'r');
            CREATE TABLE {PREFIX}runs(thread_id,run_id,requested_at,completed_at,status);
            INSERT INTO {PREFIX}runs VALUES('t','r',1767225800,1767225803,'completed');
        """)
        db.close()
        session, = load(self.root, self.root)
        self.assertTrue(session["incomplete"])
        self.assertEqual([e["kind"] for e in session["events"]],
                         ["user", "answer", "start", "user", "answer", "end"])

    def test_t3_request_kinds_and_one_to_one_matching(self):
        self.rollout("a", [
            ("event_msg", dict(type="user_message", message="do it")),
            ("response_item", dict(type="function_call", call_id="call_A",
                                   name="request_user_input_async", arguments="{}")),
            ("response_item", dict(type="function_call", call_id="call_B",
                                   name="request_user_input_async", arguments="{}")),
            ("event_msg", dict(type="task_complete")),
        ])
        db = sqlite3.connect(self.root / "statev2.sqlite")
        db.executescript(f"""
            CREATE TABLE {PREFIX}provider_threads(thread_id,provider,payload_json);
            INSERT INTO {PREFIX}provider_threads VALUES('t','codex','{{"nativeThreadRef":{{"nativeId":"a"}}}}');
            CREATE TABLE {PREFIX}runtime_requests(thread_id,runtime_request_id,created_at,resolved_at,payload_json,kind);
        """)
        for uid, kind, ref in [("1","user_input",None), ("2","user_input","prefix:call_A"),
                               ("call_A","command","call_A"), ("4","file-change",None),
                               ("5","user_input",None)]:
            db.execute(f"INSERT INTO {PREFIX}runtime_requests VALUES('t',?,1767225602,NULL,?,?)",
                       (uid, json.dumps({"nativeRequestRef":{"nativeId":ref}}), kind))
        db.commit()
        db.close()
        session, = load(self.root, self.root)
        self.assertTrue(session["incomplete"])
        self.assertCountEqual([e["id"] for e in session["events"] if e["kind"] == "approval"],
                              ["call_A", "call_B", "t3:call_A", "4", "5"])

    def test_conflicting_rollouts_with_same_native_id(self):
        def rows(turn):
            return [
                ("event_msg", dict(type="task_started", turn_id=turn)),
                ("event_msg", dict(type="user_message", message=turn)),
                ("event_msg", dict(type="task_complete", turn_id=turn)),
            ]
        first = self.rollout("same", rows("first"))
        first.rename(first.with_name("rollout-1.jsonl"))
        second = self.rollout("same", rows("second"))
        mirror = second.with_name("rollout-2.jsonl")
        mirror.write_bytes(second.read_bytes())
        session, = load(self.root, None)
        self.assertTrue(session["incomplete"])
        events = session["events"]
        self.assertEqual([e["kind"] for e in events],
                         ["start", "start", "user", "user", "end", "end"])
        self.assertEqual([e["text"] for e in events if e["kind"] == "user"], ["first", "second"])
        self.assertEqual(len({e["id"] for e in events}), 6)
        self.assertEqual(session, next(load(self.root, None)))

    def test_agent_mirrors_do_not_consume_human_repeats(self):
        for sid, prompts in (("a", ["repeat", "machine"]), ("b", ["repeat", "repeat", "fix"])):
            self.rollout(sid, [("event_msg", dict(type="user_message", message=text))
                               for text in prompts])
        db = sqlite3.connect(self.root / "statev2.sqlite")
        db.executescript(f"""
            CREATE TABLE {PREFIX}provider_threads(thread_id,provider,payload_json);
            INSERT INTO {PREFIX}provider_threads VALUES('t','codex','{{"nativeThreadRef":{{"nativeId":"a"}}}}');
            INSERT INTO {PREFIX}provider_threads VALUES('t','codex','{{"nativeThreadRef":{{"nativeId":"b"}}}}');
            CREATE TABLE {PREFIX}messages(thread_id,message_id,role,created_at,payload_json,streaming,run_id);
        """)
        for i, (author, text) in enumerate([("user", "repeat"), ("agent", "machine"),
                                            ("agent", "repeat"), ("user", "repeat"),
                                            ("user", "correction")]):
            db.execute(f"INSERT INTO {PREFIX}messages VALUES('t',?,'user',?,?,0,'r')",
                       (str(i),1767225601+i,json.dumps(dict(text=text, createdBy=author))))
        db.commit()
        db.close()
        session, = load(self.root, self.root)
        self.assertCountEqual([e["text"] for e in session["events"]],
                              ["repeat", "repeat", "fix", "correction"])
        projected, = load(None, self.root)
        self.assertCountEqual([e["text"] for e in projected["events"]],
                              ["repeat", "repeat", "correction"])

    def test_explicit_t3_attribution(self):
        header = ('[T3 Code: the agent in T3 thread "00000000-0000-0000-0000-000000000000" '
                  'sent this message, not the user.]\n\n')
        self.rollout("a", [("event_msg", dict(type="user_message", message=message))
                           for message in (header + "repeat", "repeat")])
        session, = load(self.root, None)
        self.assertEqual([e["text"] for e in session["events"]], ["repeat"])

    def test_codex_mirrors_are_turn_local(self):
        def start(turn):
            return "event_msg", dict(type="task_started", turn_id=turn)

        def response(role):
            return "response_item", dict(type="message", role=role, phase="final_answer",
                                         content=[dict(type="text", text="again")])

        ui = [("event_msg", dict(type="user_message", message="again")),
              ("event_msg", dict(type="agent_message", message="again"))]
        model = [response("user"), response("assistant")]
        self.rollout("a", [start("first"), *model, start("second"), *ui,
                           start("third"), *model, *ui])
        session, = load(self.root, None)
        self.assertEqual([e["kind"] for e in session["events"]], ["start", "user", "answer"] * 3)
