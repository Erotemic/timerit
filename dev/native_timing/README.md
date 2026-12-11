# Timerit timing boundary and native size experiment

Baseline: `b090c8d07717` (Timerit 1.2.1). This is a developer-only experiment;
no public API, packaging, runtime dependencies, or existing source has changed.

## Run

Requirements: 64-bit Linux, GIL-enabled CPython >= 3.10 and its development
headers, a C compiler/linker and rustc. GNU binutils provides size/ELF reports.
No Cargo dependencies, PyO3, setuptools-rust, Cython, or Python packages are
required by the experiment. Run from the repository root with the Python
interpreter you want to benchmark:

```bash
python dev/native_timing/build.py --backend all --opt 3 --strip &&
python dev/native_timing/check.py &&
python dev/native_timing/benchmark.py --samples 20000 --rounds 9 \
    --output dev/native_timing/results-O3.json

# Measure size/speed tradeoff; save each run before rebuilding.
python dev/native_timing/build.py --backend all --opt s --strip &&
python dev/native_timing/check.py &&
python dev/native_timing/benchmark.py --samples 20000 --rounds 9 \
    --output dev/native_timing/results-Os.json
```

`--opt z` is also supported on compilers providing `-Oz`. Set `CC` and `RUSTC`
to select compilers. For a C-only run (no Rust installed), build `--backend c`
and `--backend cfast` separately, then pass `--backends c cfast` to both
`check.py` and `benchmark.py`. For a Python-only run, pass `--backends` without
values to `benchmark.py`. A requested missing native backend fails instead of
silently substituting Python. `--raw` saves individual samples in JSON.

Require functional checks to pass before accepting benchmark results. The
scripted accumulation check verifies sequential floating-point addition (the
existing Timerit behavior) and compares against `math.fsum` with a
rounding-error tolerance. Exact equality to the built-in `sum` is not valid
for this contract on Python >= 3.12.

Prefer a lightly loaded machine, a pinned available core, and multiple runs on
multiple interpreters. `taskset -pc $$` shows the current permitted cores;
`taskset -c <allowed-core> python ...` pins a run. The benchmark records CPU,
affinity, interpreter, clock, compiler versions, size and dependencies. Keep the
JSON files from each configuration. Do not compare different machines as if
measurements were paired.

## What is compared

- `python_raw`: two local `perf_counter_ns()` reads around inline work or a
  no-argument callable; lower-level Python reference.
- `python_timer`: existing standalone `Timer`, reused, with samples taken from
  its raw elapsed value.
- `python_lean`: small Python context manager, timestamps stored in slots.
- `timerit_context`, `timerit_auto`, `timerit_call`: original public paths.
- `c`: C clock/entry/exit/call kernels, using exported CPython refcount functions
  for the same FFI boundaries as Rust.
- `cfast`: same C implementation but idiomatic `Py_INCREF`/`Py_DECREF` macros;
  a more aggressive C reference.
- `rust`: same operations in Rust, built with `#![no_std]`, no Cargo libraries,
  `panic=abort`, PIC, one codegen unit. Compile only an object, then link with
  the shared C type/module registration and libc. `layout.c` generates the two
  object offsets and monotonic clock constant from actual target C headers;
  no hand-coded CPython object header assumptions. The Rust kernel uses unsafe
  FFI limited to this experiment's registration and generated layout.
- `explicit_python`, `explicit_c`, `explicit_cfast`, `explicit_rust`: a separate
  fixed-count foreground-only generator that retains Timerit sample recording,
  stats, GC and displayhook policy, and checks for missing foreground samples.
- `pair`: two adjacent clock reads; helps isolate timer clock boundary cost.
- `timeit_batch_reference`: standard library batched timing of the same body;
  includes loop overhead. Not ground truth and not directly equivalent to the
  per-sample paths. The callable family has a distinct callable body.

The C and Rust kernels both call the libc monotonic clock (usually vDSO-backed
on Linux). Benchmark checks that Python reports this same clock. Native start
and end timestamps surround actual Python execution; they do not exclude
CPython context protocol overhead. The standalone native context is deliberately
not API-compatible with Timer. `measure_call_ns` accepts only a no-argument
callable; its result is decref'd before the end timestamp, as in a Python
statement calling and discarding a result. `Timerit.call` also supports args
and kwargs, which add overhead and are intentionally not equated with the
specialized native no-argument path.

