#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/../.."

build_dir=${BUILD_DIR:-build}/branch-predictor-foundation
mkdir -p "$build_dir"
build_dir=$(realpath "$build_dir")
tb=tb/frontend/branch_prediction
pkg=(rtl/packages/{len5_config_pkg,len5_pkg,instr_pkg,fetch_pkg}.sv tb/packages/tb_fetch_pkg.sv)
predictor=rtl/frontend/branch-pred
rtl=(rtl/frontend/{fetch_request_queue,fetch_mem_if,fetch_stage,instr_mixer,pc_gen}.sv
  "$predictor"/{fetch_prediction_unit,fetch_target_encoder,bp_l0,bp_l1,bp_history_fold,bp_history_ring,bp_direction_table,bp_gshare,bp_ras}.sv)

run() {
  local name=$1
  shift
  local log="$build_dir/$name.log"
  if ! "${VERILATOR:-verilator}" --binary --timing --assert -j "${JOBS:-1}" \
    -MAKEFLAGS "OBJCACHE= CXX=${CXX:-/usr/bin/g++}" +incdir+rtl/packages \
    --Mdir "$build_dir/$name" --top-module "$name" "$@" >"$log" 2>&1; then
    tail -n 25 "$log"
    return 1
  fi
  "$build_dir/$name/V$name"
}

run branch_predictor_config_tb "${pkg[0]}" "$tb/config_tb.sv"
for direction in 1 2; do
  log="$build_dir/direction-only-$direction.log"
  if "$build_dir/branch_predictor_config_tb/Vbranch_predictor_config_tb" "+direction_only=$direction" >"$log" 2>&1; then
    echo "Expected direction-only configuration to fail" >&2
    exit 1
  fi
  grep -q "A branch direction predictor requires L0 or L1" "$log"
done
run fetch_request_queue_tb "${rtl[0]}" "$tb/fetch_request_queue_tb.sv"
run fetch_prediction_unit_tb "${pkg[@]}" rtl/common/prio_enc.sv \
  "$predictor"/{bp_ras,fetch_target_encoder,fetch_prediction_unit}.sv "$tb/fetch_prediction_unit_tb.sv"
run fetch_compact_targets_tb "${pkg[@]}" rtl/common/prio_enc.sv \
  "$predictor"/{bp_ras,fetch_target_encoder,fetch_prediction_unit}.sv "$tb/fetch_compact_targets_tb.sv"
# instr_mixer's generated combinational layers use different rows of one array.
run fetch_path_tb -Wno-ALWCOMBORDER -Wno-UNOPTFLAT "${pkg[@]}" \
  tb/memory/sram_1r1w.sv rtl/common/{prio_enc,spill_cell_flush_cu,spill_cell_flush}.sv "${rtl[@]}" "$tb/fetch_path_tb.sv"
run commit_effect_tb -Wno-PINMISSING rtl/vendor/pulp-common-cells/src/cf_math_pkg.sv \
  rtl/packages/util_pkg.sv "${pkg[@]}" rtl/packages/csr_pkg.sv rtl/packages/expipe_pkg.sv \
  rtl/vendor/pulp-common-cells/src/lzc.sv \
  rtl/common/{prio_enc,prio_enc_multi,modn_counter,modn_counter_special,spill_cell_ext_cu,spill_cell_ext}.sv \
  rtl/expipe/commit-unit/{rob,commit_cu,commit_decoder,branch_checkpoints,commit_stage}.sv \
  rtl/expipe/branch_training_queue.sv \
  "$predictor"/{bp_history_ring,bp_ras}.sv "$tb/commit_effect_tb.sv"
run branch_training_queue_tb "${pkg[@]}" rtl/vendor/pulp-common-cells/src/{cf_math_pkg,lzc}.sv \
  rtl/expipe/branch_training_queue.sv "$tb/branch_training_queue_tb.sv"
