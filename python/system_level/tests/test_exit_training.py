"""Training never sees the part of the path cut off by an earlier redirect."""
from collections import Counter
from unittest import TestCase

from system_level.config import load_config
from system_level.exit_sequence_study import SPEC
from system_level.tests.test_exit_compact import model
from system_level.tests.test_exit_packed import decide, put, value
from system_level.tests.test_exit_signed import deliver, lookup, request
from system_level.tests.test_version_b import START
from system_level.training_study import designs, replay


def table(**rules):
    return model(sequence=dict(partial=True, credit=True), training=rules).tage


class ExitTraining(TestCase):
    def test_negative_coverage(self):
        for first in (1, 3, 5):
            t = table(expand="both")
            put(t, 5, 5, -3, 2)
            decide(t, lookup(t, (1, 3, 5, 6), ()), first, True, Counter())
            self.assertEqual(value(t), (5, -2, 2))
        for mode, expected in (("nt", (5, -4, 3)), ("taken", (6, 0, 3)), ("carry", (6, 1, 3)),
                               ("guarded", (5, -4, 3)), ("fresh", (6, 0, 0))):
            t = table(expand=mode)
            put(t, 5, 5, -3, 2)
            decide(t, lookup(t, (1, 3, 5, 6), (1,)), 6, True, Counter())
            self.assertEqual(value(t), expected)

    def test_extend_only_reached_slots_and_reject_stale(self):
        for last, result in ((6, 7), (7, 6)):
            t = table(expand="nt")
            put(t, 5, 5, -3, 2)
            old = lookup(t, (1, 3, 5, 6, 7), ())
            m = lookup(t, sorted({1, 3, 5, 6, last}), (6,))
            stats = Counter()
            decide(t, m, 6, False, stats)
            self.assertEqual(value(t), (result, -1, 2))
            decide(t, old, 3, True, stats)
            self.assertEqual(stats["tage_training_suppressed_provider_updates"], 1)
            self.assertEqual(value(t), (result, -1, 2))

    def test_positive_and_protected_exception(self):
        for mode, expected in (("unit", (5, 1, 2)), ("late", (5, 0, 2)), ("reserve", (5, 2, 1))):
            t = table(penalty=mode)
            put(t, 0, 5, 2, 2)
            stats = Counter()
            decide(t, lookup(t, (1, 3, 5), ()), 1, True, stats)
            self.assertEqual(value(t, 0), expected)
            self.assertEqual(stats["tage_allocations"], 1)
        t = table(penalty="early", utility="reset")
        put(t, 5, 3, 1, 3)
        decide(t, lookup(t, (1, 3, 6), (6,)), 3, False, Counter())
        self.assertEqual(value(t), (3, -1, 0))

    def test_guard_both_thresholds_and_silent(self):
        for c, u, base, expected in ((-2, 0, (), (6, 0, 0)), (-2, 0, (1,), (5, -3, 1)),
                                    (-3, 0, (), (5, -4, 0)), (-4, 3, (), (5, -4, 3))):
            t = table(expand="guarded", silent=True)
            put(t, 5, 5, c, u)
            stats = Counter()
            decide(t, lookup(t, (1, 3, 5, 6), base), 6, True, stats)
            self.assertEqual(value(t), expected)
            self.assertEqual(stats["tage_training_writes"], int(c != -4))

    def test_allocation_gate_and_incremental_credit(self):
        for mode in ("weak", "hard"):
            t, stats = table(allocate=mode), Counter()
            m = lookup(t, (1,), ())
            decide(t, dict(m, bim=(1, 2)), 1, True, stats)
            self.assertEqual(stats["tage_allocations"], int(mode == "weak"))
        t = table(incremental=True)
        put(t, 5, 6, 1)
        m = lookup(t, (1, 3, 6), ())
        decide(t, m, 1, False, Counter())
        self.assertEqual(value(t), (6, 2, 0))
        decide(t, m, 3, True, Counter())
        self.assertEqual(value(t), (6, 1, 0))

    def test_replay_matches_frontend_at_identical_service(self):
        # Use real frontend finalization, BTQ safety advancement and train() at the
        # same fixed history, no scrub and no outstanding writes as synthetic E.
        from system_level.frontend import PredictorSet
        from system_level.native_study import design as native_design
        _, specs = designs(["prefix", "short_guard"])
        for profile in ("dual", "dual_fast", "dual_live", "dual_tail"):
            specs[profile] = native_design(profile,0)[1]
        for design in specs.values():
            cfg = design["config"]
            log = []
            replay(cfg, "E", log=log)
            fe = request("prefix_nt", slots=(1,))
            fe.predictors = PredictorSet(cfg["frontend"], 42, "test")
            t = fe.btq.tage = fe.predictors.tage
            for i, row in enumerate(log, 1):
                fe.history = 0
                b = deliver(fe, START, i)
                m = b.fetched[1].meta["tage"]
                self.assertEqual((m["winner"], m["provider"], m["alternate_exit"]),
                                 (row["winner"], row["provider"], row["alt"]))
                taken = (i - 1) % 24 < 12
                cycle = 400 + i*5
                fe.btq.allocate(i, 0, i, b.fetched[1], cycle)
                fe.btq.resolve(i, cycle+1, taken, START+64, False)
                fe.btq.confirm(i, cycle+2)
                fe.btq.advance(i+1, cycle+3)
                fe.train(cycle+4)
                t.age(cycle+4, fe.stats.counts)
                self.assertFalse(fe.btq.entries)
                if m["provider"] is not None:
                    e = t._resident(t._snapshot(m).provider)
                    self.assertEqual([e.tag.slot, e.counter, e.useful] if e else None, row["after"])

    def test_recommended_profile_matches_study(self):
        cfg = load_config(SPEC.with_name("exit-training.yaml"))
        _, tested = designs(["asym"])
        self.assertEqual(cfg["architectures"]["enabled"], [tested["asym"]["arch"]])
        self.assertEqual(tested["asym"]["total"], 46224)

    def test_validation(self):
        for rules in (dict(expand="oracle"), dict(silent=1), dict(unknown=True)):
            with self.assertRaises(ValueError):
                table(**rules)
        with self.assertRaises(ValueError):
            model(sequence=dict(partial=True, deepen=True), training=dict(expand="nt"))
