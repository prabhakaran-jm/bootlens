/* Test-only fault peer. Never installed in production IFS. */
#include "protocol.h"
#include <sys/iofunc.h>
#include <sys/dispatch.h>
#include <sys/neutrino.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
union incoming { struct _pulse pulse; uint8_t wire[BL_WIRE_SIZE]; };
int main(int argc, char **argv) {
    if (argc != 2) return 2;
    int stall = !strcmp(argv[1], "send-stall"), short_reply = !strcmp(argv[1], "short"),
        wrong_nonce = !strcmp(argv[1], "nonce"), die = !strcmp(argv[1], "terminate"),
        status = !strcmp(argv[1], "status");
    if (!stall && !short_reply && !wrong_nonce && !die && !status) return 2;
    alarm(12);
    setvbuf(stdout, NULL, _IONBF, 0);
    name_attach_t *a = name_attach(NULL, "bootlens/probe_test", 0);
    if (!a) return 2;
    puts("PEER_REGISTERED");
    if (stall) {
        /* No MsgReceive on this channel: client must time out in SEND. */
        puts("PEER_NO_RECEIVE");
        sleep(4);
        return name_detach(a, 0) == -1 ? 2 : 0;
    }
    int result = 2;
    for (;;) {
        union incoming m = {0}; struct _msg_info info = {0};
        rcvid_t id = MsgReceive(a->chid, &m, sizeof m, &info);
        if (id < 0) break;
        if (id == 0) {
            if (m.pulse.code == _PULSE_CODE_DISCONNECT && ConnectDetach(m.pulse.scoid) == -1) break;
            continue;
        }
        bl_request req;
        if (info.msglen != (int)BL_WIRE_SIZE || info.srcmsglen != (int)BL_WIRE_SIZE || bl_decode_request(m.wire, BL_WIRE_SIZE, &req) != BL_PROTOCOL_OK) {
            if (MsgError(id, EINVAL) == -1) break;
            continue;
        }
        if (die) { puts("PEER_TERMINATE"); _exit(0); }
        uint8_t reply[BL_WIRE_SIZE];
        if (bl_encode_reply(reply, sizeof reply, req.nonce + (uint32_t)wrong_nonce, req.operand * INT32_C(2)) != BL_PROTOCOL_OK) break;
        if (MsgReply(id, status ? 1 : 0, reply, short_reply ? 15u : sizeof reply) == -1) break;
        puts("PEER_REPLIED"); result = 0;
        break;
    }
    if (name_detach(a, 0) == -1) result = 2;
    return result;
}
