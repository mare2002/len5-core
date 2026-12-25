#!/usr/bin/env python3
"""Bounded full-core checks using the existing LEN5/Spike differential checker."""
import argparse
from collections import deque
import json
import os
from pathlib import Path
from random import Random
import runpy
import shlex
import subprocess
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
CASES = {
    "default": {},
    "rename": dict(ISSUE_WIDTH=4, ALU_ISSUE_WIDTH=4, ALU_NUM_UNITS=2,
                   PHYS_REGS=72, CHECKPOINT_DEPTH=1, DMEM_LATENCY=8),
    "fifo-mixed": dict(ISSUE_WIDTH=4, ALU_ISSUE_WIDTH=2, MULT_ISSUE_WIDTH=4, BU_ISSUE_WIDTH=2,
                       ALU_USE_FIFO=1, MULT_USE_FIFO=1, DIV_USE_FIFO=1, FPU_USE_FIFO=1,
                       BU_USE_FIFO=1, LSU_USE_FIFO=1, ALU_FIFO_DEPTH=4, MULT_FIFO_DEPTH=8,
                       DIV_FIFO_DEPTH=1, FPU_FIFO_DEPTH=2, BU_FIFO_DEPTH=4, LSU_FIFO_DEPTH=4),
    "lsu-wide": dict(ISSUE_WIDTH=8, LSU_ISSUE_WIDTH=8, LDBUFF_DEPTH=8, STBUFF_DEPTH=8,
                     LDBUFF_ISSUE_WIDTH=8, STBUFF_ISSUE_WIDTH=8),
    "lsu-narrow": dict(ISSUE_WIDTH=8, LSU_ISSUE_WIDTH=4, LDBUFF_DEPTH=4, STBUFF_DEPTH=8, MAX_EU_N=8,
                       LDBUFF_ISSUE_WIDTH=4, STBUFF_ISSUE_WIDTH=4),
    "lsu-fifo": dict(ISSUE_WIDTH=4, LSU_ISSUE_WIDTH=4, LDBUFF_DEPTH=4, STBUFF_DEPTH=4,
                     LSU_USE_FIFO=1, LSU_FIFO_DEPTH=8, LSU_SPILL_SKIP=0,
                     LDBUFF_ISSUE_WIDTH=4, STBUFF_ISSUE_WIDTH=4),
    "lsu-depth-one": dict(ISSUE_WIDTH=2, LSU_ISSUE_WIDTH=2, LDBUFF_DEPTH=1, STBUFF_DEPTH=1,
                          LDBUFF_ISSUE_WIDTH=2, STBUFF_ISSUE_WIDTH=2),
    "lsu-load-wide": dict(ISSUE_WIDTH=8, LSU_ISSUE_WIDTH=8, LDBUFF_DEPTH=8, STBUFF_DEPTH=8,
                          LDBUFF_ISSUE_WIDTH=8, STBUFF_ISSUE_WIDTH=1, COMMIT_SPILL_SKIP=0),
    "lsu-store-wide": dict(ISSUE_WIDTH=8, LSU_ISSUE_WIDTH=8, LDBUFF_DEPTH=8, STBUFF_DEPTH=8,
                           LDBUFF_ISSUE_WIDTH=1, STBUFF_ISSUE_WIDTH=8, LSU_USE_FIFO=1,
                           LSU_FIFO_DEPTH=16, LDBUFF_RR_ARBITER=1, COMMIT_SPILL_SKIP=0),
    "alu-mult": dict(ALU_NUM_UNITS=2, MULT_NUM_UNITS=2, ISSUE_WIDTH=4,
                     ALU_RR_ARBITER=0, MULT_RR_ARBITER=0),
    "alu-div": dict(ALU_NUM_UNITS=2, DIV_NUM_UNITS=2, ISSUE_WIDTH=2),
    "alu-fpu": dict(ALU_NUM_UNITS=2, FPU_NUM_UNITS=2, ISSUE_WIDTH=4,
                    ALU_RR_ARBITER=0, FPU_RR_ARBITER=0),
    "all-two": dict(ALU_NUM_UNITS=2, MULT_NUM_UNITS=2, DIV_NUM_UNITS=2,
                    FPU_NUM_UNITS=2, ISSUE_WIDTH=4, LEN5_MULT_SERIAL=1, FPU_PIPE_DEPTH=2),
    "three-alu": dict(ALU_NUM_UNITS=3, MULT_NUM_UNITS=2, ISSUE_WIDTH=2,
                      ALU_RR_ARBITER=0, MULT_RR_ARBITER=0, MULT_PIPE_DEPTH=2),
    "fp32-only": dict(ALU_NUM_UNITS=2, FPU_NUM_UNITS=2, ISSUE_WIDTH=2,
                      LEN5_D_EN=0, FPU_PIPE_DEPTH=2),
    "disabled-zero": dict(ALU_NUM_UNITS=1, MULT_NUM_UNITS=0, DIV_NUM_UNITS=0,
                          FPU_NUM_UNITS=0, LEN5_M_EN=0, LEN5_DIV_EN=0, LEN5_F_EN=0, LEN5_D_EN=0),
}
CRITICAL = ["-Werror-UNOPTFLAT", "-Werror-LATCH", "-Werror-MULTIDRIVEN",
            "-Werror-IMPLICIT", "-Werror-SELRANGE"]


