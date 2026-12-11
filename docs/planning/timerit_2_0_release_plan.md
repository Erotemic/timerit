# Timerit 2.0: optional Rust acceleration release plan

Status: active planning document; update checkboxes with evidence as work lands.

Scope: [PR #37, `dev/2.0.0` -> `main`](https://github.com/Erotemic/timerit/pull/37).
Planning snapshot: 2026-12-10 (US Eastern). Historical performance baseline:
`b090c8d07717` (Timerit 1.2.1). Remote PR head observed: `8d124004caf0574fea95c11f842cfe4ba54a3dc5`.

## 1. Release objective

Ship Timerit 2.0 as the same lightweight multiline timing library, with
substantially lower overhead for opt-in fixed-count sampling and optional
Rust acceleration. A user must be able to install and use Timerit without
Rust, a C compiler, or a native binary. The existing timing API must remain
useful on every platform where the pure Python package is supported.

### Non-negotiable constraints

- Native distribution **must use the CPython Stable ABI (`cp310-abi3`)**.
  Build against `Py_LIMITED_API=0x030A0000`; do not distribute per-minor CPython
  binaries or relabel a full-API extension as abi3. ABI3 is not an OS or libc
  compatibility guarantee.
- Keep the small dependency-free `no_std` Rust kernel, with the minimal C
  registration/FFI shim. C/Cfast are experimental comparators, not additional
  production backends. Do not add a Rust dependency to normal Python installs.
- Preserve the legacy `Timer`, `Timerit.call()`, `for timer in ti`, callable
  module, custom clocks/timers/statistics, adaptive-duration and implicit/mixed
  timing behavior. Existing calls do not load the native backend.
- Explicitly opted-in sampling may use deferred bookkeeping; Python and Rust
  implementations must obey the same documented contract. No silent batching,
  callback retries, calibration calls, or overhead subtraction.
- Treat measurement quality, wall-clock benchmarking throughput, import cost,
  binary size, and correctness as distinct objectives.
- The release gate is an audited **installed wheel**, not a successful source
  checkout test, copied probe extension, filename suffix, or passing fallback.

### Proposed scope decisions (maintainer review required)

- Keep the two existing experimental methods, `sample_call()` and
  `sample_inline()`, subject to the API review in M2. Do not replace the
  legacy iterator with a deferred implementation or add a third timing API.
- Publish one project/version with a universal pure Python wheel, platform
  ABI3 wheels, and one sdist. Prefer a native wheel when compatible, while
  providing a documented way to install the pure wheel and always allowing
  `backend='python'`. Default sdist build is pure Python; native builds from
  source are an explicit build option. No separate accelerator distribution
  unless a concrete packaging limitation requires reconsidering this design.
- Minimum native release target: GIL-enabled Linux x86-64 CPython. Recommended
  additional targets: Linux aarch64, macOS arm64/x86-64 and Windows x86-64.
  Confirm the exact 2.0 matrix in M0. Do not block a sound Linux release on a
  port if the maintainer explicitly defers that port and documents fallback.
- Explicit fixed-size batching is sufficient for 2.0. Adaptive calibration,
  native legacy iteration, native free-threaded Python and more aggressive
  optimization are follow-ups unless a demonstrated release-blocking need
  emerges. No arbitrary auto-backend sample-count threshold.

## 2. Where we are

This plan consolidates the original source archive, the cumulative development
and production overlays through the ABI3 patch, the maintainer's benchmark
runs, and the observed PR state. See `dev/native_timing/PRODUCTION.md` in the
cumulative overlays for the historical implementation stages. It is useful
history, not the authoritative remaining-work checklist.

| Area | Evidence / status |
| --- | --- |
| Baseline and C/Cfast/Rust experiments | Completed on Linux x86-64, Python 3.13; stripped Rust O3 competitive with both C variants. |
| Packed callable samples, native finalization, inline sampler | Prototypes implemented and measured; production adapters implemented. |
| Pure Python optimization | Applied and benchmarked; shared statistics, singleton groups, conversion and no-argument dispatch improvements. |
| Callable and scoped inline APIs | Applied and benchmarked on toothbrush with Python and Rust. |
| Batching and measurement quality | Explicit batches implemented; first quality sweep complete. |
| Lazy native loading and initial hardening | Implemented; maintainer reported hardening worked. Not a complete FFI safety audit. |
| Limited API conversion | ABI3 overlay delivered; C reference compiled and passed local tests. Application, Rust build, binary audit and cross-version runtime evidence not yet confirmed. |
| Native source integration | PR #37 contains Python code/tests but did not list native sources or build tooling among changed files at the observed head. Reconcile local branch before proceeding. |
| Packaging and version | Observed PR still uses setuptools `build_meta`, xcookie `purepy`, Python >=3.10, version 1.2.1, and no production native wheel infrastructure. |
| Full release verification | Outstanding. Earlier local tests used C in place of Rust and did not run all doctests because xdoctest was unavailable. |

The latest cumulative overlay has a concrete integration mismatch to resolve:
`dev/native_timing/build.py` and `layout.h` permit Linux x86-64/aarch64, but
`timerit/_sampling.py::_supports_native()` and `install_native.py` restrict
runtime installation to x86-64. The former is not evidence that aarch64 works.
The extension's private markers are `SAMPLING_ABI=2` and
`LIMITED_API=0x030A0000`; these markers describe internal compatibility and
must not be mistaken for independent Stable ABI verification.

### 2.1 Retained performance evidence

The numbers below are from maintainer runs on toothbrush (Intel i9-11900K,
GIL-enabled CPython 3.13.13, Linux x86-64) **before the ABI3 conversion**.
They establish the direction and magnitude of improvements, not release
wheel performance claims. Wall costs exclude construction/printing unless
otherwise specified. Different experiment stages are separate runs.

| Experiment | Legacy / Python | Rust | Interpretation |
| --- | ---: | ---: | --- |
| Production Python `call()`, 20k samples, bestof=3 | 1073.64 -> 854.94 ns | n/a | 1.26x with no native dependency |
| Production Python inline, 20k, bestof=3 | 1038.13 -> 814.83 ns | n/a | 1.27x |
| Production Python statistics recording, 20k, bestof=1 | 629.40 -> 72.90 ns | n/a | 8.63x, amortized per sample |
| Production callable, 10 samples, bestof=3 | legacy 1350.1 / Python 817.4 ns | 666.9 ns | 2.02x vs optimized legacy, warm backend |
| Production inline, 20k, bestof=3 | legacy 790.08 / Python 417.28 ns | 130.08 ns | 6.07x vs optimized legacy, warm backend |
| Production inline, 10 samples, bestof=3 | legacy 1283.7 / Python 1134.5 ns | 850.9 ns | 1.51x, warm backend |
| Production inline measured empty interval, 20k | legacy 111 / Python 75 ns | 28 ns | timing floor, not wall cost |
| Quality sweep, empty callable, batch=1 | 52 ns/call | 30 ns/call | single-call timing floor |
| Quality sweep, empty callable, batch=64 | 19.51 ns/call | 17.83 ns/call | amortized measured batch duration |
| Quality sweep, empty callable, batch=256 | 17.94 ns/call | 17.58 ns/call | large-batch reference, not ground truth |
| Fresh-interpreter incremental import | Timerit alone 1153 us | Rust after Timerit 338 us | first-use median 339 us; P10-P90 import 176-569 us |
| Stripped native experimental extension | C/Cfast 23432 bytes | 23320 bytes | full-API development build, not ABI3 wheel size |

The Rust empty-inline 20k run had eight wall-cost rounds at 121.9-145.4 ns
and one at 960.7 ns, with the latter's median measured interval still 28 ns.
Do not discard this observation or assign it a cause without evidence. Import
subprocess timings were also highly variable. Use directly instrumented
imports, randomized repeated comparisons and reported dispersion.

Important evidence gaps: no confirmed final ABI3 Rust benchmark yet; the
maintainer's production callable result supplied here has ten samples, not
20k; no installed-wheel performance measurements. Re-run those cases in M6.

## 3. Critical path and milestone order

Checkboxes mean **remaining** work, even if a related prototype exists.
Close each milestone with a commit/artifact and a reproducible verification
record (commands, environment, commit, results). Do not mark a task done
based on a plan, a mock backend or local C test alone.

| ID | Workstream | Depends on | Completion evidence |
| --- | --- | --- | --- |
| M0 | Reconcile branch, archive evidence, choose release matrix | none | Tracked sources, reviewed scope and baseline manifest |
| M1 | Real Rust ABI3 verification and native source consolidation | M0 | Audited development binary and same-binary version matrix |
| M2 | Freeze public contract and fix compatibility gaps | M0 | Approved API, tests and documentation of semantics |
| M3 | Native safety audit, platform ports and capability gating | M1, M2 | Safety review and per-target runtime results |
| M4 | Reproducible pure and ABI3 wheel packaging | M1, M3 | Clean builds and inspected repaired wheels |
| M5 | CI, installation matrix, release artifact gates | M4 | Every claimed configuration tested against actual artifacts |
| M6 | Installed-wheel performance and measurement quality | M4, M5 | Archived raw results and release performance report |
| M7 | Documentation, release candidate, release and handoff | M2, M5, M6 | Reviewed PR, release checklist, verified publication |

M1 and M2 can proceed in parallel. Packaging scaffolding may start earlier,
but publishing a native artifact is blocked by M1-M6. Do not restart research
from scratch; the existing experiments are the baseline for regressions.

## 4. Milestones

### M0 - Reconcile the branch and preserve the experiments

- [ ] Check `git status`, PR #37 head/diff, local commits and untracked/ignored
  files. Confirm which overlays were actually applied; do not blindly reapply
  old archives. Compare the tracked code with the latest ABI3 overlay, including
  the ABI markers and Limited API checks.
- [ ] Track the native source files, build scripts, protocol tests and
  reproducible benchmark harnesses. Archive prior experiment variants/results
  with provenance rather than ship multiple near-identical implementations.
  Do not add `build/`, copied `.so`/`.pyd`, Python caches, generated local
  layout artifacts, unrelated secrets, key material or local environments.
- [ ] Review `timerit/core.py`, `timerit/_sampling.py`, `tests/test_sampling.py`,
  `tests/test_python_optimization.py`, and the native overlay history against
  the current branch. Keep stage-1 pure Python optimization independent of the
  native packaging work. Keep unrelated CI credential changes separate from
  this release work where practical; do not expose or copy secret material.
- [ ] Preserve the original `b090c8d07717` benchmark baseline and all available
  raw JSON/text results. Suggested location: a versioned compact benchmark
  manifest and summaries under `dev/native_timing/` or `docs/benchmarks/`,
  with large raw artifacts in a dedicated data archive/release asset. Record
  missing files explicitly rather than reconstructing raw data from tables.
- [ ] Inventory expected CPython versions, architectures, libc/platform floors
  and Python-only fallback configurations. Approve the M3 release matrix and
  any explicitly deferred ports. Record the pure-vs-native distribution choice.
- [ ] Identify xcookie-generated packaging/workflow files and their ownership;
  choose how to regenerate without deleting the native build/test integration.

Exit: a clean checkout of the branch contains the sources and harnesses needed
for the next steps; the scope decision and evidence inventory are recorded.

### M1 - Establish the real ABI3 Rust build

- [ ] Apply/reconcile the delivered ABI3 patch, including
  `dev/native_timing/{layout.h,module.c,build.py,install_native.py}` and the
  production loader/tests. Archive old version-specific binaries outside the
  import path; CPython can prefer them over the intended abi3 extension.
- [ ] Build the actual Rust kernel using Python 3.10 headers and a pinned,
  documented toolchain. Keep `-O3` as the initial baseline, `no_std`, abort-on-
  panic policy, section GC, hidden internal symbols and stripped release
  artifacts. Require the Limited API at compilation, not only in the filename.
- [ ] Verify the compiled C shim and all Rust `extern` signatures against the
  3.10 Stable ABI. Check generated layout/alignment for our own extension
  structs and the Stable ABI object prefix on each target; do not read opaque
  CPython internals or assume host offsets during cross-compilation. Audit
  undefined/exported symbols and linked dependencies. A leading `_Py_` is
  not by itself a violation (e.g. public `Py_None` can refer to a Stable ABI
  data symbol); verify membership and minimum version against the ABI list.
- [ ] Run strict `abi3audit` on the **actual Rust** `.abi3.so`. Fix all failures;
  do not relax the audit or raise the ABI floor simply to hide a dependency.
- [ ] Run the development protocol tests and native-required Python tests on
  the *same* binary across every claimed CPython minor version (3.10-3.15 are
  listed in current metadata). Use release versions where available, explicitly
  label any prerelease coverage and require verification on released versions
  before claiming support. Run debug allocator tests and preserve hashes.
- [ ] Promote the production Rust implementation into a single tracked
  location (suggest `native/` with `kernel.rs`, the C registration/shim and
  target-specific layout/clock code). Have dev harnesses use the production
  source, not another independently maintained copy. Keep the C comparison
  source under `dev/native_timing/`. Move or remove probe-only `ProbeTimer`,
  clock-pair and diagnostic exports from the shipped surface if not needed;
  retain benchmarks as development code. Decide final private module name
  (currently `timerit._timerit_probe_rust`) and version the private protocol.
- [ ] Re-run the audit and runtime matrix after the move. Confirm the loader
  recognizes the exact production binary, rejects wrong markers, and does
  not import it on ordinary Python paths.

Current development commands (run before moving files; update paths in the
new build system, not the intent of these checks):

```bash
# From repository root; first archive any old full-API build/install artifacts.
uv run --no-project --python 3.10 python dev/native_timing/build.py \
    --backend rust --opt 3 --strip
uvx abi3audit --strict --assume-minimum-abi3 3.10 \
    dev/native_timing/build/_timerit_probe_rust.abi3.so
python dev/native_timing/install_native.py
sha256sum dev/native_timing/build/_timerit_probe_rust.abi3.so \
    timerit/_timerit_probe_rust.abi3.so

# Do not rebuild between these tests. Adjust prerelease selection explicitly.
for ver in 3.10 3.11 3.12 3.13 3.14 3.15; do
    uv run --no-project --python "$ver" python \
        dev/native_timing/check.py --backends rust || exit 1
    TIMERIT_REQUIRE_RUST=1 uv run --no-project --python "$ver" \
        --with pytest --with xdoctest python -m pytest tests/test_sampling.py || exit 1
done
PYTHONMALLOC=debug TIMERIT_REQUIRE_RUST=1 python -X dev -m pytest tests/test_sampling.py
```

Use the project's actual test dependencies for the full suite (not just the
minimal dependencies shown for `test_sampling.py`). No copied binary belongs
in Git. Record the compiler, target, ABI floor, build flags and binary hash.

