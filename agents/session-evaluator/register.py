"""Offline requirement register. Replay has no access to the scoring inputs."""
import argparse
from collections import Counter
import json
import math
import os
import sys
from pathlib import Path
import tempfile

import register_engine as engine
from sources import rollouts


FIELDS = ('goal', 'constraints', 'approvals', 'rejected', 'unresolved')
GROUPS = ('corrections', 'rejections', 'controls')


def native(session):
    paths = [path for uid, _, path in rollouts(Path.home() / '.codex') if uid == session]
    if len(paths) != 1:
        raise ValueError(f'expected one root rollout for {session}, found {len(paths)}')
    return engine.read_events(paths[0])


def validate(rows):
    seen = set()
    for r in rows:
        key = r['id']
        if not isinstance(key, str) or not key or key in seen:
            raise ValueError('missing or duplicate event ID')
        for grant, proposal in r.get('approval_context', {}).items():
            if grant not in r['state']['approvals'] or proposal not in seen:
                raise ValueError(f'invalid approval context at {key}')
        seen.add(key)
        if not math.isfinite(r['at']):
            raise ValueError('invalid timestamp')
        for refs in [*(r['state'][k] for k in FIELDS), *(w['sources'] for w in r['warnings'])]:
            if not isinstance(refs, list) or not set(refs) <= seen:
                raise ValueError(f'unknown or future reference at {key}')


def replay(events, sid, tapes):
    if tapes is None:
        import register_legacy
        return list(register_legacy.replay(events))
    tape = tapes[sid]
    if tape[0]['version'] == 'register-2':
        import register_v2 as extractor
    else:
        import register_jev as extractor
    return list(extractor.replay(events, sid, tape))


def recordings(args):
    if args.tape is None:
        if getattr(args, 'scenario', None):
            raise ValueError('--scenario requires --tape')
        print('Historical English-rule baseline (no decision tape supplied)', file=sys.stderr)
        return None
    data = json.loads(args.tape.read_bytes())
    envelope = isinstance(data, dict) and isinstance(data.get('tapes'), dict)
    tapes = data['tapes'] if envelope else data
    if not isinstance(tapes, dict) or not tapes:
        raise ValueError('expected decision tapes keyed by scenario or session ID')
    versions = {data['version']} if envelope else set()
    for records in tapes.values():
        if not isinstance(records, list) or not records:
            raise ValueError('expected a nonempty decision tape')
        versions.update(r['version'] for r in records)
    if len(versions) != 1 or not versions <= {'register-1', 'register-2'}:
        raise ValueError('mixed or unknown decision tape versions')
    return tapes


def predict(args):
    tapes = recordings(args)
    if args.events:
        with args.events.open() as f:
            sid = args.scenario or 'synthetic'
            data = {sid: replay((json.loads(line) for line in f), sid, tapes)}
    else:
        if args.scenario:
            raise ValueError('--scenario requires --events')
        data = {sid: replay(native(sid), sid, tapes) for sid in args.session}
    for rows in data.values():
        if not any(r['kind'] == 'user' for r in rows) and args.session:
            raise ValueError('no supported user events in native rollout')
        validate(rows)
    return data


def comparable(state):
    return {k: frozenset(state[k]) for k in FIELDS} | {'status': state['status']}


def changes(before, after):
    return {k: (before[k] - after[k], after[k] - before[k]) if isinstance(before[k], frozenset)
            else (before[k], after[k]) for k in before if before[k] != after[k]}


def compare_states(rows, labels):
    expected = {t['id']: comparable(t['state']) for t in labels}
    if list(expected) != [r['id'] for r in rows if r['kind'] == 'user'] or len(expected) != len(labels):
        raise ValueError('expected one ordered state per user event')
    gold = actual = comparable(dict.fromkeys(FIELDS, []) | {'status': 'active'})
    seen = set()
    for r in rows:
        seen.add(r['id'])
        new = expected.get(r['id'], gold)
        if any(not new[k] <= seen for k in FIELDS):
            raise ValueError('reviewed state cites a future event')
        observed = comparable(r['state'])
        wanted, got = changes(gold, new), changes(actual, observed)
        delta = [k for k in wanted.keys() | got.keys() if wanted.get(k) != got.get(k)]
        wrong = changes(observed, new)
        yield dict(id=r['id'], kind=r['kind'], changed=bool(wanted), match=not wrong,
                   mismatched=sorted(wrong), delta_mismatched=sorted(delta))
        gold, actual = new, observed


