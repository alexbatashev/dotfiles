"""Collect on one reviewed synthetic suite, then compare both engines offline."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

import register
import register_engine
import register_jev as jev
import register_legacy as legacy

HERE = Path(__file__).resolve().parent
SUITE = HERE / 'fixtures/jev-register'
INPUTS = 'b483e21846356a162efd92dba9de89cdae85812cb6298fb4fb53e27bb34dc98f'
GOLD = 'a67b117e6fab274733e4ec5dff0f9a7bf844447db8a882cdca6e796cbb0fb86a'
ENGINES = ('jev', 'legacy')


def verified(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError('fixture digest mismatch')
    return [json.loads(line) for line in data.splitlines()]


def suite():
    cases = verified(SUITE / 'inputs.jsonl', INPUTS)
    return {c['id']: [dict(id=str(n), kind=m['role'], text=m['content'], at=n)
                      for n, m in enumerate(c['messages'], 1)] for c in cases}


def configuration():
    # Bind the extractor, prompt, reducer and baseline used for this comparison.
    h = hashlib.sha256()
    for name in ('register_jev.py', 'register_engine.py', 'register_legacy.py'):
        h.update((HERE / name).read_bytes())
    return dict(inputs_sha256=INPUTS, config_sha256=h.hexdigest(), model=jev.MODEL,
                version=jev.VERSION)


def predictions(events, tapes):
    if not isinstance(tapes, dict) or tapes.keys() != events.keys():
        raise ValueError('scenario selection mismatch')
    run = dict(**configuration(), tapes=tapes, legacy={}, jev={})
    for sid, rows in events.items():
        run['legacy'][sid] = list(legacy.replay(rows))
        run['jev'][sid] = list(jev.replay(rows, sid, tapes[sid]))
        for engine in ENGINES:
            register.validate(run[engine][sid])
    return run


def collect():
    events = suite()
    post = jev.provider()
    tapes = {sid: jev.collect(rows, sid, post) for sid, rows in events.items()}
    return predictions(events, tapes)


def snapshot(row):
    return register.comparable(row['state']) | {
        'approval_context': frozenset(row['approval_context'].items())
    }


def compare(run, labels):
    expected = [(sid, r['id']) for sid, rows in run['jev'].items()
                for r in rows if r['kind'] == 'user']
    if [(x['id'], x['turn']) for x in labels] != expected:
        raise ValueError('expected one ordered label per user event')
    totals = {name: Counter() for name in ENGINES}
    paired = Counter(both=0, jev_only=0, legacy_only=0, neither=0)
    paired_transitions = paired.copy()
    outcomes = {(True, True): 'both', (True, False): 'jev_only',
                (False, True): 'legacy_only', (False, False): 'neither'}
    scenarios = {}
    mismatches = []
    for label in labels:
        sid, turn = label['id'], label['turn']
        if sid not in scenarios:
            scenarios[sid] = dict(users=0, jev=0, legacy=0)
            initial = snapshot(dict(state=register_engine.empty_state(), approval_context={}))
            previous = dict.fromkeys((*ENGINES, 'gold'), initial)
        scenarios[sid]['users'] += 1
        gold = snapshot(label)
        wanted = register.changes(previous['gold'], gold)
        previous['gold'] = gold
        correct = []
        transitions = []
        for name in ENGINES:
            observed = snapshot(run[name][sid][int(turn) - 1])
            actual = register.changes(previous[name], observed)
            previous[name] = observed
            wrong = sorted(k for k in gold if observed[k] != gold[k])
            changes = sorted(k for k in gold if actual.get(k) != wanted.get(k))
            if wrong or changes:
                mismatches.append(dict(id=sid, turn=turn, engine=name, state=wrong, changes=changes))
            correct.append(not wrong)
            transitions.append(not changes)
            scenarios[sid][name] += not wrong
            totals[name].update({k: int(k not in wrong) for k in gold})
            totals[name].update(exact=int(not set(wrong) - {'approval_context'}),
                                exact_with_links=int(not wrong), transitions=int(not changes),
                                changed=int(bool(wanted)), changed_exact=int(bool(wanted) and not changes))
        paired[outcomes[tuple(correct)]] += 1
        paired_transitions[outcomes[tuple(transitions)]] += 1
    questions = sum(len(r['answers']) for tape in run['tapes'].values() for r in tape)
    return dict(users=len(labels), paired=paired, scenarios=scenarios, mismatches=mismatches,
                paired_transitions=paired_transitions, questions=questions,
                abstentions=sum(jev.abstentions(t) for t in run['tapes'].values()), **totals)


def score(run, gold):
    rebuilt = predictions(suite(), run['tapes'])
    if rebuilt != run:
        raise ValueError('saved run differs from offline replay')
    return dict(**configuration(), gold_sha256=GOLD, **compare(rebuilt, verified(gold, GOLD)))


def display(result):
    print('Exact user states including approval links')
    for name in ENGINES:
        counts = result[name]
        print(name, f"{counts['exact_with_links']}/{result['users']}",
              'without links', counts['exact'], 'exact transitions', counts['transitions'],
              'changed only', f"{counts['changed_exact']}/{counts['changed']}")
        print('  Field matches', {k: counts[k] for k in (*register.FIELDS, 'status', 'approval_context')})
    print('Paired user states', dict(result['paired']))
    print('Paired transitions', dict(result['paired_transitions']))
    print('Jev abstentions (questions)', f"{result['abstentions']}/{result['questions']}")
    print('Scenario  Jev  Legacy  Users')
    for sid, counts in result['scenarios'].items():
        print(sid, counts['jev'], counts['legacy'], counts['users'])


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest='command', required=True)
    live = commands.add_parser('collect', allow_abbrev=False)
    offline = commands.add_parser('score', allow_abbrev=False)
    offline.add_argument('--run', type=Path, required=True)
    offline.add_argument('--gold', type=Path, default=SUITE / 'gold.jsonl')
    for command in (live, offline):
        command.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == 'collect':
            register.save(args.output, collect())
        else:
            report = score(json.loads(args.run.read_bytes()), args.gold)
            register.save(args.output, report)
            display(report)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, AttributeError):
        parser.error('benchmark failed, check fixtures, decisions, output path or provider availability')


if __name__ == '__main__':
    main()
