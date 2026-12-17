"""Persistent-table and unified-PRF experiments. No RTL or cross compiler required."""
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path
from random import Random
import unittest

from system_level.config import BLOCK_PRF, FRONTENDS, configure, load_config, variant_config
from system_level.frontend import PredictorSet
from system_level.instruction import Instruction as I
from system_level.predictor_hardware import hardware_estimate, table_payloads
from system_level.predictors import TAGE
from system_level.simulator import Simulator
from system_level.smt import SMT
from system_level.tage_training import TaggedWrite
from system_level.workload import Timing, sample_timing

CONFIG = load_config(Path(__file__).parents[1] / "config/independent.yaml")
MASK = (1 << 64) - 1


def design(name, width=8):
    config = variant_config(CONFIG, "len5_ooo_commit@" + name)
    config["frontend"]["fetch_width"] = width
    return configure(config)


def machine(program, arch=BLOCK_PRF, times=None, config=None):
    cfg = deepcopy(config or CONFIG)
    cfg["simulation"].update(record_events=True, max_cycles=20000)
    return Simulator(arch, cfg, program, times or sample_timing(program, cfg, 42))


def far_loop(repeat):
    # Both source bundles contend for one EBTB word but use distinct sets.
    a, b = 0x10004, 0x8000000000100804
    return [I("jump", pc=pc, next_pc=target, taken=True, encoding=0x10067)
            for _ in range(repeat) for pc, target in ((a, b), (b, a))]


