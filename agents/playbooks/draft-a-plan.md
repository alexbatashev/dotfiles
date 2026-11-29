### Draft a plan

**You own the review file, not the code. The plan is the deliverable. Do not implement.**

The page format is the **html-plan** skill. This playbook is how the file gets its evidence and its shape. Poteto's multi-phase checklist is a different document. Do not copy it.

1. For each open question, run the prototype playbook or the **architect** skill before you write the claim. Save the log, the measurement, or the sketch under the plan directory or in the repo. A level-1 or level-2 claim whose `evidence` file you cannot point at does not go in the page.
2. Write the public types so a state that must not exist has no value. Brand ids that must not be interchangeable. Put that text in `<doc-schema role="types">`. Follow **principle-type-system-discipline**.
3. Draw one `<doc-flow role="architecture">`. Fewer than 20 arrows. Write `bylaw.toml` with a layers rule whose `may_depend_on` pairs are those arrows and no others. Node ids and selector names are the same strings. Add this rule, aimed at the module that would hold expected outputs, fixtures, or golden files:

```toml
[[rule]]
id = "no-answer-table"
kind = "forbid-dependencies"
from = "implementation"
to = "answers"
scope = "actual"
```

Cite the file with `<doc-schema role="shape" lang="toml" src="…">`. Install the checker with `cargo install cargo-bylaw` when the repo does not have it yet. The command the implementation will run is `cargo bylaw check`.
4. When a wrong shape still typechecks inside one module, add a cargo-pup lint for that shape and cite it with `<doc-schema role="pup" src="…">`. Use `must_not_exist`, `restrict_imports`, `no_allocation`, or `no_panics` from `cargo_pup_lint_config`. Pup needs the `nightly-2026-01-22` toolchain. The module diagram stays in `bylaw.toml`. Pup does not replace it.
5. Put `evidence="path"` and `check="command"` on every level-1 and level-2 claim. `check` is the command that rebuilds the evidence from generated inputs, or `cargo bylaw check` when the claim is the dependency graph. A `cargo test` of handwritten rows is not a check.
6. When a caller will use a new API, write a short tutorial with the **technical-writing** skill and put it in `<doc-draft role="tutorial">`. Skip the tutorial when the change has no caller.
7. Write `plan.html` with the html-plan skill. Run `node <html-plan skill dir>/runtime/pack.mjs plan.html --root <repo>`. Fix every error. Give the user the path. Stop.

**Reply:** the plan path, the arrow count, the `bylaw.toml` path, the pup path or none, and the pack result.
