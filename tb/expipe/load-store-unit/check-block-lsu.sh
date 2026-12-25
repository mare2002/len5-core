#!/usr/bin/env bash
set -euo pipefail
repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)
cd "$repo_root"
test_build_dir=${BUILD_DIR:-"$repo_root/build/phase2-lsu/block"}
sources=(
  rtl/vendor/pulp-common-cells/src/cf_math_pkg.sv rtl/vendor/pulp-common-cells/src/lzc.sv
  rtl/packages/util_pkg.sv rtl/packages/len5_config_pkg.sv rtl/packages/len5_pkg.sv
  rtl/packages/instr_pkg.sv rtl/packages/csr_pkg.sv rtl/packages/fetch_pkg.sv
  rtl/packages/expipe_pkg.sv rtl/packages/memory_pkg.sv
  rtl/common/prio_enc.sv rtl/common/prio_enc_multi.sv rtl/common/cdb_operand.sv rtl/common/rr_arbiter.sv rtl/common/rr_arbiter_multi.sv
  rtl/common/rs_alloc_fifo.sv rtl/common/sign_extender.sv rtl/common/byte_selector.sv
  rtl/common/spill_cell_flush_cu.sv rtl/common/spill_cell_flush.sv
  rtl/expipe/load-store-unit/address_adder.sv rtl/expipe/load-store-unit/load_buffer.sv
  rtl/expipe/load-store-unit/store_buffer.sv rtl/expipe/load-store-unit/load_store_unit.sv
  tb/expipe/load-store-unit/lsu_block_tb.sv
)
for spec in 0:1:0 1:1:0 0:2:0 1:2:0 0:2:1 1:2:1; do
  IFS=: read -r fifo channels pipe_dep <<< "$spec"
  case_dir="$test_build_dir/fifo$fifo-cdb$channels-pipe$pipe_dep"
  mkdir -p "$case_dir"
  args=(--timing --assert --top-module lsu_block_tb +incdir+rtl/packages
    -Wall -Wno-UNUSEDSIGNAL -Wno-UNUSEDPARAM -Wno-PINCONNECTEMPTY -Wno-TIMESCALEMOD
    -Wno-BLKSEQ -Wno-SYNCASYNCNET -Wno-PROCASSINIT
    "-GFIFO=$fifo" "-GSPILL=$((1-fifo))" "-GNUM_CDB=$channels" "-GPIPE_DEP=$pipe_dep" "${sources[@]}")
  if ! timeout -k 5s 180s "${VERILATOR:-verilator}" --binary -j "${JOBS:-2}" --Mdir "$case_dir" \
      -MAKEFLAGS "OBJCACHE= CXX=${CXX:-/usr/bin/g++} OPT_FAST=-O0 OPT_GLOBAL=-O0" "${args[@]}" > "$case_dir/build.log" 2>&1; then
    tail -60 "$case_dir/build.log"; exit 1
  fi
  if ! timeout -k 5s 30s "$case_dir/Vlsu_block_tb" > "$case_dir/run.log" 2>&1; then
    cat "$case_dir/run.log"; exit 1
  fi
  grep '^PASS ' "$case_dir/run.log"
done
