"""The opt-in sampling contract, independent of native installation."""
import gc
import importlib
import math
import os
import struct
import subprocess
import sys
from types import SimpleNamespace

import pytest
from timerit import Timer, Timerit
from timerit import _sampling as sampling


@pytest.fixture
def fresh_loader(monkeypatch):
    monkeypatch.setattr(sampling, '_native', sampling._UNTRIED)
    monkeypatch.setattr(sampling, '_native_error', None)
    monkeypatch.setattr(sampling, '_supports_native', lambda: True)


def test_legacy_import_is_lazy():
    subprocess.run([sys.executable, '-c', '''
import sys
from timerit import Timerit
assert 'timerit._sampling' not in sys.modules
Timerit(3).call(lambda: None)
assert 'timerit._sampling' not in sys.modules
assert 'timerit._timerit_probe_rust' not in sys.modules
'''], check=True)


def test_missing_and_broken_backend(monkeypatch, fresh_loader):
    calls = []

    def missing(name):
        calls.append(name)
        raise ModuleNotFoundError(name=name)

    monkeypatch.setattr(importlib, 'import_module', missing)
    ti = Timerit(2)
    ti.sample_call(lambda: None, backend='python')
    assert not calls
    ti.sample_call(lambda: None)
    ti.sample_call(lambda: None)
    with pytest.raises(ImportError, match='not installed'):
        ti.sample_call(lambda: None, backend='rust')
    assert calls == [sampling._NATIVE_NAME]
    monkeypatch.setattr(sampling, '_native', sampling._UNTRIED)

    def broken(name):
        calls.append(name)
        raise ImportError('undefined symbol')

    monkeypatch.setattr(importlib, 'import_module', broken)
    for backend in ('auto', 'rust'):
        with pytest.raises(ImportError, match='undefined symbol'):
            ti.sample_call(lambda: None, backend=backend)
    assert len(calls) == 2
    ti.sample_call(lambda: None, backend='python')


def test_wrong_abi_and_nested_missing_import(monkeypatch, fresh_loader):
    monkeypatch.setattr(importlib, 'import_module', lambda name: SimpleNamespace(SAMPLING_ABI=0))
    with pytest.raises(ImportError, match='incompatible sampling ABI'):
        sampling._get_native('auto')
    monkeypatch.setattr(sampling, '_native', sampling._UNTRIED)
    monkeypatch.setattr(sampling, '_native_error', None)

    def missing_dependency(name):
        raise ModuleNotFoundError('dependency missing', name='dependency')

    monkeypatch.setattr(importlib, 'import_module', missing_dependency)
    with pytest.raises(ImportError, match='dependency missing'):
        sampling._get_native('auto')


def test_reject_full_api_backend(monkeypatch, fresh_loader):
    # Matching protocol alone is not enough to establish the build contract.
    old = SimpleNamespace(SAMPLING_ABI=sampling._NATIVE_ABI,
                          sample_calls_ns=lambda *a: None,
                          sample_batches_ns=lambda *a: None,
                          finish_samples_ns=lambda *a: None)
    monkeypatch.setattr(importlib, 'import_module', lambda name: old)
    with pytest.raises(ImportError, match='incompatible sampling ABI'):
        sampling._get_native('rust')


def test_unsupported_backend_does_not_import(monkeypatch, fresh_loader):
    monkeypatch.setattr(sampling, '_supports_native', lambda: False)

    def unexpected(name):
        raise AssertionError('must not import')

    monkeypatch.setattr(importlib, 'import_module', unexpected)
    assert sampling._get_native('auto') is None
    with pytest.raises(ImportError, match='unsupported'):
        sampling._get_native('rust')


@pytest.mark.parametrize('bestof', [1, 2, 3, 32])
@pytest.mark.parametrize('batch', [1, 4])
def test_deterministic_python(monkeypatch, bestof, batch):
    ns = [24, 25, 26, 21, 22, 23, 0]
    ticks = iter(value for i, n in enumerate(ns) for value in (1000*i, 1000*i + n))
    monkeypatch.setattr(sampling, '_clock', lambda: next(ticks))
    ti = Timerit(len(ns), label='test', bestof=bestof, verbose=0)
    calls = []
    assert ti.sample_call(lambda a, *, batch: calls.append((a, batch)), args=(42,),
                          kwargs={'batch': 'forwarded'}, backend='python', batch=batch) is ti
    assert calls == [(42, 'forwarded')] * (len(ns)*batch)
    times = [x * 1e-9 for x in ns]
    assert ti.times == times
    total = 0.0
    for value in times:
        total += value
    assert ti.total_time == total
    assert ti.n_loops == len(ns)
    expected = Timerit(len(ns), label='test', bestof=bestof, verbose=0)
    expected.times = times
    expected.total_time = total
    expected.n_loops = len(ns)
    assert ti.measures == expected._record_measurement()
    assert ti.report(3) == expected.report(3)