Each work level uses an identical inline body (0, 1, 8, or 64 repeated Python
increments) or an identical callable across implementations of its family.
Inline `x` persists across iterations, whereas callable `x` is local to each
call; compare only within the same family. Each case is warmed up. Execution
order is randomized each round, GC is disabled and restored. Reports contain
per-round quantiles, median of round quantiles, overall minimum, and outer wall
cost per sample. Outer wall cost includes iteration/sample recording and, for
Timerit paths, final aggregation; construction is outside that boundary.
This is why the explicit generator is a better integration comparison than
standalone native versus Timerit. No empty-baseline subtraction is applied.

## Size policy

Measure actual stripped shared-object bytes, .text and other ELF sections,
kernel object bytes, dynamic dependencies, undefined symbols and SHA-256.
Only module initialization is exported; other code is internal to the DSO,
unused sections are discarded, and relocation hardening is enabled. Prefer
speed-optimized code if size optimization costs timing precision or speed.
Avoid UPX or runtime decompression of the extension: packaging compression is
separate from mapped binary size. The C registration shim remains small;
expanding Rust to own more of the Python API should happen only after measuring
this deliberately matched kernel. Test `-O3` versus `-Os`/`-Oz`; consider LTO
and removing unnecessary unwind sections only after checking actual sizes,
crash diagnostics, and portability. Do not add a Rust standard runtime unless
there is a measured benefit that justifies it.

## Production development plan

1. Establish the baseline. Run the experiments on the user's usual hardware;
   check that Rust is correct and that its size and timing are close to C.
   Compare short and long work, dispersion, clock floor, and wall overhead.
   Treat reduced bias/perturbation as hypotheses, not a guaranteed accuracy
   improvement. Add synthetic known-clock tests to validate exact bookkeeping;
   add batch-scaled workloads and repeatable native work for stronger evidence.
2. Polish Python without changing semantics. Collapse quiet foreground timer
   boundaries and unnecessary conversions where compatible with subclasses;
   select explicit foreground-only iteration only when requested; keep mixed
   foreground/background fallback as the default. Avoid repeated `robust_times`
   construction in reporting, but preserve custom statistic methods, writable
   `times`, reset, units, and current formatting. Do not permanently cache
   results for a publicly mutable list without an invalidation contract.
3. Design the native API for ergonomic use. Proposed options for discussion,
   not yet implemented: `Timerit(..., mode='explicit', backend='rust')`, with
   `mode='auto'` preserving mixed use and `backend='python'` offering a
   reference. Eventually `backend='auto'` may choose a supported installed
   accelerator. Explicit native requests must error if unavailable. Existing
   `Timerit(...).call(fn, *args, **kwargs)`, `with timer`, `tic`/`toc`, labels,
   parent access, reporting, `timer_cls`, and custom counter behavior remain
   supported. Do not silently bypass subclass overrides or custom clocks.
   For native calls, support args/kwargs, exception/refcount behavior, and
   deterministic setup hooks before attempting a whole native sampling loop.
4. Improve tiny-operation measurement with opt-in batching (`loops_per_sample`
   or an equivalent explicit API). Preserve individual sample semantics and
   do not silently multiply executions of stateful code. Separate measured
   time and wall-clock budget; the existing `num=None` stops on accumulated
   measured time and can take very many tiny samples. Add optional wall budget
   and sample caps after specifying semantics. Keep raw nanoseconds internally
   only when it improves overhead and memory; maintain public seconds-based
   data or provide an explicit, documented migration.
5. Integrate a small optional extension only after correctness and performance
   gates pass. Keep pure-Python install/source fallback, no compiler required
   for normal usage. Test Python 3.10 onward, CPython ABI support, Linux/macOS/
   Windows clock adapters, free-threaded Python policy, GC/displayhook state
   restoration, context exceptions and early break, custom clocks, mixed mode,
   repeated/reset runs, summaries, subclass behavior and packaging/wheel size.
   This experiment deliberately supports only conventional GIL CPython on LP64
   Linux. Do not ship it directly as a public backend or an abi3 wheel.

