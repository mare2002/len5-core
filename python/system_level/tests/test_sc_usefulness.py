"""Usefulness is awarded once, against the evidence available at a real cutoff."""
from collections import Counter
from functools import lru_cache
from itertools import product
from random import Random
from unittest import TestCase

from system_level.config import configure
from system_level.frontend import Bundle
from system_level.native_study import options
from system_level.statistical import Corrector, claim_grade, usefulness, validate
from system_level.tage_training import TaggedWrite
from system_level.tests.test_exit_packed import put, value
from system_level.tests.test_exit_signed import deliver
from system_level.tests.test_independent import I, machine
from system_level.tests.test_version_b import START, train


SLOTS = (1, 3, 5, 6)
RULES = ("original", "sustain", "raw", "common", "first", "bounds", "exact", "policy")
CORRECTOR = dict(rows=16, history=[0, 4], bits=5, prior=2, gate=2, train=20)


@lru_cache(None)
def settings(name, rule, enabled):
    raw, profiles = options()
    p = profiles[name]
    p["predictor"]["experiment"] = dict(u=rule)
    if enabled:
        p["predictor"]["corrector"] = dict(CORRECTOR)
    raw["branch_prediction"]["profiles"] = [p]
    return configure(raw)


def setup(rule, forces=None, *, name="dual", base=(), jump=None):
    cfg = settings(name, rule, forces is not None)
    code = []
    for slot in range(8):
        pc = START + slot*4
        kind = "jump" if slot == jump else "branch" if slot in SLOTS else "alu"
        code.append(I(kind, pc=pc, static_target=START+64 if kind != "alu" else None,
                      next_pc=START+64 if kind == "jump" else pc+4, taken=kind == "jump"))
    fe = machine(code, cfg["architectures"]["enabled"][0], config=cfg).frontend
    bim, t = fe.predictors.tage_base, fe.predictors.tage
    for slot in SLOTS:
        bim.table.set(bim.index(START+slot*4), 2 if slot in base else 1)
    if forces:
        # Fix only independent SC weights before prediction. No supplied outcomes.
        for table, row in zip(t.sc.values, t.sc.addresses(START, 0)):
            for slot, sign in forces.items():
                table[row*t.sc.width + slot] = 7 if sign else -8
    return fe, t


def worked(rule, p, a, terminal, forces=None, base=()):
    """Exercise production lookup, stop at the first redirect, then serve only reached lanes."""
    fe, t = setup(rule, forces, base=base)
    put(t, 2, *p)
    put(t, 1, *a)
    b = deliver(fe, START)
    counts = Counter()
    seen = []
    for slot in SLOTS:
        predicted, info = b.lookup[START + slot*4]
        m = info["tage"]
        seen.append(slot)
        taken = slot == terminal
        train(t, m, taken, counts)
        t.age(8 + slot, counts)
        if t.sc:
            t.sc.train(m["sc_vote"], taken, counts, 8 + slot)
        if taken or predicted:
            break
    scores = tuple(info["tage"]["sc_vote"].score for _, info in b.lookup.values()) if t.sc else ()
    return dict(raw=m["winner"], alt=m["alternate_exit"], final=m.get("sc_exit", m["winner"]),
                other=m.get("sc_alt"), scores=scores, reached=tuple(seen), result=value(t, 2),
                install=value(t, m["allocation"]) if counts["tage_allocations"] else None,
                counts=counts)


