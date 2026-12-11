# Changelog

We are currently working on porting this changelog to the specifications in
[Keep a Changelog](https://keepachangelog.com/en/1.0.0/).
This project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).


## Version 1.2.1 - Unreleased

### Added

* Experimental scoped `Timerit.sample_inline()` for fixed-count explicit
  timing, with deferred results and optional lazy native acceleration.
* Experimental opt-in `Timerit.sample_call()` with deferred results, explicit
  batching and lazy backend selection; the legacy API remains unchanged.
  Rust acceleration currently requires a local development build.

### Changed

* Reject overlapping opt-in sampling sessions across threads and harden the
  development native ABI and timestamp conversion.
* Reduce repeated best-of grouping and statistics calculations in measurement
  recording and human-readable reports. Preserve custom statistic dispatch.
* Avoid a redundant foreground elapsed conversion for the built-in Timer and
  use direct no-argument calls in `Timerit.call()`.
* Optimize singleton best-of groups without changing their public list result.


## Version 1.2.0 - Released 2026-09-19


### Added

* Added experimental `timerit.benchmarker.Benchmarker` helper for parameterized benchmark grids; it is intentionally not part of the top-level API

### Changed

* Dropped support for Python < 3.10
* Moved package typing inline and removed generated `.pyi` stubs
* Fixed `Timerit(disable_gc=False)` so it preserves enabled garbage collection
* Fixed foreground-timer state leaking across iterations and reused `Timerit` objects
* Fixed `Timerit.summary(stat=...)` so it honors the requested statistic


## [Version 1.1.0] - Released 2023-08-13 

### Added
* Add a succinct module-level `__call__` and `__iter__` API for interactive use
* Add `min_duration` argument

### Changed
* Disable REPL printing during profiling

## [Version 1.0.1] - Released 2023-01-14

### Changed
* Documentation improvements
* Better type stubs


## [Version 1.0.0] - Released 2022-04-18

### Added
* `robust_times` method
* `summary` method
* relative module

### Changed
* Removed Python 2.7, 3.4 and 3.5 support
* Python 3.7+ now uses `perf_counter_ns` by default if available


## [Version 0.3.0] - Released 2019-12-29

### Added
* Add rankings and consistency properties
* Timerit now remembers results from previous runs


## [Version 0.2.1] - Released 2019-03-03


## [Version 0.1.1]

### Added
* added `Timerit.reset`
* Timer and Timerit now have class-level default objects and instance specific
  instances which can be overwritten for tests / custom purposes. 
* Tweaked precision formatting in reports


## [Version 0.1.0] - Released 2018-07-06

### Added
* added `Timerit.reset`


## [Version 0.0.2] 

### Added
* Added unit keyword arg to Timerit. This forces a Timerit objects to report
  time per loop in a particular unit. The default of None chooses a unit.
* The timer returned by Timerit.__iter__ now contains an attribute 
  called `parent` that references the original timer object.
* Renamed global private attribute `default_timer` to `default_time`
* Timer now uses a `self._time` instead of globally calling `default_time`.
  This is mainly to make testing easier.
* Timerit now uses `self._timer_cls` instead of `Timer` for internal timers,
  again mainly for testing reasons.
* Add internals to force ascii chars for tests


## [Version 0.0.1] - Released 2018-05-27 

### Added
* Initial port from ubelt
