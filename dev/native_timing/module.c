/* Shared CPython registration; neither benchmark kernel owns this boilerplate. */
#include "layout.h"

#ifndef PROBE_NAME
#error PROBE_NAME required
#endif
#define CONCAT_(a,b) a##b
#define CONCAT(a,b) CONCAT_(a,b)
#define STR_(x) #x
#define STR(x) STR_(x)

PyObject *probe_none_newref(void) {
    Py_IncRef(Py_None);
    return Py_None;
}

static PyObject *timer_new(PyTypeObject *type, PyObject *args, PyObject *kw) {
    if (PyTuple_Size(args) || (kw && PyDict_Size(kw))) {
        PyErr_SetString(PyExc_TypeError, "ProbeTimer takes no arguments");
        return NULL;
    }
    ProbeTimer *self = (ProbeTimer *)PyType_GenericAlloc(type, 0);
    if (!self) return NULL;
    self->start_ns = self->elapsed_ns = -1;
    return (PyObject *)self;
}
static PyObject *elapsed(ProbeTimer *self, void *closure) {
    (void)closure;
    return PyLong_FromLongLong(self->elapsed_ns);
}
static PyObject *timer_clear(PyObject *obj, PyObject *unused) {
    (void)unused;
    ProbeTimer *self = (ProbeTimer *)obj;
    self->start_ns = self->elapsed_ns = -1;
    return probe_none_newref();
}
static PyMethodDef timer_methods[] = {
    {"clear", timer_clear, METH_NOARGS, NULL},
    {"__enter__", probe_enter, METH_NOARGS, NULL},
    {"__exit__", (PyCFunction)(void(*)(void))probe_exit, METH_FASTCALL, NULL},
    {NULL, NULL, 0, NULL}
};
static PyGetSetDef timer_getset[] = {
    {"elapsed_ns", (getter)elapsed, NULL, NULL, NULL},
    {NULL, NULL, NULL, NULL, NULL}
};
static PyType_Slot timer_slots[] = {
    {Py_tp_new, timer_new},
    {Py_tp_methods, timer_methods},
    {Py_tp_getset, timer_getset},
    {0, NULL}
};
static PyType_Spec timer_spec = {
    STR(PROBE_NAME) ".ProbeTimer", sizeof(ProbeTimer), 0,
    Py_TPFLAGS_DEFAULT, timer_slots
};
/* Keep the raw allocation private, and only copy initialized samples out.
 * No GC traversal is needed: the object owns no Python references except
 * the usual heap-type reference, released by its deallocator. */
static PyObject *inline_new(PyTypeObject *type, PyObject *args, PyObject *kw) {
    Py_ssize_t n;
    if (kw && PyDict_Size(kw)) {
        PyErr_SetString(PyExc_TypeError, "InlineSampler takes one positional count");
        return NULL;
    }
    if (!PyArg_ParseTuple(args, "n:InlineSampler", &n)) return NULL;
    if (n < 0) {
        PyErr_SetString(PyExc_ValueError, "sample count must be nonnegative");
        return NULL;
    }
    if (n > PY_SSIZE_T_MAX / (Py_ssize_t)sizeof(int64_t)) {
        PyErr_SetString(PyExc_OverflowError, "sample buffer too large");
        return NULL;
    }
    InlineSampler *self = (InlineSampler *)PyType_GenericAlloc(type, 0);
    if (!self) return NULL;
    self->samples = NULL;
    self->capacity = n;
    self->completed = 0;
    self->start_ns = -1;
    self->state = INLINE_READY;
    if (n) {
        self->samples = PyMem_Malloc((size_t)n * sizeof(int64_t));
        if (!self->samples) { Py_DecRef((PyObject *)self); return PyErr_NoMemory(); }
    }
    return (PyObject *)self;
}
static void inline_dealloc(InlineSampler *self) {
    PyTypeObject *type = Py_TYPE(self);
    PyMem_Free(self->samples);
    ((freefunc)PyType_GetSlot(type, Py_tp_free))((PyObject *)self);
    Py_DecRef((PyObject *)type);
}
static PyObject *inline_samples(PyObject *obj, PyObject *unused) {
    (void)unused;
    InlineSampler *self = (InlineSampler *)obj;
    return PyBytes_FromStringAndSize((const char *)self->samples,
                                     self->completed * sizeof(int64_t));
}
/* Scope exit invalidates retained iterator/timer references. Preserve
 * initialized samples for finalization, including after close. */
