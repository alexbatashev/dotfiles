# Implementing a plan

You own implementation of a plan that user handed over to you.

1. Use `node <planning skill dir>/runtime/outline.mjs plan.html` from `/planning` skill to read the plan.
2. Identify the order of work to reach each claim. Take dependencies into account.
3. For each unit of work write a markdown file with: a. detailed scope and goal; b. definition of done; c. strict measurable gates; d. what has to be done - if design is unclear use `/architect` skill to fill in the gaps.
4. Work in phases. Send each unit of work to individual subagents. Schedule independent work in parallel taking into account AGENTS.md limits. Subagent must own implementation, parent must own acceptance gates. Give each subagent the plan and the design document from previous step.
5. After a subagent returns a piece of work, spin up a fresh subagent to do adversarial review of the work. Each subagent must get a path to the plan and a list of claims and gates to verify.
6. Only hand work back to the user when all claims from the plan are met.
