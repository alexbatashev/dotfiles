"""Clarification-aware replay. register_jev remains the frozen v1 tape reader."""
from dataclasses import dataclass, field, replace
import hashlib
import json

import register_engine as engine
import register_jev as v1
from register_jev import MODEL, abstentions, provider

VERSION = "register-2"


@dataclass
class Context:
    # V1 consumes a proposal on every user event. Retain the eligible source
    # separately so a clarification can carry it into the next observation.
    pending: str | None = None
    discussion: list = field(default_factory=list)
    suspended: dict = field(default_factory=dict)  # grant -> (event, linked proposal)

    def request(self, card, register, cards):
        register.pending = self.pending
        payload = v1.request(card, register, cards)
        state, questions = payload["state"], payload["questions"]
        if self.pending and card["role"] in ("user", "answer"):
            state["pending"] = cards[self.pending]
            state["discussion"] = self.discussion.copy()
            if card["role"] == "user":
                questions["grant"]["criteria"]["clarify"] = (
                    "Clarifies the pending proposal or asks about it without accepting or "
                    "declining it. It remains open for a later decision.")
            else:
                questions["pending_action"] = dict(
                    type="choice", instructions=v1.INSTRUCTION + "How does current affect pending?",
                    criteria=dict(clarify="Explains pending without replacing it.",
                                  new="Offers a replacement proposal.",
                                  none="Closes or leaves the topic.", unknown="Cannot tell."))
        if card["role"] == "user":
            for i, (key, (event, proposal)) in enumerate(self.suspended.items()):
                slot = f"suspended_{i}"
                state[slot] = dict(permission=cards[key], uncertainty=cards[event])
                if proposal:
                    state[slot]["proposal"] = cards[proposal]
                questions[f"restore_{i}"] = dict(
                    type="choice", criteria={**v1.FLAGS, "unknown": "Cannot tell."},
                    instructions=v1.INSTRUCTION + f"Does current explicitly grant {slot} again?")
        return payload

    def observe(self, event, card, register, questions, answers):
        obs = v1.decode(questions, answers)

        def value(key):
            return v1.choice(answers[key], questions[key]["criteria"])

        eid, kind = event["id"], card["role"]
        if kind == "user":
            if obs.task != "continue" and obs.grant in ("linked", "adopt"):
                obs = replace(obs, grant="none")
            if obs.task in ("new", "cancel"):
                self.suspended.clear()
            else:
                if obs.grant in ("linked", "adopt", "direct"):
                    for i, key in enumerate(list(self.suspended)):
                        if value(f"restore_{i}") == "yes":
                            del self.suspended[key]
                # Apply the same deterministic expiry as a confirmed withdrawal
                # but keep separate evidence for the uncertain interpretation.
                expired = list(obs.revoke)
                for i, key in enumerate(register.state["approvals"]):
                    if value(f"revoke_{i}") == "unknown":
                        self.suspended[key] = (eid, register.links.get(key))
                        expired.append(i)
                obs = replace(obs, revoke=tuple(expired))
            if (obs.grant == "clarify" and obs.task == "continue"
                    and not obs.rejection and not obs.revoke):
                self.discussion.append(card)
            else:
                self.pending = None
                self.discussion.clear()
            if obs.revoke and obs.task not in ("new", "cancel"):
                # The original task can share its source with an approval.
                # Only a proposal adopted by that approval depends on it.
                state = register.state
                expired = {state["approvals"][i] for i in obs.revoke}
                register.goals = [g for g in register.goals if len(g) == 1 or g[-1] not in expired]
                state["approvals"] = [k for k in state["approvals"] if k not in expired]
                for key in expired:
                    register.links.pop(key, None)
                # Let the shared reducer release conditions in the original slot order.
                release = tuple(i for i, key in enumerate(state["constraints"])
                                if key in expired or i in obs.release)
                obs = replace(obs, revoke=(), release=release)
        elif kind in ("approval", "answer"):
            action = value("pending_action") if "pending_action" in questions else "new"
            if action == "clarify":
                self.discussion.append(card)
            else:
                self.pending = eid if action == "new" else None
                self.discussion.clear()
        elif kind in ("abort", "denial"):
            self.pending = None
            self.discussion.clear()
        return obs


def _run(events, sid, tape, post):
    if not isinstance(tape, list) or not isinstance(sid, str) or not sid:
        raise ValueError("Invalid decision tape or session")
    context = Context()
    digest = hashlib.sha256()
    index = 0

    def extract(event, card, register, cards):
        nonlocal index
        payload = context.request(card, register, cards)
        if post is None:
            if index >= len(tape) or not isinstance(tape[index], dict):
                raise ValueError("Missing Jev decision")
            answers = tape[index].get("answers")
        else:
            answers = post(payload) if payload["questions"] else {}
        obs = context.observe(event, card, register, payload["questions"], answers)
        frame = [VERSION, sid, event["id"], event.get("at", 0), event.get("text", ""), payload, answers]
        digest.update(json.dumps(frame, sort_keys=True, allow_nan=False).encode())
        record = dict(id=event["id"], prefix=digest.hexdigest(), version=VERSION, answers=answers)
        if post is None:
            if tape[index] != record:
                raise ValueError("Jev decision does not match event prefix")
        else:
            tape.append(record)
        index += 1
        return obs

    for row in engine.replay(events, extract):
        row["uncertain_approvals"] = {k: event for k, (event, _) in context.suspended.items()}
        yield row
    if index != len(tape):
        raise ValueError("Trailing Jev decisions")


def collect(events, sid, post):
    tape = []
    for _ in _run(events, sid, tape, post):
        pass
    return tape


def replay(events, sid, tape):
    return _run(events, sid, tape, None)