Acceptance: functional checks pass for every backend; Rust has no Rust runtime
or unexpected dependencies and is measured against both C baselines; native
boundaries show a repeatable gain on short workloads with no significant
regression on longer ones; integrated explicit iteration reduces wall overhead;
all public regression tests pass before any production path is changed. A small
binary is a goal, not a substitute for correctness or reproducible evidence.

## M4 experiment: packed callable sampling (after the O3/Os/Oz baseline)

The i9-11900K / CPython 3.13.13 baseline returned in December 2026 has
stripped Rust DSOs of 14,776 bytes versus 14,888 for either C backend at all
three optimization levels. Rust .text sizes are 1,078 / 941 / 911 bytes
(O3/Os/Oz); the corresponding kernel objects are 3,776 / 3,656 / 3,672.
Rust O3 empty callable median/wall cost was 26 / 63.49 ns, compared with
145 / 1,012.56 ns for Timerit.call. These are comparisons of different
bookkeeping paths, not a production speedup. O3 remains the default because
there is no observed final DSO size penalty. Keep C as a matched reference.
The runs were not pinned to a single CPU, and round variation is not a
confidence interval. Do not infer an absolute accuracy guarantee.

This follow-on adds `sample_calls_ns(fn, n)` to the existing local probe
modules. A single CPython call allocates a bytes object of exactly 8*n payload
bytes and runs n no-argument callable measurements. The kernel records signed
64-bit integer nanoseconds in native byte order. This is a host-local buffer,
not a portable wire format. Consume with `memoryview(raw).cast('q')` (read-only)
or `list(memoryview(raw).cast('q'))`. The allocator and count validation are
shared C registration; the measured loop lives in C or no_std Rust. No
new Rust dependencies. The buffer is unpublished during sampling; errors
abort and release it, so there is no partial-result contract for this API.
A result is discarded before the end timestamp just as in `measure_call_ns`.
Pending signals are checked every 256 samples and at completion, outside
the measured intervals; this is not a promise of arbitrary thread fairness
while native code holds the GIL. Each successful invocation executes exactly
n calls; zero is allowed. Negative/overflowing counts and noncallables fail
before executing the workload. No implicit batching or extra warmup calls
are performed by the sampler itself.

The benchmark keeps the original cases and adds, within the `call` family:

- `buffer_{backend}`: native collection into bytes, no Python scalar boxing;
  the wall boundary ends before constructing the diagnostic memoryview.
- `list_{backend}`: native collection plus conversion to a list of Python
  integer nanoseconds; includes memoryview construction and conversion.
- `report_{backend}`: native collection plus seconds-list conversion,
  sequential total, loop count, GC/displayhook management, and existing
  Timerit `_record_measurement()`. Construction of Timerit and the diagnostic
  conversion back to nanoseconds are outside the wall boundary, just like
  the original `timerit_call` benchmark. This is a restricted success-path
  experiment, not an implementation of the public `Timerit.call` contract.
- `python_report`: direct Python clock calls and a Python list, plus the same
  seconds conversion, GC/displayhook policy and final statistics. This helps
  isolate the native-loop benefit from the simplified bookkeeping path.

The `packed_call` adapter in benchmark.py requires a fresh or reset, quiet,
exact Timerit instance, positive fixed count, and default timer class. It
rejects unsupported configurations; it does not support arguments/kwargs,
custom timers, subclasses, progress/report printing or duration-based runs.
On callback failure it leaves the original Timerit state unchanged rather
than retaining previously completed samples. The actual public call path
must preserve its established failure semantics, custom timing behavior,
and reporting before any automatic backend dispatch is considered.

Build and run, from the root of timerit after applying the overlay:

```bash
python dev/native_timing/build.py --backend all --opt 3 --strip
python dev/native_timing/check.py
python dev/native_timing/benchmark.py --samples 20000 --rounds 9 \
    --output dev/native_timing/results-packed-O3.json
```