@pytest.fixture(params=['python', 'rust'])
def backend(request, monkeypatch):
    if request.param == 'python':
        return 'python'
    # Local C reference uses the identical C registration and data contract.
    # Production Rust tests use the installed extension and real loader.
    name = os.environ.get('TIMERIT_TEST_REFERENCE_MODULE')
    if name:
        reference = importlib.import_module(name)
        assert reference.SAMPLING_ABI == sampling._NATIVE_ABI
        assert reference.LIMITED_API == sampling._NATIVE_LIMITED_API
        monkeypatch.setattr(sampling, '_native', reference)
        monkeypatch.setattr(sampling, '_native_error', None)
    else:
        try:
            sampling._get_native('rust')
        except ImportError as exc:
            if os.environ.get('TIMERIT_REQUIRE_RUST'):
                raise
            pytest.skip(str(exc))
    return 'rust'


def test_session_state_and_exception(backend):
    ti = Timerit(7, bestof=3, label='a', verbose=0)
    assert ti.sample_call(lambda: None, backend=backend) is ti
    old_times = ti.times
    old_total = ti.total_time
    old_measures = {k: v.copy() for k, v in ti.measures.items()}
    ti.num = 10
    calls = 0
    gc_state = gc.isenabled()
    displayhook = sys.displayhook
    exc = ValueError('callback failed')

    def callback():
        nonlocal calls
        calls += 1
        assert ti.times is old_times
        assert ti.n_loops == 7
        assert ti.total_time == old_total
        assert not gc.isenabled()
        assert sys.displayhook is not displayhook
        if calls == 6:
            raise exc

    with pytest.raises(ValueError) as info:
        ti.sample_call(callback, backend=backend, batch=4)
    assert info.value is exc
    assert calls == 6
    assert ti.times is old_times
    assert ti.total_time == old_total
    assert ti.n_loops == 7
    assert ti.measures == old_measures
    assert gc.isenabled() == gc_state
    assert sys.displayhook is displayhook
    ti.label = 'b'
    ti.sample_call(lambda: None, backend=backend)
    assert ti.n_loops == len(ti.times) == 10
    assert all(set(v) == {'a', 'b'} for v in ti.measures.values())
    assert math.isclose(ti.total_time, sum(ti.times), rel_tol=1e-12)
    ti.reset().call(lambda: None)
    assert len(ti.times) == 10


@pytest.mark.parametrize('batch', [1, 4, 257])
def test_exact_call_counts_and_nested_independent(backend, batch):
    ti = Timerit(5, bestof=3)
    calls = []

    def callback(value, *, flag):
        calls.append((value, flag))
        if len(calls) == 1:
            other = Timerit(2, disable_gc=False).sample_call(lambda: None, backend=backend)
            assert other.n_loops == 2
            with pytest.raises(RuntimeError, match='reenter'):
                ti.sample_call(lambda: None, backend=backend)

    ti.sample_call(callback, args=(5,), kwargs={'flag': True}, backend=backend, batch=batch)
    assert calls == [(5, True)] * (5 * batch)
    assert ti.n_loops == len(ti.times) == 5
    assert ti.measures['mean'][None] == ti.mean()
    assert ti.measures['min'][None] == ti.min()
    assert ti.measures['mean-std'][None] == ti.mean() - ti.std()
    assert ti.measures['mean+std'][None] == ti.mean() + ti.std()


def test_native_finalizer_exact(backend, monkeypatch):
    if backend == 'python':
        return
    native = sampling._get_native('rust')
    values = [0, 24, 25, 26, 2**53 + 1, 5, 5]
    raw = struct.pack('=7q', *values)
    # Route deterministic native bytes through the production finalizer.
    proxy = SimpleNamespace(sample_calls_ns=lambda *a: raw,
                            finish_samples_ns=native.finish_samples_ns)
    monkeypatch.setattr(sampling, '_native', proxy)
    for bestof in (1, 2, 3, 32):
        ti = Timerit(7, bestof=bestof).sample_call(lambda: None, backend='rust')
        expected = Timerit(7, bestof=bestof)
        expected.times = [ns * 1e-9 for ns in values]
        assert ti.times == expected.times
        assert ti.measures == expected._record_measurement()
        total = 0.0
        for value in expected.times:
            total += value
        assert ti.total_time == total


@pytest.mark.parametrize('num,bestof,batch', [(0, 3, 1), (None, 3, 1), (True, 3, 1), (2, 0, 1), (2, 3, 0), (2, 3, True)])
def test_invalid_counts(num, bestof, batch):
    with pytest.raises(ValueError):
        Timerit(num, bestof=bestof).sample_call(lambda: None, backend='python', batch=batch)


