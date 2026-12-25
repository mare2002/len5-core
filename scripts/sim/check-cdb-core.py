#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
"""Build and check real W4 CDB topologies against Spike and physical ALU returns."""
import argparse
import collections
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess

ROOT = Path(__file__).resolve().parents[2]
BLOCKS = runpy.run_path(str(ROOT / "scripts/sim/compare-blocks.py"))
PHASE2 = runpy.run_path(str(ROOT / "scripts/sim/check-block-commit.py"))
EXEC = runpy.run_path(str(ROOT / "scripts/sim/check-multiple-exec-integration.py"))
STATIONS = ("STORE", "LOAD", "BR", "ALU", "MUL", "DIV", "FPU")
ALU = STATIONS.index("ALU")
PROGRAMS = ("nsichneu", "statemate", "matmult-int", "aha-mont64", "crc32", "edn", "st")
ROWS = {
    "1": ("STORE,LOAD,BR,ALU,MUL,DIV,FPU",),
    "2": ("ALU,MUL,DIV,BR", "LOAD,ALU[1],STORE,FPU"),
    "4": ("ALU,MUL,DIV", "LOAD,ALU[1]", "BR,ALU[2],STORE", "FPU,ALU[3]"),
    "priority": ("DIV,ALU,MUL", "LOAD,ALU[1]", "BR,ALU[2],STORE", "FPU,ALU[3]"),
    "route": ("ALU,MUL", "LOAD,ALU[1]", "BR,ALU[2],STORE", "FPU,ALU[3],DIV"),
    "0101": ("ALU,MUL,DIV", "LOAD", "BR,ALU[1],STORE", "FPU"),
    "1010": ("MUL,DIV", "LOAD,ALU", "BR,STORE", "FPU,ALU[1]"),
    "swap": ("ALU[1],MUL,DIV", "LOAD", "BR,ALU,STORE", "FPU"),
}
DIRECTED = list(ROWS)
# The stock benchmark images have no integer divides. Repeat both
# experiments with a busy producer so arbitration actually changes.
ROWS.update({
    "mul-first": ("MUL,ALU,DIV", "LOAD,ALU[1]", "BR,ALU[2],STORE", "FPU,ALU[3]"),
    "mul-route": ("ALU,DIV", "LOAD,ALU[1]", "BR,ALU[2],STORE", "FPU,ALU[3],MUL"),
})


def build(args, variant, mode):
    rows = ROWS[variant]
    out = args.output / variant
    out.mkdir(parents=True, exist_ok=True)
    config = dict(NUM_CDB=str(len(rows)))
    if variant not in ("1", "2", "4"):
        config.update({f"CDB_ROW{k}": row for k, row in enumerate(rows)})
    flags = subprocess.check_output(["bash", "scripts/sim/config-args.sh", "rtl", "fusesoc"],
                                    cwd=ROOT, env={"PATH": os.environ["PATH"], **config}, text=True)
    settings = (*BLOCKS["SETTINGS"][:3], "--ALU_NUM_UNITS=4", *flags.split())
    BLOCKS["build"](out, mode, 1, args.jobs, True, settings)


def topology(variant):
    # Physical station ID is independent of the priority rank and of the
    # code used in a packed configuration byte. STORE is source zero.
    result = []
    for row in ROWS[variant]:
        pairs = []
        for name in row.split(","):
            station, _, index = name.partition("[")
            pairs.append(STATIONS.index(station) + len(STATIONS) * int(index.rstrip("]") or "0"))
        result.append(pairs)
    return result


