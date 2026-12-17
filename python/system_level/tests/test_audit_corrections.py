"""Independent checks for the branch predictor audit counterexamples."""

from collections import Counter
from pathlib import Path
from random import Random
import unittest
from unittest.mock import patch

from system_level.config import SEPARATE_ARCHITECTURES, load_config, variant_config
from system_level.frontend import Bundle, Fetched, Pred
from system_level.frontend_plots import plot_bp_optimization
from system_level.history import HistoryRing
from system_level.image import static
from system_level.instruction import Instruction
from system_level.predictor_hardware import hardware_estimate
from system_level.predictors import BTBHit, TageEntry
from system_level.simulator import Simulator
from system_level.smt import SMT
from system_level.workload import Timing


CONFIG = Path(__file__).resolve().parents[1] / "config"


def profile(group="a", variant="physical_abs"):
    return variant_config(load_config(CONFIG / f"bp-{group}.yaml"),
                          f"len5_ooo_commit@bp_{group}_{variant}")


def machine(program, config=None, arch="len5_ooo_commit"):
    config = profile() if config is None else config
    config["simulation"]["record_events"] = True
    timing = [Timing(40 if insn.kind == "div" else 1, "", 0, False, 0) for insn in program]
    return Simulator(arch, config, program, timing, seed=42)


