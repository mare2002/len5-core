#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
"""Follow a dropped training request through a real W4 block-mode redirect."""
import argparse
import json
from pathlib import Path
import runpy
import subprocess

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "build/phase2-btq"
CHECK = runpy.run_path(str(ROOT / "scripts/sim/check-block-commit.py"))
BTQ = "gen_btq.u_btq."


def build(jobs, channels, alus):
    model = OUT / "model"
    directory = model / "sim-verilator"
    with (OUT / "build.log").open("w") as log:
        def run(command, cwd):
            subprocess.run(command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, check=True)

        run(["fusesoc", "run", "--no-export", "--target", "sim", "--tool", "verilator",
             "--build-root", model, "--setup", "polito:len5:len5", "--LEN5_MULTIPLE_ISSUES=4",
             "--ISSUE_WIDTH=4", "--ALU_ISSUE_WIDTH=4", f"--ALU_NUM_UNITS={alus}", f"--NUM_CDB={channels}", "--DMEM_LATENCY=1",
             "--BB_COMMIT_EN=1", "--BB_MERGE_MODE=0", "--BP_BTQ_DEPTH=2"], ROOT)
        run(["make", "--no-print-directory", "-B", "Vtb_bare.mk"], directory)
        run(["make", "--no-print-directory", f"-j{jobs}", "-f", "Vtb_bare.mk",
             "OPT_GLOBAL=-O1", "OPT_SLOW=-O0", "OPT_FAST=-O0", "CXX=/usr/bin/g++", "OBJCACHE="], directory)


