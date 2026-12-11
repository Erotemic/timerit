"""Opt-in deferred measurement. Imported only by sampling methods."""
from __future__ import annotations

import os
import _thread
import sys
import time
from time import perf_counter_ns as _clock
from typing import Any, Protocol, cast
from collections.abc import Callable, Generator
from contextlib import contextmanager

from .core import Timer, Timerit, _SetDisplayHook, _SetGCState, _std_from_mean

_NATIVE_NAME = 'timerit._timerit_probe_rust'
_NATIVE_ABI = 2
_NATIVE_LIMITED_API = 0x030A0000
# GC and displayhook are shared per interpreter. Fail rather than block
# if another thread owns an opt-in session; independent same-thread
# nesting remains supported. The legacy API is not covered by this lock.
_SESSION_LOCK = _thread.RLock()
_UNTRIED = object()
_native: Any = _UNTRIED
_native_error: str | None = None


def _supports_native() -> bool:
    # Only the ABI/configuration tested so far. In particular a free-threaded
    # build is not supported even if its GIL happens to be enabled at runtime.
    return (sys.implementation.name == 'cpython'
            and sys.platform == 'linux' and sys.maxsize > 2**32
            and 't' not in getattr(sys, 'abiflags', '')
            and os.uname().machine == 'x86_64'
            and getattr(sys, '_is_gil_enabled', lambda: True)())


def _get_native(backend: str) -> Any:
    """Cache missing/broken status, without storing exceptions or tracebacks."""
    global _native, _native_error
    if backend == 'python':
        return None
    if backend not in ('auto', 'rust'):
        raise ValueError("backend must be 'auto', 'python', or 'rust'")
    if _native is _UNTRIED:
        if not _supports_native():
            _native = None
        else:
            from importlib import import_module
            try:
                module = import_module(_NATIVE_NAME)
                if (getattr(module, 'SAMPLING_ABI', None) != _NATIVE_ABI or
                        getattr(module, 'LIMITED_API', None) != _NATIVE_LIMITED_API or
                        not all(callable(getattr(module, name, None)) for name in
                                ('sample_calls_ns', 'sample_batches_ns',
                                 'finish_samples_ns'))):
                    raise ImportError('incompatible sampling ABI; rebuild the Rust extension')
            except ModuleNotFoundError as exc:
                _native = None
                if exc.name != _NATIVE_NAME:
                    _native_error = str(exc)
            except (ImportError, OSError) as exc:
                _native = None
                _native_error = str(exc)
            else:
                _native = module
    if _native_error is not None:
        raise ImportError('Timerit Rust extension could not load: ' + _native_error)
    if _native is None and backend == 'rust':
        raise ImportError('Timerit Rust extension is not installed or this Python ABI is unsupported')
    return _native


def _python_samples(func: Callable[[], Any], n: int, batch: int,
                    bestof: int) -> tuple[list[float], list[float], float]:
    clock = _clock
    times: list[float] = []
    append = times.append
    total = 0.0
    if batch == 1:
        for _ in range(n):
            start = clock()
            func()
            ns = clock() - start
            seconds = ns * 1e-9
            append(seconds)
            total += seconds
    else:
        inner = range(batch)
        for _ in range(n):
            start = clock()
            for _ in inner:
                func()
            ns = clock() - start
            seconds = ns * 1e-9
            append(seconds)
            total += seconds
    robust = (times.copy() if bestof == 1 else
              [min(times[i:i + bestof]) for i in range(0, n, bestof)])
    return times, robust, total


def _validate_session(ti: Timerit, operation: str, batch: int = 1) -> tuple[int, int]:
    if ti._sampling_active:
        raise RuntimeError('cannot reenter a Timerit sampling session')
    n, bestof = ti.num, ti.bestof
    if type(n) is not int or n <= 0:
        raise ValueError(operation + ' requires a positive fixed integer num')
    if type(bestof) is not int or not 0 < bestof <= sys.maxsize:
        raise ValueError(operation + ' requires a positive integer bestof')
    if type(batch) is not int or batch <= 0:
        raise ValueError('batch must be a positive integer')
    if batch > sys.maxsize or n > sys.maxsize // 8 or n > sys.maxsize // batch:
        raise OverflowError('sample buffer or total call count too large')
    if (type(ti) is not Timerit or not ti._uses_default_statistics()
            or ti._timer_cls is not Timer or any(
                type(t) is not Timer or t._time is not time.perf_counter_ns
                or t._to_seconds != 1e-9 for t in (ti._fg_timer, ti._bg_timer))):
        raise ValueError(operation + ' requires base Timerit and default nanosecond timers/statistics')
    return n, bestof


def _acquire_session(ti: Timerit, operation: str, batch: int = 1) -> tuple[int, int]:
    if not _SESSION_LOCK.acquire(False):
        raise RuntimeError('overlapping Timerit sampling sessions across threads are unsupported')
    try:
        counts = _validate_session(ti, operation, batch)
        ti._sampling_active = True
        return counts
    except BaseException:
        _SESSION_LOCK.release()
        raise


