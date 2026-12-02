#ifndef BOOTLENS_SUPERVISOR_H
#define BOOTLENS_SUPERVISOR_H
#include <stdint.h>
#include <signal.h>
#include <sys/types.h>

/* Single-threaded owned-child core. The caller supplies only trusted fixture
 * paths, no shell, and calls cleanup on every path. M3.7 owns plan validation. */
#define BL_CLEANUP_MS 1500u
#define BL_TRANSPORT_GRACE_MS 250u
#define BL_MAX_CHILDREN 3u

typedef struct { pid_t pid; int status; int active; int service; } bl_child;
typedef struct {
    uint64_t deadline, work_deadline;
    bl_child children[BL_MAX_CHILDREN];
    const volatile sig_atomic_t *cancel;
    unsigned term_count, kill_count, reap_count;
    int ownership_error, unexpected_exit, faulted, sealed, cleanup_failed;
} bl_supervisor;
typedef struct {
    const char *endpoint;
    int32_t operand, expected;
    uint32_t nonce, discovery_ms, ipc_ms;
} bl_probe_options;
typedef struct {
    int code, discovered, has_actual;
    int32_t actual;
    int error;
    const char *reason;
} bl_probe_result;

int bl_supervisor_init(bl_supervisor *, uint32_t scenario_ms, const volatile sig_atomic_t *cancel);
/* Return zero on spawn; caller must still perform independent readiness. */
int bl_supervisor_launch(bl_supervisor *, const char *path, const char *mode);
bl_probe_result bl_supervisor_probe(bl_supervisor *, const char *path, const bl_probe_options *);
/* Returns 0 only when ownership, reaping and expected service exits are sound. */
int bl_supervisor_cleanup(bl_supervisor *);
#endif
