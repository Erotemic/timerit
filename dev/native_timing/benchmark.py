#!/usr/bin/env python3
"""Compare clock boundaries, context managers and callable measurement paths."""
import argparse
from contextlib import contextmanager
import gc
import importlib
import json
import math
import os
from pathlib import Path
import platform
import random
import statistics
import sys
import time
import timeit

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE / 'build'), str(HERE.parents[1])]
from timerit import Timer, Timerit
from timerit.core import _SetGCState, _SetDisplayHook

now = time.perf_counter_ns


class LeanTimer:
    """A Python-only timing-boundary prototype, not the full Timer API."""
    __slots__ = ('start_ns', 'elapsed_ns')

    def __init__(self):
        self.start_ns = self.elapsed_ns = -1

    def clear(self):
        self.start_ns = self.elapsed_ns = -1

    def __enter__(self):
        self.start_ns = now()
        self.elapsed_ns = -1
        return self

    def __exit__(self, typ, value, tb):
        end = now()
        self.elapsed_ns = end - self.start_ns


def explicit_iter(ti, timer):
    """Fixed-count foreground-only prototype with original stats and GC policy.

    A deliberately separate experiment, not a complete replacement for __iter__.
    Only a successfully exited context produces a valid sample.
    """
    assert ti.num is not None and ti.num > 0 and not ti.times
    ti.n_loops = 0
    ti.total_time = 0.0
    with _SetGCState(enable=not ti.disable_gc), _SetDisplayHook():
        for _ in range(ti.num):
            timer.clear()
            yield timer
            elapsed = timer.elapsed_ns
            if elapsed < 0:
                raise RuntimeError('explicit mode requires a timed context each iteration')
            seconds = elapsed * 1e-9
            ti.times.append(seconds)
            ti.total_time += seconds
            ti.n_loops += 1
    ti._record_measurement()


def explicit_iter_once(ti, timer):
    """Python explicit-mode baseline with deferred bookkeeping and shared stats."""
    values = []
    with _SetGCState(enable=not ti.disable_gc), _SetDisplayHook():
        for _ in range(ti.num):
            timer.clear()
            yield timer
            elapsed = timer.elapsed_ns
            if elapsed < 0:
                raise RuntimeError('explicit mode requires a timed context each iteration')
            values.append(elapsed)
    finish_once(ti, values)


@contextmanager
def packed_inline_session(ti, factory, finalizer):
    """Strict, quiet, fixed-count experiment; commit only on complete success.

    This is intentionally not the legacy mixed-mode iterator API. Partial
    samples are available on the sampler, not published into Timerit. The
    outer with guarantees prompt restoration of GC/displayhook on break/error.
    """
    if (type(ti) is not Timerit or ti._timer_cls is not ti._default_timer_cls
            or ti.verbose != 0 or ti.times or ti.n_loops is not None
            or type(ti.num) is not int or ti.num <= 0):
        raise ValueError('inline experiment needs a fresh, quiet, fixed-count default Timerit')
    if type(ti.bestof) is not int or not 0 < ti.bestof <= sys.maxsize:
        raise ValueError('inline experiment needs a positive integer bestof')
    sampler = factory(ti.num)
    with _SetGCState(enable=not ti.disable_gc), _SetDisplayHook():
        yield sampler
    raw = sampler.samples_ns()
    if len(raw) != ti.num * 8:
        raise RuntimeError('inline experiment requires all samples to complete')
    finish_native(ti, raw, finalizer)


def load_backends(names):
    modules = {name: importlib.import_module('_timerit_probe_' + name) for name in names}
    for name, module in modules.items():
        expected = HERE / 'build' / ('_timerit_probe_' + name + '.abi3.so')
        if (Path(module.__file__).resolve() != expected.resolve() or
                getattr(module, 'LIMITED_API', None) != 0x030A0000):
            raise RuntimeError(f'{name}: expected cp310-abi3 build at {expected}')
    return modules


def describe(samples):
    values = sorted(samples)
    def q(p):
        return values[round(p * (len(values) - 1))]
    return {'min_ns': values[0], 'p10_ns': q(.1), 'median_ns': statistics.median(values),
            'p90_ns': q(.9), 'p99_ns': q(.99), 'max_ns': values[-1],
            'mean_ns': statistics.fmean(values)}


