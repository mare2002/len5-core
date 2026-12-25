#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../.."
build_dir=${BUILD_DIR:-build}/block-exec
mkdir -p "$build_dir"
args=(
  --timing --assert --top-module block_exec_tb +incdir+rtl/packages
  -Wall -Wno-UNUSEDSIGNAL -Wno-UNUSEDPARAM -Wno-PINCONNECTEMPTY -Wno-TIMESCALEMOD
  -Wno-DECLFILENAME -Wno-BLKSEQ -Wno-PROCASSINIT -Wno-SYNCASYNCNET
  rtl/misc/packages-waivers.vlt rtl/misc/common-waivers.vlt rtl/misc/expipe-waivers.vlt
  rtl/vendor/pulp-common-cells/src/{cf_math_pkg,lzc}.sv
  rtl/packages/{util,len5_config,len5,instr,csr,fetch,expipe}_pkg.sv
  rtl/common/{prio_enc,prio_enc_multi,rr_arbiter,rr_arbiter_multi,cdb_operand,rs_alloc_fifo}.sv
  rtl/common/{spill_cell_flush_cu,spill_cell_flush}.sv
  rtl/expipe/cdb/{cdb_arbiter,cdb}.sv
  rtl/expipe/exec-units/{branch_cu,branch_rs,branch_unit,arith_result,arith_rs,arith_rs_fpu,serdiv,div,div_unit}.sv
  tb/expipe/block_exec_tb.sv
)
if ! "${VERILATOR:-verilator}" --binary -j "${JOBS:-1}" --Mdir "$build_dir" \
    -MAKEFLAGS "OBJCACHE= CXX=${CXX:-/usr/bin/g++} OPT_FAST=-O0 OPT_GLOBAL=-O0" \
    "${args[@]}" > "$build_dir/build.log" 2>&1; then
  tail -n 25 "$build_dir/build.log" >&2
  exit 1
fi
"$build_dir/Vblock_exec_tb"
