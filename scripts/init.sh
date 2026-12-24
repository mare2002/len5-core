# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
# Source in Bash. Override individual installation roots or LEN5_TOOLS_DIR.
# Set LEN5_CONDA_ENV="" to keep your existing Python environment.

init_len5() {
    local tools env_name=${LEN5_CONDA_ENV-core-len5} activate
    tools=${LEN5_TOOLS_DIR:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)/tool}
    local riscv=${RISCV_PATH:-${RISCV:-$tools/riscv}}
    local verilator=${VERILATOR_PATH:-$tools/verilator/5.040}
    local verible=${VERIBLE_PATH:-$tools/verible/verible-v0.0-4023-gc1271a00}

    if [[ -n $env_name && ${CONDA_DEFAULT_ENV:-} != "$env_name" ]]; then
        if command -v conda >/dev/null; then
            # Bash normally keeps PS1 local. Pass it to Conda just for activation.
            activate=$(PS1="${PS1-}" conda shell.bash activate "$env_name") || return 1
            eval "$activate" || return 1
        elif [[ -n ${LEN5_CONDA_ENV:-} ]]; then
            echo "Conda is unavailable for requested environment '$env_name'" >&2
            return 1
        fi
    fi

    # Hardware-only servers can have just FuseSoC and Edalize on PATH.
    local dir
    for dir in "$verible/bin" "$verilator/bin" "$riscv/bin"; do
        if [[ -d $dir && :$PATH: != *":$dir:"* ]]; then
            export PATH="$dir:$PATH"
        fi
    done
    if [[ -d $riscv/bin ]]; then
        export RISCV="$riscv"
    fi
}

init_len5
