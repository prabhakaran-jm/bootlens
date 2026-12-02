# M3.1 local named IPC spike

Source-only experimental fixture. Separate server and probe invocations use local named IPC, not inherited channel IDs. Run only in the existing dedicated licensed guest. No security policy changes. Successful registration demonstrates the current process can register a public named channel in this guest; it does not establish general permissions or authenticate an endpoint.

Build with `qcc -Vgcc_ntox86_64 -Wall -Wextra -Werror -std=gnu11 spike.c -o /private/path/spike`. Copy the executable and run-spike.sh to a unique private guest directory. Run `sh run-spike.sh UNIQUE-SUFFIX`. Keep outputs and executable outside Git. The script checks result markers, exit codes, disconnect and unblock handling, and namespace cleanup. An alarm death or outer timeout is an infrastructure failure, not a valid readiness failure.

The reply-stall server intentionally withholds a response while continuing to receive pulses. It checks the pending unblock flag and propagates the kernel's error via MsgError(rcvid, -1). This tests the REPLY-blocked path; SEND-blocked and unresponsive-server watchdog cases remain for later tasks. The request is deliberately a temporary 8-byte same-architecture struct, not the M3.2 16-byte protocol. The probe watchdog is process-local and not the production supervisor. No hard-real-time claim.

See QNX SDP 8.0 C Library Reference: name_attach, name_open, TimerTimeout, MsgError, MsgInfo. Actual compiler, runtime and permission verification must occur on the installed target. Do not publish actual observations without resolving publication permission.

## Revision v2: QNX 8 receive-ID width

Use the full `sival_long` payload for the unblock receive ID on QNX 8 x86-64. Compile-time checks enforce matching 64-bit widths. `MsgInfo()` is successful on any return other than -1. The server records the pending and pulse receive IDs and the unblock flag before acknowledging only a matching, still-pending request. The probe and harness verdict rules are unchanged. A real kernel-propagated ETIMEDOUT, acknowledgement, disconnect and clean server exit are still required for the reply-stall test.

References: [QNX 8 migration: receive ID data type](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.qnxsdp.migration/topic/kernel.html), [pulse payload](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/p/_pulse.html), [MsgInfo](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/m/msginfo.html), [MsgError](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/m/msgerror.html).
