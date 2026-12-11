#ifndef TIMERIT_PROBE_LAYOUT_H
#define TIMERIT_PROBE_LAYOUT_H
#include <Python.h>
#include <stdint.h>
/* The extension owns these structs. PyObject_HEAD is provided by the
 * 3.10 Limited API; we never inspect interpreter-owned object layouts.
 * Rust offsets are generated from the same Limited API C definitions. */
#if !defined(Py_LIMITED_API) || Py_LIMITED_API != 0x030A0000
#error Build with the CPython 3.10 Limited API (cp310-abi3)
#endif
#if PY_VERSION_HEX < 0x030A0000
#error CPython 3.10+ headers required
#endif
#if defined(Py_TRACE_REFS)
#error Trace-refs CPython is not supported
#endif
#if defined(Py_GIL_DISABLED) && Py_GIL_DISABLED
#error Free-threaded CPython is not supported by this kernel
#endif
#if !defined(__linux__) || (!defined(__x86_64__) && !defined(__aarch64__))
#error Native timing experiment requires Linux x86_64 or aarch64
#endif
_Static_assert(sizeof(Py_ssize_t) == 8, "64-bit Py_ssize_t required");
_Static_assert(sizeof(void *) == 8, "64-bit pointers required");
_Static_assert(sizeof(long long) == 8, "64-bit long long required");
#define TIMERIT_SAMPLING_ABI 2
/* Return an owned None reference through the CPython header API rather
 * than declaring the private singleton symbol in Rust. */
PyObject *probe_none_newref(void);

typedef struct {
    PyObject_HEAD
    int64_t start_ns;
    int64_t elapsed_ns;
} ProbeTimer;

/* Private, fixed-capacity sampler. The iterator is also the reusable timer.
 * All accesses require the GIL. No Python object refers to the buffer. */
typedef struct {
    PyObject_HEAD
    int64_t *samples;
    Py_ssize_t capacity;
    Py_ssize_t completed;
    int64_t start_ns;
    int64_t state;
} InlineSampler;
enum { INLINE_READY = 0, INLINE_ISSUED = 1, INLINE_ACTIVE = 2, INLINE_ABORTED = 3 };
PyObject *probe_inline_next(PyObject *);
PyObject *probe_inline_enter(PyObject *, PyObject *);
PyObject *probe_inline_exit(PyObject *, PyObject *const *, Py_ssize_t);

PyObject *probe_enter(PyObject *, PyObject *);
PyObject *probe_exit(PyObject *, PyObject *const *, Py_ssize_t);
PyObject *probe_pair(PyObject *, PyObject *);
PyObject *probe_call(PyObject *, PyObject *);
int probe_sample_calls(PyObject *, unsigned char *, Py_ssize_t);
int probe_sample_batches(PyObject *, unsigned char *, Py_ssize_t, Py_ssize_t);
int probe_finish_samples(const unsigned char *, Py_ssize_t, Py_ssize_t,
                         PyObject *, PyObject *, double *);
#endif
