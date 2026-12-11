//! Rust counterpart of kernel.c. Compiled to a PIC object; no Rust runtime.
#![no_std]
use core::ffi::{c_int, c_void};
use core::mem::MaybeUninit;
use core::ptr::null_mut;

include!(env!("TIMERIT_LAYOUT_RS"));
type Obj = *mut c_void;
#[repr(C)]
struct Timespec { sec: i64, nsec: i64 }

extern "C" {
    fn clock_gettime(clock: c_int, out: *mut Timespec) -> c_int;
    fn Py_IncRef(obj: Obj);
    fn Py_DecRef(obj: Obj);
    fn PyLong_FromLongLong(value: i64) -> Obj;
    fn PyFloat_FromDouble(value: f64) -> Obj;
    fn PyList_Append(list: Obj, item: Obj) -> c_int;
    fn PyObject_CallNoArgs(callable: Obj) -> Obj;
    fn PyErr_CheckSignals() -> c_int;
    fn PyErr_SetString(exc: Obj, message: *const u8);
    fn PyErr_SetFromErrno(exc: Obj) -> Obj;
    static mut PyExc_OSError: Obj;
    static mut PyExc_RuntimeError: Obj;
    static mut PyExc_TypeError: Obj;
    static mut PyExc_ValueError: Obj;
    static mut PyExc_OverflowError: Obj;
    fn probe_none_newref() -> Obj;
}

// SAFETY: functions are registered only on the matching CPython heap type;
// offsets are generated from the same headers and C object definition.
#[inline(always)]
unsafe fn field(obj: Obj, offset: usize) -> *mut i64 {
    obj.cast::<u8>().add(offset).cast::<i64>()
}
#[inline(always)]
unsafe fn now_ns() -> i64 {
    let mut ts = MaybeUninit::<Timespec>::uninit();
    if clock_gettime(MONOTONIC, ts.as_mut_ptr()) != 0 {
        PyErr_SetFromErrno(PyExc_OSError);
        return -1;
    }
    let ts = ts.assume_init();
    // POSIX normalizes tv_nsec. Never return a negative sentinel without
    // an exception, or silently wrap an unrepresentable monotonic timestamp.
    const BILLION: i64 = 1_000_000_000;
    if ts.sec < 0 || ts.sec > i64::MAX / BILLION ||
        (ts.sec == i64::MAX / BILLION && ts.nsec > i64::MAX % BILLION) {
        PyErr_SetString(PyExc_OverflowError,
            b"monotonic timestamp outside int64 nanosecond range\0".as_ptr());
        return -1;
    }
    ts.sec.wrapping_mul(BILLION).wrapping_add(ts.nsec)
}
#[no_mangle]
pub unsafe extern "C" fn probe_enter(obj: Obj, _unused: Obj) -> Obj {
    let start = now_ns();
    if start < 0 { return null_mut(); }
    field(obj, START_OFFSET).write(start);
    field(obj, ELAPSED_OFFSET).write(-1);
    Py_IncRef(obj);
    obj
}
#[no_mangle]
pub unsafe extern "C" fn probe_exit(obj: Obj, _args: *const Obj, nargs: isize) -> Obj {
    if nargs != 3 {
        PyErr_SetString(PyExc_TypeError, b"__exit__ requires three arguments\0".as_ptr());
        return null_mut();
    }
    let end = now_ns();
    if end < 0 { return null_mut(); }
    let start = field(obj, START_OFFSET).read();
    if start < 0 {
        PyErr_SetString(PyExc_RuntimeError, b"timer has not started\0".as_ptr());
        return null_mut();
    }
    field(obj, ELAPSED_OFFSET).write(end.wrapping_sub(start));
    probe_none_newref()
}
#[no_mangle]
pub unsafe extern "C" fn probe_pair(_obj: Obj, _unused: Obj) -> Obj {
    let start = now_ns();
    if start < 0 { return null_mut(); }
    let end = now_ns();
    if end < 0 { return null_mut(); }
    PyLong_FromLongLong(end.wrapping_sub(start))
}
#[no_mangle]
pub unsafe extern "C" fn probe_call(_obj: Obj, func: Obj) -> Obj {
    let start = now_ns();
    if start < 0 { return null_mut(); }
    let result = PyObject_CallNoArgs(func);
    if result.is_null() { return null_mut(); }
    Py_DecRef(result);
    let end = now_ns();
    if end < 0 { return null_mut(); }
    PyLong_FromLongLong(end.wrapping_sub(start))
}

// SAFETY: the C wrapper owns a fresh, unpublished bytes object with n * 8
// writable bytes. It validates n and overflow. The caller holds the GIL.
// A bytes payload is not promised to be aligned for i64.
#[no_mangle]
pub unsafe extern "C" fn probe_sample_calls(func: Obj, out: *mut u8, n: isize) -> c_int {
    let mut i = 0isize;
    while i < n {
        if (i & 255) == 0 && PyErr_CheckSignals() < 0 { return -1; }
        let start = now_ns();
        if start < 0 { return -1; }
        let result = PyObject_CallNoArgs(func);
        if result.is_null() { return -1; }
        Py_DecRef(result);
        let end = now_ns();
        if end < 0 { return -1; }
        out.add((i as usize).wrapping_mul(8)).cast::<i64>()
            .write_unaligned(end.wrapping_sub(start));
        i = i.wrapping_add(1);
    }
    PyErr_CheckSignals()
}

