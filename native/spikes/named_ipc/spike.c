/* Local QNX feasibility spike, not the production protocol or release gate. */
#include <sys/iofunc.h>
#include <sys/dispatch.h>
#include <sys/neutrino.h>
#include <sys/iomsg.h>
#include <errno.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define SPIKE_TYPE 0x424c
_Static_assert(SPIKE_TYPE > _IO_MAX, "application message type required");
struct request { uint16_t type, reserved; int32_t value; };
_Static_assert(sizeof(struct request) == 8, "spike request layout");
union incoming { struct _pulse pulse; struct request request; };
/* QNX 8 x86-64: the kernel's unblock pulse carries a full receive ID. */
_Static_assert(sizeof(rcvid_t) == 8, "QNX 8 64-bit receive ID required");
_Static_assert(sizeof(((struct _pulse *)0)->value.sival_long) == sizeof(rcvid_t),
               "unblock pulse payload must preserve the receive ID");

static int error_at(const char *stage, int err) {
    printf("ERROR stage=%s errno=%d (%s)\n", stage, err, strerror(err));
    return 2;
}
static int64_t now_ms(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) == -1) return -1;
    return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}
static int server(const char *endpoint, const char *mode) {
    int broken = strcmp(mode, "broken") == 0;
    int delayed = strcmp(mode, "reply-stall") == 0;
    int terminate = strcmp(mode, "terminate") == 0;
    if (!broken && !delayed && !terminate && strcmp(mode, "healthy") != 0)
        return error_at("mode", EINVAL);
    alarm(15); /* Last-resort process watchdog; not an IPC verdict. */
    name_attach_t *a = name_attach(NULL, endpoint, 0);
    if (!a) return error_at("name_attach", errno);
    printf("REGISTERED endpoint=%s pid=%ld uid=%ld\n", endpoint,
           (long)getpid(), (long)geteuid());
    int result = 2, handled = 0;
    rcvid_t pending = 0;
    for (;;) {
        union incoming msg = {0};
        struct _msg_info info = {0};
        uint64_t receive_ns = UINT64_C(5000000000);
        if (TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_RECEIVE, NULL,
                         &receive_ns, NULL) == -1) {
            error_at("receive_timer", errno); break;
        }
        rcvid_t rc = MsgReceive(a->chid, &msg, sizeof(msg), &info);
        if (rc == -1) { error_at("MsgReceive", errno); break; }
        if (rc == 0) {
            if (msg.pulse.code == _PULSE_CODE_DISCONNECT) {
                if (ConnectDetach(msg.pulse.scoid) == -1) {
                    error_at("ConnectDetach", errno); break;
                }
                puts("PULSE DISCONNECT");
                if (handled) { result = 0; break; }
            } else if (msg.pulse.code == _PULSE_CODE_UNBLOCK) {
                rcvid_t blocked = (rcvid_t)msg.pulse.value.sival_long;
                printf("UNBLOCK_IDS pending=%" PRId64 " pulse=%" PRId64 "\n",
                       (int64_t)pending, (int64_t)blocked);
                if (pending == 0 || blocked != pending) {
                    puts("PULSE UNBLOCK_UNMATCHED");
                    continue;
                }
                struct _msg_info check = {0};
                int info_rc = MsgInfo(blocked, &check);
                int info_err = info_rc == -1 ? errno : 0;
                printf("UNBLOCK_INFO rc=%d errno=%d flags=0x%x requested=%d\n",
                       info_rc, info_err, (unsigned)check.flags,
                       !!(check.flags & _NTO_MI_UNBLOCK_REQ));
                if (info_rc == -1 || !(check.flags & _NTO_MI_UNBLOCK_REQ)) {
                    puts("PULSE UNBLOCK_UNMATCHED");
                    continue;
                }
                if (MsgError(blocked, -1) == -1) {
                    error_at("MsgError_unblock", errno); break;
                }
                pending = 0;
                handled = 1;
                puts("PULSE UNBLOCK_ACK");
            } else {
                printf("PULSE OTHER code=%d\n", (int)msg.pulse.code);
            }
            continue;
        }
        if (msg.request.type <= _IO_MAX) {
            if (MsgError(rc, ENOSYS) == -1) { error_at("system_message", errno); break; }
            continue;
        }
        if (info.srcmsglen != (int)sizeof(struct request) ||
            info.msglen != (int)sizeof(struct request) ||
            msg.request.type != SPIKE_TYPE || msg.request.reserved != 0 ||
            msg.request.value != 21 || pending != 0 || handled) {
            if (MsgError(rc, EINVAL) == -1) { error_at("request", errno); break; }
            continue;
        }
        puts("REQUEST value=21");
        if (terminate) {
            puts("SERVER_TERMINATING_WITHOUT_REPLY");
            _exit(0); /* Intentional crash-like fixture; kernel owns cleanup. */
        }
        if (delayed) { pending = rc; puts("REPLY_WITHHELD"); continue; }
        int32_t reply = broken ? 41 : 42;
        if (MsgReply(rc, 0, &reply, sizeof(reply)) == -1) {
            error_at("MsgReply", errno); break;
        }
        handled = 1;
        printf("REPLIED value=%d\n", (int)reply);
    }
    if (name_detach(a, 0) == -1) result = error_at("name_detach", errno);
    else puts("DETACHED");
    alarm(0);
    return result;
}
static int probe(const char *endpoint) {
    alarm(8); /* Discovery library calls may stall; watchdog death is ERROR. */
    int64_t start = now_ms();
    if (start < 0) return error_at("clock", errno);
    int coid;
    for (;;) {
        coid = name_open(endpoint, 0);
        if (coid >= 0) break;
        int err = errno;
        if (err != ENOENT) return error_at("name_open", err);
        int64_t now = now_ms();
        if (now < 0) return error_at("clock", errno);
        if (now - start >= 2000) {
            printf("RESULT MISSING_SERVICE errno=%d elapsed_ms=%lld\n", err, (long long)(now-start));
            return 1;
        }
        struct timespec pause = {0, 50000000};
        if (nanosleep(&pause, NULL) == -1 && errno != EINTR)
            return error_at("discovery_sleep", errno);
    }
    printf("DISCOVERED endpoint=%s probe_pid=%ld\n", endpoint, (long)getpid());
    struct request req = {SPIKE_TYPE, 0, 21};
    int32_t reply = INT32_MIN;
    uint64_t ns = UINT64_C(1000000000);
    int result, status, err;
    int64_t before = now_ms();
    if (before < 0) { result = error_at("clock", errno); goto close_connection; }
    if (TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY,
                     NULL, &ns, NULL) == -1) {
        result = error_at("send_timer", errno); goto close_connection;
    }
    status = MsgSend(coid, &req, sizeof(req), &reply, sizeof(reply));
    err = errno;
    int64_t after = now_ms();
    if (after < 0) result = error_at("clock", errno);
    else if (status == -1 && err == ETIMEDOUT) {
        printf("RESULT IPC_TIMEOUT errno=%d elapsed_ms=%lld\n", err, (long long)(after-before)); result = 1;
    } else if (status == -1) {
        printf("RESULT IPC_ERROR errno=%d (%s)\n", err, strerror(err)); result = 2;
    } else if (status != 0 || reply == INT32_MIN) {
        result = error_at("reply_protocol", EPROTO);
    } else if (after-before > 1000) {
        printf("RESULT LATE_RESPONSE actual=%d elapsed_ms=%lld\n", (int)reply, (long long)(after-before)); result = 1;
    } else {
        printf("RESULT %s expected=42 actual=%d elapsed_ms=%lld\n",
               reply == 42 ? "FUNCTIONAL_RESPONSE_OK" : "INVALID_RESPONSE",
               (int)reply, (long long)(after-before));
        result = reply == 42 ? 0 : 1;
    }
close_connection:
    if (name_close(coid) == -1) result = error_at("name_close", errno);
    else puts("CONNECTION_CLOSED");
    alarm(0);
    return result;
}
int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IONBF, 0);
    if (argc == 4 && strcmp(argv[1], "server") == 0) return server(argv[2], argv[3]);
    if (argc == 3 && strcmp(argv[1], "probe") == 0) return probe(argv[2]);
    fprintf(stderr, "usage: spike server NAME MODE | spike probe NAME\n");
    return 2;
}
