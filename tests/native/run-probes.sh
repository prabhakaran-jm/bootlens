#!/bin/sh
# Dedicated licensed guest, fresh private directory. Own only these children.
set -u
pid=''
cleanup() { if [ -n "$pid" ]; then kill -TERM "$pid" 2>/dev/null || :; wait "$pid" || :; pid=''; fi; }
trap cleanup EXIT
trap 'exit 2' INT TERM HUP
failed=0
check() {
    label=$1; endpoint=$2; operand=$3; expected=$4; nonce=$5; reason=$6; want=$7; actual=$8; found=$9
    ./bl-probe "$endpoint" "$operand" "$expected" "$nonce" 2000 1000 > "$label.probe.log" 2>&1
    rc=$?
    cat "$label.probe.log"
    prefix="PROBE_RESULT {\"v\":1,\"endpoint\":\"$endpoint\",\"nonce\":$nonce,\"expected\":$expected,\"actual\":$actual,\"discovered\":$found,\"reason\":\"$reason\",\"exit_code\":$want,\"errno\":"
    ok=1
    [ "$rc" -eq "$want" ] || ok=0
    [ "$(grep -c '^PROBE_RESULT ' "$label.probe.log")" -eq 1 ] || ok=0
    grep -Fq "$prefix" "$label.probe.log" || ok=0
    # Installed QNX 8 guest returned ETIMEDOUT=260 in M3.1. Require genuine kernel timeout.
    if [ "$reason" = IPC_TIMEOUT ]; then grep -Fq '"errno":260}' "$label.probe.log" || ok=0; fi
    count=$(grep -c '^PROBE_DISCOVERED$' "$label.probe.log")
    if [ "$found" = true ]; then [ "$count" -eq 1 ] || ok=0; else [ "$count" -eq 0 ] || ok=0; fi
    if [ "$ok" -eq 1 ]; then echo "PROBE_TEST $label PASS"; else echo "PROBE_TEST $label FAIL"; failed=1; fi
}
wait_marker() {
    attempts=0
    while ! grep -q "$1" "$2"; do
        if ! kill -0 "$pid" 2>/dev/null || [ "$attempts" -ge 5 ]; then return 1; fi
        sleep 1; attempts=$((attempts+1))
    done
}
for service in config worker; do
    endpoint="bootlens/$service"
    ./test_service_client "$endpoint" absent || exit 2
    for mode in healthy broken delayed missing; do
        log="$service-$mode.server.log"
        ./bl-"$service" "$mode" > "$log" 2>&1 & pid=$!
        marker='^REGISTERED endpoint='; [ "$mode" != missing ] || marker='^MISSING_REGISTRATION$'
        wait_marker "$marker" "$log" || { cat "$log"; exit 2; }
        case "$mode" in
            healthy) check "$service-healthy" "$endpoint" 21 42 1 FUNCTIONAL_RESPONSE_OK 0 42 true
                check "$service-signed" "$endpoint" -21 -42 2 FUNCTIONAL_RESPONSE_OK 0 -42 true
                check "$service-expect-mismatch" "$endpoint" 21 43 3 INVALID_RESPONSE 1 42 true;;
            broken) check "$service-broken" "$endpoint" 21 42 4 INVALID_RESPONSE 1 41 true;;
            delayed) check "$service-reply-stall" "$endpoint" 21 42 5 IPC_TIMEOUT 1 null true;;
            missing) check "$service-missing" "$endpoint" 21 42 6 MISSING_SERVICE 1 null false;;
        esac
        kill -TERM "$pid" 2>/dev/null || failed=1
        wait "$pid" || failed=1; pid=''
        cat "$log"
        grep -q '^SERVICE_STOPPED$' "$log" || failed=1
        if [ "$mode" = delayed ]; then grep -q '^PULSE UNBLOCK_ACK$' "$log" || failed=1; fi
        ./test_service_client "$endpoint" absent || exit 2
    done
done
endpoint=bootlens/probe_test
for mode in short nonce status terminate send-stall; do
    ./test_service_client "$endpoint" absent || exit 2
    ./test_probe_peer "$mode" > "peer-$mode.log" 2>&1 & pid=$!
    wait_marker '^PEER_REGISTERED$' "peer-$mode.log" || exit 2
    case "$mode" in
        terminate) check "peer-$mode" "$endpoint" 21 42 7 IPC_ERROR 2 null true;;
        send-stall) check "peer-$mode" "$endpoint" 21 42 8 IPC_TIMEOUT 1 null true;;
        *) check "peer-$mode" "$endpoint" 21 42 9 INVALID_PROTOCOL 2 null true;;
    esac
    wait "$pid" || failed=1; pid=''
    cat "peer-$mode.log"
    ./test_service_client "$endpoint" absent || exit 2
done
for bad in endpoint operand nonce deadline; do
    case "$bad" in
        endpoint) set -- ../config 21 42 1 2000 1000;;
        operand) set -- bootlens/config 1000001 42 1 2000 1000;;
        nonce) set -- bootlens/config 21 42 4294967296 2000 1000;;
        deadline) set -- bootlens/config 21 42 1 0 1000;;
    esac
    ./bl-probe "$@" > "bad-$bad.log" 2>&1; rc=$?
    cat "bad-$bad.log"
    if [ "$rc" -eq 2 ] && ! grep -q '^PROBE_DISCOVERED$' "bad-$bad.log" && ! grep -q '^PROBE_RESULT ' "bad-$bad.log"; then
        echo "PROBE_TEST invalid-$bad PASS"
    else echo "PROBE_TEST invalid-$bad FAIL"; failed=1; fi
done
exit "$failed"
