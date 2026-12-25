# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
"""Read FPGA settings as data without evaluating Make or shell expressions."""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
ARGS = ROOT.parent / "scripts/sim/config-args.sh"
FLOW = set("""BOARD BOARD_REPO FREQ_MHZ RETIMING VIVADO_THREADS IMEM_SIZE_BYTES DMEM_SIZE_BYTES
              IMEM_LATENCY DMEM_LATENCY JOBS RISCV_EXE_PREFIX HARDWARE FPGA_REF PYNQ_REPLAY
              SUITE BENCHMARK CASE SMOKE REPEAT UART CAPTURE TIMEOUT""".split())


def read_settings(path, allowed):
    settings = {}
    for number, line in enumerate(Path(path).read_text().splitlines(), 1):
        line = line.partition("#")[0].strip()
        if not line:
            continue
        name, sep, value = line.partition("=")
        name = name.strip()
        if not sep or name not in allowed or name in settings:
            raise ValueError(f"{path}:{number}: unknown, duplicate or malformed setting {name!r}")
        settings[name] = value.strip()
    return settings


def flow_settings(path):
    settings = read_settings(path, FLOW)
    # Older profiles use Vivado's installed board definitions.
    if settings.setdefault("BOARD_REPO", ""):
        settings["BOARD_REPO"] = os.path.abspath(ROOT / settings["BOARD_REPO"])
    missing = FLOW - settings.keys()
    if missing:
        raise ValueError(f"{path}: missing settings {', '.join(sorted(missing))}")
    patterns = dict(BOARD="kr260|zcu104", VIVADO_THREADS="auto|[1-8]", JOBS="[12]",
                    SUITE="all|coremark|embench", CASE="all|(?:coremark|embench)/[a-z0-9-]+",
                    BENCHMARK="[a-z0-9-]+", RETIMING="[01]", SMOKE="[01]", REPEAT="[01]", CAPTURE="[01]")
    for key, value in settings.items():
        if key in ("BOARD_REPO", "HARDWARE", "FPGA_REF", "PYNQ_REPLAY", "UART", "RISCV_EXE_PREFIX"):
            valid = re.fullmatch(r"[-a-zA-Z0-9_./+ :@]*", value)
            if key in ("UART", "RISCV_EXE_PREFIX") and not value:
                valid = False
        else:
            valid = re.fullmatch(patterns.get(key, "[1-9][0-9]*"), value)
        if not valid:
            raise ValueError(f"{path}: invalid {key}={value!r}")
    return settings


def cpu_settings(path):
    # Share the simulator's option list, widths, enum names and range checks.
    names = subprocess.check_output(["bash", ARGS, "rtl", "names"], text=True).split()
    allowed = set(names) - {"BOOT_PC", "BP_TAGE_WEAK_TAGGED_ALT_EN"}
    settings = read_settings(path, allowed)
    if not settings:
        raise ValueError(f"{path}: empty LEN5 profile")
    args = subprocess.check_output(["bash", ARGS, "rtl", "verilator"], text=True,
                                   env=dict(settings, PATH=os.environ["PATH"]))
    values = dict(arg[2:].split("=", 1) for arg in args.splitlines())
    # Verilator takes split parameters. The RTL package and replay use whole rows.
    for key in settings:
        if key.startswith("CDB_ROW"):
            high = int(values.pop(key + "_HI").split("'h")[1], 16)
            low = int(values.pop(key + "_LO").split("'h")[1], 16)
            values[key] = f"64'h{high << 32 | low:x}"
    if values.keys() != settings.keys():
        raise ValueError(f"{path}: incomplete LEN5 configuration")
    digest = hashlib.sha256(repr(sorted(values.items())).encode()).hexdigest()
    return values, digest


def sv_package(values):
    lines = ["// Generated from the selected LEN5 profile.",
             "package len5_fpga_config_pkg;", "  import len5_config_pkg::*;", "",
             "  function automatic len5_user_cfg_t fpga_config();",
             "    len5_user_cfg_t cfg;", "    cfg = DEFAULT_LEN5_USER_CFG;"]
    casts = {"BOOT_VM_MODE": "boot_mode_t", "BP_DIR_PRED": "bp_dir_e",
             "BP_TAGE_WEAK_POLICY": "tage_weak_policy_t", "BPU_INIT_C2B": "2"}
    for key, literal in values.items():
        field = "BP." + key[3:] if key.startswith("BP_") else key
        if key.startswith("CDB_ROW"):
            field = f"CDB_ROWS[{key[-1]}]"
        if key in casts:
            literal = f"{casts[key]}'({literal})"
        lines.append(f"    cfg.{field} = {literal};")
    return "\n".join(lines + ["    return cfg;", "  endfunction", "",
                              "  localparam len5_user_cfg_t FPGA_USER_CFG = fpga_config();",
                              "endpackage", ""])


if __name__ == "__main__":
    try:
        flow = flow_settings(sys.argv[1])
        _, digest = cpu_settings(sys.argv[2])
        # Encode spaces for Make's word splitting after validation.
        for key, value in flow.items():
            print(key + "=" + value.replace(" ", "%20"))
        print("LEN5_PROFILE=" + digest[:12])
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"FPGA configuration: {error}")
