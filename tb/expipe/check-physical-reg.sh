#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../.."
sources=(
  rtl/vendor/pulp-common-cells/src/cf_math_pkg.sv
  rtl/packages/{util,len5_config,len5,instr,csr,fetch,expipe}_pkg.sv
  rtl/common/prio_enc{,_multi}.sv
  rtl/expipe/register-file/{rename_map,physical_reg_status,physical_reg_file}.sv
  tb/expipe/physical_reg_tb.sv
)
geometry=()
if [[ -n ${PHYS_REGS:-} ]]; then
  geometry+=("-GPHYS_REGS=$PHYS_REGS")
fi

run_physical_reg_test() {
  local width="$1" dir="${BUILD_DIR:-build/physical-reg}/w$1$2"
  shift 2
  mkdir -p "$dir"
  if ! "${VERILATOR:-verilator}" --binary --timing --assert --top-module physical_reg_tb \
      +incdir+rtl/packages -GISSUE_WIDTH="$width" "$@" -Wall -Wno-UNUSEDSIGNAL -Wno-UNUSEDPARAM \
      -Wno-SYNCASYNCNET -j "${JOBS:-2}" --Mdir "$dir" \
      -MAKEFLAGS "OBJCACHE= CXX=${CXX:-/usr/bin/g++} OPT_FAST=-O0 OPT_GLOBAL=-O0" \
      "${sources[@]}" > "$dir/build.log" 2>&1; then
    tail -n 25 "$dir/build.log"
    exit 1
  fi
  "$dir/Vphysical_reg_tb" "+verilator+seed+${SEED:-1}" | tee "$dir/run.log"
}

for width in ${ISSUE_WIDTHS:-1 2 4 8}; do
  run_physical_reg_test "$width" "${PHYS_REGS:+-p$PHYS_REGS}" "${geometry[@]}"
  if [[ $width == 1 ]]; then
    run_physical_reg_test 1 "-p${PHYS_REGS:-64}-rob2" "-GBB_COMMIT_EN=1'b1" \
        "-GPHYS_REGS=${PHYS_REGS:-64}" -GROB_DEPTH=2
  elif [[ $width == 4 ]]; then
    for channels in 2 4; do
      run_physical_reg_test 4 "-cdb$channels" "-GBB_COMMIT_EN=1'b1" \
          "-GNUM_CDB=$channels" -GROB_DEPTH=32
    done
    for mode in 0 1 2; do
      names=${PHYS_REGS:-128}
      if [[ $mode == 1 && -z ${PHYS_REGS:-} ]]; then names=73; fi
      run_physical_reg_test 4 "-p$names-bb$mode" "-GBB_COMMIT_EN=1'b1" \
          "-GBB_MERGE_MODE=$mode" "-GPHYS_REGS=$names" -GROB_DEPTH=32
    done
  elif [[ $width == 8 ]]; then
    run_physical_reg_test 8 "-cdb8" "-GBB_COMMIT_EN=1'b1" -GNUM_CDB=8 -GROB_DEPTH=32
  fi
done