def metrics(model, name, variant):
    rows = topology(variant)
    counters = {"channels": [], "sources": {}, "histogram": []}
    directory = model / "diff" / name
    report = json.loads((directory / "logs/diff/report.json").read_text())
    assert report["status"] == "passed" and not report["out_of_order_commits"], directory
    memory = json.loads((directory / "memory-performance.json").read_text())
    counters.update(memory)
    masks = [0] * len(STATIONS)
    outputs = [0] * len(STATIONS)
    for k, row in enumerate(rows):
        for source in row:
            port, station = divmod(source, len(STATIONS))
            masks[station] |= 1 << k
            outputs[station] |= 1 << port
    for line in (directory / "sim.log").read_text().splitlines():
        if line.startswith("CDB_RUN "):
            _, cycles, idle, wait, alus, channels, mask, ports = line.split()
            assert int(cycles) == memory["cycles"] and int(alus) == 4 and int(channels) == len(rows)
            assert int(mask, 16) == int.from_bytes(bytes(masks), "little")
            assert int(ports, 16) == int.from_bytes(bytes(outputs), "little")
            counters.update(idle_loss=int(idle), commit_wait=int(wait), masks=masks, outputs=outputs)
        if line.startswith("CDB_HIST "):
            counters["histogram"].append(int(line.split()[2]))
        if line.startswith("CDB_BUS "):
            _, k, encoded, wins, stall, writes = line.split()
            row = rows[int(k)]
            expected = sum((1 + s % 7 + 8*(s//7)) << (8*r) for r, s in enumerate(row))
            assert int(encoded, 16) == expected, (variant, k, row, encoded)
            counters["channels"].append(dict(row=row, wins=int(wins), stall=int(stall), writes=int(writes)))
        if line.startswith("CDB_SRC "):
            s, req, won, denied, blocked, maximum = map(int, line.split()[1:])
            assert won + denied + blocked == req
            if not any(s in row for row in rows):
                assert req == 0
            else:
                counters["sources"][s] = dict(requests=req, wins=won, denied=denied, blocked=blocked, wait=maximum)
        if line.startswith(("RENAME_BP ", "BLOCK_PERF ", "BLOCK_MEMORY ")):
            for pair in line.split()[1:]:
                key, value = pair.split("=")
                counters[key] = int(value)
    assert "idle_loss" in counters and len(counters["channels"]) == len(rows)
    assert len(counters["histogram"]) == len(rows)+1 and sum(counters["histogram"]) == memory["cycles"]
    assert not counters["missing_samples"]
    total = sum(i*n for i, n in enumerate(counters["histogram"]))
    assert total == sum(c["wins"] for c in counters["channels"])
    for c in counters["channels"]:
        assert c["wins"] == sum(counters["sources"][s]["wins"] for s in c["row"])
    return counters


def trace_cycles(path):
    sample = None
    for line in path.read_text().splitlines():
        if line.startswith("BUS "):
            if sample:
                yield sample
            _, tick, *vectors = line.split()
            sample = dict(zip(("requests", "taken", "valid", "complete", "writes", "flush", "kill",
                               "issue", "publish", "retired"), (int(v, 16) for v in vectors)))
            sample.update(tick=int(tick), alu=[], cap={}, reg={})
        if line.startswith("ALU "):
            _, unit, tag, value = line.split()
            sample["alu"].append((int(unit), int(tag), int(value, 16)))
        if line.startswith(("CAP ", "REG ")):
            op, k, tag, value, dest, write, owner = line.split()
            sample[op.lower()][int(k)] = (int(tag), int(value, 16), int(dest), int(write), int(owner))
    if sample:
        yield sample


def check_trace(model, variant):
    rows = topology(variant)
    dest = {s: k for k, row in enumerate(rows) for s in row}
    alu = sorted(s for s in dest if s % 7 == ALU)
    mask = sum(1 << dest[s] for s in alu)
    pending, prev = {}, {}
    counts = collections.Counter()
    prev_batch = False
    events = list(trace_cycles(model / "diff/cdb_burst/sim.log"))
    assert events and events[6]["issue"] == 15
    issued = set()
    alu_bits = sum(1 << s for s in alu)
    for e in events:
        if e["flush"]:
            pending.clear()
            prev.clear()
        counts["alu_denied_while_served"] += bool((e["requests"] & ~e["taken"] & alu_bits) and
                                                    (e["taken"] & alu_bits))
        # The physical outputs must stay on their fixed wires regardless
        # of neighboring grants. Only this test program's first two bundles
        # have a guaranteed absence of flush, alias and nonwriter cases.
        expected = {}
        if not e["flush"]:
            for k, row in enumerate(rows):
                for source in row:
                    if e["requests"] >> source & 1:
                        expected[k] = source
                        break
        assert sum(1 << s for s in expected.values()) == e["taken"], e
        assert sum(1 << k for k in expected) == e["valid"] and expected.keys() == e["cap"].keys(), e
        assert not any(e["requests"] >> s & 1 for s in range(7*4) if s not in dest)
        assert sum(1 << k for k in e["reg"]) == e["complete"]
        for k, record in prev.items():
            if e["kill"] >> record[-1] & 1:
                assert k not in e["reg"] and not e["writes"] >> k & 1
            else:
                assert e["reg"][k] == record, (e, prev)
        assert e["reg"].keys() <= prev.keys()
        enabled = [record[2] for k, record in e["reg"].items() if e["writes"] >> k & 1]
        assert len(set(enabled)) == len(enabled)
        # The directed WAW chain writes 37/39, then 41/43 to a0. The
        # first pair coincides with a new producer. Only 43 may persist.
        if variant == "4" and model.name == "off-1":
            writers = {r[1]: (r[2], (e["writes"] >> k) & 1) for k, r in e["reg"].items() if r[3]}
            for older, newer in ((37, 39), (41, 43)):
                if older in writers and newer in writers:
                    assert writers[older][0] == writers[newer][0]
                    assert not writers[older][1] and writers[newer][1] == (newer == 43)
                    if newer == 39:
                        assert e["issue"]
                    counts[f"waw_{newer}"] += 1
        current = set()
        for k, s in expected.items():
            tag, value, *_ = e["cap"][k]
            if s % 7 != ALU:
                continue
            unit, result = pending.pop(tag)
            assert s == alu[unit % len(alu)] and value == result
            current.add(k)
            counts["alu_transfers"] += 1
            if len(issued) < 8:
                assert tag in range(8) and tag not in issued and value == (tag+10 if tag else 0)
                issued.add(tag)
        for unit, tag, value in e["alu"]:
            assert tag not in pending
            pending[tag] = unit, value
            counts[f"unit{unit}"] += 1
        batch = sum(1 << k for k in current) == mask
        counts["saturated"] += batch
        counts["consecutive"] += batch and prev_batch
        counts["parallel_writes"] += (e["writes"] & mask) == mask
        counts["one_path_busy"] += bool(e["requests"] & ~e["taken"]) and len(expected) < len(rows)
        counts["multiple_owners"] += len({r[-1] for r in e["reg"].values()}) > 1
        counts["same_owner"] += len(e["reg"]) > len({r[-1] for r in e["reg"].values()})
        counts["suppressed"] += sum(r[3] and not e["writes"] >> k & 1 for k, r in e["reg"].items())
        prev_batch = batch
        prev = e["cap"]
    assert len(issued) == 8 and all(counts[f"unit{i}"] for i in range(4))
    assert not pending and counts["alu_transfers"] == sum(counts[f"unit{i}"] for i in range(4))
    assert counts["saturated"] >= 2 and counts["parallel_writes"] >= 2
    if len(alu) == 4:
        assert counts["consecutive"]
        for index in (8, 9):
            assert events[index]["taken"] == sum(1 << s for s in alu)
            assert events[index + 1]["writes"] == 15
    if variant in ("0101", "1010", "swap"):
        assert counts["one_path_busy"]
        if variant == "0101" and model.name == "off-1":
            assert counts["alu_denied_while_served"]
    (model / "cdb-events.json").write_text(json.dumps(events, indent=2)+"\n")
    return counts


def recovery(args, model, reference):
    # These two trap programs use privileged state outside Spike's current
    # checker contract. Compare the full instruction trace through MMIO exit.
    for name, store in (("phase2_blocks", 0x4b023), ("block_publication", 0x43023)):
        run = model / name
        if not args.report:
            (run / "logs").mkdir(parents=True, exist_ok=True)
            image = PHASE2["assemble"](args.riscv_prefix, run, name)
            with (run / "sim.log").open("w") as log:
                subprocess.run([model / "normal/sim-diff-verilator/Vtb_bare", "--dump_trace=true",
                                "--max_cycles=10000", f"+firmware={image}", "+bp_stats"],
                               cwd=run, check=True, stdout=log, stderr=subprocess.STDOUT)
        log = (run / "sim.log").read_text()
        assert "(SUCCESS)" in log, run
        actual = PHASE2["retirements"](run, store)
        assert actual == reference.setdefault(name, actual), run
        if model.name != "conventional-1":
            stats = dict(pair.split("=") for line in log.splitlines() if line.startswith("BLOCK_PERF ")
                         for pair in line.split()[1:])
            assert int(stats["replays"]) and int(stats["published"]) > int(stats["publications"])
            if model.name in ("forward-1", "backward-1") and name == "phase2_blocks":
                assert int(stats["merges"]) > 0
        print("PASS recovery", model.parent.name, model.name, name, len(actual), flush=True)


def directed(args):
    directory = args.output / "directed"
    programs = ["cdb_burst.S", "multiple_exec_integration.S", "phase1_renaming.S"]
    directory.mkdir(parents=True, exist_ok=True)
    programs.extend(EXEC["rename_program"](directory, seed) for seed in range(10))
    images = [EXEC["firmware"](args, directory, p, boot=0x10180) for p in programs]
    for app in ("load_store", "shift", "hello_world"):
        dest = directory / app
        if not (dest / "main.hex").exists():
            subprocess.run(["make", "-BC", "sw", "app", f"PROJECT={app}",
                            f"LINKER={ROOT}/sw/linker/len5-sim.ld", f"BUILD_DIR={dest}"],
                           cwd=ROOT, check=True)
        images.append(dest / "main.hex")
    return images


def benchmarks(args):
    images = []
    for name in PROGRAMS:
        directory = args.output / "firmware" / name
        if not (directory / "main.hex").exists():
            subprocess.run(["make", "-BC", "sw", "benchmark", "SUITE=embench", f"BENCHMARK={name}",
                            f"LINKER={ROOT}/sw/linker/len5-sim.ld", f"BUILD_DIR={directory}",
                            "CDEFS=-DSPIKE_CHECK"], cwd=ROOT, check=True)
        images.append(directory / "main.hex")
    return images


def check_widths(args):
    # The main matrix varies result bandwidth at fixed W4. Also exercise
    # the narrow and wide endpoints through the physical EUs and Spike.
    args.trace_cdb = True
    image = EXEC["firmware"](args, args.output, "cdb_burst.S", boot=0x10180)
    for width, alus, channels in ((1, 1, 1), (2, 2, 2), (8, 8, 8)):
        out = args.output / "widths" / str(width)
        out.mkdir(parents=True, exist_ok=True)
        settings = (f"--ISSUE_WIDTH={width}", f"--LEN5_MULTIPLE_ISSUES={width}", f"--ALU_ISSUE_WIDTH={width}",
                    f"--ALU_NUM_UNITS={alus}", f"--NUM_CDB={channels}")
        if not args.reuse and not args.report:
            BLOCKS["build"](out, "off", 1, args.jobs, True, settings)
        if args.build_only:
            continue
        model = out / "off-1"
        if not args.report:
            BLOCKS["measure"](model, image, 1, args)
        run = model / "diff/cdb_burst"
        report = json.loads((run / "logs/diff/report.json").read_text())
        assert report["status"] == "passed" and not report["out_of_order_commits"]
        events = list(trace_cycles(run / "sim.log"))
        first = next(i for i, event in enumerate(events) if event["cap"])
        batch, following = events[first:first+2]
        assert batch["taken"] == sum(1 << (ALU + len(STATIONS)*p) for p in range(alus))
        assert batch["cap"] == following["reg"] and following["writes"] == (1 << channels)-1
        assert len({r[2] for r in batch["cap"].values()}) == channels
        assert sorted((r[0], r[1]) for r in batch["cap"].values()) == [
            (tag, tag+10 if tag else 0) for tag in range(width)]
        print("PASS width", width, "ALUs", alus, "channels", channels, "capture", batch["tick"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "build/phase3")
    parser.add_argument("--variants", nargs="+", choices=ROWS, default=DIRECTED)
    parser.add_argument("--modes", nargs="+", choices=("conventional", "off", "backward", "forward"))
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--riscv-prefix", default="riscv64-unknown-elf")
    suite = parser.add_mutually_exclusive_group()
    suite.add_argument("--benchmarks", action="store_true")
    suite.add_argument("--width-smoke", action="store_true", help="run the stock burst at W1, W2 and W8")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--build-only", action="store_true")
    action.add_argument("--reuse", action="store_true")
    action.add_argument("--report", action="store_true")
    args = parser.parse_args()
    args.output = args.output.resolve()
    if ROOT / "build" not in args.output.parents:
        parser.error("use a subdirectory of build/")
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "FUSESOC_IGNORE").touch()
    args.diff, args.dump_waves, args.max_cycles = True, False, 1000000
    if args.width_smoke:
        return check_widths(args)
    if not args.build_only:
        images = benchmarks(args) if args.benchmarks else directed(args)
    reference, retired = {}, {}
    for variant in args.variants:
        modes = args.modes or (["off", "conventional", "backward", "forward"] if variant in ("1", "2", "4") else ["off"])
        for mode in modes:
            if not args.reuse and not args.report:
                build(args, variant, mode)
            if args.build_only:
                continue
            model = args.output / variant / (mode + "-1")
            data = {}
            if not args.benchmarks:
                recovery(args, model, reference)
            for image in images:
                name = BLOCKS["image_name"](image)
                args.trace_cdb = name == "cdb_burst"
                if not args.report:
                    BLOCKS["measure"](model, image, 1, args)
                data[name] = metrics(model, name, variant)
                data[name]["sha256"] = hashlib.sha256(image.read_bytes()).hexdigest()
                if args.benchmarks:
                    assert retired.setdefault(name, data[name]["retired"]) == data[name]["retired"]
                if args.trace_cdb:
                    coverage = check_trace(model, variant)
                    if mode != "conventional" and len(ROWS[variant]) == 4:
                        assert coverage["same_owner"] and coverage["multiple_owners"]
                    if variant == "4" and mode == "off":
                        assert coverage["suppressed"] and coverage["waw_39"] and coverage["waw_43"]
                    print("Coverage", dict(coverage), flush=True)
                print("PASS", variant, mode, name, data[name]["cycles"], data[name]["ipc"], flush=True)
            filename = "benchmarks" if args.benchmarks else "directed"
            (model / f"cdb-{filename}.json").write_text(json.dumps(data, indent=2)+"\n")


if __name__ == "__main__":
    main()
