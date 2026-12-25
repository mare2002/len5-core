# Copyright (c) 2026 EPFL.
# Copyright and related rights are licensed under the Solderpad Hardware
# License, Version 2.0 (the "License"); you may not use this file except in
# compliance with the License. You may obtain a copy of the License at
# http://solderpad.org/licenses/SHL-2.0. Unless required by applicable law
# or agreed to in writing, software, hardware and materials distributed under
# this License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
# CONDITIONS OF ANY KIND, either express or implied. See the License for the
# specific language governing permissions and limitations under the License.
#
# File: init.sh
# Author(s):
#   Marko Spremic <marko.spremic@epfl.ch>
# Date: 24/12/2026
# Description: LEN5 environment initialization script

init_len5() {
    echo "Initializing LEN5 environment..."

    local tools env_name=${LEN5_CONDA_ENV-core-len5} activate
    tools=${LEN5_TOOLS_DIR:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)/tool}
    local riscv=${RISCV_PATH:-${RISCV:-$tools/riscv}}
    local verilator=${VERILATOR_PATH:-$tools/verilator/5.040}
    local verible=${VERIBLE_PATH:-$tools/verible/verible-v0.0-4023-gc1271a00}

    echo " - conda environment"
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
    echo " - verible, verilator, RISC-V compiler"
    local dir
    for dir in "$verible/bin" "$verilator/bin" "$riscv/bin"; do
        if [[ -d $dir && :$PATH: != *":$dir:"* ]]; then
            export PATH="$dir:$PATH"
        fi
    done
    if [[ -d $riscv/bin ]]; then
        export RISCV="$riscv"
    fi

    # Optional Vivado setup on the EPFL server
    # module use /edadk/modules/softs
    # module load amd/vivado/2025.2
}

init_len5
