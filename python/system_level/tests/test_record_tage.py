"""Request-level TAGE selection, masked writes and delayed BTQ decisions."""
from collections import Counter
from hashlib import sha256
from itertools import combinations
import json
import unittest

from system_level.config import TWO_RECORD, configure, variant_config
from system_level.frontend import Bundle, PredictorSet, predictor_storage_bits
from system_level.predictor_hardware import hardware_estimate
from system_level.predictors import SlotTag, encode_slot, decode_slot
from system_level.tage_training import TaggedWrite
from system_level.tests.test_independent import design, machine, I
from system_level.tests.test_version_b import install, train, START, INTERIOR, VB

TWO = "fe_tage_two_record_raw_first"
EXIT = "fe_tage_exit"


def put(t, bank, pc, slot, ctr, u=0, new=True):
    row, tag = t.location(bank, pc, 0)
    record, _ = encode_slot(bank, slot)
    t._tagged_write(TaggedWrite(bank, row, record, SlotTag(tag, slot), ctr, u, 3),
                    Counter(), install=new)


def request(name, targets=(), bim=(1,), start=START, boundary=None):
    code = [I("branch", pc=START + 4*i, static_target=0x1040, next_pc=START + 4*i + 4, taken=False)
            if i in (1, 4, 6) else I("alu", pc=START + 4*i, next_pc=START + 4*i + 4)
            for i in range(8)]
    if boundary:
        code[3] = boundary
    fe = machine(code, "normal_ooo@" + name).frontend
    p = fe.predictors
    for slot in (1, 4, 6):
        p.tage_base.table.set(p.tage_base.index(START + 4*slot), 3 if slot in bim else 0)
    for bank, slot, ctr, u in targets:
        (put if p.tage.two else install)(p.tage, bank, start, slot, ctr, u)
    b = Bundle(1, start, 300, fe.slots(start), (start - START)//4, entered=300)
    b.lookup = fe.direction_lookup(b, 0)
    return fe, b


def meta(b, slot):
    return b.lookup[START + 4*slot][1]["tage"]


class RecordTables(unittest.TestCase):
    def test_canonical_ids_and_independent_keys(self):
        prefix = "basic_block_ooo_commit@fe_tage_"
        names = [prefix + mode for mode in ("two_record", "two_record_raw_first", "exit")]
        cfg = configure({"architectures": {"enabled": names},
                         "frontend": {"fetch_width": 8, "l1_pc_mode": "fetch_start",
                                      "tage": {"direction_policy": "raw"}}})
        self.assertEqual(cfg["architectures"]["enabled"], [name + "__l1_fetch_start" for name in names[1:]])
        for arch in names:
            f = variant_config(cfg, arch)["frontend"]
            self.assertEqual([f[key + "_pc_mode"] for key in ("l0", "l1", "tage")],
                             ["bundle", "fetch_start", "bundle"])
            self.assertEqual([b["entries"] for b in f["tage"]["tables"]], [128, 128, 256, 256, 128, 128])

    def test_encodings(self):
        for bank, m in enumerate((1, 2, 4, 3, 5, 6)):
            for slot in range(8):
                index, code = encode_slot(bank, slot)
                self.assertEqual(index, (slot & m).bit_count() % 2)
                self.assertIn(code, range(4))
                self.assertEqual(decode_slot(bank, index, code), slot)
        for a, b in combinations(range(8), 2):
            self.assertIn(sum(encode_slot(i, a)[0] != encode_slot(i, b)[0] for i in range(6)), (3, 4))

    def test_geometry_keys_and_sizes(self):
        for name, bits in [(VB, 21504), (EXIT, 21504), (TWO, 26624), (TWO, 20992)]:
            for suffix in ("", "__tage_fetch_start"):
                cfg = design(name + "__single_both" + suffix)
                if bits == 20992:
                    for bank in cfg["frontend"]["tage"]["tables"]:
                        bank["entries"] = 128
                    cfg = configure(cfg)
                f = cfg["frontend"]
                hw = hardware_estimate(cfg)
                self.assertEqual(hw["layouts"]["selected"]["groups"]["direction"]["sram_bits"], bits)
                self.assertEqual(predictor_storage_bits(f)["tage"], bits - 4096)
                self.assertEqual(hw["btq"]["request_slot_bits"], 3 if suffix else 0)
                p = PredictorSet(f, 42, "test")
                t = p.tage
                self.assertEqual(t.location(0, INTERIOR, 0), (5, 8) if suffix else (0, 1))
                self.assertEqual(p.tage_base.index(START+24), 1030)
                if t.two:
                    put(t, 2, INTERIOR, 6, 5)
                    _, snap = t.predict(START+24, 0, False, fetch_pc=INTERIOR)
                    self.assertEqual(snap["provider"], 2)
                    train(t, snap, True, Counter())
                    other = t.predict(START+24, 0, False, fetch_pc=START)[1]
                    self.assertEqual(other["provider"], None if suffix else 2)
                    self.assertEqual(t.predict(START+24, 0, False, fetch_pc=INTERIOR)[1]["saved"][2][1], 6)

    def test_two_records_and_stale_updates(self):
        t = PredictorSet(design(TWO)["frontend"], 42, "test").tage
        counts = Counter()
        def predict(slot, pc=START):
            return t.predict(pc + 4*slot, 0, False, fetch_pc=pc)[1]
        put(t, 0, START, 4, 5, 2)
        first = predict(4)
        sibling = predict(1)
        self.assertEqual(sibling["allocation"], 0)
        train(t, sibling, True, counts)
        group = t.storage[0][0, 0]
        self.assertEqual((group.useful, len(group.counters)), (2, 2))
        self.assertEqual(predict(6)["allocation"], 1)
        self.assertEqual(predict(1)["provider"], 0)
        train(t, first, True, counts)
        self.assertEqual(group.useful, 3)
        stale_sibling = predict(1)
        self.assertEqual(stale_sibling["provider"], 0)
        train(t, stale_sibling, False, counts)
        self.assertEqual(group.useful, 2)
        self.assertEqual(group.record(0, 0).counter, 6)
        put(t, 0, START, 4, 5, 0, new=False)
        held = t.read_rows(START, 0, 300)
        old = predict(4)
        train(t, predict(6), True, counts)
        train(t, old, True, counts)
        self.assertEqual(counts["tage_training_suppressed_provider_updates"], 1)
        self.assertEqual(t.predict(START+16, 0, False, rows=held)[1]["provider"], 0)
        self.assertEqual((group.record(0, 0).tag.slot, group.record(0, 0).counter), (6, 4))
        self.assertEqual(group.record(0, 1).tag.slot, 1)
        train(t, predict(6, START+4096), True, counts)
        train(t, stale_sibling, True, counts)
        self.assertEqual(t.valid[0], 1)
        self.assertEqual(counts["tage_training_suppressed_provider_updates"], 2)
        self.assertEqual(t.storage[0][0, 0].tag, 2)

    def test_record_aging_and_bounded_forwarding(self):
        t = PredictorSet(design(TWO)["frontend"], 42, "test").tage
        counts = Counter()
        put(t, 0, START, 4, 5, 3)
        put(t, 0, START, 1, 5, 3, new=False)
        t.age(300, counts)
        t.age(2176, counts)
        self.assertEqual(t.storage[0][0, 0].useful, 2)
        self.assertEqual(t.age_steps[0], 1)
        old = t.predict(START+16, 0, False, fetch_pc=START)[1]
        put(t, 0, START, 6, 5)
        put(t, 0, START+32, 2, 4)
        put(t, 0, START+64, 2, 4)
        train(t, old, True, counts)
        # Evicted writes are no longer visible to either forwarding comparator.
        self.assertEqual(counts["tage_training_incorrect_provider_writes"], 1)

    def test_two_policies(self):
        for name, (direction, policy) in TWO_RECORD.items():
            fe, b = request(name, [(0, 1, 0, 0), (2, 1, 4, 0), (5, 4, 6, 0), (3, 6, 7, 0)])
            winner = fe.rank_conditionals(b)
            self.assertEqual(winner, {"first": 1 if direction == "raw" else 4,
                                      "longest": 4, "confidence": 6}[policy])
            self.assertEqual(meta(b, 1)["prediction"], direction == "raw")
        fe, b = request(TWO, [(0, 1, 5, 0)])
        t = fe.predictors.tage
        put(t, 0, START, 4, 6, new=False)
        b.lookup = fe.direction_lookup(b, 0)
        self.assertEqual([meta(b, i)["provider"] for i in (1, 4, 6)], [0, 0, None])

    def test_baseline_event_digest(self):
        code = [I("branch", pc=START, static_target=START, next_pc=START, taken=True)] * 600
        for name in (VB + "_raw_first", "fe_tage_g1", "fe_tage_g8"):
            result = machine(code, "basic_block_ooo_commit@" + name + "__tage_fetch_start").run()
            self.assertEqual(result["cycles"], 617)
            digest = sha256(json.dumps(result["events"], sort_keys=True).encode()).hexdigest()
            self.assertEqual(digest, "900a68314bda2dd8fd6801ca6ebcd1907b2ef4eed001fcbd9218ff01c631984e")


class ExitPrediction(unittest.TestCase):
    def test_longest_and_boundaries(self):
        hits = [(2, 4, 7, 2), (4, 6, 1, 0)]
        fe, b = request(EXIT, hits)
        self.assertEqual((meta(b, 1)["winner"], meta(b, 1)["alternate_exit"]), (6, 4))
        fe.finalize(b, 302)
        self.assertEqual((b.terminal, b.exit, b.next_pc), (6, 6, 0x1040))
        self.assertEqual([x.taken for x in b.fetched if x.static.cfi], [False, False, True])
        for start in (START, INTERIOR):
            fe, b = request(EXIT+"__tage_fetch_start", [(5, 1, 7, 0)], (4, 6), start)
            self.assertEqual(meta(b, 6)["winner"], 6 if start == INTERIOR else 1)
        for stop in (I("jump", pc=START+12, static_target=0x1040), I("alu", pc=START+12, fetch_fault=True)):
            fe, b = request(EXIT, hits, (), boundary=stop)
            self.assertEqual(list(b.lookup), [START+4])
            fe.final_stage(b)
            self.assertEqual(b.terminal, 3)

    def test_confirmed_request(self):
        fe, b = request(EXIT+"__tage_fetch_start", [(4, 6, 6, 2)])
        fe.finalize(b, 302)
        t = fe.predictors.tage
        for i in (1, 4, 6):
            fe.btq.allocate(i, 0, i, b.fetched[i], 303)
            fe.btq.resolve(i, 304, i == 6, 0x1040, False)
            fe.btq.confirm(i, 305)
        fe.train(306)
        self.assertEqual(fe.stats.counts["tage_training_operations"], 0)
        fe.pc, fe.history = INTERIOR, 7
        fe.btq.advance(7, 307)
        for cycle in range(308, 312):
            fe.train(cycle)
        self.assertEqual(fe.stats.counts["tage_training_operations"], 1)
        entry = t.storage[4][0, 0]
        self.assertEqual((entry.counter, entry.useful), (7, 3))
        self.assertEqual([fe.predictors.tage_base.predict(START+i*4)[1][1] for i in (1, 4, 6)], [2, 0, 1])

    def test_retarget_invalidate_and_stale(self):
        counts = Counter()
        fe, b = request(EXIT, [(1, 6, 1, 3)])
        t = fe.predictors.tage
        old = meta(b, 1)
        state = t.prepare_training(old, counts)
        train(t, old, True, counts)
        e = t.storage[1][0, 0]
        self.assertEqual((e.tag.slot, e.counter, e.useful), (1, 1, 2))
        self.assertEqual(sum(t.valid), 1)
        train(t, old, False, counts, state)
        train(t, meta(b, 6), True, counts)
        self.assertEqual(e.counter, 1)
        self.assertEqual(counts["tage_training_suppressed_provider_updates"], 1)
        b.lookup = fe.direction_lookup(b, 0)
        train(t, meta(b, 1), False, counts)
        self.assertEqual(sum(t.valid), 0)
        train(t, meta(b, 1), True, counts)
        self.assertEqual(sum(t.valid), 0)

    def test_saturation_and_same_exit_alternate(self):
        fe, b = request(EXIT, [(0, 6, 3, 0), (3, 6, 7, 1)])
        t = fe.predictors.tage
        train(t, meta(b, 6), True, Counter())
        e = t.storage[3][meta(b, 6)["locations"][3][0]]
        self.assertEqual((e.counter, e.useful), (7, 1))
        fe, b = request(EXIT, [(0, 6, 5, 1)], ())
        t = fe.predictors.tage
        counts = Counter()
        for slot in (1, 4, 6):
            train(t, meta(b, slot), False, counts)
        self.assertEqual(counts["tage_training_operations"], 1)
        self.assertEqual((t.storage[0][0, 0].counter, t.storage[0][0, 0].useful), (4, 0))

    def test_partial_all_nt_and_allocation(self):
        counts = Counter()
        fe, b = request(EXIT, [(0, 4, 4, 3)], (6,))
        t = fe.predictors.tage
        train(t, meta(b, 1), False, counts)
        train(t, meta(b, 4), False, counts)
        self.assertEqual(counts["tage_training_operations"], 1)
        self.assertEqual((t.storage[0][0, 0].counter, t.storage[0][0, 0].useful), (3, 3))
        self.assertEqual(sum(t.valid), 1)
        fe, b = request(EXIT, (), ())
        t = fe.predictors.tage
        for i in (1, 4, 6):
            train(t, meta(b, i), False, counts)
        self.assertEqual(sum(t.valid), 0)
        self.assertEqual(counts["tage_training_operations"], 2)
        train(t, meta(b, 4), True, counts)
        self.assertEqual(sum(t.valid), 1)
        allocated = next(next(iter(table.values())) for table in t.storage if table)
        self.assertEqual((allocated.tag.slot, allocated.counter, allocated.useful), (4, 1, 0))

    def test_dropped_or_squashed_exit_is_not_reconstructed(self):
        for drop in (True, False):
            fe, b = request(EXIT, [(0, 6, 3, 0)])
            fe.finalize(b, 302)
            q = fe.btq
            q.capacity = 1 if drop else 2
            self.assertTrue(q.allocate(1, 0, 1, b.fetched[1], 303))
            self.assertEqual(q.allocate(6, 0, 6, b.fetched[6], 304), not drop)
            q.resolve(1, 305, False, 0x1040, False)
            q.resolve(6, 305, True, 0x1040, False)
            q.flush_younger(1)
            q.commit(1, 306)
            fe.train(307)
            self.assertEqual(fe.stats.counts["tage_training_operations"], 0)
            self.assertEqual(fe.predictors.tage.storage[0][0, 0].counter, 3)

    def test_wrong_exit_allocates_longer_and_revalidates(self):
        fe, b = request(EXIT, [(1, 6, 3, 2)])
        t = fe.predictors.tage
        counts = Counter()
        stale = meta(b, 1)
        bank = stale["allocation"]
        self.assertGreater(bank, 1)
        train(t, stale, True, counts)
        self.assertEqual((t.storage[1][0, 0].counter, t.storage[1][0, 0].useful), (2, 1))
        row = stale["locations"][bank][0][0]
        new = t.storage[bank][row, 0]
        self.assertEqual((new.tag.slot, new.counter, new.useful), (1, 1, 0))
        train(t, meta(b, 4), True, counts)
        self.assertEqual(counts["tage_training_suppressed_allocations"], 1)
        self.assertEqual(t.storage[bank][row, 0].tag.slot, 1)

    def test_incoming_history_survives_redirect(self):
        for name in (TWO, EXIT):
            for suffix in ("", "__tage_fetch_start"):
                fe, b = request(name + suffix, (), (), INTERIOR)
                t = fe.predictors.tage
                b.lookup = fe.direction_lookup(b, 37)
                m = meta(b, 6)
                bank = m["allocation"]
                row, tag = t.location(bank, INTERIOR, 37)
                fe.pc, fe.history = START, 0
                train(t, m, True, Counter())
                record = t._resident((bank, row, m["locations"][bank][0][1]))
                self.assertEqual(record.tag, SlotTag(tag, 6))

    def test_recovery_at_earlier_taken(self):
        code = [I("branch", pc=START+4, static_target=0x1040, taken=True, next_pc=0x1040),
                I("jump", pc=0x1040, static_target=START+24, taken=True, next_pc=START+24),
                I("branch", pc=START+24, static_target=0x1060, taken=False, next_pc=START+28)]
        sim = machine(code, "basic_block_ooo_commit@" + EXIT)
        sim.cycle = 300
        install(sim.frontend.predictors.tage, 0, START, 6, 1, 3)
        result = sim.run()
        self.assertEqual(result["committed"], 3)
        self.assertEqual(result["counts"]["exit_retargets"], 1)
        self.assertEqual(result["counts"]["bp_bim_harmful"], 1)
        self.assertEqual(sim.frontend.predictors.tage.storage[0][0, 0].tag.slot, 1)
