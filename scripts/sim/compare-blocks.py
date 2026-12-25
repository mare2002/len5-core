#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
"""Build and measure block retirement on the same SRAM images and execution resources."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[2]
BASE = "d63e486ee86eb4193abd4f5e72059fde2cdf16e1"
SETTINGS = ("--LEN5_MULTIPLE_ISSUES=4", "--ISSUE_WIDTH=4", "--ALU_ISSUE_WIDTH=4", "--ALU_NUM_UNITS=2")
MODES = {"baseline": None, "conventional": None, "off": 0, "backward": 1, "forward": 2}
RENAMING = runpy.run_path(str(ROOT / "scripts/sim/compare-renaming.py"))


def prepare(out, mode, cdb=False):
    source = out / mode
    source.mkdir(exist_ok=True)
    if mode == "baseline":
        archive = out / "baseline.tar"
        subprocess.run(["git", "archive", "-o", archive, BASE], cwd=ROOT, check=True)
        subprocess.run(["tar", "-xf", archive], cwd=source, check=True)
    else:
        for name in ("fusesoc.conf", "len5.core", "makefile"):
            shutil.copy2(ROOT / name, source)
        for name in ("rtl", "tb", "scripts"):
            shutil.copytree(ROOT / name, source / name, dirs_exist_ok=True)
    bench = source / "tb/tb_bare.sv"
    marker = "  `undef BP_BE"
    text = bench.read_text()
    assert text.count(marker) == 1
    counters = "`define LEN5_RENAMED\n"
    if mode != "baseline":
        counters += "`define LEN5_BLOCK_PERF\n"
    if cdb:
        counters += "`define LEN5_CDB_PERF\n"
    for name in ("rename_performance.svh", "block_performance.svh"):
        counters += (ROOT / "tb/expipe" / name).read_text()
    if cdb:
        counters += (ROOT / "tb/expipe/cdb_performance.svh").read_text()
    bench.write_text(text.replace(marker, counters + marker))
    return source


def build(out, mode, latency, jobs, debug, settings=None):
    source = prepare(out, mode, cdb=settings is not None)
    path = out / f"{mode}-{latency}" / "normal"
    target = "sim-diff" if debug else "sim"
    model = path / f"{target}-verilator"
    path.mkdir(parents=True, exist_ok=True)
    options = list(settings or SETTINGS) + [f"--DMEM_LATENCY={latency}"]
    if MODES[mode] is not None:
        options += ["--BB_COMMIT_EN=1", f"--BB_MERGE_MODE={MODES[mode]}"]
    with (path.parent / "build.log").open("w") as log:
        def run(cmd, cwd):
            print(" ".join(map(str, cmd)), file=log, flush=True)
            subprocess.run(cmd, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, check=True)
        run(["fusesoc", "run", "--no-export", "--target", target, "--tool", "verilator",
             "--build-root", path, "--setup", "polito:len5:len5", *options], source)
        if debug:
            subprocess.run(["bash", ROOT / "scripts/sim/prepare-diff.sh"], cwd=model,
                           env={**os.environ, "FILES_ROOT": str(source), "JOBS": str(jobs),
                                "SPIKE_SRC": os.environ.get("SPIKE_SRC", ROOT / "sw/vendor/riscv-isa-sim"),
                                "SPIKE_BUILD": os.environ.get("SPIKE_BUILD", ROOT / "build/spike-build")},
                           stdout=log, stderr=subprocess.STDOUT, check=True)
        flags = []
        if settings and "--NUM_CDB=1" not in settings:
            # The CDB suite records its own per-cycle trace. Keep full FST
            # depth for the single-channel Phase 2 waveform scoreboard.
            flags = ["VERILATOR=verilator --trace-depth 1"]
        run(["make", "--no-print-directory", "-B", *flags, "Vtb_bare.mk"], model)
        run(["make", "--no-print-directory", f"-j{jobs}", "-f", "Vtb_bare.mk",
             "OPT_GLOBAL=-O1", "OPT_SLOW=-O0", "OPT_FAST=-O0", "CXX=/usr/bin/g++", "OBJCACHE="],
            model)


def measure(model, image, latency, args):
    name = image_name(image)
    run = (model / "diff" if args.diff else model) / name
    (run / "logs").mkdir(parents=True, exist_ok=True)
    pattern = "sim-diff-verilator" if args.diff else "sim*-verilator"
    binary = max((model / "normal").glob(f"{pattern}/Vtb_bare"),
                 key=lambda f: f.stat().st_mtime, default=None)
    if binary is None:
        raise FileNotFoundError(f"no {pattern} executable under {model}/normal")
    cmd = [binary, f"--max_cycles={args.max_cycles}", f"--dump_waves={str(args.dump_waves).lower()}",
           f"+firmware={image}", "+bp_stats"]
    if getattr(args, "trace_cdb", False):
        cmd.append("+cdb_trace")
    if args.diff:
        cmd.extend(["--diff", f"--run_dir={run}"])
    with (run / "sim.log").open("w") as log:
        subprocess.run(cmd, cwd=run, stdout=log, stderr=subprocess.STDOUT, check=True)
    text = (run / "sim.log").read_text()
    assert "(SUCCESS)" in text and f"dmem_latency={latency} " in text, run
    memory = json.loads((run / "memory-performance.json").read_text())
    counters = {}
    for line in text.splitlines():
        if line.startswith(("RENAME_PERF ", "RENAME_BP ", "BLOCK_MEMORY ", "BLOCK_PERF ")):
            counters.update({k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", line)})
    cycles = memory["cycles"]
    assert cycles == counters["cycles"] and memory["backend"] == 1, run
    assert not counters["missing_samples"], run
    if "published" in counters:
        assert counters["published"] + counters["precise"] == memory["retired"], run
    if args.diff:
        report = json.loads((run / "logs/diff/report.json").read_text())
        assert report["status"] == "passed" and not report["out_of_order_commits"], run
        assert 0 < report["checkpoints"] <= report["committed"], run
        counters.update(committed=report["committed"], checkpoints=report["checkpoints"])
    loads, stores = memory["ports"][1:]
    if name == "independent-loads":
        assert loads["accepted"] == 8 and counters["pairs"] == 7, run
        assert loads["max_outstanding"] >= latency, run
    if name.endswith("-stock"):
        counters["kernel_cycles"] = int(re.search(r"Cycles: (\d+)", text)[1])
        counters["kernel_retired"] = int(re.search(r"Instructions: (\d+)", text)[1])
    def ratio(total, count):
        return total / count if count > 0 else None
    return dict(model=model.name, firmware=name, sha256=hashlib.sha256(image.read_bytes()).hexdigest(),
                retired=memory["retired"], ipc=memory["ipc"], load_interval=ratio(counters["load_span"], loads["accepted"]-1),
                store_interval=ratio(counters["store_span"], stores["accepted"]-1),
                peak_loads=loads["max_outstanding"], peak_stores=stores["max_outstanding"],
                stores_per_cycle=stores["requests_per_cycle"], average_used=counters["used"]/cycles,
                recovery_cycles=ratio(counters["first_correct_issue_cycles"], counters["restart_windows"]),
                **counters)


def image_name(image):
    return image.parent.name if image.name == "main.hex" else image.stem


def compare(out, args, images):
    rows = []
    for latency in args.latencies:
        for mode in args.modes:
            directory = out / f"{mode}-{latency}"
            summary = directory / ("diff-summary.json" if args.diff else "summary.json")
            results = {r["firmware"]: r for r in json.loads(summary.read_text())}
            for image in images:
                row = results[image_name(image)]
                assert row["model"] == directory.name, directory
                assert row["sha256"] == hashlib.sha256(image.read_bytes()).hexdigest(), directory
                work = (directory / "diff" if args.diff else directory) / row["firmware"]
                memory = json.loads((work / "memory-performance.json").read_text())
                assert (memory["cycles"], memory["retired"]) == (row["cycles"], row["retired"]), work
                row["loads"], row["stores"] = (port["accepted"] for port in memory["ports"][1:])
                if not MODES[mode]:
                    assert not row.get("merges") and not row.get("merge_attempts"), work
                if MODES[mode] is None:
                    assert not row.get("publications"), work
                elif row["firmware"] in RENAMING["BENCHMARKS"]:
                    assert row["published"] > row["publications"] > 0, work
                    if MODES[mode] and row["firmware"] == "st":
                        assert row["merges"] > 0, work
                if row.get("publications"):
                    row["blocks_per_publication"] = row["originals"] / row["publications"]
                    row["instructions_per_publication"] = row["published"] / row["publications"]
                    row["rejected_searches"] = row["merge_attempts"] - row["merges"]
                    assert row["rejected_searches"] >= 0, directory
                if "kernel_retired" in row:
                    row["kernel_ipc"] = row["kernel_retired"] / row["kernel_cycles"]
                rows.append(row)
    for image in images:
        matching = [r for r in rows if r["firmware"] == image_name(image)]
        # Printing different timing digits changes the shutdown instruction count.
        assert len({r.get("kernel_retired", r["retired"]) for r in matching}) == 1, image
    output = out / ("diff-comparison.csv" if args.diff else "comparison.csv")
    with output.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=dict.fromkeys(key for row in rows for key in row))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Compared {len(rows)} matched measurements in {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "build/phase2-perf")
    parser.add_argument("--modes", nargs="+", choices=MODES, default=list(MODES))
    parser.add_argument("--latencies", nargs="+", type=int, choices=(1, 2), default=[1, 2])
    suite = parser.add_mutually_exclusive_group()
    suite.add_argument("--image", type=Path, action="append", help="custom hex image, repeatable")
    suite.add_argument("--directed", action="store_true", help="mixed execution, rename, three apps and ten dependency seeds")
    parser.add_argument("--riscv-prefix", default="riscv64-unknown-elf", help="compiler prefix for --directed")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--dump-waves", action="store_true")
    parser.add_argument("--debug", action="store_true", help="build a simulator also usable with --diff")
    parser.add_argument("--diff", action="store_true", help="compare each retirement to Spike on the checked images")
    parser.add_argument("--max-cycles", type=int, default=1000000)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--reuse", action="store_true", help="reuse previously built simulators")
    action.add_argument("--build-only", action="store_true")
    action.add_argument("--report", action="store_true", help="check existing results and write comparison CSV")
    args = parser.parse_args()
    out = args.output.resolve()
    if ROOT / "build" not in out.parents:
        parser.error("use a directory under build/")
    out.mkdir(parents=True, exist_ok=True)
    (out / "FUSESOC_IGNORE").touch()
    images = []
    if not args.build_only:
        if args.image:
            images = [p.resolve(strict=True) for p in args.image]
        elif args.directed:
            integration = runpy.run_path(str(ROOT / "scripts/sim/check-multiple-exec-integration.py"))
            directory = out / "directed"
            directory.mkdir(exist_ok=True)
            sources = ["multiple_exec_integration.S", "phase1_renaming.S"]
            sources.extend(integration["rename_program"](directory, seed) for seed in range(10))
            images = [integration["firmware"](args, directory, source, boot=0x10180) for source in sources]
            for app in ("load_store", "shift", "hello_world"):
                subprocess.run(["make", "-BC", "sw", "app", f"PROJECT={app}",
                                f"LINKER={ROOT}/sw/linker/len5-sim.ld", f"BUILD_DIR={directory / app}"],
                               cwd=ROOT, check=True)
                images.append(directory / app / "main.hex")
        else:
            if not (out / "firmware/independent-loads/main.hex").exists():
                RENAMING["firmware"](prepare(out, "baseline"), out / "firmware")
            names = ["independent-loads", *RENAMING["BENCHMARKS"]]
            if not args.diff:
                names.extend(b + "-stock" for b in RENAMING["BENCHMARKS"])
            images = [out / "firmware" / name / "main.hex" for name in names]
    if args.report:
        compare(out, args, images)
        return
    failures = []
    for mode in args.modes:
        for latency in args.latencies:
            model = out / f"{mode}-{latency}"
            if not args.reuse:
                print("Building", model, flush=True)
                build(out, mode, latency, args.jobs, args.debug or args.diff)
            reports = {}
            target = model / ("diff-summary.json" if args.diff else "summary.json")
            if target.exists():
                reports = {r["firmware"]: r for r in json.loads(target.read_text())}
            for image in images:
                name = image_name(image)
                try:
                    result = measure(model, image, latency, args)
                    print(model.name, name, result["cycles"], result["retired"], result["ipc"], flush=True)
                    reports[name] = result
                except (subprocess.CalledProcessError, AssertionError) as error:
                    print(model.name, name, "FAILED", error, flush=True)
                    reports.pop(name, None)
                    failures.append((model.name, name))
                target.write_text(json.dumps(list(reports.values()), indent=2) + "\n")
    if failures:
        raise SystemExit(f"failed simulations: {failures}")


if __name__ == "__main__":
    main()