run bp_l0_tb "${pkg[@]}" rtl/common/prio_enc.sv "$predictor/bp_l0.sv" "$tb/bp_l0_tb.sv"
run bp_l1_tb "${pkg[@]}" tb/memory/sram_1r1w.sv rtl/common/prio_enc.sv "$predictor/bp_l1.sv" "$tb/bp_l1_tb.sv"
run bp_history_fold_tb "$predictor/bp_history_fold.sv" "$tb/bp_history_fold_tb.sv"
run bp_ras_tb "${pkg[@]}" "$predictor/bp_ras.sv" "$tb/bp_ras_tb.sv"
run bp_tage_tb -DCOMMON_CELLS_ASSERTS_OFF "${pkg[@]}" tb/memory/sram_1r1w.sv rtl/common/prio_enc.sv   rtl/vendor/pulp-common-cells/src/lfsr.sv   "$predictor"/{bp_history_fold,bp_direction_table,bp_tage_table,bp_tage}.sv "$tb/bp_tage_tb.sv"
run bp_history_ring_tb -DCOMMON_CELLS_ASSERTS_OFF "${pkg[@]}" tb/memory/sram_1r1w.sv \
  rtl/common/prio_enc.sv rtl/vendor/pulp-common-cells/src/lfsr.sv \
  "$predictor"/{bp_history_ring,bp_history_fold,bp_direction_table,bp_gshare,bp_tage_table,bp_tage}.sv \
  "$tb/bp_history_ring_tb.sv"
run fetch_history_tb -Wno-ALWCOMBORDER -Wno-UNOPTFLAT "${pkg[@]}" \
  tb/memory/sram_1r1w.sv rtl/common/{prio_enc,spill_cell_flush_cu,spill_cell_flush}.sv "${rtl[@]}" "$tb/fetch_history_tb.sv"
run fetch_history_tb "-GTestTage=1'b1" -DBP_TEST_TAGE_ALLOCATION -DCOMMON_CELLS_ASSERTS_OFF -Wno-ALWCOMBORDER -Wno-UNOPTFLAT "${pkg[@]}" \
  tb/memory/sram_1r1w.sv rtl/common/{prio_enc,spill_cell_flush_cu,spill_cell_flush}.sv "${rtl[@]}" \
  rtl/vendor/pulp-common-cells/src/lfsr.sv "$predictor"/{bp_tage,bp_tage_table}.sv "$tb/fetch_history_tb.sv"
run fetch_target_override_tb -Wno-ALWCOMBORDER -Wno-UNOPTFLAT "${pkg[@]}" \
  tb/memory/sram_1r1w.sv rtl/common/{prio_enc,spill_cell_flush_cu,spill_cell_flush}.sv "${rtl[@]}" "$tb/fetch_target_override_tb.sv"
run fetch_successor_tb -Wno-ALWCOMBORDER -Wno-UNOPTFLAT "${pkg[@]}" \
  tb/memory/sram_1r1w.sv rtl/common/{prio_enc,spill_cell_flush_cu,spill_cell_flush}.sv "${rtl[@]}" "$tb/fetch_successor_tb.sv"
run bp_tage_aging_tb "${pkg[@]}" tb/memory/sram_1r1w.sv \
  "$predictor"/{bp_history_fold,bp_tage_table}.sv "$tb/bp_tage_aging_tb.sv"
run bp_direction_table_tb tb/memory/sram_1r1w.sv \
  "$predictor/bp_direction_table.sv" "$tb/bp_direction_table_tb.sv"
run branch_result_ownership_tb rtl/vendor/pulp-common-cells/src/cf_math_pkg.sv \
  rtl/packages/util_pkg.sv "${pkg[@]}" rtl/packages/{csr_pkg,expipe_pkg}.sv \
  rtl/vendor/pulp-common-cells/src/lzc.sv \
  rtl/common/{prio_enc,prio_enc_multi,rr_arbiter,cdb_operand,rs_alloc_fifo,spill_cell_flush_cu,spill_cell_flush}.sv \
  rtl/expipe/exec-units/{branch_cu,branch_rs,branch_unit}.sv "$tb/branch_result_ownership_tb.sv"
