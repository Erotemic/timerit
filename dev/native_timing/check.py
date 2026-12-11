#!/usr/bin/env python3
"""Dependency-free functional checks for locally built probe modules."""
import argparse
import gc
import math
import random
import struct
import sys
import time
import weakref

from benchmark import (LeanTimer, Timerit, explicit_iter, load_backends, packed_call,
                       finish_packed, finish_once, finish_native, packed_inline_session, explicit_iter_once)


def check_total_time(ti):
    # Match the existing Timerit sequential accumulation contract exactly.
    # Python >= 3.12 sum(float_values) uses compensated summation, so exact
    # equality against sum() is not a valid check of this contract.
    total = 0.0
    for elapsed in ti.times:
        total += elapsed
    assert ti.total_time == total, (ti.total_time, total, ti.times)
    # All recorded durations are nonnegative; sequential summation can
    # accumulate O(n * epsilon) relative rounding error. No absolute floor
    # that could hide an error at nanosecond-scale durations.
    rel_tol = max(1, len(ti.times)) * sys.float_info.epsilon
    assert math.isclose(ti.total_time, math.fsum(ti.times),
                        rel_tol=rel_tol, abs_tol=0.0)


def check_explicit(factory, expected_ns=None):
    ti = Timerit(3, verbose=0)
    for t in explicit_iter(ti, factory()):
        with t:
            pass
    assert ti.n_loops == len(ti.times) == 3
    if expected_ns is not None:
        assert ti.times == [n * 1e-9 for n in expected_ns]
    check_total_time(ti)
    assert ti.measures['min'][None] == min(ti.times)
    ti = Timerit(2, verbose=0)
    original_gc = gc.isenabled()
    original_hook = sys.displayhook
    try:
        for i, t in enumerate(explicit_iter(ti, factory())):
            if i == 0:
                with t:
                    pass
    except RuntimeError:
        pass
    else:
        raise AssertionError('stale sample accepted')
    assert len(ti.times) == 1
    assert gc.isenabled() == original_gc and sys.displayhook is original_hook


def check_scripted():
    # These positive integer nanoseconds reproduce the old assertion's
    # one-ULP mismatch on CPython 3.13, without depending on wall timings.
    expected_ns = (24, 25, 26)

    class ScriptedTimer(LeanTimer):
        __slots__ = ('samples',)

        def __init__(self):
            super().__init__()
            self.samples = iter(expected_ns)

        def __enter__(self):
            self.elapsed_ns = -1
            return self

        def __exit__(self, typ, value, tb):
            self.elapsed_ns = next(self.samples)

    check_explicit(ScriptedTimer, expected_ns)


def check_packed(mod):
    sample = mod.sample_calls_ns
    calls = []
    class Result:
        pass
    def fn():
        obj = Result()
        calls.append(weakref.ref(obj))
        return obj
    assert sample(fn, 0) == b'' and not calls
    raw = sample(fn, 513)
    assert type(raw) is bytes and len(raw) == 513 * 8
    values = memoryview(raw).cast('q')
    assert len(values) == len(calls) == 513 and min(values) >= 0
    assert all(r() is None for r in calls)
    raw = sample(lambda: time.sleep(.002), 2)
    assert min(memoryview(raw).cast('q')) >= 1_000_000
    for func, count, error in [(fn, -1, ValueError), (fn, sys.maxsize, OverflowError),
                               (42, 0, TypeError), (fn, 1.5, TypeError)]:
        before = len(calls)
        try:
            sample(func, count)
        except error:
            pass
        else:
            raise AssertionError('invalid sampling argument accepted')
        assert len(calls) == before
    original = ValueError('callback failed')
    count = 0
    def fails():
        nonlocal count
        count += 1
        if count == 4:
            raise original
    try:
        sample(fails, 10)
    except ValueError as exc:
        assert exc is original
    else:
        raise AssertionError('callback exception suppressed')
    assert count == 4
    # Check a nested invocation with independently owned output buffers.
    nested = []
    def reentrant():
        nested.append(sample(lambda: None, 2))
    assert len(sample(reentrant, 3)) == 24
    assert len(nested) == 3 and all(len(x) == 16 for x in nested)
    ti = Timerit(7, verbose=0)
    before = len(calls)
    assert packed_call(ti, sample, fn) is ti
    assert len(calls) == before + 7
    assert ti.n_loops == len(ti.times) == 7
    check_total_time(ti)
    assert ti.measures['min'][None] == min(ti.times)
    ti = Timerit(7, verbose=0)
    state = gc.isenabled(), sys.displayhook
    count = 0
    try:
        packed_call(ti, sample, fails)
    except ValueError as exc:
        assert exc is original
    else:
        raise AssertionError('callback exception suppressed')
    assert count == 4 and ti.times == [] and ti.n_loops is None
    assert (gc.isenabled(), sys.displayhook) == state
    # Buffer/temporary ownership and callable reference counts.
    before = sys.getrefcount(fn)
    for _ in range(50):
        sample(fn, 10)
    assert sys.getrefcount(fn) == before
    assert all(r() is None for r in calls)