static PyObject *inline_close(PyObject *obj, PyObject *unused) {
    (void)unused;
    ((InlineSampler *)obj)->state = INLINE_ABORTED;
    return probe_none_newref();
}
static PyMethodDef inline_methods[] = {
    {"__enter__", probe_inline_enter, METH_NOARGS, NULL},
    {"__exit__", (PyCFunction)(void(*)(void))probe_inline_exit, METH_FASTCALL, NULL},
    {"close", inline_close, METH_NOARGS, "Close the sampler; preserve completed samples."},
    {"samples_ns", inline_samples, METH_NOARGS, "Copy completed samples to immutable native-endian int64 bytes."},
    {NULL, NULL, 0, NULL}
};
static PyType_Slot inline_slots[] = {
    {Py_tp_new, inline_new},
    {Py_tp_dealloc, inline_dealloc},
    {Py_tp_iter, PyObject_SelfIter},
    {Py_tp_iternext, probe_inline_next},
    {Py_tp_methods, inline_methods},
    {0, NULL}
};
static PyType_Spec inline_spec = {
    STR(PROBE_NAME) ".InlineSampler", sizeof(InlineSampler), 0,
    Py_TPFLAGS_DEFAULT, inline_slots
};
/* Allocate once and fill unpublished bytes. No callback can resize or
 * otherwise access this result buffer. The payload is native-endian int64. */
static PyObject *sample_calls(PyObject *obj, PyObject *args) {
    (void)obj;
    PyObject *func;
    Py_ssize_t n;
    if (!PyArg_ParseTuple(args, "On:sample_calls_ns", &func, &n)) return NULL;
    if (!PyCallable_Check(func)) {
        PyErr_SetString(PyExc_TypeError, "expected a callable");
        return NULL;
    }
    if (n < 0) {
        PyErr_SetString(PyExc_ValueError, "sample count must be nonnegative");
        return NULL;
    }
    if (n > PY_SSIZE_T_MAX / (Py_ssize_t)sizeof(int64_t)) {
        PyErr_SetString(PyExc_OverflowError, "sample buffer too large");
        return NULL;
    }
    PyObject *out = PyBytes_FromStringAndSize(NULL, n * sizeof(int64_t));
    if (!out) return NULL;
    unsigned char *payload = (unsigned char *)PyBytes_AsString(out);
    if (!payload || probe_sample_calls(func, payload, n) < 0) {
        Py_DecRef((PyObject *)out);
        return NULL;
    }
    return out;
}
/* One clock interval per batch. Return total nanoseconds, not a rounded
 * per-call duration. Keep the output unpublished until fully initialized. */
