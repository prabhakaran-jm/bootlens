# Native IPC protocol v1 (M3.2)

Normative wire layout for design v0.2.0 §5.2. Exactly 16 octets, little-endian. Constants selected at M3.2 (deferred by M2.1). No native struct serialization.

| Offset | Width | Request | Reply |
|---:|---:|---|---|
| 0 | 2 | type 0x424c | version 1 |
| 2 | 2 | version 1 | type 0x424d |
| 4 | 4 | nonce uint32 | matching nonce uint32 |
| 8 | 4 | operand int32 | value int32 |
| 12 | 4 | reserved zero | trailer 0x31524c42 (BLR1) |

Operand inclusive range -1000000 to 1000000, matching the contract. All signed int32 reply values are representable. Nonce uniqueness is the future supervisor's responsibility; the codec accepts the full uint32 domain and verifies correlation, not authenticity. QNX compilation checks both message types against the installed `_IO_MAX`.

Synthetic golden byte vectors (nonce 0x12345678):

- Request 21: `4c420100785634121500000000000000`
- Request -21: `4c42010078563412ebffffff00000000`
- Reply 42: `01004d42785634122a000000424c5231`
- Reply INT32_MIN: `01004d427856341200000080424c5231`

The codec returns 0 for valid matched reply, 1 for valid wrong value, 2 for malformed protocol. Reasons are FUNCTIONAL_RESPONSE_OK, INVALID_RESPONSE and INVALID_PROTOCOL respectively. Request encode/decode and reply preparation only return 0 or 2; success there is not readiness. Actual value is assigned only for a structurally valid reply. Caller handles negative MsgSend errors (ETIMEDOUT vs IPC_ERROR) before calling bl_check_reply; nonzero successful transport status is invalid protocol. Prepare the full reply buffer with 0xa5 before sending. QNX does not supply arbitrary reply length through this codec; sentinel/trailer detect the tested prefix truncations, not every malformed or malicious reply. The controlled service must reply with exactly 16 bytes. Server must validate actual source and received message lengths using QNX metadata before decoding. No runtime IPC or security attestation in this task.

Run synthetic codec tests on Linux: `cc -std=c11 -Wall -Wextra -Werror -Wpedantic -I native native/protocol.c tests/native/test_protocol.c -o /private/path/test_protocol && /private/path/test_protocol`. Run on QNX after compiling the same sources with `qcc -Vgcc_ntox86_64 -std=gnu11 -Wall -Wextra -Werror -I native ...`. Keep compiled binaries and actual guest observations outside Git. The test is standalone, not part of the SDK-independent pytest count.
