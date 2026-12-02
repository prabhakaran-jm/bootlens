/* Independent controlled-fixture probe; parent owns hard deadline and reap. */
#include "protocol.h"
#include <sys/iofunc.h>
#include <sys/dispatch.h>
#include <sys/neutrino.h>
#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define MS_NS UINT64_C(1000000)
struct options { const char *endpoint; int32_t operand, expected; uint32_t nonce, discovery_ms, ipc_ms; };
struct result { int code; const char *reason; int discovered, has_actual; int32_t actual; int error; };
static struct result outcome(int code, const char *reason, int found, int error) {
    return (struct result){code, reason, found, 0, 0, error};
}
/* Strict ASCII decimal input; reject whitespace, plus, and overflow. */
static int decimal(const char *s, int64_t lo, int64_t hi, int64_t *out) {
    if (!s || !*s) return 0;
    int neg = *s == '-';
    if (neg) ++s;
    if (!*s || (neg && lo >= 0)) return 0;
    uint64_t n = 0, cap = neg ? (uint64_t)(-lo) : (uint64_t)hi;
    for (; *s; ++s) {
        if (*s < '0' || *s > '9') return 0;
        unsigned d = (unsigned)(*s - '0');
        if (n > cap / 10 || (n == cap / 10 && d > cap % 10)) return 0;
        n = n * 10 + d;
    }
    int64_t v = neg ? -(int64_t)n : (int64_t)n;
    if (v < lo || v > hi) return 0;
    *out = v; return 1;
}
static int endpoint_ok(const char *s) {
    if (strncmp(s, "bootlens/", 9) != 0) return 0;
    s += 9;
    if (*s < 'a' || *s > 'z') return 0;
    size_t n = 0;
    for (; *s; ++s) {
        if (++n > 32 || !((*s >= 'a' && *s <= 'z') || (*s >= '0' && *s <= '9') || *s == '_' || *s == '-')) return 0;
    }
    return 1;
}
static int parse(int argc, char **argv, struct options *o) {
    int64_t a, b, c, d, e;
    if (argc != 7 || !endpoint_ok(argv[1]) ||
        !decimal(argv[2], BL_OPERAND_MIN, BL_OPERAND_MAX, &a) ||
        !decimal(argv[3], INT32_MIN, INT32_MAX, &b) ||
        !decimal(argv[4], 0, UINT32_MAX, &c) ||
        !decimal(argv[5], 1, 10000, &d) || !decimal(argv[6], 1, 10000, &e)) return 0;
    *o = (struct options){argv[1], (int32_t)a, (int32_t)b, (uint32_t)c, (uint32_t)d, (uint32_t)e};
    return 1;
}
static int now_ns(uint64_t *out) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t) == -1) return -1;
    if (t.tv_sec < 0 || t.tv_nsec < 0 || t.tv_nsec >= 1000000000L ||
        (uint64_t)t.tv_sec > (UINT64_MAX - UINT64_C(1000000000)) / UINT64_C(1000000000)) { errno = EOVERFLOW; return -1; }
    *out = (uint64_t)t.tv_sec * UINT64_C(1000000000) + (uint64_t)t.tv_nsec;
    return 0;
}
static struct result run(const struct options *o) {
    uint8_t req[BL_WIRE_SIZE], reply[BL_WIRE_SIZE];
    if (bl_encode_request(req, sizeof req, o->nonce, o->operand) != BL_PROTOCOL_OK ||
        bl_prepare_reply(reply, sizeof reply) != BL_PROTOCOL_OK) return outcome(2, "INTERNAL_ERROR", 0, EINVAL);
    uint64_t start, now, deadline;
    if (now_ns(&start) == -1) return outcome(2, "INTERNAL_ERROR", 0, errno);
    if (start > UINT64_MAX - (uint64_t)o->discovery_ms * MS_NS) return outcome(2, "INTERNAL_ERROR", 0, EOVERFLOW);
    deadline = start + (uint64_t)o->discovery_ms * MS_NS;
    int coid = -1;
    struct result r = outcome(2, "INTERNAL_ERROR", 0, 0);
    for (;;) {
        coid = name_open(o->endpoint, 0);
        int err = coid < 0 ? errno : 0;
        if (now_ns(&now) == -1) { r = outcome(2, "INTERNAL_ERROR", 0, errno); goto close_connection; }
        if (coid >= 0) {
            if (now >= deadline) { r = outcome(2, "DISCOVERY_STALLED", 0, 0); goto close_connection; }
            break;
        }
        if (err != ENOENT) return outcome(2, "DISCOVERY_ERROR", 0, err);
        if (now >= deadline) return outcome(1, "MISSING_SERVICE", 0, err);
        uint64_t ns = deadline - now;
        if (ns > UINT64_C(50000000)) ns = UINT64_C(50000000);
        struct timespec pause = {0, (long)ns};
        if (nanosleep(&pause, NULL) == -1 && errno != EINTR) return outcome(2, "DISCOVERY_ERROR", 0, errno);
        if (now_ns(&now) == -1) return outcome(2, "INTERNAL_ERROR", 0, errno);
        /* Last observed absence; do not start another lookup after deadline. */
        if (now >= deadline) return outcome(1, "MISSING_SERVICE", 0, ENOENT);
    }
    /* Separate progress record for supervisor; not a serial evidence event. */
    if (puts("PROBE_DISCOVERED") == EOF || fflush(stdout) == EOF) {
        r = outcome(2, "INTERNAL_ERROR", 1, EIO); goto close_connection;
    }
    if (now_ns(&start) == -1) { r = outcome(2, "INTERNAL_ERROR", 1, errno); goto close_connection; }
    if (start > UINT64_MAX - (uint64_t)o->ipc_ms * MS_NS) { r = outcome(2, "INTERNAL_ERROR", 1, EOVERFLOW); goto close_connection; }
    deadline = start + (uint64_t)o->ipc_ms * MS_NS;
    if (now_ns(&now) == -1) { r = outcome(2, "INTERNAL_ERROR", 1, errno); goto close_connection; }
    if (now >= deadline) { r = outcome(2, "IPC_ERROR", 1, ETIMEDOUT); goto close_connection; }
    uint64_t remaining = deadline - now;
    /* No kernel call between TimerTimeout and MsgSend. */
    if (TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY, NULL, &remaining, NULL) == -1) {
        r = outcome(2, "IPC_ERROR", 1, errno); goto close_connection;
    }
    int status = MsgSend(coid, req, sizeof req, reply, sizeof reply);
    int err = status == -1 ? errno : 0;
    if (now_ns(&now) == -1) { r = outcome(2, "INTERNAL_ERROR", 1, errno); goto close_connection; }
    if (status == -1) r = err == ETIMEDOUT ? outcome(1, "IPC_TIMEOUT", 1, err) : outcome(2, "IPC_ERROR", 1, err);
    else {
        int32_t actual = 0;
        bl_protocol_result p = bl_check_reply(reply, sizeof reply, status, o->nonce, o->expected, &actual);
        if (p == BL_INVALID_PROTOCOL) r = outcome(2, "INVALID_PROTOCOL", 1, 0);
        else if (now >= deadline) r = outcome(1, "IPC_TIMEOUT", 1, 0);
        else { r = outcome((int)p, bl_protocol_reason(p), 1, 0); r.has_actual = 1; r.actual = actual; }
    }
