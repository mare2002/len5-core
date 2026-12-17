"""Small, deterministic predictor and BTQ checks. No benchmark tooling."""
from collections import Counter
from dataclasses import replace
from itertools import product
from pathlib import Path
from unittest import TestCase

from system_level.config import EXIT_SWITCHES, RECORD_DEPTHS, configure, load_config, variant_config
from system_level.frontend import Bundle, PredictorSet, predictor_storage_bits
from system_level.predictor_hardware import hardware_estimate
from system_level.predictors import train_counter
from system_level.tage_training import TaggedWrite
from system_level.tests.test_exit_packed import put, value, decide
from system_level.tests.test_exit_signed import deliver, lookup, request
from system_level.tests.test_independent import I, machine
from system_level.tests.test_version_b import START, train


def config(kind="tage_exit", depths=RECORD_DEPTHS, rows=256, **options):
    pred = {"type": kind, "pc_mode": "fetch_start", **options}
    if kind == "tage_exit":
        pred.setdefault("nt_mode", "prefix_nt")
    profile = dict(name="trial", predictor=pred, sets=depths, bim=dict(entries=rows*8),
                   l0=dict(storage="single_exit"), l1=dict(storage="single_exit"))
    return configure(dict(architectures=dict(enabled=["basic_block_ooo_commit"]),
                          branch_prediction=dict(profiles=[profile])))


def resolved(cfg):
    return variant_config(cfg, cfg["architectures"]["enabled"][0])


def model(*args, **kwargs):
    return PredictorSet(resolved(config(*args, **kwargs))["frontend"], 42, "test")