def check_batches(mod):
    sample = mod.sample_batches_ns
    calls = 0
    refs = []

    class Result:
        pass

    def fn():
        nonlocal calls
        calls += 1
        obj = Result()
        refs.append(weakref.ref(obj))
        return obj

    for n, batch in [(0, 1), (0, 513), (3, 1), (7, 3), (2, 256), (2, 513)]:
        before = calls
        raw = sample(fn, n, batch)
        assert type(raw) is bytes and len(raw) == n * 8
        assert calls == before + n * batch
        assert all(x >= 0 for x in memoryview(raw).cast('q'))
        assert all(r() is None for r in refs)
    assert min(memoryview(sample(lambda: time.sleep(.002), 2, 3)).cast('q')) >= 3_000_000
    for func, n, batch, error in [
        (fn, -1, 1, ValueError), (fn, 1, 0, ValueError),
        (fn, 1, -1, ValueError), (fn, sys.maxsize, 1, OverflowError),
        (fn, 2, sys.maxsize, OverflowError), (fn, 1, 1.5, TypeError),
        (42, 0, 1, TypeError), (fn, 0, 0, ValueError),
    ]:
        before = calls
        try:
            sample(func, n, batch)
        except error:
            pass
        else:
            raise AssertionError('invalid batch arguments accepted')
        assert calls == before
    original = ValueError('batch callback failed')
    for failure in (1, 3, 256, 257, 513, 514, 1026):
        count = 0
        def fails():
            nonlocal count
            count += 1
            if count == failure:
                raise original
        try:
            sample(fails, 2, 513)
        except ValueError as exc:
            assert exc is original
        else:
            raise AssertionError('batch callback exception suppressed')
        assert count == failure
    nested = []
    def reentrant():
        nested.append(sample(lambda: None, 2, 3))
    assert len(sample(reentrant, 3, 2)) == 24
    assert len(nested) == 6 and all(len(raw) == 16 for raw in nested)
    before = sys.getrefcount(fn)
    for _ in range(20):
        sample(fn, 2, 4)
    assert sys.getrefcount(fn) == before
    assert all(r() is None for r in refs)


def check_finish(mod=None):
    """Compare exact Python statistics on identical samples, not clocks."""
    rng = random.Random(0)
    examples = [[0], [24, 25, 26], [8, 4, 8, 2, 6, 6, 1],
                [2**63 - 1, 2**53 + 1, 2**53, 0, 17],
                [30] * 101, [rng.randrange(10000) for _ in range(1001)]]
    for values in examples:
        raw = struct.pack(f'={len(values)}q', *values)
        for bestof in (1, 2, 3, 8, 32, len(values), len(values) + 1):
            expected = finish_packed(Timerit(len(values), bestof=bestof, verbose=0), values)
            actual = finish_once(Timerit(len(values), bestof=bestof, verbose=0), values)
            candidates = [actual]
            if mod is not None:
                times, robust, total = mod.finish_samples_ns(raw, bestof)
                assert times == expected.times and robust == expected.robust_times()
                assert total == expected.total_time
                candidates.append(finish_native(Timerit(len(values), bestof=bestof, verbose=0),
                                                raw, mod.finish_samples_ns))
            for actual in candidates:
                assert actual.times == expected.times
                assert actual.n_loops == expected.n_loops
                assert actual.total_time == expected.total_time
                assert actual.measures == expected.measures
                check_total_time(actual)
                # Public list remains mutable; report optimization is not a cache.
                actual.times[0] = -1.0
                assert actual.min() == -1.0
    if mod is not None:
        for raw, bestof, error in [(b'', 1, ValueError), (b'123', 1, ValueError),
                                   (struct.pack('=q', -1), 1, ValueError),
                                   (struct.pack('=2q', 10, -1), 2, ValueError),
                                   (bytes(8), 0, ValueError), (bytes(8), -1, ValueError),
                                   (bytearray(8), 1, TypeError), (bytes(8), 1.5, TypeError),
                                   (bytes(8), sys.maxsize + 1, OverflowError)]:
            try:
                mod.finish_samples_ns(raw, bestof)
            except error:
                pass
            else:
                raise AssertionError('invalid finalizer arguments accepted')
        for finish in ('report_once', 'report_native'):
            ti = Timerit(11, bestof=3, verbose=0)
            calls = []
            packed_call(ti, mod.sample_calls_ns, lambda: calls.append(1),
                        finish=finish, finalizer=mod.finish_samples_ns)
            assert len(calls) == ti.n_loops == len(ti.times) == 11
            check_total_time(ti)
            reference = dict((k, v.copy()) for k, v in ti.measures.items())
            ti._record_measurement()
            assert ti.measures == reference


