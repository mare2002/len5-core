"""Directed single-exit directory tests. No cycle simulation or traces."""

from collections import Counter
from unittest import TestCase

from system_level.btb_study import design, replay, synthetic
from system_level.frontend import PredictorSet, target_storage_bits
from system_level.predictor_hardware import EXIT_BTB_SCORES, hardware_estimate


class SingleExitTraining(TestCase):
    def table(self, training, level="l0", replacement="fifo"):
        cfg = design(level, training, replacement)
        return getattr(PredictorSet(cfg["frontend"], 42, "test"), level)

    def setUp(self):
        self.counts = Counter()

    def train(self, t, pc=4, taken=True, target=64, cycle=None, kind="branch"):
        t.train(pc, kind, taken, target, self.counts, t.level, cycle, cfi=kind)

    def test_live_scores_and_nt(self):
        for policy, (initial, maximum) in EXIT_BTB_SCORES.items():
            t = self.table(policy)
            self.train(t, taken=False)
            self.assertIsNone(t.predict(4))
            self.train(t)
            hit = t.predict(4)
            self.assertTrue(hit.taken)
            self.assertEqual(hit.counter, initial)
            for _ in range(3):
                self.train(t)
            self.assertEqual(t.predict(4).counter, maximum)
            self.train(t, pc=8, taken=False)
            self.assertEqual(t.predict(4).counter, maximum)
            self.train(t, taken=False)
            left = maximum - (0 if policy == "taken" else 2 if policy == "fast_nt" else 1)
            hit = t.predict(4)
            self.assertEqual(hit.counter if hit else 0, left)
            if policy != "taken":
                for _ in range(left):
                    self.train(t, taken=False)
                self.assertIsNone(t.predict(4))

    def test_guard_and_corrected_target(self):
        t = self.table("guard")
        for _ in range(3):
            self.train(t)
        self.train(t, taken=False)
        self.train(t, pc=24)
        self.assertEqual(t.predict(4).counter, 2)
        self.train(t, target=80)
        self.assertEqual((t.predict(4).counter, t.predict(4).target), (1, 80))
        self.train(t, pc=0)
        self.assertIsNone(t.predict(4))
        self.assertTrue(t.predict(0).taken)
        self.train(t, pc=0, kind="jal")
        self.assertEqual(t.predict(0).cfi, "jal")

    def test_xs_invalidation_and_reinstallation(self):
        t = self.table("xs", replacement="plru")
        self.train(t)
        for score in (2, 1):
            self.train(t, target=80)
            self.assertEqual((t.predict(4).counter, t.predict(4).target), (score, 64))
        self.train(t, target=80)
        self.assertIsNone(t.predict(4))
        self.train(t, target=80)
        self.assertEqual((t.predict(4).way, t.predict(4).target), (0, 80))

    def test_far_displacement_old_data_and_ownership(self):
        for replacement in ("fifo", "hash", "plru", "score"):
            t = self.table("invalidate", "l1", replacement)
            self.train(t, target=0x8000, cycle=1, kind="jalr")
            self.assertIsNone(t.predict(4, 1))
            self.train(t, pc=8, target=0x9000, cycle=2, kind="jalr")
            self.assertEqual(t.predict(4, 2).target, 0x8000)
            self.assertEqual(t.predict(8, 3).target, 0x9000)
            self.train(t, pc=8 + 64*32, target=0xa000, cycle=3, kind="jalr")
            self.assertIsNone(t.predict(8, 4))
            self.train(t, pc=8 + 64*32, target=64, cycle=4, kind="jalr")
            self.assertEqual(t.extended_referenced, 0)
            self.assertIsNone(t.predict(8, 5))
            self.train(t, pc=8, cycle=6)
            self.train(t, pc=8, taken=False, cycle=7)
            self.assertTrue(t.predict(8, 7).taken)
            self.assertIsNone(t.predict(8, 8))

    def test_score_minimum_rotation_and_retarget(self):
        for level, ways, stride in (("l0", 8, 32), ("l1", 2, 128 * 32)):
            t = self.table("useful_weak", level, "score")
            for i in range(ways):
                self.train(t, pc=4 + i * stride, target=64 + i * stride)
            self.train(t)  # Way zero now has score two, all others have one.
            self.train(t, pc=ways * stride + 4, target=ways * stride + 64)
            self.assertIsNone(t.predict(stride + 4))
            self.assertEqual(t.predict(4).counter, 2)
            self.assertEqual(t.predict(ways * stride + 4).way, 1)
            self.train(t, pc=ways * stride + 8, target=ways * stride + 64)
            self.assertEqual(t.predict(ways * stride + 8).way, 1)
            self.assertEqual(self.counts[level + "_replacements"], 1)
            self.assertEqual(self.counts[level + "_exit_replacements"], 1)
            self.train(t, taken=False)  # All live scores now tie.
            for i in range(2, ways + 3):
                pc = (ways + i) * stride + 4
                self.train(t, pc=pc, target=pc + 60)
                self.assertEqual(t.predict(pc).way, i % ways)

    def test_score_eviction_reuses_extended_owner_safely(self):
        t = self.table("useful_weak", "l1", "score")
        stride = 128 * 32
        self.train(t, cycle=1)
        self.train(t, cycle=2)
        self.train(t, pc=stride + 4, target=0x8000, cycle=3, kind="jalr")
        self.train(t, pc=2 * stride + 4, target=0x9000, cycle=4, kind="jalr")
        self.assertEqual(t.predict(stride + 4, 4).target, 0x8000)
        self.assertIsNone(t.predict(stride + 4, 5))
        self.assertEqual(t.predict(2 * stride + 4, 5).target, 0x9000)
        self.assertEqual(t.extended_referenced, 1)
        self.train(t, pc=2 * stride + 4, target=2 * stride + 64, cycle=6, kind="jalr")
        self.assertEqual(t.extended_referenced, 0)
        self.assertEqual(t.predict(2 * stride + 4, 7).target, 2 * stride + 64)

    def test_synthetic_conflict(self):
        requests = dict(synthetic())["conflict"]
        for replacement, correct in (("fifo", 0), ("plru", 0), ("hash", 42)):
            r = replay(self.table("counter", replacement=replacement), requests)
            self.assertEqual(r["correct"], correct)

    def test_plru_concurrent_hit_and_replacement(self):
        for read_first in (True, False):
            t = self.table("guard", "l1", "plru")
            stride = 128 * 32
            self.train(t, pc=4, cycle=1)
            self.train(t, pc=4 + stride, target=stride + 64, cycle=2)
            if read_first:
                self.assertEqual(t.predict(4, 3).target, 64)
            self.train(t, pc=4 + 2*stride, target=2*stride + 64, cycle=3)
            self.assertEqual(t.predict(4, 3).target, 64)
            self.assertIsNone(t.predict(4, 4))
            self.assertEqual(t.predict(4 + stride, 4).target, stride + 64)

    def test_configuration_and_accounting(self):
        with self.assertRaises(ValueError):
            design("l0", "bogus", "fifo")
        for level in ("l0", "l1"):
            with self.assertRaisesRegex(ValueError, "score replacement"):
                design(level, "counter", "score")
        for level, policy, replacement, delta in (
                ("l0", "fast_nt", "fifo", -8), ("l0", "counter", "plru", 4),
                ("l1", "guard", "fifo", -128), ("l1", "invalidate", "hash", -768),
                ("l0", "fast_nt", "score", -8), ("l1", "guard", "score", -128),
                ("l1", "hyst", "fifo", -384)):
            cfg = design(level, policy, replacement)
            result = hardware_estimate(cfg)["layouts"]["selected"]
            self.assertEqual(result["total_bits"], 46354 + delta)
            other = "l1" if level == "l0" else "l0"
            self.assertEqual(cfg["frontend"][other + "_btb"]["training"], "counter")
            group = result["groups"][level]
            self.assertEqual(sum(group.values()), target_storage_bits(cfg["frontend"])[level + "_packed_bits"])
