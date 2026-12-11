#!/usr/bin/env python3
"""Measure fresh-interpreter import costs for the experimental extensions.

Each case gets a new isolated interpreter. OS file caches are not flushed.
Child timings exclude interpreter startup; parent timings include startup,
child path setup, import(s), first native call, output and process teardown.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import statistics
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = HERE / 'build'

# Same child program for every case. Avoid importing instrumentation modules
# in the child before measuring imports. Validate origins after measurement.
CHILD = r'''
import sys
import time
root, build, package, backend = sys.argv[1:]
sys.path[:0] = [build, root]
name = '_timerit_probe_' + backend if backend else ''
assert 'timerit' not in sys.modules
assert not any(k.startswith('_timerit_probe_') for k in sys.modules)
now = time.perf_counter_ns
package_ns = native_ns = first_ns = -1
if package == '1':
    begin = now()
    ti = __import__('timerit')
    package_ns = now() - begin
    assert not any(k.startswith('_timerit_probe_') for k in sys.modules)
if backend:
    begin = now()
    mod = __import__(name)
    native_ns = now() - begin
    begin = now()
    elapsed = mod.clock_pair_ns()
    first_ns = now() - begin
    assert elapsed >= 0
if package == '1':
    assert ti.__file__ == root + '/timerit/__init__.py', ti.__file__
if backend:
    assert mod.__file__ == build + '/' + name + '.abi3.so', mod.__file__
    assert mod.LIMITED_API == 0x030A0000
print(package_ns, native_ns, first_ns)
'''


def summarize(vals):
    vals = sorted(vals)
    def q(p):
        return vals[round(p * (len(vals) - 1))]
    return dict(min=vals[0], p10=q(.1), median=statistics.median(vals),
                p90=q(.9), max=vals[-1])


def run_case(package, backend):
    argv = [sys.executable, '-I', '-c', CHILD, str(ROOT), str(BUILD),
            str(int(package)), backend or '']
    start = time.perf_counter_ns()
    proc = subprocess.run(argv, capture_output=True, text=True, check=True,
                          timeout=60)
    wall = time.perf_counter_ns() - start
    vals = list(map(int, proc.stdout.split()))
    if len(vals) != 3:
        raise RuntimeError(f'unexpected child output: {proc.stdout!r}')
    pkg, native, first = vals
    if ((pkg >= 0) != package or (native >= 0) != bool(backend)
            or (first >= 0) != bool(backend)):
        raise RuntimeError(f'inconsistent child output: {vals}')
    result = {'process_ns': wall}
    if package:
        result['package_import_ns'] = pkg
    if backend:
        result.update(native_import_ns=native, first_clock_pair_ns=first,
                      native_first_use_ns=native + first)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--backends', nargs='+', choices=['c', 'cfast', 'rust'],
                   default=['c', 'cfast', 'rust'])
    p.add_argument('--rounds', type=int, default=31)
    p.add_argument('--warmup-rounds', type=int, default=2,
                   help='Unrecorded fresh-process passes to warm file caches')
    p.add_argument('--seed', type=int, default=0)
    p.add_argument('--cpu', type=int, help='Pin parent and child to an allowed Linux CPU')
    p.add_argument('--output', type=Path, default=HERE / 'results-import.json')
    args = p.parse_args()
    if args.rounds <= 0 or args.warmup_rounds < 0 or len(set(args.backends)) != len(args.backends):
        p.error('require positive rounds, nonnegative warmups and unique backends')
    if args.cpu is not None:
        if not hasattr(os, 'sched_getaffinity') or args.cpu not in os.sched_getaffinity(0):
            p.error('requested CPU is outside available Linux affinity')
        os.sched_setaffinity(0, {args.cpu})
    suffix = '.abi3.so'
    builds = {}
    for name in args.backends:
        path = BUILD / ('_timerit_probe_' + name + suffix)
        manifest_path = BUILD / (name + '.json')
        if not path.is_file() or not manifest_path.is_file():
            p.error(f'build {name} for this platform first')
        manifest = json.loads(manifest_path.read_text())
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if manifest.get('abi') != 'cp310-abi3':
            p.error(f'{name} was not built for cp310-abi3')
        if manifest['backends'][name]['sha256'] != digest:
            p.error(f'{name} binary does not match build manifest')
        builds[name] = manifest
    cases = {'baseline': (False, None), 'timerit': (True, None)}
    for name in args.backends:
        cases['native_' + name] = (False, name)
        cases['timerit_then_' + name] = (True, name)
    records = {name: [] for name in cases}
    rng = random.Random(args.seed)
    for i in range(args.warmup_rounds + args.rounds):
        order = list(cases)
        rng.shuffle(order)
        for name in order:
            row = run_case(*cases[name])
            if i >= args.warmup_rounds:
                records[name].append(row)
    results = []
    print(f'{"case":<23} {"package us":>12} {"native us":>12} {"first us":>12} {"process ms":>12}')
    for name, rows in records.items():
        agg = {key: summarize([row[key] for row in rows]) for key in rows[0]}
        # Paired process differences are descriptive only: independent child
        # launches have scheduler/startup variation. Child import timings are
        # preferable for estimating the one-time lazy-loading cost.
        reference = 'timerit' if cases[name][0] else 'baseline'
        if name != reference:
            agg['paired_process_delta_ns'] = summarize([
                a['process_ns'] - b['process_ns']
                for a, b in zip(rows, records[reference])])
        results.append(dict(case=name, reference=reference, aggregate=agg, rounds=rows))
        def fmt(key, scale):
            return f'{agg[key]["median"] / scale:.2f}' if key in agg else '-'
        print(f'{name:<23} {fmt("package_import_ns", 1000):>12} '
              f'{fmt("native_import_ns", 1000):>12} {fmt("first_clock_pair_ns", 1000):>12} '
              f'{fmt("process_ns", 1e6):>12}')
    data = dict(schema_version=1, python=sys.version, executable=sys.executable,
                platform=platform.platform(), isolated=True, file_cache_flushed=False,
                affinity=sorted(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else None,
                config={**vars(args), 'output': str(args.output)}, builds=builds,
                script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                results=results)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, indent=2) + '\n')
    print('Results:', args.output)


if __name__ == '__main__':
    main()