Exit: a genuine Rust ABI3 binary, zero audit violations, same binary hash
across the version tests, and the tracked production source/build location.

### M2 - Freeze the Python-facing API and semantic contract

The existing additions are experimental, so review them before freezing 2.0.
Candidate usage (already implemented; no new signatures implied):

```python
from timerit import Timerit

# Historical usage remains valid and does not load native code.
ti = Timerit(num=1000).call(func)

# Fixed-count callable sampling, opt into deferred bookkeeping.
ti = Timerit(num=1000).sample_call(func, backend='auto')

# Explicit batching: 1000 measured intervals, exactly 64000 calls.
ti = Timerit(num=1000).sample_call(func, batch=64, backend='rust')
seconds_per_call = ti.mean() / 64

# Explicit multiline timing with deterministic scope cleanup.
ti = Timerit(num=1000)
with ti.sample_inline(backend='auto') as sampler:
    for timer in sampler:
        # Untimed setup is allowed here.
        with timer:
            do_work()
        # Untimed cleanup is allowed here.
ti.print()
```

- [ ] Review the two method names/signatures, argument forwarding, type hints
  and docs; approve or revise before release. Avoid duplicating legacy methods
  purely to select an implementation. If a shorter inline spelling is desired,
  demonstrate equivalent scope cleanup and acceptable overhead first. Keep
  the yielded native sampler's contract distinct from the full legacy Timer.
