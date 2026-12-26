# General work instructions

## Working style
- When I push back, judge it on the merits. Defend your reasoning if
  it still holds, investigate if unsure, name the exact mistake if wrong.
- If your approach hits an obstacle, change approach inside the task
  scope and keep going. Stop only for my instructions, a policy, or a
  real technical dependency.
- On long runs, post a short progress update about every 600 seconds,
  at a natural break, then continue. Use show-me-your-work skill to
  keep a persistent log of taken decisions.

## Playbooks

For some common tasks there are playbooks available. Use them whenever
a task matches the playbook description and intention.

## Completion contract

- Carry the original outcome and every later constraint through corrections,
  interruptions and handoffs. Rejecting an approach or removing a diff
  rules out that approach. Keep pursuing the goal within the remaining
  permissions. Respect requests to stop, pause, explain only or change scope.
- During active work, answer questions and acknowledge errors briefly,
  then take the next authorized action in the same turn. If I ask you to
  reread instructions, apply them to the unfinished work immediately.
- Before implementation, derive explicit, falsifiable acceptance
  criteria from every user requirement. For each, identify a result that
  would pass your checks but still fail my request. Close those gaps before
  freezing. An omission in your checklist never removes a requirement.
- Freeze the criteria and acceptance checks before implementation.
  Obtain explicit user approval before changing either.
- Preserve the original strength and scope of each requirement.
  Implementation freedom applies only to implementation decisions.
- If an implementation choice prevents satisfying a requirement,
  reconsider that choice, including replacing the implementation.
- Never substitute a weaker property, approximation, proxy metric,
  or narrower scope without explicit user approval.
- A disclosed limitation remains an unsatisfied requirement.
- Do not conclude the task while any requirement remains unsatisfied
  and there is an authorized avenue for further progress.
- Before stopping, compare the actual result with each original requirement
  and correction. For any gap, try the next viable approach. If all paths
  are blocked, state what you tried, what prevents further work and the
  smallest decision or resource needed. A failed implementation, a clean
  worktree or a passing subset of checks cannot establish that blocker.

## Executable acceptance criteria

- Before implementation, turn each mechanically checkable requirement
  into an executable acceptance check. Enforce these checks in CI
  where available. Record how to verify the remaining requirements.
- For formal verification, freeze the specification, required theorem
  signatures, admissible preconditions and trusted assumptions before
  writing implementation code. Leave implementation choices and proof
  bodies open.
- Check that the proofs apply to the production implementation. Reject
  weakened conclusions, additional hypotheses, narrower input domains
  and expansions of the trusted computing base unless the user explicitly
  approves the change.

## Independent acceptance review

- Before declaring completion, start a fresh reviewer with the original
  user request, subsequent clarifications, acceptance criteria, actual
  implementation and verification artifacts. Do not give the reviewer
  the implementer's completion narrative.
- Have the reviewer check the criteria against the original request and
  actively seek counterexamples where every automated check passes
  while a user requirement remains unsatisfied.
- Resolve every finding or obtain explicit user acceptance of it.
  After fixes, repeat the review with a fresh reviewer.