# Label, provider and shorter hit as (slot, signed C, U), true first taken,
# independent SC weights selected by sign, BIM taken positions.
EXAMPLES = (
    ("A", (6, 2, 1), (3, 1, 1), 6, {6: False}, ()),
    ("B", (6, 2, 1), (3, 1, 1), 3, {3: True}, ()),
    ("C", (6, 2, 1), (5, 1, 1), 1, {1: True}, ()),
    ("D", (5, -3, 2), (3, 1, 1), 6, {6: True}, ()),
    ("E", (5, -3, 2), (3, 1, 1), 3, {3: True}, ()),
    ("F", (3, -2, 1), (5, -3, 1), 5, {5: True}, (5, 6)),
    ("G", (3, -2, 1), (5, -3, 1), 6, {6: False}, (5, 6)),
    ("H", (5, -3, 2), (3, 1, 1), 6, {3: True}, (6,)),
    ("I", (6, 2, 1), (5, 1, 1), 6, {3: True}, ()),
    ("J", (7, -2, 1), (3, 1, 1), None, {3: False}, ()),
    ("K", (5, -3, 2), (3, 1, 1), 1, {1: True}, ()),
    ("L", (5, -3, 2), (3, 1, 1), 5, {5: True}, ()),
    ("M", (6, 0, 1), (3, 1, 1), 3, {3: True}, ()),
    ("N", (3, 2, 1), (6, 1, 1), 6, {3: False}, ()),
    ("O", (5, -3, 2), (3, 1, 1), 6, {3: False}, (6,)),
    ("P", (5, -3, 2), (3, -2, 1), 5, {5: True}, (5, 6)),
    ("Q", (6, 2, 1), (3, 1, 1), 5, {5: True}, ()),
    ("R", (5, -3, 0), (3, 1, 1), 6, {6: True}, ()),
    ("S", (6, 0, 1), (3, 1, 1), None, {6: False}, ()),
    ("T", (3, 1, 1), (5, 1, 1), 3, {3: False}, ()),
)