class Tables(unittest.TestCase):
    def test_payloads_and_owners(self):
        for name, l0, l1, owner in (("per_slot", 960, 32768, 5), ("single_l0", 144, 32768, 5),
                                    ("single_l1", 960, 4864, 2), ("single_both", 144, 4864, 2),
                                    ("shared_offset", 960, 32256, 5), ("rtl", 960, 28672, 5)):
            c = design("fe_" + name)
            a, b = table_payloads(c["frontend"])
            self.assertEqual((a * 8, b * 256), (l0, l1))
            mem = hardware_estimate(c)["layouts"]["selected"]["memories"]
            self.assertEqual(mem["ebtb"]["owner_bits"], owner)
            self.assertEqual(mem["l1_data"]["instances"], 2)
            self.assertEqual(mem["l1_data"]["array_bits"] + mem.get("l1_exit", {}).get("array_bits", 0), l1)

    def test_single_exit_competition_and_interior(self):
        p = PredictorSet(design("fe_single_both")["frontend"], 0, "single")
        for table in (p.l0, p.l1):
            write = lambda slot, taken, kind="branch": table.train(4*slot, kind, taken, 100, Counter(), "btb")
            write(1, False)
            self.assertIsNone(table.predict(4))
            write(1, True)
            write(4, False)
            self.assertIsNotNone(table.predict(4))
            write(4, True)
            self.assertEqual(table.predict_bundle([20, 24, 28], Counter())[0], [None] * 3)
            self.assertIsNone(table.predict(4))
            write(4, False)
            self.assertFalse(table.predict(16).taken)
            write(4, True)
            self.assertTrue(table.predict(16).taken)
            write(6, True, "jalr")
            self.assertIsNone(table.predict(16))
            self.assertEqual(table.predict(24).cfi, "jalr")
            write(6, True, "jal")
            self.assertEqual(table.predict(24).cfi, "jal")
            table.train(24, "jal", True, 2, Counter(), "btb")
            self.assertIsNone(table.predict(24))

    def test_shared_offsets_boundaries_and_read_old(self):
        counts = Counter()
        for width in (1, 2, 4, 8):
            spec = design("fe_shared_offset", width)["frontend"]
            table = PredictorSet(spec, 3, "shared").l1
            pc = (width - 1) * 4
            for cycle, delta in enumerate((-4096, 4092, -4100, 4096, -4194304, 4194300, -4194308, 4194304)):
                target = (pc + delta) & MASK
                table.train(pc, "jalr", True, target, counts, "btb", cycle)
                self.assertEqual(table.predict(pc, cycle + 1).target, target)
                self.assertEqual(table.predict(pc).extended, abs(delta) > 4194304 or delta == 4194304)
                self.assertEqual(table.predict(pc).cfi, "jump")
            if width > 1:
                table.train(0, "jal", True, 8192, counts, "btb", 20)
                table.train(pc, "jalr", True, 10000, counts, "btb", 21)
                self.assertEqual(table.predict(0, 21).target, 8192)
                self.assertIsNone(table.predict_bundle([0], counts, 22)[0][0])
                self.assertEqual(table.predict(pc, 22).target, 10000)
        self.assertEqual(counts["extension_owner_misses"], 3)

    def test_ebtb_slot_reuse_and_split(self):
        for single in (False, True):
            f = design("fe_single_l1" if single else "fe_shared_offset")["frontend"]
            f["l1_btb"].update(ways=1, sets=2, extended_entries=1, split_target=True)
            table = PredictorSet(f, 1, "test").l1
            counters = Counter()
            target = MASK - 0x1000003
            table.train(4, "jalr", True, target, counters, "l1", 1)
            self.assertEqual(table.predict(4, 2).target, target)
            self.assertEqual(table.extended[0].payload, target >> 13)
            table.train(8, "jalr", True, target - 4, counters, "l1", 3)
            self.assertEqual(table.predict(4, 3).target, target)
            self.assertIsNone(table.predict(4, 4))
            self.assertEqual(table.predict(8, 4).target, target - 4)
            table.train(36, "jalr", True, target, counters, "l1", 5)
            self.assertIsNone(table.predict(8, 6))
            table.train(68, "jal", True, 80, counters, "l1", 7)
            self.assertIsNone(table.predict(8, 8))
            self.assertEqual(table.predict(68, 8).target, 80)
            f["l1_btb"]["extended_entries"] = 0
            table = PredictorSet(f, 1, "off").l1
            table.train(8, "jalr", True, target, counters, "l1")
            self.assertIsNone(table.predict(8))

    def test_equal_successor_rebinds_dynamic_trace(self):
        program = [I("jump", pc=0, static_target=16, next_pc=16, taken=True), I("alu", pc=16)]
        sim = machine(program, "normal_ooo", config=design("fe_per_slot", 4))
        result = sim.run()
        self.assertEqual(result["committed"], 2)
        self.assertEqual(result["frontend"]["predecode_redirect_pki"], 0)

    def test_l0_l1_only(self):
        loop = [I("branch", pc=4, static_target=4, next_pc=4, taken=True)] * 72
        for backend in ("normal_ooo", "basic_block_ooo_commit"):
            for suffix, layout in (("", "per_slot"), ("__single_both", "single")):
                sim = machine(loop, backend + "@fe_l0_l1" + suffix)
                result = sim.run()
                p = sim.frontend.predictors
                self.assertEqual(result["committed"], len(loop))
                self.assertEqual(set(p.tables()), {"l1_btb"})
                self.assertIsNone(p.direction)
                self.assertFalse(any(e["event"] == "fe_direction_launch" for e in result["events"]))
                for level, table in (("l0_btb", p.l0), ("l1_btb", p.l1)):
                    self.assertEqual(sim.config["frontend"][level]["layout"], layout)
                    self.assertTrue(table.predict(4).taken)
                self.assertGreater(result["frontend"]["l1_accuracy"], 0.8)

    def test_all_designs_and_far_training(self):
        for name in FRONTENDS:
            with self.subTest(frontend=name):
                sim = machine(far_loop(20), BLOCK_PRF + "@" + name)
                result = sim.run()
                self.assertGreater(result["counts"]["ebtb_writes"], 0)
                self.assertEqual(result["committed"], 40)

    def test_alternate_after_branch_and_before_entry(self):
        # Slot 1 predicts taken. Slot 4 is the first indirect in the active suffix.
        for target in (4096, 0x8000000000001000):
            for name in ("fe_per_slot", "fe_single_l0", "fe_shared_offset"):
                p = [I("branch", pc=4, taken=False, next_pc=8, static_target=64),
                     I("alu", pc=8), I("alu", pc=12),
                     I("jump", pc=16, next_pc=target, taken=True, encoding=0x10067),
                     I("alu", pc=target)]
                sim = machine(p, "len5_ooo_commit@" + name)
                level = sim.frontend.predictors.l1
                for pc, kind, dest in ((0, "jalr", 12), (4, "branch", 64), (16, "jalr", target)):
                    level.train(pc, kind, True, dest, Counter(), "l1")
                # Use the post-scrub direction port with a not-taken counter.
                sim.cycle = 300
                gshare = sim.frontend.predictors.gshare
                gshare.table.set(gshare.index(4, 0), 0)
                r = sim.run()
                first = next(e for e in r["events"] if e["event"] == "fe_deliver")
                self.assertEqual((first["mask"], first["successor"]), (30, target))
                self.assertEqual(r["counts"]["mispredictions"], 0)

    def test_partial_widths_and_btq_pressure(self):
        for width in (1, 2, 4, 8):
            cfg = design("fe_shared_offset", width)
            cfg["frontend"]["btq"]["capacity"] = 1
            cfg["simulation"]["dispatch_width"] = 2
            p = [I("branch", pc=4*i, next_pc=4*i+4, taken=False, static_target=4*i+16)
                 for i in range(36)]
            r = machine(p, config=cfg).run()
            self.assertEqual(r["committed"], len(p))
            self.assertGreater(r["counts"]["btq_dropped"], 0)
            m = r["predictor_hardware"]["layouts"]["selected"]["memories"]["l1_data"]
            self.assertEqual(m["equal_column_padding_bits"], (4 - width.bit_length()) * 256)

    def test_fetch_fault_cuts_prefix(self):
        p = [I("alu", pc=4), I("alu", pc=8, fetch_fault=True), I("alu", pc=12)]
        s = machine(p, BLOCK_PRF + "@fe_shared_offset")
        with self.assertRaisesRegex(RuntimeError, "precise exception at PC 0x8"):
            s.run()
        self.assertEqual(s.committed, 1)
        self.assertEqual(next(e["mask"] for e in s.stats.events if e["event"] == "fe_deliver"), 6)