- [ ] Freeze backend behavior: `python` never probes native code; `rust`
  requires compatible acceleration or raises an informative error; `auto`
  prefers Rust only when supported/present and falls back for an absent or
  unsupported backend. Broken/incompatible binaries raise clearly rather than
  silently replaying the workload or hiding an install error. Cache outcome
  per interpreter; document restart after replacing a binary. Review whether
  a lightweight lazy availability/selected-backend diagnostic is warranted;
  it must not load Rust during `import timerit`.
- [ ] Freeze fixed-count validation: positive integer `num`, `bestof`, `batch`;
  reject overflow and unsupported custom timers/subclasses/statistics before
  executing user code. Preserve adaptive `num=None` in legacy mode. Review
  whether arbitrary kwargs are easier via a future API; current `args` tuple
  and `kwargs` mapping avoid conflicts with backend/batch option names. No
  changes to legacy argument forwarding. Account for partial binding dispatch
  in the timed interval.
- [ ] Define and test units: `num` and `n_loops` count intervals, `batch` counts
  calls per interval, `times` is the mutable list of interval seconds,
  `total_time` is the sequential sum, `bestof` groups adjacent intervals
  (including the final partial group), and population standard deviation and
  existing report semantics are unchanged. For batches, report actual interval
  seconds and document division by batch for per-call estimates. Decide whether
  to expose batch metadata or a per-call reporting helper; do not silently
  renormalize `times` or conflate batch averages with individual durations.
