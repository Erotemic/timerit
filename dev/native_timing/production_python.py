#!/usr/bin/env python3
"""Compare the production Python patch with an immutable pre-patch Git revision.

Unlike benchmark.py, this harness compares the real public Timerit API with
its historical implementation, not a restricted deferred-state prototype.
"""
import argparse
import json
from pathlib import Path
import platform
import random
import statistics
import subprocess
import sys
import time
import types

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from timerit import Timerit


def baseline_class(rev):
    args = ['git', '-c', f'safe.directory={ROOT}', '-C', str(ROOT), 'show']
    source = subprocess.check_output(args + [f'{rev}:timerit/core.py'])
    mod = types.ModuleType('_timerit_baseline_core')
    exec(compile(source, f'{rev}:timerit/core.py', 'exec'), mod.__dict__)
    return mod.Timerit


def noop():
    pass


def run(cls, kind, bestof, samples, values):
    ti = cls(samples, bestof=bestof, verbose=0)
    if kind in ('record', 'format'):
        ti.times = values.copy()
        ti.n_loops = samples
        ti.total_time = sum(values)
    start = time.perf_counter_ns()
    if kind == 'call':
        ti.call(noop)
    elif kind == 'inline':
        for timer in ti:
            with timer:
                pass
    elif kind == 'implicit':
        for _ in ti:
            pass
    elif kind == 'record':
        ti._record_measurement()
    elif kind == 'format':
        ti.report()
    elapsed = time.perf_counter_ns() - start
    return elapsed / samples


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--baseline', default='b090c8d07717')
    p.add_argument('--samples', type=int, default=20000)
    p.add_argument('--rounds', type=int, default=9)
    p.add_argument('--seed', type=int, default=0)
    p.add_argument('--output', type=Path, default=Path('dev/native_timing/results-production-python.json'))
    a = p.parse_args()
    if a.samples < 1 or a.rounds < 1:
        p.error('samples and rounds must be positive')
    baseline = baseline_class(a.baseline)
    rng = random.Random(a.seed)
    values = [rng.randrange(25, 150) * 1e-9 for _ in range(a.samples)]
    cases = [(bestof, kind) for bestof in (1, 3, 32)
             for kind in ('call', 'inline', 'implicit', 'record', 'format')]
    implementations = {'baseline': baseline, 'updated': Timerit}
    # Exact comparison on identical input, independent of measured timings.
    for bestof in (1, 3, 32):
        old, new = [cls(a.samples, bestof=bestof, verbose=0, unit='ns')
                    for cls in implementations.values()]
        for ti in (old, new):
            ti.times = values.copy()
            ti.n_loops = a.samples
            ti.total_time = sum(values)
        assert old._record_measurement() == new._record_measurement()
        assert old.report(verbose=3) == new.report(verbose=3)
    jobs = [(b, k, impl) for b, k in cases for impl in implementations]
    rounds = {job: [] for job in jobs}
    # One warmup round, followed by randomized interleaved observations.
    for i in range(a.rounds + 1):
        rng.shuffle(jobs)
        for b, k, impl in jobs:
            cost = run(implementations[impl], k, b, a.samples, values)
            if i:
                rounds[b, k, impl].append(cost)
    results = []
    print('bestof   path      old ns/sample  new ns/sample  speedup')
    for b, k in cases:
        old, new = [rounds[b, k, impl] for impl in implementations]
        old_med, new_med = statistics.median(old), statistics.median(new)
        print(f'{b:6}   {k:8}  {old_med:13.2f}  {new_med:13.2f}  {old_med/new_med:6.2f}x')
        results.append(dict(bestof=b, path=k, baseline=old, updated=new,
                            baseline_median=old_med, updated_median=new_med,
                            speedup=old_med/new_med))
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(dict(
        python=sys.version, platform=platform.platform(), baseline=a.baseline,
        samples=a.samples, rounds=a.rounds, seed=a.seed, results=results,
    ), indent=2) + '\n')
    print('Results:', a.output)


if __name__ == '__main__':
    main()
