#!/usr/bin/env python3
"""Compare the pre-rename core and the working tree with identical SRAM firmware."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
BASE = "1320e6ffd58e4fe57a8f91308c4258b9413db3e1"
BENCHMARKS = ("nsichneu", "statemate", "matmult-int", "aha-mont64", "crc32", "st")
CONFIG = ("LEN5_MULTIPLE_ISSUES=2", "ISSUE_WIDTH=2", "ALU_ISSUE_WIDTH=2", "ALU_NUM_UNITS=2")


def sources(output, renamed):
    source = output / ("renamed" if renamed else "base")
    source.mkdir()
    if renamed:
        for name in ("fusesoc.conf", "len5.core", "makefile"):
            shutil.copy2(ROOT / name, source)
        for name in ("rtl", "tb", "scripts", "sw"):
            shutil.copytree(ROOT / name, source / name, ignore=shutil.ignore_patterns("riscv-isa-sim"))
    else:
        archive = output / "baseline.tar"
        subprocess.run(["git", "archive", "-o", archive, BASE], cwd=ROOT, check=True)
        subprocess.run(["tar", "-xf", archive], cwd=source, check=True)
        # Drive the same continuous startup reset on both models.
        shutil.copy2(ROOT / "tb/verilator/len5_tb.cpp", source / "tb/verilator")
    bench = source / "tb/tb_bare.sv"
    marker = "  `undef BP_BE"
    text = bench.read_text()
    assert text.count(marker) == 1
    counters = (ROOT / "tb/expipe/rename_performance.svh").read_text()
    if renamed:
        counters = "`define LEN5_RENAMED\n" + counters
    bench.write_text(text.replace(marker, counters + marker))
    return source


def firmware(base, output):
    # Stock checked firmware omits printing cycle-dependent digits at shutdown.
    for name in BENCHMARKS:
        for suffix, flags in (("", "-DSPIKE_CHECK"), ("-stock", "")):
            subprocess.run(["make", "-BC", "sw", "benchmark", "SUITE=embench", f"BENCHMARK={name}",
                            f"LINKER={base}/sw/linker/len5-sim.ld", f"BUILD_DIR={output / (name + suffix)}",
                            f"CDEFS={flags}"], cwd=base, check=True)
    burst = output / "independent-loads"
    burst.mkdir()
    subprocess.run(["riscv64-unknown-elf-gcc", "-march=rv64im", "-mabi=lp64", "-nostdlib",
                    "-Wl,-Ttext=0x10000,-Tdata=0x50000", ROOT / "tb/expipe/load-store-unit/independent_loads.S",
                    "-o", burst / "main.elf"], check=True)
    subprocess.run(["riscv64-unknown-elf-objcopy", "-O", "verilog", "--verilog-data-width=1",
                    burst / "main.elf", burst / "main.hex"], check=True)


def measure(model, image, latency):
    run = model / image.parent.name
    run.mkdir()
    with (run / "sim.log").open("w") as log:
        subprocess.run([model / "normal/sim-verilator/Vtb_bare", "--max_cycles=1000000",
                        f"+firmware={image}", "+bp_stats"], cwd=run, stdout=log, stderr=subprocess.STDOUT, check=True)
    text = (run / "sim.log").read_text()
    assert "(SUCCESS)" in text and f"dmem_latency={latency} " in text, run
    memory = json.loads((run / "memory-performance.json").read_text())
    counters = {}
    for label in ("RENAME_PERF", "RENAME_BP"):
        line = next(line for line in text.splitlines() if line.startswith(label))
        counters.update({k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", line)})
    cycles = memory["cycles"]
    assert cycles == counters["cycles"] and memory["backend"] == 1, run
    assert counters["missing_samples"] == 0, run
    loads, stores = memory["ports"][1:]
    if image.parent.name == "independent-loads":
        assert loads["accepted"] == 8 and counters["pairs"] == 7, run
        assert loads["max_outstanding"] >= latency, run
    if image.parent.name.endswith("-stock"):
        counters["kernel_cycles"] = int(re.search(r"Cycles: (\d+)", text)[1])
        counters["kernel_retired"] = int(re.search(r"Instructions: (\d+)", text)[1])
    windows = counters["restart_windows"]
    return dict(model=model.name, firmware=image.parent.name, sha256=hashlib.sha256(image.read_bytes()).hexdigest(),
                retired=memory["retired"], ipc=memory["ipc"], load_interval=counters["load_span"] / (loads["accepted"] - 1),
                peak_loads=loads["max_outstanding"], stores_per_cycle=stores["requests_per_cycle"],
                recovery_cycles=counters["first_correct_issue_cycles"] / windows if windows else None,
                average_used=counters["used"] / cycles, **counters)


def main():
    (ROOT / "build").mkdir(exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="rename-perf-", dir=ROOT / "build"))
    (output / "FUSESOC_IGNORE").touch()
    print(output, flush=True)
    base = sources(output, False)
    renamed = sources(output, True)
    images = output / "firmware"
    firmware(base, images)
    results = []
    for latency in (1, 2):
        reference = {}
        for source in (base, renamed):
            model = output / f"{source.name}-{latency}"
            subprocess.run(["make", "verilator-build", f"BUILD_DIR={model}", *CONFIG,
                            f"DMEM_LATENCY={latency}"], cwd=source, check=True)
            for name in ("independent-loads", *BENCHMARKS, *(b + "-stock" for b in BENCHMARKS)):
                record = measure(model, images / name / "main.hex", latency)
                if source == base:
                    reference[name] = record
                else:
                    assert reference[name]["sha256"] == record["sha256"], name
                    # The number of decimal digits printed depends on elapsed time.
                    counter = "kernel_retired" if name.endswith("-stock") else "retired"
                    assert reference[name][counter] == record[counter], name
                    record["cycle_change"] = record["cycles"] / reference[name]["cycles"] - 1
                print(record, flush=True)
                results.append(record)
                (output / "summary.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
