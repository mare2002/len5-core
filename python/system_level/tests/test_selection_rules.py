"""Independent, single-fetch checks for the selector's hardware arithmetic."""
from dataclasses import FrozenInstanceError, replace
from itertools import product
from random import Random
from unittest import TestCase

from system_level.selection_rules import (
    CONTEXT_ROWS, F, Context, clip, context_index, decide, delta, fields, labels,
    strength, validate,
)
from system_level.statistical import claim_grade, usefulness


CTX = Context((6, 3, 1, F), (2, 1), (2, 0), (5, 3), 1, 0x6a)


def step(c, words, slot, taken, spec):
    """One visit at an unchanged address with a confirmed terminal slot."""
    d = decide(c, tuple(map(sum, zip(*words))), spec)
    actual = labels(c.exits, slot, taken, c.mask.bit_length()-1)
    change = delta(c, d, actual, spec)
    return d, actual, [tuple(clip(v+dv, 3) for v, dv in zip(row, change)) for row in words]


class SelectorArithmetic(TestCase):
    def test_confidence(self):
        self.assertEqual([strength(c) for c in range(-4, 4)], [3, 2, 1, 0, 0, 1, 2, 3])
        self.assertIsNone(strength(None))
        for c in range(-4, 4):
            self.assertEqual(strength(c), (c & 3) ^ (3 if c < 0 else 0))
        for bits in (2, 3, 4):
            lo = -(1 << (bits-1))
            for i in range(lo, -lo):
                self.assertEqual(clip(i+1, bits), min(-1-lo, i+1))
                self.assertEqual(clip(i-1, bits), max(lo, i-1))
        extreme = replace(CTX, counters=(-4, 3))
        self.assertEqual(decide(extreme, (12, 12, -16, -16), dict(prior="symmetric")).scores,
                         (18, 18, -15, -16))
        with self.assertRaises(FrozenInstanceError):
            CTX.prefix = 7

    def test_evidence(self):
        self.assertEqual(labels(CTX.exits, 3, True, 6), (False, True, False, False))
        self.assertEqual(labels(CTX.exits, 6, True, 6), (True, False, False, False))
        self.assertEqual(labels(CTX.exits, 6, False, 6), (False, False, False, True))
        self.assertEqual(labels((3, 6, 1, F), 3, False, 6), (False, None, False, None))
        self.assertEqual(labels((7, F, None, F), 7, True, 7), (True, False, None, False))
        self.assertEqual(labels((7, F, None, F), 7, False, 7), (False, True, None, True))
        with self.assertRaises(ValueError):
            labels(CTX.exits, 6, True, 5)

    def test_rescue_and_self_truncation(self):
        spec = dict(prior="symmetric")
        words = [(0, 1, 0, 0)] * 3
        d, evidence, words = step(CTX, words, 3, True, spec)
        self.assertEqual((d.scores, d.gap, d.choice), ((4, 5, 1, 0), 1, 1))
        self.assertEqual(words, [(-1, 2, -1, -1)] * 3)
        self.assertEqual(delta(CTX, d, evidence, spec, threshold=1), (0, 0, 0, 0))
        m = dict(slot=3, last_slot=6, winner=6, alternate_exit=3, peer=(3, True))
        du = usefulness("raw", m, (6, True), True, 0)
        self.assertEqual(du, -1)
        # Owner-only signed decrement. U follows raw provider credit even on a rescue.
        c = replace(CTX, counters=(clip(2-1, 3), 1), useful=(2+du, 0))
        self.assertEqual(c.useful, (1, 0))
        self.assertEqual(c.counters, (1, 1))
        for a_score, b_score in ((8, -2), (5, -5), (2, -8)):
            d, evidence, words = step(c, words, 3, False, spec)
            self.assertEqual(d.scores, (-1, a_score, b_score, -3))
            self.assertEqual(d.choice, 1)
            self.assertEqual(evidence, (None, False, False, None))
            self.assertEqual(usefulness("raw", m, (6, True), False, 0), 0)
            self.assertIsNone(claim_grade((6, True), 3, False, False))
        d, evidence, words = step(c, words, 6, True, spec)
        self.assertEqual(d.scores, (-1, -1, -11, -3))
        self.assertTrue(d.tie)
        self.assertEqual(d.choice, 0)
        self.assertEqual(words, [(0, -2, -4, -2)] * 3)

    def test_partial_unknown_is_not_a_winner(self):
        c = replace(CTX, exits=(3, 6, 1, F))
        words = [(0, 0, 0, 0)] * 3
        d, evidence, words = step(c, words, 3, False, {})
        self.assertEqual(evidence, (False, None, False, None))
        self.assertEqual(words, [(-1, 0, -1, 0)] * 3)
        for spec in (dict(complete=True), dict(rule="pair"), dict(rule="margin")):
            self.assertEqual(delta(c, d, evidence, spec), (0,)*4)
        self.assertEqual(delta(c, d, evidence, dict(rule="veto")), (0, 0, -1, 0))
        d, evidence, words = step(c, words, 6, False, {})
        self.assertEqual((d.choice, d.gap, d.tie), (1, 0, True))
        self.assertEqual(words, [(-2, -1, -2, 1)] * 3)
        d, _, words = step(c, words, 6, False, {})
        self.assertEqual(d.choice, 3)
        self.assertEqual(words, [(-2, -1, -2, 1)] * 3)

    def test_first_taken_and_no_candidate(self):
        d = decide(CTX, (0, 0, 0, 0), {})
        self.assertEqual(delta(CTX, d, labels(CTX.exits, 1, True, 6), {}), (-1, -1, 1, -1))
        c = replace(CTX, exits=(6, 3, 5, F))
        e = labels(c.exits, 1, True, 6)
        self.assertEqual(delta(c, d, e, {}), (-1,)*4)
        for rule in ("pair", "top", "margin", "veto"):
            self.assertEqual(delta(c, d, e, dict(rule=rule)), (0,)*4)

    def test_prefix_truth_is_distinct_from_suffix_strength(self):
        c = replace(CTX, prefix=5, counters=(-4, 1))
        for slot, taken, claim, winner, alt in (
            (6, True, True, True, False), (3, True, False, False, True),
            (3, False, None, None, False), (6, False, True, False, False),
        ):
            self.assertEqual(claim_grade((5, False), slot, taken, slot == 6), claim)
            self.assertEqual(labels(c.exits, slot, taken, 6)[:2], (winner, alt))
        for slot in (5, 6):
            self.assertTrue(claim_grade((3, False), slot, True, slot == 6))
            self.assertEqual(claim_grade((5, False), slot, True, slot == 6), slot == 6)
        # A strong negative prefix cannot prove the weak T6 instead of F.
        c = replace(c, prefix=3)
        self.assertEqual(decide(c, (0, 1, 1, 2), dict(prior="symmetric")).choice, 0)
        self.assertEqual(decide(c, (0, 1, 1, 2), dict(prior="veto")).choice, 3)
        self.assertEqual(decide(replace(c, counters=(0, 1)), (0, 0, 0, 2),
                                dict(prior="symmetric")).choice, 1)

    def test_repeated_negative_prefix(self):
        c = replace(CTX, prefix=3, counters=(-4, 1))
        words = [(0, 0, 0, 0)] * 3
        spec = dict(prior="veto")
        for slot, taken, scores, choice, after, grade in (
            (6, False, (0, -3, -3, 0), 0, (-1, -1, -1, 1), True),
            (6, True, (-3, -6, -6, 3), 3, (0, -2, -2, 0), True),
            (3, True, (0, -9, -9, 0), 0, (-1, -1, -3, -1), False),
        ):
            d, e, words = step(c, words, slot, taken, spec)
            self.assertEqual((d.scores, d.choice, words), (scores, choice, [after]*3))
            self.assertTrue(e[d.choice] is False)
            self.assertEqual(claim_grade((3, False), slot, taken, slot == 6), grade)

    def test_nested_negative_bounds(self):
        for slot, raw in ((5, 1), (6, 0)):
            m = dict(slot=slot, last_slot=6, winner=6, alternate_exit=6, peer=(5, False))
            self.assertEqual(usefulness("raw", m, (3, False), True, 0), raw)
            for rule in ("first", "bounds", "common", "exact"):
                self.assertEqual(usefulness(rule, m, (3, False), True, 0), 0)

    def test_duplicates_and_margin(self):
        c = replace(CTX, exits=(6, 3, 3, F))
        d = decide(c, (0, 2, 3, 0), {})
        self.assertEqual((d.choice, d.gap, d.tie), (2, 3, False))
        e = labels(c.exits, 3, True, 6)
        self.assertEqual(e, (False, True, True, False))
        for credit, wanted in (("all", (-1, 1, 1, 0)), ("first", (-1, 1, 0, 0)),
                               ("best", (-1, 0, 1, 0))):
            spec = dict(credit=credit, rule="margin", train=4)
            self.assertEqual(delta(c, d, e, spec), wanted)
            self.assertEqual(delta(c, d, e, spec, threshold=3), (0,)*4)
        self.assertEqual(delta(c, d, e, dict(rule="pair")), (-1, 1, 1, 0))
        c = replace(c, exits=(6, 3, 6, F))
        self.assertEqual(decide(c, (-1, 2, 2, 0), {}).choice, 0)
        self.assertEqual(decide(c, (-1, 4, 2, 0), dict(gate=2)).choice, 1)
        self.assertEqual(decide(c, (-1, 4, 2, 0), dict(gate=3)).choice, 0)

    def test_controls(self):
        words = (0, 3, 2, 0)
        self.assertEqual(decide(CTX, words, dict(gate=2)).choice, 1)
        self.assertEqual(decide(CTX, words, dict(gate=2, margin="gap")).choice, 0)
        self.assertEqual(decide(CTX, words, dict(gate=2, margin="confidence")).choice, 0)
        self.assertEqual(decide(CTX, (), dict(mode="fixed", prior="p")).scores, (2, 0, 0, 0))
        self.assertEqual(decide(CTX, (), dict(mode="fixed", prior="u")).scores, (2, 0, 0, 0))
        e = labels(CTX.exits, 3, True, 6)
        for mode, row, who, dv in (
            ("pa", (0, 1), 1, (-1, 1)),
            ("pf", (0, 1), 3, (-1, -1)),
            ("pab", (0, 1, 1), 1, (-1, 1, -1)),
            ("relative", (1, 0, 0), 1, (1, 0, 0)),
            ("tournament", (1,), 1, (1,)),
            ("cascade", (1, 1, 0, 0), 1, (1, 1, -1, -1)),
            ("veto", (-1,), 2, (1,)),
        ):
            spec = dict(mode=mode)
            d = decide(CTX, row, spec)
            self.assertEqual(d.choice, who)
            self.assertEqual(delta(CTX, d, e, spec), dv)

    def test_mask_and_absence(self):
        c = Context((6, None, 1, F), (None, None), (None, None), (None, None), 1, 0x60)
        d = decide(c, (0, 8, 7, 0), dict(prior="symmetric"))
        self.assertEqual((d.choice, d.scores), (0, (0, None, None, 0)))
        self.assertIsNone(context_index(c, "strength"))
        c = replace(c, exits=(F, F, F, F), mask=0)
        d = decide(c, (1, 2, 3, 4), {})
        self.assertEqual((d.choice, d.tie), (0, False))
        self.assertEqual(delta(c, d, (True,)*4, {}), (0,)*4)
        c = replace(c, exits=(None, 6, None, F), mask=0x40)
        spec = dict(mode="relative")
        d = decide(c, (2, 4, 1), spec)
        self.assertEqual(d.choice, 1)
        self.assertEqual(delta(c, d, labels(c.exits, 6, True, 6), spec), (0,)*3)

    def test_context_bits(self):
        for kind, bins in (("strength", 16), ("mixed", 32), ("signed", 64),
                           ("signhash", 16), ("enriched", 64)):
            found = {context_index(replace(CTX, counters=cc, useful=u), kind)
                     for cc in product(range(-4, 4), repeat=2) for u in product((0, 3), repeat=2)}
            self.assertEqual(found, set(range(bins)))
        self.assertEqual(context_index(CTX, "strength"), 9)
        self.assertEqual(context_index(CTX, "signed"), 17)
        self.assertEqual(context_index(CTX, "mixed"), 18)
        self.assertEqual(context_index(CTX, "enriched"), 38)
        for spec in (dict(mode="x"), dict(scale=-1), dict(gate=True),
                     dict(train=1.2), dict(context="local"), dict(complete=1)):
            with self.assertRaises(ValueError):
                validate(spec)

    def test_randomized_masking_and_unseen_suffix(self):
        rng = Random(314159)
        for _ in range(1500):
            mask = rng.randrange(1, 256)
            legal = [i for i in range(8) if mask >> i & 1]
            x = tuple(rng.choices(legal + [F, None], k=3)) + (F,)
            c = Context(x, tuple(rng.choices([None, *range(-4, 4)], k=2)),
                        tuple(rng.choices([None, *range(4)], k=2)),
                        tuple(rng.choices([None, *range(6)], k=2)),
                        rng.randrange(2), mask, rng.randrange(-1, 8))
            for kind, n in CONTEXT_ROWS.items():
                idx = context_index(c, kind)
                self.assertTrue(idx is None or 0 <= idx < n)
            scores = tuple(rng.randint(-16, 12) for i in range(4))
            d = decide(c, scores, {})
            # Independent reference reduces nominations by outcome, then ranks.
            best = {s: max(v for t, v in zip(x, scores) if s == t) for s in set(x) if s is not None}
            values = sorted(best.values(), reverse=True)
            self.assertEqual(best[x[d.choice]], values[0])
            if x[0] is not None and best[x[0]] == values[0]:
                self.assertEqual(d.choice, 0)
            self.assertEqual(d.gap, values[0]-values[1] if len(values) > 1 else 0)
            mode = rng.choice(("pabf", "pa", "pf", "pab", "relative", "tournament", "cascade", "veto"))
            spec = dict(mode=mode)
            row = scores[:fields(spec)]
            d = decide(c, row, spec)
            end = x[d.choice]
            self.assertTrue(end in legal or end == F)
            writes = {}
            for future in legal + [F]:
                reached = min(future, end, legal[-1])
                taken = reached == future
                e = labels(x, reached, taken, legal[-1])
                dv = delta(c, d, e, spec)
                self.assertEqual(len(dv), fields(spec))
                self.assertTrue(all(abs(v) <= 1 for v in dv))
                self.assertEqual(writes.setdefault((reached, taken), dv), dv)
                for claim, grade in zip(x, e):
                    if grade is not None:
                        self.assertEqual(grade, claim == future)
