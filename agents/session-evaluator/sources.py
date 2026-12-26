"""Read local session histories. Only conversational events carry text."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3

PREFIX = "orchestration_v2_projection_"
MIRROR_SECONDS = 30
AGENT_HEADER = re.compile(
    r'^\[T3 Code: the agent in T3 thread "[0-9a-fA-F-]{36}" sent this message, not the user\.\]\n\n'
)


def timestamp(value):
    if isinstance(value, (int, float)):
        return value / 1000 if value > 1e11 else value
    dt = datetime.fromisoformat(value)
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()


def event(key, kind, at, text=""):
    return dict(id=str(key), kind=kind, at=timestamp(at), text=text)


def database(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


def reader(path):
    if path.suffix == ".zst":
        from compression import zstd
        return zstd.open(path, "rt")
    return path.open(encoding="utf-8")


def child(meta):
    source = meta.get("source")
    return meta.get("agent_path") or isinstance(source, dict) and "subagent" in source


def rollouts(home):
    # The index often points at a .jsonl that has subsequently been compressed.
    indexed = {}
    if (home / "state_5.sqlite").exists():
        with database(home / "state_5.sqlite") as db:
            for uid, path, updated, source in db.execute(
                    "SELECT id,rollout_path,updated_at,source FROM threads"):
                indexed[Path(path).name] = uid, updated, '"subagent"' in source
    for folder in ("sessions", "archived_sessions"):
        for path in (home / folder).rglob("rollout-*.jsonl*"):
            if not path.name.endswith((".jsonl", ".jsonl.zst")):
                continue
            entry = indexed.get(path.name.removesuffix(".zst"))
            if entry:
                uid, updated, sub = entry
                if not sub:
                    yield uid, updated, path
            else:
                with reader(path) as f:
                    first = json.loads(next(f, "{}"))
                meta = first.get("payload", {})
                if not child(meta) and meta.get("id"):
                    yield meta["id"], path.stat().st_mtime, path


def content(item):
    return "\n".join(part.get("text", "") for part in item.get("content", []))


def t3_prompt(text):
    """Undo known T3 presentation changes, never fuzzy-match prompt fragments."""
    goal = "This thread's goal is already set. Do not call create_goal. Start working on it now:"
    if text.startswith(goal):
        text = "/goal" + text[len(goal):]
    text = re.sub(r'(?:\n\n\[Attached image "[^"\n]+" is saved at: /[^\n]+\])+$', '', text)
    if "<t3_context " in text:
        text = text.partition("<t3_context ")[0].rstrip()
        text = re.sub(r'\[(?:File|Review comment): ([^\]]+); ref=[\w-]+\]', r'[\1]', text)
    return re.sub(r'\]\(t3-context://[^)]+\)', ']', text).strip()


def unmatched(primary, secondary, mixed=False, matched=None):
    """Consume each native event once. Prefer IDs, then exact text before wrappers."""
    available = {e["id"]: e for e in primary}

    def consume(key):
        native = available.pop(key)
        if matched is not None:
            matched.add(id(native))

    pending = []
    for e in secondary:
        if e["id"] in available:
            consume(e["id"])
        else:
            pending.append(e)
    for normalize in ([str.strip, t3_prompt] if mixed else [str.strip]):
        by_text = defaultdict(list)
        for e in available.values():
            by_text[e["kind"], normalize(e["text"])].append(e)
        remaining = []
        for e in pending:
            candidates = by_text[e["kind"], normalize(e["text"])]
            match = min(candidates, key=lambda x: abs(x["at"] - e["at"]), default=None)
            # Exact T3 prompts may queue long before the native turn begins.
            # Later repeats and transformed inputs need stronger time locality.
            if match is None:
                remaining.append(e)
                continue
            delta = e["at"] - match["at"]
            if mixed and (delta > MIRROR_SECONDS or
                          (normalize is t3_prompt and delta < -MIRROR_SECONDS)):
                remaining.append(e)
            else:
                candidates.remove(match)
                consume(match["id"])
        pending = remaining
    return pending


def codex(path, namespace=""):
    events, questions = [], {}
    primary, fallback = defaultdict(list), defaultdict(list)
    turn = None

    def record(channel, scope, message):
        channel[scope].append(message)
        events.append(message)

    notifications = set()
    cwd, incomplete = "", False
    with reader(path) as f:
        for line, raw in enumerate(f, 1):
            try:
                row = json.loads(raw)
                typ, p, at = row["type"], row["payload"], timestamp(row["timestamp"])
                kind = p.get("type")
                key = f"{namespace}line-{line}"
                if typ == "turn_context":
                    turn = p.get("turn_id") or turn
                scope = p.get("turn_id") or turn
                if typ == "session_meta":
                    cwd = p.get("cwd", "")
                    if child(p):
                        return [], "", False
                elif typ == "compacted":
                    events.append(dict(event(key, "compact", at),
                                       origin=hashlib.sha256(raw.encode()).digest()))
                elif typ == "event_msg":
                    boundary = {"task_started": "start", "task_complete": "end",
                                "turn_aborted": "abort"}.get(kind)
                    if boundary:
                        turn = (p.get("turn_id") or key) if boundary == "start" else key
                        events.append(dict(event(key, boundary, at), origin=p.get("turn_id")))
                    elif kind == "item_completed":
                        i = p["item"]
                        uid = i.get("id") or key
                        if i["type"] == "UserMessage":
                            record(primary, scope, event(uid, "user", at, content(i)))
                        elif i["type"] == "AgentMessage" and i.get("phase") == "final_answer":
                            if uid in notifications:
                                continue
                            if uid in questions:
                                questions[uid]["text"] = content(i)
                            else:
                                record(primary, scope, event(uid, "answer", at, content(i)))
                        elif i.get("status") in ("declined", "denied", "rejected"):
                            events.append(event(uid, "denial", at))
                    elif kind == "user_message":
                        record(primary, scope, event(key, "user", at, p["message"]))
                    elif kind == "agent_message" and p.get("phase") in (None, "final_answer"):
                        record(primary, scope, event(key, "answer", at, p["message"]))
                elif typ == "response_item":
                    uid = p.get("call_id") or p.get("id") or key
                    if kind == "message":
                        text = content(p)
                        if p["role"] == "user" and not text.lstrip().startswith((
                                "# AGENTS.md instructions", "<environment_context>",
                                "<turn_aborted>", "<subagent_notification>", "<hook_prompt")):
                            record(fallback, scope, event(uid, "user", at, text))
                        elif p["role"] == "assistant" and p.get("phase") == "final_answer":
                            record(fallback, scope, event(uid, "answer", at, text))
                    elif p.get("name") == "send_message_to_user_async":
                        notifications.add(uid)
                    elif p.get("name") in ("request_user_input_async", "request_user_input"):
                        args = json.loads(p.get("arguments") or p.get("input") or "{}")
                        text = "\n".join(q.get("question", q.get("title","")) for q in args.get("questions", []))
                        questions[uid] = event(uid, "approval", at, text)
                    elif kind in ("custom_tool_call_output", "function_call_output"):
                        if "Command blocked by PreToolUse hook:" in str(p.get("output", "")):
                            events.append(event(uid, "denial", at))
            except (ValueError, KeyError, TypeError, AttributeError):
                incomplete = True
    # Rollouts mirror the same conversation in model input and UI events.
    events.extend(questions.values())
    # Identical requests in other turns are independent interventions.
    discard = set()
    for scope, messages in fallback.items():
        extras = unmatched(primary[scope], (e for e in messages if e["id"] not in notifications))
        discard.update(set(map(id, messages)) - set(map(id, extras)))
    return [e for e in events if id(e) not in discard], cwd, incomplete


def t3(db):
    tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    aliases, streams = defaultdict(list), defaultdict(list)
    if PREFIX + "provider_threads" in tables:
        for thread, uid in db.execute(f"""SELECT thread_id,
                json_extract(payload_json,'$.nativeThreadRef.nativeId')
                FROM {PREFIX}provider_threads WHERE provider='codex'"""):
            if uid:
                aliases[thread].append(uid)
    if "provider_session_runtime" in tables:
        for thread, uid in db.execute("""SELECT thread_id,json_extract(resume_cursor_json,'$.threadId')
                FROM provider_session_runtime WHERE provider_name='codex'"""):
            if uid:
                aliases[thread].append(uid)
    latest = {}
    if PREFIX + "messages" in tables:
        for thread, uid, run, role, at, raw in db.execute(f"""SELECT thread_id,message_id,run_id,role,
                created_at,payload_json FROM {PREFIX}messages WHERE streaming=0 ORDER BY created_at"""):
            msg = json.loads(raw)
            if role == "user" and msg.get("createdBy") in ("user", "agent"):
                streams[thread].append(dict(event(uid, "user", at, msg.get("text", "")),
                                            agent=msg["createdBy"] == "agent"))
            elif role == "assistant" and run:
                latest[thread, run] = event(uid, "answer", at, msg.get("text", ""))
    elif "projection_thread_messages" in tables:
        for thread, uid, role, at, text in db.execute("""SELECT thread_id,message_id,role,
                created_at,text FROM projection_thread_messages WHERE role IN ('user','assistant')"""):
            if role == "user":
                streams[thread].append(event(uid, "user", at, text))
    if PREFIX + "runtime_requests" in tables:
        columns = {r[1] for r in db.execute(f"PRAGMA table_info({PREFIX}runtime_requests)")}
        kind = "kind" if "kind" in columns else "NULL"
        for thread, uid, at, end, raw, request in db.execute(f"""SELECT thread_id,runtime_request_id,
                created_at,resolved_at,payload_json,{kind} FROM {PREFIX}runtime_requests
                ORDER BY created_at,runtime_request_id"""):
            payload = json.loads(raw)
            native = (payload.get("nativeRequestRef") or {}).get("nativeId")
            streams[thread].append(dict(event(uid, "approval", at),
                                        request=request or payload.get("kind"), native=native))
            if end and payload.get("decision") in ("decline", "cancel"):
                streams[thread].append(event(uid + "-declined", "denial", end))
    if PREFIX + "runs" in tables:
        for thread, uid, at, end, status in db.execute(f"""SELECT thread_id,run_id,
                requested_at,completed_at,status FROM {PREFIX}runs"""):
            streams[thread].append(event(uid + "-start", "start", at))
            if end:
                # Earlier messages in the run include progress updates.
                if status == "completed" and (thread, uid) in latest:
                    streams[thread].append(latest[thread, uid])
                streams[thread].append(event(uid + "-end", "end" if status == "completed"
                                             else "abort", end))
    if PREFIX + "turn_items" in tables:
        for thread, uid, at in db.execute(f"""SELECT thread_id,turn_item_id,updated_at
                FROM {PREFIX}turn_items WHERE thread_id IN (SELECT DISTINCT thread_id FROM {PREFIX}messages) AND type='compaction'"""):
            streams[thread].append(event(uid, "compact", at))
    return aliases, streams


def extra_requests(events, secondary):
    """Codex emits user-input calls only. T3 also asks about commands and edits."""
    available = {e["id"]: e for e in events if e["kind"] == "approval"}
    pending = []
    for e in secondary:
        if e["kind"] != "approval":
            continue
        if e["request"] != "user_input":
            yield e
            continue
        # A T3 reference can wrap the call ID in a provider-specific prefix.
        ref = str(e["native"] or e["id"])
        call = re.search(r"call_[a-zA-Z0-9_-]+", ref)
        key = call.group() if call else ref
        if key in available:
            del available[key]
        elif call:
            yield e
        else:
            pending.append(e)
    for e in pending:
        nearest = min(available.values(), key=lambda x: abs(x["at"] - e["at"]), default=None)
        if nearest and abs(nearest["at"] - e["at"]) <= MIRROR_SECONDS:
            del available[nearest["id"]]
        else:
            yield e


def unique_events(events):
    """Collapse identical mirrors. Reserve all source IDs before resolving conflicts."""
    reserved = {e["id"] for e in events}
    variants = defaultdict(set)
    result = []
    collision = False
    for e in events:
        key = e["id"]
        signature = (e["kind"], e["at"], e["text"], e.get("origin"))
        if signature in variants[key]:
            continue
        if variants[key]:
            collision = True
            suffix = len(variants[key]) + 1
            while f"{key}#{suffix}" in reserved:
                suffix += 1
            e = dict(e, id=f"{key}#{suffix}")
            reserved.add(e["id"])
        variants[key].add(signature)
        result.append({k: e[k] for k in ("id", "kind", "at", "text")})
    return sorted(result, key=lambda e: e["at"]), collision


def load(codex_home, t3_home, since=0, limit=None, session_id=None):
    """Select whole sessions by recent activity. Correlate by native IDs only."""
    paths, dates, streams, ids = defaultdict(list), {}, {}, {}
    if codex_home:
        for uid, updated, path in rollouts(codex_home):
            paths[uid].append((uid, path))
            dates[uid] = max(dates.get(uid, 0), updated)
    if t3_home:
        root = t3_home / "userdata" if (t3_home / "userdata").is_dir() else t3_home
        db = root / "statev2.sqlite"
        if not db.exists():
            db = root / "state.sqlite"
        if db.exists():
            with database(db) as conn:
                aliases, threads = t3(conn)
            for thread, stream in threads.items():
                native = list(dict.fromkeys(aliases[thread]))
                uid = next((x for x in native if x in paths), next(iter(native), thread))
                ids[thread] = uid
                for other in native:
                    ids[other] = uid
                    if other != uid and other in paths:
                        paths[uid].extend(paths.pop(other))
                        dates[uid] = max(dates[uid], dates.pop(other))
                streams.setdefault(uid, []).extend(stream)
                dates[uid] = max(dates.get(uid, 0), max(e["at"] for e in stream))
    selected = [session_id] if isinstance(session_id, str) else session_id or []
    requested = {ids.get(s, s) for s in selected}
    for uid in sorted(dates, key=dates.get, reverse=True):
        if requested and uid not in requested:
            continue
        if dates[uid] < since:
            continue
        events, sources, cwd, incomplete = [], [], "", False
        for native_id, path in sorted(paths[uid]):
            chunk, cwd, gap = codex(path, native_id + ":" if len(paths[uid]) > 1 else "")
            events.extend(chunk)
            incomplete |= gap
        if events:
            sources.append("codex")
        if uid in streams:
            sources.append("t3")
            secondary = [e for e in streams[uid] if not e.get("agent")]
            agents = [e for e in streams[uid] if e.get("agent")]
            # T3 provides only a provisional final answer for completed runs.
            # Keep disjoint history, but never silently claim a complete merge.
            if not events:
                events.extend(secondary)
                incomplete = True
            else:
                present = {e["kind"] for e in events}
                first = min(e["at"] for e in events)
                last = max(e["at"] for e in events)
                for kind in ("user", "answer"):
                    native = [e for e in events if e["kind"] == kind]
                    human = set()
                    extras = unmatched(native, [e for e in secondary if e["kind"] == kind],
                                       mixed=True, matched=human)
                    if kind == "user" and agents:
                        # T3 can inject agent-authored prompts into the native user
                        # channel. Reserve human mirrors before excluding each copy.
                        excluded = set()
                        candidates = [e for e in native if id(e) not in human]
                        for e in candidates:
                            if AGENT_HEADER.match(e["text"]):
                                excluded.add(id(e))
                                e["text"] = AGENT_HEADER.sub("", e["text"])
                        unresolved = unmatched(candidates, agents, mixed=True, matched=excluded)
                        events = [e for e in events if id(e) not in excluded]
                        incomplete |= bool(unresolved)
                    incomplete |= bool(extras)
                    events.extend(e for e in extras if kind == "user" or kind not in present
                                  or e["at"] < first - MIRROR_SECONDS or e["at"] > last + MIRROR_SECONDS)
                extras = list(extra_requests(events, secondary))
                incomplete |= bool(extras)
                native_ids = {e["id"] for e in events}
                for request in extras:
                    if request["id"] in native_ids:
                        request["id"] = "t3:" + request["id"]
                    events.append(request)
                for e in secondary:
                    if e["kind"] in ("user", "answer", "approval"):
                        continue
                    if e["kind"] not in present or e["at"] < first - MIRROR_SECONDS or e["at"] > last + MIRROR_SECONDS:
                        events.append(e)
                        incomplete = True
        # Explicit T3 attribution is evidence even in a Codex-only rollout.
        events = [e for e in events if e["kind"] != "user" or not AGENT_HEADER.match(e["text"])]
        ordered, collision = unique_events(events)
        incomplete |= collision
        if any(e["kind"] == "user" for e in ordered) and ordered[-1]["at"] >= since:
            yield dict(id=uid, sources=sources, cwd=cwd, events=ordered, incomplete=incomplete)
            if limit is not None:
                limit -= 1
                if limit == 0:
                    break
