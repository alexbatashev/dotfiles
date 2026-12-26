#!/usr/bin/env python3
"""Evaluate historical root sessions. Default mode reads local records only."""
import argparse
from collections import Counter
from datetime import date, datetime, time, timezone
import json
import os
import pwd
from pathlib import Path
import sqlite3
import sys

import judgments
import sources


METRICS = ("corrections", "unnecessary_approvals", "rejections", "scope_expansions",
           "premature_stops", "lost_requirements", "rejected_seconds")


def summarize(tasks):
    outcomes = Counter(t["first_attempt"] for t in tasks)
    yes, no = outcomes["success"], outcomes["failure"]
    summary = {"tasks": len(tasks), "first_attempt": {
        "yes": yes, "no": no, "unknown": outcomes["unknown"],
        "rate": yes / (yes + no) if yes + no else None,
    }}
    for metric in METRICS:
        values = [t[metric] for t in tasks if t[metric] is not None]
        complete = [t[metric] for t in tasks
                    if t[metric] is not None and metric not in t["incomplete"]]
        summary[metric] = {
            "total": sum(values) if values else None,
            "per_inferred_task": sum(values) / len(tasks) if values else None,
            "complete_tasks": len(complete),
            "mean_per_complete_task": sum(complete) / len(complete) if complete else None,
        }
    return summary


def replay(sessions, labels):
    judgments.validate_labels(labels)
    observed = {s["id"]: {e["id"]: e["kind"] for e in s["events"]} for s in sessions}
    for sid, events in labels.items():
        if sid not in observed:
            raise ValueError("Session outside selection")
        for eid, fields in events.items():
            kind = observed[sid].get(eid)
            if kind not in judgments.QUESTIONS or fields.keys() - judgments.QUESTIONS[kind].keys():
                raise ValueError("Stale or incompatible event labels")

    def judge(session, index):
        return labels.get(session["id"], {}).get(session["events"][index]["id"])
    return judge


def report(sessions, judge, mode):
    rows = []
    for session in sessions:
        observed = [{k: e[k] for k in ("id", "kind", "at")} for e in session["events"]]

        def record(current, index):
            label = judge(current, index)
            observed[index]["judgment"] = label
            return label

        rows.append({
            "id": session["id"], "sources": session["sources"],
            "incomplete": session.get("incomplete", False),
            "counts": dict(Counter(e["kind"] for e in observed)),
            "events": observed,
            "tasks": judgments.evaluate(session, record if judge else None),
        })
    summary = summarize([t for row in rows for t in row["tasks"]])
    candidates = [e for row in rows for e in row["events"] if e["kind"] in judgments.QUESTIONS]
    summary["coverage"] = {
        "incomplete_sessions": sum(s["incomplete"] for s in rows),
        "eligible_events": len(candidates),
        "partly_or_fully_labeled_events": sum(
            any(v not in (None, "unknown") for v in (e.get("judgment") or {}).values())
            for e in candidates),
        "fully_labeled_events": sum(
            all((e.get("judgment") or {}).get(k) not in (None, "unknown")
                for k in judgments.QUESTIONS[e["kind"]]) for e in candidates),
    }
    return {"mode": mode, "sessions": rows, "summary": summary}


def show(data):
    summary = data["summary"]
    rate = summary["first_attempt"]
    coverage = summary["coverage"]
    pct = "unknown" if rate["rate"] is None else f'{rate["rate"]:.1%}'
    print(f'{len(data["sessions"])} observed sessions, {summary["tasks"]} inferred tasks '
          f'({data["mode"]})')
    if coverage["incomplete_sessions"]:
        print(f'Incomplete source records in {coverage["incomplete_sessions"]} session(s). '
              'Coverage counts observed events only.')
    print(f'Labeled events {coverage["partly_or_fully_labeled_events"]}/{coverage["eligible_events"]} '
          f'({coverage["fully_labeled_events"]} fully labeled)')
    judged = rate["yes"] + rate["no"]
    print(f'First-attempt completion among judged tasks {rate["yes"]}/{judged} ({pct}), '
          f'{rate["unknown"]} unknown')
    if data["mode"] == "local":
        print("Task boundaries and judgments unknown. Use --labels for offline replay.")
    else:
        for metric in METRICS:
            agg = summary[metric]
            partial = agg["complete_tasks"] < summary["tasks"]
            if metric == "lost_requirements" and not any(
                    s["counts"].get("compact") for s in data["sessions"]):
                print("lost_requirements N/A (no compaction observed)")
            elif metric == "rejected_seconds":
                print(f'Rejection-associated elapsed seconds {value(agg["total"], partial, metric)}'
                      ' (intervals may include other work)')
            else:
                mean = agg["per_inferred_task"]
                if mean is None:
                    print(f"{metric} unknown")
                else:
                    per_task = f'>={agg["total"]}/{summary["tasks"]}' if partial else f"{mean:.2f}"
                    print(f'{metric} {value(agg["total"], partial)}, {per_task} per inferred task')
    for s in data["sessions"]:
        print(f'{s["id"]} ({", ".join(s["sources"])}) ' +
              " ".join(f"{k}={v}" for k, v in sorted(s["counts"].items())))
        if s["incomplete"]:
            print("  Source records incomplete")
        for t in s["tasks"]:
            metrics = " ".join(task_value(t, k) for k in METRICS)
            print(f'  {t["id"]} first_attempt={t["first_attempt"]} {metrics}')
            print("    evidence " + " ".join(f'{k}={",".join(ids)}'
                                              for k, ids in t["evidence"].items() if ids))