class AuditCorrections(unittest.TestCase):
    def test_q1_writes_wait_for_the_independently_reconstructed_commit_prefix(self):
        pc = 0x1000
        program = [Instruction("div", pc=pc, destination=("x", 3), next_pc=pc+4),
                   Instruction("jump", pc=pc+4, encoding=0x0040006f, next_pc=pc+8)]
        program.extend(Instruction("alu", pc=pc+4*i, next_pc=pc+4*i+4) for i in range(2, 30))
        sim = machine(program)
        write_cycles = []
        original = sim.frontend.predictors.l1.train

        def observe_write(*args, **kwargs):
            write_cycles.append(sim.cycle)
            return original(*args, **kwargs)

        with patch.object(sim.frontend.predictors.l1, "train", side_effect=observe_write):
            sim.run()
        events = sim.stats.events
        by_uid = {e["uid"]: e["cycle"] for e in events if e["event"] == "commit"}
        self.assertLess(by_uid[2], by_uid[1])  # Preserve work-pointer retirement.
        resolved, observed, retired = set(), set(), set()
        frontier = 0
        writes = []
        for event in events:
            uid = event.get("uid")
            if event["event"] == "commit":
                retired.add(uid)
                while frontier + 1 in retired:
                    frontier += 1
            elif event["event"] == "btq_resolve" and not event["fault"]:
                resolved.add(uid)
            elif event["event"] == "btq_observe":
                observed.add(uid)
            elif event["event"] == "btq_client_write":
                self.assertIn(uid, resolved & observed)
                self.assertLessEqual(uid, frontier)
                writes.append((event["client"], event["cycle"]))
        self.assertEqual([cycle for client, cycle in writes if client == "l1_btb"], write_cycles)
        self.assertEqual(len(writes), 2)

    def test_q1_older_fault_blocks_younger_training_in_smt_and_serial_runs(self):
        pc = 0x1000
        def instructions(base):
            return [Instruction("div", pc=base, destination=("x", 3), next_pc=base+4),
                    Instruction("jump", pc=base+4, encoding=0x0040006f, next_pc=base+8),
                    Instruction("alu", pc=base+8, next_pc=base+12)]
        program = instructions(pc)
        sim = machine(program)
        while sim.rob.head is None:
            sim.step()
        sim.rob.head.faulted = True
        for _ in range(70):
            sim.step()
        self.assertTrue(sim.rob.head.done)
        self.assertEqual(sim.stats.counts["btq_trained"], 0)

        cfg = profile()
        cfg["smt"]["mode"] = "enabled"
        cfg["simulation"]["record_events"] = True
        timing = [Timing(40, "", 0, False, 0)] + [Timing(1, "", 0, False, 0)]*2
        smt = SMT("len5_ooo_commit", cfg, program, (timing, timing),
                  other_program=instructions(pc+0x2000), reference_thread=0)
        smt.run()
        for thread in smt.threads:
            events = thread.stats.events
            divs = [e["cycle"] for e in events if e["event"] == "commit" and e["uid"] == thread.thread_id+1]
            writes = [e["cycle"] for e in events if e["event"] == "btq_client_write"]
            self.assertTrue(divs)
            self.assertTrue(writes)
            self.assertLessEqual(divs[0], min(writes))

    def test_q2_pop_credit_width_and_client_completion(self):
        cfg = profile()
        cfg["frontend"]["btq"].update(capacity=1, allocation_width=1)
        jump = Instruction("jump", pc=0x1000, encoding=0x0040006f, next_pc=0x1004)
        front = machine([jump], cfg).frontend
        fetched = Fetched(static(jump), 0, False, 0, True, jump.next_pc, 0, None, "none", {}, 0)
        queue = front.btq
        queue.allocate(1, 0, 0, fetched, 2)
        queue.resolve(1, 3, True, jump.next_pc, False)
        queue.commit(1, 4)
        with patch.object(front.predictors.l1_ports, "write", side_effect=[False, True]):
            front.train(4)
            self.assertEqual(queue.entries[0].completed, {"l0_btb"})
            queue.stage(2, 0, 0, fetched, 5)
            queue.stage(3, 0, 0, fetched, 5)
            front.train(5)
            front.admit_training()
        self.assertEqual([entry.uid for entry in queue.entries], [2])
        self.assertEqual(front.stats.counts["btq_dropped_allocation_width"], 1)
        self.assertEqual([e["client"] for e in front.stats.events if e["event"] == "btq_client_write"],
                         ["l0_btb", "l1_btb"])
        queue.resolve(2, 6, True, jump.next_pc, True)
        queue.commit(2, 7)
        front.train(7)
        self.assertEqual(front.stats.counts["btq_trained"], 1)

    def test_f1_f2_f5_terminal_direction_and_modular_pc(self):
        pc = 0x1004  # Interior of an eight-instruction bundle.
        program = [Instruction("jump", pc=pc, encoding=0x00010067, next_pc=0x9000),
                   Instruction("jump", pc=pc+4, encoding=0x008000ef, next_pc=pc+12)]
        front = machine(program).frontend
        bundle = Bundle(1, pc, 1, front.slots(pc), 0)
        preds, _, _ = front.final_stage(bundle)
        self.assertEqual(front.choose_exit(bundle, preds), (None, pc+4))
        self.assertEqual(front.delivered(bundle), 1)
        self.assertEqual(front.ras.count, 0)

        branch = Instruction("branch", pc=pc, encoding=0x263, taken=True, next_pc=pc+4)
        front = machine([branch]).frontend
        self.assertEqual(front.walk(Bundle(1, pc, 1, front.slots(pc), 0))[0], [(0, True)])
        jump = Instruction("jump", pc=(1 << 64)-4, encoding=0x0080006f, next_pc=4)
        self.assertEqual(static(jump).target, 4)
        self.assertEqual(static(jump).fallthrough, 0)
        misaligned = Instruction("jump", pc=pc, encoding=0x002000ef, next_pc=pc+2)
        front = machine([misaligned]).frontend
        bundle = Bundle(1, pc, 1, front.slots(pc), 0)
        self.assertEqual(front.choose_exit(bundle, front.final_stage(bundle)[0]), (None, pc+4))
        self.assertEqual(front.ras.count, 0)

    def test_f3_f4_ordering_and_unchanged_successor(self):
        pc = 0x101c
        jump = Instruction("jump", pc=pc, encoding=0x0040006f, next_pc=pc+4)
        sim = machine([jump, Instruction("alu", pc=pc+4, next_pc=pc+8)])
        sim.run()
        events = sim.stats.events
        cycles = {event["event"]: event["cycle"] for event in events if event.get("bundle") == 1}
        self.assertLess(cycles["fe_request"], cycles["fe_memory_response"])
        self.assertEqual(cycles["fe_raw_accept"], cycles["fe_direction_launch"])
        self.assertLessEqual(cycles["fe_memory_response"], cycles["fe_direction_launch"])
        self.assertEqual(cycles["fe_deliver"], cycles["fe_direction_launch"] + 1)
        self.assertFalse(sim.stats.counts["fe_redirects:final"])
        self.assertEqual(next(e["mask"] for e in events if e["event"] == "fe_deliver"), 0x80)

    def test_r1_recovering_pop_preserves_the_exposed_top(self):
        pc = 0x1000
        ret = Instruction("jump", pc=pc, encoding=0x00008067, next_pc=0x300)
        cfg = profile()
        cfg["frontend"]["ras"]["depth"] = 2
        front = machine([ret], cfg).frontend
        front.ras.push(0x100)
        front.ras.push(0x200)
        bundle = Bundle(1, pc, 1, front.slots(pc), 0)
        _, _, checkpoints = front.final_stage(bundle)
        front.ras.push(0x300)
        front.ras.push(0x400)
        front.ras.restore(checkpoints[0])
        self.assertEqual(front.ras.top(), (0x100, ""))
        self.assertEqual(front.ras.count, 1)

    def test_l1_recent_slots_trace_validation_and_kind_fallback(self):
        pc = 0x1000
        branch = Instruction("branch", pc=pc, encoding=0x463, next_pc=pc+4, taken=False)
        front = machine([branch]).frontend
        l1 = front.predictors.l1
        for addr, kind in [(pc, "branch"), (pc+4, "jal"), (pc+8, "jal"), (pc, "branch")]:
            l1.train(addr, kind, True, addr+8, Counter(), "l1")
        self.assertEqual(l1.predict(pc).counter, 2)
        with self.assertRaisesRegex(ValueError, "control encoding or static target"):
            machine([Instruction("branch", pc=pc, next_pc=pc+4)])
        bundle = Bundle(1, pc, 1, front.slots(pc), 0)
        bundle.preds = [Pred("jal", True, pc+128, "l1")]
        bundle.hits["l0"] = [BTBHit("branch", pc+8, True, 0, 3, False, "branch", False)] + [None]*7
        self.assertEqual(front.choose_exit(bundle, front.final_stage(bundle)[0]), (0, pc+8))

    def test_d1_d2_d3_d4_scrub_forwarding_and_masked_aging(self):
        pc = 0x1000
        branch = Instruction("branch", pc=pc, encoding=0x463, next_pc=pc+4, taken=False)
        for variant, metadata in (("gshare", "gshare"), ("t6", "tage")):
            front = machine([branch], profile("e", variant)).frontend
            bundle = Bundle(1, pc, 1, front.slots(pc), 0, entered=256)
            self.assertEqual(front.direction_lookup(bundle, 0), {})
            bundle.entered = 257
            taken, snapshot = front.direction_lookup(bundle, 0)[pc]
            self.assertTrue(taken)
            self.assertIn(metadata, snapshot)
            p = front.predictors
            bypass = p.gshare.bypass if p.gshare is not None else p.tage_base_bypass
            for address in (0, 1, 0, 2):
                bypass.put(address, 3)
            self.assertIsNone(bypass.get(0))
            self.assertIsNotNone(bypass.get(1))
        counts = Counter()
        p.tage.storage[0][(0, 0)] = TageEntry(3, 7, 3)
        self.assertEqual(p.tage.age(2175, counts), set())
        self.assertEqual(p.tage.age(2176, counts), {0, 1, 4, 5})
        self.assertEqual(p.tage.storage[0][(0, 0)].useful, 2)
        self.assertEqual(counts["tage_training_aging_writes"], 4)
        self.assertEqual(counts["tage_training_writes"], 4)
        self.assertEqual(counts["tage_training_column_writes"], 32)
        self.assertEqual(p.tage.age(2304, counts), {2, 3})

    def test_h1_overwrite_repair_and_confirmation_under_drops(self):
        ring = HistoryRing(256, 64)
        ring.begin(1)
        ring.append((192, 0))
        self.assertEqual(ring.window(0), 0)
        ring.begin(2)
        ring.append((1, 1))
        self.assertEqual(ring.window(0, read_old=True), 0)
        self.assertIsNone(ring.window(0))
        ring.repair(192, False)
        ring.next = 193
        self.assertEqual(ring.window(193), 0)
        rng = Random(41)
        program = []
        expected = 0
        pc = 0x2000
        for _ in range(277):
            taken = bool(rng.randrange(2))
            expected = ((expected << 1) | taken) & ((1 << 64) - 1)
            program.append(Instruction("branch", pc=pc, encoding=0x00629463, taken=taken,
                                       next_pc=pc+(8 if taken else 4)))
            if not taken:
                program.append(Instruction("alu", pc=pc+4, encoding=0x13, next_pc=pc+8))
            program.extend([Instruction("alu", pc=pc+8, encoding=0x13, next_pc=pc+12),
                            Instruction("jump", pc=pc+12, encoding=0xff5ff06f, next_pc=pc)])
        for arch in SEPARATE_ARCHITECTURES:
            cfg = profile()
            cfg["frontend"]["btq"]["capacity"] = 1
            sim = machine(program, cfg, arch)
            sim.run()
            with self.subTest(arch=arch):
                self.assertGreater(sim.stats.counts["btq_dropped"], 0)
                self.assertEqual(sim.frontend.confirmed, expected)
                self.assertEqual(sim.frontend.confirmed_ptr, 277)
                self.assertGreater(sim.stats.counts["tage_training_aging_writes"], 0)
                self.assertFalse(any(n for k, n in sim.stats.counts.items()
                                     if k.startswith("bp_ring_overwritten")))
                for event in ("train", "recovery", "restored", "confirmed"):
                    self.assertFalse(sim.stats.counts[f"bp_ring_mismatch:{event}"])

    def test_s1_and_x1_widths_and_ring_capacity(self):
        for variant, fetch, dispatch in (("f1_i1", 1, 1), ("f4_i4", 4, 4),
                                         ("f8_i4", 8, 4), ("f8_i8", 8, 8)):
            cfg = profile("d", variant)
            sim = machine([Instruction("alu", pc=0x1000)], cfg)
            report = sim.run()
            self.assertEqual((report["fetch_width"], report["dispatch_width"],
                              report["cdb_width"], report["commit_width"]), (fetch, dispatch, 4, 4))
            self.assertEqual(report["frontend"]["hardware_direction_sram_bits"], 14848*fetch)
        cfg = profile()
        a = hardware_estimate(cfg)["layouts"]["optimized"]
        cfg["frontend"]["l0_btb"]["offset_bits"] = 17
        cfg["frontend"]["l1_btb"]["offset_bits"] = 17
        cfg["frontend"]["hardware"]["history_capacity"] = 512
        b = hardware_estimate(cfg)["layouts"]["optimized"]
        mem = b["memories"]
        self.assertEqual(b["sram_bits"] - a["sram_bits"], 4*8*128*2)
        self.assertEqual(mem["history"]["array_bits"], 521)
        self.assertEqual(mem["l1_launch"]["word_bits"] - a["memories"]["l1_launch"]["word_bits"], 32)

    def test_x2_ras_overrides_available_extended_target(self):
        pc = 0x1000
        ret = Instruction("jump", pc=pc, encoding=0x00008067, next_pc=0xF000)
        for ras_enabled in (True, False):
            cfg = profile()
            cfg["frontend"]["ras"]["enabled"] = ras_enabled
            front = machine([ret], cfg).frontend
            if ras_enabled:
                front.ras.push(0xF000)
            l1 = front.predictors.l1
            l1.train(pc, "ret", True, 0xE000, Counter(), "l1", cfi="jalr")
            bundle = Bundle(1, pc, 1, front.slots(pc), 0)
            bundle.preds = [None] * len(bundle.slots)
            bundle.preds = front.l1_stage(bundle, 2)
            front.finalize(bundle, 3)
            front.record_prediction(bundle.fetched[0])
            counts = front.stats.counts
            self.assertEqual(counts["ebtb_available_incorrect"], 1)
            self.assertEqual(counts["bp_selected:ras"], int(ras_enabled))
            self.assertEqual(counts["ebtb_incorrect_predictions"], int(not ras_enabled))
            self.assertEqual(counts["ebtb_ras_fallbacks"], 0)

    def test_x5_tage_capacity_counts_columns(self):
        pc = 0x1000
        front = machine([Instruction("alu", pc=pc)]).frontend
        tage = front.predictors.tage
        for row in range(tage.tables[0]["entries"]):
            for col in range(tage.columns):
                tage.storage[0][row, col] = TageEntry(0, 4, 0)
                tage.valid[0] += 1
        front.finish()
        counts = front.stats.counts
        self.assertEqual(counts["tage_rows:t0"], 128)
        self.assertEqual(counts["tage_valid_entries:t0"], counts["tage_capacity:t0"])
        self.assertEqual(counts["tage_capacity:t0"], 1024)

    def test_x3_measurement_filters_by_retired_trace_index(self):
        pc = 0x1000
        cfg = profile()
        cfg["simulation"]["warmup_instructions"] = 1
        insns = [Instruction("jump", pc=pc+4*i, encoding=0x0040006f, next_pc=pc+4*i+4)
                 for i in range(5)]
        report = machine(insns, cfg).run()
        self.assertEqual(report["committed"], 4)
        self.assertEqual(report["counts"]["bp_direct_instructions"], 4)
        self.assertEqual(report["frontend"]["final_accuracy"], 1)
        self.assertIsNone(report["frontend"]["conditional_misprediction_rate"])

    def test_x4_plot_points_keep_distinct_values(self):
        rows = [dict(architecture="len5_ooo_commit@bp_a_physical_abs", metric="ipc",
                     benchmark="wikisort", point=p, parameters={"depth": p}, mean=value)
                for p, value in enumerate((0.4, 0.8))]
        with patch("system_level.frontend_plots.bars") as bars:
            plot_bp_optimization(rows, Path("/unused"))
        plots = [(call.args[0], call.args[3]["IPC"]) for call in bars.call_args_list
                 if call.args[0].name == "ipc.png"]
        self.assertEqual([value for _, value in plots], [[0.4], [0.8]])
        self.assertEqual(len({path for path, _ in plots}), 2)
