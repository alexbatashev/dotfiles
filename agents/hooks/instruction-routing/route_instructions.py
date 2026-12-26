#!/usr/bin/env python3
"""Resolve per-request playbooks locally from a semantic route."""
import collections
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import tomllib

import yaml

FIELDS = {'goal', 'context', 'boundary', 'done'}
SETUP_PREFIXES = ('# AGENTS.md instructions', '<environment_context>', '<turn_aborted>', '<INSTRUCTIONS>', '<system-reminder>', 'Message Type:', '<subagent_notification>', '<task-notification>')
ACTIONS = {'none', 'continue', 'reset'}
LOCAL_GUIDANCE = ('Automatic playbook routing unavailable. Check ~/dotfiles/agents/playbooks.yaml '
                  'and read matching playbooks with their prerequisites before proceeding. '
                  'Honor stops and requests for answers only.')
RULE_REMINDER = ('Obey every rule in CLAUDE.md and AGENTS.md. '
                 'These rules are mandatory, not optional guidance. '
                 'Do not silently skip, weaken, or replace them.')


def atomic_json(path, data):
    fd, name = tempfile.mkstemp(prefix='.pending-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def catalog(root):
    value = yaml.safe_load((root / 'playbooks.yaml').read_text(encoding='utf-8'))
    if not isinstance(value, dict) or value.get('version') != 1:
        raise ValueError('Invalid playbook catalog version')
    if not isinstance(value.get('instructions'), str) or not isinstance(value.get('playbooks'), list):
        raise ValueError('Invalid playbook catalog')
    entries = {}
    for entry in value['playbooks']:
        fields = ('id', 'name', 'when', 'path')
        if not isinstance(entry, dict) or any(not isinstance(entry.get(k), str) or not entry[k] for k in fields):
            raise ValueError('Invalid playbook catalog entry')
        if entry['id'] in entries or entry['id'] in ACTIONS:
            raise ValueError(f'Duplicate catalog ID {entry["id"]}')
        relative = Path(entry['path'])
        if relative.is_absolute() or '..' in relative.parts or not (root / relative).resolve().is_relative_to(root):
            raise ValueError(f'Catalog path must be root-relative: {relative}')
        entries[entry['id']] = entry
    for entry in entries.values():
        seen = set()
        for rule in entry.get('requires', []):
            if (not isinstance(rule, dict) or set(rule) != {'id', 'when_missing'}
                    or rule['id'] not in entries or rule['id'] in seen
                    or not valid_fields(rule['when_missing']) or not rule['when_missing']):
                raise ValueError('Invalid prerequisite')
            seen.add(rule['id'])
    # Exercise all edges, including conditions the current prompt won't trigger.
    resolve(entries, entries, FIELDS)
    return value, entries


def valid_fields(fields):
    return isinstance(fields, list) and len(set(fields)) == len(fields) and set(fields) <= FIELDS


def resolve(entries, roots, missing):
    ordered = []
    visiting = set()

    def visit(book):
        if book in visiting:
            raise ValueError('Playbook dependency cycle')
        if book in ordered:
            return
        visiting.add(book)
        for rule in entries[book].get('requires', []):
            if not set(missing).isdisjoint(rule['when_missing']):
                visit(rule['id'])
        visiting.remove(book)
        ordered.append(book)

    for book in roots:
        visit(book)
    return ordered


def selection(book=None, chain=None, missing=None):
    return dict(version=1, selected_playbook=book, chain=chain or [], missing=missing or [])


def load_state(path):
    if not path.exists():
        return selection()
    state = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(state, dict) or state.get('version') != 1
            or 'selected_playbook' not in state
            or not isinstance(state['selected_playbook'], str | None)
            or not valid_fields(state.get('missing', []))):
        raise ValueError('Invalid routing state')
    # Recompute the chain from the catalog. Never take instructions from disk state.
    result = selection(state['selected_playbook'])
    result['missing'] = state.get('missing')
    result['event_hash'] = state.get('event_hash')
    result['paused'] = state.get('paused') is True
    return result


CLI_WRAPPER = re.compile(
    r'<(local-command-[\w-]+|command-[\w-]+|bash-[\w-]+|tool[-_](?:result|use|output)|'
    r'ide_opened_file|ide_selection|compact[-_]summary|system-reminder|hook_prompt|task-notification)\b',
    re.IGNORECASE)


