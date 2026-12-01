#include "protocol.h"
#include <limits.h>
#include <string.h>

#ifdef __QNXNTO__
#include <sys/iomsg.h>
_Static_assert(BL_REQUEST_TYPE > _IO_MAX, "request must be application type");
_Static_assert(BL_REPLY_TYPE > _IO_MAX, "reply must be application type");
#endif

_Static_assert(CHAR_BIT == 8, "8-bit bytes required");
_Static_assert(sizeof(uint16_t) == 2 && sizeof(uint32_t) == 4 &&
               sizeof(int32_t) == 4, "fixed-width protocol types required");
_Static_assert(BL_WIRE_SIZE == 16, "wire size must be 16 bytes");

static void put16(uint8_t *p, uint16_t v) {
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}
static void put32(uint8_t *p, uint32_t v) {
    for (unsigned i = 0; i < 4; ++i) p[i] = (uint8_t)(v >> (8u * i));
}
static uint16_t get16(const uint8_t *p) {
    return (uint16_t)((uint16_t)p[0] | (uint16_t)((uint16_t)p[1] << 8));
}
static uint32_t get32(const uint8_t *p) {
    uint32_t v = 0;
    for (unsigned i = 0; i < 4; ++i) v |= (uint32_t)p[i] << (8u * i);
    return v;
}
static int32_t get_signed32(const uint8_t *p) {
    uint32_t u = get32(p);
    /* Avoid implementation-defined unsigned-to-signed conversion. */
    if (u <= (uint32_t)INT32_MAX) return (int32_t)u;
    return -INT32_C(1) - (int32_t)(UINT32_MAX - u);
}
static int valid_operand(int32_t operand) {
    return operand >= BL_OPERAND_MIN && operand <= BL_OPERAND_MAX;
}

bl_protocol_result bl_encode_request(uint8_t *out, size_t len,
                                     uint32_t nonce, int32_t operand) {
    if (!out || len != BL_WIRE_SIZE || !valid_operand(operand))
        return BL_INVALID_PROTOCOL;
    put16(out, BL_REQUEST_TYPE);
    put16(out + 2, BL_PROTOCOL_VERSION);
    put32(out + 4, nonce);
    put32(out + 8, (uint32_t)operand);
    put32(out + 12, 0);
    return BL_PROTOCOL_OK;
}
bl_protocol_result bl_decode_request(const uint8_t *wire, size_t len,
                                     bl_request *out) {
    if (!wire || !out || len != BL_WIRE_SIZE) return BL_INVALID_PROTOCOL;
    if (get16(wire) != BL_REQUEST_TYPE ||
        get16(wire + 2) != BL_PROTOCOL_VERSION || get32(wire + 12) != 0)
        return BL_INVALID_PROTOCOL;
    int32_t operand = get_signed32(wire + 8);
    if (!valid_operand(operand)) return BL_INVALID_PROTOCOL;
    *out = (bl_request){get32(wire + 4), operand};
    return BL_PROTOCOL_OK;
}
bl_protocol_result bl_encode_reply(uint8_t *out, size_t len,
                                   uint32_t nonce, int32_t value) {
    if (!out || len != BL_WIRE_SIZE) return BL_INVALID_PROTOCOL;
    put16(out, BL_PROTOCOL_VERSION);
    put16(out + 2, BL_REPLY_TYPE);
    put32(out + 4, nonce);
    put32(out + 8, (uint32_t)value);
    put32(out + 12, BL_REPLY_TRAILER);
    return BL_PROTOCOL_OK;
}
bl_protocol_result bl_prepare_reply(uint8_t *out, size_t len) {
    if (!out || len != BL_WIRE_SIZE) return BL_INVALID_PROTOCOL;
    memset(out, BL_REPLY_SENTINEL, len);
    return BL_PROTOCOL_OK;
}
bl_protocol_result bl_check_reply(const uint8_t *wire, size_t len,
                                  int status, uint32_t nonce,
                                  int32_t expected, int32_t *actual) {
    if (!wire || !actual || len != BL_WIRE_SIZE || status != 0)
        return BL_INVALID_PROTOCOL;
    if (get16(wire) != BL_PROTOCOL_VERSION || get16(wire + 2) != BL_REPLY_TYPE ||
        get32(wire + 4) != nonce || get32(wire + 12) != BL_REPLY_TRAILER)
        return BL_INVALID_PROTOCOL;
    *actual = get_signed32(wire + 8);
    return *actual == expected ? BL_PROTOCOL_OK : BL_INVALID_RESPONSE;
}
const char *bl_protocol_reason(bl_protocol_result result) {
    switch (result) {
        case BL_PROTOCOL_OK: return "FUNCTIONAL_RESPONSE_OK";
        case BL_INVALID_RESPONSE: return "INVALID_RESPONSE";
        case BL_INVALID_PROTOCOL: return "INVALID_PROTOCOL";
        default: return "INTERNAL_ERROR";
    }
}
