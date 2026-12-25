# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
# Source in Bash. Vivado alone is enough to build PYNQ overlays.
#   source scripts/init_fpga.sh
#   source scripts/init_fpga.sh path /opt/Vivado/bin [/opt/Vitis/bin]
#   source scripts/init_fpga.sh settings /opt/Vivado/settings64.sh [/opt/Vitis/settings64.sh]

init_len5_fpga() {
    local root=${LEN5_XILINX_ROOT:-$HOME/Xilinx/2026.2}
    local vivado=${XILINX_VIVADO:-$root/Vivado}
    local mode=${1:-path} second=${3:-} license_setup
    if (( $# > 3 )) || [[ $mode != settings && $mode != path ]]; then
        echo "Usage: source scripts/init_fpga.sh [path|settings [Vivado-path [Vitis-path]]]" >&2
        return 2
    fi

    if [[ $mode == settings ]]; then
        local first=${2:-$vivado/settings64.sh}
        if [[ ! -f $first || ( -n $second && ! -f $second ) ]]; then
            echo "Cannot find requested AMD settings file(s) '$first' '$second'" >&2
            return 1
        fi
        if [[ ${_len5_fpga_settings:-} != "$first:$second" ]]; then
            # Some vendor scripts read unset variables under Bash nounset.
            : "${PYTHONPATH:=}" "${MATLABPATH:=}"
            source "$first" || return 1
            if [[ -n $second ]]; then
                source "$second" || return 1
            fi
            if [[ -z ${XILINX_VIVADO:-} ]] || ! type -P vivado >/dev/null; then
                echo "Settings did not configure Vivado" >&2
                return 1
            fi
            if [[ -n $second ]] && { [[ -z ${XILINX_VITIS:-} ]] || ! type -P vitis >/dev/null; }; then
                echo "Settings did not configure the requested Vitis installation" >&2
                return 1
            fi
            _len5_fpga_settings="$first:$second"
        fi
        # Vitis settings can shadow the RISC-V compiler selected by init.sh.
        if [[ -n ${RISCV:-} && -d $RISCV/bin ]]; then
            export PATH="$RISCV/bin:${PATH/"$RISCV/bin:"/}"
        fi
    else
        # The combined AMD settings64.sh can implicitly load Vitis. Direct
        # mode touches only the requested tool directories.
        local bin=${2:-$vivado/bin} bins
        if [[ ! -x $bin/vivado ]]; then
            echo "Expected Vivado executable '$bin/vivado'" >&2
            return 1
        fi
        bin=$(cd -- "$bin" && pwd) || return 1
        bins=$bin
        if [[ -n $second ]]; then
            if [[ ! -x $second/vitis ]]; then
                echo "Expected Vitis executable '$second/vitis'" >&2
                return 1
            fi
            second=$(cd -- "$second" && pwd) || return 1
            export XILINX_VITIS="${second%/*}"
            export XILINX_HLS="$XILINX_VITIS"
            local gnu="$XILINX_VITIS/gnu"
            bins="$second:$bin:$gnu/aarch64/lin/aarch64-none/bin:$gnu/microblaze/lin/bin"
        fi
        export XILINX_VIVADO="${bin%/*}"
        export PATH="$bins:${PATH#"$bins:"}"
        unset _len5_fpga_settings
    fi

    license_setup="$(dirname -- "${BASH_SOURCE[0]}")/../private/fpga_license.sh"
    if [[ -f $license_setup ]]; then
        source "$license_setup" || return 1
    fi
}

init_len5_fpga "$@"
