#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../.."
for test in arith_cdb arith_result; do
  dir=${BUILD_DIR:-build}/${test//_/-}
  mkdir -p "$dir"
  if ! "${VERILATOR:-verilator}" --binary -j "${JOBS:-2}" --Mdir "$dir" \
    -MAKEFLAGS "OBJCACHE= CXX=${CXX:-/usr/bin/g++} OPT_FAST=-O0 OPT_GLOBAL=-O0" \
    --timing --assert --top-module "${test}_tb" +incdir+rtl/packages \
    -Wall -Wno-UNUSEDSIGNAL -Wno-UNUSEDPARAM -Wno-PINCONNECTEMPTY -Wno-BLKSEQ -Wno-SYNCASYNCNET \
    rtl/vendor/pulp-common-cells/src/{cf_math_pkg,lzc}.sv \
    rtl/packages/{util,len5_config,len5,instr,csr,fetch,expipe}_pkg.sv \
    rtl/common/{prio_enc,prio_enc_multi,rr_arbiter,rr_arbiter_multi,cdb_operand,rs_alloc_fifo}.sv \
    rtl/common/{spill_cell_flush_cu,spill_cell_flush}.sv \
    rtl/expipe/cdb/{cdb_arbiter,cdb}.sv \
    rtl/expipe/exec-units/{arith_result,arith_rs,arith_rs_fpu,alu,alu_unit}.sv \
    "tb/expipe/${test}_tb.sv" > "$dir/build.log" 2>&1; then
    tail -n 30 "$dir/build.log" >&2
    exit 1
  fi
  "$dir/V${test}_tb"
done
