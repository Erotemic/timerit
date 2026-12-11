# Native timing: transition to production

## Baseline and scope

The first production patch is based on b090c8d07717. It is intentionally
independent of the native development overlays, changes no public signatures,
and introduces no compiled or runtime dependencies. It shares best-of groups,
mean and population standard deviation within each recording/formatting call,
optimizes singleton groups, and removes two small avoidable dispatch costs.
It does not cache statistics across calls or change mixed-mode measurement,
custom Timer hooks, partial/live state, or callback counts.

Compare actual production APIs, rather than the restricted prototypes:

    python dev/native_timing/production_python.py --samples 20000 --rounds 9
    python dev/native_timing/production_python.py --samples 10 --rounds 31 \
        --output dev/native_timing/results-production-python-small.json

The benchmark loads the immutable historical core with `git show`, randomizes
paired case ordering, and checks exact statistics and formatted report
agreement on identical sample data before timing. The record/format timings
are amortized over sample count, not per invocation of these methods. The
full call/inline/implicit paths exclude construction, but include statistics.
Earlier experimental adapters and benchmark.py should not be treated as
measurements of the historical baseline after applying this patch.

## Decisions from the native experiment

- Prefer the O3 stripped no_std Rust kernel. Keep C as a development reference,
  not a second production backend.
- Keep plain import timerit free of native loading. The fresh-interpreter
  import study measured a median 338 us incremental Rust import, with a
  176--569 us P10--P90 interval; the native-first-use median was 339 us.
  The optimized prototype break-even estimates are around 2351 callable or
  1336 inline empty samples (not production guarantees). Import overhead and
  measurement-boundary quality are separate criteria.
- Do not infer a permanent auto-selection threshold from one machine. Do not
  silently change sample counts, subtract overhead, or batch existing calls.
- Keep integer nanosecond storage internally where appropriate and preserve
  the public seconds-list API and existing statistical definitions.

## Next production gates

1. Establish a documented opt-in native sampling contract, including live vs
   deferred state, callback exceptions and partially completed samples,
   argument forwarding, GC/displayhook restoration, early breaks and reset.
   The current experiment deliberately commits only complete sessions; that
   is not equivalent to legacy Timerit.call() or iteration. Preserve legacy
   semantics unless the user explicitly requests the new contract.
2. Implement lazy loading and explicit backend selection. No native probing
   during import, no repeated unsuccessful imports, and distinguish missing
   acceleration from broken/incompatible acceleration. No ABI guesses or
   process crashes on unsupported interpreters. Explicit Rust selection must
   fail clearly if unavailable; implicit selection can fall back to Python.
3. Integrate callable sampling first, then scoped explicit inline sessions,
   with equivalent Python implementation and batch size defaulting to one.
4. Establish supported CPython/OS/architecture ABI, including free-threaded
   builds (disable the native path until verified), module lifetime and
   reference ownership, signal/interrupt handling, overflow, clock failure,
   and test debug allocator behavior. Audit the no_std FFI boundary before
   shipping. Package native wheels independently of the pure-Python fallback.
5. Repeat import measurements on installed wheels (fresh subprocess and
   internal import), and compare end-to-end actual public API costs, not only
   kernels, for small and large sample counts. Keep the prior benchmark JSON
   as historical evidence. Characterize variability and paired workload
   discrimination; large-batch times are references, not ground truth.

No new production backend API is fixed by this first patch.

## Stage 2: opt-in callable API (experimental)

The stage-1 production patch is a prerequisite. Use the native experiment's
latest batch-quality sources. The shared module registration adds an explicit
`SAMPLING_ABI=1` marker; rebuild before installing it into the package.

    python dev/native_timing/build.py --backend rust --opt 3 --strip
    python dev/native_timing/install_native.py
    TIMERIT_REQUIRE_RUST=1 python -m pytest tests/test_sampling.py
    PYTHONMALLOC=debug TIMERIT_REQUIRE_RUST=1 python -X dev -m pytest tests/test_sampling.py
    python dev/native_timing/production_sampling.py --samples 20000 --rounds 9
    python dev/native_timing/production_sampling.py --samples 10 --rounds 31 \
        --output dev/native_timing/results-production-sampling-small.json