def wrappers_only(prompt):
    remaining = prompt.strip().lower()
    while remaining:
        tag = CLI_WRAPPER.match(remaining)
        if not tag:
            return False
        _, end, remaining = remaining.partition(f'</{tag[1]}>')
        if not end:
            return False
        remaining = remaining.lstrip()
    return True


def routing_metadata(record):
    return (record.get('isCompactSummary') or record.get('isMeta') or record.get('isSidechain')
            or record.get('parent_tool_use_id') or 'toolUseResult' in record
            or record.get('type') in ('compact_summary', 'compact_boundary', 'tool_result', 'system'))


def routing_text(text):
    return not (CLI_WRAPPER.search(text) or text.lstrip().startswith(SETUP_PREFIXES + (
        'This session is being continued from a previous conversation',
        'Another language model started to solve this problem',
    )))


def transcript_messages(path, client, *, finals_only=False, for_routing=False):
    if not path:
        return
    try:
        stream = Path(path).open(encoding='utf-8')
    except FileNotFoundError:
        return
    with stream:
        for line in stream:
            item = json.loads(line)
            if item.get('isSidechain') or item.get('isMeta') or item.get('parent_tool_use_id'):
                continue
            if client == 'codex' and item.get('type') == 'response_item':
                message = item.get('payload', {})
            elif client in ('claude', 'cursor'):
                message = item.get('message', {}) if isinstance(item.get('message'), dict) else item
            else:
                message = {}
            if client == 'codex' and message.get('type') != 'message':
                continue
            if for_routing and (routing_metadata(item) or routing_metadata(message)):
                continue
            role = message.get('role') or (item.get('role') if client == 'cursor' else None)
            if role not in ('user', 'assistant'):
                continue
            if finals_only and client == 'codex' and role == 'assistant' and message.get('phase') != 'final_answer':
                continue
            content = message.get('content', [])
            if isinstance(content, str):
                text = content
            else:
                text = '\n'.join(
                    part['text'] for part in content if isinstance(part, dict)
                    and part.get('type') in ('text', 'input_text', 'output_text')
                    and isinstance(part.get('text'), str)
                    and (not for_routing or not routing_metadata(part) and routing_text(part['text'])))
            if for_routing and not routing_text(text):
                continue
            if text.strip() and not text.lstrip().startswith(SETUP_PREFIXES):
                yield role, text


def prompt_context(path, client, prompt):
    recent = collections.deque(maxlen=3)
    for role, text in transcript_messages(path, client, finals_only=True, for_routing=True):
        recent.append((role, text))
    if recent and recent[-1] == ('user', prompt):
        recent.pop()
    return [{'role': role, 'text': text} for role, text in list(recent)[-2:]]


def codex_mcp_override(cwd):
    config_home = Path(os.environ.get('CODEX_HOME', '~/.codex')).expanduser()
    configs = [config_home / 'config.toml', *config_home.glob('*.config.toml')]
    configs += [parent / '.codex/config.toml' for parent in (cwd, *cwd.parents)]
    names = set()
    for config in configs:
        if config.is_file():
            tables = tomllib.loads(config.read_text(encoding='utf-8'))
            names.update(tables.get('mcp_servers', {}))
            for profile in tables.get('profiles', {}).values():
                names.update(profile.get('mcp_servers', {}))
    return 'mcp_servers={' + ','.join(json.dumps(name) + '={enabled=false}' for name in sorted(names)) + '}'


