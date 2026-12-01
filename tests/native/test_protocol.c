/* Synthetic portable codec checks, also compilable for the QNX guest. */
#include "protocol.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned checks;
#define CHECK(expr) do { ++checks; if (!(expr)) { \
    fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #expr); exit(1); \
} } while (0)

static const uint32_t nonce = UINT32_C(0x12345678);
static const uint8_t request21[16] = {
    0x4c,0x42,0x01,0x00,0x78,0x56,0x34,0x12,0x15,0,0,0,0,0,0,0
};
static const uint8_t reply42[16] = {
    0x01,0x00,0x4d,0x42,0x78,0x56,0x34,0x12,0x2a,0,0,0,0x42,0x4c,0x52,0x31
};
static const uint8_t request_minus21[16] = {
    0x4c,0x42,0x01,0x00,0x78,0x56,0x34,0x12,0xeb,0xff,0xff,0xff,0,0,0,0
};
static const uint8_t reply_min[16] = {
    0x01,0x00,0x4d,0x42,0x78,0x56,0x34,0x12,0,0,0,0x80,0x42,0x4c,0x52,0x31
};

int main(void) {
    uint8_t buf[17];
    bl_request req = {0, 0};
    int32_t actual = 123;
    CHECK(bl_encode_request(buf, 16, nonce, 21) == BL_PROTOCOL_OK);
    CHECK(memcmp(buf, request21, 16) == 0);
    CHECK(bl_decode_request(request21, 16, &req) == BL_PROTOCOL_OK);
    CHECK(req.nonce == nonce && req.operand == 21);
    CHECK(bl_encode_request(buf, 16, nonce, -21) == BL_PROTOCOL_OK);
    CHECK(memcmp(buf, request_minus21, 16) == 0);
    CHECK(bl_decode_request(buf, 16, &req) == BL_PROTOCOL_OK && req.operand == -21);
    CHECK(bl_encode_reply(buf, 16, nonce, 42) == BL_PROTOCOL_OK);
    CHECK(memcmp(buf, reply42, 16) == 0);
    CHECK(bl_check_reply(reply42, 16, 0, nonce, 42, &actual) == BL_PROTOCOL_OK && actual == 42);
    CHECK(bl_check_reply(reply42, 16, 0, nonce, 41, &actual) == BL_INVALID_RESPONSE && actual == 42);
    CHECK(bl_encode_reply(buf, 16, nonce, INT32_MIN) == BL_PROTOCOL_OK);
    CHECK(memcmp(buf, reply_min, 16) == 0);
    CHECK(bl_check_reply(buf, 16, 0, nonce, INT32_MIN, &actual) == BL_PROTOCOL_OK && actual == INT32_MIN);
    const int32_t operands[] = {BL_OPERAND_MIN, -1, 0, 1, BL_OPERAND_MAX};
    const uint32_t nonces[] = {0, 1, UINT32_MAX};
    for (size_t i = 0; i < sizeof operands / sizeof operands[0]; ++i) {
        for (size_t j = 0; j < sizeof nonces / sizeof nonces[0]; ++j) {
            CHECK(bl_encode_request(buf, 16, nonces[j], operands[i]) == BL_PROTOCOL_OK);
            CHECK(bl_decode_request(buf, 16, &req) == BL_PROTOCOL_OK);
            CHECK(req.nonce == nonces[j] && req.operand == operands[i]);
        }
    }
    const int32_t values[] = {INT32_MIN, -2000001, -1, 0, 41, INT32_MAX};
    for (size_t i = 0; i < sizeof values / sizeof values[0]; ++i) {
        CHECK(bl_encode_reply(buf, 16, nonce, values[i]) == BL_PROTOCOL_OK);
        CHECK(bl_check_reply(buf, 16, 0, nonce, values[i], &actual) == BL_PROTOCOL_OK && actual == values[i]);
    }
    const int32_t invalid[] = {INT32_MIN, BL_OPERAND_MIN - 1, BL_OPERAND_MAX + 1, INT32_MAX};
    for (size_t i = 0; i < sizeof invalid / sizeof invalid[0]; ++i) {
        memset(buf, 0xa5, sizeof buf);
        CHECK(bl_encode_request(buf, 16, nonce, invalid[i]) == BL_INVALID_PROTOCOL && buf[0] == 0xa5);
        memcpy(buf, request21, 16);
        uint32_t u = (uint32_t)invalid[i];
        for (unsigned j = 0; j < 4; ++j) buf[8+j] = (uint8_t)(u >> (8u*j));
        req = (bl_request){99, 77};
        CHECK(bl_decode_request(buf, 16, &req) == BL_INVALID_PROTOCOL && req.nonce == 99 && req.operand == 77);
    }
    for (size_t len = 0; len <= 17; ++len) {
        if (len == 16) continue;
        memset(buf, 0xa5, sizeof buf);
        CHECK(bl_encode_request(buf, len, nonce, 21) == BL_INVALID_PROTOCOL && buf[0] == 0xa5);
        CHECK(bl_decode_request(buf, len, &req) == BL_INVALID_PROTOCOL);
        CHECK(bl_encode_reply(buf, len, nonce, 42) == BL_INVALID_PROTOCOL);
        CHECK(bl_prepare_reply(buf, len) == BL_INVALID_PROTOCOL);
        CHECK(bl_check_reply(buf, len, 0, nonce, 42, &actual) == BL_INVALID_PROTOCOL);
    }
    for (size_t i = 0; i < 16; ++i) {
        if (i >= 4 && i < 12) continue;
        memcpy(buf, request21, 16); buf[i] ^= 1;
        CHECK(bl_decode_request(buf, 16, &req) == BL_INVALID_PROTOCOL);
    }
    for (size_t i = 0; i < 16; ++i) {
        if (i >= 8 && i < 12) continue;
        memcpy(buf, reply42, 16); buf[i] ^= 1; actual = 123;
        CHECK(bl_check_reply(buf, 16, 0, nonce, 42, &actual) == BL_INVALID_PROTOCOL && actual == 123);
    }
    for (size_t len = 0; len < 16; ++len) {
        CHECK(bl_prepare_reply(buf, 16) == BL_PROTOCOL_OK);
        memcpy(buf, reply42, len); actual = 123;
        CHECK(bl_check_reply(buf, 16, 0, nonce, 42, &actual) == BL_INVALID_PROTOCOL && actual == 123);
    }
    CHECK(bl_check_reply(reply42, 16, 1, nonce, 42, &actual) == BL_INVALID_PROTOCOL);
    CHECK(bl_check_reply(reply42, 16, 0, nonce + 1, 42, &actual) == BL_INVALID_PROTOCOL);
    CHECK(bl_encode_request(NULL, 16, nonce, 21) == BL_INVALID_PROTOCOL);
    CHECK(bl_decode_request(NULL, 16, &req) == BL_INVALID_PROTOCOL);
    CHECK(bl_decode_request(request21, 16, NULL) == BL_INVALID_PROTOCOL);
    CHECK(bl_encode_reply(NULL, 16, nonce, 42) == BL_INVALID_PROTOCOL);
    CHECK(bl_prepare_reply(NULL, 16) == BL_INVALID_PROTOCOL);
    CHECK(bl_check_reply(NULL, 16, 0, nonce, 42, &actual) == BL_INVALID_PROTOCOL);
    CHECK(bl_check_reply(reply42, 16, 0, nonce, 42, NULL) == BL_INVALID_PROTOCOL);
    CHECK(strcmp(bl_protocol_reason(BL_PROTOCOL_OK), "FUNCTIONAL_RESPONSE_OK") == 0);
    CHECK(strcmp(bl_protocol_reason(BL_INVALID_RESPONSE), "INVALID_RESPONSE") == 0);
    CHECK(strcmp(bl_protocol_reason(BL_INVALID_PROTOCOL), "INVALID_PROTOCOL") == 0);
    CHECK(strcmp(bl_protocol_reason((bl_protocol_result)99), "INTERNAL_ERROR") == 0);
    printf("PROTOCOL_TESTS: PASS (%u checks)\n", checks);
    return 0;
}
