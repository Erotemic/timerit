"""Regression tests for shared statistics and low-risk Python fast paths."""
import gc
import math
import random
import sys

import pytest

from timerit import Timer, Timerit


@pytest.mark.parametrize('bestof', [1, 2, 3, 32, 100])
@pytest.mark.parametrize('n', [1, 7, 64])
def test_shared_statistics(bestof, n):
    rng = random.Random(n)
    times = [rng.randrange(10, 10**6) * 1e-9 for _ in range(n)]
    ti = Timerit(n, bestof=bestof, label='sample', verbose=0)
    ti.times = times
    # Compute the historical definitions independently, including partial groups.
    robust = [min(times[i:i + bestof]) for i in range(0, n, bestof)]
    mean = sum(robust) / len(robust)
    std = math.sqrt(sum((t - mean) ** 2 for t in robust) / len(robust))
    assert ti.robust_times() == robust
    assert ti.robust_times() is not ti.times
    assert ti.mean() == mean
    assert ti.std() == std
    assert ti._record_measurement() == {
        'mean': {'sample': mean}, 'min': {'sample': min(times)},
        'mean-std': {'sample': mean - std},
        'mean+std': {'sample': mean + std},
    }
    # No persistent statistics cache: public list and group size are mutable.
    times[:] = [4.0, 6.0, 8.0]
    ti.bestof = 1
    ti._record_measurement()
    assert ti.measures['mean']['sample'] == 6.0
    assert ti.measures['min']['sample'] == 4.0
    ti.bestof = 2
    ti._record_measurement()
    assert ti.measures['mean']['sample'] == 6.0
    assert ti.std() == 2.0


def test_statistics_dispatch(monkeypatch):
    calls = []

    class Custom(Timerit):
        def mean(self):
            calls.append('mean')
            return 5.0

        def min(self):
            calls.append('min')
            return 3.0

        def std(self):
            calls.append('std')
            return 2.0

    ti = Custom(verbose=0)
    ti.times = [1.0]
    ti._record_measurement()
    assert calls == ['mean', 'min', 'mean', 'std', 'mean', 'std']
    assert ti.measures['mean-std'][None] == 3.0
    assert ti.measures['mean+std'][None] == 7.0
    calls.clear()
    ti.report()
    assert calls == ['mean', 'min', 'std']

    ti = Timerit(verbose=0)
    ti.times = [1.0, 2.0]
    monkeypatch.setattr(ti, 'mean', lambda: 10.0)
    assert ti._record_measurement()['mean'][None] == 10.0
    monkeypatch.undo()
    ti = Timerit(verbose=0)
    ti.times = [1.0, 2.0]
    monkeypatch.setattr(Timerit, 'mean', lambda self: 20.0)
    assert ti._record_measurement()['mean'][None] == 20.0


def test_robust_times_override():
    class Custom(Timerit):
        def robust_times(self):
            return [2.0, 4.0]
    ti = Custom(verbose=0)
    ti.times = [1.0, 7.0]
    assert ti._record_measurement()['mean'][None] == 3.0
    assert ti.measures['min'][None] == 1.0


def test_custom_elapsed_access_pattern():
    reads = []

    class CustomTimer(Timer):
        @property
        def elapsed(self):
            reads.append(self)
            return super().elapsed

    ti = Timerit(2, timer_cls=CustomTimer, verbose=0)
    for timer in ti:
        with timer:
            pass
    # Each foreground toc reads once, followed by the two iterator reads.
    assert sum(t is ti._fg_timer for t in reads) == 6
    assert sum(t is ti._bg_timer for t in reads) == 2


def test_call_state_and_arguments():
    ti = Timerit(3, verbose=0)
    observations = []

    def observe(*args, **kwargs):
        observations.append((ti.n_loops, len(ti.times), args, kwargs))

    assert ti.call(observe) is ti
    assert observations == [(i, i, (), {}) for i in range(3)]
    ti.reset()
    observations.clear()
    ti.call(observe, 3, flag=True)
    assert observations == [(i, i, (3,), {'flag': True}) for i in range(3)]


def test_call_exception_restores_state():
    ti = Timerit(5, verbose=0)
    orig_gc = gc.isenabled()
    orig_hook = sys.displayhook
    count = 0

    def func():
        nonlocal count
        count += 1
        if count == 3:
            raise ValueError('callback')

    with pytest.raises(ValueError, match='callback'):
        ti.call(func)
    assert ti.n_loops == len(ti.times) == 2
    assert ti.total_time == sum(ti.times)
    assert not ti.measures
    assert gc.isenabled() == orig_gc
    assert sys.displayhook is orig_hook


def test_explicit_and_implicit_mixed_with_builtin_timer():
    # Replace the private clock only for deterministic coverage of the existing
    # base-class iterator path; keep the public Timer type and elapsed property.
    ticks = iter([0, 1, 3, 5, 6, 11, 12, 14, 16, 18])
    ti = Timerit(3, bestof=1, verbose=0)
    ti._fg_timer._time = ti._bg_timer._time = lambda: next(ticks)
    ti._fg_timer._to_seconds = ti._bg_timer._to_seconds = 1
    for i, timer in enumerate(ti):
        if i != 1:
            with timer:
                pass
        assert ti.n_loops == i
        assert len(ti.times) == i
    assert ti.times == [2, 5, 2]
    assert ti.total_time == 9


def test_empty_statistics_failure_unchanged():
    ti = Timerit(0, verbose=0)
    with pytest.raises(ZeroDivisionError):
        ti.call(lambda: None)


def test_adaptive_duration_and_live_state():
    ticks = iter(range(100))
    ti = Timerit(None, min_duration=2.0, verbose=0)
    ti._fg_timer._time = ti._bg_timer._time = lambda: next(ticks)
    ti._fg_timer._to_seconds = ti._bg_timer._to_seconds = 1
    for i, timer in enumerate(ti):
        assert ti.n_loops == i
        assert ti.total_time == i
        with timer:
            pass
    assert ti.times == [1, 1, 1]
    assert ti.total_time == 3
    assert ti.n_loops == 3
