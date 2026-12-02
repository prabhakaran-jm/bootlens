#!/bin/sh
# Dedicated guest, fresh directory, real binaries. No global process kills.
set -eu
for mode in healthy broken early delayed missing; do
    echo "===== PLAN $mode ====="
    ./test_service_client bootlens/config absent
    ./test_service_client bootlens/worker absent
    ./test_plan_driver "$mode" "$mode.plan"
    ./test_service_client bootlens/config absent
    ./test_service_client bootlens/worker absent
done
echo 'PLAN_HARNESS: PASS (5 scenarios)'
