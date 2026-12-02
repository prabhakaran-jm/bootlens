#ifndef BOOTLENS_PROTOCOL_H
#define BOOTLENS_PROTOCOL_H

#include <stddef.h>
#include <stdint.h>

#define BL_WIRE_SIZE 16u
#define BL_PROTOCOL_VERSION UINT16_C(1)
#define BL_REQUEST_TYPE UINT16_C(0x424c)
#define BL_REPLY_TYPE UINT16_C(0x424d)
#define BL_REPLY_TRAILER UINT32_C(0x31524c42)
#define BL_REPLY_SENTINEL UINT8_C(0xa5)
#define BL_OPERAND_MIN (-INT32_C(1000000))
#define BL_OPERAND_MAX INT32_C(1000000)

/* Values match the readiness exit-code convention, not a release verdict. */
typedef enum {
    BL_PROTOCOL_OK = 0,
    BL_INVALID_RESPONSE = 1,
    BL_INVALID_PROTOCOL = 2
} bl_protocol_result;

typedef struct {
    uint32_t nonce;
    int32_t operand;
} bl_request;

/* Exact length required. Outputs are unchanged on malformed input. */
bl_protocol_result bl_encode_request(uint8_t *out, size_t len,
                                     uint32_t nonce, int32_t operand);
bl_protocol_result bl_decode_request(const uint8_t *wire, size_t len,
                                     bl_request *out);
bl_protocol_result bl_encode_reply(uint8_t *out, size_t len,
                                   uint32_t nonce, int32_t value);
bl_protocol_result bl_prepare_reply(uint8_t *out, size_t len);
/* Call only after successful transport; status must be EOK (zero).
 * actual is written on both valid outcomes, never on malformed input.
 * len is available bytes, not necessarily actual IPC reply size. */
bl_protocol_result bl_check_reply(const uint8_t *wire, size_t len,
                                  int status, uint32_t nonce,
                                  int32_t expected, int32_t *actual);
const char *bl_protocol_reason(bl_protocol_result result);

#endif
