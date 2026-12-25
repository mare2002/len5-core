#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../.."
for policy in ${POLICIES:-0 1 2}; do
  for hpm in ${HPM_MODES:-0 1}; do
    dir="${BUILD_DIR:-$PWD/build/block-table}/p$policy-hpm$hpm"
    mkdir -p "$dir"
    if ! "${VERILATOR:-verilator}" --binary --timing --assert --top-module block_table_tb \
        +incdir+rtl/packages -GPolicy="$policy" -GHpm="1'b$hpm" -Wall -Wno-UNUSEDSIGNAL -Wno-UNUSEDPARAM \
        -Wno-SYNCASYNCNET -Wno-PINCONNECTEMPTY -Wno-DECLFILENAME -j "${JOBS:-2}" --Mdir "$dir" \
        -MAKEFLAGS "OBJCACHE= CXX=${CXX:-/usr/bin/g++} OPT_FAST=-O0 OPT_GLOBAL=-O0" \
        rtl/vendor/pulp-common-cells/src/cf_math_pkg.sv \
        rtl/packages/{util,len5_config,len5,instr,csr,fetch,expipe}_pkg.sv \
        rtl/common/prio_enc{,_multi}.sv rtl/expipe/commit-unit/block_table.sv \
        tb/expipe/block_table_tb.sv > "$dir/build.log" 2>&1; then
      tail -n 25 "$dir/build.log"
      exit 1
    fi
    "$dir/Vblock_table_tb" | tee "$dir/run.log"
  done
done
