"""Positive-only requests. Every input is synthetic, with explicit reached outcomes."""
from collections import Counter
from unittest import TestCase

from system_level.config import configure, variant_config
from system_level.frontend import Bundle, Pred, PredictorSet, predictor_storage_bits
from system_level.positive_study import plan
from system_level.predictor_hardware import hardware_estimate
from system_level.tests.test_exit_packed import put, value, decide
from system_level.tests.test_exit_signed import lookup, deliver
from system_level.tests.test_independent import I, machine
from system_level.tests.test_version_b import START, INTERIOR


def settings(name, **options):
    raw = plan()
    profiles = raw["branch_prediction"]["profiles"]
    p = next(p for p in profiles if p["name"] == name)
    p["predictor"].update(options)
    raw["branch_prediction"]["profiles"] = [p]
    return configure(raw)


def predictor(name, **options):
    cfg = settings(name, **options)
    f = variant_config(cfg, cfg["architectures"]["enabled"][0])["frontend"]
    return PredictorSet(f, 42, "test").tage


def frontend(name, jump=None):
    cfg = settings(name)
    code = [I("branch", pc=START+4*i, static_target=0x1040, next_pc=START+4*i+4, taken=False)
            if i in (1, 3, 6) else I("alu", pc=START+4*i, next_pc=START+4*i+4) for i in range(8)]
    if jump is not None:
        code[jump] = I("jump", pc=START+4*jump, static_target=0x1040, next_pc=0x1040, taken=True)
    return machine(code, cfg["architectures"]["enabled"][0], config=cfg).frontend


def predict(t, history=0):
    return t.predict_exit(t.read_rows(START, history, 300), {i: (False, None) for i in (1, 3, 6)}, Counter())