Compare the wall cost of buffer/list/report against the old single-call
native cases, python_report and timerit_call, within each workload. Compare
sample distributions as well; a packed buffer should reduce wall overhead,
not automatically reduce the duration of a measured block. Use `--raw` on
smaller diagnostic runs if individual sample distributions are needed. The
report cases retain public seconds-based times and statistics. The raw
buffer case is not comparable to the full Timerit report without accounting
for that missing work. Check the updated object/DSO sizes and undefined
symbols as the feature set grows. The next phase should target redundant
statistics work (without breaking overridden methods or mutable `times`),
then explicit batch sizes and args/kwargs, then an API and packaging pass.

Local verification for this overlay: both C backends built and passed the
functional tests (including packed buffer ownership, callback failure,
reentrancy, count validation, result lifetime and report state restoration).
Rust was not available in the authoring environment; rebuild and run all
checks on the target before drawing conclusions about the new Rust loop.

## M4b: shared statistics and native finalization

The packed O3 result on toothbrush recorded 39.4448 ns wall/sample for
`buffer_rust`, 43.17425 ns for `list_rust`, and 322.489 ns for `report_rust`
(default bestof=3, 9 rounds, 20000 samples). Existing Timerit.call was
1017.3013 ns/sample. Rust DSO was 14808 bytes, with 1660 bytes of .text.
These are medians of per-round measurements, not absolute accuracy bounds.

The legacy `_record_measurement` computes robust_times five times (three
mean calls and two std calls). New paths keep all public seconds samples,
sequential total_time, n_loops and measures, but reduce each group only once.
There is no persistent cache and no change to the Timerit package:

- `python_report_once`: direct Python sampling plus shared Python statistics.
- `report_once_{backend}`: packed sampling plus the same shared Python stats.
- `report_native_{backend}`: packed sampling plus native conversion and
  group reduction, followed by the same Python mean and population std.

`finish_samples_ns(raw, bestof)` is a new experimental native function.
It accepts exact immutable bytes containing nonnegative native-endian int64
samples, at least one sample, and a positive Py_ssize_t group size. Returns
`(times, robust, total)` where times is a list of seconds, robust contains
one minimum per group (including the final short group), and total is
sequential accumulation in seconds. Both output lists contain Python
floats; minima reuse their corresponding float objects. Mean and standard
deviation deliberately remain in Python to retain the existing sum and
power semantics across Python versions. No fast-math or approximate variance.
The native conversion uses valid appendable lists and performs no explicit
Python signal callbacks while filling them; signals are checked before and
after finalization. Extremely long finalization is not yet chunked.

The experiment retains the same limited adapter contract described above:
quiet fixed-count exact Timerit, no arguments or subclass hooks, no partial
result on callback failure. Do not route the production API through it yet.
The existing public times list is intentionally retained. The report cases
populate measures but do not include formatting or printing a report.

```bash
python dev/native_timing/build.py --backend all --opt 3 --strip
python dev/native_timing/check.py
python dev/native_timing/benchmark.py --samples 20000 --rounds 9 \
    --output dev/native_timing/results-stats-O3.json
for bestof in 1 32; do
    python dev/native_timing/benchmark.py --samples 20000 --rounds 9 \
        --work 0 --bestof "$bestof" \
        --output "dev/native_timing/results-stats-bestof${bestof}.json"
done
```

All Timerit-based benchmark cases now use the selected `--bestof` value.
Default remains 3 for direct comparison against the previous benchmark.
The new synthetic checks compare exact times, sequential totals, group
minima, loop count and measures against the previous Python finalizer;
cover zeros, tied durations, partial groups, large int64 values, singleton
and oversized bestof, invalid buffers, invalid group sizes, and mutation of
public times. Both C variants compiled and passed checks locally. Rust was
not available in the authoring environment, and its new code is unverified
until rebuilt on the target. No production Timerit files are modified.

Next: decide whether the shared Python stats optimization can be landed
independently while respecting custom overrides; evaluate native stats
cost for bestof=1; then add explicit batching, arguments and adaptive
sampling. Keep measuring end-to-end success and exception semantics.

## M6: fixed-count native inline sampler

