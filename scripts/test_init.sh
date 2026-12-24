#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
# Host-only checks. The dummy tools must never be launched.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
mkdir -p build
scratch=$(mktemp -d "$PWD/build/init.XXXXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
export HOME="$scratch" LEN5_CONDA_ENV="" LEN5_TOOLS_DIR="$scratch/LEN5 tools"
export LEN5_XILINX_ROOT="$scratch/AMD tools"
unset RISCV RISCV_PATH VERILATOR_PATH VERIBLE_PATH XILINX_VIVADO XILINX_VITIS XILINX_HLS
unset XILINXD_LICENSE_FILE _len5_fpga_settings

mock_tool() {
    mkdir -p "${1%/*}"
    printf '#!/bin/sh\nexit 99\n' >"$1"
    chmod +x "$1"
}

v="$LEN5_XILINX_ROOT/Vivado"
s="$scratch/separate Vitis"
mock_tool "$LEN5_TOOLS_DIR/riscv/bin/riscv64-unknown-elf-gcc"
mock_tool "$v/bin/vivado"
cat > "$v/settings.sh" <<'SH'
export XILINX_VIVADO="$LEN5_XILINX_ROOT/Vivado"
export PATH="$XILINX_VIVADO/bin:$PATH"
SH

source scripts/init.sh
[[ $RISCV == "$LEN5_TOOLS_DIR/riscv" && ! -v XILINX_VIVADO ]]
(
    unset CONDA_DEFAULT_ENV
    LEN5_CONDA_ENV=core-len5
    PS1='\u@\h:\w\$ '
    export -n PS1
    conda() {
        [[ $* == 'shell.bash activate core-len5' ]] || return 1
        printf 'PS1=%q\n' "(core-len5) $(printenv PS1)"
    }
    source scripts/init.sh
    [[ $PS1 == '(core-len5) \u@\h:\w\$ ' ]]
)
for mode in default path settings; do
    (
        case $mode in
            default) set -- ;;
            path) set -- path "$v/bin/" ;;
            settings) set -- settings "$v/settings.sh" ;;
        esac
        source scripts/init_fpga.sh "$@"
        [[ $(type -P vivado) == "$v/bin/vivado" && $XILINX_VIVADO == "$v" ]]
        [[ ! -v XILINX_VITIS && ! -v XILINX_HLS && ! -v XILINXD_LICENSE_FILE ]]
    )
done

before=$PATH
if source scripts/init_fpga.sh path "$v/bin" "$s/bin" 2>/dev/null; then exit 1; fi
if source scripts/init_fpga.sh settings "$v/settings.sh" "$s/settings.sh" 2>/dev/null; then exit 1; fi
[[ $PATH == "$before" && ! -v XILINX_VIVADO ]]

mock_tool "$s/bin/vitis"
mock_tool "$s/gnu/aarch64/lin/aarch64-none/bin/aarch64-none-elf-gcc"
mock_tool "$s/gnu/microblaze/lin/bin/mb-gcc"
mock_tool "$s/gnu/riscv/lin/bin/riscv64-unknown-elf-gcc"
cat > "$s/settings.sh" <<'SH'
export XILINX_VITIS="$HOME/separate Vitis"
export PATH="$XILINX_VITIS/bin:$XILINX_VITIS/gnu/riscv/lin/bin:$PATH"
SH
for mode in path settings; do
    (
        if [[ $mode == path ]]; then
            set -- path "$v/bin" "$s/bin/"
        else
            set -- settings "$v/settings.sh" "$s/settings.sh"
        fi
        source scripts/init_fpga.sh "$@"
        before=$PATH
        source scripts/init_fpga.sh "$@"
        [[ $PATH == "$before" && $XILINX_VITIS == "$s" && $XILINX_VIVADO == "$v" ]]
        [[ $(type -P vivado) == "$v/bin/vivado" && $(type -P vitis) == "$s/bin/vitis" ]]
        [[ $(type -P riscv64-unknown-elf-gcc) == "$RISCV/bin/riscv64-unknown-elf-gcc" ]]
        if [[ $mode == path ]]; then
            [[ $(type -P aarch64-none-elf-gcc) == "$s/gnu/aarch64/lin/aarch64-none/bin/aarch64-none-elf-gcc" ]]
            [[ $(type -P mb-gcc) == "$s/gnu/microblaze/lin/bin/mb-gcc" ]]
        fi
    )
done
echo "PASS LEN5 tool paths, Conda prompt, Vivado alone, separate Vitis, invalid paths and repeated setup"
