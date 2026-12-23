#!/usr/bin/env bash
set -euo pipefail
cd "$FPGA_SW"
mkdir -p runs
out=$(mktemp -d "$FPGA_SW/runs/$(date -u +%Y%m%dT%H%M%SZ)-XXXXXXXX")
echo "Saving serial output to $out"
args=("$FPGA_ROOT/arm/uart.py" --port "$UART" --timeout "$TIMEOUT"
      --manifest manifest.json --output "$out")
if [[ ${1:-} != launch ]]; then
    exec python3 -B "${args[@]}"
fi
python3 -B "${args[@]}" --ready-file "$out/open" &
reader=$!
trap 'kill "$reader" 2>/dev/null || true' EXIT
for i in {1..100}; do
    if [[ -f $out/open ]]; then break; fi
    kill -0 "$reader" 2>/dev/null || exit 1
    sleep 0.05
done
[[ -f $out/open ]] || { echo "Cannot open $UART" >&2; exit 1; }
xsdb "$FPGA_BOARD_DIR/launch.tcl"
trap - EXIT
wait "$reader"
