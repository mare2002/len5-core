"""Storage and direction checks against the architectural and RTL reference."""
from collections import Counter, defaultdict
from pathlib import Path
from random import Random
import unittest

from system_level.config import load_config, variant_config
from system_level.predictor_hardware import hardware_estimate
from system_level.predictors import TAGE, TageEntry

CONFIG = Path(__file__).parents[1] / "config"


def point(group, name):
    cfg = load_config(CONFIG / f"bp-{group}.yaml")
    return variant_config(cfg, f"len5_ooo_commit@bp_{group}_{name}")


class PredictorHardwareTests(unittest.TestCase):
    def test_default_full_ledger(self):
        for name, old, new, direction, cond in (
            ("gshare", (48704, 425, 51673, 100802), (41152, 339, 32126, 73617), 4096, 28),
            ("t6", (163392, 1097, 52839, 217328), (155840, 1011, 33180, 190031), 118784, 43),
        ):
            est = hardware_estimate(point("e", name))
            btq = est["btq"]
            for key, expected in (("common", 44), ("conditional", cond), ("jump", 62),
                                  ("proposed_slot", 106), ("previous_slot", 118), ("conservative_slot", 111)):
                self.assertEqual(btq[f"btq_{key}_bits"], expected)
            current, proposed = (est["layouts"][key] for key in ("current", "optimized"))
            for layout, expected in ((current, old), (proposed, new)):
                self.assertEqual(tuple(layout[key] for key in ("sram_bits", "output_bits", "reg_bits", "total_bits")),
                                 expected)
                self.assertEqual(layout["groups"]["direction"]["sram_bits"], direction)
            self.assertEqual(proposed["memories"]["ebtb"]["word_bits"], 67)
            self.assertEqual(proposed["memories"]["btq"]["array_bits"], 1715)

    def test_fetch_issue_and_scalar_shapes(self):
        estimates = {x: hardware_estimate(point("d", x))["layouts"]["selected"]
                     for x in ("f8_i8", "f8_i4", "f4_i4", "f1_i1")}
        self.assertEqual(estimates["f8_i8"], estimates["f8_i4"])
        narrow = estimates["f4_i4"]
        self.assertEqual(narrow["memories"]["ebtb"]["word_bits"], 66)
        self.assertEqual(narrow["groups"]["direction"]["sram_bits"], 59392)
        self.assertEqual(estimates["f1_i1"]["groups"]["direction"]["sram_bits"], 14848)
        self.assertEqual(estimates["f1_i1"]["memories"]["ebtb"]["word_bits"], 64)

    def test_owner_geometry_range_and_area_costs(self):
        for mode, word in (("full", 119), ("l1", 85), ("physical", 67)):
            estimate = hardware_estimate(point("a", f"{mode}_abs"))
            self.assertEqual(estimate["layouts"]["selected"]["memories"]["ebtb"]["word_bits"], word)
        bounded = hardware_estimate(point("b", "d64_r21"))
        self.assertEqual(bounded["btq"]["btq_proposed_slot_bits"], 87)
        self.assertEqual(bounded["layouts"]["selected"]["memories"]["ebtb"]["word_bits"], 24)
        self.assertNotIn("ebtb", hardware_estimate(point("b", "off"))["layouts"]["selected"]["memories"])
        cfg = point("e", "t6")
        evaluation = hardware_estimate(cfg)["layouts"]["optimized"]["area"]
        area = evaluation["central"]["memories"]["ebtb"]
        self.assertEqual(area["sram_rounded_bits"], 64 * 72)
        self.assertAlmostEqual(area["sram"], 600 + 1.6 * 64 * 72 + 10 * 67)
        cfg["predictor_area"]["scenarios"]["central"]["sram_fixed"] += 100
        changed = hardware_estimate(cfg)["layouts"]["optimized"]["area"]
        self.assertAlmostEqual(changed["central"]["memories"]["ebtb"]["sram"] - area["sram"], 100)

    def test_tage_rtl_hash_same_for_columns_and_weak_provider_uses_alternate(self):
        spec = point("e", "t6")["frontend"]["tage"]
        tage = TAGE(spec, 4, Random(3), 8)
        pc, hist = 0x12340, 0b1011
        base_pc = pc >> 5
        row, tag = tage.location(1, pc, hist)
        self.assertEqual((row, tag), ((base_pc ^ hist) & 127, ((base_pc >> 7) ^ hist) & 127))
        self.assertEqual(tage.location(1, pc + 28, hist), (row, tag))
        tage.storage[1][row, 0] = TageEntry(tag, 4, 3)
        taken, meta = tage.predict(pc, hist, False)
        self.assertFalse(taken)
        self.assertTrue(meta["used_alt"])
        self.assertEqual(meta["provider"], 1)
        self.assertIsNone(tage.predict(pc + 4, hist, False)[1]["provider"])


    def test_bank_specific_widths_drive_saturation_and_estimates(self):
        cfg = point("e", "t6")
        spec = cfg["frontend"]["tage"]
        spec["tables"][0].update(counter_bits=5, useful_bits=3)
        tage = TAGE(spec, 4, Random(5), 8)
        pc, history = 0x1000, 0
        row, tag = tage.location(0, pc, history)
        tage.storage[0][row, 0] = TageEntry(tag, 30, 6)
        taken, meta = tage.predict(pc, history, False)
        self.assertTrue(taken)
        stats = Counter()
        tage.train(meta, True, stats, defaultdict(Counter), tage.prepare_training(meta, stats))
        self.assertEqual(tage.storage[0][row, 0], TageEntry(tag, 31, 7))
        estimate = hardware_estimate(cfg)
        self.assertEqual(estimate["btq"]["btq_conditional_bits"], 46)
        direction = estimate["layouts"]["selected"]["groups"]["direction"]
        self.assertEqual(direction["sram_bits"], 118784 + 128 * 8 * 3)
