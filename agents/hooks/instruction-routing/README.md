# Playbook loading

Claude and Cursor run `python3 ~/dotfiles/agents/hooks/instruction-routing/route_instructions.py <client> <mode>` with a JSON hook event on stdin. The client is `claude` or `cursor`. Mode `session` runs locally. Mode `prompt` asks TypeSafe Jev for one route and four completeness checks. The client's chosen model still handles the task.

## Add a playbook

Put a UTF-8 Markdown file in `agents/playbooks/` and append an entry under `playbooks` in `agents/playbooks.yaml`. The loader reads that file on each request. No hook reinstall is needed.

```yaml
  - id: migration
    name: Migration
    when: 'Migrate an existing application to another database.'
    path: playbooks/migration.md
    requires:
      - id: outcome-realization
        when_missing: [goal, context, boundary, done]
```

Use a unique ID other than `none`, `continue` or `reset`. Paths must stay within the agents directory. Omit `requires` for independent playbooks. Any missing field listed in a rule activates its prerequisite. Rules run in list order, dependencies first, each book once. Cycles and unknown IDs invalidate the catalog. Cursor receives an ordered source list if the full text exceeds 10,000 characters.

## Data and state

The hook reads `TYPESAFE_API_KEY` from its environment or login zsh. It sends Jev up to 8,000 characters of the request, the active ID if any, catalog IDs and descriptions, and classification questions. For phrases referring back to a proposal such as “do it”, it also sends up to two recent user or assistant messages of 2,000 characters each. It excludes tool records and playbook bodies. A filter masks common credentials, but prose and pasted code may still contain sensitive information.

State lives in `~/.local/state/agent-routing/<client>/<SHA-256 of session ID>.json`. It stores the chosen ID, ordered IDs, missing fields, replay status and a digest for immediate redelivery when a stable event ID exists. A new task replaces the selection. Unrelated questions pause replay until the user continues the task. Cancel and clear remove the selection. A session event with source `compact` or `resume` reloads the current files for active tasks. Clients that omit that event cannot trigger replay.

## Verify and troubleshoot

Run `python3 ~/dotfiles/agents/hooks/instruction-routing/test_routing.py` for offline tests with synthetic events. Tests isolate the catalog and state with `AGENT_ROUTER_ROOT` and `AGENT_ROUTER_STATE_DIR`. The installer `install.py --home <directory>` registers Claude and Cursor, copies the scripts and removes the managed Codex hooks. Run `install.py --remove-codex-hooks` to remove only the Codex session, prompt, completion and obsolete pre-edit hooks from your home directory. A separate home also needs the agents catalog and Markdown files.

On failure the hook emits local reading guidance and lets the prompt through without advancing state. Check the error category on stderr, catalog paths and dependencies, and key availability with `zsh -lc 'test -n "$TYPESAFE_API_KEY"'`. The command checks presence without printing the key.