def invoke(command, cwd, log, seconds):
    with log.open("w") as output:
        result = subprocess.run(["timeout", "-k", "5s", f"{seconds}s", *map(str, command)],
                                cwd=cwd, stdout=output, stderr=subprocess.STDOUT)
    if result.returncode:
        with log.open() as output:
            tail = deque(output, maxlen=12)
        raise RuntimeError(f"exit {result.returncode}: {log}\n" + "".join(tail))


def spike_options(model):
    # Reuse the recorded pinned archives; never start an unbounded Spike rebuild.
    build = Path(os.environ.get("SPIKE_BUILD", ROOT / "build/spike-build")).resolve()
    state = json.loads((build / ".len5-spike-build.json").read_text())
    reference = runpy.run_path(str(ROOT / "tb/verilator/diff/bootstrap_spike.py"))
    if state["inputs"]["configuration"]["revision"] != reference["PIN"]:
        raise RuntimeError("cached Spike revision differs from the checker pin")
    names = ("libriscv.a", "libdisasm.a", "libsoftfloat.a", "libfesvr.a")
    for name in names:
        stat = (build / name).stat()
        if [stat.st_size, stat.st_mtime_ns] != state["outputs"][name]:
            raise RuntimeError(f"cached Spike archive changed: {build / name}")
    if "#define RISCV_ENABLE_COMMITLOG" not in (build / "config.h").read_text():
        raise RuntimeError("cached Spike lacks commit logging")
    source = ROOT / "sw/vendor/riscv-isa-sim"
    sources = [path for path in source.rglob("*") if ".git" not in path.relative_to(source).parts]
    if reference["digest_files"](sources) != state["inputs"]["sources"]:
        raise RuntimeError("cached Spike sources changed; rebuild the reference separately")
    flags = f"-std=c++17 -DLEN5_DIFF -I. -I{build} -I{source} -I{source}/riscv -I{source}/softfloat"
    libs = " ".join(str(build / name) for name in names)
    (model / "diff-options.vc").write_text(f'-CFLAGS "{flags}"\n-LDFLAGS "{libs} -ldl -lpthread -lz"\n')


def firmware(args, directory, source, fp32=False, boot=0x10000):
    directory.mkdir(parents=True, exist_ok=True)
    source = ROOT / "tb/expipe" / source
    name = source.stem + ("-fp32" if fp32 else "")
    elf, image = directory / f"{name}.elf", directory / f"{name}.hex"
    isa, abi = ("rv64imf_zicsr", "lp64f") if fp32 else ("rv64imfd_zicsr", "lp64d")
    invoke([args.riscv_prefix + "-gcc", "-march=" + isa, "-mabi=" + abi,
            *(["-DLEN5_FP32_ONLY"] if fp32 else []), "-nostdlib", "-nostartfiles",
            f"-Wl,-Ttext={boot:#x}", "-Wl,-e,_start", "-Wl,--no-relax",
            source, "-o", elf], ROOT,
           directory / f"{name}-compile.log", 30)
    invoke([args.riscv_prefix + "-objcopy", "-O", "verilog", "--verilog-data-width=1", elf, image],
           ROOT, directory / f"{name}-objcopy.log", 30)
    return image