def task_value(task, metric):
    incomplete = metric in task["incomplete"]
    if metric == "lost_requirements" and task[metric] is None and not incomplete:
        return f"{metric}=N/A"
    result = value(task[metric], incomplete, metric)
    return metric + ("" if result.startswith(">=") else "=") + result


def value(number, incomplete, metric=None):
    if number is None:
        return "unknown"
    if metric == "rejected_seconds":
        return f"{number:.6g}" + (" (partial)" if incomplete else "")
    return (">=" if incomplete else "") + str(number)


def synthetic_inputs(*roots):
    """Require a dedicated, unlinked fixture tree outside both live homes."""
    supplied = [path for path in roots if path is not None]
    accounts = {Path.home(), Path(pwd.getpwuid(os.getuid()).pw_dir)}
    homes = [account / name for account in accounts for name in (".codex", ".t3")]
    if os.getenv("CODEX_HOME"):
        homes.append(Path(os.environ["CODEX_HOME"]))
    for path in supplied:
        root = path.resolve()
        if not root.is_dir() or any(
                root.is_relative_to(h.resolve()) or h.resolve().is_relative_to(root) for h in homes):
            return False
        if any(f.is_symlink() or (f.is_file() and f.stat().st_nlink > 1)
               for f in root.rglob("*")):
            return False
    return bool(supplied)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--codex-home", type=Path)
    parser.add_argument("--t3-home", type=Path)
    parser.add_argument("--session", action="append", help="exact session ID (repeatable)")
    parser.add_argument("--limit", type=int, help="number of recent sessions (default 10)")
    parser.add_argument("--since", type=date.fromisoformat, help="UTC date YYYY-MM-DD")
    parser.add_argument("--json", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--labels", type=Path, help="local JSON judgments")
    mode.add_argument("--jev", action="store_true",
                      help="send synthetic excerpts to TypeSafe. Requires an explicit fixture "
                           "home and --session or --limit")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if args.jev and not args.session and args.limit is None:
        parser.error("--jev requires explicit --session or --limit")
    if args.jev and not synthetic_inputs(args.codex_home, args.t3_home):
        parser.error("--jev requires a dedicated synthetic --codex-home or --t3-home outside live homes")
    if args.codex_home is None and args.t3_home is None:
        args.codex_home = Path.home() / ".codex"
        args.t3_home = Path.home() / ".t3"
    since = datetime.combine(args.since, time.min, timezone.utc).timestamp() if args.since else 0
    ids = list(dict.fromkeys(args.session or []))
    if args.session and any(not sid.strip() for sid in ids):
        parser.error("--session must be nonempty")
    if args.limit and len(ids) > args.limit:
        parser.error("more explicit sessions than --limit")
    sessions = list(sources.load(args.codex_home, args.t3_home, since=since,
                                 limit=args.limit or len(ids) or 10, session_id=ids))
    judge = None
    if args.labels:
        judge = replay(sessions, json.loads(args.labels.read_text(encoding="utf-8")))
    elif args.jev:
        judge = judgments.jev_judge()
    data = report(sessions, judge, "jev" if args.jev else "labels" if args.labels else "local")
    if args.json:
        print(json.dumps(data, allow_nan=False))
    else:
        show(data)


if __name__ == "__main__":
    try:
        main()
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        sys.exit("Evaluation failed. Check source files, label format and any requested Jev access.")