The install script checks the local manifest/hash and ABI marker and copies the
extension into the source package. It is not a wheel builder or supported
installation procedure for end users. Native support is restricted to GIL-enabled
Linux x86_64 CPython until other configurations have been verified. The extension
is not imported by `import timerit` or the legacy API. Missing/unsupported native
acceleration is cached per interpreter; restart after installing the extension.
A broken or incompatible extension raises, including in auto mode. Force Python
with `backend='python'`; this does not attempt to load native code. There is no
sample-count heuristic. The API is an experimental addition, not a frozen API.

    ti = Timerit(num=10000, bestof=3).sample_call(fn, backend='rust')
    ti = Timerit(num=1000).sample_call(fn, args=(a,), kwargs={'x': b}, batch=64)
    print(ti.mean() / 64)  # seconds per call, for this batched workload

Contract: num counts measured intervals, batch counts calls per interval, and
bestof groups intervals. For batch>1, times and total_time are actual batch
seconds and their sequential sum, n_loops is the number of batches. Existing
report methods therefore report per batch. No warm-up, calibration, subtraction,
or extra calls; arguments are bound once and their dispatch is timed. Sampling
requires the base class, fixed positive num and bestof, and standard clocks and
statistics. No implicit/mixed or adaptive behavior is changed. A successful
session replaces times/n_loops/total_time and updates the existing label's
measures; other labels survive. A callback failure publishes no partial samples.
Callback side effects themselves are not rolled back. Same-instance sample_call
reentry raises; do not mutate or otherwise reuse the instance from callbacks.
Independent nested sessions work, but overlapping threaded sessions are not
supported (legacy GC and displayhook policies are global). Reports are printed
only on successful sampling; a failure while printing is not a callback failure.

Further work: audit native FFI and ABI assumptions, explicit inline session API,
adaptive batching/calibration with explicit consent to extra calls, direct native
argument forwarding if needed, installed wheel startup and cross-platform CI.

## Stage 3: scoped explicit inline API (experimental)

The stage-2 production callable patch is a prerequisite. Use a scope around
all iterations to make GC/displayhook restoration deterministic even on break,
return, or exception, without adding a Python wrapper around each native
iteration or each context boundary:

    ti = Timerit(num=10000, bestof=3)
    with ti.sample_inline(backend='rust') as sampler:
        for timer in sampler:
            # Optional untimed setup
            with timer:
                # Arbitrary inline Python code
                pass
            # Optional untimed cleanup
    ti.print()

The inner timer is a reusable context manager, not a legacy Timer (no tic,
toc, elapsed, parent contract). The sampler is single-use and closed on outer
scope exit. Exactly one successful context per iteration is required. Normal
scope exit commits only if all num samples were completed; otherwise it raises
RuntimeError and leaves previous measurements intact. Exceptions escaping the
outer scope propagate even after all samples have completed. An exception in
an inner context aborts the sampler even if caught inside the outer scope.
Independent nested sessions are permitted; same-instance sampling reentry,
reset and legacy iteration while a sampling session is active raise. As in
stage 2, do not directly mutate or otherwise reuse the Timerit during sampling,
and do not overlap sessions across threads. There is no automatic batching,
implicit timing, adaptive duration or overhead correction in this interface.

The Python backend uses the same strict state machine and deferred seconds
conversion; the native backend reuses the previously validated InlineSampler
and finish_samples_ns. A new close() method in the C registration layer
invalidates the native sampler while retaining completed bytes. The callable
ABI marker remains 1; inline sampling additionally checks for close() and
reports a rebuild requirement for an older extension. Rebuild and reinstall:

    python dev/native_timing/build.py --backend rust --opt 3 --strip
    python dev/native_timing/install_native.py
    TIMERIT_REQUIRE_RUST=1 python -m pytest tests/test_sampling.py
    PYTHONMALLOC=debug TIMERIT_REQUIRE_RUST=1 python -X dev -m pytest tests/test_sampling.py
    python dev/native_timing/production_inline.py --samples 20000 --rounds 9
    python dev/native_timing/production_inline.py --samples 10 --rounds 31 \
        --output dev/native_timing/results-production-inline-small.json

The benchmark measures actual production APIs, warm backend, excludes
construction and printing, and randomizes the case ordering. Identical inline
bodies are generated for each workload, with no callback wrapping. Retain
prior callable results as separate evidence; do not use a warm small-session
benchmark to estimate fresh-process end-to-end performance.

## Stage 4: pre-packaging native hardening

The stage-3 production inline patch is a prerequisite. The public API remains
experimental and no new adaptive modes are introduced in this patch. A new
`SAMPLING_ABI=2` marker requires a clean rebuild/install before native tests.