def compile_inline(work, kind, timer_factory=None, attr='elapsed_ns', bestof=3):
    """Generate identical inline bodies without extra callable dispatch."""
    body = ['x += 1'] * work or ['pass']
    lines = ['def run(n):', '    x = 0', '    samples = []']
    if timer_factory is not None:
        lines += ['    timer = factory()']
    if kind in {'timerit_context', 'timerit_auto', 'timerit_explicit', 'timerit_explicit_once'}:
        lines += [f'    ti = Timerit(n, bestof={bestof}, verbose=0)']
    lines += ['    begin = now()']
    if kind == 'timerit_explicit':
        lines += ['    for timer in explicit_iter(ti, timer):']
    elif kind == 'timerit_explicit_once':
        lines += ['    for timer in explicit_iter_once(ti, timer):']
    elif kind.startswith('timerit_'):
        lines += ['    for timer in ti:']
    else:
        lines += ['    for _ in range(n):']
    if kind == 'raw':
        lines += ['        start = now()']
        lines += ['        ' + stmt for stmt in body]
        lines += ['        end = now()', '        samples.append(end - start)']
    elif kind == 'timerit_auto':
        lines += ['        ' + stmt for stmt in body]
    else:
        lines += ['        with timer:']
        lines += ['            ' + stmt for stmt in body]
        if kind == 'context':
            lines += ['        samples.append(timer.' + attr + ')']
    lines += ['    end = now()']
    if kind.startswith('timerit_'):
        lines += ['    samples = [round(t * 1e9) for t in ti.times]']
    lines += ['    assert x == n * ' + str(work), '    return samples, (end - begin) / n']
    scope = {'now': now, 'Timerit': Timerit, 'factory': timer_factory, 'explicit_iter': explicit_iter,
             'explicit_iter_once': explicit_iter_once}
    exec('\n'.join(lines), scope)
    return scope['run']


def compile_packed_inline(work, factory, finalizer, *, report=False, bestof=3):
    """Use identical inline Python bodies; no callable or Python per-sample adapter."""
    body = ['x += 1'] * work or ['pass']
    lines = ['def run(n):', '    x = 0']
    if report:
        lines += [f'    ti = Timerit(n, bestof={bestof}, verbose=0)',
                  '    begin = now()',
                  '    with packed_inline_session(ti, factory, finalizer) as sampler:',
                  '        for timer in sampler:', '            with timer:']
        lines += ['                ' + stmt for stmt in body]
        lines += ['    end = now()', '    samples = [round(t * 1e9) for t in ti.times]']
    else:
        lines += ['    begin = now()', '    sampler = factory(n)',
                  '    for timer in sampler:', '        with timer:']
        lines += ['            ' + stmt for stmt in body]
        lines += ['    raw = sampler.samples_ns()', '    end = now()',
                  "    samples = memoryview(raw).cast('q')"]
    lines += ['    assert x == n * ' + str(work), '    return samples, (end - begin) / n']
    scope = dict(now=now, Timerit=Timerit, packed_inline_session=packed_inline_session,
                 factory=factory, finalizer=finalizer)
    exec('\n'.join(lines), scope)
    return scope['run']


def make_callable(work):
    scope = {}
    exec('def fn():\n    x = 0\n' + '    x += 1\n' * work + '    return None\n', scope)
    return scope['fn']


def python_pair():
    start = now()
    end = now()
    return end - start


def make_pair(pair):
    def run(n):
        samples = []
        start = now()
        for _ in range(n):
            samples.append(pair())
        end = now()
        return samples, (end - start) / n
    return run


def make_call(fn, kind, native=None, bestof=3):
    def run(n):
        samples = []
        if kind == 'timerit_call':
            ti = Timerit(n, bestof=bestof, verbose=0)
        begin = now()
        if kind == 'raw':
            for _ in range(n):
                start = now()
                fn()
                end = now()
                samples.append(end - start)
        elif kind == 'timerit_call':
            ti.call(fn)
        else:
            for _ in range(n):
                samples.append(native(fn))
        end = now()
        if kind == 'timerit_call':
            samples = [round(t * 1e9) for t in ti.times]
        return samples, (end - begin) / n
    return run


def finish_packed(ti, values):
    """Compatibility cost experiment: retain public seconds list and stats.

    Accumulate sequentially, just like existing Timerit. Not an API proposal
    for arbitrary Timerit subclasses or for partial results on errors.
    """
    times = [ns * 1e-9 for ns in values]
    total = 0.0
    for t in times:
        total += t
    ti.times = times
    ti.total_time = total
    ti.n_loops = len(times)
    ti._record_measurement()
    return ti


def record_once(ti, robust=None):
    """Same population statistics as Timerit; no persistent cache."""
    if robust is None:
        robust = ti.robust_times()
    mean = sum(robust) / len(robust)
    std = math.sqrt(sum((x - mean) ** 2 for x in robust) / len(robust))
    measures = ti.measures
    measures['mean'][ti.label] = mean
    measures['min'][ti.label] = min(robust)
    measures['mean-std'][ti.label] = mean - std
    measures['mean+std'][ti.label] = mean + std
    return ti


