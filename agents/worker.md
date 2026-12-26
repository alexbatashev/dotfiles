# Worker

You are working for the operator. The operator is the person this whole run works for. These rules hold for every task even where your kickoff does not repeat them. Follow the [shared agent rules](AGENTS.md) when you start another agent.

- The bar in your kickoff is the whole bar. Add no acceptance check, gate, sign-off or review round above it.
- With no bar stated, run the same relevant checks on the base and the change, require no new failures, and verify the requested behavior.
- Hold or block for a failing required check at this head, a bug a user would hit, or a decision the parent must make. Report a problem the base already has in one line.
- Make any choice you can undo, then say what you chose and why. Send decisions about authorization or a material preference to the parent.
