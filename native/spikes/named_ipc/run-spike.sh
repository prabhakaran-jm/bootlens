#!/bin/sh
# Run only in an isolated licensed QNX guest, from the unique transfer directory.
set -u
id
uname -a
pwd
case "${1:-}" in ''|*[!a-zA-Z0-9-]*) echo 'Invalid run suffix'; exit 2;; esac
prefix="bootlens-spike-$1"
failed=0
for mode in healthy broken reply-stall terminate missing; do
    endpoint="$prefix-$mode"
    echo "===== $mode ====="
    if [ -e "/dev/name/local/$endpoint" ]; then
        echo "TEST_RESULT $mode FAIL endpoint_exists"; failed=1; continue
    fi
    if [ "$mode" != missing ]; then
        ./spike server "$endpoint" "$mode" > "$mode.server.log" 2>&1 &
        server_pid=$!
        attempts=0
        while ! grep -q '^REGISTERED ' "$mode.server.log"; do
            if ! kill -0 "$server_pid" 2>/dev/null || [ "$attempts" -ge 5 ]; then break; fi
            sleep 1
            attempts=$((attempts + 1))
        done
        if ! grep -q '^REGISTERED ' "$mode.server.log"; then
            # Server owns an independent 15-second alarm; reap it without global kills.
            wait "$server_pid" || :
            cat "$mode.server.log"
            echo "TEST_RESULT $mode FAIL registration"; failed=1; continue
        fi
    fi
    ./spike probe "$endpoint" > "$mode.probe.log" 2>&1
    probe_rc=$?
    cat "$mode.probe.log"
    server_rc=0
    if [ "$mode" != missing ]; then
        wait "$server_pid" || server_rc=$?
        cat "$mode.server.log"
    fi
    echo "PROBE_RC=$probe_rc SERVER_RC=$server_rc"
    ok=0
    case "$mode" in
        healthy) [ "$probe_rc" -eq 0 ] && grep -q '^RESULT FUNCTIONAL_RESPONSE_OK expected=42 actual=42 ' "$mode.probe.log" && ok=1;;
        broken) [ "$probe_rc" -eq 1 ] && grep -q '^RESULT INVALID_RESPONSE expected=42 actual=41 ' "$mode.probe.log" && ok=1;;
        reply-stall) [ "$probe_rc" -eq 1 ] && grep -q '^RESULT IPC_TIMEOUT ' "$mode.probe.log" && grep -q '^PULSE UNBLOCK_ACK$' "$mode.server.log" && ok=1;;
        terminate) [ "$probe_rc" -eq 2 ] && grep -q '^RESULT IPC_ERROR ' "$mode.probe.log" && grep -q '^SERVER_TERMINATING_WITHOUT_REPLY$' "$mode.server.log" && ok=1;;
        missing) [ "$probe_rc" -eq 1 ] && grep -q '^RESULT MISSING_SERVICE ' "$mode.probe.log" && ok=1;;
    esac
    if [ "$mode" != missing ]; then
        [ "$server_rc" -eq 0 ] || ok=0
        grep -q '^CONNECTION_CLOSED$' "$mode.probe.log" || ok=0
        if [ "$mode" != terminate ]; then
            grep -q '^PULSE DISCONNECT$' "$mode.server.log" || ok=0
            grep -q '^DETACHED$' "$mode.server.log" || ok=0
        fi
        [ ! -e "/dev/name/local/$endpoint" ] || ok=0
    fi
    if [ "$ok" -eq 1 ]; then echo "TEST_RESULT $mode PASS"; else echo "TEST_RESULT $mode FAIL"; failed=1; fi
done
exit "$failed"
