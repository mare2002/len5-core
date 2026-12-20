"""Fabricated diagnostic rows, never fed back to a simulated predictor."""
from unittest import TestCase

from system_level.sc_attribution import (
    alias_intervention, compare, credible, force_alternate, history_ambiguity, interventions, lane_paths,
)


class DiagnosisTests(TestCase):
    def test_slot_coverage(self):
        r = dict(actual=True, slot=3, eligible=[1, 3, 5, 6])
        self.assertFalse(credible([9, 6, 0, 1], r, True))
        self.assertTrue(credible([9, 3, 0, 1], r, True))
        r["actual"] = False
        self.assertFalse(credible([9, 1, -3, 1], r, True))
        self.assertTrue(credible([9, 7, -3, 1], r, True))

    def test_unknown_when_removing_false_taken(self):
        r = dict(actual=False, slot=3, eligible=[1, 3, 5, 6], voters=[[3, 3, 0, 0, True]],
                 provider=3, snapshot=True, deciding=True, labels=["T3_alias"], request=2, start=0,
                 miss=True, winner=3, alt=6, U=0, strength=1, bim=1)
        trace = dict(packed=True, observations=[r])
        self.assertEqual(force_alternate(trace)["weak_u0"], {"unknown": 1})
        self.assertEqual(alias_intervention(trace)["counts"]["opens_suffix"], 1)

    def test_distinct_dynamic_history(self):
        rows = [dict(start=0, pc=4, actual=i == 0, history=i * 4, miss=True) for i in range(2)]
        buckets = history_ambiguity(rows)
        self.assertEqual(buckets[2]["errors"], 1)
        self.assertEqual(buckets[4]["errors"], 0)

    def test_correction_at_cutoff(self):
        r = dict(pc=4, winner=3, slot=3, actual=False, miss=True, deciding=True, eligible=[1, 3, 5],
                 sc_raw_exit=5, sc_accept=True, sc_proposed=True, sc_raw=False, sc_score=9, sc_c=2, alt=5)
        stats = interventions([r, dict(r, sc_raw_exit=1), dict(r, sc_raw_exit=1, miss=False, actual=True)], True)
        self.assertEqual(stats["lane"]["hurt"], 2)
        self.assertEqual(stats["exit"]["unknown"], 1)
        self.assertEqual(stats["exit"]["wrong_to_wrong"], 1)
        self.assertEqual(stats["exit"]["saved_later"], 1)

    def test_reject_mismatched_occurrence(self):
        job = dict(signature=42, seed=42, warmup=0, n=1, stream="same")
        r = dict(index=0, actual=True, pc=4)
        with self.assertRaises(AssertionError):
            compare(dict(job=job, observations=[r]), dict(job=job, observations=[dict(r, index=1)]))

    def test_old_data_and_dropped_override(self):
        job = dict(signature=42, seed=42, warmup=0, n=3, stream="same")
        old = [dict(index=i, pc=4, start=0, history=0, provider=5, actual=False, miss=False)
               for i in range(3)]
        new = [dict(r, slot=1, hits=[[5, 1, 0, 0, False]], alt=False, lookup=i+3,
                    sc_score=12, sc_raw=False, sc_accept=True, miss=True)
               for i, r in enumerate(old)]
        new[0]["update"] = 4
        new[1].update(sc_raw=True, miss=False, alt=True)   # dropped, never serviced
        out = lane_paths(dict(job=job, observations=old),
                         dict(job=job, observations=new, packed=False))
        self.assertEqual(out["all"]["raw_loss"], 1)
        self.assertEqual(out["deep_exact"]["saved"], 1)
        self.assertEqual(out["all"]["accepted_loss"], 2)
        self.assertEqual(out["prior_harmful_majority"], {"hurt": 1})