The user-provided statistics milestone results on CPython 3.13.13 / Intel
Core i9-11900K (20,000 samples, nine randomized rounds) establish that native
finalization and shared statistics are worthwhile. Median round wall cost in
ns per empty callable:

| bestof | legacy Timerit | Python report once | Rust packed + old report | Rust packed + shared stats | Rust native finalizer |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 1431.32 | 335.33 | 721.27 | 263.45 | 139.20 |
| 3 | 1078.15 | 220.75 | 344.27 | 156.20 | 86.79 |
| 32 | 868.26 | 174.00 | 156.70 | 94.16 | 61.87 |

The Rust stripped DSO was 14,840 bytes, with 2,636 bytes of .text, across
those three runs. The identical DSO hashes confirm no rebuild difference.
These are benchmark timings, not a correctness certificate. The raw samples
were not retained. Do not infer clock accuracy from the empty timing floor.

### New prototype

`InlineSampler(n)` is an exact, non-subclassable CPython heap type that is
both an iterator and a reusable context manager. The C registration layer
owns one fixed-capacity, aligned allocation of n int64 durations. The C
and no_std Rust kernels implement the same iterator and timing slots.

```python
sampler = native.InlineSampler(1000)
for timer in sampler:
    with timer:
        # Arbitrary inline Python code, no callable wrapper.
        pass
raw = sampler.samples_ns()
assert len(raw) == 8000
```

State transitions are READY -> ISSUED (next) -> ACTIVE (enter) -> READY
(successful exit). A successful exit records exactly one integer sample;
there is no per-iteration boxing, generator resume, float conversion or
background timer. StopIteration follows exhaustion. A body exception
propagates and sets ABORTED; its failed sample is not recorded. Misuse
(e.g. calling next with a pending context, double-enter, unstarted exit)
raises RuntimeError. The sampler is single-use except that an incomplete
loop may be resumed; an aborted sampler cannot be resumed. As with other
probes, this is not intended for simultaneous use across threads. All C API
and Rust field operations require the GIL; free-threaded builds are excluded.
The `samples_ns()` snapshot copies only initialized data, so snapshots of
partial or full results are immutable and independent of the sampler.
No user callback is invoked in the iterator slots.

`packed_inline_session` is a deliberately restricted Python reporting adapter:

```python
from benchmark import Timerit, packed_inline_session

ti = Timerit(1000, verbose=0)
with packed_inline_session(ti, native.InlineSampler, native.finish_samples_ns) as sampler:
    for timer in sampler:
        with timer:
            pass
assert ti.n_loops == 1000
```

The outer context manager is important: it restores GC and displayhook on
normal or exceptional exit without waiting for a suspended generator to be
collected. The adapter publishes Timerit state only if all samples completed
and the outer scope exits successfully. A partial normal exit raises
RuntimeError rather than silently publishing an incomplete Timerit result.
The adapter assumes fresh, quiet, fixed-count, default-clock Timerit state
and must not be mutated during the session. This is not a replacement for
Timerit's existing mixed automatic/explicit mode, custom timer, live progress,
reset semantics, duration-limited iteration, or partial/error state semantics.

### New benchmark cases (family=inline)

- `explicit_once_python`: existing foreground-only generator, collect ns and
  finalize with shared Python statistics once.
- `inline_buffer_{c,cfast,rust}`: native iterator and context slots, including
  allocation and the immutable snapshot, no Timerit statistics.
- `inline_report_{c,cfast,rust}`: native iterator, policy context, snapshot,
  finalization, public seconds list, and shared report statistics.

The generated Python body is identical to the other inline cases. As before,
Timerit object construction and post-timing diagnostic conversion/aggregation
are outside the reported wall interval, text printing is excluded, and GC
is disabled at the benchmark harness level. The new native sampler allocation
and snapshot are included in the wall interval. Compare the `inline_report`
paths to `timerit_context`, not the callable paths, since those workloads
have different Python execution and dispatch.

### Run

```bash
python dev/native_timing/build.py --backend all --opt 3 --strip
python dev/native_timing/check.py
PYTHONMALLOC=debug python -X dev dev/native_timing/check.py
python dev/native_timing/benchmark.py --samples 20000 --rounds 9 \
    --output dev/native_timing/results-inline-O3.json
```