- C headers independently reject limited-API, unsupported platform/width and
  free-threaded builds, including builds that bypass the Python helper. The
  layout generator additionally verifies signed time_t and timespec alignment.
- Rust obtains an owned None reference via the shared C registration API;
  it no longer declares CPython's private singleton symbol as a Rust static.
  C and Rust check the clock timestamp's signed nanosecond range before
  converting. Both still rely on POSIX's normalized monotonic timespec.
- Opt-in session acquisition occurs before backend loading and argument
  binding; overlapping opt-in sessions on other threads raise immediately
  rather than interleaving GC/displayhook restoration. Independent nesting on
  the same thread remains allowed. This is not full concurrency support:
  legacy loops are not covered by the lock, scopes must stay on the entering
  thread, and asynchronous overlapping sessions are unsupported. Native
  sampling does not release the GIL between calls; signal polling is not a
  thread-fairness guarantee.
- Added native interrupt, loader reentry, and thread overlap tests. Keep the
  existing debug allocator/reference ownership and invalid input tests.

Still needed before distributing wheels: review all unsafe Rust FFI under
real Rust builds, test CPython versions and platform clocks, explicitly decide
subinterpreter support (currently unverified), audit allocation failure and
signal/exception paths, and establish a reproducible wheel build. Keep
free-threaded builds unsupported. This patch is hardening, not a safety proof.

API recommendation for review: retain `call` and iteration as legacy mixed
mode, `sample_call` and `sample_inline` as opt-in strict/deferred sessions, and
keep batch sizes explicit for now. Decide whether to add opt-in calibration
separately from fixed-count sampling; never execute extra user callbacks in
existing APIs without explicit consent. Consider a shorter spelling for
scoped inline timing only after the API is reviewed, not before validation.

## Stage 5: Stable ABI is a release requirement

Native release wheels MUST use `cp310-abi3`, corresponding to Python >=3.10
with the GIL-enabled CPython ABI. Do not publish per-minor-version native
wheels or rename full-API objects to abi3. Preserve the pure Python fallback
for unsupported interpreters and platforms. Free-threaded native support is
a separate future gate. The stable ABI does not establish OS/libc, architecture,
subinterpreter, or behavioral compatibility.

The development build now requires `Py_LIMITED_API=0x030A0000`, produces
`.abi3.so`, and records the ABI floor and platform in its manifest. The
Rust kernel still uses no_std and the C shim uses the Limited API. The
Rust field offsets describe only our own extension types, which have the
Limited API `PyObject_HEAD` prefix. No dereference of the opaque
`PyTypeObject` is needed. `PyObject_CallNoArgs` and `METH_FASTCALL` are
Stable ABI features from 3.10. The `_Py_NoneStruct` symbol may be emitted
by the public `Py_None` macro and is a documented Stable ABI data symbol;
its name alone is not proof of an ABI violation.

Archive preexisting version-specific extension binaries (in build/ and
timerit/) before building/installing; CPython otherwise prefers them
over an abi3 extension. No previous binary is deleted automatically.

Build once, ideally using the lowest supported Python headers:

    uv run --no-project --python 3.10 python dev/native_timing/build.py --backend rust --opt 3 --strip
    uvx abi3audit --strict --assume-minimum-abi3 3.10 dev/native_timing/build/_timerit_probe_rust.abi3.so
    python dev/native_timing/install_native.py
    sha256sum dev/native_timing/build/_timerit_probe_rust.abi3.so timerit/_timerit_probe_rust.abi3.so

Run the following using the SAME binary (do not rebuild in the loop):

    for ver in 3.10 3.11 3.12 3.13 3.14 3.15; do
        uv run --no-project --python "$ver" python dev/native_timing/check.py --backends rust || exit 1
        TIMERIT_REQUIRE_RUST=1 uv run --no-project --python "$ver" --with pytest --with xdoctest python -m pytest tests/test_sampling.py || exit 1
    done

Use an audited manylinux/musllinux platform baseline for Linux wheels,
audited macOS deployment targets, and python3.dll rather than a versioned
Python DLL on Windows. CI must inspect the actual wheel tags, audit each
finished wheel with abi3audit, and install/test the same wheel under each
supported CPython minor version. No release until both source compilation
and binary audit plus cross-version runtime verification pass. The audit
does not prove memory safety or platform compatibility by itself.

This stage changes the development build and loader, not the wheel build
backend or CI configuration. Current native platform scope remains Linux
x86_64 GIL CPython; cross-platform porting and wheel creation are next.
