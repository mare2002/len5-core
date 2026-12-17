"""Single-row Exit TAGE. All outcomes below come from explicit reached slots."""
from collections import Counter
from itertools import product
from unittest import TestCase
from unittest.mock import Mock

from system_level.config import configure, variant_config, RECORD_DEPTHS
from system_level.frontend import Bundle, PredictorSet, predictor_storage_bits
from system_level.predictors import SlotTag
from system_level.predictor_hardware import hardware_estimate
from system_level.tage_training import TaggedWrite
from system_level.tests.test_independent import I, machine
from system_level.tests.test_version_b import START, INTERIOR, train

SELECT = ("longest", "confidence", "tier")
ADAPT = ("conservative", "balanced", "aggressive")


def config(ways=2, divide=1, mode="fetch_start"):
    profile = dict(name="packed", predictor=dict(type="tage_exit", ways=ways, pc_mode=mode),
                   sets=[n // divide for n in RECORD_DEPTHS])
    return configure(dict(architectures=dict(enabled=["normal_ooo"]), frontends=["branch_prediction"],
                          branch_prediction=dict(profiles=[profile])))


def table(ways=2, mode="fetch_start"):
    cfg = config(ways, mode=mode)
    f = variant_config(cfg, cfg["architectures"]["enabled"][0])["frontend"]
    return PredictorSet(f, 42, "test").tage


def put(t, bank, slot, c=1, u=0, way=0, pc=START):
    row, tag = t.location(bank, pc, 0)
    t._tagged_write(TaggedWrite(bank, row, way, SlotTag(tag, slot), c, u, 3), Counter(), install=True)
    t.age(1, Counter())


def predict(t, pc=START, slots=(1, 2, 4, 6), base=1, stats=None):
    return t.predict_exit(t.read_rows(pc, 0, 300), {i: (i == base, None) for i in slots},
                          Counter() if stats is None else stats)


def decide(t, m, slot, taken, counts):
    train(t, dict(m, slot=slot, prediction=m["winner"] == slot), taken, counts)
    t.age(2, counts)


def value(t, bank=5, way=0):
    entry = t.storage[bank][0][way]
    return (entry.tag.slot, entry.counter, entry.useful) if entry else None


class Packed(TestCase):
    def test_cost(self):
        for w, divide, bits in [(1, 1, 21504), (2, 2, 21504), (4, 4, 21504), (2, 1, 38912)]:
            cfg = config(w, divide)
            v = variant_config(cfg, cfg["architectures"]["enabled"][0])
            hw = hardware_estimate(v)
            selected = hw["layouts"]["selected"]
            self.assertEqual(selected["groups"]["direction"]["sram_bits"], bits)
            self.assertEqual(predictor_storage_bits(v["frontend"])["tage"], bits - 4096)
            mem = selected["memories"]["t2_records"]
            self.assertEqual((mem["instances"], mem["word_bits"]), (1, w*17))
            self.assertEqual(hw["btq"]["record_snapshot_bits"], 133 if w == divide else 139)

    def test_rank_and_alternate(self):
        for w, mode in product((1, 2, 4), ("bundle", "fetch_start")):
            t = table(w, mode)
            self.assertEqual(predict(t)["winner"], 1)
            self.assertIsNone(predict(t, base=None)["winner"])
            put(t, 5, 6)
            for policy in SELECT:
                t.spec["exit_tage_policy"] = policy
                self.assertEqual(predict(t)["winner"], 6)
            put(t, 4, 4, 6)
            put(t, 3, 2, 7)
            for policy, retarget in product(SELECT, ADAPT):
                t.spec.update(exit_tage_policy=policy, exit_tage_retarget_policy=retarget)
                m = predict(t)
                self.assertEqual((m["winner"], m["alternate_exit"]),
                                 {"longest": (6, 4), "tier": (4, 2), "confidence": (2, 4)}[policy])
                self.assertEqual(predict(t, slots=(1,))["winner"], 1)
            self.assertEqual(predict(t, INTERIOR, (6,))["winner"], 6 if mode == "bundle" else None)
            if mode == "fetch_start":
                put(t, 5, 6, pc=INTERIOR)
                self.assertEqual(predict(t, INTERIOR, (6,))["winner"], 6)

    def test_all_retargets(self):
        t = table()
        for c, u, policy in product(range(1, 8), range(4), ADAPT):
            with self.subTest(c=c, u=u, policy=policy):
                t.spec["exit_tage_retarget_policy"] = policy
                put(t, 5, 6, c, u)
                stats = Counter()
                decide(t, predict(t, base=4), 4, True, stats)
                change = c == 1 or (u == 0 and (policy == "aggressive" or (policy == "balanced" and c == 2)))
                self.assertEqual(value(t), (4 if change else 6, 1 if change else c-1, max(0, u-1)))
                self.assertEqual(stats["exit_retargets_exhaustion"], c == 1)
                self.assertEqual(stats["exit_retargets_early"], c > 1 and change)
                self.assertFalse(stats["tage_training_allocations"])

    def test_feedback_and_truncation(self):
        t = table()
        for policy, c in product(ADAPT, range(1, 8)):
            t.spec["exit_tage_retarget_policy"] = policy
            for bim in (1, 6):
                put(t, 5, 6, c)
                decide(t, predict(t, base=bim), 6, True, Counter())
                self.assertEqual(value(t), (6, min(7, c+1), int(bim != 6)))
            put(t, 5, 4, c, 2)
            decide(t, predict(t, base=6), 4, False, Counter())
            self.assertEqual(value(t), None if c == 1 else (4, c-1, 2))
        put(t, 5, 6, 3, 3)
        decide(t, predict(t, base=None), 6, False, Counter())
        self.assertEqual(value(t), (6, 2, 2))
        put(t, 5, 6, 3, 3)
        for expected in [(6, 2, 3), (6, 3, 3), (6, 2, 3), (6, 1, 3), (4, 1, 3)]:
            decide(t, predict(t), 6 if expected[1] == 3 else 4, True, Counter())
            self.assertEqual(value(t), expected)

    def test_row_mask_collision_and_ports(self):
        for ways in (1, 2, 4):
            t = table(ways)
            for i in range(ways):
                put(t, 5, i+1, 1, 3, i, START + i*512)
            for i in range(ways):
                self.assertEqual(predict(t, START+i*512, (1, 2, 3, 4))["winner"], i+1)
            t.storage = [Mock(wraps=bank) for bank in t.storage]
            held = t.read_rows(START, 0, 300)
            self.assertEqual([bank.get.call_count for bank in t.storage], [1]*6)
            t.storage = [bank._mock_wraps for bank in t.storage]
            m = predict(t, slots=(1, 2, 3, 4))
            stats = Counter()
            train(t, dict(m, prediction=True, slot=1), True, stats)
            self.assertEqual(held[5][2].counter, 1)
            self.assertEqual(value(t), (1, 2, 3))
            for i in range(1, ways):
                self.assertEqual(value(t, way=i), (i+1, 1, 3))
            with self.assertRaises(AssertionError):
                put(t, 5, 2)
            t.age(2176, stats)
            self.assertEqual(stats["tage_age_deferred"], 1)
            t.age(2177, stats)
            for i in range(ways):
                self.assertEqual(value(t, way=i)[2], 2)

    def test_delayed_duplicate_and_provider_after_bypass_eviction(self):
        t = table()
        m = predict(t, base=None)
        self.assertEqual(m["allocation"], 0)
        put(t, 0, 6, way=1)
        old = predict(t)
        put(t, 0, 2, way=1, pc=START+512)
        put(t, 0, 1, pc=START+4)
        put(t, 0, 1, pc=START+8)
        self.assertNotIn((0, 1), t.recent.banks[0])
        stats = Counter()
        decide(t, old, 6, True, stats)
        self.assertEqual(stats["tage_training_suppressed_provider_updates"], 1)
        put(t, 0, 6, way=1)
        put(t, 0, 1, pc=START+12)
        put(t, 0, 1, pc=START+16)
        decide(t, m, 4, True, stats)
        self.assertEqual(stats["tage_training_suppressed_allocations"], 1)
        self.assertEqual(value(t, 0, 1), (6, 1, 0))
        self.assertIsNone(value(t, 0, 0))
        self.assertNotEqual(predict(t, slots=(1,))["allocation"], 0)

    def test_forwarding_and_stale_retarget(self):
        t = table()
        t.spec["exit_tage_retarget_policy"] = "balanced"
        put(t, 5, 6, 2, 0)
        old = predict(t, base=6)
        decide(t, old, 6, True, Counter())
        decide(t, old, 4, True, Counter())
        self.assertEqual(value(t), (6, 2, 0))
        decide(t, old, 4, True, Counter())
        self.assertEqual(value(t), (4, 1, 0))
        decide(t, old, 6, True, Counter())
        self.assertEqual(value(t), (4, 1, 0))

    def test_protection_and_priority(self):
        t = table()
        for i in range(6):
            for way in range(2):
                put(t, i, 6, 1, 3, way, START + 1024*(way+1))
        m = predict(t, base=None)
        self.assertIsNone(m["allocation"])
        stats = Counter()
        decide(t, m, 4, True, stats)
        self.assertEqual(stats["exit_blocked_allocations"], 1)
        put(t, 0, 2, 1, 0, 1, START+512)
        decide(t, predict(t, base=None), 4, True, stats)
        self.assertEqual((value(t, 0, 0), value(t, 0, 1)), ((6, 1, 3), (4, 1, 0)))
        # A new tag takes a free way ahead of the lower-numbered live U=0 way.
        t = table()
        put(t, 0, 2, pc=START+512)
        decide(t, predict(t, base=None), 4, True, stats)
        self.assertEqual(value(t, 0, 1), (4, 1, 0))
        self.assertEqual(predict(t)["provider"], 0)

    def test_partial_tag_and_set_conflicts_are_distinct(self):
        t = table()
        stats = Counter()
        decide(t, predict(t, base=None), 4, True, stats)
        miss = t.read_rows(START+512, 0, 300)
        alias = t.read_rows(START+512*128, 0, 300)
        self.assertEqual((miss.conflicts, miss.aliases, alias.conflicts, alias.aliases), (1, 0, 0, 1))
        self.assertEqual(predict(t, START+512*128)["winner"], 4)

    def test_guard_for_evicted_confidence(self):
        t = table()
        put(t, 5, 6, 3)
        old = predict(t)
        stats = Counter()
        decide(t, predict(t), 6, True, stats)
        for pc in (START+4, START+8):
            put(t, 5, 2, pc=pc)
        decide(t, old, 4, True, stats)
        self.assertEqual(value(t), (6, 4, 1))
        self.assertEqual(stats["tage_training_suppressed_provider_updates"], 1)

    def test_suppressed_clear_and_same_tag_exclusion(self):
        t = table()
        put(t, 3, 6, 4)
        put(t, 4, 4, 1)
        for i in range(2):
            put(t, 5, 2, 1, 3, i, START+512*(i+1))
        t.spec["exit_tage_policy"] = "confidence"
        old = predict(t)
        self.assertIsNone(old["allocation"])
        self.assertEqual(old["alternate_exit"], 4)
        put(t, 5, 6, 2, 2, 0, START+512*3)
        stats = Counter()
        decide(t, old, 4, True, stats)
        self.assertEqual(stats["tage_suppressed_stale_clears"], 1)
        self.assertEqual(value(t), (6, 2, 2))
        self.assertEqual(value(t, 4), (4, 1, 0))

    def test_confirmed_request_and_boundaries(self):
        cfg = config()
        arch = cfg["architectures"]["enabled"][0]
        code = [I("branch", pc=START+4*i, static_target=0x1040, next_pc=START+4*i+4, taken=False)
                if i in (1, 4, 6) else I("alu", pc=START+4*i, next_pc=START+4*i+4) for i in range(8)]
        for boundary in (I("jump", pc=START+12, static_target=0x1040), I("alu", pc=START+12, fetch_fault=True), None):
            program = code.copy()
            if boundary:
                program[3] = boundary
            fe = machine(program, arch, config=cfg).frontend
            t = fe.predictors.tage
            put(t, 4, 6, 1, 0, way=1)
            b = Bundle(1, START, 300, fe.slots(START), 0, entered=300)
            b.lookup = fe.direction_lookup(b, 0)
            fe.finalize(b, 302)
            if boundary:
                self.assertEqual(list(b.lookup), [START+4])
                continue
            for i in (1, 4, 6):
                fe.btq.allocate(i, 0, i, b.fetched[i], 303)
                fe.btq.resolve(i, 304, False, 0x1040, False)
                fe.btq.confirm(i, 305)
            fe.btq.advance(7, 307)
            fe.pc, fe.history = INTERIOR, 37
            for cycle in range(308, 312):
                fe.train(cycle)
                t.age(cycle, fe.stats.counts)
            self.assertEqual(fe.stats.counts["tage_training_operations"], 1)
            self.assertEqual(fe.stats.counts["exit_invalidations"], 1)
            self.assertEqual(fe.stats.counts["tage_allocations"], 0)

    def test_earlier_taken_trains_original_way(self):
        cfg = config()
        code = [I("branch", pc=START+4, static_target=0x1040, taken=True, next_pc=0x1040),
                I("jump", pc=0x1040, static_target=START+24, taken=True, next_pc=START+24),
                I("branch", pc=START+24, static_target=0x1060, taken=False, next_pc=START+28)]
        sim = machine(code, cfg["architectures"]["enabled"][0], config=cfg)
        sim.cycle = 300
        t = sim.frontend.predictors.tage
        put(t, 0, 6, 1, 3, way=1, pc=START+4)
        result = sim.run()
        self.assertEqual(result["committed"], 3)
        self.assertEqual(result["counts"]["exit_retargets_exhaustion"], 1)
        self.assertEqual(t.storage[0][1][1].tag.slot, 1)
        self.assertEqual(result["counts"].get("tage_allocations", 0), 0)