Local C validation: both normal and debug allocator functional checks passed;
C layout generator compiled and ran; seven rounds of 20,000 samples completed
on CPython 3.13.5 / AMD EPYC 9V74. Median empty inline wall costs (ns/sample):
legacy 1089.31; explicit Python 679.43; explicit Python deferred 426.51;
old explicit C 512.16; native C buffer 106.22; native C report 161.79;
optimized C buffer 107.50; optimized C report 157.03. These local results
are environment-specific. Rust is not installed in the local environment,
so its new iterator is source-reviewed only until the user builds and runs
it. No production code or package configuration is modified.

### Next gates

1. Run the correctness tests on Rust and compare its full inline report with
   the C reference and the previous inline prototypes.
2. Keep the C baseline as an experiment. Prefer one production Rust backend,
   with optimized Python fallback, after validating supported configurations.
3. Characterize measurement error with paired known-workload experiments,
   batch timing and overhead distributions; do not subtract a fixed overhead
   from each sample by default.
4. Design an opt-in explicit mode that preserves convenient inline syntax,
   plus compatible callable integration. Specify mixed/background mode,
   errors, early breaks, reset, timer subclass, adaptive sampling, arguments,
   GC/displayhook, verbose progress and public state before shipping.

## M6: batch timing and measurement quality

The inline Rust run on the maintainer's i9-11900K passed the correctness
checks. Empty inline wall costs were 1007.8 ns for legacy Timerit, 387.6 ns
for the Python deferred-statistics prototype, 85.8 ns for the Rust packed
iterator, and 133.4 ns for the Rust inline report. Empty native Rust
callable report wall cost was 86.9 ns. These are experimental results, not
production API guarantees. The primary overhead comparison is now complete
on this GIL-enabled Linux CPython platform.

### Explicit callable batches

```python
raw = native.sample_batches_ns(func, 1000, 64)
batch_ns = memoryview(raw).cast('q')
ns_per_call = [ns / 64 for ns in batch_ns]
```

This measures exactly 64,000 no-argument invocations in 1,000 intervals,
including callback dispatch, disposal and the native inner loop. It returns
**total** integer nanoseconds per interval. The per-call values are averages
within batches, not separate measurements of individual invocations.
Batch size 1 delegates to the existing packed sampler. For larger batches,
signal checks occur before each batch and between chunks of at most 256
calls (the interior polls are included in the interval). A callback exception
propagates without publishing an incomplete result. As before, this probe
holds the GIL, does not promise regular pending-call/GIL scheduling while
running C-only callables, and does not implement production partial-result
semantics. A batched workload can change cache, interpreter specialization,
allocation, and GC behavior, so batching is explicit; it is not silently
applied to existing Timerit calls.

### Measurement characterization

```bash
python dev/native_timing/build.py --backend all --opt 3 --strip
python dev/native_timing/check.py
PYTHONMALLOC=debug python -X dev dev/native_timing/check.py
python dev/native_timing/quality.py --calls 65536 --rounds 9 \
    --output dev/native_timing/results-quality.json
```

Optionally pin to one allowed logical CPU with `--cpu N` (choose an idle
physical core, ideally with its SMT sibling idle). The default matrix uses
batch sizes 1, 4, 16, 64 and 256; workloads are callbacks with 0, 1, 2, 4, 8
and 64 integer increments. Each configuration executes the same total call
count per round. Workloads are randomized within backend/batch blocks, and
blocks are randomized each round. Each case receives an explicit warm-up.
JSON contains build and machine metadata, wall costs, raw-interval summary
statistics, per-call summaries, paired per-round median differences versus
empty work, paired differences versus the largest batch of the same backend,
clock-pair distributions, and a separate Python timeit reference. Use `--raw`
for all integer interval observations. Ranges are observed extrema across
rounds, not confidence intervals. Larger batches imply fewer interval samples
at the same call count. No automatic subtraction or calibration is applied.

