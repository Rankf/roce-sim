#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
COMMAND=${1:-all}
cd "$ROOT"
mkdir -p results/auth/unit

check_config() {
    python3 analysis/auth_oracle.py check-config
    for config in configs/auth/rnic_single_rw.conf \
            configs/auth/rnic_single_read_only.conf \
            configs/auth/rnic_multipacket_rw.conf; do
        python3 analysis/auth_oracle.py check-config --config "$config"
    done
    python3 analysis/auth_layout.py check --output results/auth/layout.json
}

correctness() {
    g++ -std=c++11 -Wall -Wextra -Werror -pedantic \
        -I model/csrna/src -I model/csrna/build/X86 \
        tests/auth_semantics_test.cc model/csrna/src/dev/rdma/auth_store.cc \
        model/csrna/src/dev/rdma/auth_metadata.cc \
        -o results/auth/unit/auth_semantics_test
    ./results/auth/unit/auth_semantics_test | tee results/auth/unit/semantics.log
    g++ -std=c++11 -Wall -Wextra -Werror -pedantic \
        -I model/csrna/src -I model/csrna/build/X86 \
        tests/auth_engine_test.cc model/csrna/src/dev/rdma/auth_store.cc \
        model/csrna/src/dev/rdma/auth_metadata.cc \
        model/csrna/src/dev/rdma/auth_engine.cc \
        -o results/auth/unit/auth_engine_test
    ./results/auth/unit/auth_engine_test | tee results/auth/unit/engine.log
    python3 analysis/auth_oracle.py self-test | tee results/auth/unit/oracle.log
    python3 analysis/auth_layout.py check --output results/auth/layout.json \
        | tee results/auth/unit/layout.log
    python3 analysis/check_auth.py
}

integration() {
    mkdir -p results/auth/integration
    for operation in read write; do
        RUN_ID="auth-integration-off-$operation" FIXED_WR_NUM=4 \
            ./scripts/run_rc.sh "$operation" \
            > "results/auth/integration/off-$operation.console.log" 2>&1
    done
    python3 analysis/check_fixed_rc.py results/auth-integration-off-read \
        results/auth-integration-off-write

    for operation in read write; do
        RUN_ID="auth-integration-allow-$operation" FIXED_WR_NUM=4 ENABLE_AUTH=1 \
            AUTH_CONFIG="$ROOT/configs/auth/rnic_single_rw.conf" DEBUG_FLAGS=Auth \
            ./scripts/run_rc.sh "$operation" \
            > "results/auth/integration/allow-$operation.console.log" 2>&1
    done
    python3 analysis/check_auth_integration.py allow results/auth-integration-allow-read \
        results/auth-integration-allow-write

    RUN_ID=auth-integration-deny-read FIXED_WR_NUM=4 ENABLE_AUTH=1 \
        AUTH_CONFIG="$ROOT/configs/auth/probe_empty.conf" DEBUG_FLAGS=Auth \
        ./scripts/run_rc.sh read > results/auth/integration/deny-read.console.log 2>&1
    RUN_ID=auth-integration-deny-write FIXED_WR_NUM=4 ENABLE_AUTH=1 \
        AUTH_CONFIG="$ROOT/configs/auth/rnic_single_read_only.conf" DEBUG_FLAGS=Auth \
        ./scripts/run_rc.sh write > results/auth/integration/deny-write.console.log 2>&1
    python3 analysis/check_auth_integration.py deny results/auth-integration-deny-read \
        results/auth-integration-deny-write

    RUN_ID=auth-integration-multipacket-write PROTECT_MODE=20 ENABLE_AUTH=1 \
        AUTH_CONFIG="$ROOT/configs/auth/rnic_multipacket_rw.conf" DEBUG_FLAGS=Auth \
        ./scripts/run_rc.sh write > results/auth/integration/multipacket-write.console.log 2>&1
    RUN_ID=auth-integration-multipacket-read PROTECT_MODE=21 ENABLE_AUTH=1 \
        AUTH_CONFIG="$ROOT/configs/auth/rnic_multipacket_rw.conf" DEBUG_FLAGS=Auth \
        ./scripts/run_rc.sh read > results/auth/integration/multipacket-read.console.log 2>&1
    python3 analysis/check_protection.py results/auth-integration-multipacket-write \
        results/auth-integration-multipacket-read
    for log in results/auth-integration-multipacket-{read,write}/simulation.log; do
        grep -q 'AUTH_ADMIT' "$log"
        if grep -q 'AUTH_DENY' "$log"; then
            echo "Unexpected authorization denial in $log" >&2
            exit 1
        fi
    done
    echo 'AUTH_INTEGRATION=PASS'
}

