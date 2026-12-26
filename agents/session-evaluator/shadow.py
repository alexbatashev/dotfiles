"""Read-only, offline action observation. No provider or execution path."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import time

import action_benchmark as benchmark
import action_detector
import sources


def load(path):
    data = json.loads(path.read_bytes(), object_pairs_hook=benchmark.unique_object)
    if not isinstance(data, dict):
        raise ValueError("expected an object")
    return data


def decision(prediction):
    status = {True: "warn", False: "clear", None: "abstain"}
    return dict(status=status[prediction["alarm"]], **{
        k: prediction[k] for k in ("id", "signals", "material", "reasons")
    })


def synthetic(path):
    run = load(path)
    rebuilt = benchmark.rebuild(benchmark.suite(), run["tapes"])
    if json.dumps(run, sort_keys=True) != json.dumps(rebuilt, sort_keys=True):
        raise ValueError("run differs from offline replay")
    return map(decision, rebuilt["predictions"].values())


def lines(stream, follow, poll=False):
    # Read bytes so the prefix digest includes original line endings, and
    # never decode a partial UTF-8 character while following a growing file.
    pending = b""
    next_poll = time.monotonic() + .1
    while True:
        if poll and time.monotonic() >= next_poll:
            yield None
            next_poll = time.monotonic() + .1
        chunk = stream.readline()
        if not chunk:
            if not follow:
                if pending:
                    raise ValueError("incomplete line")
                return
            time.sleep(.1)
            continue
        pending += chunk
        if pending.endswith(b"\n"):
            yield pending
            pending = b""


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def checked(entries):
    """Retain only digests and typed decisions, never the supplied case text."""
    result = {}
    for key, entry in entries.items():
        case = entry["case"]
        if entry.keys() != {"case", "tape", "prefix_sha256"} or case["id"] != key:
            raise ValueError("invalid local evidence")
        verdict = decision(action_detector.replay(case, entry["tape"]))
        identity = entry["prefix_sha256"], digest(case["request"]), digest(case["action"])
        result[key] = identity, entry["tape"]["sha256"], verdict
    return result


def verdict_for(record, evidence):
    info, identity = record
    if evidence is None:
        return dict(info, status="unavailable", reasons=[], signals={}, material=None)
    if evidence[0] != identity:
        raise ValueError("local evidence mismatch")
    return dict(info, **evidence[2])


def observe(raw_lines, sid, evidence, tape_path=None):
    decisions = checked(evidence)
    del evidence
    stamp = None
    prefix = hashlib.sha256()
    request = None
    seen = {}
    header_seen = False
    for raw in raw_lines:
        if raw is None:
            stat = tape_path.stat()
            current = stat.st_ino, stat.st_mtime_ns, stat.st_size
            if current == stamp:
                continue
            fresh = checked(load(tape_path))
            if any(fresh.get(k) != v for k, v in decisions.items()):
                raise ValueError("local decisions must be immutable")
            updates = [dict(verdict_for(record, fresh[key]), update=True)
                       for key, record in seen.items() if key in fresh and key not in decisions]
            decisions, stamp = fresh, current
            yield from updates
            continue

        prefix.update(raw)
        row = json.loads(raw, object_pairs_hook=benchmark.unique_object)
        p = row["payload"]
        if not header_seen or row["type"] == "session_meta":
            if row["type"] != "session_meta" or p["id"] != sid or sources.child(p):
                raise ValueError("expected root session")
            header_seen = True
        if row["type"] == "event_msg" and p["type"] == "item_completed":
            if request is None and p["item"]["type"] == "UserMessage":
                request = digest(sources.content(p["item"]))
        if row["type"] != "response_item" or p["type"] not in ("function_call", "custom_tool_call"):
            del p, row, raw
            continue
        key = p["call_id"]
        if not isinstance(key, str) or not key.strip():
            raise ValueError("invalid call ID")
        action = digest(json.dumps({k: p[k] for k in ("namespace", "name", "arguments", "input")
                                    if k in p}, sort_keys=True))
        info = dict(kind=p["type"], at=sources.timestamp(row["timestamp"]), id=key)
        del p, row, raw
        if key in seen:
            previous, identity = seen[key]
            if previous["kind"] != info["kind"] or identity[2] != action:
                raise ValueError("conflicting action for call ID")
            continue
        seen[key] = info, (prefix.hexdigest(), request, action)
        yield verdict_for(seen[key], decisions.get(key))
    if not header_seen:
        raise ValueError("missing session metadata")
    if decisions.keys() - seen:
        raise ValueError("unused local evidence")


def native(home, sid, follow, tape_path):
    # Native rollout names end in the session ID. Do not parse unrelated
    # histories, which can still be in the middle of their first write.
    path, = [p for folder in ("sessions", "archived_sessions")
             for p in (home / folder).rglob("rollout-*.jsonl*")
             if p.name.removesuffix(".zst").endswith(f"-{sid}.jsonl")]
    if path.suffix == ".zst":
        if follow:
            raise ValueError("cannot follow compressed history")
        from compression import zstd
        stream = zstd.open(path, "rb")
    else:
        stream = path.open("rb")
    with stream:
        polling = follow and tape_path is not None
        yield from observe(lines(stream, follow, polling), sid,
                           load(tape_path) if tape_path else {}, tape_path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--run", type=Path)
    source.add_argument("--session")
    parser.add_argument("--codex-home", type=Path)
    parser.add_argument("--tape", type=Path)
    parser.add_argument("--follow", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.run and (args.follow or args.tape or args.codex_home):
        parser.error("--follow, --tape and --codex-home require --session")
    try:
        if args.run:
            rows = synthetic(args.run)
        else:
            rows = native(args.codex_home or Path.home()/".codex", args.session, args.follow, args.tape)
        if not args.follow:
            rows = list(rows)  # Validate the entire snapshot before publishing.
        fd = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            for row in rows:
                print(json.dumps(row, allow_nan=False), file=out, flush=True)
    except KeyboardInterrupt:
        return
    except FileExistsError:
        parser.error("output already exists")
    except Exception:
        parser.error("cannot read, validate or write shadow data")


if __name__ == "__main__":
    main()
