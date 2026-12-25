#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
"""Replay W4 core waveforms against a program-order list of unpublished groups."""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import json
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[2]
STAGE = "u_commit_stage."
ROB = STAGE + "u_rob."
TABLE = STAGE + "gen_blocks.u_blocks."
MAP = "u_rename_map.gen_blocks."
MODES = ("conventional", "off", "backward", "forward")


def samples(wave):
    # Each alias can have several paths. Keep the backend names so that
    # net coalescing by different Verilator versions does not affect checks.
    scope, signals, values = [], defaultdict(list), {}
    with subprocess.Popen(["fst2vcd", wave], stdout=subprocess.PIPE, text=True) as stream:
        for line in stream.stdout:
            x = line.split()
            if not x:
                continue
            if x[0] == "$scope":
                scope.append(x[2])
            elif x[0] == "$upscope":
                scope.pop()
            elif x[0] == "$var" and "u_backend" in scope:
                path = ".".join(scope[scope.index("u_backend")+1:] + [x[4]])
                if len(scope) < 7 or path.startswith((STAGE, "u_rename_map.", "gen_btq.")):
                    signals[x[3]].append(path)
            elif x[0] == "$enddefinitions":
                break
        tick = 0
        for line in stream.stdout:
            if line[0] == "#":
                if values.get("rst_ni") and not values["clk_i"]:
                    yield tick, values
                tick = int(line[1:])
            elif line[0] in "01b":
                bits, code = line[1:].split() if line[0] == "b" else (line[0], line[1:].strip())
                if code in signals and bits.isdigit():
                    for name in signals[code]:
                        values[name] = int(bits, 2)
        assert stream.wait() == 0


@dataclass
class Group:
    slot: int
    pc: int
    total: int = 0
    position: int = 0
    originals: int = 1
    pending: dict = field(default_factory=dict)
    writes: dict = field(default_factory=dict)
    local: dict = field(default_factory=dict)

    def check(self, v, age, inherited):
        assert v[TABLE + f"order_q[{age}]"] == self.slot
        entry = TABLE + f"entry_q[{self.slot}]."
        assert v[STAGE + f"pc_q[{self.slot}]"] == self.pc
        assert v[TABLE + f"originals_q[{self.slot}]"] == self.originals
        assert v[entry + "total"] == self.total
        assert v[entry + "pending"] == len(self.pending)
        if not (v[TABLE + "closed"] >> self.slot) & 1:
            assert age == v[TABLE + "count_q"] - 1
            assert v[TABLE + "tail_position"] == self.position

        # Every exit must preserve the entire inherited RAT, including p0.
        assert all(inherited.get(a) != p for a, p in self.writes.items())
        inherited.update(self.writes)
        checkpoint = MAP + f"exit_q[{self.slot}]."
        owner = v[checkpoint + "p0_arch"]
        assert owner == next((a for a, p in inherited.items() if p == 0), 0)
        for arch in range(1, 64):
            assert v[checkpoint + f"phys[{arch}]"] == inherited.get(arch, 0)
        if age == 0 and v["bb_publish"]:
            assert v["u_rename_map.publish_write"] == sum(1 << a for a in self.writes)


