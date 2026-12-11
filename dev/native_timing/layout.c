/* Generate target CPython layout and clock ABI constants for Rust. */
#define _POSIX_C_SOURCE 200809L
#include "layout.h"
#include <stddef.h>
#include <stdio.h>
#include <time.h>
int main(void) {
    _Static_assert(sizeof(long) == 8, "LP64 only");
    _Static_assert(sizeof(time_t) == 8, "64-bit time_t required");
    _Static_assert((time_t)-1 < 0, "signed time_t required");
    _Static_assert(sizeof(((struct timespec *)0)->tv_nsec) == 8, "64-bit tv_nsec required");
    _Static_assert(_Alignof(struct timespec) == _Alignof(int64_t), "unexpected timespec alignment");
    _Static_assert(sizeof(struct timespec) == 16, "unexpected timespec size");
    _Static_assert(offsetof(struct timespec, tv_sec) == 0, "unexpected tv_sec");
    _Static_assert(offsetof(struct timespec, tv_nsec) == 8, "unexpected tv_nsec");
    _Static_assert(sizeof(clockid_t) == sizeof(int), "unexpected clockid_t");
    printf("const START_OFFSET: usize = %zu;\n", offsetof(ProbeTimer, start_ns));
    printf("const ELAPSED_OFFSET: usize = %zu;\n", offsetof(ProbeTimer, elapsed_ns));
    _Static_assert(sizeof(Py_ssize_t) == 8, "64-bit Py_ssize_t required");
    _Static_assert(sizeof(void *) == 8, "64-bit pointers required");
    printf("const INLINE_BUFFER_OFFSET: usize = %zu;\n", offsetof(InlineSampler, samples));
    printf("const INLINE_CAPACITY_OFFSET: usize = %zu;\n", offsetof(InlineSampler, capacity));
    printf("const INLINE_COMPLETED_OFFSET: usize = %zu;\n", offsetof(InlineSampler, completed));
    printf("const INLINE_START_OFFSET: usize = %zu;\n", offsetof(InlineSampler, start_ns));
    printf("const INLINE_STATE_OFFSET: usize = %zu;\n", offsetof(InlineSampler, state));
    printf("const INLINE_READY: i64 = %d;\n", INLINE_READY);
    printf("const INLINE_ISSUED: i64 = %d;\n", INLINE_ISSUED);
    printf("const INLINE_ACTIVE: i64 = %d;\n", INLINE_ACTIVE);
    printf("const INLINE_ABORTED: i64 = %d;\n", INLINE_ABORTED);
    printf("const MONOTONIC: c_int = %d;\n", (int)CLOCK_MONOTONIC);
    return 0;
}