class Groups(unittest.TestCase):
    def setUp(self):
        spec = design("fe_tage_g4")["frontend"]["tage"]
        spec["tables"] = spec["tables"][:1]
        self.tage = TAGE(spec, 4, Random(42), 8)
        self.stats = Counter()
        self.hist = defaultdict(Counter)

    def test_sizes(self):
        for suffix, useful, total in (("g1", 16384, 118784), ("g2", 8192, 77824),
                                      ("g4", 4096, 57344), ("g8", 2048, 47104),
                                      ("mixed", 5120, 62976)):
            estimate = hardware_estimate(design("fe_tage_" + suffix))["layouts"]["selected"]
            self.assertEqual(estimate["groups"]["direction"]["sram_bits"], total)
            self.assertEqual(sum(v["array_bits"] for k, v in estimate["memories"].items()
                                 if k.endswith("_useful")), useful)

    def test_invalid_groups(self):
        for value in (3, 0, 16, [2, 2], [1, 1, 1, 1, 1, 3]):
            c = design("fe_tage_g1")
            c["frontend"]["tage"]["tag_group_size"] = value
            with self.assertRaises(ValueError):
                configure(c)

    def predict(self, pc):
        return self.tage.predict(pc, 0, False)[1]

    def train(self, meta, taken):
        self.tage.train(meta, taken, self.stats, self.hist, self.tage.prepare_training(meta, self.stats))

    def install(self, pc, counter=6, useful=0):
        row, tag = self.tage.location(0, pc, 0)
        self.tage._tagged_write(TaggedWrite(0, row, pc // 4 % 8, tag, counter, useful, 3),
                                self.stats, install=True)

    def test_sibling_inherits_and_forwards_one_counter(self):
        self.install(0, useful=1)
        self.train(self.predict(4), True)
        group = self.tage.storage[0][0, 0]
        self.assertEqual((group.useful, group.counters), (1, {0: 6, 1: 4}))
        self.train(self.predict(4), True)  # strengthen the weak counter
        older, sibling = self.predict(0), self.predict(4)
        self.train(older, True)
        self.train(sibling, True)
        self.assertEqual((group.useful, group.counters), (3, {0: 7, 1: 6}))
        self.train(self.predict(0), True)
        self.assertEqual(group.useful, 3)
        self.install(16, useful=2)
        self.tage.age(2176, self.stats)
        self.assertEqual(self.stats["tage_training_aging_writes"], 0)
        self.tage.age(2177, self.stats)
        self.assertEqual(self.stats["tage_training_aging_writes"], 1)
        self.assertEqual(group.useful, 2)
        self.assertEqual(self.tage.storage[0][0, 1].useful, 2)
        for _ in range(3):
            self.train(self.predict(0), False)
        self.assertEqual(group.useful, 0)
        self.assertEqual(self.tage.storage[0][0, 1].useful, 2)

    def test_replacement_blocking_and_delayed_allocation(self):
        self.install(0)
        old = self.predict(4100)
        self.train(self.predict(0), True)
        self.assertIsNone(self.predict(4100)["allocation"])
        self.train(old, True)
        self.assertEqual(self.stats["tage_training_suppressed_allocations"], 1)
        self.train(self.predict(0), False)
        self.train(self.predict(4100), True)
        self.assertEqual(self.stats["tage_siblings_lost"], 1)
        self.assertIsNone(self.predict(0)["provider"])
        self.assertEqual(self.predict(4100)["provider"], 0)

    def test_delayed_provider_inside_and_beyond_window(self):
        self.install(0)
        old = self.predict(0)
        delayed = self.tage.prepare_training(old, self.stats)
        self.train(self.predict(4100), True)
        self.train(old, True)
        self.assertEqual(self.tage.storage[0][0, 0].counters, {1: 4})
        self.assertEqual(self.stats["tage_training_suppressed_provider_updates"], 1)
        self.install(32)
        self.install(64)
        self.tage.train(old, True, self.stats, self.hist, delayed)
        self.assertEqual(self.stats["tage_stale_group_writes"], 1)

    def test_late_failed_allocation_does_not_clear_replacement(self):
        spec = design("fe_tage_g4")["frontend"]["tage"]
        spec["tables"] = spec["tables"][:2]
        self.tage = TAGE(spec, 4, Random(42), 8)
        self.install(0)
        # Bank 1 holds a useful conflicting tag in a sibling.
        write = self.tage._tagged_write
        write(TaggedWrite(1, 0, 1, 1, 5, 3, 3), self.stats, install=True)
        saved = self.predict(0)
        self.assertIsNone(saved["allocation"])
        self.train(saved, False)
        self.assertEqual(self.tage.storage[1][0, 0].useful, 0)
        write(TaggedWrite(1, 0, 2, 2, 6, 2, 3), self.stats, install=True)
        self.train(saved, False)
        self.assertEqual(self.stats["tage_suppressed_stale_clears"], 1)
        self.assertEqual(self.tage.storage[1][0, 0].useful, 2)

    def test_group_one_matches_ungrouped(self):
        cfg = design("fe_tage_g1")
        # Pin the old timing policy and exercise tagged hits, allocation and aging.
        cfg["frontend"]["tage"].update(weak_tagged_alt=True, defer_aging=False)
        rng = Random(42)
        pc, p = 0, []
        for _ in range(512):
            taken = rng.random() < .52
            target = (pc + 64) % 256
            p.append(I("branch", pc=pc, taken=taken, next_pc=target if taken else pc+4, static_target=target))
            if not taken:
                p.extend(I("alu", pc=pc+i, next_pc=pc+i+4) for i in range(4, 32, 4))
            pc = target if taken else pc+32
        a = machine(p, "len5_ooo_commit", config=cfg)
        cfg["frontend"]["compact_transport"] = False
        cfg["frontend"]["tage"].pop("tag_group_size")
        b = machine(p, "len5_ooo_commit", config=cfg)
        left, right = a.run(), b.run()
        self.assertEqual(left["cycles"], right["cycles"])
        self.assertEqual(left["events"], right["events"])
        self.assertEqual(a.frontend.predictors.tage.storage, b.frontend.predictors.tage.storage)
        self.assertGreater(left["counts"]["tage_allocations"], 0)
        self.assertEqual({k: v for k, v in left["counts"].items() if k.startswith("tage_training_")},
                         {k: v for k, v in right["counts"].items() if k.startswith("tage_training_")})


class UnifiedPRF(unittest.TestCase):
    def test_reverse_completion_reuse_and_reader(self):
        for reg in (("x", 5), ("f", 0)):
            p = [I("div", destination=reg), I("alu", (reg,), ("x", 2)),
                 I("alu", destination=reg), I("alu", destination=("x", 0))]
            sim = machine(p, times=[Timing(n, "", 0, False, 0) for n in (12, 1, 1, 1)])
            sim.step()
            first, reader, last, zero = sim.rob.entries.values()
            self.assertEqual(first.physical, last.physical)
            self.assertFalse(first.write_enabled)
            self.assertIsNone(zero.physical)
            sim.run()
            self.assertLess(last.completed, first.completed)
            self.assertEqual(reader.operands[reg], first.uid)
            self.assertEqual(sim.blocks.read(reg), last.uid)
            self.assertFalse(sim.blocks.prf.pending)
            sim.blocks.prf.check()

    def test_squash_reuse_and_late_result(self):
        for reg in (("x", 5), ("f", 0)):
            p = [I("branch"), I("div", destination=reg), I("alu", (reg,))]
            cfg = deepcopy(CONFIG)
            cfg["simulation"]["rob_size"] = 2
            cfg["basic_block"]["registers"]["unified_physical"] = 64
            sim = machine(p, times=[Timing(n, "", 0, i == 0, 1) for i, n in enumerate((1, 8, 1))], config=cfg)
            sim.step()
            stale = sim.rob.entries[2]
            while stale.valid or not any(e.physical == stale.physical for e in sim.rob.entries.values()):
                sim.step()
                self.assertLess(sim.cycle, 100)
            self.assertIsNot(sim.rob.slots.get(stale.slot), stale)
            sim.cdb[stale.uid] = (sim.cycle, stale)
            sim.run()
            self.assertEqual(sim.stats.counts["stale_cdb_responses"], 1)
            self.assertFalse(stale.valid)
            self.assertNotEqual(sim.blocks.read(reg), stale.uid)
            self.assertEqual(sim.blocks.prf.architectural[reg], stale.physical)
            sim.blocks.prf.check()
            with self.assertRaises(AssertionError):
                sim.blocks.prf.release(("p", 500))

    def test_incremental_reclamation_and_store_limit(self):
        cfg = deepcopy(CONFIG)
        cfg["basic_block"].update(max_instructions=1, max_active_blocks=4)
        p = [I("branch"), I("store", address=8), I("store", address=16), I("div")]
        sim = machine(p, config=cfg, times=[Timing(1, "", 4, i == 0, 1) for i in range(4)])
        result = sim.run()
        flushes = [e["cycle"] for e in result["events"] if e["event"] == "flush"]
        self.assertEqual(len(set(flushes)), 3)
        self.assertEqual(len(flushes), 3)
        self.assertEqual(result["counts"]["stores_authorized"], 2)
        self.assertEqual(result["counts"]["stores_serviced"], 2)
        self.assertEqual(result["committed"], 4)

    def test_release_writeback_and_serialization(self):
        p = [I("div"), I("alu", destination=("x", 5), encoding=0x001022f3), I("alu")]
        sim = machine(p, times=[Timing(n, "", 0, False, 0) for n in (12, 1, 1)])
        events = sim.run()["events"]
        def cycle(name, **keys):
            return next(e["cycle"] for e in events if e["event"] == name and keys.items() <= e.items())
        self.assertEqual(cycle("prf_capture", uid=2), cycle("rob_release", uid=2))
        self.assertEqual(cycle("prf_write", uid=2), cycle("rob_release", uid=2) + 1)
        self.assertGreaterEqual(cycle("block_dispatch", index=2), cycle("block_publish", block=0))

    def test_older_checkpoint_replay_after_merge(self):
        p = [I("div", pc=4), I("alu", pc=8), I("alu", pc=12)]
        cfg = deepcopy(CONFIG)
        cfg["basic_block"]["max_instructions"] = 1
        sim = machine(p, times=[Timing(n, "", 0, False, 0) for n in (15, 1, 1)], config=cfg)
        sim.step()
        sim.rob.head.faulted = True
        with self.assertRaisesRegex(RuntimeError, "precise exception at PC 0x4"):
            sim.run()
        self.assertGreater(sim.stats.counts["merges"], 0)
        self.assertEqual(sim.stats.counts["exception_replays"], 1)
        self.assertEqual(sim.committed, 0)

    def test_smt_private_prfs(self):
        p = far_loop(10)
        cfg = design("fe_combined")
        timings = sample_timing(p, cfg, 42)
        smt = SMT(BLOCK_PRF, cfg, p, (timings, timings), reference_thread=0)
        self.assertIsNot(smt.threads[0].blocks.prf, smt.threads[1].blocks.prf)
        result = smt.run()
        self.assertGreaterEqual(result["committed"], len(p))