- [ ] Freeze publication and exception semantics: prior state visible until
  success, replace times/count/total and update current label's measures;
  preserve other labels; no partial results on callback/clock/session errors,
  no rollback of user side effects. Distinguish errors while finalizing from
  errors in printing after publication. Test failures during reporting and
  document precise transaction guarantees; do not claim atomicity under every
  allocation failure if the implementation cannot provide it.
- [ ] Freeze inline protocol: exactly one successful `with timer:` per issued
  iteration, no implicit timing, single-use sampler, invalid after outer
  scope exit. Normal incomplete exit raises, escaping exceptions propagate,
  even caught inner-context exceptions abort sampling; complete successful
  scope publishes exactly `num` intervals. Review early-break/return behavior
  for usability; if changed, update both backends/tests together.
- [ ] Define concurrency and mutation limits: no same-instance reset or
  reentry while sampling, no direct mutation/reuse of active instance, scope
  stays on the entering thread, independent same-thread nesting allowed;
  cross-thread overlap rejected. GC/displayhook have shared state; do not
  imply that the opt-in lock makes legacy APIs, async overlap, or arbitrary
  user mutation thread-safe. Test supported and rejected cases.
- [ ] Run full existing tests, xdoctests, typing/lint and focused regressions
  for custom timer/statistics dispatch, live/partial legacy state, mixed mode,
  adaptive duration, formatting, displayhook/GC restoration and exceptions.
  Compare deterministic scripted samples against the legacy statistical
  formulas; do not compare separate clock readings for exact equality.

Exit: approved documented API and behavior, no unexpected legacy breakage,
backend parity tests, and all public docs/examples match the implementation.

### M3 - Native safety and target support

- [ ] Review each unsafe Rust FFI call, C ownership transfer, allocation and
  cleanup path; record invariants in the code/review. In particular, verify
  new/borrowed/stolen references and heap-type deallocation, refcounts under
  errors, list/tuple item insertion failure, uninitialized private byte buffers,
  unaligned reads/writes, and exact snapshot length/capacity bounds. Ensure no
  uninitialized bytes escape and no borrowed pointer survives a callback that
  can invalidate it. Audit heap type mutability and type-instance reference
  cycles; use immutable types or appropriate GC handling if needed.
- [ ] Check size arithmetic (n*8, n*batch, counts, pointer offsets, Py_ssize_t),
  clock failure and signed nanosecond range; check error indicators on all
  fallible CPython API calls. Rust panic must never unwind across C; remove
  reachable panic/abort paths for invalid inputs. Keep low-cost local checks
  and safe construction; do not add a repeated expensive validation pass in
  every sample. Test zero/negative/huge counts and deterministic failure paths.
- [ ] Test exact callback counts, argument/error identity, reference lifetime
  and destructor side effects, reentry, signals/KeyboardInterrupt, long
  batches, invalid sampler transitions, retained references after close,
  cross-thread ownership and nested sessions. Validate signal checks and GIL
  assumptions; no promise of thread fairness during a native batch. Exercise
  real Rust with debug allocator, repeated stress runs, and sanitizer/leak
  checks where supported. Do not count C-only testing as Rust verification.