timing() {
    mkdir -p results/auth/timing
    for operation in read write; do
        RUN_ID="auth-timing-allow-$operation" FIXED_WR_NUM=4 ENABLE_AUTH=1 \
            ENABLE_AUTH_TIMING=1 AUTH_CONFIG="$ROOT/configs/auth/rnic_single_rw.conf" \
            DEBUG_FLAGS=Auth ./scripts/run_rc.sh "$operation" \
            > "results/auth/timing/allow-$operation.console.log" 2>&1
    done
    python3 analysis/check_auth_integration.py allow results/auth-timing-allow-read \
        results/auth-timing-allow-write

    RUN_ID=auth-timing-deny-read FIXED_WR_NUM=4 ENABLE_AUTH=1 ENABLE_AUTH_TIMING=1 \
        AUTH_CONFIG="$ROOT/configs/auth/probe_empty.conf" DEBUG_FLAGS=Auth \
        ./scripts/run_rc.sh read > results/auth/timing/deny-read.console.log 2>&1
    RUN_ID=auth-timing-deny-write FIXED_WR_NUM=4 ENABLE_AUTH=1 ENABLE_AUTH_TIMING=1 \
        AUTH_CONFIG="$ROOT/configs/auth/rnic_single_read_only.conf" DEBUG_FLAGS=Auth \
        ./scripts/run_rc.sh write > results/auth/timing/deny-write.console.log 2>&1
    python3 analysis/check_auth_integration.py deny results/auth-timing-deny-read \
        results/auth-timing-deny-write

    RUN_ID=auth-timing-multipacket-write PROTECT_MODE=20 ENABLE_AUTH=1 \
        ENABLE_AUTH_TIMING=1 AUTH_CONFIG="$ROOT/configs/auth/rnic_multipacket_rw.conf" \
        DEBUG_FLAGS=Auth ./scripts/run_rc.sh write \
        > results/auth/timing/multipacket-write.console.log 2>&1
    RUN_ID=auth-timing-multipacket-read PROTECT_MODE=21 ENABLE_AUTH=1 \
        ENABLE_AUTH_TIMING=1 AUTH_CONFIG="$ROOT/configs/auth/rnic_multipacket_rw.conf" \
        DEBUG_FLAGS=Auth ./scripts/run_rc.sh read \
        > results/auth/timing/multipacket-read.console.log 2>&1
    python3 analysis/check_protection.py results/auth-timing-multipacket-write \
        results/auth-timing-multipacket-read
    for log in results/auth-timing-multipacket-{read,write}/simulation.log; do
        grep -q 'AUTH_ADMIT' "$log"
        grep -q 'AUTH_METADATA_ISSUE' "$log"
        grep -q 'AUTH_METADATA_RESPONSE' "$log"
        if grep -q 'AUTH_DENY' "$log"; then
            echo "Unexpected authorization denial in $log" >&2
            exit 1
        fi
    done
    echo 'AUTH_TIMING=PASS'
}

capacity() {
    g++ -std=c++11 -Wall -Wextra -Werror -pedantic \
        -I model/csrna/src -I model/csrna/build/X86 \
        tests/auth_capacity_test.cc model/csrna/src/dev/rdma/auth_store.cc \
        model/csrna/src/dev/rdma/auth_metadata.cc \
        model/csrna/src/dev/rdma/auth_engine.cc \
        -o results/auth/unit/auth_capacity_test
    ./results/auth/unit/auth_capacity_test "$@" | tee results/auth/capacity-v01/summary.log
    python3 analysis/check_auth_capacity.py
}

dynamic() {
    for operation in read write; do
        RUN_ID="auth-dynamic-$operation-v2" FIXED_WR_NUM=100 ENABLE_AUTH=1 \
            ENABLE_AUTH_TIMING=1 AUTH_CONFIG="$ROOT/configs/auth/rnic_single_rw.conf" \
            AUTH_TRACE="$ROOT/configs/auth/dynamic_trace.conf" DEBUG_FLAGS=Auth \
            ./scripts/run_rc.sh "$operation" \
            > "results/auth/dynamic-$operation-v2-console.log" 2>&1
    done
    python3 analysis/check_auth_dynamic.py
}

probe() {
    OUTDIR="$ROOT/results/auth-full-probe" MAX_TICKS=20000000000000 \
        ENABLE_AUTH=1 ENABLE_AUTH_TIMING=1 AUTH_MATRIX_MODE=100 \
        AUTH_CONFIG="$ROOT/configs/auth/probe_empty.conf" \
        ./scripts/run_switch.sh auth-matrix > results/auth/full-probe-console.log 2>&1
    python3 analysis/auth_full_config.py \
        results/auth-full-probe/auth-matrix/simulation.log \
        results/auth/full-generated.conf
    python3 analysis/auth_oracle.py check-config --config results/auth/full-generated.conf
}

matrix() {
    python3 analysis/auth_full_config.py \
        results/auth-full-probe/auth-matrix/simulation.log \
        results/auth/full-generated.conf
    python3 analysis/auth_oracle.py check-config --config results/auth/full-generated.conf
    for spec in u01:100 u04:101 h04:102; do
        local tag=${spec%%:*}
        local mode=${spec##*:}
        local outdir="$ROOT/results/auth-full-$tag"
        OUTDIR="$outdir" MAX_TICKS=20000000000000 ENABLE_AUTH=1 \
            ENABLE_AUTH_TIMING=1 AUTH_MATRIX_MODE="$mode" \
            AUTH_CONFIG="$ROOT/results/auth/full-generated.conf" \
            ./scripts/run_switch.sh auth-matrix > "results/auth/matrix-$tag-console.log" 2>&1
    done
    OUTDIR="$ROOT/results/auth-full-negative" MAX_TICKS=20000000000000 \
        ENABLE_AUTH=1 ENABLE_AUTH_TIMING=1 AUTH_MATRIX_MODE=103 \
        AUTH_MATRIX_OP_MODE=0 AUTH_CONFIG="$ROOT/results/auth/full-generated.conf" \
        ./scripts/run_switch.sh auth-matrix > results/auth/matrix-negative-console.log 2>&1
    python3 analysis/check_auth_matrix.py
}

case "$COMMAND" in
    check-config) check_config ;;
    semantics|correctness) correctness ;;
    integrate) integration ;;
    timing) timing ;;
    dynamic) dynamic ;;
    probe) probe ;;
    matrix) matrix ;;
    all) check_config; correctness ;;
    capacity) capacity "${@:2}" ;;
    calibrate)
        echo "AUTH_COMMAND_NOT_IMPLEMENTED=$COMMAND (calibration is included in capacity)" >&2
        exit 2
        ;;
    *) echo "Usage: $0 [all|check-config|semantics|correctness|integrate|timing|capacity|dynamic|probe|matrix]" >&2; exit 2 ;;
esac