def check(wave, mode, through_exit):
    coverage, groups, ordered, log = Counter(), [], [], []
    exit_coverage = None
    expected_head = expected_tail = 0
    restart_group = None
    last_commit, previous, previous_release = False, {}, set()
    last_div = set()
    releases = set()
    prev_replay = False
    reused = set()
    for tick, v in samples(wave):
        block = v["block_mode"]
        flush = v["ex_mis_flush"]
        issued = bin(v["issue_comm_valid"]).count("1")
        # Both bypass paths must reject a fault address. In particular the
        # replay request from the partially overlapping load is not data.
        channels = v["Len5Cfg.NUM_CDB"]
        assert channels and v["comm_cdb_ready"] == (1 << channels)-1
        coverage["alu_channels"] = bin(v["Len5Cfg.CDB_MASK[3]"]).count("1")
        forward, captures, completions = 0, {}, {}
        for k in range(channels):
            live = f"cdb_others_data[{k}]."
            record = STAGE + f"cdb_q[{k}]."
            if v["cdb_others_valid"] >> k & 1 and not flush:
                assert v[STAGE+"accept_cdb"] >> k & 1
                captures[k] = v[live+"rob_idx"]
                if not v[live+"except_raised"]:
                    forward |= 1 << k
                elif block:
                    coverage["replay_load"] += int(v[live+"except_code"] == 5)
            if v[STAGE+"complete"] >> k & 1:
                completions[k] = v[record+"rob_idx"]
            if k in previous and block and not flush:
                owner, = [g for g in groups if previous[k] in g.pending]
                assert v[STAGE+f"cdb_block_q[{k}]"] == owner.slot
                if v["bb_kill"] >> owner.slot & 1:
                    del previous[k]
                    coverage["killed_completion"] += 1
        assert v["u_operand_forwarding.cdb_valid_i"] == forward, (mode, tick)
        assert v["u_exec_stage.cdb_valid_i"] == forward, (mode, tick)
        assert completions == ({} if flush else previous), (mode, tick, completions, previous)
        previous = captures
        occupancy = v[ROB+"occupied"]
        head, tail = v[ROB+"head_idx"], v[ROB+"tail_idx"]
        assert (head, tail) == (expected_head, expected_tail), (mode, tick, head, tail)
        publish, merge = v["bb_publish"], v["bb_merge"]
        if prev_replay and block:
            assert not occupancy
            coverage["replay_exit"] += 1
        prev_replay = v["replay"]
        for tag in releases:
            assert not occupancy >> tag & 1
        releases.clear()
        for slot in previous_release:
            assert not (v[TABLE+"valid_q"] | v[TABLE+"dead_q"]) >> slot & 1
            coverage["next_eligible"] += 1
        tags = [v[f"comm_issue_rob_tail_idx[{i}]"] for i in range(issued)]
        if block:
            assert not ordered and not v["retire_valid"]
            assert len(groups) == v[TABLE+"count_q"]
            inherited = {a: v[f"u_rename_map.confirmed_q[{a}].phys"] for a in range(1, 64)
                         if v[f"u_rename_map.confirmed_q[{a}].valid"]}
            for age, group in enumerate(groups):
                group.check(v, age, inherited)
            eligible = [i for i in range(32) if not (occupancy >> i) & 1]
            assert tags == eligible[:issued], (tick, tags, eligible)
            if issued >= 2 and len(last_div) and any(b != a+1 for a, b in zip(tags, tags[1:])):
                coverage["sparse_grants_during_div"] += 1
            if last_div and any(t in reused for t in tags):
                coverage["tag_reuse_during_div"] += 1
            for k, complete in completions.items():
                owner, = [g for g in groups if complete in g.pending]
                record = STAGE + f"cdb_q[{k}]."
                if last_div and owner != groups[0] and complete not in last_div:
                    coverage["younger_completion"] += 1
                if not v[record+"except_raised"]:
                    reused.add(complete)
                    releases.add(complete)
                elif v[record+"except_code"] == 6:  # Store address misaligned
                    coverage["late_merged_fault"] += int(owner.originals > 1)
                del owner.pending[complete]
            if publish:
                group = groups.pop(0)
                assert group.slot == v["bb_head"] and group.total == v["bb_retired"]
                assert not group.pending and group.originals == v["bb_originals"]
                coverage["retired"] += group.total
                coverage["multi"] += int(group.total > 1)
                coverage["consecutive"] += int(last_commit)
            if v["bb_redirect"]:
                coverage["redirects"] += 1
                remaining = [g for g in groups if not v["bb_kill"] >> g.slot & 1]
                assert remaining == groups[:len(remaining)] and remaining[-1].slot == v["bb.restart"]
                coverage["killed_merged"] += sum(g.originals > 1 for g in groups[len(remaining):])
                coverage["squashed"] += len(groups)-len(remaining)
                groups = remaining
                last_div.intersection_update(t for g in groups for t in g.pending)
            if merge:
                assert mode in ("backward", "forward") and not v["bb_redirect"]
                absorbed, survivor = v["bb_absorbed"], v["bb_survivor"]
                older, younger = (absorbed, survivor) if mode == "forward" else (survivor, absorbed)
                idx = next(i for i, g in enumerate(groups) if g.slot == older)
                a, b = groups[idx:idx+2]
                assert b.slot == younger and not (v[TABLE+"check_unresolved"] >> older) & 1
                if mode == "backward":
                    assert not b.pending and (v[TABLE+"closed"] >> younger) & 1
                    coverage["backward_div"] += int(bool(last_div.intersection(a.pending)))
                else:
                    assert not a.pending
                    accepting = any(v[f"issue_block[{i}]"] == younger for i in range(issued))
                    coverage["forward_open"] += int(idx > 0 and accepting and bool(b.pending))
                coverage["merges"] += 1
                coverage["chained"] += int(a.originals+b.originals > 2)
                b.pc, b.slot = a.pc, survivor
                b.total += a.total
                b.originals += a.originals
                b.writes = {**a.writes, **b.writes}
                b.pending.update(a.pending)
                groups[idx:idx+2] = [b]
        else:
            assert not groups and not merge and not publish
            assert occupancy == sum(1 << tag for tag in ordered)
            assert tags == [(tail+i) % 32 for i in range(issued)]
            expected_tail = (tail + issued) % 32
            coverage["wrap"] += int(tail + issued >= 32)
            coverage["simultaneous"] += int(issued and v["retire_valid"])
            if v["retire_valid"]:
                assert ordered.pop(0) == head
                expected_head = (head + 1) % 32
                coverage["ordered_commit"] += 1
            if v["replay"]:
                if issued and restart_group is not None:
                    assert v["issue_comm_rob_data[0].instr_pc"] == restart_group.pc
                    coverage["merged_replay"] += int(restart_group.originals > 1)
                    coverage["restart_pc"] += 1
                    restart_group = None
                coverage["replay_issues"] += issued
                coverage["replay_retired"] += v["retire_valid"]
                coverage["replay_flush"] += flush
            if ordered and any(tag != ordered[0] for tag in completions.values()):
                coverage["out_of_order_result"] += 1
            ordered.extend(tags)

        last_div.difference_update(completions.values())
        for i, tag in enumerate(tags):
            instr = v[f"issue_comm_instr[{i}].raw"]
            if (instr & 0xfe00407f) == 0x02004033:
                last_div.add(tag)
                reused.clear()
            if (instr & 0xfffff07f) == 0x00102073 and last_div:
                coverage["fflags_during_div"] += 1
            if not block:
                continue
            slot = v[f"issue_block[{i}]"]
            pc = v[f"issue_comm_rob_data[{i}].instr_pc"]
            if v["first"] >> i & 1:
                assert all(g.slot != slot for g in groups)
                groups.append(Group(slot, pc))
                coverage["next_reuse"] += int(slot in previous_release)
                coverage["cross_bundle"] += int(i > 0)
            group = groups[-1]
            assert slot == group.slot
            group.position += 1
            group.total += 1
            if not v[f"issue_comm_rob_data[{i}].res_ready"]:
                group.pending[tag] = pc
            if v["alloc_valid"] >> i & 1:
                a, p = v[f"alloc_arch[{i}]"], v[f"alloc_phys[{i}]"]
                assert a != 0
                assert (a in group.local) == bool(v["reuse_name"] >> i & 1)
                if a in group.local:
                    assert group.local[a] == p
                    coverage["rewrites"] += 1
                else:
                    assert all(p not in g.writes.values() for g in groups)
                group.writes[a] = group.local[a] = p
        if issued == 4 and block and not v["first"] & 14:
            coverage["four_lanes"] += 1
        if flush:
            coverage["restart"] += int(block)
            if block:
                assert restart_group is None
                restart_group = groups[0]
            expected_head = expected_tail = 0
            groups.clear()
            last_div.clear()
            ordered.clear()
        previous_release = {v["bb.released"]} if v["bb.reclaim"] else set()
        last_commit = publish
        # Continue checking the hardware during shutdown, but never count
        # events in the idle loop toward the firmware's coverage goals.
        if coverage["retired"] + coverage["ordered_commit"] == through_exit and exit_coverage is None:
            exit_coverage = coverage.copy()
        if issued or completions or publish or merge or flush or v["bb_redirect"] or captures:
            log.append(dict(t=tick, mode="block" if block else ("replay" if v["replay"] else "ordered"),
                            head=head, tail=tail, issue=tags, cdb=captures, completion=completions,
                            occupied=hex(occupancy), released=sorted(releases), published=v["bb_retired"], kill=v["bb_kill"],
                            merge=[absorbed, survivor] if merge else [], flush=flush))
    assert exit_coverage is not None, (mode, through_exit, coverage)
    assert exit_coverage["restart_pc"] == exit_coverage["restart"]
    return exit_coverage, log