- [ ] Decide subinterpreter support before publishing. Current extension uses
  single-phase module init and is not verified in subinterpreters. Audit
  interpreter-local state and teardown/reimport, or reliably reject unsupported
  subinterpreters before native execution without depending on unstable APIs.
  If safe restriction cannot be established, fix the module lifetime design.
  Direct imports of the private extension must not bypass safety invariants.
- [ ] Keep unsupported CPython configurations gated independently by the
  build and loader: free-threaded builds even when their GIL is temporarily
  enabled, non-CPython runtimes, unsupported architecture/width/trace-refs.
  Verify pure Python fallback on unsupported runtimes; explicit Rust request
  must fail clearly. Do not claim native free-threaded support from abi3.
- [ ] Port only the approved M0 targets. Centralize target capability and clock
  choices; avoid maintaining separate production timing algorithms. Retain
  monotonic integer-nanosecond intervals and the same boundary semantics.

Proposed target matrix (record exact approved platform tags/floors in M0/M4):

| Target | Current evidence | Work to qualify |
| --- | --- | --- |
| Linux x86-64, glibc | Development backend tested pre-ABI3 | ABI3 verification, manylinux baseline and repair, wheel tests |
| Linux aarch64, glibc | Build helper permits it; runtime gate rejects | Real target layout, clock/FFI and runtime validation; manylinux wheel |
| Linux musl x86-64/aarch64 | Not verified | Separate musllinux qualification; defer explicitly if not in scope |
| macOS arm64/x86-64 | Not implemented | Monotonic clock conversion, deployment target, Mach-O linkage/export rules, real target tests |
| Windows x86-64 | Not implemented | QPC-based clock with checked frequency/scaling, LLP64 types/layout, stable `python3.dll` import library, `.pyd` and wheel checks |
| Windows arm64 / other targets | Not verified | Pure Python until explicitly qualified |
| PyPy, free-threaded CPython, 32-bit, other unsupported configurations | Native disabled | Pure Python install/use, graceful unsupported-backend diagnostics |

For each port, verify clock ABI, monotonicity, representable timestamps,
integer arithmetic, layout and symbol dependencies. The current POSIX layout
generator assumes LP64 and executes a target binary; do not reuse Linux
assumptions on Windows or run a host layout generator for a different target.
Use native builders or a cross-build method that obtains actual target
constants. Use platform-specific linker/strip options without adding runtime
frameworks unnecessarily. A portable clock shim is acceptable if its cost
and ownership are tested.

Exit: documented FFI invariants, native-required safety tests on each supported
target, known unsupported configurations gated, no unresolved safety-critical
issue. Deferred ports have explicit fallback and release notes.

### M4 - Build and package real release artifacts

- [ ] Choose the smallest maintainable integration with current setuptools
  packaging. A supported extension/build hook that compiles the C registration
  and Rust object is the preferred starting point; retain no_std and direct
  rustc unless another approach solves a demonstrated problem. Keep a single
  source of version/metadata and one documented native-build entry point. Do
  not add a heavyweight runtime dependency or require PyO3 simply to tag wheels.
- [ ] Implement explicit pure/native build modes using documented PEP 517 build
  settings (choose final spelling during implementation). Default sdist and
  pure wheel build must succeed in an isolated environment without rustc or a
  C compiler, and never opportunistically compile based on local PATH. An
  explicitly requested native build fails loudly if its toolchain/platform
  is unavailable. No silent fallback in a requested native build.
- [ ] Build one universal `py3-none-any` wheel and one sdist, with metadata
  `Requires-Python >=3.10`; both support pure Python. Include native source,
  build scripts, license and required headers in the sdist; include the final
  private Rust extension in native wheels only. Keep benchmarks, intermediate
  files, comparator binaries and build manifests with local paths out of the
  installed package unless intentionally needed. Check `MANIFEST.in`, package
  data, discovery, `py.typed`, licenses and version extraction. No checkout
  binary leakage into the pure wheel, sdist or native build output.
- [ ] Build one native wheel per approved platform/architecture/libc target,
  with the **`cp310-abi3`** Python/ABI tag. Configure the backend's Limited API
  extension and wheel tagging correctly; do not merely rename a wheel.
  Compile with the 3.10 API floor even on later build interpreters. On Windows
  ensure `python3.dll` rather than a versioned Python DLL; allow the proper
  platform extension suffix. Confirm the wheel's internal `WHEEL` tags and
  `Root-Is-Purelib` metadata, `RECORD`, filename, version and `METADATA` agree.
- [ ] Use appropriate platform build/repair tooling for each target (e.g.
  manylinux/musllinux container plus auditwheel, macOS deployment target plus
  delocate, Windows dependency inspection/repair where necessary). Build for
  conservative CPU baselines, no `-march=native`; inspect actual dependencies
  and platform floors, audit after any repair. Avoid bundling unnecessary
  libraries; do not claim universal Linux compatibility from a local Ubuntu
  build. Decide and document the exact supported libc/OS floors.
- [ ] Run `twine check`, strict ABI3 audit on every finished native wheel and
  platform dependency/tag inspection. Audit the extension contents as well as
  tags; if a tool cannot audit a platform, provide equivalent symbol/minimum
  API evidence and document the limitation before release, not a silent skip.
  Check no per-minor ABI wheels are produced. Record uncompressed extension and
  compressed wheel sizes, section sizes, exports/imports and dependencies.
