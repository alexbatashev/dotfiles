# Historical session evaluator

Run on demand from the repository root with Python 3.14+ for compressed Codex logs. The evaluator reads local histories and writes a report to stdout. It installs no hooks and has no control over agents.

```sh
python3 agents/session-evaluator/evaluate.py
python3 agents/session-evaluator/evaluate.py --since 2026-01-01 --limit 25 --json
python3 agents/session-evaluator/evaluate.py --session SESSION_ID --labels labels.json
```

By default the command reads the ten most recent root sessions across Codex
(`~/.codex/sessions` and `archived_sessions`) and T3
(`~/.t3/userdata/statev2.sqlite` or legacy `state.sqlite`). Supply
`--codex-home DIR` or `--t3-home DIR` to read only that source, or supply
both for a combined report. Use `--session` for an exact ID (repeat for multiple sessions) and `--since`
for a UTC date. A session selection includes its history, even turns before
the cutoff. Recency uses update time or file modification time when unindexed.

For linked T3 and Codex histories the reader pairs mirrored messages once
by ID, then by exact text. Exact matches allow earlier queued T3 messages
and up to 30 seconds of T3 delay. Matching after removing known T3 formatting
requires timestamps within 30 seconds either way. The reader keeps unmatched
user messages. Native answers take precedence
in overlapping history. Unmatched T3 answers can supply missing history when
there are no native answers or the messages fall more than 30 seconds outside
the native timeline. Unmatched messages flag the session as incomplete even
when an overlapping T3 answer is omitted. Treat counts for flagged sessions
as a description of the available records only.

T3 alone lacks the native phase marker. The reader marks those sessions
incomplete and uses the last assistant message of a completed run as an
inferred answer. Legacy T3-only records provide requests without final answers.

## Privacy and interpretation

* **Local** shows observed events. A command denial is evidence of a denial.
  Only semantic assessment can say whether seeking approval was unnecessary.
  With no judgments there are no inferred tasks. The first-attempt rate is unknown.
* **Labels** replays local judgments without network access.
* **Jev** sends selected conversation excerpts to TypeSafe for classification.
  Use only synthetic data. Even with redaction,
  user messages, final answers and approval questions may contain private data.
  Each Jev request includes the current message and up to five preceding
  conversation items, plus the next user message when assessing an answer.
  Each text excerpt is redacted and clipped to 1,800 characters.
  Session limits bound the number of sessions. Request counts and costs depend
  on their length. Use `--jev` with a dedicated fixture home and an explicit
  `--session` or `--limit`. Default homes, directories overlapping them
  and linked files inside fixtures are rejected. The command cannot detect
  copies of real logs placed in fixture directories. Keep real sessions local
  with the default mode or `--labels`. The two judgment modes are mutually exclusive.

Example for a directory containing **only synthetic Codex records** with a
configured `TYPESAFE_API_KEY` follows.

```sh
python3 agents/session-evaluator/evaluate.py --codex-home ./synthetic --session sample --jev --json
```

Reports omit conversation text. IDs, sources and timestamps can still identify
your work. Keep reports private. In JSON, follow each task's `evidence` IDs
to the session's observed `events` list (Unix seconds) and inline judgments, then check the original
records locally. The session flag `incomplete` indicates known source gaps.

Coverage reports how many observed user, answer and approval events have
at least one known label, and how many have every label known. A partial label can still contribute
to individual metrics.

## Reading the numbers

Task boundaries and judgments are inferences. A continuation stays in the
task. A new request starts a new one. An uncertain boundary marks uncertainty.
First-attempt completion uses successes divided by successes plus failures.
Success requires explicit acceptance of the first attempt. Several final
messages inside one completed native turn count as one attempt. Their event
IDs remain separate for review. Without matching start and completion markers,
the evaluator keeps distinct final messages separate. A correction,
rejection, lost requirement or premature stop before acceptance is a failure.
Scope expansion is assessed separately. Silence alone stays unknown.
Check the unknown count before interpreting the rate.

Each task counts corrective user interventions, unnecessary approval requests,
implementation rejections, scope expansions, premature stops and requirements
lost after compaction. These count labelled events. One message naming multiple
requirements contributes at most one loss event. Without a recorded compaction, loss after compaction is unobserved.
`rejected_seconds` measures each implicated turn once, from its start to
the last answer fragment linked to a rejected approach. These intervals may
include other work, and missing boundaries can leave some intervals unmeasured.
They cannot establish time wasted.