def assemble(prefix, out, program):
    elf, image = out / (program+".elf"), out / (program+".hex")
    subprocess.run([prefix+"-gcc", "-march=rv64imf_zicsr", "-mabi=lp64", "-nostdlib",
                    "-nostartfiles", "-Wl,-Ttext=0x10180,-e,_start,--no-relax",
                    ROOT / "tb/expipe" / (program+".S"), "-o", elf], check=True)
    subprocess.run([prefix+"-objcopy", "-O", "verilog", elf, image], check=True)
    return image


def simulate(binary, work, image, mode, store):
    (work/"logs").mkdir(parents=True, exist_ok=True)
    with (work/"sim.log").open("w") as f:
        subprocess.run([binary, "--max_cycles=10000", "--dump_waves=true", "--dump_trace=true",
                        f"+firmware={image}"], cwd=work, stdout=f, stderr=subprocess.STDOUT, check=True)
    assert "(SUCCESS)" in (work/"sim.log").read_text(), work
    trace = retirements(work, store)
    counts, events = check(work/"logs/waves.fst", mode, len(trace))
    (work/"coverage.json").write_text(json.dumps(counts, indent=2)+"\n")
    (work/"events.jsonl").write_text("".join(json.dumps(row)+"\n" for row in events))
    return counts, events, trace


