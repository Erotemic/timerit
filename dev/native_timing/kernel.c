/* C reference. Use exported refcount operations to match the Rust FFI path. */
#define _POSIX_C_SOURCE 200809L
#include "layout.h"
#include <time.h>
#include <string.h>

#ifdef PROBE_FAST_REFS
#define PROBE_INCREF Py_INCREF
#define PROBE_DECREF Py_DECREF
#else
#define PROBE_INCREF Py_IncRef
#define PROBE_DECREF Py_DecRef
#endif

static inline int64_t now_ns(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
        PyErr_SetFromErrno(PyExc_OSError);
        return -1;
    }
    /* CLOCK_MONOTONIC is nonnegative and tv_nsec is normalized. Check
     * representability before arithmetic, including the sentinel range. */
    const int64_t billion = INT64_C(1000000000);
    if (ts.tv_sec < 0 || ts.tv_sec > INT64_MAX / billion ||
        (ts.tv_sec == INT64_MAX / billion && ts.tv_nsec > INT64_MAX % billion)) {
        PyErr_SetString(PyExc_OverflowError, "monotonic timestamp outside int64 nanosecond range");
        return -1;
    }
    return (int64_t)ts.tv_sec * billion + ts.tv_nsec;
}
PyObject *probe_enter(PyObject *obj, PyObject *unused) {
    (void)unused;
    ProbeTimer *self = (ProbeTimer *)obj;
    int64_t start = now_ns();
    if (start < 0) return NULL;
    self->start_ns = start;
    self->elapsed_ns = -1;
    PROBE_INCREF(obj);
    return obj;
}
PyObject *probe_exit(PyObject *obj, PyObject *const *args, Py_ssize_t nargs) {
    (void)args;
    ProbeTimer *self = (ProbeTimer *)obj;
    if (nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "__exit__ requires three arguments");
        return NULL;
    }
    int64_t end = now_ns();
    if (end < 0) return NULL;
    if (self->start_ns < 0) {
        PyErr_SetString(PyExc_RuntimeError, "timer has not started");
        return NULL;
    }
    self->elapsed_ns = end - self->start_ns;
    PyObject *none = Py_None;
    PROBE_INCREF(none);
    return none;
}
PyObject *probe_pair(PyObject *obj, PyObject *unused) {
    (void)obj; (void)unused;
    int64_t start = now_ns();
    if (start < 0) return NULL;
    int64_t end = now_ns();
    if (end < 0) return NULL;
    return PyLong_FromLongLong(end - start);
}
PyObject *probe_call(PyObject *obj, PyObject *func) {
    (void)obj;
    int64_t start = now_ns();
    if (start < 0) return NULL;
    PyObject *result = PyObject_CallNoArgs(func);
    if (!result) return NULL;
    PROBE_DECREF(result);
    int64_t end = now_ns();
    if (end < 0) return NULL;
    return PyLong_FromLongLong(end - start);
}

/* Same timing boundary as probe_call, but with no Python dispatch or boxing
 * per sample. Check signals outside the measured region, including at the
 * end, so long runs of C callables remain interruptible. */
int probe_sample_calls(PyObject *func, unsigned char *out, Py_ssize_t n) {
    for (Py_ssize_t i = 0; i < n; ++i) {
        if ((i & 255) == 0 && PyErr_CheckSignals() < 0) return -1;
        int64_t start = now_ns();
        if (start < 0) return -1;
        PyObject *result = PyObject_CallNoArgs(func);
        if (!result) return -1;
        PROBE_DECREF(result);
        int64_t end = now_ns();
        if (end < 0) return -1;
        int64_t elapsed = end - start;
        memcpy(out + i * sizeof(elapsed), &elapsed, sizeof(elapsed));
    }
    return PyErr_CheckSignals();
}

/* Check signals before each batch and between chunks of at most 256
 * calls. In long batches the intermediate polls are part of the measured
 * interval. Each result is decref'd inside the measured interval. */
