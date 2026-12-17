#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."

build_root=${BUILD_DIR:-"$PWD/build"}/branch-predictor-profiles
mkdir -p "$(dirname "$build_root")"
"${FUSESOC:-fusesoc}" run --no-export --target sim --tool verilator \
  --build-root "$build_root" --setup polito:len5:len5 >"$build_root.setup.log" 2>&1
cd "$build_root/sim-verilator"
mkdir -p profiles

status=0
check_profile() {
  local name=$1
  local expected_error=
  shift
  if [[ ${1:-} == --expect-direction-error ]]; then
    expected_error="A branch direction predictor requires L0 or L1"
    shift
  fi
  if "${VERILATOR:-verilator}" --lint-only -f polito_len5_len5_0.1.1.vc \
      --cc --timing --timescale 1ps/1ps -fno-dfg --assert \
      --trace --trace-fst --trace-structs --trace-max-array 128 \
      -Wall -Wpedantic "$@" >"profiles/$name.log" 2>&1; then
    if [[ -n $expected_error ]]; then
      printf 'FAIL %s (accepted a direction-only configuration)\n' "$name"
      status=1
    else
      printf 'PASS %s\n' "$name"
    fi
  elif [[ -n $expected_error ]] && grep -Fq "$expected_error" "profiles/$name.log"; then
    printf 'PASS %s (expected configuration rejection)\n' "$name"
  else
    printf 'FAIL %s (%s)\n' "$name" "$PWD/profiles/$name.log"
    status=1
  fi
}

for mode in 0 1 2; do
  for mask in {0..7}; do
    l0=$((mask & 1))
    l1=$((mask >> 1 & 1))
    ras=$((mask >> 2))
    expectation=()
    if ((mode != 0 && !l0 && !l1)); then expectation=(--expect-direction-error); fi
    check_profile "l0-$l0-l1-$l1-dir-$mode-ras-$ras" "${expectation[@]}" \
      "-GBP_L0_EN=$l0" "-GBP_L1_EN=$l1" "-GBP_DIR_PRED=$mode" "-GBP_RAS_EN=$ras"
  done
done

for width in 1 2 4 8; do
  check_profile "tage-width-$width" \
    -GBP_L0_EN=1 -GBP_L1_EN=1 -GBP_DIR_PRED=2 -GBP_RAS_EN=1 \
    "-GLEN5_MULTIPLE_ISSUES=$width" "-GISSUE_WIDTH=$width"
done
for fetch in 1 2 4 8; do
  for issue in 1 2 4 8; do
    if [[ $fetch == "$issue" ]]; then continue; fi
    check_profile "tage-fetch-$fetch-issue-$issue" \
      -GBP_L0_EN=1 -GBP_L1_EN=1 -GBP_DIR_PRED=2 -GBP_RAS_EN=1 \
      "-GLEN5_MULTIPLE_ISSUES=$fetch" "-GISSUE_WIDTH=$issue"
  done
done
check_profile gshare-fetch-8-issue-2 \
  -GBP_L0_EN=1 -GBP_L1_EN=1 -GBP_DIR_PRED=1 -GBP_RAS_EN=1 \
  -GLEN5_MULTIPLE_ISSUES=8 -GISSUE_WIDTH=2 -GBU_ISSUE_WIDTH=2
check_profile minimum-targets-gshare-fetch-1-issue-4 \
  -GBP_L0_EN=1 -GBP_L1_EN=1 -GBP_DIR_PRED=1 -GBP_RAS_EN=1 \
  -GLEN5_MULTIPLE_ISSUES=1 -GISSUE_WIDTH=4 -GBU_ISSUE_WIDTH=2 \
  -GBP_L0_ENTRIES=1 -GBP_L1_SETS=1 -GBP_L1_WAYS=1 -GBP_EBTB_ENTRIES=1 \
  -GBP_HISTORY_BITS=1 -GBP_DIR_ROWS=1 -GRAS_DEPTH=1 -GBP_BTQ_DEPTH=1

exit "$status"