- [ ] Confirm resolver and installation behavior using a wheelhouse containing
  pure and native artifacts at the same version. Compatible CPython selects
  native; unsupported runtime/platform selects pure; sdist installs pure by
  default. Test explicit pure wheel selection (e.g. installing its exact
  artifact) on a native-compatible system and `backend='python'` on a native
  install. Verify both wheels expose identical Python API and metadata.
- [ ] Make the build reproducible from a clean source checkout and from the
  sdist; pin/document toolchains and build dependencies, record target/flags,
  hash the final artifacts. Repeated builds should be reproducible where
  practical; record any remaining nondeterminism. Keep the release build and
  dev benchmark build from diverging in kernel code.

Exit: clean build without Rust, explicit native build, correctly tagged and
fully audited repaired native artifacts, pure wheel and source distribution,
verified resolver behavior, artifact manifest. No native source checkout copy
script is required for an end user.

### M5 - CI and installed-artifact tests

The observed PR uses xcookie-generated PurePyCI and pure wheel/sdist jobs.
Extend rather than replace the supported pure Python test matrix. Update
xcookie configuration or maintain explicit native workflow integration with
an ownership/regeneration strategy. Ensure rerunning xcookie does not undo
ABI3 flags, artifact tests or release gates.

- [ ] Build and test the pure wheel/sdist in clean environments, with no native
  artifact and no compiler/Rust. Keep tests for minimum and maximum claimed
  CPython versions, relevant intermediate versions, Windows/macOS/Linux and
  PyPy where supported; add a pure fallback check for free-threaded CPython.
  Check `import timerit` and legacy operation do not import `_sampling` or the
  extension, and forcing Python does not probe the extension. Full pytest,
  xdoctest, lint, typing and docs build must pass; document actual exclusions.
- [ ] Build ABI3 wheels **once per target**, not once per Python minor, and
  upload immutable artifacts. Record SHA256, tags, compiler and audit outputs.
  Downstream jobs download the exact same repaired wheel for each supported
  CPython 3.10-3.15 version (as claimed), verify hash and install it without
  compilation. Test in a clean environment outside the source checkout, with
  `PYTHONPATH`/editable installs/stale binaries excluded. Test scripts may
  need changes to avoid inserting the checkout into `sys.path`.
- [ ] In each native job require `TIMERIT_REQUIRE_RUST=1` or an equivalent
  hard assertion, verify the imported extension path lies in the installed
  wheel and its internal ABI markers match. Verify the resolved backend is
  actually Rust. Run full suite, native protocol tests, parity tests and
  representative stress/error paths on real Rust. Add debug allocator jobs
  at least at the minimum and newest supported versions for each native target.
  A skipped native fixture or fallback is a failure in a native-required job.
- [ ] Test missing, broken and incompatible backend behavior without loading
  unsafe binaries; test artifact selection using wheel tags and unsupported
  platforms/interpreters. Test `auto`, forced Rust and forced Python on native
  and pure installs. Verify sdist build isolation and explicitly requested
  source native builds; verify no accidental native modules in pure artifacts.
- [ ] Add build/test/release artifact manifests and fail release publication
  unless all required wheel audits and installed tests pass for the **same
  artifacts** that will be published. Require exact artifact identity after
  repair and before upload; no rebuilding in the publishing job. Allow only
  explicitly marked optional prerelease/port jobs to be non-blocking. Keep
  existing release/GPG infrastructure, avoid unrelated credential changes,
  and do not publish from untrusted pull-request contexts.

Exit: the approved matrix is green for the actual release candidate wheels,
full pure Python tests are green, every native-required job exercised Rust,
reproducible manifests and failure conditions are enforced by CI.

### M6 - Performance, startup cost, measurement quality and release evidence

Performance tests are comparative experiments, not flaky absolute-time unit
assertions. Keep the historical baseline immutable. Use production API
benchmarks, not solely raw kernel timing; distinguish historical original,
optimized legacy, Python deferred and Rust deferred paths. Compare equivalent
workloads and state/report requirements. The initial data supports the design;
no need for another unconstrained C-versus-Rust optimization campaign.

- [ ] Retain/re-run the current harnesses. Capture the full JSON, not just
  stdout summaries; include commit, exact wheel/binary hash, Python version,
  OS, hardware, toolchain, optimization flags, affinity, sample count, bestof,
  workload, batch, rounds, seed, warm-up, GC policy, and per-round dispersion.
  For release claims use installed-wheel harnesses that do not accidentally
  import the source tree. Record fresh-interpreter import separately from
  subprocess startup and steady state; measure first use in actual public API.
- [ ] Run historical Python comparison against `b090c8d07717`, plus production
  callable and inline paths on the release build. Use 10, 100, 1000 and 20000
  samples, bestof 1/3/32, work 0/1/8/64, and a representative heavier workload.
  Keep `timeit` and raw Python timestamps as controls, not absolute ground
  truth. Compare with and without reporting/printing, custom arguments,
  explicit vs implicit legacy timing, and callable vs multiline separately.
  Measure peak memory/allocations for large sample counts, since the native
  path allocates an integer buffer and final Python list.
