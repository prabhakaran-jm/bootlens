#!/bin/sh
# Run only in the dedicated licensed guest, from a fresh private directory.
set -eu
for scenario in healthy broken early delayed missing invalid-plan; do
    ./test_service_client bootlens/config absent
    ./test_service_client bootlens/worker absent
    echo "EVENT_BEGIN $scenario"
    rc=0
    ./bl-supervisor-local "$scenario.run" || rc=$?
    echo "EVENT_END $scenario $rc"
    ./test_service_client bootlens/config absent
    ./test_service_client bootlens/worker absent
done
# The two following cases use synthetic child programs, not native IPC.
for scenario in inject force; do
    mkdir -m 700 "test-$scenario"
    cp bl-supervisor-local "test-$scenario/"
    cp test_event_peer "test-$scenario/bl-config"
    cp test_event_peer "test-$scenario/bl-worker"
    cp test_event_peer "test-$scenario/bl-probe"
    cp "$scenario.run" "test-$scenario/"
    echo "EVENT_BEGIN $scenario"
    rc=0
    (cd "test-$scenario"; : > "$scenario"; ./bl-supervisor-local "$scenario.run") || rc=$?
    echo "EVENT_END $scenario $rc"
done
# This is only completion of collection, not the test verdict.
echo 'EVENT_COLLECTION: COMPLETE'