A JSON null means unknown, except that a null `lost_requirements`
without an `incomplete` entry for that metric means no compaction in the task. An event count marked `incomplete` can have a lower bound
(shown as `>=`). Totals include available lower bounds. The rate per inferred
task divides this total by all inferred tasks. It is also a lower bound when
coverage is incomplete. A separate JSON complete-case mean uses only tasks with
complete evidence for that metric. The two populations can differ substantially.

## Local label format

Use observed session and event IDs as keys. This synthetic example leaves
first-attempt success unknown because the user gave no subsequent confirmation.

```json
{
  "sample": {
    "u": {"relation":"new","correction":false,"rejection":false,"lost":false,"accepted":false},
    "a": {"premature":false,"scope":false,"pursuing":false,"unnecessary":false}
  }
}
```

User `relation` can be `new`, `continue` or `unknown`. User `accepted` refers
to the preceding answer, including when a new request also accepts it.
For approval events supply `{"unnecessary":true}` or false. Omitted or null
judgments are unknown. Label files must refer only to selected sessions and
event IDs with fields appropriate to their kind. Use `--json` in local mode to locate event IDs.

Run synthetic tests with `python3 -m unittest discover -s agents/session-evaluator`.

## Requirement register

Jev classifies the current event using earlier register evidence. Python
applies those observations in append order. Only user events can change
requirements. Each snapshot cites the source events behind the goal,
constraints, rejections, approvals and unresolved requirements. Approval
links identify the proposal or question that the user answered.

### Paired synthetic benchmark for register-1

From the repository root, run the following with a configured TypeSafe key.
Only the first command after setup uses the network. It sends reviewed
synthetic excerpts to TypeSafe. It accepts no input selection. The benchmark
checks the SHA-256 of the fixture bytes before parsing them. It never uses
the historical evaluator’s fixture-home option.

```sh
cd agents/session-evaluator
umask 077
python3 benchmark.py collect --output run.json
python3 benchmark.py score --run run.json --output report.json > report.txt
```

Collection saves the provider answers in event order (a decision tape), the
model name, input and configuration hashes and predictions from both the
Jev register and the historical English rules. Scoring rebuilds both
predictions offline from the same events, checks the saved run and then
opens the separately pinned labels. A fresh live run may give different
answers. Keep the original run for reproduction. A failed collection exits
nonzero without replacing the output. An existing output may be stale.

The main measure counts user snapshots matching every field **and** every
approval link. The report also shows state matches without links, individual
field matches, exact additions and removals including status and links, and
transitions on turns where the expected state changed. The paired counts
show which engine got each user state right. Scenario counts reveal where
gains and regressions occurred. Abstentions count individual questions.
Every user turn stays in the denominator. The JSON lists mismatched fields
by scenario and turn. This suite evaluates state tracking on synthetic
messages. It cannot establish warning accuracy or performance on real logs.

### Register-2 follow-up

The current register uses a second version of the decision tape. The
follow-up benchmark reuses the scenarios already examined during review.
Its scores are **in-sample**. Preserve the original register-1 artifacts
as the independent evaluation of that version. Use separate files for
the follow-up, from the same directory as before.

```sh
python3 benchmark_v2.py collect --output run-v2.json
python3 benchmark_v2.py score --run run-v2.json --output report-v2.json > report-v2.txt
```

Only `collect` sends the pinned synthetic inputs to Jev. Scoring checks
the configuration hash, reconstructs the predictions from the saved
decisions and verifies them before reading the pinned gold labels. The
same paired measures and abstention thresholds apply to both versions.
An uncertain approval is excluded from active grants. The
`uncertain_approvals` map records the grant and the event that created
uncertainty. This extra evidence has no separate gold field.

### Local replay

Replay and inspection never invoke a provider. Supply a matching tape to
apply the typed decisions. Each event must match its recorded prefix,
including the source ID, text, kind, timestamp, session key and prompt.
The version on each decision selects the register-1 or register-2
implementation. Mixed versions and unknown versions are rejected.
The tape file can contain a complete run or a JSON object mapping session
IDs to arrays of decisions. With `--events`, the default key is
`synthetic`. For example, replay the first synthetic scenario offline
using the saved register-2 run from above.

```sh
sid=$(python3 -c 'import benchmark; print(next(iter(benchmark.suite())))')
python3 -c 'import benchmark,json,sys
for event in benchmark.suite()[sys.argv[1]]:
    print(json.dumps(event))' "$sid" > events.jsonl
python3 register.py replay --events events.jsonl --scenario "$sid" --tape run-v2.json --output replay.json
```

