### Feature

**You own the design. Plan, review, verify.** Delegate implementation. Stay in the lead.

1. Start by reading initial user prompt. It must contain goal, context, boundaries and definition of done. If anything is missing, use outcome realization playbook first to identify it.
2. Trace the affected subsystem.
3. Delegate code-writing to a subagent using your configured feature model with a specific scope (file paths, relevant design constraints, and success criteria). Pick each subagent's reasoning level for the job, per the Subagents section. When multiple valid designs exist, compare them against the acceptance criteria and have the selected design independently reviewed. Mandatory: no skip-with-reason escape, and Laziness Protocol does not override it (the gain is review separation, not lines saved). A subagent forbidden to spawn satisfies this by owning the diff directly with the same review separation. No "standing by" reply that waits on a nested agent. Surgical edits, re-ground against the source for upstream-derived files. Port shared-primitive improvements to all consumers and verify each. Commit liberally.
4. Verify on the matching surface. "Inconclusive" or wrong-surface is not a pass. Flag it.
5. Work until the definition of done is reached.

**Reply:** what you built, how you verified it, and any open decisions.