HALF = [n//2 for n in RECORD_DEPTHS]
SMALL = [n//4 for n in RECORD_DEPTHS]


class Compact(TestCase):
    def test_costs(self):
        for depths, rows, share, expected in [
                (RECORD_DEPTHS, 256, 1, 21504), (RECORD_DEPTHS, 256, 4, 19968),
                (HALF, 256, 4, 11264), (HALF, 128, 4, 9984), ([64]*6, 128, 4, 7808),
                (SMALL, 64, 4, 4992), ([64,64,128,128,32,32], 128, 4, 8832)]:
            cfg = resolved(config(depths=depths, rows=rows, hysteresis=share, compact_snapshot=True))
            layout = hardware_estimate(cfg)["layouts"]["selected"]
            self.assertEqual(layout["groups"]["direction"]["sram_bits"], expected)
            bits = predictor_storage_bits(cfg["frontend"])
            self.assertEqual(bits["tage"] + bits["bim"], expected)
            self.assertEqual(layout["memories"]["t2_records"]["instances"], 1)
        for depths, rows, share, expected in [
                (HALF, 256, 1, 21504), (SMALL, 128, 4, 9984), ([n//2 for n in SMALL], 64, 4, 4992)]:
            h = hardware_estimate(resolved(config("tage_slot", depths, rows, hysteresis=share)))
            self.assertEqual(h["layouts"]["selected"]["groups"]["direction"]["sram_bits"], expected)

    def test_legacy_identity_and_cycles(self):
        path = Path(__file__).parents[1] / "config/tage-exit-embench-2alu-rob32-prf64.yaml"
        self.assertTrue(load_config(path)["architectures"]["enabled"][-2].endswith(".7d8d5aa3df5b"))
        a = config()
        b = config(**dict.fromkeys(EXIT_SWITCHES, False), hysteresis=1)
        self.assertEqual(a, b)
        code = [I("branch", pc=START, static_target=START, next_pc=START, taken=True)]*280
        code += [ins for _ in range(20) for ins in
                 (I("branch", pc=START, static_target=START, next_pc=START+4, taken=False),
                  I("branch", pc=START+4, static_target=START, next_pc=START, taken=True))]

        def run(cfg):
            sim = machine(code, cfg["architectures"]["enabled"][0], config=cfg)
            r = sim.run()
            self.assertGreater(r["counts"]["tage_allocations"], 0)
            return r["cycles"], r["events"], sim.frontend.predictors.tage.storage
        original = run(a)
        self.assertEqual(original, run(b))
        self.assertEqual(original, run(config(compact_snapshot=True)))
        self.assertNotEqual(config(chooser=True)["architectures"], config(merge=True)["architectures"])
        with self.assertRaisesRegex(ValueError, "prefix_nt"):
            config(nt_mode="slot_nt", merge=True)

    def test_hysteresis_alias_and_forward(self):
        p = model(hysteresis=4, rows=128)
        tab = p.tage_base.table
        self.assertEqual([tab.get(i) for i in range(33)], [2]*33)
        counts = Counter()
        def write(i, saved, taken):
            train_counter(tab, p.tage_base_bypass, i, saved, taken, counts, "bim")
        write(0, 2, True)
        self.assertEqual([tab.get(i) for i in [0, 8, 16, 24, 32, 1]], [3, 3, 3, 3, 2, 2])
        write(8, 2, False)  # forwarded 11 -> 10
        self.assertEqual(tab.get(8), 2)
        write(0, 3, False)
        self.assertEqual([tab.get(i) for i in [0, 8, 16]], [1, 3, 3])
        self.assertFalse(p.tage_base.ports.write(3) and p.tage_base.ports.write(3))

    def test_bias_owner(self):
        p = model(bias_filter=True)
        table = p.l1
        def write(pc, taken=True):
            table.train(pc, "branch", taken, pc+40, Counter(), "l1_btb", cfi="branch")
        self.assertIsNone(table.predict(START))
        write(START)
        self.assertTrue(table.predict(START).always_taken)
        write(START, False)
        write(START)
        self.assertFalse(table.predict(START).always_taken)
        write(START+4)
        self.assertIsNone(table.predict(START))
        self.assertTrue(table.predict(START+4).always_taken)

    def test_ranked_prefix_merge(self):
        for ways, mode in product((1, 2, 4), ("bundle", "fetch_start")):
            t = model(ways=ways, merge=True, pc_mode=mode).tage
            for bank, slot, c in [(5, 1, -1), (4, 3, -2), (3, 6, 0)]:
                put(t, bank, slot, c)
            m = lookup(t, (1,3,6), (1,3))
            self.assertEqual((m["provider"], m["winner"], m["alternate_exit"]), (5, 6, None))
            put(t, 3, 3, 3)  # vetoed, leave BIM free after 3
            self.assertIsNone(lookup(t, (1,3,6), (1,3))["winner"])
            self.assertEqual(lookup(t, (1,3,6), (1,3,6))["winner"], 6)
            put(t, 5, 1, 0)
            self.assertEqual(lookup(t, (1,3,6), ())["winner"], 1)

    def test_merge_boundary_and_history(self):
        for jump in (None, 5):
            fe = request("prefix_nt", slots=(1,3,6), jump=jump)
            fe.program[1] = replace(fe.program[1], taken=True, next_pc=START+64)
            fe.predictors = model(merge=True, compact_snapshot=True)
            t = fe.predictors.tage
            for bank, slot, c in [(5, 1, -1), (4, 3, -2), (3, 6, 0)]:
                put(t, bank, slot, c)
            bundle = deliver(fe, START)
            self.assertEqual(bundle.exit, jump or 6)
            self.assertEqual(bundle.bits, (2,0) if jump else (3,1))
            self.assertEqual(fe.corrected_bits(bundle.fetched[1], True), (1,1))
            if jump:
                self.assertNotIn(START+24, bundle.lookup)
            else:
                put(t, 5, 1, 2, pc=START+12)
                second = Bundle(2, START+12, 304, fe.slots(START+12), 3, entered=304)
                second.lookup = fe.direction_lookup(second, 0)
                self.assertNotIn(START+4, second.lookup)
                self.assertIsNone(second.lookup[START+12][1]["tage"]["provider"])

    def test_chooser_and_alternate(self):
        for initial, result, expected in [(0, True, -1), (0, False, 1), (-1, True, 1), (-1, False, -1)]:
            t = model(chooser=True, compact_snapshot=True, train_alternate=True).tage
            put(t, 5, 1, initial)
            put(t, 4, 1, 1 if initial == -1 else -2, 3)
            m = lookup(t, (1,), ())
            self.assertTrue(m["used_alt"])
            stats = Counter()
            decide(t, m, 1, result, stats)
            self.assertEqual(t.chooser, expected)
            self.assertEqual(stats["exit_switch_helpful" if expected == 1 else "exit_switch_harmful"], 1)
            self.assertEqual(stats["exit_alt_updates"], 1)
            self.assertEqual(value(t, 4)[2], 3)
            self.assertEqual(value(t, 4)[1], (1 if initial == -1 else -2) + (1 if expected == 1 else -1)
                             * (1 if initial == -1 else -1))
        for c, u in [(0,1), (-1,1), (1,0), (-2,0)]:
            put(t, 5, 1, c, u)
            t.chooser = 0
            self.assertFalse(lookup(t, (1,), ())["used_alt"])

    def test_unknown_and_stale_alternate(self):
        t = model(chooser=True, train_alternate=True).tage
        put(t, 5, 6, 0)
        put(t, 4, 1, 1)
        stats = Counter()
        m = lookup(t, (1,3,6), ())
        self.assertEqual(m["winner"], 1)
        decide(t, m, 1, False, stats)
        self.assertEqual((value(t), value(t, 4), t.chooser), ((6,0,0), (1,0,0), 0))
        m = lookup(t, (1,3,6), ())
        put(t, 4, 3, 2)
        decide(t, m, 1, True, stats)
        self.assertEqual(stats["exit_alt_suppressed"], 1)
        self.assertEqual(value(t, 4), (3,2,0))

    def test_btq_deciding_outcome(self):
        for actual in (1, 6, None):
            fe = request("prefix_nt", slots=(1,3,6))
            fe.predictors = model(compact_snapshot=True)
            t = fe.predictors.tage
            put(t, 5, 6, 1, 1)
            b = deliver(fe, START)
            self.assertEqual(b.exit, 6)
            for i in (1,3,6):
                fe.btq.allocate(i, 0, i, b.fetched[i], 303)
                fe.btq.resolve(i, 304, i == actual, START+64, False)
            if actual == 1:
                fe.btq.flush_younger(1)
            for i in [1] if actual == 1 else [1,3,6]:
                fe.btq.confirm(i, 305)
            fe.train(306)
            self.assertEqual(value(t), (6,1,1))
            fe.btq.advance(8, 307)
            for cycle in range(308, 313):
                fe.train(cycle)
                t.age(cycle, fe.stats.counts)
            self.assertEqual(fe.stats.counts["tage_training_operations"], 1)
            self.assertEqual(value(t), {1:(6,0,0), 6:(6,2,2), None:(6,0,1)}[actual])

    def test_extend_and_promote(self):
        counts = Counter()
        for enabled in (False, True):
            t = model(extend_prefix=enabled).tage
            put(t, 5, 1, -2)
            m = lookup(t, (1,3,6), (1,3))
            self.assertEqual(m["winner"], 3)
            decide(t, m, 3, False, counts)
            self.assertEqual(value(t), (3,-1,1) if enabled else (1,-3,1))
            if enabled:
                # Recovery starts at 4, a different context. It cannot complete the original.
                decide(t, lookup(t, (6,), (), START+16), 6, True, counts)
                self.assertEqual(value(t), (3,-1,1))
                decide(t, lookup(t, (1,3,6), (1,3)), 6, True, counts)
                self.assertEqual(value(t), (6,0,2))
        self.assertEqual((counts["exit_prefix_extensions"], counts["exit_prefix_promotions"]), (1,1))

    def test_guard_and_compact_allocation(self):
        for precise in (False, True):
            t = model(ways=2, precise_guard=precise, compact_snapshot=True).tage
            put(t, 5, 1, 0)
            m = lookup(t)
            put(t, 5, 3, 0, way=1, pc=START+512)
            stats = Counter()
            decide(t, m, 1, True, stats)
            self.assertEqual(value(t)[1], int(precise))
            self.assertEqual(stats["exit_suppressed:sibling_install"], int(not precise))
            first = lookup(t)
            decide(t, first, 1, True, stats)
            for i in (1,2):
                put(t, 5, 3, 0, pc=START+4*i)
            old = value(t)
            decide(t, first, 1, False, stats)
            self.assertEqual(value(t), old)
            self.assertEqual(stats["exit_suppressed:bypass"], 1)
            cold = lookup(t, (3,), (), START+8*4)
            self.assertTrue(all(e is None for e in cold["saved"]))
            put(t, 0, 3, 0, way=1, pc=START+8*4)
            decide(t, cold, 3, True, stats)
            self.assertIsNone(t.storage[0][8][0])

    def test_slot_tagged(self):
        t = model("tage_slot", HALF).tage
        stats = Counter()
        put(t, 5, 1, -2, 2)
        put(t, 5, 3, 0, 1, way=1)
        held = t.read_rows(START, 0, 300)
        def pred(slot, rows):
            return t.predict(START+slot*4, 0, False, rows=rows, bim_counter=0)
        self.assertFalse(pred(1, held)[0])
        self.assertTrue(pred(3, held)[0])
        self.assertIsNone(pred(6, held)[1]["provider"])
        train(t, pred(1, held)[1], False, stats)
        t.age(310, stats)
        self.assertEqual((value(t), value(t, 5, 1)), ((1,-3,2), (3,0,1)))
        put(t, 5, 6, 1, way=1, pc=START+256)
        train(t, pred(3, held)[1], True, stats)
        self.assertEqual(value(t, 5, 1), (6,1,0))
        self.assertEqual(stats["tage_training_suppressed_provider_updates"], 1)

    def test_clean_bypass_eviction_and_retarget(self):
        for precise in (False, True):
            t = model(precise_guard=precise).tage
            counts = Counter()
            put(t, 5, 1, 0)
            m = lookup(t)
            for i in (1,2):
                put(t, 5, 1, 3, pc=START+4*i)
            decide(t, m, 1, True, counts)
            self.assertEqual(value(t)[1], int(precise))
            m = lookup(t)
            put(t, 5, 1, -1)
            decide(t, m, 1, True, counts)
            self.assertEqual(value(t), (1,-1,0))
            self.assertEqual(counts["exit_suppressed_effect:sign"], 1)

    def test_saturating_chooser(self):
        counts = Counter()
        for direction in (-1, 1):
            t = model(chooser=True).tage
            for _ in range(10):
                put(t, 5, 1, 0)
                # BIM says fall through. Both possible outcomes are fully observed.
                decide(t, lookup(t, (1,), ()), 1, direction < 0, counts)
            self.assertEqual(t.chooser, 7 if direction > 0 else -8)

    def test_alternate_and_maintenance_conflict(self):
        t = model(train_alternate=True, policy="confidence", compact_snapshot=True).tage
        put(t, 0, 6, 3)
        put(t, 5, 3, 0, u=2)
        stats = Counter()
        m = lookup(t, (1,3,6), (1,))
        self.assertEqual(m["provider"], 0)
        t.next_age[5] = 2
        decide(t, m, 1, True, stats)
        self.assertIsNone(value(t))
        self.assertEqual(stats["tage_age_deferred"], 1)
        self.assertEqual(stats["exit_alt_updates"], 1)
        self.assertEqual(stats["tage_allocations"], 1)
        t.age(3, stats)
        self.assertEqual(stats["tage_training_aging_writes"], 1)

    def test_comparator_path_and_misses(self):
        fe = request("prefix_nt", slots=(1,3,6))
        fe.predictors = model("tage_slot", HALF)
        t = fe.predictors.tage
        put(t, 5, 1, -1)
        put(t, 5, 3, 0, way=1)
        put(t, 4, 6, 3)
        b = deliver(fe, START)
        self.assertEqual((b.exit, b.bits), (3,(2,1)))
        self.assertEqual(fe.stats.counts["record_bank_reads"], 6)
        m = b.lookup[START+12][1]["tage"]
        train(t, m, False, fe.stats.counts)
        self.assertEqual(value(t, 5, 1), (3,-1,0))

    def test_bias_fallback_only(self):
        fe = request("prefix_nt", slots=(1,))
        p = fe.predictors = model(bias_filter=True)
        p.tage_base.table.set(p.tage_base.index(START+4), 0)
        def get():
            b = Bundle(1, START, 300, fe.slots(START), 0, entered=300)
            b.hits["l1"] = [p.l1.predict(i.pc) for i in b.slots]
            return fe.direction_lookup(b, 0)[START+4][0]
        self.assertFalse(get())
        p.l1.train(START+4, "branch", True, START+64, Counter(), "l1_btb", cfi="branch")
        self.assertTrue(get())
        put(p.tage, 5, 1, -1)
        self.assertFalse(get())