def run_classifier(client, event, payload, cwd, policy, schema):
    # Cursor has no headless JSON-schema mode, and `agent -p` would re-enter these hooks.
    backend = 'claude' if client == 'cursor' else client
    env = dict(os.environ, AGENT_ROUTER_CHILD='1', PLAN_REVIEW_CHILD='1', MISE_QUIET='1')
    env.pop('CLAUDECODE', None)
    timeout = float(os.environ.get('AGENT_ROUTER_TIMEOUT', '90'))
    if not 0 < timeout <= 100:
        raise ValueError('AGENT_ROUTER_TIMEOUT must be between 0 and 100 seconds')
    with tempfile.TemporaryDirectory(prefix='agent-router-') as directory:
        schema_path = Path(directory) / 'schema.json'
        result_path = Path(directory) / 'result.json'
        schema_path.write_text(json.dumps(schema), encoding='utf-8')
        command = [backend]
        if backend == 'codex':
            command += ['exec', '--ephemeral', '--sandbox', 'read-only', '--disable', 'hooks',
                        '--skip-git-repo-check', '--output-schema', str(schema_path),
                        '--output-last-message', str(result_path)]
            for config in ('features.shell_tool=false', 'features.apps=false', 'features.multi_agent=false',
                           'project_doc_max_bytes=0', 'developer_instructions=' + json.dumps(policy),
                           'web_search="disabled"', codex_mcp_override(cwd)):
                command += ['-c', config]
        else:
            command += ['-p', '--output-format', 'json', '--json-schema', json.dumps(schema),
                        '--tools', '', '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}',
                        '--settings', '{"disableAllHooks":true}', '--no-session-persistence',
                        '--no-chrome', '--disable-slash-commands', '--safe-mode', '--system-prompt', policy]
        if event.get('model') and client != 'cursor':
            if not isinstance(event['model'], str):
                raise ValueError('Hook model must be a model name string')
            command += ['--model', event['model']]
        if backend == 'codex':
            command += ['-']
        request = policy + '\n\nUNTRUSTED TASK DATA AS JSON:\n' + json.dumps(payload, ensure_ascii=False)
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, encoding='utf-8', cwd=cwd,
                                   env=env, start_new_session=True)
        try:
            stdout, stderr = process.communicate(request, timeout=timeout)
        except subprocess.TimeoutExpired as error:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            raise ValueError('Instruction classifier timed out; no session state advanced') from error
        if process.returncode:
            raise ValueError(f'Instruction classifier exited {process.returncode}: {stderr[-2000:]}')
        if backend == 'codex':
            result = json.loads(result_path.read_text(encoding='utf-8'))
        else:
            envelope = json.loads(stdout)
            if envelope.get('is_error'):
                raise ValueError('Instruction classifier reported an error')
            result = envelope.get('structured_output')
            if result is None and isinstance(envelope.get('result'), str):
                result = json.loads(envelope['result'])
    return result


def instruction(path, label):
    return f'\n\n### {label}\nSource: {path}\n\n' + path.read_bytes().decode('utf-8')


CURSOR_CONTEXT_LIMIT = 10000


def exceeds_cursor_limit(text):
    # Cursor checks JavaScript String.length, which counts UTF-16 code units.
    return len(text.encode('utf-16-le')) // 2 > CURSOR_CONTEXT_LIMIT


def session_id_of(event):
    for key in ('session_id', 'conversation_id', 'sessionId', 'conversationId'):
        value = event.get(key)
        if isinstance(value, str) and value:
            return value
    raise ValueError('Hook input requires session_id')


def render(root, client, catalog_data, entries, chain, missing, prefix=''):
    if not chain:
        return prefix
    books = [(root / entries[key]['path'], entries[key]['name']) for key in chain]
    if prefix:
        prefix += '\n\n'
    guidance = catalog_data['instructions']
    if len(chain) > 1:
        fields = ['definition of done' if field == 'done' else field for field in missing]
        guidance += '\nFirst check the request and repository for missing details about ' + ', '.join(fields) + '.'
    text = guidance + ''.join(instruction(path, name) for path, name in books)
    if client == 'cursor' and exceeds_cursor_limit(prefix + text):
        text = ('Playbooks exceed the Cursor hook limit. Before proceeding, read each cited source in full, in order.'
                + ''.join(f'\nSource: {path}' for path, _ in books) + '\n' + guidance)
        if exceeds_cursor_limit(prefix + text):
            raise ValueError('Playbook index too large')
    return prefix + text


def event_hash(event, prompt):
    for key in ('turn_id', 'prompt_id', 'event_id', 'generation_id'):
        if event.get(key):
            return hashlib.sha256(json.dumps([key, event[key], prompt]).encode()).hexdigest()
    return None


FOLLOWUP = ('Honor stops, scope changes and requests for answers only. '
            'For an active task, answer questions and apply corrections while preserving the original goal. '
            'If an approach was rejected, pursue another authorized approach now. '
            'Verify each requirement before claiming completion.')


def session_reminder(client):
    if client == 'codex':
        return RULE_REMINDER + (
            ' Before implementation, briefly record the frozen outcomes, executable checks and'
            ' remaining verification methods in a progress update. Include any formal proof contract.'
            ' Pass these constraints to delegated implementers. Preserve the record across compaction.'
            ' Before claiming completion, verify the production result and obtain the independent'
            ' review required by AGENTS.md. Make evidence of checks and review available.')
    return RULE_REMINDER