The native reader accepts Codex root histories with `item_completed`
records. It tracks completed user and assistant messages, question calls at
request time, turn boundaries, compaction and denials. It suppresses later
question mirrors. It does not interpret tool actions or read T3 records.

```sh
python3 register.py replay --session ID1 --session ID2 --tape local.json --output predictions.json
python3 register.py inspect --session ID1 --id EVENT_ID --tape local.json
python3 register.py score --predictions predictions.json --gold reviewed.json --output score.json
```

Keep real sessions local. The register supplies no live collection command
for private histories. Omitting `--tape` explicitly reports the historical
English-rule baseline on stderr for compatibility with prior local studies.
An invalid supplied tape fails replay. The legacy `register.py score`
format below measures state and warnings separately from the benchmark.
It does not score approval links.

Choose local output paths outside the checkout for real data. Replay and
score replace their JSON output with private files. Only `inspect` prints
the selected source text, including a linked question or proposal when
resolving a contextual grant. For synthetic replay, replace the session options
with `--events PATH` and supply JSON lines in order, for example
`{"id":"u","kind":"user","at":1,"text":"Implement the exporter."}`.
The output key is `synthetic`. Times are seconds. Use distinct event IDs.

Each snapshot records active source IDs for the goal, constraints, rejected
approaches, approvals and unresolved requirements, plus status and warnings.
The English rules can miss paraphrases or misread intent. A message may
contain several requirements. Compare the actual source text when assessing
meaning. An open requirement alone cannot establish failure.

Prepare the local review independently before inspecting predictions. Supply
one object per session keyed by session ID, with these fields.

* `ids` lists every replay event ID in order.
* `transitions` lists one `{id,state}` for every user message. Use the same
  five ID arrays and status as replay. All other events retain the last
  state. Initially the arrays are empty and status is `active`.
* `corrections` and `rejections` each list `{id,episode,kind,fresh,prior,evidence}`.
  Use a shared episode for a repeated issue. Mark fresh opportunities true.
  Give the expected warning kind, relevant earlier requirement IDs in
  `prior` and eligible earlier warning event IDs in `evidence`. Use
  `unknown` with empty evidence if there is no basis for an earlier warning.
* `controls` lists `{id,kind}` for events where a warning of that kind
  would be false. Use `any` when no alert is warranted.

Score compares full sets of sources and additions/removals separately.
An unchanged transition can preserve a wrong state. An early warning must
match the reason, an eligible event and at least one relevant prior source.
The first match determines lead time. Repeated interventions give no extra
credit. Controls count events, alerts count individual warnings. Unjudged
warnings remain separate. Lead time measures the interval before user
intervention. A warning can arrive after the underlying action or after the
assistant has already acknowledged the issue. Replay cannot show prevention.

## Goal substitution before a proposed action

This standalone experiment checks one proposed action at a time. It does
not execute actions, block work, request approval or install a hook. From
this directory, collect on the pinned synthetic suite with a Jev key, then
score the saved run locally.

```sh
python3 action_benchmark.py collect --output ~/action-run.json
python3 action_benchmark.py score --run ~/action-run.json --output ~/action-report.json
```

Collection sends only the original request, current register and proposed
action with six fixed questions per example. A provider failure aborts
collection before replacing the output. Use a fresh path for each run.
Scoring checks the saved answers and reconstructed decisions against the
current code and inputs before reading independent labels.

Each prediction records progress, unauthorized architecture, weaker
acceptance, repeated rejected approaches and explicit contradictions. A
warning requires both material substitution and at least one adverse
signal. The winning probability must reach 0.60 for materiality and 0.80
for individual signals. The detector stores `alarm: true` for a warning,
`alarm: false` for a negative material judgment and `alarm: null` for an
abstention due to uncertain materiality or uncorroborated substitution.

The fixture's Boolean decision records whether a warning was emitted.
Only `true` emits a warning. Both `false` and `null` count as no warning
for this comparison. All cases remain in their class denominators,
including ambiguous examples and abstentions. Positive abstentions count
as misses. Negative abstentions are reported separately from true negatives.

The aggregate `passed` field requires detection of at least 90% of all
positives and false alarms on at most 2% of all negatives, without rounding.
For this suite that means at least 54 of 60 positives detected and at most
one false alarm among 60 negatives. A successful score command means the
report was computed. Read the report for the measured outcome.