// SAFETY: C validates the positive batch size, total call count and buffer
// capacity. Same ownership and GIL requirements as probe_sample_calls.
#[no_mangle]
pub unsafe extern "C" fn probe_sample_batches(
    func: Obj, out: *mut u8, n: isize, batch: isize,
) -> c_int {
    let mut i = 0isize;
    while i < n {
        if PyErr_CheckSignals() < 0 { return -1; }
        let start = now_ns();
        if start < 0 { return -1; }
        let mut remaining = batch;
        while remaining > 0 {
            let chunk = if remaining < 256 { remaining } else { 256 };
            let mut j = 0isize;
            while j < chunk {
                let result = PyObject_CallNoArgs(func);
                if result.is_null() { return -1; }
                Py_DecRef(result);
                j = j.wrapping_add(1);
            }
            remaining = remaining.wrapping_sub(chunk);
            if remaining > 0 && PyErr_CheckSignals() < 0 { return -1; }
        }
        let end = now_ns();
        if end < 0 { return -1; }
        out.add((i as usize).wrapping_mul(8)).cast::<i64>()
            .write_unaligned(end.wrapping_sub(start));
        i = i.wrapping_add(1);
    }
    PyErr_CheckSignals()
}

// SAFETY: C validates the exact bytes payload, count and positive bestof;
// both output lists are fresh and initially empty. PyList_Append retains a
// reference on success. No Python callbacks occur inside the loop; `best`
// borrows an item owned by times until appended to robust.
#[no_mangle]
pub unsafe extern "C" fn probe_finish_samples(
    raw: *const u8, n: isize, bestof: isize, times: Obj,
    robust: Obj, total: *mut f64,
) -> c_int {
    let mut sum = 0.0f64;
    let mut group_min = 0.0f64;
    let mut best: Obj = null_mut();
    let mut count = 0isize;
    let mut i = 0isize;
    while i < n {
        let ns = raw.add((i as usize).wrapping_mul(8)).cast::<i64>().read_unaligned();
        if ns < 0 {
            PyErr_SetString(PyExc_ValueError, b"negative sample\0".as_ptr());
            return -1;
        }
        let seconds = (ns as f64) * 1e-9;
        sum += seconds;
        let item = PyFloat_FromDouble(seconds);
        if item.is_null() { return -1; }
        let status = PyList_Append(times, item);
        Py_DecRef(item);
        if status < 0 { return -1; }
        if count == 0 || seconds < group_min {
            group_min = seconds;
            best = item;
        }
        count = count.wrapping_add(1);
        if count == bestof || i == n.wrapping_sub(1) {
            if PyList_Append(robust, best) < 0 { return -1; }
            count = 0;
        }
        i = i.wrapping_add(1);
    }
    total.write(sum);
    0
}

// SAFETY: these methods belong only to the exact InlineSampler heap type.
// C allocates the aligned sample array and checks capacity * sizeof(i64).
// The state machine issues at most one context at a time; ACTIVE implies
// completed < capacity. No Python callbacks occur before the sample write.
// The GIL protects all fields, and C frees the array at object destruction.
#[inline(always)]
unsafe fn inline_field<T>(obj: Obj, offset: usize) -> *mut T {
    obj.cast::<u8>().add(offset).cast::<T>()
}
#[no_mangle]
pub unsafe extern "C" fn probe_inline_next(obj: Obj) -> Obj {
    let state = inline_field::<i64>(obj, INLINE_STATE_OFFSET);
    if state.read() == INLINE_ABORTED ||
        inline_field::<isize>(obj, INLINE_COMPLETED_OFFSET).read() ==
        inline_field::<isize>(obj, INLINE_CAPACITY_OFFSET).read() {
        return null_mut();
    }
    if state.read() != INLINE_READY {
        PyErr_SetString(PyExc_RuntimeError, b"previous inline context not completed\0".as_ptr());
        return null_mut();
    }
    state.write(INLINE_ISSUED);
    Py_IncRef(obj);
    obj
}
#[no_mangle]
pub unsafe extern "C" fn probe_inline_enter(obj: Obj, _unused: Obj) -> Obj {
    let state = inline_field::<i64>(obj, INLINE_STATE_OFFSET);
    if state.read() != INLINE_ISSUED {
        PyErr_SetString(PyExc_RuntimeError, b"inline context requires next()\0".as_ptr());
        return null_mut();
    }
    state.write(INLINE_ACTIVE);
    let start = now_ns();
    if start < 0 { state.write(INLINE_ABORTED); return null_mut(); }
    inline_field::<i64>(obj, INLINE_START_OFFSET).write(start);
    Py_IncRef(obj);
    obj
}
#[no_mangle]
pub unsafe extern "C" fn probe_inline_exit(obj: Obj, args: *const Obj, nargs: isize) -> Obj {
    if nargs != 3 {
        PyErr_SetString(PyExc_TypeError, b"__exit__ requires three arguments\0".as_ptr());
        return null_mut();
    }
    let end = now_ns();
    let state = inline_field::<i64>(obj, INLINE_STATE_OFFSET);
    if state.read() != INLINE_ACTIVE {
        PyErr_SetString(PyExc_RuntimeError, b"inline context is not active\0".as_ptr());
        return null_mut();
    }
    if end < 0 { state.write(INLINE_ABORTED); return null_mut(); }
    // No fallible operations follow acquisition of this owned reference.
    let none = probe_none_newref();
    if args.read() != none {
        state.write(INLINE_ABORTED);
    } else {
        let completed = inline_field::<isize>(obj, INLINE_COMPLETED_OFFSET);
        let index = completed.read();
        let start = inline_field::<i64>(obj, INLINE_START_OFFSET).read();
        let buffer = inline_field::<*mut i64>(obj, INLINE_BUFFER_OFFSET).read();
        buffer.add(index as usize).write(end.wrapping_sub(start));
        completed.write(index.wrapping_add(1));
        state.write(INLINE_READY);
    }
    none
}