def rename_program(directory, seed):
    """Generate a reproducible RV64IMFD dependency stream. Spike supplies all expected results."""
    rng = Random(seed)
    integer = (5, 6, 7, 10, 11, 12, 13, 14, 15, 16, 17)

    def x():
        return f"x{rng.choice((0, *integer))}"

    def f():
        return f"f{rng.randrange(6)}"

    # Keep data, exit and initialization registers outside the operand pool.
    code = [".option norvc", ".option norelax", ".text", ".globl _start", "_start:",
            "li s0,0x50000", "li s1,0x20000100", "li t0,0x6000", "csrs mstatus,t0", "li s2,3"]
    code.extend(f"sd s2,{8*i}(s0)" for i in range(8))
    code.extend(f"li x{i},{rng.randrange(-1024, 1024)}" for i in integer)
    code.extend(f"fcvt.d.w f{i},x{10+i}" for i in range(6))
    operations = ("add addi xor sub sll mul divu remw sd ld sltu and addi csrrw beq bne "
                  "fcvt.d.w fmadd.d fadd.d fmul.d fcvt.w.d").split()
    for _ in range(400):
        op = rng.choice(operations)
        if op == "addi":
            code.append(f"addi {x()},{x()},{rng.randrange(-1024, 1024)}")
        elif op in ("sd", "ld"):
            code.append(f"{op} {x()},{rng.randrange(8)*8}(s0)")
        elif op == "csrrw":
            code.append(f"csrrw {x()},mscratch,{x()}")
        elif op in ("beq", "bne"):
            code.extend((f"{op} {x()},{x()},1f", f"addi {x()},{x()},-1", f"ld {x()},24(s0)", "1:"))
        elif op == "fcvt.d.w":
            code.append(f"fcvt.d.w {f()},{x()}")
        elif op == "fcvt.w.d":
            code.append(f"fcvt.w.d {x()},{f()},rtz")
        elif op.startswith("f"):
            code.append(op + " " + ",".join(f() for _ in range(4 if op == "fmadd.d" else 3)))
        else:
            code.append(f"{op} {x()},{x()},{x()}")
    code.extend(("sd zero,0(s1)", "1: j 1b", ".rept 32", "nop", ".endr"))
    source = directory / f"rename-{seed}.S"
    source.write_text("\n".join(code) + "\n")
    return source


def run_checked(model, run, image):
    (run / "logs").mkdir(parents=True, exist_ok=True)
    invoke([model / "Vtb_bare", "--diff", "--run_dir=" + str(run), "--max_cycles=5000",
            "--dump_waves=false", "--dump_trace=false", "--log_level=LOG_LOW", "+firmware=" + str(image)],
           ROOT, run / "console.log", 30)
    report = json.loads((run / "logs/diff/report.json").read_text())
    if (report["status"] != "passed" or report["committed"] < 80 or report["out_of_order_commits"] or
            report["checkpoints"] != report["committed"] or "(SUCCESS)" not in (run / "console.log").read_text()):
        raise RuntimeError(f"differential/program completion check failed: {run}")
    return report


def check_unit_counts(xml, cfg):
    # Count real execution cells, including the serial multiplier variant.
    # Stop before diagnostic strings with invalid XML control characters.
    with xml.open("rb") as stream:
        for _, cells in ET.iterparse(stream):
            if cells.tag == "cells":
                break
        else:
            raise RuntimeError(f"missing hierarchy: {xml}")
    counts = {}
    for unit in ("alu", "mult", "div", "fpu"):
        parameter = unit.upper() + "_NUM_UNITS"
        expected = cfg.get(parameter, 1)
        counts[unit] = len(cells.findall(f".//cell[@name='u_{unit}']"))
        if counts[unit] != expected:
            raise RuntimeError(f"{parameter}={expected} elaborated {counts[unit]} units: {xml}")
    return counts