def check(wave, depth, channels, alus):
    pending, redirects = {}, []
    dropped = allocated = 0
    resume = None
    for tick, v in CHECK["samples"](wave):
        assert v["Len5Cfg.NUM_CDB"] == channels
        assert v["Len5Cfg.ALU_NUM_UNITS"] == alus
        assert v["Len5Cfg.BP.BTQ_DEPTH"] == depth and v["Len5Cfg.ISSUE_WIDTH"] == 4
        assert v["Len5Cfg.BB_COMMIT_EN"] and v["Len5Cfg.BB_MERGE_MODE"] == 0
        issued = bin(v["issue_comm_valid"]).count("1")
        if v["ex_mis_flush"]:
            pending.clear()
            resume = None
            continue
        if issued and resume is not None:
            assert v["issue_comm_rob_data[0].instr_pc"] == resume["next_pc"], (tick, resume)
            redirects.append(dict(resume, resumed=tick))
            resume = None

        if not v["block_mode"]:
            assert not pending
            continue

        # Match the redirect before removing the registered completion. Every
        # tag must still refer to the same PC and issue-time CFI identifier.
        occupied = v[CHECK["ROB"] + "occupied"]
        releases = v[CHECK["ROB"] + "invalidate"]
        for tag in pending:
            assert occupied >> tag & 1, (tick, tag)
        if v["bb_redirect"]:
            tag = v["observed_branch.rob_idx"]
            branch = pending[tag]
            assert v["observed_branch.valid"] and v[CHECK["STAGE"] + "complete"]
            completed = v[CHECK["STAGE"] + "complete"]
            assert releases >> tag & 1 and any(
                completed >> k & 1 and v[CHECK["STAGE"] + f"cdb_q[{k}].rob_idx"] == tag
                for k in range(completed.bit_length()))
            assert v["fetch_mis_flush_o"] and v["fetch_pcgen_valid_o"] and v["fetch_res_o.mispredict"]
            assert v["fetch_res_o.pc"] == v["observed_branch.pc"] == branch["pc"]
            assert v["fetch_cfi_cut_o"] == branch["cfi"] and v["bb.restart"] == branch["slot"]
            assert bin(v[BTQ + "resolve_match"]).count("1") == int(not branch["dropped"])
            word = branch["word"]
            resume = None
            if word & 0x7f == 0x63:
                taken = v["fetch_res_o.taken"]
                assert taken != branch["predicted"]
                offset = ((word >> 31) * -4096 + ((word >> 7) & 1) * 2048 +
                          ((word >> 25) & 63) * 32 + ((word >> 8) & 15) * 2)
                target = branch["pc"] + offset
                assert v["fetch_res_o.target"] == target
                resume = dict(branch, tag=tag, redirect=tick, kill=v["bb_kill"],
                              next_pc=target if taken else branch["pc"] + 4)
        for tag in list(pending):
            if releases >> tag & 1:
                del pending[tag]

        # The test config has one branch issue channel. Full means all slots
        # occupied with no simultaneous pop credit, independent of counters.
        if v[BTQ + "issue_valid_i"]:
            tag = v[BTQ + "issue_rob_i[0]"]
            lane, = [i for i in range(issued) if v[f"comm_issue_rob_tail_idx[{i}]"] == tag]
            assert tag not in pending and not (occupied >> tag & 1)
            drop = not v[BTQ + "allocated"]
            assert drop == (bin(v[BTQ + "valid"]).count("1") == depth and not v[BTQ + "pop"])
            dropped += int(drop)
            allocated += int(not drop)
            pending[tag] = dict(issue=tick, pc=v[f"issue_comm_rob_data[{lane}].instr_pc"],
                                word=v[f"issue_comm_instr[{lane}].raw"], cfi=v[f"issue_cfi_id[{lane}]"],
                                slot=v[f"issue_block[{lane}]"], predicted=v["issue_ex_pred_taken"] >> lane & 1,
                                dropped=drop)
    matches = [event for event in redirects if event["dropped"] and event["kill"]]
    assert allocated and redirects, "no training or conditional redirect observed"
    if depth == 2:
        assert matches, "no dropped conditional branch redirected, squashed and resumed"
    return dict(depth=depth, allocated=allocated, dropped=dropped,
                dropped_redirects_with_squash=len(matches), redirects=redirects)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channels", type=int, choices=(1, 2, 4), default=1)
    parser.add_argument("--alus", type=int, default=2)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--reuse", action="store_true", help="reuse the depth-two simulator")
    parser.add_argument("--normal", type=Path, help="also check a W4 OFF depth-16 Vtb_bare")
    parser.add_argument("--riscv-prefix", default=str(ROOT.parent / "tool/riscv/bin/riscv64-unknown-elf"))
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "FUSESOC_IGNORE").touch()
    if not args.reuse:
        build(args.jobs, args.channels, args.alus)
    elf, image = OUT / "phase2_blocks.elf", OUT / "phase2_blocks.hex"
    subprocess.run([args.riscv_prefix + "-gcc", "-march=rv64imf_zicsr", "-mabi=lp64", "-nostdlib",
                    "-nostartfiles", "-Wl,-Ttext=0x10180,-e,_start,--no-relax",
                    ROOT / "tb/expipe/phase2_blocks.S", "-o", elf], check=True)
    subprocess.run([args.riscv_prefix + "-objcopy", "-O", "verilog", elf, image], check=True)
    models = {2: OUT / "model/sim-verilator/Vtb_bare"}
    if args.normal:
        models[16] = args.normal.resolve()
    for depth, binary in models.items():
        work = OUT / f"depth-{depth}"
        (work / "logs").mkdir(parents=True, exist_ok=True)
        with (work / "sim.log").open("w") as log:
            subprocess.run([binary, "--max_cycles=10000", "--dump_waves=true", f"+firmware={image}",
                            "+bp_stats"], cwd=work, stdout=log, stderr=subprocess.STDOUT, check=True)
        assert "(SUCCESS)" in (work / "sim.log").read_text(), work
        report = check(work / "logs/waves.fst", depth, args.channels, args.alus)
        (work / "coverage.json").write_text(json.dumps(report, indent=2) + "\n")
        print("PASS BTQ", {k: v for k, v in report.items() if k != "redirects"})


if __name__ == "__main__":
    main()
