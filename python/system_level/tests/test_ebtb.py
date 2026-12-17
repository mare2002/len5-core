"""Directed tests for RTL-compatible target prediction and EBTB experiments."""

from collections import Counter
from dataclasses import replace
from pathlib import Path
from random import Random
import unittest

from system_level.config import FRONTEND, load_config, variant_config
from system_level.frontend import Bundle, target_storage_bits, training_target
from system_level.predictor_hardware import btq_target_layout_bits
from system_level.image import static
from system_level.predictors import BTB, displacement
from system_level.spike import decode

from test_frontend import bne, execute, jalr, run, simulator


def make_btb(depth=16, payload="full", sets=32, ways=2, owner="full", lanes=8):
    spec = FRONTEND["l1_btb"] | {
        "organization": "per_bundle", "extended_offset_bits": payload, "replacement": "fifo",
        "rtl_compatible": True, "extended_owner": owner,
    }
    return BTB(spec, sets=sets, ways=ways, granule=4, block_bytes=4 * lanes, rng=Random(0),
               extended=depth, level_one=True)


class ExtendedTargetTests(unittest.TestCase):
    def setUp(self):
        self.counts = Counter()

    def write(self, btb, pc, target, cycle=None, kind="jalr", taken=True, saved=None):
        btb.train(pc, kind, taken, target, self.counts, "l1_btb", cycle, saved)

    def read(self, btb, pc, cycle=None):
        return btb.predict_bundle((pc,), self.counts, cycle)[0][0]

    def test_signed_bounds_alignment_wrap_and_disabled(self):
        pc = 0x8000
        btb = make_btb(depth=0)
        for delta in (-4100, -4096, -4, 0, 2, 4092, 4096):
            with self.subTest(delta=delta):
                self.write(btb, pc, pc + delta)
                hit = self.read(btb, pc)
                if -4096 <= delta <= 4092 and delta % 4 == 0:
                    self.assertEqual(hit.target, pc + delta)
                    self.assertFalse(hit.extended)
                else:
                    self.assertIsNone(hit)
        hi = (1 << 64) - 4
        self.assertEqual(displacement(hi, 4), 8)
        self.write(btb, hi, 4)
        self.assertEqual(self.read(btb, hi).target, 4)
        self.write(btb, 0, hi)
        self.assertEqual(self.read(btb, 0).target, hi)
        self.assertFalse(btb.extended)
        spec = FRONTEND["l0_btb"] | {"offset_bits": 10}
        l0 = BTB(spec, sets=1, ways=8, granule=4, block_bytes=32, rng=Random(0))
        self.write(l0, pc, pc + 508)
        self.assertEqual(l0.predict(pc).target, pc + 508)
        self.write(l0, pc, pc + 512)
        self.assertIsNone(l0.predict(pc))

    def test_near_far_near_and_compressed_boundaries(self):
        pc = 0x1000
        for bits in (21, 24, 32, 40):
            with self.subTest(bits=bits):
                btb = make_btb(payload=bits)
                edge = 1 << (bits - 1)
                self.write(btb, pc, pc + 4)
                self.assertFalse(self.read(btb, pc).extended)
                for delta in (-edge, edge - 4):
                    target = (pc + delta) % (1 << 64)
                    self.write(btb, pc, target)
                    self.assertEqual(self.read(btb, pc).target, target)
                    self.assertTrue(self.read(btb, pc).extended)
                self.write(btb, pc, pc + edge)
                self.assertIsNone(self.read(btb, pc))
                self.write(btb, pc, pc + 8)
                self.assertEqual(self.read(btb, pc).target, pc + 8)
        self.assertEqual(self.counts["ebtb_range_rejections"], 4)

    def test_row_columns_owner_and_way_replacement(self):
        btb = make_btb()
        pc, other, new = 0x1000, 0x1400, 0x1800
        self.write(btb, pc, 0x100000)
        self.write(btb, pc + 4, pc + 12)
        self.assertEqual(self.read(btb, pc + 4).target, pc + 12)
        self.assertEqual(self.read(btb, pc).target, 0x100000)
        # Same L1 set and extended index, different way and bundle owner.
        self.write(btb, other, 0x200000)
        self.assertIsNone(self.read(btb, pc))
        self.assertEqual(self.read(btb, other).target, 0x200000)
        self.assertEqual(self.read(btb, pc + 4).target, pc + 12)
        # Same bundle and way, different slot. The old far column becomes unavailable.
        self.write(btb, other + 4, 0x300000)
        self.assertIsNone(self.read(btb, other))
        self.assertEqual(self.read(btb, other + 4).target, 0x300000)
        self.write(btb, new, new + 4)
        self.assertIsNone(self.read(btb, pc + 4))
        self.assertEqual(self.counts["l1_btb_replacements"], 1)
        self.assertEqual(self.counts["ebtb_replacements"], 2)
        self.assertEqual(self.counts["ebtb_owner_mismatches"], 2)

    def test_full_owner_catches_partial_l1_tag_alias(self):
        btb = make_btb()
        pc = 0x1000
        alias = pc + (1 << (5 + 5 + btb.tag_bits))
        self.write(btb, pc, 0x200000)
        self.assertEqual(btb.key(pc), btb.key(alias))
        self.assertIsNone(self.read(btb, alias))
        self.assertEqual(self.counts["ebtb_owner_mismatches"], 1)

    def test_physical_coordinate_conflicts_and_orphan_reuse(self):
        btb = make_btb(depth=1, sets=2, owner="physical")
        pc, residual, other_way, replacement = 0x1000, 0x1020, 0x1040, 0x1080
        self.write(btb, pc, 0x20000)
        self.write(btb, residual, 0x30000)
        self.assertIsNone(self.read(btb, pc))
        self.assertEqual(self.read(btb, residual).target, 0x30000)
        self.write(btb, pc, 0x20000)
        self.write(btb, other_way, 0x40000)
        self.assertIsNone(self.read(btb, pc))
        self.write(btb, other_way + 4, 0x50000)
        self.assertIsNone(self.read(btb, other_way))
        self.write(btb, other_way + 4, other_way + 8)
        self.assertEqual(btb.extended_referenced, 0)
        self.write(btb, replacement, replacement + 4)
        self.assertIsNone(self.read(btb, pc))
        self.assertEqual(self.read(btb, replacement).target, replacement + 4)
        self.write(btb, replacement, 0x60000)
        self.assertEqual(self.read(btb, replacement).target, 0x60000)
        self.assertEqual(btb.extended_referenced, 1)
        self.assertEqual(self.counts["ebtb_physical_conflicts"], 3)

    def test_same_physical_coordinate_requires_fresh_publication_after_reallocation(self):
        for owner in ("full", "l1", "physical"):
            btb = make_btb(depth=1, sets=1, ways=1, owner=owner)
            for write_first in (True, False):
                # Replace an extended row with a new tag at a different slot.
                start = 1 if write_first else 10
                self.write(btb, 0x1000, 0x40000, start)
                if write_first:
                    self.write(btb, 0x1024, 0x102c, start + 1)
                self.assertEqual(self.read(btb, 0x1000, start + 1).target, 0x40000)
                if not write_first:
                    self.write(btb, 0x1024, 0x102c, start + 1)
                self.assertEqual(btb.extended_referenced, 0)
                self.assertIsNone(self.read(btb, 0x1020, start + 2))
                self.write(btb, 0x1020, 0x80000, start + 2)
                self.assertIsNone(self.read(btb, 0x1020, start + 2))
                self.assertEqual(self.read(btb, 0x1020, start + 3).target, 0x80000)

    def test_reduced_owner_aliases_preserve_format_and_kind(self):
        pc, target = 0x1000, 0x200000
        for fmt in ("full", 64):
            for owner in ("full", "l1", "physical"):
                with self.subTest(fmt=fmt, owner=owner):
                    btb = make_btb(owner=owner, payload=fmt)
                    alias = pc + (1 << (5 + 5 + btb.tag_bits))
                    self.write(btb, pc, target, kind="jal")
                    hit = self.read(btb, alias)
                    if owner == "full":
                        self.assertIsNone(hit)
                    else:
                        self.assertTrue(hit.source_alias)
                        self.assertEqual(hit.cfi, "jal")
                        self.assertEqual(hit.target, target if fmt == "full" else alias + target - pc)

    def test_physical_and_l1_precision_equivalent_under_training(self):
        rng = Random(74)
        for lanes in (1, 4, 8):
            models = [make_btb(depth=1, sets=2, owner=mode, lanes=lanes) for mode in ("l1", "physical")]
            stride = 4 * lanes
            pcs = [0x1000 + k * stride + 4 * slot + hi
                   for k in range(6) for slot in range(lanes) for hi in (0, 1 << 32)]
            for cycle in range(1, 250):
                pc = rng.choice(pcs)
                tar = (pc + rng.choice((4, 8192, -12288, 2))) & ((1 << 64) - 1)
                for model in models:
                    self.write(model, pc, tar, cycle)
                read = rng.sample(pcs, 6)
                self.assertEqual(models[0].predict_bundle(read, Counter(), cycle),
                                 models[1].predict_bundle(read, Counter(), cycle))
                self.assertEqual(models[0].extended_referenced, models[1].extended_referenced)

    def test_full_relative_and_absolute_across_rv64_wrap(self):
        for fmt in (64, "full"):
            btb = make_btb(depth=1, payload=fmt, lanes=1, owner="physical")
            for pc, target in [(0, 1 << 63), (1 << 63, 0), ((1 << 64) - 4, 0x1000),
                               (4, (1 << 64) - 0x1000), (0x1000, (1 << 64) - 4)]:
                self.write(btb, pc, target)
                self.assertEqual(self.read(btb, pc).target, target)

    def test_read_old_across_both_call_orders(self):
        for write_first in (False, True):
            with self.subTest(write_first=write_first):
                btb = make_btb()
                self.counts.clear()
                pc, other = 0x1000, 0x1400
                self.write(btb, pc, 0x200000, 1)
                if write_first:
                    self.write(btb, other, 0x300000, 2)
                self.assertEqual(self.read(btb, pc, 2).target, 0x200000)
                if not write_first:
                    self.write(btb, other, 0x300000, 2)
                self.assertEqual(self.counts["ebtb_collisions"], 1)
                self.assertIsNone(self.read(btb, pc, 3))
                self.assertEqual(self.read(btb, other, 3).target, 0x300000)

    def test_pending_l1_response_keeps_the_lookup_edge_target(self):
        pc = 0x1000
        sim = simulator([replace(decode(pc, jalr(0, 2), ""), next_pc=0x200000)], predictor="gshare_len5",
                        l1_btb={"rtl_compatible": True, "replacement": "fifo", "latency": 1,
                                "extended_entries": 16})
        fe = sim.frontend
        bundle = Bundle(1, pc, 1, fe.slots(pc), 0)
        bundle.preds = [None] * len(bundle.slots)
        self.write(fe.predictors.l1, pc, 0x200000, 0)
        fe.start_l1(bundle, 1)
        self.write(fe.predictors.l1, pc, 0x300000, 1)
        self.assertEqual(fe.l1_stage(bundle, 2)[0].target, 0x200000)
        self.assertEqual(self.read(fe.predictors.l1, pc, 2).target, 0x300000)

    def test_not_taken_training_uses_static_destination(self):
        pc = 0x1000
        instruction = replace(decode(pc, bne(1, 2, -32), ""), next_pc=pc + 4, taken=False)
        self.assertEqual(training_target(static(instruction), instruction), pc - 32)
        missing = replace(instruction, encoding=None)
        self.assertIsNone(training_target(static(missing), missing))
        btb = make_btb()
        self.write(btb, pc, pc - 32, kind="branch", taken=False)
        first = self.read(btb, pc)
        self.assertEqual((first.target, first.counter, first.taken), (pc - 32, 1, False))
        # The recent write feeds a later update despite the stale counter snapshot.
        self.write(btb, pc, pc - 32, kind="branch", saved=first)
        self.write(btb, pc, pc - 32, kind="branch", saved=first)
        self.assertEqual(self.read(btb, pc).counter, 3)

    def test_ras_immediate_alignment_kind_and_extended_fallback(self):
        pc, target = 0x1108, 0x40000
        sim = simulator([replace(decode(pc, 0x00308067, ""), next_pc=target)], predictor="tage_len5")
        fe = sim.frontend
        bundle = Bundle(1, pc, 0, fe.slots(pc), 0)
        item = bundle.slots[0]
        btb = make_btb()
        self.write(btb, pc, target)
        bundle.hits["l1"] = [self.read(btb, pc)] * len(bundle.slots)
        self.write(fe.predictors.l0, pc, 0x1100)
        bundle.hits["l0"] = [self.read(fe.predictors.l0, pc)] * len(bundle.slots)
        fe.ras.push(0x1000)
        # +3 clears bit 0 to make 0x1002, which is misaligned. The EBTB supplies the target.
        self.assertEqual(fe.indirect(bundle, 0, item, None, target).target, target)
        self.assertEqual(sim.stats.counts["ebtb_ras_fallbacks"], 1)
        self.assertEqual(sim.stats.counts["ras_fallback_reason:misaligned"], 1)
        aligned = static(replace(item.instruction, encoding=0x00508067))
        self.assertEqual(fe.indirect(bundle, 0, aligned, None, 0x1004).target, 0x1004)
        self.write(btb, pc, 0x2000, kind="jal")
        bundle.hits["l1"][0] = self.read(btb, pc)
        self.assertEqual(fe.indirect(bundle, 0, item, None, 0x1100).source, "l0")

    def test_pipeline_reports_far_range_and_capacity_separately(self):
        pc, far = 0x1000, 0x20000020
        program = execute({pc: jalr(0, 2), far: jalr(0, 2)}, pc, (), 40, {pc: far, far: pc})
        for predictor in ("gshare_len5", "tage_len5"):
            results = {}
            for depth, width in ((0, "full"), (16, 21), (16, 32), (16, "full")):
                with self.subTest(predictor=predictor, depth=depth, width=width):
                    report = run(program, architecture="len5_ooo_commit", predictor=predictor,
                                 l1_btb={"rtl_compatible": True, "replacement": "fifo", "latency": 1,
                                         "extended_entries": depth, "extended_offset_bits": width},
                                 icache={"perfect": True})
                    self.assertEqual(report["committed"], 40)
                    stats = report["frontend"]
                    self.assertEqual(stats["target_coverage_jalr_21"], 0)
                    self.assertEqual(stats["target_coverage_jalr_32"], 1)
                    counts = report["counts"]
                    if not depth:
                        self.assertEqual(counts["ebtb_lookup_requests"], 0)
                        self.assertGreater(counts["l1_btb_unstorable_targets"], 0)
                    elif width == 21:
                        self.assertGreater(counts["ebtb_range_rejections"], 0)
                        self.assertEqual(counts["ebtb_owner_misses"], 0)
                        self.assertEqual(stats["ebtb_occupancy_max"], 0)
                    else:
                        self.assertGreater(counts["ebtb_correct_predictions"], 0)
                        self.assertGreater(counts["ebtb_owner_hits"], 0)
                        self.assertEqual(stats["ebtb_occupancy_max"], 2)
                    results[depth, width] = report["cycles"]
            self.assertEqual(results[16, 32], results[16, "full"])

    def test_sweep_has_unique_enabled_points_and_storage_estimates(self):
        cfg = load_config(Path(__file__).parents[1] / "config" / "ebtb.yaml")
        architectures = cfg["architectures"]["enabled"]
        self.assertEqual(len(architectures), 42)
        points = set()
        for arch in architectures:
            variant = variant_config(cfg, arch)
            f = variant["frontend"]
            l1 = f["l1_btb"]
            depth, width = l1["extended_entries"], l1["extended_offset_bits"]
            points.add((f["predictor"], depth, width if depth else None))
            storage = target_storage_bits(f)
            btq = btq_target_layout_bits(variant)
            if depth == 64 and width == "full":
                self.assertEqual(storage["ebtb_declared_bits"], 7930)
                self.assertEqual(storage["ebtb_packed_bits"], 7800)
                self.assertEqual(btq["btq_previous_slot_bits"], 118)
                self.assertEqual(btq["btq_proposed_slot_bits"], 106)
                self.assertEqual(btq["btq_selected_slot_bits"], 140)
            if depth == 64 and width == 21:
                self.assertEqual(storage["ebtb_packed_bits"], 5005)
                self.assertEqual(btq["btq_proposed_slot_bits"], 72 if f["predictor"] == "gshare_len5" else 87)
        self.assertEqual(len(points), 42)


if __name__ == "__main__":
    unittest.main()