class Usefulness(TestCase):
    def test_truth_from_every_compatible_completion(self):
        claims = list(product(SLOTS, (False, True))) + [(7, False)]
        for slot, taken in product(SLOTS, (False, True)):
            tails = [slot] if taken else [x for x in SLOTS if x > slot] + [None]
            last = slot == SLOTS[-1]
            grades = {}
            for claim in claims:
                end, positive = claim
                outcomes = {t == end if positive else (t is None or t > end) for t in tails}
                grades[claim] = outcomes.pop() if len(outcomes) == 1 else None
                self.assertIs(claim_grade(claim, slot, taken, last), grades[claim])
            for p, a in product(claims, repeat=2):
                m = dict(slot=slot, winner=None, alternate_exit=None, last_slot=SLOTS[-1], peer=a)
                # Raw compares complete claims. Common compares only observed overlapping votes.
                expected = 0 if None in (grades[p], grades[a]) else grades[p] - grades[a]
                self.assertEqual(usefulness("raw", m, p, taken, 0), expected)
                common = 0
                for s in SLOTS:
                    if s <= min(slot, p[0], a[0]):
                        actual = taken and s == slot
                        common += int((p == (s, True)) == actual) - int((a == (s, True)) == actual)
                self.assertEqual(usefulness("common", m, p, taken, 0), common)

    def test_first_disagreement_vs_exact_and_corrected(self):
        exits = (*SLOTS, None)
        for p, a, slot, taken in product(exits, exits, SLOTS, (False, True)):
            m = dict(slot=slot, winner=p, alternate_exit=a, last_slot=SLOTS[-1])
            first = 0
            for s in SLOTS:
                if s <= slot and (s == p) != (s == a):
                    first = 1 if (s == p) == (s == slot and taken) else -1
                    break
            self.assertEqual(usefulness("first", m, None, taken, 0), first)
            y = slot if taken else None
            complete = taken or slot == SLOTS[-1]
            raw = int(p == y) - int(a == y) if complete else 0
            self.assertEqual(usefulness("exact", m, None, taken, 0), raw)
            for cp, ca in product(exits, repeat=2):
                m.update(sc_exit=cp, sc_alt=ca)
                agrees = (p == y) == (cp == y) and (a == y) == (ca == y)
                self.assertEqual(usefulness("policy", m, None, taken, 0), raw if agrees else 0)

    def test_paired_examples_and_real_owner_removal(self):
        for label, p, a, y, forces, base in EXAMPLES:
            with self.subTest(label=label):
                off = worked("policy", p, a, y, None, base)
                on = worked("policy", p, a, y, forces, base)
                self.assertEqual((off["raw"], off["alt"]), (on["raw"], on["alt"]))
                self.assertEqual(off["final"], off["raw"])
                fe, t = setup("policy", forces, base=base)
                put(t, 1, *a)
                removed = deliver(fe, START).lookup[START+4][1]["tage"]
                self.assertEqual(on["other"], removed["sc_exit"])
                for r in (off, on):
                    end = min(s for s in (r["final"], y, 6) if s is not None)
                    self.assertEqual(r["reached"], tuple(s for s in SLOTS if s <= end))
                    self.assertEqual(r["counts"]["tage_training_operations"], 1)
                    self.assertEqual(r["counts"]["tage_replacements"], 0)
                if label in ("H", "I"):
                    self.assertEqual(on["result"], p)
                    self.assertIsNone(on["install"])
                    self.assertEqual(on["counts"]["exit_unknown_provider"], 1)
                if label == "N":
                    self.assertEqual(off["install"], (3, -1, 0))
                    self.assertEqual(on["install"], (6, 0, 0))
                    self.assertEqual(on["scores"], (-10, -20, -6, 6))

    def test_end_to_end_credit_at_variable_scopes(self):
        # Expected U by rule in RULES. F rewards abstention only under raw.
        expected = {"D": (3, 3, 3, 3, 3, 3, 2, 2), "F": (1, 1, 2, 1, 1, 1, 1, 1),
                    "H": (2, 2, 2, 2, 2, 2, 2, 2), "I": (1, 1, 1, 1, 1, 1, 1, 1),
                    "M": (0, 0, 0, 0, 0, 0, 0, 1), "O": (3, 3, 3, 3, 3, 3, 3, 2),
                    "P": (1, 1, 1, 2, 1, 1, 1, 2), "Q": (1, 1, 1, 2, 2, 1, 1, 1),
                    "R": (1, 2, 1, 1, 1, 1, 0, 0)}
        for label, p, a, y, forces, base in EXAMPLES:
            if label in expected:
                results = [worked(rule, p, a, y, forces, base)["result"] for rule in RULES]
                self.assertEqual(tuple(r[2] for r in results), expected[label], label)
                if label in ("M", "R"):
                    self.assertTrue(all(r[:2] == (y, 0) for r in results))

    def test_random_sign_columns_and_lower_merges(self):
        rng = Random(0x5C)
        for _ in range(44):
            n = rng.randrange(1, 6)
            base = tuple(s for s in SLOTS if rng.getrandbits(1))
            entries = [(rng.choice(SLOTS), rng.randrange(-4, 4), rng.randrange(4)) for _ in range(n)]
            sc = Corrector(dict(CORRECTOR, mode=rng.choice(("direction", "error")),
                                partition="sign", integrate=rng.choice(("none", "votes"))))
            for table, row in zip(sc.values, sc.addresses(START, 0)):
                for col in range(sc.width):
                    table[row*sc.width + col] = rng.randrange(-6, 6)
            choices = []
            for banks in (entries, entries[:-1]):
                fe, t = setup("policy", {}, base=base)
                t.sc = sc
                for bank, entry in enumerate(banks):
                    put(t, bank, *entry)
                choices.append(deliver(fe, START).lookup[START+4][1]["tage"])
            original, removed = choices
            self.assertEqual(original["alternate_exit"], removed["winner"])
            self.assertEqual(original["sc_alt"], removed["sc_exit"])

    def test_saturation_and_owners(self):
        self.assertEqual(worked("sustain", (6, 3, 3), (3, 2, 1), 6)["result"], (6, 3, 3))
        self.assertEqual(worked("raw", (5, -4, 0), (3, 1, 1), 3)["result"], (5, -3, 0))
        for stale in (False, True):
            fe, t = setup("raw", {3: False}, base=(6,))
            put(t, 2, 5, -3, 2)
            put(t, 1, 3, 1, 1)
            m = deliver(fe, START).lookup[START+24][1]["tage"]
            counts = Counter()
            pending = t.prepare_training(m, counts)
            put(t, 1, 6, 2, 1)  # Changing the shorter hit cannot change its old prediction.
            if stale:
                put(t, 2, 1, 1, 0, pc=START+1024)
                put(t, 2, 5, -3, 2)
            train(t, m, True, counts, pending)
            self.assertEqual(counts["tage_training_suppressed_provider_updates"], stale)
            self.assertEqual(value(t, 2), (5, -3, 2) if stale else (5, -4, 3))

    def test_bim_substitutes_for_an_absent_shorter_tag(self):
        for rule in RULES:
            fe, t = setup(rule, {3: False}, base=(3, 6))
            put(t, 2, 5, -3, 1)
            m = deliver(fe, START).lookup[START+24][1]["tage"]
            self.assertEqual((m["winner"], m["alternate_exit"]), (6, 3))
            self.assertIsNone(m.get("peer"))
            train(t, m, True, Counter())
            expected = {"sustain": 3, "policy": 1}.get(rule, 2)
            self.assertEqual(value(t, 2), (5, -4, expected), rule)

    def test_full_credit_and_weak_provider_deference(self):
        for weak, winner_u in ((False, (2, 3, 1)), (True, (2, 1, 1))):
            for rule, expected in zip(("raw", "sustain", "policy"), winner_u):
                fe, t = setup(rule, {3: weak}, name="full")
                row, tag = t.location(2, START, 0)
                t._tagged_write(TaggedWrite(2, row, 3, tag, 4 if weak else 6, 1, 3),
                                Counter(), install=True)
                t.age(1, Counter())
                m = deliver(fe, START).lookup[START+12][1]["tage"]
                self.assertEqual(m["used_alt"], weak)
                self.assertTrue(m["sc_vote"].accepted)
                train(t, m, True, Counter())
                entry = t.storage[2][row, 3]
                self.assertEqual((entry.counter, entry.useful), (5 if weak else 7, expected))

    def test_interior_start_and_mandatory_jump(self):
        fe, t = setup("policy", {1: True, 5: True, 6: True}, jump=4)
        start = START + 12
        put(t, 2, 6, 2, 1, pc=start)
        put(t, 1, 1, 1, 1, pc=start)
        b = Bundle(1, start, 300, fe.slots(start), 3, entered=300)
        b.lookup = fe.direction_lookup(b, 0)
        fe.finalize(b, 302)
        self.assertEqual(list(b.lookup), [start])
        self.assertIsNone(b.lookup[start][1]["tage"]["provider"])
        self.assertEqual((b.slots[b.exit].pc, b.next_pc), (START+16, START+64))

    def test_reject_unavailable_credit_inputs(self):
        for vis, rule, scope in (("strict", "raw", "all"), ("context", "policy", "all"),
                                 ("reselect", "exact", "all"), ("snapshot", "policy", "disagree")):
            raw, profiles = options()
            p = profiles["dual"]
            p["predictor"]["training"]["visibility"] = vis
            p["predictor"].update(experiment=dict(u=rule), corrector=dict(CORRECTOR, storage="rf", scope=scope))
            raw["branch_prediction"]["profiles"] = [p]
            with self.assertRaisesRegex(ValueError, "reselection|counterfactual"):
                configure(raw)
        fe, _ = setup("raw")
        noncompact = dict(fe.f, tage=dict(fe.f["tage"], exit_tage_compact_snapshot=False))
        with self.assertRaisesRegex(ValueError, "compact signed prefix"):
            validate(noncompact)