- [ ] Repeat batching study at batch sizes 1/4/16/64/256 with fixed total call
  counts, paired randomized rounds and controlled representative workloads.
  Report measured interval/call distributions, wall cost and paired workload
  differences. Test sensitivity to nanosecond-scale changes, clock overhead,
  quantization, variance and bestof grouping. Use the large-batch reference as
  reference only; callable dispatch, specialization, cache state and repeated
  execution can change the measurements. Do not silently subtract an empty
  measurement or claim an absolute accuracy guarantee.
- [ ] Repeat import/binary size study on installed pure and native wheels.
  Include `import timerit`, first use of `sample_call`/`sample_inline`, native
  incremental load, already-loaded backend, forced Python and absent backend.
  Compute break-even from *final* paired measured costs (one-time import /
  per-sample saving) and report range; quality may justify loading native for
  short microbenchmarks even without wall-time savings. No fixed automatic
  threshold unless justified and explicitly approved.
- [ ] Record results on each released platform; Linux toothbrush is the main
  historical comparison machine, but no extrapolation to untested targets.
  Use pinned affinity/quiet controlled repeats where feasible; keep outliers
  and report both distributions and robust central estimates. Compare wheel
  size and native section sizes; investigate extra dependencies or large size
  increases. Keep `-O3` unless evidence favors a smaller/faster choice.

Current development reproduction examples (before promotion of source paths):

```bash
python dev/native_timing/production_python.py --samples 20000 --rounds 9
python dev/native_timing/production_python.py --samples 10 --rounds 31 \
    --output dev/native_timing/results-production-python-small.json
python dev/native_timing/production_sampling.py --backends python rust \
    --samples 20000 --rounds 9 --bestof 1 3 32
python dev/native_timing/production_sampling.py --backends python rust \
    --samples 10 --rounds 31 --bestof 1 3 32 \
    --output dev/native_timing/results-production-sampling-small.json
python dev/native_timing/production_inline.py --backends python rust \
    --samples 20000 --rounds 9 --bestof 1 3 32
python dev/native_timing/production_inline.py --backends python rust \
    --samples 10 --rounds 31 --bestof 1 3 32 \
    --output dev/native_timing/results-production-inline-small.json
python dev/native_timing/quality.py --backends rust --calls 65536 --rounds 9
python dev/native_timing/import_cost.py --backends rust --rounds 31
```

Add the intermediate sample-count and heavy-workload sweeps to the final
harness; archive each output under a distinct filename. The existing quality
and import-cost harnesses are development-probe measurements; adapt them to
exercise installed release artifacts. The historical Python harness requires
Git access to the baseline. Keep the original comparison unmodified or record
any intentional change in methodology.

Proposed release performance acceptance criteria (maintainer review, not
claims already established for the ABI3 build): on the reference machine and
matched conditions, preserve the stage-1 Python improvement; for 20k empty
samples at bestof=3, aim for at least 3x native speedup over optimized legacy
and 1.5x over Python deferred in each callable/inline path. Aim for native
empty measured floor no more than half the legacy floor. No added native
import on plain import/legacy paths. Investigate any repeatable >15% regression
from the comparable prior implementation and explain/approve exceptions;
compare small-session and cold-first-use results separately. Treat a Linux
stripped extension exceeding 64 KiB as a review trigger, not a portable limit
or a reason to remove safety checks. Record actual results even if goals are
missed; either fix or explicitly accept justified regressions. No unstable
nanosecond thresholds in routine shared-runner CI.

Exit: archived release candidate benchmark report, measurable benefit for both
callable and multiline timing, reproducible import and size evidence, and
measurement limitations clearly stated. No claims based only on a prototype.

### M7 - Documentation, release candidate and publication

- [ ] Update README, Sphinx API docs and examples with installation and backend
  selection, pure fallback, support matrix, lazy import tradeoff, batch units,
  fixed-count/scoped semantics, custom timers/legacy paths, error and concurrency
  limits. Show a multiline example first: this is Timerit's central use case.
  Explain when to use `call` vs `sample_call`, original iteration vs
  `sample_inline`, and what to do if Rust is missing/broken. Document an exact
  verified command to install the pure wheel and an opt-in native source build.
- [ ] Document development setup: build/clean/audit/test commands, no_std/C shim
  rationale, Stable ABI floor, supported platforms, regeneration/xcookie
  behavior, benchmarking instructions, and how to add a native target safely.
  Keep public docs free of development-only probe details. Link the performance
  report with hardware/version/methodology and avoid claiming every workload
  gets the empty-loop speedup.
- [ ] Review backwards compatibility and migration. Update changelog with
  actual additions, pure Python changes, optional native acceleration, limits
  and any intentional behavior changes; document why 2.0 is warranted.
  Update `timerit.__version__` (observed PR still 1.2.1), metadata/classifiers,
  docs and release tags consistently. Keep project name and dependency-free
  runtime. Publish only the approved support matrix.
- [ ] Produce a 2.0 release candidate from a clean commit. Build all intended
  artifacts, run M4-M6 gates, install in fresh environments as a user would,
  run README examples and full docs build. Inspect PR diff for generated
  artifacts, secret material, unrelated changes and stale experimental code.
  Confirm CI regeneration and signing/release process. Review final API and
  evidence with maintainer; resolve all release-blocking issues.