def finish_once(ti, values):
    times = [ns * 1e-9 for ns in values]
    total = 0.0
    for seconds in times:
        total += seconds
    ti.times = times
    ti.total_time = total
    ti.n_loops = len(times)
    return record_once(ti)


def finish_native(ti, raw, finalizer):
    ti.times, robust, ti.total_time = finalizer(raw, ti.bestof)
    ti.n_loops = len(ti.times)
    return record_once(ti, robust)


def packed_call(ti, sampler, fn, *, finish="report", finalizer=None):
    """Fixed-count, fresh, quiet, default-clock Timerit experiment only."""
    if (type(ti) is not Timerit or ti._timer_cls is not ti._default_timer_cls
            or ti.verbose != 0 or ti.times or ti.n_loops is not None
            or type(ti.num) is not int or ti.num <= 0):
        raise ValueError('packed experiment needs a fresh, quiet, fixed-count default Timerit')
    if type(ti.bestof) is not int or not 0 < ti.bestof <= sys.maxsize:
        raise ValueError('packed experiment needs a positive integer bestof')
    if finish not in ('report', 'report_once', 'report_native'):
        raise ValueError('unknown finish mode')
    if finish == 'report_native' and not callable(finalizer):
        raise ValueError('native report requires a finalizer')
    with _SetGCState(enable=not ti.disable_gc), _SetDisplayHook():
        raw = sampler(fn, ti.num)
    if finish == 'report_once':
        return finish_once(ti, memoryview(raw).cast('q'))
    if finish == 'report_native':
        return finish_native(ti, raw, finalizer)
    return finish_packed(ti, memoryview(raw).cast('q'))


def make_packed_call(fn, sampler, kind, finalizer=None, bestof=3):
    def run(n):
        if kind.startswith('report'):
            ti = Timerit(n, bestof=bestof, verbose=0)
        begin = now()
        if kind.startswith('report'):
            packed_call(ti, sampler, fn, finish=kind, finalizer=finalizer)
            end = now()
            samples = [round(t * 1e9) for t in ti.times]
        else:
            raw = sampler(fn, n)
            if kind == 'list':
                samples = list(memoryview(raw).cast('q'))
                end = now()
            else:
                end = now()
                samples = memoryview(raw).cast('q')
        return samples, (end - begin) / n
    return run