int probe_sample_batches(PyObject *func, unsigned char *out,
                         Py_ssize_t n, Py_ssize_t batch) {
    for (Py_ssize_t i = 0; i < n; ++i) {
        if (PyErr_CheckSignals() < 0) return -1;
        int64_t start = now_ns();
        if (start < 0) return -1;
        Py_ssize_t remaining = batch;
        while (remaining) {
            Py_ssize_t chunk = remaining < 256 ? remaining : 256;
            for (Py_ssize_t j = 0; j < chunk; ++j) {
                PyObject *result = PyObject_CallNoArgs(func);
                if (!result) return -1;
                PROBE_DECREF(result);
            }
            remaining -= chunk;
            if (remaining && PyErr_CheckSignals() < 0) return -1;
        }
        int64_t end = now_ns();
        if (end < 0) return -1;
        int64_t elapsed = end - start;
        memcpy(out + i * sizeof(elapsed), &elapsed, sizeof(elapsed));
    }
    return PyErr_CheckSignals();
}

/* Append to valid lists (not partially initialized tracked lists). Do not
 * invoke signal handlers mid-finalization; no Python callback is needed here.
 * The best object is borrowed from the full list, which owns it throughout. */
int probe_finish_samples(const unsigned char *raw, Py_ssize_t n,
                         Py_ssize_t bestof, PyObject *times,
                         PyObject *robust, double *total) {
    double sum = 0.0, group_min = 0.0;
    PyObject *best = NULL;
    Py_ssize_t group_count = 0;
    for (Py_ssize_t i = 0; i < n; ++i) {
        int64_t ns;
        memcpy(&ns, raw + i * sizeof(ns), sizeof(ns));
        if (ns < 0) {
            PyErr_SetString(PyExc_ValueError, "negative sample");
            return -1;
        }
        double seconds = (double)ns * 1e-9;
        sum += seconds;
        PyObject *item = PyFloat_FromDouble(seconds);
        if (!item) return -1;
        int status = PyList_Append(times, item);
        PROBE_DECREF(item);
        if (status < 0) return -1;
        if (group_count == 0 || seconds < group_min) {
            group_min = seconds;
            best = item;
        }
        ++group_count;
        if (group_count == bestof || i == n - 1) {
            if (PyList_Append(robust, best) < 0) return -1;
            group_count = 0;
        }
    }
    *total = sum;
    return 0;
}

/* Fixed-count, explicit-only iterator. Each successful context exit commits
 * one sample. An exceptional exit terminates the iterator without recording
 * that sample; snapshots remain valid. Invalid protocol use is rejected. */
PyObject *probe_inline_next(PyObject *obj) {
    InlineSampler *self = (InlineSampler *)obj;
    if (self->state == INLINE_ABORTED || self->completed == self->capacity) return NULL;
    if (self->state != INLINE_READY) {
        PyErr_SetString(PyExc_RuntimeError, "previous inline context not completed");
        return NULL;
    }
    self->state = INLINE_ISSUED;
    PROBE_INCREF(obj);
    return obj;
}
PyObject *probe_inline_enter(PyObject *obj, PyObject *unused) {
    (void)unused;
    InlineSampler *self = (InlineSampler *)obj;
    if (self->state != INLINE_ISSUED) {
        PyErr_SetString(PyExc_RuntimeError, "inline context requires next()");
        return NULL;
    }
    self->state = INLINE_ACTIVE;
    int64_t start = now_ns();
    if (start < 0) { self->state = INLINE_ABORTED; return NULL; }
    self->start_ns = start;
    PROBE_INCREF(obj);
    return obj;
}
PyObject *probe_inline_exit(PyObject *obj, PyObject *const *args, Py_ssize_t nargs) {
    InlineSampler *self = (InlineSampler *)obj;
    if (nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "__exit__ requires three arguments");
        return NULL;
    }
    int64_t end = now_ns();
    if (self->state != INLINE_ACTIVE) {
        PyErr_SetString(PyExc_RuntimeError, "inline context is not active");
        return NULL;
    }
    if (end < 0) { self->state = INLINE_ABORTED; return NULL; }
    if (args[0] != Py_None) {
        self->state = INLINE_ABORTED;
    } else {
        self->samples[self->completed++] = end - self->start_ns;
        self->state = INLINE_READY;
    }
    PyObject *none = Py_None;
    PROBE_INCREF(none);
    return none;
}
