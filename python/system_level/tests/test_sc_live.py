"""Confirmed-stream RF training, including dropped and squashed requests."""

from collections import Counter, defaultdict, deque
from dataclasses import fields
from random import Random
from types import SimpleNamespace
from unittest import TestCase

from system_level.config import configure, variant_config
from system_level.native_study import options
from system_level.sc_live import Confirmed, Leading, Request, observe
from system_level.simulator import Simulator
from system_level.tests.test_exit_packed import put, value
from system_level.tests.test_frontend import bne, execute, jal
from system_level.tests.test_version_b import START
from system_level.training_study import frontend
from system_level.workload import sample_timing


def configuration(mode, name="dual", capacity=16, correct=False, gaps=False):
    raw, profiles = options()
    p = profiles[name]
    if mode in ("first", "firstbound", "ends"):
        p["predictor"]["experiment"] = {"live": mode}
        mode = "context"
    if gaps:
        p["predictor"].setdefault("experiment", {})["gaps"] = True
    p["predictor"]["training"]["visibility"] = mode
    if correct:
        p["predictor"]["corrector"] = dict(history=[0, 4, 12, 28], rows=16, bits=4,
                                            storage="rf", partition="sign", adaptive=True)
    raw["branch_prediction"]["profiles"] = [p]
    raw["frontend"]["btq"]["capacity"] = capacity
    cfg = configure(raw)
    return cfg, cfg["architectures"]["enabled"][0]


def hardware(mode="strict", name="dual", gaps=False):
    config, arch = configuration(mode, name, gaps=gaps)
    fe = frontend(variant_config(config, arch))
    return fe.live_learner, fe.predictors.tage_base


def control(pc=START, taken=True, target=START, kind="branch"):
    s = SimpleNamespace(pc=pc, cfi=kind)
    return SimpleNamespace(fetched=SimpleNamespace(static=s), resolution=(taken, target))


def trace(mode, poison, correct=False, gaps=False):
    cfg, arch = configuration(mode, correct=correct, gaps=gaps)
    code = {START: bne(1, 2, 16), START+4: bne(1, 2, 12),
            START+12: bne(1, 2, -12), START+16: jal(0, -16)}
    p = execute(code, START, [False, False, True, False, True, True, True, False]*85, 680)
    sim = Simulator(arch, cfg, p, sample_timing(p, cfg, 42), seed=42)
    fe = sim.frontend
    t, bim = fe.predictors.tage, fe.predictors.tage_base
    writes = []
    tag_write, base_write, train = t._tagged_write, bim.table.set, fe.train_client

    def tagged(w, *a, **kw):
        writes.append((sim.cycle, w))
        return tag_write(w, *a, **kw)

    def counter(index, value):
        writes.append((sim.cycle, index, value))
        return base_write(index, value)

    def sanitized(entry, cycle, client):
        if client != "tage":
            return train(entry, cycle, client)
        # Strip predictions and diagnostics at the service port. For the
        # predecode variants retain only the inputs to their static markers.
        old = entry.fetched
        try:
            entry.fetched = SimpleNamespace(static=old.static)
            if fe.live_learner.context:
                source = entry.fetched.source = SimpleNamespace(slots=old.source.slots)
                if not fe.live_learner.first:
                    source.pc = old.source.pc
            return train(entry, cycle, client)
        finally:
            entry.fetched = old

    t._tagged_write, bim.table.set = tagged, counter
    if t.sc:
        live_train = t.sc.live_train

        def corrected(*args):
            live_train(*args)
            writes.append((sim.cycle, tuple(tuple(table) for table in t.sc.values), t.sc.gate, t.sc.adjust))

        t.sc.live_train = corrected
    if poison:
        fe.train_client = sanitized
    else:
        observe(fe)
    result = sim.run()
    rf = fe.live_learner
    state = rf.previous, rf.published, rf.mode, rf.skip, rf.pending, tuple(rf.markers)
    return result["counts"], (writes, t.storage, bim.table.values, t.allocation_mask, result["cycles"], state)