def expect_error(error, func, *args, **kwargs):
    try:
        func(*args, **kwargs)
    except error:
        pass
    else:
        raise AssertionError(f'expected {error.__name__} from {func}')


def check_inline(mod):
    cls = mod.InlineSampler
    for arg, error in [(-1, ValueError), (sys.maxsize, OverflowError),
                       (sys.maxsize + 1, OverflowError), (1.5, TypeError)]:
        expect_error(error, cls, arg)
    expect_error(TypeError, cls)
    expect_error(TypeError, cls, 1, 2)
    expect_error(TypeError, cls, n=1)
    empty = cls(0)
    assert empty.samples_ns() == b'' and list(empty) == []
    expect_error(RuntimeError, empty.__enter__)
    sampler = cls(3)
    assert iter(sampler) is sampler
    expect_error(RuntimeError, sampler.__enter__)
    expect_error(RuntimeError, sampler.__exit__, None, None, None)
    assert next(sampler) is sampler
    expect_error(RuntimeError, next, sampler)
    with sampler as entered:
        assert entered is sampler
        assert sampler.samples_ns() == b''
        expect_error(RuntimeError, sampler.__enter__)
        expect_error(RuntimeError, next, sampler)
        time.sleep(.002)
    first = sampler.samples_ns()
    assert len(first) == 8 and struct.unpack('=q', first)[0] >= 1_000_000
    expect_error(RuntimeError, sampler.__exit__, None, None, None)
    for timer in sampler:
        with timer:
            pass
    raw = sampler.samples_ns()
    assert len(raw) == 24 and raw[:8] == first
    assert all(x >= 0 for x in memoryview(raw).cast('q'))
    assert list(sampler) == []
    # Snapshots are independent, including partial data after break.
    broken = cls(5)
    for timer in broken:
        with timer:
            pass
        break
    assert len(broken.samples_ns()) == 8
    for timer in broken:
        with timer:
            pass
    assert len(broken.samples_ns()) == 40
    failed = cls(3)
    original = ValueError('inline body failed')
    with next(failed):
        pass
    try:
        with next(failed):
            raise original
    except ValueError as exc:
        assert exc is original
    else:
        raise AssertionError('body exception suppressed')
    assert len(failed.samples_ns()) == 8 and list(failed) == []
    closed = cls(3)
    with next(closed):
        pass
    first = closed.samples_ns()
    closed.close()
    closed.close()
    assert list(closed) == [] and closed.samples_ns() == first
    expect_error(RuntimeError, closed.__enter__)
    issued = cls(2)
    next(issued)
    issued.close()
    expect_error(RuntimeError, issued.__enter__)
    # No nested/reentrant sample on the same iterator, independent iterators fine.
    a, b = cls(1), cls(2)
    with next(a):
        for timer in b:
            with timer:
                pass
    assert len(a.samples_ns()) == 8 and len(b.samples_ns()) == 16
    # Reference accounting for the sampler object and its heap type.
    baseline = sys.getrefcount(cls)
    for _ in range(1000):
        obj = cls(2)
        nrefs = sys.getrefcount(obj)
        for timer in obj:
            with timer:
                pass
        del timer
        assert sys.getrefcount(obj) == nrefs
        del obj
    assert sys.getrefcount(cls) == baseline
    # Integration keeps exact existing statistics on the same captured samples.
    for bestof in (1, 3, 32):
        ti = Timerit(11, bestof=bestof, verbose=0)
        state = gc.isenabled(), sys.displayhook
        with packed_inline_session(ti, cls, mod.finish_samples_ns) as sampler:
            for timer in sampler:
                with timer:
                    pass
        reference = finish_packed(Timerit(11, bestof=bestof, verbose=0),
                                  memoryview(sampler.samples_ns()).cast('q'))
        assert ti.times == reference.times and ti.measures == reference.measures
        assert ti.total_time == reference.total_time and ti.n_loops == 11
        assert (gc.isenabled(), sys.displayhook) == state
    ti = Timerit(5, verbose=0)
    state = gc.isenabled(), sys.displayhook
    try:
        with packed_inline_session(ti, cls, mod.finish_samples_ns) as sampler:
            for timer in sampler:
                with timer:
                    raise original
    except ValueError as exc:
        assert exc is original
    else:
        raise AssertionError('body exception suppressed')
    assert ti.times == [] and ti.n_loops is None
    assert (gc.isenabled(), sys.displayhook) == state
    try:
        with packed_inline_session(ti, cls, mod.finish_samples_ns) as sampler:
            for timer in sampler:
                with timer:
                    pass
                break
    except RuntimeError:
        pass
    else:
        raise AssertionError('partial session published')
    assert ti.times == [] and ti.n_loops is None
    assert (gc.isenabled(), sys.displayhook) == state


