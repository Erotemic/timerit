#!/usr/bin/env python3
"""Characterize measurement floor, batching and workload sensitivity.

No absolute ground truth is available for Python bytecode. Large-batch
measurements are a same-dispatch reference, not an unbiased oracle. Raw batch
elapsed values include calls, disposal and the inner loop, and are not corrected.
"""
import argparse
import gc
import hashlib
import json
import os
import platform
import random
import statistics as st
import sys
import time
import timeit
from pathlib import Path

from benchmark import HERE, describe, load_backends, make_callable

now = time.perf_counter_ns


def python_batches(fn, n, batch):
    # Preconstruct the repeated inner iterator's iterable outside timing.
    # For batch=1 match the raw callable benchmark instead of measuring a loop.
    indices = range(batch)
    out = []
    if batch == 1:
        for _ in range(n):
            start = now()
            fn()
            end = now()
            out.append(end - start)
    else:
        for _ in range(n):
            start = now()
            for _ in indices:
                fn()
            end = now()
            out.append(end - start)
    return out


def native_batches(mod, fn, n, batch):
    return memoryview(mod.sample_batches_ns(fn, n, batch)).cast('q')


def round_summary(values, wall, batch):
    raw = describe(values)
    # Preserve raw integer durations in the optional sample payload; summaries
    # are expressed both per batch and per call, never rounded to integer ns.
    return dict(batch_ns=raw, per_call_ns={k: v / batch for k, v in raw.items()},
                wall_ns_per_call=wall / (len(values) * batch))