class LiveRF(TestCase):
    def test_allowlist_and_poisoned_training(self):
        self.assertEqual([f.name for f in fields(Confirmed)], ["pc", "taken", "ready", "branches"])
        normal, reference = trace("strict", False)
        poisoned, state = trace("strict", True)
        self.assertEqual(reference, state)
        self.assertGreater(normal["btq_dropped_correct_path"], 0)
        self.assertGreater(normal["rf_skipped"], 0)
        self.assertEqual(normal["rf_history_errors"], 0)
        self.assertGreater(normal["rf_reconstructed"], 256)
        self.assertEqual(normal["rf_reconstructed"], poisoned["rf_events"])

    def test_context_matches_recovered_requests(self):
        for mode in ("context", "first", "firstbound", "ends"):
            counts, _ = trace(mode, False)
            self.assertGreater(counts["btq_dropped_correct_path"], 0)
            self.assertEqual(counts["rf_start_changes"], 0)
            self.assertEqual(counts["rf_history_errors"], 0)
            self.assertGreater(counts["rf_reconstructed"], 256)

    def test_leading_distinguishes_same_request_from_recovery(self):
        self.assertEqual([f.name for f in fields(Leading)], ["first"])
        for recovered in (False, True):
            rf, base = hardware("first")
            self.assertTrue(rf.first)
            rf.commit()
            rf.publish((1, 1))
            rf.retire(control(target=START+4))
            rf.publish((2, 1))
            rf.commit()
            rf.commit()
            keys, stats = [], Counter()
            rf.tage.sc = SimpleNamespace(project=False, live_train=lambda *args: keys.append(args[:4]))
            for slot, taken, head, ready in ((3, False, True, 2), (6, True, recovered, 1)):
                pc = START + 4*slot
                rf.service(base, Confirmed(pc, taken, ready, ready), stats, defaultdict(Counter), Leading(head))
                rf.retire(control(pc, taken))
                rf.tage.age(12+slot, stats)
            second = (START+16, 2) if recovered else (START+4, 1)
            self.assertEqual(keys, [(START+4, 1, 3, False), (*second, 6, True)])

    def test_sc_no_prediction_payload(self):
        for mode in ("strict", "firstbound", "ends", "context"):
            normal, reference = trace(mode, False, True)
            poisoned, state = trace(mode, True, True)
            self.assertEqual(reference, state)
            self.assertEqual(normal["rf_reconstructed"], poisoned["sc_live_service"])
            self.assertGreater(normal["sc_writes"], 0)

    def test_replaced_provider_gets_no_historical_credit(self):
        for reinstall in (False, True):
            rf, base = hardware()
            rf.commit()
            rf.retire(control(kind="jal"))
            t = rf.tage
            put(t, 4, 3, 2, 1)
            put(t, 5, 6, 2, 1)
            lookup = t.read_rows(START, 0, 501)
            self.assertEqual(lookup[5][2].tag.slot, 6)
            self.assertFalse(t.guards)
            put(t, 5, 3, 2, 3, pc=START+512)
            if reinstall:
                put(t, 5, 3, 1, 1)
            base.table.set(base.index(START+12), 0)
            rf.publish((1, 1))
            rf.commit()
            rf.service(base, Confirmed(START+12, True, 1, 1), Counter(), defaultdict(Counter))
            # A different tag is untouched. A same-tag reinstall can learn
            # the example as the new correct provider, with correct alternate.
            self.assertEqual(value(t), (3, 2, 1 if reinstall else 3))
            self.assertEqual(value(t, 4), (3, 2, 1) if reinstall else (3, 3, 2))

    def test_consecutive_writes_read_old_prediction_current_operands(self):
        rf, base = hardware("context")
        t = rf.tage
        put(t, 5, 7, -1, 1)
        pc = START+28
        base.table.set(base.index(pc), 3)
        rf.publish((4, 0))
        for _ in range(4):
            rf.commit()
        for n in range(4, 0, -1):
            before = t.read_rows(START, 0, 510-n)[5][2]
            rf.service(base, Confirmed(pc, False, n, n), Counter(), defaultdict(Counter), Request(0, True))
            rf.retire(control(pc, False))
            self.assertEqual(before.counter, max(-4, n-5))
            self.assertEqual(value(t), (7, max(-4, n-6), min(3, 6-n)))
            self.assertEqual(base.table.get(base.index(pc)), max(0, n-2))
            t.age(510-n, Counter())

    def test_unreached_later_exit_is_wrong_on_earlier_taken(self):
        for mode in ("strict", "context"):
            rf, base = hardware(mode)
            # A preceding confirmed jump proves an aligned fetch start.
            rf.commit()
            rf.retire(control(kind="jal"))
            put(rf.tage, 5, 6, 2, 2)
            rf.publish((1, 1))
            rf.commit()
            rf.service(base, Confirmed(START+4, True, 1, 1), Counter(), defaultdict(Counter),
                       Request(0, False) if rf.context else None)
            self.assertEqual(value(rf.tage), (6, 1, 1))

    def test_no_inferred_fallthrough(self):
        for mode in ("strict", "context"):
            rf, base = hardware(mode)
            rf.commit()
            rf.retire(control(kind="jal"))
            rf.publish((1, 0))
            rf.commit()
            rf.service(base, Confirmed(START+12, False, 1, 1), Counter(), defaultdict(Counter),
                       Request(0, False) if rf.context else None)
            self.assertEqual(value(rf.tage, 0), (3, -1, 0))

    def test_ambiguous_same_line_restarts_at_branch(self):
        rf, base = hardware()
        rf.commit()
        rf.retire(control(pc=START+4, taken=False))
        rf.commit()
        rf.publish((1, 0))
        rf.service(base, Confirmed(START+12, False, 1, 1), Counter(), defaultdict(Counter))
        bank = rf.tage.storage[0]
        self.assertIn(3, bank)
        self.assertNotIn(0, bank)

    def test_no_double_count_for_reached_prefix(self):
        rf, base = hardware("context")
        stats = Counter()
        rf.publish((2, 1))
        rf.commit()
        rf.commit()
        for slot, taken, ready in ((1, False, 2), (3, True, 1)):
            pc = START + slot*4
            rf.service(base, Confirmed(pc, taken, ready, ready), stats, defaultdict(Counter), Request(0, taken))
            rf.retire(control(pc, taken))
        self.assertEqual(stats["rf_already_graded"], 1)
        self.assertEqual(stats["tage_training_operations"], 1)
        self.assertEqual(stats["live_bim_updates"], 2)

    def test_local_bound_on_incomplete_request(self):
        for rule, expected in (("normal", (1, -2, 0)), ("bounds", (1, -3, 1))):
            rf, base = hardware()
            rf.tage.experiment["live"] = rule
            put(rf.tage, 0, 1, -2)
            rf.commit()
            rf.retire(control(kind="jal"))
            rf.publish((1, 0))
            rf.commit()
            rf.service(base, Confirmed(START+4, False, 1, 1), Counter(), defaultdict(Counter))
            self.assertEqual(value(rf.tage, 0), expected)

    def test_exception_after_earlier_grade(self):
        rf, base = hardware("context")
        rf.tage.experiment["live"] = "suffix"
        base.table.set(base.index(START+12), 0)
        stats = Counter()
        rf.publish((2, 1))
        rf.commit()
        rf.commit()
        rf.service(base, Confirmed(START+4, False, 2, 2), stats, defaultdict(Counter), Request(0, False))
        rf.retire(control(START+4, False))
        rf.tage.age(10, stats)
        rf.service(base, Confirmed(START+12, True, 1, 1), stats, defaultdict(Counter), Request(0, True))
        self.assertEqual(stats["rf_extra_suffix"], 1)
        self.assertEqual(stats["tage_training_provider_updates"], 0)
        self.assertEqual(value(rf.tage, 0), (1, -1, 0))
        self.assertEqual(value(rf.tage, 3), (3, 0, 0))  # service LFSR selects H16

    def test_three_distinct_writes(self):
        rf, base = hardware("context")
        rf.tage.experiment["live"] = "alt"
        put(rf.tage, 0, 3, 2, 2)
        put(rf.tage, 1, 3, 2)
        stats = Counter()
        rf.publish((1, 0))
        rf.commit()
        rf.service(base, Confirmed(START+12, False, 1, 1), stats, defaultdict(Counter), Request(0, False))
        self.assertEqual(stats["exit_alt_updates"], 1)
        self.assertEqual(value(rf.tage, 0), (3, 1, 2))
        self.assertEqual(value(rf.tage, 1), (3, 1, 0))
        self.assertEqual(len(rf.tage.busy), 3)

    def test_missing_outcomes_and_new_history_after_wrap(self):
        rf, base = hardware("strict", "small_long")
        random = Random(87)
        stats = Counter()
        history = 0
        for _ in range(420):
            bit = random.getrandbits(1)
            rf.publish((1, bit))
            rf.commit()
            history = (history << 1) | bit
        self.assertEqual(rf.pending, 17)
        self.assertEqual(rf.published, history & ((1 << 80)-1))
        for n in range(16, 0, -1):
            rf.service(base, Confirmed(START, False, n, n), stats, defaultdict(Counter))
            rf.retire(control())
        self.assertEqual(stats["rf_skipped"], 16)
        self.assertFalse(any(rf.tage.valid))
        self.assertEqual(stats["live_bim_updates"], 16)
        rf.publish((1, 1))
        rf.commit()
        starts = []
        rf.tage.sc = SimpleNamespace(project=False, live_train=lambda *args: starts.append(args[:4]))
        rf.service(base, Confirmed(START+4, True, 1, 1), stats, defaultdict(Counter))
        # Missing predecessor also invalidates inference from its target.
        self.assertEqual(starts, [(START+4, history & ((1 << 64)-1), 1, True)])

    def test_missing_first_nt_of_new_request(self):
        rf, base = hardware("context")
        stats = Counter()
        # An old T survived. The first two NTs of another request dropped.
        # That request's final NT arrives after the old BTQ backlog drains.
        rf.publish((3, 4))
        for _ in range(3):
            rf.commit()
        rf.service(base, Confirmed(START, True, 1, 1), stats, {}, Request(0, True))
        rf.retire(control())
        rf.publish((1, 0))
        rf.commit()
        pc = START+32+6*4
        rf.service(base, Confirmed(pc, False, 1, 1), stats, {}, Request(0, True))
        rf.retire(control(pc, False))
        self.assertEqual(stats["rf_skipped"], 2)
        self.assertEqual(stats["live_tag_reads"], 0)
        rf.publish((1, 1))
        rf.commit()
        samples = []
        rf.tage.sc = SimpleNamespace(project=False, live_train=lambda *args: samples.append(args[:4]))
        rf.service(base, Confirmed(START+64, True, 1, 1), stats, defaultdict(Counter), Request(0, True))
        self.assertEqual(samples, [(START+64, 8, 0, True)])

    def test_poisoned_training_with_gap_tracking(self):
        normal, reference = trace("strict", False, True, gaps=True)
        _, state = trace("strict", True, True, gaps=True)
        self.assertEqual(reference, state)
        self.assertEqual(normal["rf_history_errors"], 0)
        # Cold scrub drops more than 16 contributions in this burst.
        self.assertGreater(normal["btq_dropped_correct_path"], 16)
        self.assertGreater(normal["rf_skipped"], 0)

    def test_bounded_gap_markers(self):
        rf, base = hardware("strict", gaps=True)
        self.assertEqual(rf.width, 96)
        # T retained, NT and jump dropped, T retained, T dropped.
        rf.publish((4, 0b1011))
        for n, branch in ((1, True), (1, True), (1, False), (2, True), (2, True)):
            rf.commit(n, branch)
        self.assertEqual(rf.markers, [(1, 1), (2, 1)])
        checks = []
        rf.tage.sc = SimpleNamespace(project=False, live_train=lambda *args: checks.append(args[:4]))
        for n in (2, 1):
            rf.service(base, Confirmed(START, True, n, n), Counter(), defaultdict(Counter))
            rf.retire(control())
            rf.tage.age(n, Counter())
        self.assertEqual(checks, [(START, 0, 0, True), (START, 2, 0, True)])
        self.assertEqual(rf.markers, [])
        for n in (1, 2, 3):
            rf.commit(n, True)
            rf.commit(n, True)
        self.assertEqual((rf.skip, rf.markers), (3, []))
        for _ in range(17):
            rf.commit(3, True)
        self.assertEqual((rf.skip, rf.markers), (3, []))
        rf.publish((65, 0))
        self.assertEqual(rf.pending, 17)
        rf.service(base, Confirmed(START, False, 3, 3), Counter(), {})
        self.assertEqual((rf.pending, rf.skip), (3, 3))

    def test_random_delayed_spans_with_drops(self):
        baseline = self.random_spans(False)
        tracked = self.random_spans(True)
        self.assertGreater(tracked["rf_gap_aligned"], 0)
        self.assertLess(tracked["rf_skipped"], baseline["rf_skipped"])

    def random_spans(self, gaps):
        rf, base = hardware("context", gaps=gaps)
        stats, histograms = Counter(), defaultdict(Counter)
        rng, queue, history = Random(371), deque(), 0
        checks = []
        rf.tage.sc = SimpleNamespace(project=False, live_train=lambda *args: checks.append(args[:4]))

        def drain():
            start, original, pc, taken, last = queue[0]
            branches = sum(last is not None for _, _, _, _, last in queue)
            if last is not None:
                e = Confirmed(pc, taken, len(queue), branches)
                rf.service(base, e, stats, histograms, Request(start >> 2 & 7, last))
                if checks:
                    self.assertEqual(checks.pop(), (start, original, pc >> 2 & 7, taken))
                rf.tage.age(stats["live_bim_updates"], stats)
            rf.retire(control(pc, taken, kind="jal" if last is None else "branch"))
            queue.popleft()

        for i in range(270):
            line = START + 32*(i % 9)
            start = rng.randrange(5)
            slots = sorted(rng.sample(range(start, 8), rng.randrange(1, 5)))
            original, bits, length = history, 0, 0
            for slot in slots:
                taken = rng.randrange(4) == 0
                pc = line + 4*slot
                if len(queue) < 16 and rng.randrange(18):
                    queue.append((line+4*start, original, pc, taken, slot == slots[-1]))
                rf.commit(len(queue), True)
                bits, length = (bits << 1) | taken, length + 1
                if taken or not rng.randrange(6):
                    break
            rf.publish((length, bits))
            history = ((history << length) | bits) & ((1 << 64)-1)
            if rng.randrange(5) == 0:
                if len(queue) < 16 and rng.randrange(8):
                    queue.append((0, 0, pc+4, True, None))
                rf.commit(len(queue), False)
            for _ in range(min(len(queue), rng.randrange(6))):
                drain()
        while queue:
            drain()
        self.assertGreater(stats["rf_events"], 120)
        self.assertGreater(stats["rf_skipped"], 0)
        return stats

    def test_reject_unavailable_fields(self):
        with self.assertRaisesRegex(ValueError, "ordinary BIM"):
            configuration("strict", "dual_agree")
        with self.assertRaisesRegex(ValueError, "16 BTQ"):
            configuration("context", "dual", 32)
        rf, base = hardware()
        with self.assertRaisesRegex(TypeError, "unexpected training"):
            rf.service(base, Confirmed(START, False, 1, 1), Counter(), {}, Request(0, True))

class AmbiguousSuffixTests(TestCase):
    def test_same_line_boundary_does_not_admit_a_guessed_key(self):
        from system_level.sc_profiles import design
        for rule in ("noinstall","isolate"):
            _,spec = design("dual__strict__live"+rule+"__safe__align__pure__rf")
            fe = frontend(spec["config"])
            learner,base = fe.live_learner,fe.predictors.tage_base
            stats = Counter()
            learner.retire(control(START+4,False,None))
            learner.commit()
            learner.publish((1,1))
            pc = START+12
            index = base.index(pc)
            base.table.set(index,1)
            learner.service(base,Confirmed(pc,True,1,1),stats,defaultdict(Counter))
            self.assertFalse(stats["tage_training_allocations"])
            self.assertTrue(stats["rf_isolated"] or stats["rf_no_suffix_install"])
            self.assertEqual(base.table.get(index),2)
            self.assertEqual(stats["sc_live_service"],1)
        with self.assertRaises(ValueError):
            design("dual__context__liveisolate")