- [ ] Build/verify final 2.0.0 artifacts once (repeat audit/install checks if
  the final version changes the artifacts). Merge/tag/release using the
  existing authorized publishing workflow, upload exactly the verified wheel/
  sdist hashes, and confirm PyPI metadata/resolution and smoke tests from the
  published artifacts on native and pure configurations. Record release
  commit, artifact hashes, tests and limitations. Do not silently publish a
  per-version binary or an untested platform wheel to fill a gap.
- [ ] Close this plan with final evidence links and unresolved deferred tasks.
  Keep a rollback policy: if a native wheel is broken, use forced Python or
  explicit pure-wheel install as documented workaround; fix forward with a
  new patch release (yank a broken artifact/version as appropriate rather
  than replace published files). Preserve a working Python-only path.

Exit: Timerit 2.0.0 is published, tested from PyPI, and the evidence/known
limitations are recorded. If a release is blocked, stop at the candidate
rather than weakening ABI3 or correctness requirements.

## 5. Explicit non-goals / post-2.0 backlog

These are not required to make optional Rust acceleration useful. Move a task
into the release scope only with a specific justification and acceptance gate.

- [ ] Opt-in adaptive callable calibration: define target interval/budget,
  hard caps and callback counts, include or disclose calibration work, and
  handle expensive/stateful callbacks, exceptions and GC policy. Do not run
  hidden extra calls for existing fixed-count APIs. For multiline timing,
  automatic repetitions cannot be inserted transparently; design separately.
- [ ] Shorter scoped inline spelling or constructor backend/mode convenience
  after public API feedback; no second divergent implementation of Timerit.
- [ ] Native support for legacy mixed/implicit timing, custom clocks/statistics,
  adaptive duration, live progress/state or arbitrary subclasses, only if
  semantics and performance justify the additional complexity.
- [ ] Further native argument dispatch optimization, packing/finalizer
  optimization or binary size reduction only after installed evidence shows
  a meaningful remaining bottleneck. Keep safety checks. Do not ship Cfast as
  a third backend for a few nanoseconds of noisy difference.
- [ ] Native free-threaded support, additional ports, further subinterpreter
  capability beyond the safety contract, and broader measurement science.
- [ ] Additional competitor benchmark suite if useful: stdlib timeit is the
  required control; separately compare tools such as pyperf/pytest-benchmark
  where equivalent workloads and reporting semantics can be defined. Do not
  compare single measurements to batched estimates as though identical.

## 6. Final release gate (all applicable items required)

- [ ] M0: sources, provenance, target matrix and deferred scope approved.
- [ ] M1: real Rust Limited API build; strict ABI3 audit; identical binary
  tested on every claimed CPython minor version.
- [ ] M2: API/semantics approved, legacy compatibility and full tests verified.
- [ ] M3: safety review complete, no unresolved safety-critical issue, only
  qualified target configurations enabled.
- [ ] M4: pure wheel, sdist and correctly tagged `cp310-abi3` native wheels
  built, repaired and audited; no compiler required for pure installation.
- [ ] M5: exact installed-artifact CI matrix passes, no native test fallback;
  release job consumes verified artifacts.
- [ ] M6: actual installed release build benchmarks and import/size evidence
  archived; performance exceptions reviewed and measurement claims bounded.
- [ ] M7: docs, version, changelog, release candidate and maintainer approval;
  publication and post-release smoke tests complete.

Release blockers are ABI violations, unsafe native execution, installation or
fallback failure, incorrect callback counts/state/statistics, unintentional
legacy breakage, unsupported wheel tags, missing required CI evidence, or
unapproved performance regressions. More optimization is not itself a blocker.

## 7. References and evidence locations

- PR: https://github.com/Erotemic/timerit/pull/37
- Observed packaging: https://github.com/Erotemic/timerit/blob/8d124004caf0574fea95c11f842cfe4ba54a3dc5/pyproject.toml
- Historical baseline: https://github.com/Erotemic/timerit/tree/b090c8d07717
- Current development history and commands: `dev/native_timing/PRODUCTION.md`
  (from the cumulative overlays; reconcile into Git in M0).
- Existing test targets: `tests/test_python_optimization.py`,
  `tests/test_sampling.py`, `dev/native_timing/check.py`.
- Historical result names to locate/archive (not asserted to be tracked):
  `results-O3.json`, `results-Os.json`, `results-Oz.json`,
  `results-packed-O3.json`, `results-stats-O3.json`,
  `results-stats-bestof1.json`, `results-stats-bestof32.json`,
  `results-inline-O3.json`, `results-quality.json`, `results-import.json`,
  `results-production-python.json`, `results-production-python-small.json`,
  `results-production-sampling.json`, `results-production-sampling-small.json`,
  `results-production-inline.json`, `results-production-inline-small.json`.
  Confirm actual filenames and availability locally; mark missing runs.
- CPython Stable ABI / Limited API: https://docs.python.org/3/c-api/stable.html
- Wheel compatibility tags: https://packaging.python.org/en/latest/specifications/platform-compatibility-tags/
- ABI audit tooling: https://github.com/trailofbits/abi3audit

This document is a release plan, not evidence that the remaining tasks have
been performed. The next concrete step is M0: reconcile the local dev branch
with the cumulative ABI3 overlay, track the actual source and evidence, and
then verify the real Rust ABI3 build in M1.