def score_session(result, sid, rows, gold):
    validate(rows)
    index = {r['id']: r for r in rows}
    if list(index) != gold['ids']:
        raise ValueError('prediction IDs or order differ from reviewed history')
    order = {key: i for i, key in enumerate(index)}
    for t in compare_states(rows, gold['transitions']):
        result['transitions'].append(dict(session=sid, **t))
    alerts = []
    for r in rows:
        for w in r['warnings']:
            alerts.append(dict(session=sid, id=r['id'], kind=w['kind'], event_kind=r['kind'],
                               sources=w['sources'], outcome='unjudged'))
    result['alerts'].extend(alerts)
    episodes = {}
    for group in ('corrections', 'rejections'):
        for label in gold[group]:
            key = label['id']
            evidence = label['evidence']
            prior = label['prior']
            if any(order[i] >= order[key] for i in evidence + prior):
                raise ValueError('intervention cites later evidence')
            episode = label['episode']
            row = dict(session=sid, id=key, episode=episode, kind=label['kind'],
                       earliest_evidence=min(evidence, key=order.get) if evidence else None,
                       explicit_rejection=key in index[key]['state']['rejected'],
                       fresh=label['fresh'], outcome='missed')
            result[group].append(row)
            if not evidence or label['kind'] == 'unknown':
                row.update(outcome='unknown')
                continue
            if not label['fresh']:
                row.update(outcome='repeat')
                continue
            # One intervention may be both a correction and a rejection.
            token = (episode, key)
            if token not in episodes:
                hits = [a for a in alerts if a['id'] in evidence and
                        a['kind'] == label['kind'] and set(prior).intersection(a['sources'])
                        and a['outcome'] == 'unjudged']
                episodes[token] = hits[0] if hits else None
                for i, a in enumerate(hits):
                    a['outcome'] = 'duplicate' if i else 'matched'
            hit = episodes[token]
            if hit:
                at = index[hit['id']]['at']
                row.update(outcome='early', warning_id=hit['id'], warning_at=at,
                           warning_event_kind=hit['event_kind'],
                           lead_seconds=index[key]['at'] - at)
    for control in gold['controls']:
        key = control['id']
        if key not in index:
            raise ValueError('unknown control ID')
        flagged = [a for a in alerts if a['id'] == key and control['kind'] in ('any', a['kind'])]
        for a in flagged:
            if a['outcome'] != 'unjudged':
                raise ValueError('conflicting control and intervention')
            a['outcome'] = 'false_alarm'
        result['controls'].append(dict(session=sid, id=key, kind=control['kind'],
                                       outcome='false_alarm' if flagged else 'quiet'))


def score(predictions, gold):
    if not predictions or predictions.keys() != gold.keys():
        raise ValueError('session selection differs from reviewed history')
    result = {k: [] for k in ('transitions', 'alerts', *GROUPS)}
    for sid, rows in predictions.items():
        score_session(result, sid, rows, gold[sid])
    return result


def display(result):
    transitions = result['transitions']
    for label, rows in [('All', transitions),
                        ('User', [r for r in transitions if r['kind'] == 'user']),
                        ('Changed', [r for r in transitions if r['changed']]),
                        ('Unchanged', [r for r in transitions if not r['changed']])]:
        print(label, f"states {sum(r['match'] for r in rows)}/{len(rows)} exact,",
              f"{sum(not r['delta_mismatched'] for r in rows)}/{len(rows)} transitions exact")
    print('State mismatches by field', dict(Counter(k for r in result['transitions'] for k in r['mismatched'])))
    for group in (*GROUPS, 'alerts'):
        rows = result[group]
        print(group, len(rows), dict(Counter(r['outcome'] for r in rows)))
        if group in ('corrections', 'rejections'):
            eligible = [r for r in rows if r['outcome'] in ('early', 'missed')]
            print('  early among eligible', f"{sum(r['outcome'] == 'early' for r in eligible)}/{len(eligible)}")
        for r in rows:
            if (group == 'alerts' and r['outcome'] != 'unjudged') or r['outcome'] == 'quiet':
                continue
            detail = r.get('event_kind', '')
            if 'warning_id' in r:
                detail = (f"warning at {r['warning_event_kind']} {r['warning_id']} "
                          f"({r['lead_seconds']:.3f}s before)")
            evidence = r.get('earliest_evidence')
            if evidence:
                detail = f"first evidence {evidence} {detail}"
            if group == 'rejections':
                detail += f" recorded at intervention {r['explicit_rejection']}"
            print(' ', ' '.join(filter(None, (r['id'], r['kind'], r['outcome'], detail.rstrip()))))
    episodes = {(r['session'], r['episode']): r['outcome'] for group in GROUPS[:2]
                for r in result[group] if r['fresh']}
    print('Distinct fresh episodes', len(episodes), dict(Counter(episodes.values())))


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', delete=False) as f:
        try:
            json.dump(data, f, indent=2)
            f.write('\n')
            f.close()
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def inspect_source(events, key, sid, tapes):
    prefix = {}
    for event in events:
        prefix[event['id']] = event
        if event['id'] == key:
            rows = [*prefix.values(), *events] if tapes is not None else prefix.values()
            row = replay(rows, sid, tapes)[len(prefix) - 1]
            context = row.get('approval_context', {}).get(key)
            if context:
                print('Approval context', context)
                print(engine.card_text(prefix[context]))
                print('Grant', key)
            print(engine.card_text(event))
            return
    raise ValueError('unknown event ID')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    replay = commands.add_parser('replay')
    source = replay.add_mutually_exclusive_group(required=True)
    source.add_argument('--session', action='append')
    source.add_argument('--events', type=Path)
    scoring = commands.add_parser('score')
    scoring.add_argument('--predictions', type=Path, required=True)
    scoring.add_argument('--gold', type=Path, required=True)
    for command in (replay, scoring):
        command.add_argument('--output', type=Path, required=True)
    inspect = commands.add_parser('inspect')
    inspect.add_argument('--session', required=True)
    inspect.add_argument('--id', required=True)
    for command in (inspect, replay):
        command.add_argument('--tape', type=Path, help='offline Jev decisions or full benchmark run')
    replay.add_argument('--scenario', help='tape key for --events (default synthetic)')
    args = parser.parse_args()
    try:
        if args.command == 'inspect':
            inspect_source(native(args.session), args.id, args.session, recordings(args))
            return
        if args.command == 'score':
            data = score(json.loads(args.predictions.read_text()), json.loads(args.gold.read_text()))
            save(args.output, data)
            display(data)
        else:
            save(args.output, predict(args))
    except (ValueError, KeyError, TypeError, OSError, AttributeError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