static PyObject *sample_batches(PyObject *obj, PyObject *args) {
    (void)obj;
    PyObject *func;
    Py_ssize_t n, batch;
    if (!PyArg_ParseTuple(args, "Onn:sample_batches_ns", &func, &n, &batch)) return NULL;
    if (!PyCallable_Check(func)) {
        PyErr_SetString(PyExc_TypeError, "expected a callable");
        return NULL;
    }
    if (n < 0 || batch <= 0) {
        PyErr_SetString(PyExc_ValueError, "nonnegative sample count and positive batch size required");
        return NULL;
    }
    if (n > PY_SSIZE_T_MAX / (Py_ssize_t)sizeof(int64_t) ||
        n > PY_SSIZE_T_MAX / batch) {
        PyErr_SetString(PyExc_OverflowError, "sample buffer or total call count too large");
        return NULL;
    }
    PyObject *out = PyBytes_FromStringAndSize(NULL, n * sizeof(int64_t));
    if (!out) return NULL;
    unsigned char *payload = (unsigned char *)PyBytes_AsString(out);
    if (!payload) { Py_DecRef(out); return NULL; }
    int status = batch == 1 ? probe_sample_calls(func, payload, n)
                            : probe_sample_batches(func, payload, n, batch);
    if (status < 0) { Py_DecRef((PyObject *)out); return NULL; }
    return out;
}
/* Finish using valid lists and an immutable input. */
static PyObject *finish_samples(PyObject *obj, PyObject *args) {
    (void)obj;
    PyObject *raw;
    Py_ssize_t bestof;
    if (!PyArg_ParseTuple(args, "On:finish_samples_ns", &raw, &bestof)) return NULL;
    if (!PyBytes_CheckExact(raw)) {
        PyErr_SetString(PyExc_TypeError, "expected exact bytes");
        return NULL;
    }
    Py_ssize_t size = PyBytes_Size(raw);
    if (size == 0 || size % 8 || bestof <= 0) {
        PyErr_SetString(PyExc_ValueError, "nonempty int64 samples and positive bestof required");
        return NULL;
    }
    const unsigned char *payload = (const unsigned char *)PyBytes_AsString(raw);
    if (!payload) return NULL;
    Py_ssize_t n = size / 8;
    if (PyErr_CheckSignals() < 0) return NULL;
    PyObject *times = PyList_New(0);
    if (!times) return NULL;
    PyObject *robust = PyList_New(0);
    if (!robust) { Py_DecRef((PyObject *)times); return NULL; }
    double total;
    if (probe_finish_samples(payload,
                             n, bestof, times, robust, &total) < 0) {
        Py_DecRef((PyObject *)times); Py_DecRef((PyObject *)robust); return NULL;
    }
    if (PyErr_CheckSignals() < 0) { Py_DecRef((PyObject *)times); Py_DecRef((PyObject *)robust); return NULL; }
    PyObject *total_obj = PyFloat_FromDouble(total);
    if (!total_obj) { Py_DecRef((PyObject *)times); Py_DecRef((PyObject *)robust); return NULL; }
    PyObject *result = PyTuple_New(3);
    if (!result) { Py_DecRef((PyObject *)times); Py_DecRef((PyObject *)robust); Py_DecRef((PyObject *)total_obj); return NULL; }
    /* PyTuple_SetItem steals its argument even on failure. */
    if (PyTuple_SetItem(result, 0, times) < 0) {
        Py_DecRef(robust); Py_DecRef(total_obj); Py_DecRef(result); return NULL;
    }
    if (PyTuple_SetItem(result, 1, robust) < 0) {
        Py_DecRef(total_obj); Py_DecRef(result); return NULL;
    }
    if (PyTuple_SetItem(result, 2, total_obj) < 0) {
        Py_DecRef(result); return NULL;
    }
    return result;
}
static PyMethodDef module_methods[] = {
    {"clock_pair_ns", probe_pair, METH_NOARGS, NULL},
    {"measure_call_ns", probe_call, METH_O, NULL},
    {"sample_calls_ns", sample_calls, METH_VARARGS,
     "Measure n no-argument calls; return native-endian signed int64 nanoseconds."},
    {"sample_batches_ns", sample_batches, METH_VARARGS,
     "Measure n batches of batch no-argument calls; return total int64 ns per batch."},
    {"finish_samples_ns", finish_samples, METH_VARARGS,
     "Return (seconds list, bestof minima, sequential total seconds)."},
    {NULL, NULL, 0, NULL}
};
static struct PyModuleDef module_def = {
    PyModuleDef_HEAD_INIT, STR(PROBE_NAME), NULL, -1, module_methods,
    NULL, NULL, NULL, NULL
};
PyMODINIT_FUNC CONCAT(PyInit_, PROBE_NAME)(void) {
    PyObject *mod = PyModule_Create(&module_def);
    if (!mod) return NULL;
    if (PyModule_AddIntConstant(mod, "SAMPLING_ABI", TIMERIT_SAMPLING_ABI) < 0 ||
        PyModule_AddIntConstant(mod, "LIMITED_API", Py_LIMITED_API) < 0) {
        Py_DecRef((PyObject *)mod); return NULL;
    }
    PyObject *type = PyType_FromSpec(&timer_spec);
    if (!type) { Py_DecRef((PyObject *)mod); return NULL; }
    if (PyModule_AddObject(mod, "ProbeTimer", type) < 0) {
        Py_DecRef((PyObject *)type); Py_DecRef((PyObject *)mod); return NULL;
    }
    type = PyType_FromSpec(&inline_spec);
    if (!type) { Py_DecRef((PyObject *)mod); return NULL; }
    if (PyModule_AddObject(mod, "InlineSampler", type) < 0) {
        Py_DecRef((PyObject *)type); Py_DecRef((PyObject *)mod); return NULL;
    }
    return mod;
}
