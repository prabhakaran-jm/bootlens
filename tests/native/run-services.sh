#!/bin/sh
# Test only in dedicated guest, in a fresh private directory.
set -u
pid=''
cleanup() {
    if [ -n "$pid" ]; then kill -TERM "$pid" 2>/dev/null || :; wait "$pid" || :; pid=''; fi
}
trap cleanup EXIT
trap 'exit 2' INT TERM HUP
failed=0
for service in config worker; do
    endpoint="bootlens/$service"
    for mode in healthy broken delayed missing; do
        echo "===== $service $mode ====="
        if ! ./test_service_client "$endpoint" absent; then echo "SERVICE_TEST $service $mode FAIL preexisting_endpoint"; exit 1; fi
        log="$service-$mode.server.log"
        ./bl-"$service" "$mode" > "$log" 2>&1 &
        pid=$!
        marker='^REGISTERED endpoint='
        [ "$mode" != missing ] || marker='^MISSING_REGISTRATION$'
        attempts=0
        while ! grep -q "$marker" "$log"; do
            if ! kill -0 "$pid" 2>/dev/null || [ "$attempts" -ge 5 ]; then break; fi
            sleep 1; attempts=$((attempts+1))
        done
        ok=1
        if ! grep -q "$marker" "$log"; then ok=0; fi
        client_mode="$mode"
        [ "$mode" != missing ] || client_mode=absent
        if [ "$ok" -eq 1 ]; then
            ./test_service_client "$endpoint" "$client_mode" > "$service-$mode.client.log" 2>&1 || ok=0
            cat "$service-$mode.client.log"
        fi
        if [ "$mode" != missing ] && [ "$ok" -eq 1 ]; then
            attempts=0
            while ! grep -q '^PULSE DISCONNECT$' "$log"; do
                if ! kill -0 "$pid" 2>/dev/null || [ "$attempts" -ge 3 ]; then break; fi
                sleep 1; attempts=$((attempts+1))
            done
        fi
        kill -TERM "$pid" 2>/dev/null || ok=0
        wait "$pid" || ok=0
        pid=''
        cat "$log"
        grep -q '^SERVICE_STOPPED$' "$log" || ok=0
        if [ "$mode" != missing ]; then
            grep -q '^DETACHED$' "$log" || ok=0
            grep -q '^PULSE DISCONNECT$' "$log" || ok=0
        fi
        if [ "$mode" = delayed ]; then
            [ "$(grep -c '^PULSE UNBLOCK_ACK$' "$log")" -eq 2 ] || ok=0
        fi
        if [ "$mode" = healthy ]; then
            [ "$(grep -c '^REJECT INVALID_PROTOCOL$' "$log")" -eq 5 ] || ok=0
            grep -q '^REJECT SYSTEM$' "$log" || ok=0
        fi
        ./test_service_client "$endpoint" absent || ok=0
        if [ "$ok" -eq 1 ]; then echo "SERVICE_TEST $service $mode PASS"; else echo "SERVICE_TEST $service $mode FAIL"; failed=1; fi
    done
    ./bl-"$service" invalid > "$service-invalid.log" 2>&1
    rc=$?
    cat "$service-invalid.log"
    if [ "$rc" -eq 2 ] && grep -q 'stage=mode' "$service-invalid.log"; then
        echo "SERVICE_TEST $service invalid-mode PASS"
    else echo "SERVICE_TEST $service invalid-mode FAIL"; failed=1; fi
done
exit "$failed"