def check(mod):
    t = mod.ProbeTimer()
    assert t.elapsed_ns == -1
    assert mod.clock_pair_ns() >= 0
    try:
        t.__exit__(None, None, None)
    except RuntimeError:
        pass
    else:
        raise AssertionError('unstarted timer accepted')
    with t as entered:
        assert entered is t
        assert t.elapsed_ns == -1
        time.sleep(.002)
    assert t.elapsed_ns >= 1_000_000
    original = ValueError('test')
    try:
        with t:
            raise original
    except ValueError as exc:
        assert exc is original
    else:
        raise AssertionError('exception suppressed')
    assert t.elapsed_ns >= 0
    t.clear()
    assert t.elapsed_ns == -1
    for n in (0, 2, 4):
        try:
            t.__exit__(*([None] * n))
        except TypeError:
            pass
        else:
            raise AssertionError('invalid arity accepted')
    try:
        mod.ProbeTimer(1)
    except TypeError:
        pass
    else:
        raise AssertionError('invalid constructor accepted')
    calls = []
    class Result:
        pass
    def fn():
        obj = Result()
        calls.append(weakref.ref(obj))
        return obj
    assert mod.measure_call_ns(fn) >= 0
    assert len(calls) == 1 and calls[0]() is None
    def fails():
        raise original
    try:
        mod.measure_call_ns(fails)
    except ValueError as exc:
        assert exc is original
    else:
        raise AssertionError('callback exception suppressed')
    try:
        mod.measure_call_ns(42)
    except TypeError:
        pass
    else:
        raise AssertionError('noncallable accepted')
    before = sys.getrefcount(t)
    for _ in range(10000):
        with t:
            pass
        mod.measure_call_ns(lambda: None)
    assert sys.getrefcount(t) == before
    gc.collect()
    check_explicit(mod.ProbeTimer)
    check_packed(mod)
    check_batches(mod)
    check_finish(mod)
    check_inline(mod)
    print(mod.__name__, 'PASS')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--backends', nargs='+', choices=['c', 'cfast', 'rust'], default=['c', 'cfast', 'rust'])
    args = p.parse_args()
    check_scripted()
    check_explicit(LeanTimer)
    check_finish()
    ti = Timerit(7, verbose=0)
    for timer in explicit_iter_once(ti, LeanTimer()):
        with timer:
            pass
    assert ti.n_loops == len(ti.times) == 7
    check_total_time(ti)
    print("Python timing and scripted accumulation PASS")
    for mod in load_backends(args.backends).values():
        check(mod)