def median_and_range(values):
    return dict(median=st.median(values), low=min(values), high=max(values))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--backends', nargs='+', choices=['c', 'cfast', 'rust'], default=['c', 'cfast', 'rust'])
    p.add_argument('--batches', nargs='+', type=int, default=[1, 4, 16, 64, 256])
    p.add_argument('--work', nargs='+', type=int, default=[0, 1, 2, 4, 8, 64])
    p.add_argument('--calls', type=int, default=65536, help='Exact calls per configuration per round; divisible by every batch size')
    p.add_argument('--rounds', type=int, default=9)
    p.add_argument('--seed', type=int, default=0)
    p.add_argument('--cpu', type=int, help='Pin this process to an allowed logical CPU (Linux)')
    p.add_argument('--output', type=Path, default=HERE / 'results-quality.json')
    p.add_argument('--raw', action='store_true', help='Store all batch durations as integer ns; may be large')
    args = p.parse_args()
    batches = sorted(set(args.batches))
    work = sorted(set(args.work))
    if (args.calls <= 0 or args.rounds <= 0 or min(batches) <= 0 or
        any(args.calls % b or args.calls // b < 2 for b in batches) or
        min(work) < 0 or 0 not in work or 1 not in batches or
        len(batches) != len(args.batches) or len(work) != len(args.work) or
        len(set(args.backends)) != len(args.backends)):
        p.error('require unique positive batches including 1, unique nonnegative work including 0, and >=2 exact samples per batch size')
    if args.cpu is not None:
        if args.cpu not in os.sched_getaffinity(0):
            p.error('requested CPU is outside current affinity')
        os.sched_setaffinity(0, {args.cpu})
    clock = time.get_clock_info('perf_counter')
    if clock.implementation != 'clock_gettime(CLOCK_MONOTONIC)':
        p.error('Python and native clock sources must match')
    modules = load_backends(args.backends)
    fns = {w: make_callable(w) for w in work}
    runners = {'python': python_batches}
    for name, mod in modules.items():
        runners[name] = lambda fn, n, b, mod=mod: native_batches(mod, fn, n, b)
    refs = {w: timeit.Timer('fn()', globals={'fn': fn}, timer=now) for w, fn in fns.items()}
    records = {(name, b, w): [] for name in runners for b in batches for w in work}
    references = {w: [] for w in work}
    pair_records = {name: [] for name in runners}
    rng = random.Random(args.seed)
    previous_gc = gc.isenabled()
    gc.disable()
    try:
        for name, b, w in records:
            runners[name](fns[w], min(2048, args.calls // b), b)
        for ref in refs.values():
            ref.timeit(min(args.calls, 2048))
        for _ in range(args.rounds):
            # Randomize backend/batch blocks and work order within each block.
            # Work=0 and other workloads are near in time but not simultaneous.
            blocks = [(name, b) for name in runners for b in batches]
            rng.shuffle(blocks)
            for name, b in blocks:
                order = work.copy()
                rng.shuffle(order)
                for w in order:
                    n = args.calls // b
                    begin = now()
                    vals = runners[name](fns[w], n, b)
                    wall = now() - begin
                    if len(vals) != n or min(vals) < 0:
                        raise RuntimeError('invalid samples')
                    r = round_summary(vals, wall, b)
                    if args.raw:
                        r['samples_ns'] = list(vals)
                    records[name, b, w].append(r)
            order = work.copy()
            rng.shuffle(order)
            for w in order:
                references[w].append(refs[w].timeit(args.calls) / args.calls)
            # Pair measurements: same native or Python clock source, different
            # boundary from callable batches; never used as a correction.
            for name in runners:
                if name == 'python':
                    pairs = []
                    for _ in range(min(args.calls, 4096)):
                        start = now()
                        end = now()
                        pairs.append(end - start)
                else:
                    pair = modules[name].clock_pair_ns
                    pairs = [pair() for _ in range(min(args.calls, 4096))]
                pair_records[name].append(describe(pairs))
    finally:
        if previous_gc:
            gc.enable()
    result = []
    print(f'{"backend":<8} {"batch":>5} {"work":>5} {"ns/call":>10} {"p90":>9} {"delta0":>9} {"vs large":>9} {"wall/call":>10}')
    for (name, b, w), rows in records.items():
        med = [r['per_call_ns']['median_ns'] for r in rows]
        delta = [v - r['per_call_ns']['median_ns'] for v, r in zip(med, records[name, b, 0])]
        gap = [v - r['per_call_ns']['median_ns'] for v, r in zip(med, records[name, batches[-1], w])]
        agg = dict(per_call_ns={k: st.median(r['per_call_ns'][k] for r in rows) for k in rows[0]['per_call_ns']},
                   wall_ns_per_call=median_and_range([r['wall_ns_per_call'] for r in rows]),
                   median_ns_per_call_range=median_and_range(med),
                   delta_vs_empty_ns_per_call=median_and_range(delta),
                   gap_vs_largest_batch_ns_per_call=median_and_range(gap))
        result.append(dict(backend=name, batch=b, work=w, samples_per_round=args.calls // b, aggregate=agg, rounds=rows))
        print(f'{name:<8} {b:5} {w:5} {st.median(med):10.2f} {agg["per_call_ns"]["p90_ns"]:9.2f} {st.median(delta):9.2f} {st.median(gap):9.2f} {agg["wall_ns_per_call"]["median"]:10.2f}')
    cpu_model = next((x.split(':', 1)[1].strip() for x in Path('/proc/cpuinfo').read_text().splitlines() if x.startswith('model name')), None)
    builds = {name: json.loads((HERE / 'build' / (name + '.json')).read_text()) for name in modules}
    data = dict(schema_version=1, python=sys.version, platform=platform.platform(), cpu_model=cpu_model,
                affinity=sorted(os.sched_getaffinity(0)), clock=vars(clock), gc_disabled=True,
                config={**vars(args), 'output': str(args.output)}, builds=builds, results=result,
                script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                clock_pairs=pair_records, timeit_reference=[dict(work=w, rounds_ns_per_call=rows, aggregate=median_and_range(rows)) for w, rows in references.items()])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, indent=2) + '\n')
    print('Results:', args.output)


if __name__ == '__main__':
    main()