The large-batch path is a reference for overhead amortization, not a known
true duration. `timeit` has its own Python loop and dispatch; native and Python
measurements need not converge to the same value. Do not interpret a
sub-nanosecond fractional per-call estimate as sub-nanosecond single-event
clock resolution. The difference between workload and empty callback is a
paired experimental comparison, not a correction for individual samples.

Local verification: C and optimized C passed all checks (including the debug
allocator). The complete quality matrix ran on CPython 3.13.5 with seven
rounds of 65,536 calls per configuration and CPU affinity pinned to CPU 0 on
an AMD EPYC 9V74. Rust changes remain uncompiled locally; the user must build
and validate them. No production files are changed.

Next: review measurement quality on the maintainer's machine, characterize
import overhead in fresh Python processes, then design explicit batch/adaptive
APIs and port the Python-only improvements independently of the native wheel.

## M7: fresh-interpreter import overhead

The maintainer's Rust batch-quality checks passed. On the i9-11900K,
median empty callable measurements (ns/call) for batches 1, 4, 16, 64,
256 were 30, 21, 18.81, 17.83, 17.58 in Rust and 52, 33.75, 22.50,
19.51, 17.94 in Python. The paired median gap between Rust batch 64
and batch 256 was 0.61 ns/call for empty work; for work sizes 1, 2, 4,
8, 64 it was 0.03, 0.36, -0.14, 1.31, 0.14 ns/call, respectively.
These are descriptive paired differences, not accuracy bounds or
proof of unbiased timing. Keep explicit batching; no overhead subtraction.

```bash
# No rebuild needed if the M6 extensions are already built for this Python.
python dev/native_timing/import_cost.py --rounds 31 \
    --output dev/native_timing/results-import.json
# Optional: --cpu N, --backends rust, --warmup-rounds 2
```

The benchmark launches a new isolated (`-I`) interpreter per observation,
randomizes case order within each round, checks actual module origins,
checks the extension binary hashes against the build manifests, and measures:

- Baseline interpreter launch and exit.
- Timerit package import, with no native backend loaded.
- Each standalone native extension import and first clock-pair call.
- Each native extension import after Timerit is already loaded, modeling
  the incremental cost of lazy loading.

Child import timings exclude interpreter startup and path setup. Parent
process wall timings include launch, imports, first use, output and teardown;
paired process-wall deltas are descriptive, not a replacement for child import
measurements. OS caches are not flushed. Default warmups are unrecorded fresh
processes, so this measures fresh-interpreter imports, not cold-disk latency.
The first-use probe is a clock-pair call, not an entire Timerit benchmark.
The JSON retains every observation, build metadata, affinity and quantiles.
Use `--backends c cfast` on hosts without Rust.

Local smoke test: three measured rounds, both stripped C builds, CPython
3.13.5. The median extension import after Timerit was 179.66 us for C and
184.87 us for optimized C. Parent process launch had a high measured wall cost in the
container (baseline median 617.74 ms); do not use it to infer a small native
import delta. The longer local sweep hit the tool timeout. Rust is not
installed here, and this is not a production wheel import benchmark.

### Production integration gates

1. Land the shared Python statistics optimization independently, preserving
   public list mutation, subclass/overridden statistics behavior, reset,
   output, and existing mixed foreground/background timing semantics. Keep
   an unchanged legacy reference for future benchmark comparisons.
2. Define an optional Rust backend and select/load it outside the measured
   interval. Importing Timerit or using an explicit Python backend should
   not import a native extension. Distinguish missing/unsupported native
   backends from extension initialization failures; an explicit Rust request
   should fail clearly rather than silently fall back.
3. Integrate a compatible fixed-count callable fast path first. Keep Python
   for custom timers, subclasses, unsupported arguments/state or semantics
   not yet validated; verify callback exceptions and partial results,
   interrupts, GC/displayhook restoration, reset, labels and verbose output.
4. Add explicit inline mode, then explicit batch API. Existing mixed-mode
   timing and callback counts must stay unchanged. Any adaptive batch pilot
   must be separately opt-in and document its extra calls and stopping rule.
5. Validate packaging, platform clocks, CPython versions, native ABI and
   free-threaded behavior before broad distribution. Compare import costs
   again using actual installed wheels. Keep C only as a development baseline.