def _release_session(ti: Timerit) -> None:
    try:
        del ti._sampling_active
    finally:
        _SESSION_LOCK.release()


def sample_call(ti: Timerit, func: Callable[..., Any],
                args: tuple[Any, ...], kwargs: dict[str, Any] | None,
                backend: str, batch: int) -> Timerit:
    n, bestof = _acquire_session(ti, 'sample_call', batch)
    try:
        if not callable(func):
            raise TypeError('expected a callable')
        if not isinstance(args, tuple) or (kwargs is not None and not isinstance(kwargs, dict)):
            raise TypeError('args must be a tuple and kwargs a dict or None')
        if args or kwargs:
            from functools import partial
            func = partial(func, *args, **(kwargs or {}))
        native = _get_native(backend)
        with _SetGCState(enable=not ti.disable_gc), _SetDisplayHook():
            if native is None:
                times, robust, total = _python_samples(func, n, batch, bestof)
            else:
                raw = (native.sample_calls_ns(func, n) if batch == 1 else
                       native.sample_batches_ns(func, n, batch))
                times, robust, total = native.finish_samples_ns(raw, bestof)
        _publish_samples(ti, times, robust, total, n)
        return ti
    finally:
        _release_session(ti)


def _publish_samples(ti: Timerit, times: list[float], robust: list[float],
                     total: float, n: int) -> None:
    mean = sum(robust) / len(robust)
    std = _std_from_mean(robust, mean)
    minimum = min(robust)
    # No partial samples are published on callback/clock errors. Store
    # only the ordinary public seconds list; do not cache robust groups.
    ti.times, ti.total_time, ti.n_loops = times, total, n
    measures = ti.measures
    label = ti.label
    measures['mean'][label] = mean
    measures['min'][label] = minimum
    measures['mean-std'][label] = mean - std
    measures['mean+std'][label] = mean + std
    if ti.verbose > 0:
        ti.print(ti.verbose)


class _PythonInlineSampler:
    """Single-use explicit iterator matching the native sampler protocol."""
    __slots__ = ('_count', '_ns', '_state', '_start')

    def __init__(self, count: int) -> None:
        self._count = count
        self._ns: list[int] = []
        self._state = 0  # ready, issued, active, closed/aborted
        self._start = 0

    def __iter__(self) -> _PythonInlineSampler:
        return self

    def __next__(self) -> _PythonInlineSampler:
        if self._state == 3 or len(self._ns) == self._count:
            raise StopIteration
        if self._state != 0:
            raise RuntimeError('previous inline context not completed')
        self._state = 1
        return self

    def __enter__(self) -> _PythonInlineSampler:
        if self._state != 1:
            raise RuntimeError('inline context requires next()')
        self._state = 2
        self._start = _clock()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        end = _clock()
        if self._state != 2:
            raise RuntimeError('inline context is not active')
        if exc_type is not None:
            self._state = 3
        else:
            self._ns.append(end - self._start)
            self._state = 0

    def close(self) -> None:
        self._state = 3


def _finish_python_inline(sampler: _PythonInlineSampler, bestof: int
                          ) -> tuple[list[float], list[float], float]:
    times = [ns * 1e-9 for ns in sampler._ns]
    total = 0.0
    for seconds in times:
        total += seconds
    robust = (times.copy() if bestof == 1 else
              [min(times[i:i + bestof]) for i in range(0, len(times), bestof)])
    return times, robust, total


class _NativeInlineSampler(Protocol):
    """Operations used internally on the extension's inline sampler."""

    def close(self) -> None: ...

    def samples_ns(self) -> bytes: ...


@contextmanager
def sample_inline(ti: Timerit, backend: str) -> Generator[Any, None, None]:
    n, bestof = _acquire_session(ti, 'sample_inline')
    try:
        native = _get_native(backend)
        sampler: _PythonInlineSampler | _NativeInlineSampler
        if native is None:
            sampler = _PythonInlineSampler(n)
        else:
            cls = getattr(native, 'InlineSampler', None)
            if not callable(cls) or not callable(getattr(cls, 'close', None)):
                raise ImportError('incompatible inline sampler; rebuild and install the Rust extension')
            sampler = cast(_NativeInlineSampler, cls(n))
        with _SetGCState(enable=not ti.disable_gc), _SetDisplayHook():
            try:
                yield sampler
            finally:
                # Invalidate retained references before restoring global state.
                sampler.close()
        if isinstance(sampler, _PythonInlineSampler):
            completed = len(sampler._ns)
            if completed != n:
                raise RuntimeError(f'incomplete inline sampling session: {completed}/{n} samples')
            times, robust, total = _finish_python_inline(sampler, bestof)
        else:
            assert native is not None
            raw = sampler.samples_ns()
            completed = len(raw) // 8
            if completed != n:
                raise RuntimeError(f'incomplete inline sampling session: {completed}/{n} samples')
            times, robust, total = native.finish_samples_ns(raw, bestof)
        _publish_samples(ti, times, robust, total, n)
    finally:
        _release_session(ti)
