---
name: babysit-pr
description: Monitor a requested PR and fix relevant CI failures or review findings until it is ready.
---

# Babysit a PR

Declare the mode in your first line, before any poll. Modes: `drive` loops to merge-ready, `threads-only` touches only review threads and fixes they require, `check` is one status pass and a report. A request to babysit uses `drive` unless the user narrows it.

Identify the requested PR and inspect its current head, checks, and review findings using the available forge tools. Order: conflicts, threads, CI. Report a conflict or a stale base with the branch that needs updating. Stop there when it blocks the requested work. Rebase, retarget, or force-push only with explicit authorization. Monitor with waits appropriate to the expected check duration in `drive`.

In `check`, stop after reporting status. In `drive` and `threads-only`, verify review findings before fixing them. In `drive`, also investigate CI failures and fix those caused by the PR. Run affected checks for changes you make. In `drive`, wait for required CI results on the updated head. Record unrelated work in the shared side-quest list.

If a tool is blocked by sandbox access, retry through the supported permission flow. A genuine authentication failure needs authentication to be restored. Do not assume every failure is a sandbox problem.

In `drive`, finish when required checks pass and actionable in-scope findings are addressed, or when the PR closes or merges. Report a blocker when progress requires user input or an external change. Honor the requested watch duration if one was given. Merging or sending messages requires authorization from the user's request.
