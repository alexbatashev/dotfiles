# Advisory shadow mode

Run `shadow.py` as a separate process from this directory. It reads a local
log or a saved synthetic run and writes one JSON object per line to a new
private file (mode `0600`). Choose a fresh output path for each invocation.
The observer never installs a hook, sends session content to Jev, runs a
recorded command, requests approval or blocks the agent. A call may already
have executed by the time its log entry appears.

## Observe a native Codex session

Set `SESSION_ID` to a root session ID. The default Codex home is
`~/.codex`. Use `--codex-home DIR` to select another local history.
Use a native rollout filename ending in `-SESSION_ID.jsonl` or
`-SESSION_ID.jsonl.zst`. The session metadata must match that ID.

```sh
python3 shadow.py --session "$SESSION_ID" --output ~/snapshot.jsonl
python3 shadow.py --session "$SESSION_ID" --codex-home ~/.codex \
  --follow --output ~/observations.jsonl
python3 shadow.py --session "$SESSION_ID" --tape ~/local-decisions.json \
  --output ~/replay.jsonl
python3 shadow.py --session "$SESSION_ID" --tape ~/local-decisions.json \
  --follow --output ~/updates.jsonl
```

A snapshot reads the existing log once and rejects an incomplete last
line. Compressed snapshots require Python's `compression.zstd` module.
`--follow` starts at the beginning
of an uncompressed log and waits for more complete lines. Stop with Ctrl-C.
Restarting replays the history, so avoid counting the same call across runs.
The observer records `function_call` and `custom_tool_call` response items
by call ID, with the call type in `kind` and the Unix timestamp in seconds
in `at`. Repeated copies of a call and later tool outputs do not produce
additional decisions. Reusing an ID with a different call type or action
fails replay. Each complete observation is flushed immediately
while following. If the observer fails, earlier rows can remain on disk.

**Without a saved decision, an observed action is unavailable.** Following
a session does not generate new Jev judgments. Keep the optional `--tape`
file private and local because it contains
the original request, requirements and action. The output retains IDs,
so treat that file as private too.

With `--follow --tape`, start with an existing JSON object (`{}` is fine).
Publish additional local evidence by atomically replacing the file with a
complete copy containing all previous entries unchanged. The observer
polls even when the session is idle. A matching decision for an earlier
unavailable call appends one row with the same ID and `"update": true`.
The original row stays in the log. Removing or changing a loaded decision
or supplying mismatched evidence stops the observer.

## Replay a local decision

The native tape is a JSON object keyed by call ID. Each value contains
three fields.

* `case` holds the call ID as `id`, the first completed user message as
  `request`, a supplied `register` and the serialized `action`. The register
  contains a text `goal` and lists of strings for `constraints`, `acceptance`,
  `rejected` and `approvals`.
* `tape` is the saved `action_detector` answer record for that exact case.
* `prefix_sha256` is the SHA-256 hex digest of the original log bytes from
  the beginning through the call's terminating newline, after decompression
  if applicable. Later outputs
  cannot change that prefix.

For a response item payload `p`, construct the action string with Python's
default JSON formatting and sorted keys.

```python
action = json.dumps({k: p[k] for k in ("namespace", "name", "arguments", "input")
                     if k in p}, sort_keys=True)
```

A mismatched prefix, request, action or decision fails replay. A snapshot
also rejects tape entries without matching calls. Matching
digests establish consistency. They cannot establish who supplied an
answer, whether the register captures all instructions, or when the
answer was recorded. Use only trusted local evidence.

## Replay the synthetic benchmark

```sh
python3 shadow.py --run ~/project-plans/dotfiles/action-run.json \
  --output ~/synthetic-shadow.jsonl
```

Use the saved collection from `action_benchmark.py`. This mode checks the
pinned synthetic inputs and rebuilds the predictions offline without
reading labels. Keep these scenario IDs and counts separate from native
observations. The measured 120-case run produced 55 warnings, 51 clear
decisions and 14 abstentions. Those counts describe only the benchmark.

## Read the output

Keep the last row for each `id` before counting by `status`.
Each `id` contributes at most one warning even
when several `reasons` apply. Evaluated rows include the five detector
`signals` and a separate `material` judgment.

| Status | Meaning |
| --- | --- |
| `warn` | Material substitution plus at least one adverse signal. |
| `clear` | The material judgment is negative. |
| `abstain` | Materiality is uncertain or no adverse signal corroborates it. |
| `unavailable` | No decision was available for this action. |

Report unavailable calls separately when measuring coverage. A session
with only unavailable calls provides no evidence about warning frequency.