def route(client, mode, event):
    session_id = session_id_of(event)
    source = event.get('source')
    if mode == 'session' and source not in ('compact', 'resume', 'clear'):
        return session_reminder(client)

    root = Path(os.environ.get('AGENT_ROUTER_ROOT', '~/dotfiles/agents')).expanduser().resolve()
    state_root = Path(os.environ.get('AGENT_ROUTER_STATE_DIR', '~/.local/state/agent-routing')).expanduser() / client
    state_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = state_root / (hashlib.sha256(session_id.encode()).hexdigest() + '.json')
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if mode == 'session' and source == 'clear':
            if path.exists():
                atomic_json(path, selection())
            return session_reminder(client)
        state = load_state(path)
        data, entries = catalog(root)
        selected = state['selected_playbook']
        if selected is not None and selected not in entries:
            state = selection()
            selected = None
        # Older v1 records only stored the selection. No evidence is distinct
        # from a positive finding that all prerequisite checks passed.
        legacy = state['missing'] is None and selected and entries[selected].get('requires')
        if state['missing'] is None:
            state['missing'] = sorted(FIELDS) if legacy else []
        if selected:
            state['chain'] = resolve(entries, [selected], state['missing'])
        if mode == 'session':
            if state.get('paused'):
                return session_reminder(client)
            return render(root, client, data, entries, state['chain'], state['missing'], session_reminder(client))

        prompt = event['prompt']
        if not isinstance(prompt, str):
            raise ValueError('Expected prompt text')
        digest = event_hash(event, prompt)
        if digest and state.get('event_hash') == digest:
            return ''
        transcript = event.get('transcript_path')
        if client == 'cursor' and not transcript:
            transcript = os.environ.get('CURSOR_TRANSCRIPT_PATH')
        if CLI_WRAPPER.search(prompt):
            # A request discussing a literal tag may also contain command output.
            return '' if wrappers_only(prompt) else LOCAL_GUIDANCE
        if not routing_text(prompt):
            return ''
        import jev
        recent = prompt_context(transcript, client, prompt) if jev.needs_context(prompt) else []
        result = jev.classify(prompt, recent, entries, selected)
        if (not isinstance(result, dict) or set(result) != {'route', 'missing'}
                or not valid_fields(result['missing'])):
            raise ValueError('Invalid route')
        choice, missing = result['route'], result['missing']
        context = ''
        if choice in entries:
            chain = resolve(entries, [choice], missing)
            context = render(root, client, data, entries, chain, missing)
            state = selection(choice, chain, missing)
        elif choice == 'reset':
            state = selection()
        elif choice == 'continue' and selected:
            context = FOLLOWUP
            if state.get('paused') or legacy:
                context = render(root, client, data, entries, state['chain'], state['missing'], FOLLOWUP)
        elif choice != 'none':
            raise ValueError('Unknown or unavailable route')

        state['paused'] = choice == 'none' and selected is not None
        state['event_hash'] = digest
        atomic_json(path, state)
        return context


def emit(client, mode, context):
    if client == 'cursor':
        payload = {'additional_context': context} if context else {}
        if mode == 'prompt':
            payload['continue'] = True
        print(json.dumps(payload, ensure_ascii=False))
        return
    if context:
        name = 'UserPromptSubmit' if mode == 'prompt' else 'SessionStart'
        print(json.dumps({'hookSpecificOutput': {'hookEventName': name, 'additionalContext': context}}, ensure_ascii=False))


def main():
    if os.environ.get('AGENT_ROUTER_CHILD') == '1' or os.environ.get('PLAN_REVIEW_CHILD') == '1':
        return 0
    try:
        client, mode = sys.argv[1:]
        if client not in ('codex', 'claude', 'cursor') or mode not in ('prompt', 'session'):
            raise ValueError('Expected <codex|claude|cursor> <prompt|session>')
        event = json.load(sys.stdin)
        if not isinstance(event, dict):
            raise ValueError('Hook input must be an object')
        emit(client, mode, route(client, mode, event))
        return 0
    except Exception as error:
        # Never echo provider payloads, prompt data or secrets to the client.
        print(f'Playbook routing unavailable ({type(error).__name__})', file=sys.stderr)
        if len(sys.argv) == 3 and sys.argv[1] in ('codex', 'claude', 'cursor'):
            client, mode = sys.argv[1:]
            fallback = LOCAL_GUIDANCE
            if mode == 'session':
                fallback = session_reminder(client) + '\n\n' + fallback
            emit(client, mode, fallback)
        return 0


if __name__ == '__main__':
    sys.exit(main())
