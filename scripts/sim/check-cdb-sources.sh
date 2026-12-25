#!/usr/bin/env bash
set -euo pipefail
repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
test_build_dir=${BUILD_DIR:-"$repo_root/build/cdb-sources"}
cd "$repo_root"
mkdir -p "$test_build_dir"
sources=(
  rtl/vendor/pulp-common-cells/src/cf_math_pkg.sv
  rtl/packages/util_pkg.sv rtl/packages/len5_config_pkg.sv rtl/packages/len5_pkg.sv
  rtl/packages/instr_pkg.sv rtl/packages/csr_pkg.sv rtl/packages/fetch_pkg.sv rtl/packages/expipe_pkg.sv
  rtl/common/prio_enc.sv
  rtl/expipe/cdb/cdb_arbiter.sv rtl/expipe/cdb/cdb.sv tb/expipe/cdb_sources_tb.sv
)
args=(--timing --assert --top-module cdb_sources_tb +incdir+rtl/packages
  -Wall -Wno-UNUSEDSIGNAL -Wno-UNUSEDPARAM -Wno-PINCONNECTEMPTY -Wno-TIMESCALEMOD
  -Wno-DECLFILENAME -Wno-BLKSEQ -Wno-PROCASSINIT -Wno-SYNCASYNCNET
  -Werror-UNOPTFLAT -Werror-LATCH -Werror-MULTIDRIVEN -Werror-IMPLICIT -Werror-SELRANGE)
if ! timeout -k 5s "${LINT_TIMEOUT:-60}s" "${VERILATOR:-verilator}" --lint-only "${args[@]}" "${sources[@]}" > "$test_build_dir/lint.log" 2>&1; then
  tail -n 25 "$test_build_dir/lint.log"
  exit 1
fi
if ! timeout -k 5s "${BUILD_TIMEOUT:-180}s" "${VERILATOR:-verilator}" --binary -j "${JOBS:-4}" -MAKEFLAGS "OBJCACHE= CXX=${CXX:-/usr/bin/g++} OPT_FAST=-O0 OPT_SLOW=-O0 OPT_GLOBAL=-O0" --Mdir "$test_build_dir" "${args[@]}" "${sources[@]}" > "$test_build_dir/build.log" 2>&1; then
  tail -n 25 "$test_build_dir/build.log"
  exit 1
fi
if ! timeout -k 5s "${RUN_TIMEOUT:-15}s" "$test_build_dir/Vcdb_sources_tb" > "$test_build_dir/run.log" 2>&1; then
  tail -n 25 "$test_build_dir/run.log"
  exit 1
fi
sed -n '/^PASS /p' "$test_build_dir/run.log"

# Check the same normalized rows used by the simulator and firmware tools.
cdb_arguments() {
    env -i PATH="$PATH" NUM_CDB=4 ISSUE_WIDTH=4 ALU_NUM_UNITS=4 "$@" \
        bash scripts/sim/config-args.sh rtl verilator
}

check_cdb_build() {
    "${VERILATOR:-verilator}" --lint-only --top-module len5_config_probe \
        -GCheckBuild=1 +incdir+rtl/packages "$@" \
        rtl/packages/{len5_config_pkg,len5_pkg}.sv tb/packages/tb_config_pkg.sv \
        tb/config/len5_config_probe.sv
}

reject_cdb() {
    local name=$1 expected=$2 options log="$test_build_dir/reject-$1.log"
    local -a flags
    shift 2

    if options=$(cdb_arguments "$@" 2>"$log"); then
        mapfile -t flags <<< "$options"
        if check_cdb_build "${flags[@]}" >"$log" 2>&1; then
            echo "Accepted invalid configuration: $name" >&2
            exit 1
        fi
    fi

    if ! grep -qF "$expected" "$log"; then
        head -n 6 "$log" >&2
        exit 1
    fi
    echo "PASS rejected CDB $name"
}

