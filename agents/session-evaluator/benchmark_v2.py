"""In-sample follow-up using the same reviewed synthetic scenarios as register-1."""
import argparse
import hashlib
import json
from pathlib import Path

import benchmark
import register
import register_v2 as jev


def predictions(events, tapes):
    if not isinstance(tapes, dict) or tapes.keys() != events.keys():
        raise ValueError('scenario selection mismatch')
    digest = hashlib.sha256()
    for name in ('register_jev.py', 'register_engine.py', 'register_legacy.py',
                 'register_v2.py', 'benchmark.py', 'benchmark_v2.py', 'register.py'):
        digest.update((benchmark.HERE / name).read_bytes())
    run = dict(in_sample=True, inputs_sha256=benchmark.INPUTS, config_sha256=digest.hexdigest(),
               model=jev.MODEL, version=jev.VERSION, tapes=tapes, legacy={}, jev={})
    for sid, rows in events.items():
        run['legacy'][sid] = list(benchmark.legacy.replay(rows))
        run['jev'][sid] = list(jev.replay(rows, sid, tapes[sid]))
        for engine in benchmark.ENGINES:
            register.validate(run[engine][sid])
    return run


def collect():
    events = benchmark.suite()
    post = jev.provider()
    return predictions(events, {sid: jev.collect(rows, sid, post) for sid, rows in events.items()})


def score(run):
    rebuilt = predictions(benchmark.suite(), run['tapes'])
    if rebuilt != run:
        raise ValueError('saved run differs from offline replay')
    gold = benchmark.verified(benchmark.SUITE / 'gold.jsonl', benchmark.GOLD)
    metadata = {k: v for k, v in rebuilt.items() if k not in ('tapes', *benchmark.ENGINES)}
    return dict(**metadata, gold_sha256=benchmark.GOLD, **benchmark.compare(rebuilt, gold))


def display(report):
    print('In-sample follow-up on previously reviewed scenarios', report['version'])
    benchmark.display(report)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest='command', required=True)
    live = commands.add_parser('collect', allow_abbrev=False)
    offline = commands.add_parser('score', allow_abbrev=False)
    offline.add_argument('--run', type=Path, required=True)
    for command in (live, offline):
        command.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == 'collect':
            register.save(args.output, collect())
        else:
            report = score(json.loads(args.run.read_bytes()))
            register.save(args.output, report)
            display(report)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, AttributeError, IndexError):
        parser.error('follow-up failed, check fixtures, decisions, output path or provider availability')


if __name__ == '__main__':
    main()
