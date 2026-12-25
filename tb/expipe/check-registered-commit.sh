#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../.."
dir="${BUILD_DIR:-build/registered-commit}"
mkdir -p "$dir"
if ! "${VERILATOR:-verilator}" --binary --timing --assert --top-module registered_commit_tb \
    +incdir+rtl/packages -Wall -Wno-UNUSEDSIGNAL -Wno-UNUSEDPARAM -Wno-PINCONNECTEMPTY \
    -Wno-DECLFILENAME -Wno-SYNCASYNCNET -j "${JOBS:-2}" --Mdir "$dir" \
    -MAKEFLAGS "OBJCACHE= CXX=${CXX:-/usr/bin/g++} OPT_FAST=-O0 OPT_GLOBAL=-O0" \
    rtl/vendor/pulp-common-cells/src/{cf_math_pkg,lzc}.sv \
    rtl/packages/{util,len5_config,len5,instr,csr,fetch,expipe}_pkg.sv \
    rtl/common/{prio_enc,prio_enc_multi,modn_counter,modn_counter_special,spill_cell_ext_cu,spill_cell_ext}.sv \
    rtl/expipe/commit-unit/{rob,commit_cu,commit_decoder,branch_checkpoints,block_table,commit_stage,operand_forwarding}.sv \
    tb/expipe/registered_commit_tb.sv > "$dir/build.log" 2>&1; then
  tail -n 25 "$dir/build.log"
  exit 1
fi
"$dir/Vregistered_commit_tb" | tee "$dir/run.log"
