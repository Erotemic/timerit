#!/usr/bin/env python3
"""End-to-end public sampling API benchmark (warm backend, no printing)."""
import argparse
import importlib
import json
from pathlib import Path
import platform
import random
import statistics
import sys
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from timerit import Timerit
from timerit import _sampling


def make_callable(work):
    source = 'def workload():\n    x = 0\n' + '    x += 1\n' * work
    scope = {}
    exec(source, scope)
    return scope['workload']


def run(fn, backend, n, bestof, batch):
    ti = Timerit(n, bestof=bestof, verbose=0)
    if backend == 'c-reference':
        _sampling._native = reference
        _sampling._native_error = None
    elif backend == 'rust':
        _sampling._native = rust
        _sampling._native_error = None
    start = time.perf_counter_ns()
    if backend == 'legacy':
        ti.call(fn)
    else:
        ti.sample_call(fn, backend='rust' if backend == 'c-reference' else backend,
                       batch=batch)
    wall = time.perf_counter_ns() - start
    assert len(ti.times) == ti.n_loops == n
    # All report finalization and bookkeeping is in wall, but no construction,
    # print or per-round quantile calculation is timed.
    return dict(wall_ns_per_sample=wall/n, wall_ns_per_call=wall/(n*batch),
                median_ns_per_call=statistics.median(ti.times)*1e9/batch,
                min_ns_per_call=min(ti.times)*1e9/batch)


def main():
    global rust, reference
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--backends', nargs='+', choices=['python', 'rust', 'c-reference'],
                   default=['python', 'rust'])
    p.add_argument('--samples', type=int, default=20000)
    p.add_argument('--rounds', type=int, default=9)
    p.add_argument('--bestof', nargs='+', type=int, default=[3])
    p.add_argument('--work', nargs='+', type=int, default=[0, 1, 8, 64])
    p.add_argument('--batch', nargs='+', type=int, default=[1])
    p.add_argument('--seed', type=int, default=0)
    p.add_argument('--output', type=Path, default=HERE / 'results-production-sampling.json')
    a = p.parse_args()
    if (a.samples <= 0 or a.rounds <= 0 or min(a.bestof) <= 0 or
            min(a.batch) <= 0 or min(a.work) < 0):
        p.error('counts must be positive, work nonnegative')
    a.backends = list(dict.fromkeys(a.backends))
    if 'rust' in a.backends:
        rust = _sampling._get_native('rust')
    if 'c-reference' in a.backends:
        sys.path.insert(0, str(HERE / 'build'))
        reference = importlib.import_module('_timerit_probe_c')
        assert reference.SAMPLING_ABI == _sampling._NATIVE_ABI
    jobs = [(w, b, k, backend) for w in a.work for b in a.bestof
            for k in a.batch for backend in ['legacy', *a.backends]
            if k == 1 or backend != 'legacy']
    workloads = {w: make_callable(w) for w in a.work}
    rows = {job: [] for job in jobs}
    rng = random.Random(a.seed)
    for i in range(a.rounds+1):
        rng.shuffle(jobs)
        for w, b, k, backend in jobs:
            result = run(workloads[w], backend, a.samples, b, k)
            if i:
                rows[w, b, k, backend].append(result)
    results = []
    print('work  bestof batch backend       median ns/call  wall ns/sample  wall ns/call')
    for (w, b, k, backend), obs in sorted(rows.items()):
        agg = {name: statistics.median(x[name] for x in obs) for name in obs[0]}
        results.append(dict(work=w, bestof=b, batch=k, backend=backend,
                            aggregate=agg, rounds=obs))
        print(f'{w:4} {b:7} {k:5} {backend:12} {agg["median_ns_per_call"]:15.2f} '
              f'{agg["wall_ns_per_sample"]:15.2f} {agg["wall_ns_per_call"]:13.2f}')
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(dict(python=sys.version, platform=platform.platform(),
                        config={**vars(a), 'output': str(a.output)}, results=results),
                        indent=2) + '\n')
    print('Results:', a.output)


if __name__ == '__main__':
    main()
