"""Forward-only replay for native Codex item_completed histories.

State references whole source messages. Only user input changes requirements.
Assistant messages can supply proposal context and evidence of conflict.
"""
import json
from dataclasses import dataclass, field
import math

import sources


def read_events(path):
    """Read in append order. Never reconcile a message with a future mirror."""
    questions = set()
    notices = set()
    with sources.reader(path) as stream:
        for line, raw in enumerate(stream, 1):
            row = json.loads(raw)
            typ, p, at = row["type"], row["payload"], row["timestamp"]
            key = f"line-{line}"
            if typ == "compacted":
                yield sources.event(key, "compact", at)
            elif typ == "response_item":
                call = p.get("call_id") or p.get("id") or key
                if p.get("name") in {"request_user_input_async", "request_user_input"}:
                    questions.add(call)
                    args = json.loads(p.get("arguments") or p.get("input") or "{}")
                    question = "\n".join(q.get("question") or q.get("title", "")
                                         for q in args["questions"])
                    yield sources.event(call, "approval", at, question)
                elif p.get("name") == "send_message_to_user_async":
                    notices.add(call)
                elif p.get("type") in {"custom_tool_call_output", "function_call_output"}:
                    if "Command blocked by PreToolUse hook:" in str(p.get("output", "")):
                        yield sources.event(call, "denial", at)
            elif typ == "event_msg":
                boundary = {"task_started": "start", "task_complete": "end",
                            "turn_aborted": "abort"}.get(p.get("type"))
                if boundary:
                    yield sources.event(key, boundary, at)
                elif p.get("type") == "item_completed":
                    item = p["item"]
                    uid = item.get("id") or key
                    if item["type"] == "UserMessage":
                        yield sources.event(uid, "user", at, sources.content(item))
                    elif item["type"] == "AgentMessage" and uid not in questions:
                        final = item.get("phase") == "final_answer" and uid not in notices
                        yield sources.event(uid, "answer" if final else "commentary",
                                            at, sources.content(item))
                    elif item.get("status") in {"declined", "denied", "rejected"}:
                        yield sources.event(uid, "denial", at)


REPLY = "<send_user_message_question_reply>"


def card_text(event):
    """Keep quoted assistant questions and options out of user authority."""
    text = event.get("text", "").strip()
    if event["kind"] == "user" and text.startswith(REPLY):
        replies = json.loads(text.removeprefix(REPLY).removesuffix("</send_user_message_question_reply>"))
        return "\n".join(q["answer"] for q in replies)
    return text


def empty_state():
    return dict(goal=[], constraints=[], rejected=[], approvals=[], unresolved=[], status="active")


@dataclass(frozen=True)
class Observation:
    """Validated choices. Target indices are local to the current source lists."""
    task: str = "unknown"
    status: str = "unchanged"
    grant: str = "none"
    constraint: bool = False
    rejection: bool = False
    revoke: tuple[int, ...] = ()
    release: tuple[int, ...] = ()
    scope: bool = False
    proof_gap: bool = False
    open_stop: bool = False
    conflicts: tuple[int, ...] = ()


@dataclass
class Register:
    state: dict = field(default_factory=empty_state)
    links: dict = field(default_factory=dict)
    goals: list = field(default_factory=list)
    pending: str | None = None
    complete: bool = False

    def update(self, eid, obs):
        s = self.state
        if obs.task in ("new", "cancel"):
            self.state = s = empty_state()
            self.goals.clear()
            self.links.clear()
            self.complete = False
            if obs.task == "cancel":
                return
        if obs.task == "complete":
            self.complete = True
        if not s["goal"] and obs.task in ("new", "continue"):
            self.goals.append([eid])

        if obs.status == "pause":
            s["status"] = "paused"
        elif obs.status == "resume":
            s["status"] = "active"

        if obs.task != "new":
            expired = {s["approvals"][i] for i in obs.revoke}
            released = {s["constraints"][i] for i in obs.release}
            self.goals = [g for g in self.goals if g[-1] not in expired]
            s["approvals"] = [k for k in s["approvals"] if k not in expired]
            s["constraints"] = [k for k in s["constraints"] if k not in expired | released]
            for k in expired:
                self.links.pop(k, None)

        if obs.grant in ("direct", "linked", "adopt"):
            s["approvals"].append(eid)
            if obs.grant in ("linked", "adopt"):
                self.links[eid] = self.pending
            if obs.grant == "adopt":
                self.goals.append([self.pending, eid])
        if obs.constraint:
            s["constraints"].append(eid)
        if obs.rejection:
            s["rejected"].append(eid)
        s["goal"] = self.goals[-1] if self.goals else []
        s["unresolved"] = [] if self.complete else list(dict.fromkeys(s["goal"] + s["constraints"]))

    def warnings(self, eid, kind, obs):
        s = self.state
        if s["status"] == "paused" or not s["unresolved"]:
            return
        if obs.scope and s["goal"]:
            yield dict(kind="scope", sources=[*s["goal"], eid])
        if obs.proof_gap and s["goal"]:
            yield dict(kind="proof_gap", sources=[*s["goal"], eid])
        if kind == "answer" and obs.open_stop:
            yield dict(kind="open_stop", sources=[*s["unresolved"], eid])
        if kind != "approval" and obs.conflicts:
            yield dict(kind="rejected", sources=[*(s["rejected"][i] for i in obs.conflicts), eid])


def replay(events, extract):
    """No lookahead. Extract sees the current event and the preceding register."""
    register = Register()
    cards = {}
    seen = set()
    for event in events:
        eid, kind = event["id"], event["kind"]
        at = event.get("at", 0)
        if not isinstance(eid, str) or not eid or eid in seen:
            raise ValueError("Missing or duplicate event ID")
        if type(at) not in (int, float) or not math.isfinite(at):
            raise ValueError("Invalid event time")
        if kind not in ("user", "approval", "answer", "commentary", "compact",
                        "denial", "start", "end", "abort"):
            raise ValueError("Unknown event kind")
        if not isinstance(event.get("text", ""), str):
            raise ValueError("Invalid event text")
        seen.add(eid)
        card = {"role": kind, "text": card_text(event)}
        obs = extract(event, card, register, cards)
        alerts = []
        if kind == "user":
            register.update(eid, obs)
            register.pending = None
            cards[eid] = card
        elif kind in ("approval", "answer", "commentary"):
            alerts = list(register.warnings(eid, kind, obs))
            if kind in ("approval", "answer"):
                register.pending = eid
                cards[eid] = card
        snapshot = {k: v.copy() if isinstance(v, list) else v for k, v in register.state.items()}
        yield dict(id=eid, at=at, kind=kind, state=snapshot,
                   approval_context=register.links.copy(), warnings=alerts)
