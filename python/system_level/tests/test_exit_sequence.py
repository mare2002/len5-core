"""Compressed exit evidence ends at the first disagreeing conditional."""
from collections import Counter
from unittest import TestCase

from system_level.config import load_config, variant_config
from system_level.exit_sequence_study import SPEC
from system_level.frontend import forward_branch
from system_level.image import static
from system_level.predictor_hardware import hardware_estimate
from system_level.tests.test_exit_compact import SMALL, config, model, resolved
from system_level.tests.test_exit_packed import put, value, decide
from system_level.tests.test_exit_signed import lookup, deliver, request
from system_level.tests.test_independent import I, machine
from system_level.tests.test_version_b import START


def table(ways=1, **seq):
    return model(ways=ways, sequence=seq, merge=True).tage


class SequenceTests(TestCase):
    def test_all_outcomes_and_strengths(self):
        t = table(partial=True)
        for slot in range(8):
            for c in range(-4, 4):
                put(t, 5, slot, c)
                m = lookup(t, range(8), range(8))
                expected = slot if c >= 0 else slot + 1 if slot < 7 else None
                self.assertEqual((m["provider"], m["winner"]), (5, expected))
                self.assertEqual(t._exit_confidence(c), c + 1 if c >= 0 else -c)

    def test_complete_and_censored_misses(self):
        for partial in (False, True):
            t, stats = table(partial=partial), Counter()
            m = lookup(t, (1, 3, 6), (3, 6))
            decide(t, m, 1, False, stats)
            self.assertEqual(stats["tage_training_operations"], 0)
            decide(t, m, 3, False, stats)
            self.assertEqual(stats["tage_allocations"], int(partial))
            if partial:
                self.assertEqual(value(t, m["allocation"]), (3, -1, 0))
                self.assertEqual(lookup(t, (1, 3, 6), (3, 6))["winner"], 6)
            t = table(partial=partial)
            m = lookup(t, (1, 3), (3,))
            decide(t, m, 3, False, stats)
            self.assertEqual(value(t, m["allocation"]), (7, -1, 0))
            repeated = lookup(t, (1, 3), (1, 3))
            self.assertIsNone(repeated["winner"])
            decide(t, repeated, 3, False, stats)
            self.assertEqual(value(t, m["allocation"]), (7, -2, 1))

    def test_whole_exit_dominates_and_earlier_take_corrects_once(self):
        t, stats = table(), Counter()
        for bank, slot in enumerate((1, 3, 5, 7)):
            put(t, bank, slot, 0)
        m = lookup(t, (1, 3, 5, 7))
        self.assertEqual((m["winner"], m["alternate_exit"]), (7, 5))
        decide(t, m, 1, True, stats)
        self.assertEqual(value(t, 3), (1, 0, 0))
        self.assertEqual((stats["tage_training_provider_updates"], stats["tage_allocations"]), (1, 0))

    def test_partial_provider_and_composed_alternate(self):
        t = table(partial=True)
        put(t, 5, 1, -1)
        put(t, 4, 3, -1)
        put(t, 3, 1, 3)
        put(t, 2, 6, 0)
        m = lookup(t, (1, 3, 6), (1, 3))
        self.assertEqual((m["provider"], m["winner"], m["alternate_exit"]), (5, 6, 6))
        self.assertEqual(lookup(t, (1, 3), (1, 3))["winner"], None)

    def test_deepen_in_one_request_and_protect_useful_prefix(self):
        for useful in (0, 1):
            t, stats = table(partial=True, deepen=True), Counter()
            put(t, 0, 1, -2, useful)
            m = lookup(t, (1, 3, 6), (3, 6))
            decide(t, m, 3, False, stats)
            if useful:
                self.assertEqual(value(t, 0), (1, -3, 1))
                self.assertEqual(stats["tage_allocations"], 1)
            else:
                self.assertEqual(value(t, 0), (3, -1, 0))
                self.assertEqual(stats["tage_allocations"], 0)
                # A later independent lookup, with its own complete evidence.
                m = lookup(t, (1, 3, 6), (6,))
                decide(t, m, 6, True, stats)
                self.assertEqual(value(t, 0), (6, 0, 0))
                self.assertEqual(stats["sequence_deepened"], 2)

    def test_disagreement_credit_does_not_reinforce_unseen_alternate(self):
        for credit in (True, False):
            t = table(partial=True, credit=credit)
            put(t, 5, 3, 2, 2)
            put(t, 4, 6, 0)
            decide(t, lookup(t, (1, 3, 6)), 3, False, Counter())
            self.assertEqual(value(t), (3, 1, 2 - int(credit)))
            self.assertEqual(value(t, 4), (6, 0, 0))

    def test_sibling_survives_and_retarget_invalidates_delayed_write(self):
        for ways in (1, 2, 4):
            t, stats = table(ways, partial=True, fold=True), Counter()
            put(t, 5, 6, 0)
            row, _ = t.location(5, START, 0)

            def resident(way=0):
                entry = t.storage[5][row][way]
                return entry.tag.slot, entry.counter, entry.useful
            old = lookup(t, (1, 6))
            if ways > 1:
                # At bank 5 a 128-word XOR with both chunks set preserves the folded row.
                put(t, 5, 1, 3, 2, way=1, pc=START + 4*129)
                self.assertFalse(old["guard"].stale & 32)
            decide(t, lookup(t, (1, 6)), 6, False, stats)
            self.assertEqual(resident(), (7, -1, 0))
            decide(t, old, 6, True, stats)
            self.assertEqual(resident(), (7, -1, 0))
            self.assertEqual(stats["tage_training_suppressed_provider_updates"], 1)
            if ways > 1:
                self.assertEqual(resident(1), (1, 3, 2))

    def test_agreement_and_boundary(self):
        # The first negative displacement is after a jump and must not participate.
        code = [I("alu", pc=START+4*i, next_pc=START+4*i+4) for i in range(8)]
        for slot in (1, 3, 6):
            pc = START + 4*slot
            code[slot] = I("branch", pc=pc, static_target=START if slot == 6 else START+48,
                           next_pc=pc+4, taken=False)
        code[5] = I("jump", pc=START+20, static_target=START+80, next_pc=START+80, taken=True)
        cfg = config(sequence=dict(agree=True, partial=True))
        fe = machine(code, cfg["architectures"]["enabled"][0], config=cfg).frontend
        self.assertEqual([forward_branch(static(code[i])) for i in (1, 6)], [True, False])
        b = deliver(fe, START)
        self.assertEqual((b.exit, len(b.lookup)), (5, 2))
        self.assertTrue(all(not taken for taken, _ in b.lookup.values()))
        fe = machine(code[2:], cfg["architectures"]["enabled"][0], config=cfg).frontend
        b = deliver(fe, START+8)
        self.assertEqual(list(b.lookup), [START+12])

    def test_forward_agreement_train_and_bypass(self):
        fe = request("prefix_nt", slots=(3,))
        fe.predictors = model(sequence=dict(agree=True), hysteresis=4)
        base = fe.predictors.tage_base
        index = base.index(START + 12)
        for seq, actual in enumerate((False, True, True), 1):
            fe.history = 0
            b = deliver(fe, START, seq)
            self.assertIsNone(b.exit)
            self.assertEqual(b.fetched[3].meta["tage"]["bim"], (index, 2))
            fe.btq.allocate(seq, 0, 3, b.fetched[3], 303)
            fe.btq.resolve(seq, 304, actual, START+64, False)
            fe.btq.confirm(seq, 305)
        fe.btq.advance(4, 306)
        for cycle, expected in enumerate((3, 2, 1), 307):
            fe.train(cycle)
            fe.predictors.tage.age(cycle, fe.stats.counts)
            self.assertEqual(base.table.get(index), expected)
        self.assertEqual(fe.stats.counts["bim_bypass_hits"], 2)

    def test_stale_retarget_survives_bypass_eviction(self):
        for ways in (1, 2, 4):
            t, counts = table(ways, partial=True), Counter()
            put(t, 5, 3, 0)
            old = lookup(t)
            decide(t, lookup(t), 3, False, counts)
            for slot in (1, 2, 3):
                put(t, 5, slot, pc=START+4*slot)
            self.assertNotIn((0, 0), t.recent.banks[5])
            decide(t, old, 3, True, counts)
            self.assertEqual(value(t), (3, -1, 0))
            self.assertEqual(counts["tage_training_suppressed_provider_updates"], 1)

    def test_tier_vote_and_chooser(self):
        for policy, winner in (("longest", 6), ("confidence", 2), ("tier", 4)):
            t = model(policy=policy, sequence=dict(partial=True)).tage
            for bank, slot, c in ((5, 6, 0), (4, 4, 2), (3, 2, 3)):
                put(t, bank, slot, c)
            self.assertEqual(lookup(t, (1, 2, 4, 6))["winner"], winner)
        t = model(sequence=dict(partial=True), merge=True, chooser=True).tage
        put(t, 5, 7, -1)
        put(t, 4, 3, 1)
        m = lookup(t, (1, 3), ())
        self.assertTrue(m["used_alt"])
        self.assertEqual(m["winner"], 3)
        decide(t, m, 3, False, Counter())
        self.assertEqual((t.chooser, value(t)), (-1, (7, -2, 1)))

    def test_useful_prefix_without_suffix_credit(self):
        # With one owner an erroneous lower proposal can persist.
        t = table(partial=True, deepen=True)
        put(t, 5, 1, -1, 2)
        put(t, 4, 3, 3)
        stats = Counter()
        for _ in range(3):
            m = lookup(t, (1, 3, 6))
            self.assertEqual(m["winner"], 3)
            decide(t, m, 3, False, stats)
        self.assertEqual((value(t)[1], value(t, 4)[1]), (-4, 3))
        self.assertEqual(stats["exit_no_candidate"], 3)

    def test_transition_uses_only_prediction_time_fold(self):
        t = table(transition=True, partial=True)
        bim = {3: (True, None), 7: (True, None)}
        t.allocation_mask = 2
        for history, bank in ((0, 1), ((1 << 64)-1, 1), (0b10, 1), ((1 << 19)-1, 4)):
            m = t.predict_exit(t.read_rows(START, history, 300), bim, Counter())
            self.assertEqual(m["allocation"], bank)
        saved_set, _ = m["locations"][4][0]
        # A new request with unrelated history cannot change the earlier victim.
        t.predict_exit(t.read_rows(START, 0, 301), bim, Counter())
        decide(t, m, 3, False, Counter())
        e = t.storage[4][saved_set][0]
        self.assertEqual((e.tag.slot, e.counter, e.useful), (3, -1, 0))
        self.assertFalse(t.storage[1])

    def test_study_yaml_uses_the_public_loader(self):
        cfg = load_config(SPEC)
        designs = {a.split(".")[1]: variant_config(cfg, a) for a in cfg["architectures"]["enabled"]}
        self.assertEqual(len(designs), 14)
        for name, total in (("full", 157954), ("prefix", 46354), ("vb", 43530), ("refine", 46573),
                            ("edge_tier", 46360), ("edge_tier_native", 63390)):
            layout = hardware_estimate(designs[name])["layouts"]["selected"]
            self.assertEqual(layout["total_bits"], total)

    def test_geometry_and_profile_validation(self):
        for ways in (1, 2, 4):
            cfg = resolved(config(ways=ways, sequence=dict(agree=True), depths=[d//ways for d in SMALL],
                                  hysteresis=4, rows=64))
            d = hardware_estimate(cfg)["layouts"]["selected"]["groups"]["direction"]
            self.assertEqual(d["sram_bits"], 4992)
        for seq in (dict(deepen=True), dict(extra=True), dict(agree=5)):
            with self.assertRaises(ValueError):
                config(sequence=seq)
