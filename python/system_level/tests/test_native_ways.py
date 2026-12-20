"""Native-depth packed rows, independent way selection and per-way U masks."""

from collections import Counter
from random import Random
from unittest import TestCase
from unittest.mock import Mock

import yaml

from system_level.config import configure, variant_config
from system_level.exit_sequence_study import SPEC
from system_level.frontend import PredictorSet, predictor_storage_bits
from system_level.predictor_hardware import hardware_estimate
from system_level.predictors import SlotTag
from system_level.tage_training import TaggedWrite
from system_level.tests.test_exit_compact import config, model
from system_level.tests.test_exit_packed import decide, put, value
from system_level.tests.test_exit_signed import lookup
from system_level.tests.test_version_b import START


MIXED = [1, 2, 3, 4, 3, 2]


class NativeWays(TestCase):
    def test_yaml_geometry_and_ledger(self):
        raw = yaml.safe_load(SPEC.read_text())
        bp = raw["branch_prediction"]
        p = next(p for p in bp["profiles"] if p["name"] == "exact_native")
        bp["profiles"] = [p]
        for ways, bits, total, address in (
                (1, 21504, 63384, 0), (2, 38912, 81134, 6), (3, 56320, 98884, 12),
                (4, 73728, 116394, 12), ([2, 2, 1, 1, 1, 1], 25600, 67592, 2),
                (MIXED, 52224, 94579, 8)):
            p["predictor"].update(ways=ways, victim="weak")
            cfg = configure(raw)
            arch, = cfg["architectures"]["enabled"]
            self.assertNotIn("[", arch)
            v = variant_config(cfg, arch)
            f = v["frontend"]
            t = PredictorSet(f, 42, "test").tage
            self.assertEqual(t.bank_records, ways if isinstance(ways, list) else [ways]*6)
            self.assertEqual(t.useful_bits, [2]*6)
            hw = hardware_estimate(v)
            selected = hw["layouts"]["selected"]
            self.assertEqual(selected["total_bits"], total)
            self.assertEqual(selected["groups"]["direction"]["sram_bits"], bits)
            self.assertEqual(hw["btq"]["record_snapshot_bits"], 94 + address)
            self.assertEqual(hw["btq"]["btq_selected_storage_bits"], 2841 + 16*address)
            storage = predictor_storage_bits(f)
            self.assertEqual((storage["tage"], storage["bim"], storage["tage_bypass"]),
                             (bits - 4096, 4096, 310 + 2*address))
            for i, n in enumerate(t.bank_records):
                m = selected["memories"][f"t{i}_records"]
                self.assertEqual((m["instances"], m["depth"], m["word_bits"]),
                                 (1, 256 if i in (2, 3) else 128, n * (16 + i//2)))

    def test_identity_and_invalid_layouts(self):
        self.assertEqual(config(), config(ways=1, victim="first"))
        self.assertNotEqual(config(ways=MIXED)["architectures"], config(ways=MIXED, victim="weak")["architectures"])
        for bad in ([], [2]*5, [3]*7, [True]*6, [0]*6, [4]*5+[5], 3.0):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                config(ways=bad)
        with self.assertRaises(ValueError):
            config(ways=3, victim="unknown")

    def test_third_way_training_stale_hit_and_age(self):
        t = model(ways=[1, 2, 1, 2, 1, 3], sequence=dict(partial=True)).tage
        for way in range(3):
            put(t, 5, 3, 1, 3, way, START + 512*way)
        pc = START + 1024
        old = lookup(t, pc=pc)
        self.assertEqual(old["locations"][5][0], (0, 2))
        stats = Counter()
        decide(t, old, 3, True, stats)
        self.assertEqual([value(t, way=i)[1] for i in range(3)], [1, 1, 2])
        put(t, 5, 1, -3, 1, 2, START + 1536)
        decide(t, old, 3, True, stats)
        self.assertEqual(stats["tage_training_suppressed_provider_updates"], 1)
        self.assertEqual(value(t, way=2), (1, -3, 1))
        t.age(2176, stats)
        self.assertEqual([value(t, way=i)[2] for i in range(3)], [2, 2, 0])
        self.assertEqual(t.valid[5], 3)
        self.assertEqual(stats["tage_training_aging_writes"], 4)

    def test_weak_allocation_and_duplicate_guard(self):
        t = model(ways=[3, 1, 1, 1, 1, 1], victim="weak", sequence=dict(partial=True)).tage
        for way, (c, u) in enumerate(((3, 0), (0, 2), (-1, 0))):
            put(t, 0, 3, c, u, way, START + 512*(1+way))
        original = lookup(t, taken=())
        self.assertEqual((original["allocation"], original["locations"][0][0]), (0, (0, 2)))
        stats = Counter()
        decide(t, original, 1, True, stats)
        self.assertEqual([value(t, 0, i) for i in range(3)], [(3, 3, 0), (3, 0, 2), (1, 0, 0)])
        self.assertEqual(lookup(t)["provider"], 0)
        # The same PC with an inactive slot must not occupy a second way.
        self.assertNotEqual(lookup(t, slots=(3, 7))["allocation"], 0)

    def test_seeded_parallel_selection_and_masks(self):
        rng = Random(734)
        counts = Counter()
        for policy in ("first", "weak"):
            t = model(ways=MIXED, victim=policy).tage
            for i in range(128):
                pc = START + i*4
                expected = []
                for bank, n in enumerate(MIXED):
                    row, tag = t.location(bank, pc, 0)
                    self.assertEqual(row, i)
                    match = rng.randrange(n) if rng.randrange(3) == 0 else None
                    priorities = []
                    for way in range(n):
                        c, u = rng.randrange(-4, 4), rng.randrange(4)
                        key = tag if match == way else tag + way + 1
                        if way != match and rng.randrange(6) == 0:
                            priorities.append(-1)
                            continue
                        t._tagged_write(TaggedWrite(bank, row, way, SlotTag(key, 3), c, u, 3), counts, install=True)
                        t.age(1, counts)
                        # 0 and -1 tie, 3 and -4 tie. Protected ways lose to any U=0.
                        priorities.append(10 if u else abs(2*c+1) if policy == "weak" else 0)
                    expected.append(match if match is not None else priorities.index(min(priorities)))
                t.storage = [Mock(wraps=bank) for bank in t.storage]
                held = t.read_rows(pc, 0, 300)
                self.assertEqual(held.ways, expected)
                self.assertEqual([bank.get.call_count for bank in t.storage], [1]*6)
                t.storage = [bank._mock_wraps for bank in t.storage]
                bank = rng.randrange(6)
                row, _, before = held[bank]
                if before is None:
                    continue
                word = t.storage[bank][row]
                old = [e.useful if e else None for e in word]
                way = expected[bank]
                t._tagged_write(TaggedWrite(bank, row, way, useful_mask=1), counts)
                t.age(1, counts)
                self.assertEqual(before.useful, old[way])
                old[way] &= 2
                self.assertEqual([e.useful if e else None for e in word], old)