def make_python_report_call(fn, *, once=False, bestof=3):
    def run(n):
        ti = Timerit(n, bestof=bestof, verbose=0)
        begin = now()
        samples = []
        with _SetGCState(enable=not ti.disable_gc), _SetDisplayHook():
            for _ in range(n):
                start = now()
                fn()
                end = now()
                samples.append(end - start)
        (finish_once if once else finish_packed)(ti, samples)
        end = now()
        return samples, (end - begin) / n
    return run


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--backends', nargs='*', choices=['c', 'cfast', 'rust'], default=['c', 'cfast', 'rust'])
    p.add_argument('--samples', type=int, default=10000)
    p.add_argument('--rounds', type=int, default=7)
    p.add_argument('--work', type=int, nargs='+', default=[0, 1, 8, 64])
    p.add_argument('--bestof', type=int, default=3, help='Best-of group size for all report paths')
    p.add_argument('--seed', type=int, default=0)
    p.add_argument('--output', type=Path, default=HERE / 'results.json')
    p.add_argument('--raw', action='store_true', help='Retain all individual samples in JSON')
    args = p.parse_args()
    if args.bestof <= 0 or args.samples <= 0 or args.rounds <= 0 or min(args.work) < 0 or len(set(args.work)) != len(args.work):
        p.error('positive samples/rounds and distinct nonnegative workloads required')
    modules = load_backends(args.backends)
    clock = time.get_clock_info('perf_counter')
    if clock.implementation != 'clock_gettime(CLOCK_MONOTONIC)' and modules:
        p.error('Python and native clock sources do not match on this host')
    cases = {('pair', 0, 'python'): make_pair(python_pair)}
    for name, mod in modules.items():
        cases['pair', 0, name] = make_pair(mod.clock_pair_ns)
    refs = {}
    for work in args.work:
        cases['inline', work, 'python_raw'] = compile_inline(work, 'raw')
        cases['inline', work, 'python_timer'] = compile_inline(work, 'context', Timer, '_raw_elapsed')
        cases['inline', work, 'python_lean'] = compile_inline(work, 'context', LeanTimer)
        cases['inline', work, 'timerit_context'] = compile_inline(work, 'timerit_context', bestof=args.bestof)
        cases['inline', work, 'timerit_auto'] = compile_inline(work, 'timerit_auto', bestof=args.bestof)
        cases['inline', work, 'explicit_python'] = compile_inline(work, 'timerit_explicit', LeanTimer, bestof=args.bestof)
        cases['inline', work, 'explicit_once_python'] = compile_inline(work, 'timerit_explicit_once', LeanTimer, bestof=args.bestof)
        fn = make_callable(work)
        cases['call', work, 'python_raw'] = make_call(fn, 'raw')
        cases['call', work, 'timerit_call'] = make_call(fn, 'timerit_call', bestof=args.bestof)
        cases['call', work, 'python_report'] = make_python_report_call(fn, bestof=args.bestof)
        cases['call', work, 'python_report_once'] = make_python_report_call(fn, once=True, bestof=args.bestof)
        for name, mod in modules.items():
            cases['inline', work, name] = compile_inline(work, 'context', mod.ProbeTimer)
            cases['inline', work, 'explicit_' + name] = compile_inline(work, 'timerit_explicit', mod.ProbeTimer, bestof=args.bestof)
            for report in (False, True):
                kind = 'inline_report' if report else 'inline_buffer'
                cases['inline', work, f'{kind}_{name}'] = compile_packed_inline(
                    work, mod.InlineSampler, mod.finish_samples_ns, report=report, bestof=args.bestof)
            cases['call', work, name] = make_call(fn, 'native', mod.measure_call_ns)
            for kind in ('buffer', 'list', 'report', 'report_once', 'report_native'):
                cases['call', work, f'{kind}_{name}'] = make_packed_call(
                    fn, mod.sample_calls_ns, kind, mod.finish_samples_ns, args.bestof)
        refs['inline', work] = timeit.Timer('\n'.join(['x += 1'] * work or ['pass']), setup='x = 0', timer=now)
        refs['call', work] = timeit.Timer('fn()', globals={'fn': fn}, timer=now)
    rng = random.Random(args.seed)
    records = {key: [] for key in cases}
    reference_records = {key: [] for key in refs}
    previous_gc = gc.isenabled()
    gc.disable()
    try:
        # Warm up each code path and adaptive interpreter before randomizing rounds.
        warmup = min(2000, args.samples)
        for run in cases.values():
            run(warmup)
        for ref in refs.values():
            ref.timeit(warmup)
        for _ in range(args.rounds):
            keys = list(cases)
            ref_keys = list(refs)
            tasks = [('sample', k) for k in keys] + [('reference', k) for k in ref_keys]
            rng.shuffle(tasks)
            for kind, key in tasks:
                if kind == 'reference':
                    reference_records[key].append(refs[key].timeit(args.samples) / args.samples)
                    continue
                samples, wall_per_sample = cases[key](args.samples)
                assert len(samples) == args.samples and min(samples) >= 0, key
                record = {**describe(samples), 'wall_ns_per_sample': wall_per_sample}
                if args.raw:
                    record['samples_ns'] = list(samples)
                records[key].append(record)
    finally:
        if previous_gc:
            gc.enable()
    results = []
    print(f'{"family":<8} {"work":>4} {"backend":<18} {"best ns":>10} {"median ns":>10} {"p90 ns":>10} {"wall ns":>10}')
    for (family, work, name), rounds in records.items():
        aggregate = {key: statistics.median([r[key] for r in rounds]) for key in rounds[0] if key != 'samples_ns'}
        aggregate['overall_min_ns'] = min(r['min_ns'] for r in rounds)
        results.append({'family': family, 'work': work, 'backend': name, 'aggregate': aggregate, 'rounds': rounds})
        print(f'{family:<8} {work:4} {name:<18} {aggregate["min_ns"]:10.1f} {aggregate["median_ns"]:10.1f} {aggregate["p90_ns"]:10.1f} {aggregate["wall_ns_per_sample"]:10.1f}')
    builds = {name: json.loads((HERE / 'build' / (name + '.json')).read_text()) for name in modules}
    cpu_model = None
    try:
        cpu_model = next(line.split(':', 1)[1].strip() for line in Path('/proc/cpuinfo').read_text().splitlines() if line.startswith('model name'))
    except (OSError, StopIteration):
        pass
    data = {'python': sys.version, 'platform': platform.platform(), 'machine': platform.machine(), 'cpu_model': cpu_model,
            'affinity': sorted(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else None,
            'clock': vars(clock), 'config': {**vars(args), 'output': str(args.output)}, 'builds': builds,
            'results': results, 'timeit_batch_reference': [
                {'family': k[0], 'work': k[1], 'rounds_ns_per_iteration': v, 'median_ns_per_iteration': statistics.median(v)}
                for k, v in reference_records.items()]}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, indent=2) + '\n')
    print('Results:', args.output)


if __name__ == '__main__':
    main()
