/* Test-only client; not bl-probe. Fixed local controlled fixture checks. */
#include "protocol.h"
#include <sys/iofunc.h>
#include <sys/dispatch.h>
#include <sys/neutrino.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
static int fail(const char *stage) {
    fprintf(stderr, "CLIENT_FAIL stage=%s errno=%d\n", stage, errno); return 1;
}
static int send_request(int coid, const uint8_t *req, size_t len, uint8_t *reply, int *err) {
    uint64_t ns = UINT64_C(1000000000);
    if (bl_prepare_reply(reply, BL_WIRE_SIZE) != BL_PROTOCOL_OK) return -2;
    if (TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY, NULL, &ns, NULL) == -1) return -2;
    int status = MsgSend(coid, req, len, reply, BL_WIRE_SIZE);
    *err = status == -1 ? errno : 0;
    return status;
}
static int check_reject(int coid, const uint8_t *req, size_t len, int expected) {
    uint8_t reply[BL_WIRE_SIZE]; int err = 0;
    int status = send_request(coid, req, len, reply, &err);
    if (status != -1 || err != expected) return fail("malformed_request");
    printf("REJECTION_OK length=%zu errno=%d\n", len, err); return 0;
}
static int run_checks(int coid, const char *mode) {
    uint8_t req[BL_WIRE_SIZE + 1] = {0}, reply[BL_WIRE_SIZE];
    int broken = !strcmp(mode, "broken"), delayed = !strcmp(mode, "delayed");
    const int32_t operands[] = {21, -21, BL_OPERAND_MIN, BL_OPERAND_MAX};
    size_t count = delayed ? 2u : sizeof operands / sizeof operands[0];
    for (size_t i = 0; i < count; ++i) {
        uint32_t nonce = UINT32_C(0x12345678) + (uint32_t)i;
        if (bl_encode_request(req, BL_WIRE_SIZE, nonce, operands[i]) != BL_PROTOCOL_OK) return fail("encode");
        int err = 0, status = send_request(coid, req, BL_WIRE_SIZE, reply, &err);
        if (delayed) {
            if (status != -1 || err != ETIMEDOUT) return fail("expected_timeout");
            puts("IPC_TIMEOUT_OK"); continue;
        }
        int32_t actual = 0, expected = operands[i] * INT32_C(2);
        bl_protocol_result got = bl_check_reply(reply, sizeof reply, status, nonce, expected, &actual);
        if (got != (broken ? BL_INVALID_RESPONSE : BL_PROTOCOL_OK) || actual != expected - broken) return fail("response");
        printf("RESPONSE_OK reason=%s operand=%d expected=%d actual=%d\n", bl_protocol_reason(got), (int)operands[i], (int)expected, (int)actual);
    }
    if (!strcmp(mode, "healthy")) {
        if (bl_encode_request(req, BL_WIRE_SIZE, 1, 21) != BL_PROTOCOL_OK) return fail("encode");
        if (check_reject(coid, req, 1, EINVAL) || check_reject(coid, req, 15, EINVAL) || check_reject(coid, req, 17, EINVAL)) return 1;
        req[2] = 2;
        if (check_reject(coid, req, 16, EINVAL)) return 1;
        req[2] = 1; req[12] = 1;
        if (check_reject(coid, req, 16, EINVAL)) return 1;
        req[0] = 0; req[1] = 0;
        if (check_reject(coid, req, 16, ENOSYS)) return 1;
        /* Valid request after all rejections proves the service is still usable. */
        if (bl_encode_request(req, BL_WIRE_SIZE, 99, 21) != BL_PROTOCOL_OK) return fail("encode");
        int err = 0, status = send_request(coid, req, BL_WIRE_SIZE, reply, &err);
        int32_t actual = 0;
        if (bl_check_reply(reply, sizeof reply, status, 99, 42, &actual) != BL_PROTOCOL_OK || actual != 42) return fail("post_rejection");
        puts("POST_REJECTION_OK");
    }
    return 0;
}
int main(int argc, char **argv) {
    if (argc != 3) return fail("arguments");
    const char *mode = argv[2];
    if (strcmp(mode,"healthy") && strcmp(mode,"broken") && strcmp(mode,"delayed") && strcmp(mode,"absent")) return fail("mode");
    alarm(10); /* Test watchdog, not production deadline enforcement. */
    int coid = name_open(argv[1], 0);
    if (!strcmp(mode, "absent")) {
        if (coid >= 0) { (void)name_close(coid); return fail("unexpected_endpoint"); }
        if (errno != ENOENT) return fail("absence_errno");
        puts("ABSENCE_OK"); return 0;
    }
    if (coid < 0) return fail("name_open");
    int rc = run_checks(coid, mode);
    if (name_close(coid) == -1) return fail("name_close");
    if (!rc) puts("CLIENT_TEST: PASS");
    return rc;
}
