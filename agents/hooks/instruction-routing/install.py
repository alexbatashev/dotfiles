#!/usr/bin/env python3
"""Install instruction-routing hooks for Claude and Cursor and retire the Codex hooks."""
import argparse
import json
from pathlib import Path
import shlex
import shutil
import stat

from route_instructions import atomic_json

FILES = ('route_instructions.py', 'jev.py', 'install.py', 'test_routing.py',
         'check_completion.py')


def owned(command, destination):
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    return str(destination / 'route_instructions.py') in words


def remove_codex_hooks(home):
    path = home / '.codex/hooks.json'
    if not path.exists():
        return
    destination = home / 'dotfiles/agents/hooks/instruction-routing'
    router = str(destination / 'route_instructions.py')
    commands = {
        'SessionStart': shlex.join(['python3', router, 'codex', 'session']),
        'UserPromptSubmit': shlex.join(['python3', router, 'codex', 'prompt']),
        'Stop': shlex.join(['python3', str(destination / 'check_completion.py')]),
        'PreToolUse': shlex.join(['python3', str(destination / 'check_implementation.py')]),
    }
    settings = json.loads(path.read_text(encoding='utf-8'))
    hooks = settings.get('hooks', {})
    changed = False
    for event, command in commands.items():
        groups = hooks.get(event, [])
        kept = []
        for group in groups:
            remaining = [h for h in group['hooks']
                         if not (h.get('type') == 'command' and h.get('command') == command)]
            if remaining or not group['hooks']:
                kept.append(dict(group, hooks=remaining))
        if kept != groups:
            changed = True
            if kept:
                hooks[event] = kept
            else:
                del hooks[event]
    if changed:
        write_settings(path, settings)


def install(home):
    destination = home / 'dotfiles/agents/hooks/instruction-routing'
    destination.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        source, target = Path(__file__).resolve().parent / name, destination / name
        if source.resolve() == target.resolve():
            continue
        if target.exists() and source.read_bytes() == target.read_bytes():
            continue
        if target.exists():
            backup = target.with_name(target.name + '.instruction-routing-backup')
            if not backup.exists():
                shutil.copy2(target, backup)
        shutil.copy2(source, target)
    remove_codex_hooks(home)
    install_claude(home, destination)
    install_cursor(home, destination)
    return destination


def install_claude(home, destination):
    path = home / '.claude/settings.json'
    settings = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    before = json.dumps(settings, sort_keys=True)
    hooks = settings.setdefault('hooks', {})
    for event, mode in (('UserPromptSubmit', 'prompt'), ('SessionStart', 'session')):
        groups = []
        for group in hooks.get(event, []):
            remaining = [handler for handler in group['hooks'] if not owned(handler.get('command', ''), destination)]
            if remaining:
                groups.append(dict(group, hooks=remaining))
        handler = {'type': 'command', 'command': 'python3 ' + shlex.quote(str(destination / 'route_instructions.py')) + f' claude {mode}', 'timeout': 120}
        group = {'hooks': [handler]}
        groups.append(group)
        hooks[event] = groups
    if before != json.dumps(settings, sort_keys=True):
        write_settings(path, settings)


def write_settings(path, settings):
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o600
    if path.exists():
        backup = path.with_name(path.name + '.instruction-routing-backup')
        if not backup.exists():
            shutil.copy2(path, backup)
    atomic_json(path, settings)
    path.chmod(mode)


def install_cursor(home, destination):
    path = home / '.cursor/hooks.json'
    settings = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    if not isinstance(settings, dict):
        raise ValueError('Cursor hooks.json must be an object')
    before = json.dumps(settings, sort_keys=True)
    settings.setdefault('version', 1)
    hooks = settings.setdefault('hooks', {})
    if not isinstance(hooks, dict):
        raise ValueError('Cursor hooks.json hooks must be an object')
    script = 'python3 ' + shlex.quote(str(destination / 'route_instructions.py'))
    for event, mode in (('sessionStart', 'session'), ('beforeSubmitPrompt', 'prompt'), ('preCompact', None)):
        entries = []
        for entry in hooks.get(event) or []:
            if isinstance(entry, dict) and owned(entry.get('command', ''), destination):
                continue
            entries.append(entry)
        if mode:
            entries.append({'command': f'{script} cursor {mode}', 'timeout': 120})
        if entries:
            hooks[event] = entries
        else:
            hooks.pop(event, None)
    if before != json.dumps(settings, sort_keys=True):
        write_settings(path, settings)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home', type=Path, default=Path.home())
    parser.add_argument('--remove-codex-hooks', '--codex-stop-only', '--codex-checks-only',
                        action='store_true', help='Only remove the managed Codex hooks')
    args = parser.parse_args()
    home = args.home.expanduser().resolve()
    if args.remove_codex_hooks:
        remove_codex_hooks(home)
    else:
        print(install(home))