class Positive(TestCase):
    def test_controls_and_cost(self):
        cfg = configure(plan())
        ids = cfg["architectures"]["enabled"]
        self.assertEqual(len(set(ids)), 7)
        for arch in ids:
            name = arch.split(".")[1]
            spec = variant_config(cfg, arch)
            f = spec["frontend"]
            p = PredictorSet(f, 42, "test")
            bits = predictor_storage_bits(f)
            hw = hardware_estimate(spec)["layouts"]["selected"]
            total = hw["groups"]["direction"]["sram_bits"]
            self.assertEqual(p.scrub_rows, 64)
            if name in ("prefix", "vb"):
                self.assertEqual(total, 4992)
                self.assertEqual(bits["bim"], 640)
                self.assertEqual(p.tage.exit, name == "prefix")
                if name == "prefix":
                    self.assertTrue(p.tage.spec["exit_tage_merge"])
                    self.assertEqual(hw["total_bits"], 46354)
                else:
                    self.assertEqual(p.tage.spec["direction_policy"], "raw")
                    self.assertFalse(p.tage.packed)
                continue
            self.assertIsNone(p.tage_base)
            self.assertNotIn("bim", p.tables())
            self.assertNotIn("bim", bits)
            self.assertEqual(total, 4864 if p.tage.positive["base"] else 4352)
            self.assertEqual(bits["tage"], total)
        for option in (dict(nt_mode="prefix_nt"), dict(bias_filter=True), dict(precise_guard=False),
                       dict(positive={"selection": "oracle"})):
            with self.assertRaises(ValueError):
                settings("exit", **option)

    def test_saved_fingerprints_and_disabled_state(self):
        raw = plan()
        vb = raw["branch_prediction"]["profiles"][1]
        vb.update(sets=[128, 128, 256, 256, 128, 128], bim={"entries": 2048})
        vb["predictor"].pop("hysteresis")
        raw["branch_prediction"]["profiles"] = raw["branch_prediction"]["profiles"][:2]
        initial = configure(raw)
        ids = initial["architectures"]["enabled"]
        self.assertTrue(ids[0].endswith(".f1f8aeb98838"))
        self.assertTrue(ids[1].endswith(".d6e19eb9437a"))
        raw["branch_prediction"]["defaults"]["predictor"]["positive"] = None
        explicit = configure(raw)
        self.assertEqual(initial, explicit)
        code = [I("branch", pc=START, next_pc=START, taken=True, static_target=START)]*160
        for arch in ids:
            def run(cfg):
                sim = machine(code, arch, config=cfg)
                result = sim.run()
                return result["cycles"], result["events"], sim.frontend.predictors.tage.storage
            self.assertEqual(run(initial), run(explicit))

    def test_cold_and_earlier_taken(self):
        for name in ("exit", "slots", "hybrid", "base"):
            t, counts = predictor(name), Counter()
            cold = predict(t)
            self.assertIsNone(cold["winner"])
            for i in (1, 3, 6):
                decide(t, cold, i, i == 6, counts)
            self.assertEqual(counts["tage_training_operations"], 1)
            self.assertEqual(value(t, 0), (6, 1, 0))
            old = predict(t)
            self.assertEqual(old["winner"], 6)
            decide(t, old, 1, True, counts)
            self.assertEqual(counts["tage_training_provider_updates"], 1)
            self.assertEqual(predict(t)["winner"], 1)
            if t.slot_proposals:
                self.assertIsNone(value(t, 0))
                self.assertEqual(value(t, 1), (1, 1, 0))
            else:
                self.assertEqual(value(t, 0), (1, 1, 0))
            self.assertEqual(sum(t.valid), 1)

    def test_saturate_fallthrough_and_truncated_recovery(self):
        t, counts = predictor("exit"), Counter()
        for i in range(32):
            decide(t, predict(t), 3, i % 8 != 7, counts)
        self.assertEqual(value(t, 0), (3, 6, 3))
        for i in range(6):
            decide(t, predict(t), 3, False, counts)
        self.assertEqual(sum(t.valid), 0)
        decide(t, predict(t), 6, False, counts)
        self.assertEqual(sum(t.valid), 0)
        later = lookup(t, (7,), pc=START+28)
        decide(t, later, 7, True, counts)
        self.assertIsNone(lookup(t)["winner"])
        self.assertEqual(lookup(t, (7,), pc=START+28)["winner"], 7)
        self.assertEqual(counts["tage_allocations"], 2)

    def test_multiple_proposals(self):
        for name, expected in (("exit", 6), ("slots", 1), ("hybrid", 3)):
            t = predictor(name)
            put(t, 5, 6, 1)
            put(t, 4, 1, 1)
            put(t, 3, 3, 2)
            put(t, 2, 3, 7)
            put(t, 1, 1, 1)
            m = predict(t)
            self.assertEqual(m["winner"], expected)
            if name == "slots":
                self.assertEqual((m["provider"], m["alternate_exit"]), (4, 3))
        t = predictor("exit", positive={"selection": "earliest"})
        put(t, 2, 1)
        put(t, 4, 3)
        self.assertEqual(predict(t)["winner"], 1)

    def test_history_and_base(self):
        for name in ("exit", "slots"):
            t = predictor(name)
            for h, slot in [(0, 1), (1, 6)]*4:
                decide(t, predict(t, h), slot, True, Counter())
            self.assertEqual([predict(t, h)["winner"] for h in (0, 1)], [1, 6])
        t = predictor("base")
        decide(t, predict(t), 6, True, Counter())
        self.assertEqual(predict(t, 0xffff)["winner"], 6)
        folded = predictor("exit", positive={"fold": True})
        pc = START + 128
        self.assertNotEqual(folded.location(0, pc, 0)[0], predictor("exit").location(0, pc, 0)[0])

    def test_untrusted_and_fast_adaptation(self):
        t = predictor("slots", positive={"confirm": True})
        put(t, 0, 1)
        self.assertIsNone(predict(t)["winner"])
        decide(t, predict(t), 1, True, Counter())
        self.assertEqual((predict(t)["winner"], sum(t.valid)), (1, 1))
        for u in (0, 1):
            t = predictor("exit", retarget_policy="balanced")
            put(t, 0, 6, 2, u)
            decide(t, predict(t), 1, True, Counter())
            self.assertEqual(value(t, 0), (6 if u else 1, 1, u))

    def test_interleaved_confidence_and_redirect(self):
        t, c = predictor("exit"), Counter()
        put(t, 0, 6, 2)
        first, second = predict(t), predict(t)
        decide(t, first, 6, True, c)
        self.assertEqual(value(t, 0), (6, 3, 1))
        decide(t, second, 6, True, c)
        self.assertEqual(value(t, 0), (6, 4, 2))
        put(t, 0, 6, 1)
        first, second = predict(t), predict(t)
        decide(t, first, 1, True, c)
        decide(t, second, 6, True, c)
        self.assertEqual(value(t, 0), (1, 1, 0))
        self.assertEqual(c["tage_training_suppressed_provider_updates"], 1)

    def test_stale_and_sibling(self):
        t, counts = predictor("slots", ways=2), Counter()
        put(t, 0, 1, 1, 2)
        old = predict(t)
        put(t, 0, 3, 2, 1, way=1, pc=START+128)
        decide(t, old, 1, True, counts)
        self.assertEqual(value(t, 0), (1, 2, 3))
        self.assertEqual(value(t, 0, 1), (3, 2, 1))
        stale = predict(t)
        put(t, 0, 3, pc=START+256)
        for pc in (START+4, START+8):
            put(t, 0, 1, pc=pc)
        decide(t, stale, 1, True, counts)
        self.assertEqual(counts["tage_training_suppressed_provider_updates"], 1)
        self.assertEqual(value(t, 0), (3, 1, 0))
        self.assertEqual(counts["tage_training_incorrect_provider_writes"], 0)

    def test_collision_and_protected(self):
        t, c = predictor("slots"), Counter()
        for i in range(6):
            put(t, i, 1, 4, 3, pc=START+256)
        old = predict(t)
        self.assertIsNone(old["allocation"])
        decide(t, old, 3, True, c)
        self.assertEqual(c["exit_blocked_allocations"], 1)
        self.assertEqual(c["tage_allocations"], 0)
        self.assertTrue(all(value(t, i) == (1, 4, 3) for i in range(6)))

    def test_redirect_and_drop(self):
        for drop in (True, False):
            fe = frontend("exit")
            t = fe.predictors.tage
            put(t, 0, 6)
            b = deliver(fe, START)
            self.assertEqual(b.exit, 6)
            q = fe.btq
            q.capacity = 1 if drop else 2
            self.assertTrue(q.allocate(1, 0, 1, b.fetched[1], 303))
            self.assertEqual(q.allocate(6, 0, 6, b.fetched[6], 304), not drop)
            q.resolve(1, 305, not drop, 0x1040, False)
            q.resolve(6, 305, True, 0x1040, False)
            q.flush_younger(1)
            fe.train(306)
            self.assertEqual(value(t, 0), (6, 1, 0))
            q.commit(1, 307)
            fe.pc, fe.history = INTERIOR, 31
            fe.train(308)
            self.assertEqual(value(t, 0), (6 if drop else 1, 1, 0))
            self.assertEqual(fe.stats.counts["tage_training_operations"], int(not drop))

    def test_boundaries_and_early_rejection(self):
        fe = frontend("exit", jump=4)
        t = fe.predictors.tage
        put(t, 5, 6)
        self.assertEqual(deliver(fe, START).exit, 4)
        fe = frontend("slots")
        put(fe.predictors.tage, 0, 6, pc=INTERIOR)
        b = Bundle(1, INTERIOR, 300, fe.slots(INTERIOR), 5, entered=300)
        b.lookup = fe.direction_lookup(b, 0)
        fe.finalize(b, 302)
        self.assertEqual(b.exit, 1)
        self.assertEqual(b.lookup[START+24][1]["tage"]["slot"], 6)
        for cycle in (30, 300):
            b = Bundle(cycle, START, cycle, fe.slots(START), 0, entered=cycle)
            b.lookup = fe.direction_lookup(b, 0)
            b.preds = [None] * 8
            b.exit, b.next_pc = 1, 0x1040
            before = fe.stats.counts["fe_redirects:final"]
            b.preds[1] = Pred("branch", True, 0x1040, "l0")
            fe.finalize(b, cycle+2)
            self.assertIsNone(b.exit)
            self.assertEqual(b.next_pc, START+32)
            self.assertEqual(fe.stats.counts["fe_redirects:final"], before+1)