def check_case(args, name, output):
    cfg = CASES[name]
    execute = args.simulate and name != "disabled-zero"
    directory = output / name
    directory.mkdir(parents=True, exist_ok=True)
    target = "sim-diff" if execute else "sim"
    invoke([args.fusesoc, "--cores-root=.", "run", "--no-export", "--target=" + target,
            "--tool=verilator", "--setup", "--build-root=" + str(directory), "polito:len5:len5",
            "--MEMORY_BACKEND=1", "--BOOT_PC_LO=65536", *[f"--{k}={v}" for k, v in cfg.items()]],
           ROOT, directory / "setup.log", 60)
    model = directory / (target + "-verilator")
    manifest = model / "polito_len5_len5_0.1.1.vc"
    options = next(line.split(":=", 1)[1] for line in (model / "config.mk").read_text().splitlines()
                   if line.startswith("VERILATOR_OPTIONS"))
    options = [*shlex.split(options), "-Wno-fatal", *CRITICAL]
    common = [args.verilator, "-f", manifest.name, *options]
    if execute:
        spike_options(model)
    invoke([common[0], "--lint-only", *common[1:]], model, directory / "lint.log", 60)
    result = dict(case=name, configuration=cfg, status="elaborated", artifacts=str(directory))
    if args.simulate:
        invoke([common[0], "--xml-only", *common[1:]], model, directory / "xml.log", 60)
        result["units"] = check_unit_counts(model / "Vtb_bare.xml", cfg)
    if not execute:
        print(f"PASS elaboration {name}", flush=True)
        return result
    invoke(["python3", ROOT / "tb/verilator/diff/layout.py", "Vtb_bare.xml", "diff_layout.hh",
            "--words-output", "diff-vpi-words.txt"], model, directory / "layout.log", 30)
    words = (model / "diff-vpi-words.txt").read_text().strip()
    with (model / "diff-options.vc").open("a") as stream:
        stream.write(f'-CFLAGS "-DVL_VALUE_STRING_MAX_WORDS={words}"\n')
    invoke([*common, "--output-split", "10000"], model, directory / "generate.log", args.build_timeout)
    invoke(["make", "--no-print-directory", "-j1", "-f", "Vtb_bare.mk", "OPT_FAST=-O0",
            "OPT_SLOW=-O0", "OPT_GLOBAL=-O0", "CXX=/usr/bin/g++", "OBJCACHE="], model,
           directory / "build.log", args.build_timeout)
    image = firmware(args, output / "firmware", "multiple_exec_integration.S", cfg.get("LEN5_D_EN") == 0)
    report = run_checked(model, directory / "run", image)
    result.update(status="passed", committed=report["committed"])
    print(f"PASS Spike {name}: {report['committed']} commits", flush=True)
    if name == "rename":
        image = firmware(args, output / "firmware", "phase1_renaming.S")
        run = directory / "rename"
        report = run_checked(model, run, image)
        loads = json.loads((run / "memory-performance.json").read_text())["ports"][1]
        if loads["max_outstanding"] < 2 or not report["flushed_divides"] or not report["late_load_responses"]:
            raise RuntimeError(f"missing concurrent loads or recovery coverage: {run}")
        result.update(rename_committed=report["committed"], max_loads=loads["max_outstanding"],
                      flushed_divides=report["flushed_divides"], late_load_responses=report["late_load_responses"])
        print(f"PASS Spike renaming and outstanding execution recovery: {report['committed']} commits", flush=True)
        result["random_commits"] = []
        for seed in range(args.rename_seeds):
            source = rename_program(output / "firmware", seed)
            image = firmware(args, output / "firmware", source)
            report = run_checked(model, directory / source.stem, image)
            result["random_commits"].append(report["committed"])
            print(f"PASS Spike rename seed {seed}: {report['committed']} commits", flush=True)
    if name.startswith("lsu-") or name == "rename":
        fault_image = firmware(args, output / "firmware", "load-store-unit/lsu_precise_faults.S")
        fault_run = directory / "precise-faults"
        (fault_run / "logs").mkdir(parents=True, exist_ok=True)
        invoke([model / "Vtb_bare", "--run_dir=" + str(fault_run), "--max_cycles=5000",
                "--dump_waves=false", "--dump_trace=false", "--log_level=LOG_LOW",
                "+firmware=" + str(fault_image)], ROOT, fault_run / "console.log", 30)
        if "(SUCCESS)" not in (fault_run / "console.log").read_text():
            raise RuntimeError(f"precise memory fault program failed: {fault_run}")
        result["precise_faults"] = "passed"
        print(f"PASS precise load/store access and alignment traps {name}", flush=True)

    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", default=",".join(CASES))
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--fusesoc", default=os.environ.get("FUSESOC", "fusesoc"))
    parser.add_argument("--verilator", default=os.environ.get("VERILATOR", str(ROOT.parent / "tool/verilator/5.040/bin/verilator")))
    parser.add_argument("--riscv-prefix", default=str(ROOT.parent / "tool/riscv/bin/riscv64-unknown-elf"))
    parser.add_argument("--build-timeout", type=int, default=300)
    parser.add_argument("--rename-seeds", type=int, default=0, help="run N random programs in the rename case")
    args = parser.parse_args()
    if args.simulate:
        version = subprocess.check_output(["timeout", "5s", args.verilator, "--version"], text=True)
        if not version.startswith("Verilator 5.040 "):
            parser.error("the existing differential checker requires Verilator 5.040 (XML API)")
    selected = args.cases.split(",")
    if args.rename_seeds < 0 or (args.rename_seeds and (not args.simulate or "rename" not in selected)):
        parser.error("--rename-seeds requires a nonnegative count, --simulate and the rename case")
    if args.build_timeout < 1 or any(name not in CASES for name in selected):
        parser.error("unknown case or invalid timeout")
    output = ROOT / "build/multiple-exec-integration"
    output.mkdir(parents=True, exist_ok=True)
    results = []
    try:
        for name in selected:
            results.append(check_case(args, name, output))
    except (RuntimeError, OSError, ValueError) as error:
        results.append(dict(case=name, status="failed", error=str(error)))
        print(str(error), flush=True)
        return 1
    finally:
        (output / "summary.json").write_text(json.dumps(results, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
