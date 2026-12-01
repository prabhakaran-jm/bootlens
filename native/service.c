/* Controlled QNX fixture service. Build separately for config and worker. */
#include "protocol.h"
#include <sys/iofunc.h>
#include <sys/dispatch.h>
#include <sys/neutrino.h>
#include <sys/iomsg.h>
#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#ifndef BL_SERVICE_ID
#error Define BL_SERVICE_ID as "config" or "worker"
#endif
#define ENDPOINT "bootlens/" BL_SERVICE_ID
union incoming { struct _pulse pulse; uint8_t wire[BL_WIRE_SIZE]; };
_Static_assert(sizeof(union incoming) >= sizeof(struct _pulse), "pulse capacity");
_Static_assert(sizeof(rcvid_t) == 8, "QNX 8 receive IDs");
_Static_assert(sizeof(((struct _pulse *)0)->value.sival_long) == sizeof(rcvid_t), "unblock payload width");
static volatile sig_atomic_t stopping;
static void stop_handler(int sig) { (void)sig; stopping = 1; }
static int error_at(const char *stage, int err) {
    fprintf(stderr, "SERVICE_ERROR id=%s stage=%s errno=%d (%s)\n", BL_SERVICE_ID, stage, err, strerror(err));
    return 2;
}
/* A vanished client is not a new service failure. Other errors are fatal. */
static int reject(rcvid_t id, int error) {
    if (MsgError(id, error) != -1) return 0;
    if (errno == ESRCH) { puts("CLIENT_GONE"); return 0; }
    return error_at("MsgError", errno);
}
static int run_missing(void) {
    puts("MISSING_REGISTRATION");
    while (!stopping) {
        struct timespec pause = {0, 100000000};
        if (nanosleep(&pause, NULL) == -1 && errno != EINTR) return error_at("nanosleep", errno);
    }
    puts("SERVICE_STOPPED");
    return 0;
}
static int serve(int broken, int delayed) {
    name_attach_t *a = name_attach(NULL, ENDPOINT, 0);
    if (!a) return error_at("name_attach", errno);
    printf("REGISTERED endpoint=%s\n", ENDPOINT);
    rcvid_t pending = 0;
    int pending_scoid = -1;
    int result = 0;
    while (!stopping) {
        union incoming msg = {0};
        struct _msg_info info = {0};
        uint64_t ns = UINT64_C(100000000);
        if (TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_RECEIVE, NULL, &ns, NULL) == -1) {
            result = error_at("receive_timer", errno); break;
        }
        rcvid_t rc = MsgReceive(a->chid, &msg, sizeof msg, &info);
        if (rc < 0) {
            if (errno == ETIMEDOUT || errno == EINTR) continue;
            result = error_at("MsgReceive", errno); break;
        }
        if (rc == 0) {
            if (msg.pulse.code == _PULSE_CODE_DISCONNECT) {
                if (pending && pending_scoid == msg.pulse.scoid) {
                    pending = 0; pending_scoid = -1;
                }
                if (ConnectDetach(msg.pulse.scoid) == -1) {
                    result = error_at("ConnectDetach", errno); break;
                }
                puts("PULSE DISCONNECT");
            } else if (msg.pulse.code == _PULSE_CODE_UNBLOCK) {
                rcvid_t id = (rcvid_t)msg.pulse.value.sival_long;
                if (!pending || id != pending) { puts("PULSE UNBLOCK_STALE"); continue; }
                struct _msg_info check = {0};
                if (MsgInfo(id, &check) == -1) {
                    if (errno == ESRCH) { pending = 0; pending_scoid = -1; continue; }
                    result = error_at("MsgInfo", errno); break;
                }
                if (!(check.flags & _NTO_MI_UNBLOCK_REQ)) { puts("PULSE UNBLOCK_STALE"); continue; }
                if (MsgError(id, -1) == -1) {
                    if (errno != ESRCH) { result = error_at("MsgError_unblock", errno); break; }
                    puts("CLIENT_GONE");
                } else puts("PULSE UNBLOCK_ACK");
                pending = 0; pending_scoid = -1;
            } else {
                /* Never interpret a pulse as an application message. */
                printf("PULSE OTHER code=%d\n", (int)msg.pulse.code);
            }
            continue;
        }
        /* Read the type only if at least two bytes were actually received. */
        if (info.msglen >= 2) {
            unsigned type = (unsigned)msg.wire[0] | ((unsigned)msg.wire[1] << 8);
            if (type <= _IO_MAX) {
                if ((result = reject(rc, ENOSYS)) != 0) break;
                puts("REJECT SYSTEM"); continue;
            }
        }
        bl_request req;
        if (info.srcmsglen != (int)BL_WIRE_SIZE || info.msglen != (int)BL_WIRE_SIZE ||
            bl_decode_request(msg.wire, BL_WIRE_SIZE, &req) != BL_PROTOCOL_OK) {
            if ((result = reject(rc, EINVAL)) != 0) break;
            puts("REJECT INVALID_PROTOCOL"); continue;
        }
        if (stopping) { result = reject(rc, ECANCELED); break; }
        if (delayed) {
            /* Single outstanding delayed request; withhold until client unblocks.
             * No sleep in the receive loop; no synthetic timeout reply. */
            if (pending) { if ((result = reject(rc, EBUSY)) != 0) break; continue; }
            pending = rc; pending_scoid = info.scoid;
            puts("REPLY_WITHHELD"); continue;
        }
        int32_t value = req.operand * INT32_C(2) - (broken ? INT32_C(1) : INT32_C(0));
        uint8_t reply[BL_WIRE_SIZE];
        if (bl_encode_reply(reply, sizeof reply, req.nonce, value) != BL_PROTOCOL_OK) {
            (void)reject(rc, EPROTO); result = error_at("encode_reply", EPROTO); break;
        }
        if (MsgReply(rc, 0, reply, sizeof reply) == -1) {
            if (errno == ESRCH) { puts("CLIENT_GONE"); continue; }
            result = error_at("MsgReply", errno); break;
        }
    }
    if (pending && reject(pending, ECANCELED) != 0) result = 2;
    if (name_detach(a, 0) == -1) result = error_at("name_detach", errno);
    else puts("DETACHED");
    if (result == 0) puts("SERVICE_STOPPED");
    return result;
}
int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IONBF, 0);
    if (strcmp(BL_SERVICE_ID, "config") && strcmp(BL_SERVICE_ID, "worker")) return error_at("service_id", EINVAL);
    if (argc != 2) return error_at("arguments", EINVAL);
    int healthy = !strcmp(argv[1], "healthy"), broken = !strcmp(argv[1], "broken");
    int delayed = !strcmp(argv[1], "delayed"), missing = !strcmp(argv[1], "missing");
    if (!healthy && !broken && !delayed && !missing) return error_at("mode", EINVAL);
    struct sigaction sa = {0};
    sa.sa_handler = stop_handler;
    if (sigemptyset(&sa.sa_mask) == -1 || sigaction(SIGTERM, &sa, NULL) == -1 || sigaction(SIGINT, &sa, NULL) == -1)
        return error_at("sigaction", errno);
    return missing ? run_missing() : serve(broken, delayed);
}