def test_validation_does_not_call(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError('callback unexpectedly called')
    with pytest.raises(OverflowError):
        Timerit(sys.maxsize).sample_call(unexpected, backend='python')
    with pytest.raises(ValueError, match='backend'):
        Timerit(1).sample_call(unexpected, backend='unknown')
    with pytest.raises(TypeError, match='callable'):
        Timerit(1).sample_call(None, backend='python')
    with pytest.raises(TypeError, match='args'):
        Timerit(1).sample_call(unexpected, args=[1], backend='python')
    class Custom(Timer):
        pass
    with pytest.raises(ValueError, match='default'):
        Timerit(1, timer_cls=Custom).sample_call(unexpected, backend='python')
    ti = Timerit(1)
    monkeypatch.setattr(ti, 'mean', lambda: 3.0)
    with pytest.raises(ValueError, match='default'):
        ti.sample_call(unexpected, backend='python')


@pytest.mark.parametrize('bestof', [1, 2, 3, 32])
def test_inline_scripted(monkeypatch, bestof):
    values = [24, 25, 26, 21, 22, 23, 0]
    ticks = iter(v for i, ns in enumerate(values) for v in (1000*i, 1000*i + ns))
    monkeypatch.setattr(sampling, '_clock', lambda: next(ticks))
    ti = Timerit(len(values), label='scripted', bestof=bestof, verbose=0)
    previous = ti.times
    with ti.sample_inline(backend='python') as sampler:
        for timer in sampler:
            assert ti.times is previous
            with timer as entered:
                assert entered is timer
    expected = Timerit(len(values), label='scripted', bestof=bestof, verbose=0)
    expected.times = [ns * 1e-9 for ns in values]
    expected.total_time = 0.0
    for value in expected.times:
        expected.total_time += value
    expected.n_loops = len(values)
    assert ti.times == expected.times
    assert ti.total_time == expected.total_time
    assert ti.n_loops == expected.n_loops
    assert ti.measures == expected._record_measurement()
    assert ti.report(3) == expected.report(3)
    assert list(sampler) == []


def test_inline_success(backend):
    ti = Timerit(5, label='a', verbose=0).sample_call(lambda: None, backend=backend)
    previous = ti.times
    ti.num = 3
    ti.label = 'b'
    gc_state, hook = gc.isenabled(), sys.displayhook
    calls = []
    with ti.sample_inline(backend=backend) as sampler:
        for timer in sampler:
            assert ti.times is previous
            assert ti.n_loops == 5
            assert not gc.isenabled()
            assert sys.displayhook is not hook
            with timer:
                calls.append(1)
    assert calls == [1]*3
    assert len(ti.times) == ti.n_loops == 3
    assert all(t >= 0 for t in ti.times)
    assert all(set(v) == {'a', 'b'} for v in ti.measures.values())
    assert ti.measures['mean'][ti.label] == ti.mean()
    assert ti.measures['min'][ti.label] == ti.min()
    assert ti.measures['mean-std'][ti.label] == ti.mean() - ti.std()
    assert ti.measures['mean+std'][ti.label] == ti.mean() + ti.std()
    assert gc.isenabled() == gc_state and sys.displayhook is hook
    assert list(sampler) == []
    with pytest.raises(RuntimeError):
        with sampler:
            pass
    ti.reset().call(lambda: None)
    assert ti.n_loops == 3


@pytest.mark.parametrize('failure', ['break', 'no-context', 'exception',
                                    'caught-exception', 'after-complete', 'return'])
def test_inline_failed_scope_preserves_state(backend, failure):
    ti = Timerit(3, verbose=0).sample_call(lambda: None, backend=backend)
    previous = ti.times
    before = (ti.total_time, ti.n_loops, {k: v.copy() for k, v in ti.measures.items()})
    original = ValueError('body failed')
    gc_state, hook = gc.isenabled(), sys.displayhook
    retained = []

    def do_session():
        with ti.sample_inline(backend=backend) as sampler:
            retained.append(sampler)
            for i, timer in enumerate(sampler):
                if failure == 'no-context':
                    continue
                if failure == 'caught-exception':
                    try:
                        with timer:
                            raise original
                    except ValueError:
                        pass
                else:
                    with timer:
                        if failure == 'exception':
                            raise original
                if failure == 'break':
                    break
                if failure == 'return':
                    return
            if failure == 'after-complete':
                raise original

    if failure in ('exception', 'after-complete'):
        with pytest.raises(ValueError) as info:
            do_session()
        assert info.value is original
    else:
        with pytest.raises(RuntimeError):
            do_session()
    assert ti.times is previous
    assert (ti.total_time, ti.n_loops, ti.measures) == before
    assert gc.isenabled() == gc_state and sys.displayhook is hook
    assert not ti._sampling_active
    assert list(retained[0]) == []
    ti.sample_call(lambda: None, backend=backend)


def test_inline_nested_and_reentry(backend):
    ti = Timerit(1, verbose=0)
    with ti.sample_inline(backend=backend) as sampler:
        with next(sampler):
            with pytest.raises(RuntimeError, match='reenter'):
                with ti.sample_inline(backend=backend):
                    pass
            with pytest.raises(RuntimeError, match='reenter'):
                ti.sample_call(lambda: None, backend=backend)
            with pytest.raises(RuntimeError, match='reset'):
                ti.reset()
            with pytest.raises(RuntimeError, match='iterate'):
                next(iter(ti))
            with pytest.raises(RuntimeError, match='iterate'):
                ti.call(lambda: None)
            other = Timerit(2, disable_gc=False, verbose=0)
            with other.sample_inline(backend=backend) as inner:
                assert gc.isenabled()
                for timer in inner:
                    with timer:
                        pass
            assert other.n_loops == 2
            assert not gc.isenabled()
        # No need to exhaust the iterator after the final completed sample.
    assert ti.n_loops == 1


def test_inline_incompatible_extension(monkeypatch):
    monkeypatch.setattr(sampling, '_native', SimpleNamespace(InlineSampler=lambda n: None))
    monkeypatch.setattr(sampling, '_native_error', None)
    with pytest.raises(ImportError, match='rebuild'):
        with Timerit(2).sample_inline(backend='rust'):
            raise AssertionError('must not enter')


@pytest.mark.parametrize('num', [0, None, True, -1])
def test_inline_invalid_counts(num):
    with pytest.raises(ValueError, match='positive fixed integer'):
        with Timerit(num).sample_inline(backend='python'):
            raise AssertionError('must not enter')


@pytest.mark.parametrize('outer', ['call', 'inline'])
def test_overlapping_threads_rejected(backend, outer):
    import threading

    gc_state, hook = gc.isenabled(), sys.displayhook
    errors = []
    called = []
    other = Timerit(1)

    def contend():
        for kind in ('call', 'inline'):
            try:
                if kind == 'call':
                    other.sample_call(lambda: called.append(1), backend='python')
                else:
                    with other.sample_inline(backend='python') as sampler:
                        for timer in sampler:
                            with timer:
                                called.append(1)
            except RuntimeError as exc:
                errors.append(str(exc))

    def run_contender():
        thread = threading.Thread(target=contend)
        thread.start()
        thread.join(5)
        assert not thread.is_alive()
        assert not gc.isenabled()
        assert sys.displayhook is not hook

    ti = Timerit(1)
    if outer == 'call':
        ti.sample_call(run_contender, backend=backend)
    else:
        with ti.sample_inline(backend=backend) as sampler:
            for timer in sampler:
                with timer:
                    run_contender()
    assert len(errors) == 2 and all('across threads' in e for e in errors)
    assert not called and other.times == []
    assert gc.isenabled() == gc_state and sys.displayhook is hook
    assert ti.n_loops == 1
    other.sample_call(lambda: None, backend='python')
    assert other.n_loops == 1


def test_loader_reentry_rejected(monkeypatch, fresh_loader):
    ti = Timerit(1)
    def missing(name):
        with pytest.raises(RuntimeError, match='reenter'):
            ti.sample_call(lambda: None, backend='python')
        raise ModuleNotFoundError(name=name)
    monkeypatch.setattr(importlib, 'import_module', missing)
    ti.sample_call(lambda: None, backend='auto')
    assert ti.n_loops == 1 and not ti._sampling_active


def test_native_interrupt_preserves_state(backend):
    if backend == 'python':
        pytest.skip('native polling test')
    import signal
    if not hasattr(signal, 'setitimer'):
        pytest.skip('POSIX interval timer required')
    ti = Timerit(3).sample_call(bool, backend=backend)
    old = ti.times
    state = gc.isenabled(), sys.displayhook
    def interrupt(signum, frame):
        raise KeyboardInterrupt('test native polling')
    handler = signal.signal(signal.SIGALRM, interrupt)
    try:
        signal.setitimer(signal.ITIMER_REAL, .005)
        with pytest.raises(KeyboardInterrupt, match='test native polling'):
            # bool() is a native callable with no Python bytecode. The
            # kernel must poll for pending signals inside this long batch.
            ti.sample_call(bool, backend=backend, batch=50_000_000)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, handler)
    assert ti.times is old and ti.n_loops == 3
    assert not ti._sampling_active
    assert (gc.isenabled(), sys.displayhook) == state
    ti.sample_call(bool, backend=backend)