close_connection:
    if (coid >= 0 && name_close(coid) == -1) r = outcome(2, "IPC_ERROR", r.discovered, errno);
    return r;
}
int main(int argc, char **argv) {
    struct options o;
    if (!parse(argc, argv, &o)) {
        fputs("usage: bl-probe ENDPOINT OPERAND EXPECTED NONCE DISCOVERY_MS IPC_MS\n", stderr);
        return 2;
    }
    /* Standalone fallback only. A signal death is ERROR, never timeout evidence.
     * Supervisor must enforce separate stage deadlines, own and reap child. */
    alarm((o.discovery_ms + o.ipc_ms + 999u) / 1000u + 2u);
    struct result r = run(&o);
    char actual[32] = "null";
    if (r.has_actual) (void)snprintf(actual, sizeof actual, "%" PRId32, r.actual);
    int written = printf("PROBE_RESULT {\"v\":1,\"endpoint\":\"%s\",\"nonce\":%" PRIu32 ",\"expected\":%" PRId32 ",\"actual\":%s,\"discovered\":%s,\"reason\":\"%s\",\"exit_code\":%d,\"errno\":%d}\n",
        o.endpoint, o.nonce, o.expected, actual, r.discovered ? "true" : "false", r.reason, r.code, r.error);
    if (written < 0 || fflush(stdout) == EOF) return 2;
    alarm(0);
    return r.code;
}
