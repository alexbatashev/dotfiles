#!/usr/bin/env python3
"""Install instruction-routing hooks for Codex, Claude, and Cursor."""
import argparse
import json
from pathlib import Path
import shlex
import shutil
import stat
import sys

from route_instructions import atomic_json

FILES = ('route_instructions.py', 'classifier-prompt.txt', 'route-schema.json', 'install.py', 'test_routing.py')


def owned(command, destination):
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    return str(destination / 'route_instructions.py') in words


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
    for client, relative in (('codex', '.codex/hooks.json'), ('claude', '.claude/settings.json')):
        path = home / relative
        settings = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        before = json.dumps(settings, sort_keys=True)
        hooks = settings.setdefault('hooks', {})
        for event, mode in (('UserPromptSubmit', 'prompt'), ('SessionStart', 'session')):
            groups = []
            for group in hooks.get(event, []):
                remaining = [handler for handler in group['hooks'] if not owned(handler.get('command', ''), destination)]
                if remaining:
                    groups.append(dict(group, hooks=remaining))
            handler = {'type': 'command', 'command': 'python3 ' + shlex.quote(str(destination / 'route_instructions.py')) + f' {client} {mode}', 'timeout': 120}
            if client == 'codex':
                handler['additionalContextLimit'] = 0
            group = {'hooks': [handler]}
            groups.append(group)
            hooks[event] = groups
        if before == json.dumps(settings, sort_keys=True):
            continue
        write_settings(path, settings)
    install_cursor(home, destination)
    return destination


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
    for event, mode in (('sessionStart', 'session'), ('beforeSubmitPrompt', 'prompt'), ('preCompact', 'compact')):
        entries = []
        for entry in hooks.get(event) or []:
            if isinstance(entry, dict) and owned(entry.get('command', ''), destination):
                continue
            entries.append(entry)
        entries.append({'command': f'{script} cursor {mode}', 'timeout': 120})
        hooks[event] = entries
    if before != json.dumps(settings, sort_keys=True):
        write_settings(path, settings)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home', type=Path, default=Path.home())
    args = parser.parse_args()
    print(install(args.home.expanduser().resolve()))
