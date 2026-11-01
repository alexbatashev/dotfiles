---
name: interrogate
description: "Use for \"interrogate\", \"adversarial review\", \"multi-model review\", \"challenge this\", \"stress test this code\", \"find blind spots\", or \"tear this apart\". Adversaries try to break a change or design, and only findings proven by a run survive."
disable-model-invocation: true
---

# Interrogate

Adversaries try to break a change or a design. A finding survives only when a run proves it. Report the findings. Do not apply fixes.

## Frame

The scope is what the user names. Otherwise review the branch diff from its merge base with the base branch, including staged, unstaged, and relevant untracked files. Establish the base branch from repository or PR metadata. Restate the intended behavior from the user's message, commits, and PR description when available. Ask only when the evidence leaves the intent unclear.

Read the project's instructions and any existing `~/project-plans/<project>/feedback.tsv`. Use the feedback as review criteria alongside the intent.

## Fan out

Follow the [shared agent rules](../../AGENTS.md) for delegation limits, fresh context, and decision logs. Use the active client's subagent tools. Give adversaries distinct failure modes to investigate, such as incorrect results, integration failures, or boundary cases. Inherit the configured model unless the user requests models the client exposes. Claim a multi-model review only when different models actually ran.

Give each adversary its own temporary checkout of the same revision. Include the scope's staged, unstaged, and relevant untracked files so every adversary sees the actual change. Keep the original working tree untouched. Use detached worktrees or independent copies, without creating or switching branches. If delegation is unavailable, perform the review in the main session and disclose that no independent review ran.

Start each adversary with the scope, intended behavior, applicable instructions and feedback, its checkout path, and this brief. Do not pass the conversation history or other adversaries' findings.

> Break this change within the assigned scope. Prove each finding with a run against the real code, such as a failing test, a repro script, or command output that shows the wrong behavior. For a design or plan, run a prototype or probe the current tree. Keep repros in your own checkout. Do not apply fixes or delegate further. Return each finding with its location, the exact command and working directory, actual output, expected output, and paths to any repro artifacts. Leave out anything you did not run, including style preferences and risks that need a future change to matter. Stop after the scoped review. No findings is a valid result.

## Verify

Independently rerun each finding's command in an isolated checkout of the reviewed state, with its repro artifacts available. Keep a finding only when the output shows the failure and the failure breaks the intent. When reviewing a change, run the same repro against the base revision when applicable to distinguish regressions from pre-existing failures. Drop unsupported or out-of-scope findings and record why. Merge findings that share a root cause.

Keep every verified finding, regardless of which adversary found it. Preserve commands and repro artifacts needed to reproduce the final report, and stop completed adversaries.

## Output

- State the scope, intended behavior, and any limits on independent review or verification.
- List verified findings by severity, with the location, command and working directory, actual and expected output, how it breaks the intent, and which adversaries found it. Say "no verified findings" when none survive.
- Give each adversary's dropped-finding count and reasons. Identify anything that could not be verified without treating it as a proven finding.
