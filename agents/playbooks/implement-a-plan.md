### Implement a plan

**You build the plan the user told you to build. The types, `bylaw.toml`, and any pup lint are the architecture. You do not replace them.**

1. Read the plan with `node <html-plan skill dir>/runtime/outline.mjs plan.html` from the **html-plan** skill. Read the types, the shape file, and the pup file it names.
2. Build the current claim inside that shape. Do not add a module, a dependency, or a type the diagram and the types do not already allow.
3. Run `cargo bylaw check` in the repo. When the plan cites a pup lint, run that test as well. A failure means the code has the wrong shape. Change the code. Do not edit the rule, the selector, the diagram, or `no-answer-table` to make the failure pass.
4. Run the claim's `check` command as written. Do not replace it with `cargo test`.
5. The claim is done when `cargo bylaw check` exits 0 and that claim's `check` command exits 0. A green test suite does not finish it. Do not start the next claim while this claim's check is red.
6. If a rule cannot be met, stop and quote the rule id. Do not write a second design.

**Reply:** which claims passed, the `cargo bylaw check` output, and each check command with its exit code.