def retirements(work, store):
    # Include the terminating store. The TB's shutdown delay can execute a
    # different number of idle-loop iterations after the external write.
    result = []
    for line in (work/"logs/sim-trace.log").read_text().splitlines():
        if line.startswith("core"):
            result.append(line)
            if f"({store:#018x})" in line:
                return result
    raise AssertionError(f"{work} did not retire the terminating store")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", type=Path, default=ROOT / "build/phase2-perf")
    parser.add_argument("--modes", nargs="+", choices=MODES, default=MODES)
    parser.add_argument("--latency", type=int, choices=(1, 2), default=1)
    parser.add_argument("--reuse", action="store_true", help="use existing W4 comparison models")
    parser.add_argument("--riscv-prefix", default=str(ROOT.parent / "tool/riscv/bin/riscv64-unknown-elf"))
    args = parser.parse_args()
    models = args.models.resolve()
    out = ROOT / "build/block-commit"
    out.mkdir(parents=True, exist_ok=True)
    (out / "FUSESOC_IGNORE").touch()
    if not args.reuse:
        subprocess.run(["python3", ROOT / "scripts/sim/compare-blocks.py", "--build-only",
                        "--output", models, "--modes", *args.modes, "--latencies", str(args.latency)], check=True)
    assert shutil.which("fst2vcd"), "Install GTKWave's fst2vcd to read core waveforms"
    image = assemble(args.riscv_prefix, out, "phase2_blocks")
    publication = assemble(args.riscv_prefix, out, "block_publication")
    reference = {}
    for mode in args.modes:
        work = out / (mode if args.latency == 1 else f"{mode}-{args.latency}")
        binary = max((models / f"{mode}-{args.latency}/normal").glob("sim*-verilator/Vtb_bare"),
                     key=lambda f: f.stat().st_mtime)
        counts, _, main_trace = simulate(binary, work, image, mode, 0x4b023)
        proof, events, proof_trace = simulate(binary, work/"publication", publication, mode, 0x43023)
        for name, actual in (("", main_trace), ("publication", proof_trace)):
            expected = reference.setdefault(name, actual)
            assert len(actual) == len(expected), (mode, name, len(actual), len(expected))
            for index, (observed, wanted) in enumerate(zip(actual, expected)):
                assert observed == wanted, (mode, name, index, observed, wanted)
        assert proof["fflags_during_div"], "an unrelated DIV blocked the pure CSR read"
        if mode != "conventional":
            tags = events[0]["issue"]
            # Four independent ALUs, followed by a serializing CSR. The
            # last capture is followed by completion, then publication.
            paths = proof["alu_channels"]
            beats = (4 + paths - 1) // paths
            assert len(tags) == 4 and events[beats+2]["published"] == 4
            seen = []
            for i in range(beats):
                batch = events[i+1]["cdb"]
                assert len(batch) == min(paths, 4-len(seen))
                seen.extend(batch.values())
                assert events[i+2]["completion"] == batch
                assert events[i+2]["released"] == sorted(batch.values())
            assert sorted(seen) == sorted(tags)
            assert all(events[i+1]["t"] == events[1]["t"] + 2*i for i in range(beats+2))
            assert not any(row["published"] for row in events[:beats+2])
        required = ["ordered_commit"]
        if mode == "conventional":
            assert not counts["multi"] and not counts["restart"]
            required += ["out_of_order_result", "wrap", "simultaneous"]
        else:
            required += ["multi", "consecutive", "four_lanes", "rewrites", "cross_bundle",
                         "younger_completion", "tag_reuse_during_div", "sparse_grants_during_div",
                         "squashed", "next_eligible", "restart", "replay_issues", "replay_retired",
                         "replay_flush", "replay_exit", "replay_load"]
        if mode in ("backward", "forward"):
            assert proof["late_merged_fault"] and proof["merged_replay"], (mode, proof)
            required += ["merges", "chained", "killed_merged",
                         "backward_div" if mode == "backward" else "forward_open"]
        else:
            assert not counts["merges"]
        missing = [event for event in required if not counts[event]]
        assert not missing, (mode, missing, counts)
        print("PASS", mode, "retirements through exit", len(reference[""]), dict(counts), flush=True)


if __name__ == "__main__":
    main()
