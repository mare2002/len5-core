"""Physical fetch identities, one tagged record per row and late exit selection."""
from collections import Counter, defaultdict
from copy import deepcopy
from random import Random
import unittest

from system_level.config import SINGLE_TABLE, configure
from system_level.frontend import Bundle, PredictorSet, predictor_storage_bits
from system_level.predictors import SlotTag, TAGE
from system_level.tage_training import TaggedWrite
from system_level.predictor_hardware import hardware_estimate
from system_level.tests.test_independent import CONFIG, I, design, machine


VB = "fe_tage_single_table"
START, INTERIOR, BRANCH = 0x1000, 0x1014, 0x1018


def table(mode="bundle", width=8):
    t = design(VB, width)["frontend"]["tage"]
    t["tables"] = t["tables"][:1]
    return TAGE(t, 4, Random(42), width, pc_mode=mode)


def install(t, bank, start, slot, counter, useful=0):
    row, tag = t.location(bank, start, 0)
    t._tagged_write(TaggedWrite(bank, row, 0, SlotTag(tag, slot), counter, useful, 3),
                    Counter(), install=True)


def train(t, meta, actual, counts, saved=None):
    t.train(meta, actual, counts, defaultdict(Counter), saved or t.prepare_training(meta, counts))


class RequestKeys(unittest.TestCase):
    def test_canonical_names_and_composition(self):
        cfg = deepcopy(CONFIG)
        base = "len5_ooo_commit@" + VB
        cfg["architectures"]["enabled"] = [base, base + "_weak_alt_first"]
        cfg["frontend"].update(l0_pc_mode="fetch_start", tage_pc_mode="fetch_start")
        self.assertEqual(configure(cfg)["architectures"]["enabled"],
                         [base + "_weak_alt_first__l0_tage_fetch_start"])
        cfg["frontend"]["tage"].update(direction_policy="weak_u0", exit_policy="confidence")
        cfg["architectures"]["enabled"] = [base + "_configured", base]
        self.assertEqual(configure(cfg)["architectures"]["enabled"],
                         [base + "_" + policy + "__l0_tage_fetch_start"
                          for policy in ("weak_u0_confidence", "weak_alt_first")])
        for name in SINGLE_TABLE:
            for suffix in ("", "__tage_fetch_start", "__l0_l1_fetch_start", "__all_fetch_start"):
                cfg = design(name + "__single_both" + suffix)
                f = cfg["frontend"]
                self.assertEqual(f["l1_btb"]["layout"], "single")
                self.assertEqual(f["l0_pc_mode"] == "fetch_start", "l0" in suffix or "all" in suffix)
                self.assertEqual(f["tage_pc_mode"] == "fetch_start", "tage" in suffix or "all" in suffix)
        for preset in ("fe_l0_l1_fetch_start", "fe_tage_fetch_start", "fe_all_fetch_start"):
            self.assertEqual(design(preset)["frontend"]["predictor"], "tage_len5")
        for key in ("l0_pc_mode", "l1_pc_mode", "tage_pc_mode"):
            with self.assertRaises(ValueError):
                configure({"frontend": {key: "branch"}})

    def test_single_exit_directory_and_mask(self):
        for suffix in ("", "__l0_fetch_start", "__l1_fetch_start", "__l0_l1_fetch_start"):
            p = PredictorSet(design("fe_single_both" + suffix)["frontend"], 1, "test")
            for level, btb in (("l0", p.l0), ("l1", p.l1)):
                separate = level in suffix
                self.assertEqual([btb.address(pc) for pc in (START, INTERIOR)],
                                 [0x400, 0x405] if separate else [0x80] * 2)
                for start, pc in ((START, START + 4), (INTERIOR, BRANCH)) * 2:
                    btb.train(pc, "jal", True, 0x1100, Counter(), level, fetch_pc=start)
                rows = {(index, line[0]): list(line[1]) for index, ways in btb.store.lines.items()
                        for line in ways if line}
                expected_rows = {btb.key(START): [1], btb.key(INTERIOR): [6]} if separate else {btb.key(START): [6]}
                self.assertEqual(rows, expected_rows)
                for start, expected in ((START, 1 if separate else 6), (INTERIOR, 6)):
                    hits, _ = btb.predict_bundle(range(start, 0x1020, 4), Counter())
                    self.assertEqual([start % 32 // 4 + i for i, hit in enumerate(hits) if hit], [expected])

    def test_inactive_prefix_high_alias_and_l1_set_concentration(self):
        for mode in ("", "__l1_fetch_start"):
            t = PredictorSet(design("fe_single_l1" + mode)["frontend"], 1, "test").l1
            t.train(START + 4, "branch", True, 0x1100, Counter(), "l1", fetch_pc=START)
            self.assertIsNone(t.predict(START + 4, fetch_pc=INTERIOR))
            self.assertEqual(len({t.key(i * 32)[0] for i in range(128)}), 16 if mode else 128)
            alias = START + (1 << (7 + 18 + (2 if mode else 5)))
            counts = Counter()
            hits, _ = t.predict_bundle([alias + 4], counts, fetch_pc=alias)
            self.assertEqual(hits[0].target, alias + 0x100)
            self.assertEqual(counts["l1_partial_aliases:aligned"], 1)

    def test_split_ebtb_read_old_and_collision(self):
        cfg = design("fe_tage_g1__l1_fetch_start")["frontend"]
        cfg["l1_btb"]["split_target"] = True
        l1 = PredictorSet(cfg, 1, "test").l1
        target = 0xfedcba9876543210
        for cycle, offset in ((1, 0), (2, 256)):
            l1.train(BRANCH + offset, "jalr", True, target + offset, Counter(), "l1",
                     cycle=cycle, fetch_pc=INTERIOR + offset)
        self.assertEqual(l1.predict(BRANCH, cycle=2, fetch_pc=INTERIOR).target, target)
        self.assertIsNone(l1.predict(BRANCH, cycle=3, fetch_pc=INTERIOR))
        self.assertEqual(l1.predict(BRANCH + 256, cycle=3, fetch_pc=INTERIOR + 256).target, target + 256)
        self.assertIsNone(l1.predict(BRANCH + 256, fetch_pc=START + 256))

    def test_same_branch_opposite_training_and_collision(self):
        counts = Counter()
        for mode in ("bundle", "fetch_start"):
            t = table(mode)
            a, b = (t.location(0, BRANCH, 0, start) for start in (START, INTERIOR))
            self.assertEqual(a == b, mode == "bundle")
            for start, outcome in ((START, True), (INTERIOR, False)):
                for _ in range(3):
                    _, meta = t.predict(BRANCH, 0, not outcome, fetch_pc=start)
                    train(t, meta, outcome, counts)
            self.assertEqual(len(t.storage[0]), 1 if mode == "bundle" else 2)
            self.assertTrue(all(e.tag.slot == 6 for e in t.storage[0].values()))
            if mode == "fetch_start":
                self.assertTrue(t.predict(BRANCH, 0, False, fetch_pc=START)[0])
                self.assertFalse(t.predict(BRANCH, 0, True, fetch_pc=INTERIOR)[0])
        # Another tag maps onto the same physical record. Useful occupants block it.
        install(t, 0, START, 6, 7, 1)
        for u in (1, 0):
            if not u:
                install(t, 0, START, 6, 7, u)
            _, meta = t.predict(BRANCH + 512, 0, False, fetch_pc=START + 512)
            self.assertEqual(meta["allocation"], None if u else 0)
            train(t, meta, True, counts)
        self.assertEqual(len(t.storage[0]), 2)
        self.assertEqual(t.storage[0][0, 0].tag, SlotTag(9, 6))

    def test_delayed_btq_original_request_and_flush(self):
        sim = machine([I("alu", pc=INTERIOR, next_pc=BRANCH),
                       I("branch", pc=BRANCH, next_pc=BRANCH + 4, taken=False, static_target=0x1100)],
                      "normal_ooo@" + VB + "__all_fetch_start")
        fe = sim.frontend
        bundle = Bundle(1, INTERIOR, 300, fe.slots(INTERIOR), 0, entered=300)
        bundle.lookup = fe.direction_lookup(bundle, 0)
        fe.finalize(bundle, 302)
        fetched = bundle.fetched[1]
        self.assertEqual(fetched.meta["tage"]["bim"][0], BRANCH // 4 % 2048)
        for uid in (10, 11):
            fe.btq.allocate(uid, 0, 1, fetched, 303)
            fe.btq.resolve(uid, 304, False, 0x1100, False)
        fe.btq.commit(10, 305)
        fe.btq.flush_younger(10)
        fe.pc, fe.history = START, 3
        fe.train(400)
        self.assertFalse(fe.btq.entries)
        p = fe.predictors
        for btb in (p.l0, p.l1):
            self.assertIsNone(btb.predict(BRANCH, fetch_pc=START))
            self.assertEqual(btb.predict(BRANCH, fetch_pc=INTERIOR).target, 0x1100)
        self.assertEqual(p.tage.storage[0][5, 0].tag, SlotTag(8, 6))
        self.assertEqual(fe.stats.counts["tage_training_operations"], 1)

    def test_scalar_modes_and_existing_tage_groups(self):
        for width in (1, 2, 4, 8):
            for name in (VB, "fe_tage_g1", "fe_tage_g" + str(width)):
                p, q = (PredictorSet(design(name + suffix, width)["frontend"], 1, "test")
                        for suffix in ("", "__all_fetch_start"))
                for btb, other in ((p.l0, q.l0), (p.l1, q.l1)):
                    self.assertEqual(btb.key(BRANCH) == other.key(BRANCH), width == 1)
                self.assertEqual(p.tage.location(0, BRANCH, 37) == q.tage.location(0, BRANCH, 37), width == 1)
                self.assertEqual(p.tage_base.index(BRANCH), q.tage_base.index(BRANCH))


class VersionB(unittest.TestCase):
    def test_sizes(self):
        for name in SINGLE_TABLE:
            c = design(name)
            hw = hardware_estimate(c)
            selected = hw["layouts"]["selected"]
            m = selected["memories"]
            self.assertEqual([m[f"t{i}_tags"]["word_bits"] + m[f"t{i}_useful"]["word_bits"]
                              for i in range(6)], [16, 16, 17, 17, 18, 18])
            self.assertEqual(sum(v["array_bits"] for k, v in m.items() if k.endswith("_useful")), 2048)
            self.assertEqual(predictor_storage_bits(c["frontend"])["tage"], 17408)
            self.assertEqual(selected["groups"]["direction"]["sram_bits"], 21504)
            self.assertEqual(hw["btq"]["local_direction_bits"], int(not name.endswith("_first")))
        self.assertEqual(hardware_estimate(design(VB + "__all_fetch_start"))["btq"]["request_slot_bits"], 3)
        self.assertEqual(hardware_estimate(design(VB, 1))["layouts"]["selected"]["memories"]
                         ["t0_tags"]["word_bits"], 11)

    def case(self, policy, u=0, start=START, boundary=None, empty=False):
        program = [I("branch", pc=START + 4*i, static_target=0x1040) if i in (1, 4, 6)
                   else I("alu", pc=START + 4*i) for i in range(8)]
        if boundary:
            program[3] = boundary
        sim = machine(program, "normal_ooo@" + VB + "_" + policy + "__tage_fetch_start")
        fe = sim.frontend
        p = fe.predictors
        for item in program:
            p.tage_base.table.set(p.tage_base.index(item.pc), 0)
        if not empty:
            for bank, slot, ctr in ((0, 1, 0), (2, 1, 4), (5, 4, 6), (3, 6, 7)):
                install(p.tage, bank, start, slot, ctr, u)
        bundle = Bundle(1, start, 300, fe.slots(start), None, entered=300)
        bundle.lookup = fe.direction_lookup(bundle, 0)
        return fe, bundle

    def exit(self, fe, bundle):
        preds = fe.final_stage(bundle)[0]
        lane, pc = fe.choose_exit(bundle, preds)
        if lane is not None:
            self.assertTrue(all(not p or not p.taken for p in preds[:lane]))
            self.assertEqual(pc, 0x1040)
            return bundle.slots[lane].pc % 32 // 4

    def test_nine_and_usefulness(self):
        for u in (0, 1):
            for name, (direction, policy) in SINGLE_TABLE.items():
                fe, bundle = self.case(name[len(VB)+1:], u)
                expected = 1 if direction == "raw" or (direction == "weak_u0" and u) else 4
                self.assertEqual(self.exit(fe, bundle), {"first": expected, "longest": 4, "confidence": 6}[policy])
                meta = bundle.lookup[START + 4][1]["tage"]
                self.assertEqual((meta["provider"], meta["alt"], meta["source"]), (2, 0, 2 if expected == 1 else 0))

    def test_bim_ties_weak_nt_and_boundaries(self):
        fe, b = self.case("weak_alt_confidence", empty=True)
        self.assertIsNone(self.exit(fe, b))
        p = fe.predictors
        for pc in (START + 4, BRANCH):
            p.tage_base.table.set(p.tage_base.index(pc), 3)
        b.lookup = fe.direction_lookup(b, 0)
        self.assertEqual(self.exit(fe, b), 1)
        install(p.tage, 0, START, 1, 4)
        install(p.tage, 2, START, 1, 3)
        b.lookup = fe.direction_lookup(b, 0)
        self.assertTrue(b.lookup[START+4][0])
        self.assertEqual(b.lookup[START+4][1]["tage"]["confidence"], 0)
        self.assertEqual(self.exit(fe, b), 6)
        self.assertEqual(self.exit(*self.case("raw_first", start=INTERIOR)), 6)
        for boundary in (I("jump", pc=0x100c, static_target=0x1040), I("alu", pc=0x100c, fetch_fault=True)):
            fe, b = self.case("weak_alt_longest", boundary=boundary)
            self.assertEqual(self.exit(fe, b), 3 if boundary.control else None)
            self.assertEqual(b.terminal, 3)

    def test_longest_uses_the_selected_source_and_bim_has_zero_history(self):
        fe, b = self.case("weak_alt_longest", empty=True)
        p = fe.predictors
        install(p.tage, 5, START, 1, 3)
        install(p.tage, 0, START, 1, 7)
        install(p.tage, 2, START, 4, 6)
        p.tage_base.table.set(p.tage_base.index(BRANCH), 3)
        b.lookup = fe.direction_lookup(b, 0)
        self.assertEqual(b.lookup[START + 4][1]["tage"]["source"], 0)
        self.assertEqual(self.exit(fe, b), 4)
        self.assertFalse(fe.stats.counts["bp_vb_beneficial"])  # No retired trace here.

    def test_stale_provider_and_held_rows(self):
        t, counts = table(), Counter()
        install(t, 0, START, 1, 5)
        rows = t.read_rows(START, 0, 300)
        _, old = t.predict(START + 4, 0, False, rows=rows)
        state = t.prepare_training(old, counts)
        _, other = t.predict(BRANCH, 0, False)
        self.assertIsNone(other["provider"])
        train(t, other, True, counts)
        self.assertEqual(t.storage[0][0, 0].tag.slot, 6)
        train(t, old, True, counts, state)
        self.assertEqual(counts["tage_training_suppressed_provider_updates"], 1)
        self.assertEqual(t.predict(START + 4, 0, False, rows=rows)[1]["provider"], 0)
        self.assertIsNone(t.predict(START + 4, 0, False)[1]["provider"])
        _, new = t.predict(BRANCH, 0, False)
        for _ in range(2):
            train(t, new, True, counts)
        self.assertEqual(t.storage[0][0, 0].counter, 6)
        self.assertEqual(len(t.storage[0]), 1)

    def test_age_one_record_and_cancel_held_prediction(self):
        fe, b = self.case("raw_first", u=3)
        t = fe.predictors.tage
        t.busy.clear()
        counters = fe.stats.counts
        t.age(2176, counters)
        self.assertEqual(counters["tage_training_column_writes"], 4)  # Four 128-row banks.
        self.assertEqual(t.storage[0][0, 0].useful, 2)
        self.assertEqual(b.lookup[START + 4][1]["tage"]["saved"][0][2], 3)
        fe.kill(b, 301)
        self.assertFalse(b.alive)
        self.assertEqual((fe.history, len(fe.btq.entries)), (0, 0))

    def test_bounded_forwarding_does_not_turn_into_a_live_read(self):
        t, counts = table(), Counter()
        install(t, 0, START, 1, 5)
        _, old = t.predict(START + 4, 0, False)
        state = t.prepare_training(old, counts)
        for row in range(3):
            install(t, 0, START + 32 * row, 6, 6)
        train(t, old, True, counts, state)
        self.assertEqual(counts["tage_training_incorrect_provider_writes"], 1)

    def test_suppressed_earlier_branch_recovers_and_only_it_trains(self):
        code = [I("alu", pc=START, next_pc=START + 4),
                I("branch", pc=START + 4, taken=True, next_pc=0x1040, static_target=0x1040),
                I("branch", pc=0x1040, taken=True, next_pc=0x1010, static_target=0x1010),
                I("branch", pc=0x1010, taken=False, next_pc=0x1014, static_target=0x1060)]
        sim = machine(code, "normal_ooo@" + VB + "_raw_longest")
        sim.cycle = 300
        fe = sim.frontend
        install(fe.predictors.tage, 0, START, 1, 5)
        install(fe.predictors.tage, 5, START, 4, 7)
        result = sim.run()
        self.assertEqual(result["frontend"]["vb_harmful"], 1)
        self.assertEqual(fe.confirmed, 6)
        self.assertEqual(fe.predictors.tage.storage[0][0, 0].counter, 6)
        self.assertEqual(fe.predictors.tage.storage[5][0, 0].counter, 7)
        events = result["events"]
        self.assertEqual(next(e["mask"] for e in events if e["event"] == "fe_deliver"), 0x1f)
        self.assertGreater(result["counts"]["fe_bundles_killed"], 0)
        self.assertEqual(sorted(e["index"] for e in events if e["event"] == "commit"), list(range(4)))