[[ $(cdb_arguments CDB_ROW0=ALU,MUL,DIV) == $(cdb_arguments 'CDB_ROW0=ALU[0],MUL[0],DIV[0]') ]]
[[ $(cdb_arguments CDB_ROW3=FPU,MUL) == $(cdb_arguments 'CDB_ROW3=FPU[0],MUL[0]') ]]
[[ $(cdb_arguments CDB_ROW3=NONE) == $(cdb_arguments CDB_ROW3=0) ]]
[[ $(cdb_arguments ALU_RESULT_POLICY=EU_STATIC MULT_RESULT_POLICY=RS_STATIC DIV_RESULT_POLICY=RS_SHARED FPU_RESULT_POLICY=AUTO) == \
   $(cdb_arguments ALU_RESULT_POLICY=0 MULT_RESULT_POLICY=1 DIV_RESULT_POLICY=2 FPU_RESULT_POLICY=3) ]]

for policy in AUTO RS_STATIC RS_SHARED; do
    options=$(cdb_arguments ALU_RESULT_POLICY="$policy" ALU_NUM_UNITS=2 ALU_ISSUE_WIDTH=4 \
        CDB_ROW0=ALU,DIV 'CDB_ROW1=LOAD,ALU[1]' 'CDB_ROW2=BR,STORE,ALU[2]' 'CDB_ROW3=FPU,MUL,ALU[3]')
    mapfile -t flags <<< "$options"
    check_cdb_build "${flags[@]}" >"$test_build_dir/accept-$policy.log"
    echo "PASS two ALUs with four outputs ($policy)"
done

reject_cdb duplicate 'CDB[0] rank 0 and CDB[2] rank 1' CDB_ROW0=ALU,MUL,DIV 'CDB_ROW2=BR,ALU[0],STORE'
reject_cdb duplicate-row 'CDB[0] rank 0 and CDB[0] rank 3' 'CDB_ROW0=ALU,MUL,DIV,ALU[0]'
reject_cdb port 'invalid station or local port' 'CDB_ROW1=LOAD[1],ALU[1]'
reject_cdb unknown 'invalid station or local port' CDB_ROW1=0x08
reject_cdb disabled 'names a disabled station' LEN5_DIV_EN=0 CDB_ROW0=ALU,MUL,DIV
reject_cdb missing 'Missing CDB path for enabled station 3' ALU_NUM_UNITS=1 CDB_ROW0=MUL,DIV
reject_cdb excess 'EU_STATIC needs at least one execution unit per output' ALU_RESULT_POLICY=EU_STATIC ALU_NUM_UNITS=1 'CDB_ROW0=ALU,ALU[2],MUL,DIV'
reject_cdb shallow 'at least one RS entry per output' ALU_RESULT_POLICY=RS_STATIC ALU_RS_DEPTH=2
reject_cdb shared-shallow 'at least one RS entry per output' ALU_RESULT_POLICY=RS_SHARED ALU_RS_DEPTH=2
reject_cdb policy 'Invalid ALU_RESULT_POLICY' ALU_RESULT_POLICY=4
reject_cdb hole 'follows NONE' CDB_ROW0=ALU,NONE,DIV,MUL
reject_cdb unused 'outside NUM_CDB' CDB_ROW4=FPU
reject_cdb row-index 'Invalid CDB row CDB_ROW8' CDB_ROW8=ALU
reject_cdb unknown-name 'must list at most eight' CDB_ROW2=LSU
reject_cdb local-index 'must list at most eight' 'CDB_ROW2=ALU[8]'
reject_cdb length 'must list at most eight' CDB_ROW0=ALU,MUL,DIV,LOAD,STORE,FPU,BR,ALU,MUL
reject_cdb no-channels 'NUM_CDB must be in' NUM_CDB=0
reject_cdb too-many 'NUM_CDB must be in' NUM_CDB=9
reject_cdb prf 'exceeds the number of PRF write ports' ISSUE_WIDTH=2
