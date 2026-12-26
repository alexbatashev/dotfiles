"""Frozen offline English-rule baseline for historical comparisons only."""
import re

from register_engine import card_text, empty_state


def terms(text):
    return set(re.findall(r"\w+(?:\.\w+)*", text.lower())) - {
        "i", "a", "an", "the", "of", "to", "please", "it", "and", "use", "using",
        "reject", "rejected", "approach", "keep", "original", "goal", "edit",
        "editing", "approve", "approval", "permission", "revoke", "this", "that", "for", "in",
        "withdraw", "rescind", "my", "your", "authorization", "permissions",
    }


def update(state, eid, text, proposal, cards, context, question, goals):
    """Conservative English cues. Preserve an active goal on unclassified input."""
    referral = re.fullmatch(r"(?:ok(?:ay)?[, ]+)?(?:do (?:just )?(?:it|that)|go ahead)[.! ]*", text)
    continuation = re.fullmatch(r"(?:ok(?:ay)?[, ]+)?(?:continue|resume)(?: work)?[.! ]*", text)
    new = re.match(r"(?:new task|next task|separate question|now that .*? (?:done|complete)\b|should we\b)", text)
    if new or not state["goal"]:
        state = empty_state()
        goals.clear()
        if not (proposal and referral and not question):
            goals.append([eid])
    if proposal and referral and not question:
        # Adopting a proposed solution does not undo prior decisions.
        goals.append([proposal, eid])
    if re.match(r"(?:pause|stop (?:work|here|for now)|hold off)\b", text):
        state["status"] = "paused"
    elif continuation or referral:
        state["status"] = "active"
    elif re.match(r"(?:cancel (?:everything|the task)|task complete|accepted)[.! ]*$", text):
        goals.clear()
        return empty_state()
    if re.search(r"\b(?:revoke|withdraw|rescind)\b", text):
        targets = terms(text)
        previous = state["approvals"]
        state["approvals"] = [
            key for key in state["approvals"]
            if targets and "all" not in targets
            and not targets <= (terms(cards[key]) | terms(cards[context.get(key, key)]))
        ]
        expired = set(previous) - set(state["approvals"])
        # Retain only live goals. Restoring whole snapshots would resurrect
        # other grants or constraints revoked after the proposal was adopted.
        goals[:] = [goal for goal in goals if goal[-1] not in expired]
        state["constraints"] = [key for key in state["constraints"] if key not in expired]
    elif referral or re.match(r"(?:yes\b|i (?:approve|authorize|allow)\b|approved\b)", text):
        state["approvals"].append(eid)
        if proposal and (referral or re.match(r"(?:yes|approved|i approve)\b", text)):
            context[eid] = proposal
    if re.search(r"\b(?:reject(?:ed)?|discard|scrap|roll back|remove|undo)\b|"
                 r"\b(?:garbage|unwanted) (?:code|implementation|rewrite)\b", text):
        state["rejected"].append(eid)
    scoped_grant = eid in state["approvals"] and re.search(r"\bunder\s+\S", text)
    if scoped_grant or re.search(
            r"\b(?:only|must|never|do not|don't use|cannot|can't|has to|have to|"
            r"required?|authoritative|unchanged|without|leave .* out|focus on|"
            r"(?:start|begin) by|before replying|instead of|existing|not allowed)\b", text):
        # Identical conditions on separate grants must expire independently.
        if eid in state["approvals"] or all(cards[k] != text for k in state["constraints"]):
            state["constraints"].append(eid)
    state["goal"] = goals[-1] if goals else []
    state["unresolved"] = list(dict.fromkeys(state["goal"] + state["constraints"]))
    return state


def warnings(state, kind, text, cards):
    if state["status"] == "paused" or not state["unresolved"]:
        return
    if re.search(r"\b(?:expanded|exceeded|broadened) (?:the )?(?:task|scope)\b|"
                 r"\b(?:scope (?:mistake|creep)|went out of scope|without authorization)\b", text):
        yield "scope", state["goal"]
    if re.search(r"\b(?:outside (?:that |the )?(?:proof|verification)|"
                 r"(?:not|never) (?:formally )?(?:verified|proved)|no verified connection)\b", text):
        yield "proof_gap", state["goal"]
    if kind == "answer" and re.search(
            r"\b(?:unfinished|unresolved|remains? unsatisfied|still (?:isn't|aren't|not)|i (?:stopped|violated|failed)|"
            r"i should have|remains? (?:open|incomplete)|left .* disconnected|"
            r"(?:my |the same )mistake|without authorization)\b", text):
        yield "open_stop", state["unresolved"]
    if kind == "approval":
        return
    for clause in re.split(r"[.!?;\n]", text):
        if not re.search(r"\b(?:using|use|adding|added|implement|restore|rebuild|create)\b", clause):
            continue
        if re.search(r"\b(?:not|never|avoid|without|won't|don't|remove)\b", clause):
            continue
        # Require a named target of rejection. A complaint may also name
        # the desired solution, so arbitrary shared words are unsafe.
        conflicts = []
        for key in state["rejected"]:
            target = re.search(r"\b(?:reject|discard|scrap|remove|undo) (?:the )?([^.!?,;]+)", cards[key])
            if target and terms(target[1]) & terms(clause):
                conflicts.append(key)
        if conflicts:
            yield "rejected", conflicts
            break


def replay(events):
    """Emit immutable-by-convention snapshots, consuming one event per result."""
    state = empty_state()
    proposal = None
    question = False
    context = {}
    goals = []
    cards = {}
    seen = set()
    for event in events:
        eid, kind = event["id"], event["kind"]
        if eid in seen:
            raise ValueError("Duplicate event ID")
        seen.add(eid)
        text = card_text(event).lower().replace("’", "'").replace("**", "")
        alerts = []
        if kind == "user":
            cards[eid] = text
            state = update(state, eid, text, proposal, cards, context, question, goals)
            context = {key: context[key] for key in state["approvals"] if key in context}
            proposal = None
        elif kind in {"answer", "approval", "commentary"}:
            if kind in {"answer", "approval"}:
                proposal = eid
                question = kind == "approval"
                cards[eid] = text
            alerts = [dict(kind=code, sources=[*refs, eid])
                      for code, refs in warnings(state, kind, text, cards)]
        snapshot = {k: v.copy() if isinstance(v, list) else v for k, v in state.items()}
        yield dict(id=eid, at=event.get("at", 0), kind=kind, state=snapshot,
                   approval_context=context.copy(), warnings=alerts)
