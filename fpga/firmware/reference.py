#!/usr/bin/env python3
"""Replay a smoke bundle against the existing TC_SRAM testbench, off board."""
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from package import BANKS, SW


def simulate(binary, out, case, payload, cfg):
    out.mkdir(parents=True, exist_ok=True)
    data = bytearray()
    with (out / "main.hex").open("w") as hexfile:
        for seg in case["segments"]:
            start = seg["payload_offset"]
            chunk = payload[start:start+seg["file_size"]]
            data.extend(chunk)
            base = cfg[BANKS[seg["bank"]] + "_BASE_ADDR"]
            print("@%08X" % (base + seg["offset"]), file=hexfile)
            for pos in range(0, len(chunk), 16):
                print(chunk[pos:pos+16].hex(" "), file=hexfile)
    if hashlib.sha256(data).hexdigest() != case["sha256"]:
        return False
    with (out / "sim.log").open("w") as log:
        status = subprocess.run([binary, "+firmware=main.hex", "--max_cycles=10000000",
                                 "--dump_waves=false", "--dump_trace=false"],
                                cwd=out, stdout=log, stderr=subprocess.STDOUT)
    text = (out / "sim.log").read_text(errors="replace")
    lines = re.findall(r'SERIAL MONITOR > received string:.*?"(.*)"', text)
    (out / "serial.txt").write_text("".join(line + "\n" for line in lines))
    backend = "backend=1 imem_latency=%d dmem_latency=%d" % (
        cfg["IMEM_LATENCY"], cfg["DMEM_LATENCY"])
    return (status.returncode == 0 and backend in text and
            "Program exit with code: 0x00 (SUCCESS)" in text and lines and
            re.fullmatch(r"LEN5 [1-9]\d* [1-9]\d* %d 1" % case["iterations"], lines[-1]))


def main():
    out = Path(os.environ["FPGA_SW"]).resolve()
    manifest = json.loads((out / "manifest.json").read_text())
    cfg = manifest["config"]
    if any(c["suite"] == "coremark" and not c["iterations"] for c in manifest["cases"]):
        raise SystemExit("Prepare a SMOKE=1 bundle for TC_SRAM simulation")
    ref = Path(os.getenv("FPGA_REF", Path(os.environ["FPGA_HW"]) / "reference")).resolve()
    ref.mkdir(parents=True, exist_ok=True)
    # Reuse exactly the same LEN5 overrides as the FPGA model, even when the
    # parent shell has exported simulator-specific options.
    cpu = json.loads((Path(os.environ["FPGA_HW"]) / "config/len5.json").read_text())
    names = subprocess.check_output(["bash", "scripts/sim/config-args.sh", "all", "names"],
                                    cwd=SW.parent, text=True).split()
    env = dict(os.environ, MAKEFLAGS="-j1", MAKEOVERRIDES="", CCACHE_DISABLE="1")
    for name in names + ["SUITE"]:
        env.pop(name, None)
    env.update({key: str(value) for key, value in cpu.items()})
    with (ref / "build.log").open("w") as log:
        overrides = [f"{key}={cfg[key]}" for key in (
            "BOOT_PC", "SERIAL_ADDR", "EXIT_ADDR", "IMEM_BASE_ADDR", "DMEM_BASE_ADDR",
            "IMEM_SIZE_BYTES", "DMEM_SIZE_BYTES", "IMEM_LATENCY", "DMEM_LATENCY")]
        subprocess.run(["make", "-j1", "verilator-build", f"BUILD_DIR={ref}", "JOBS=1",
                        "MEMORY_BACKEND=TC_SRAM", *overrides],
                       cwd=SW.parent, check=True, stdout=log, stderr=subprocess.STDOUT,
                       env=env)
    payload = (out / "payload.bin").read_bytes()
    binary = ref / "normal/sim-verilator/Vtb_bare"
    passed = 0
    verified = []
    for case in manifest["cases"]:
        ok = not case["unsupported"] and simulate(binary, ref / case["id"], case, payload, cfg)
        print(case["id"], "PASS" if ok else "FAIL", flush=True)
        if ok:
            verified.append(dict(id=case["id"], sha256=case["sha256"], dir=case["id"]))
            passed += 1
    (ref / "verified.json").write_text(json.dumps(verified, indent=2) + "\n")
    print(f"{passed}/{len(manifest['cases'])} passed TC_SRAM")
    return int(passed != len(manifest["cases"]))


if __name__ == "__main__":
    raise SystemExit(main())
