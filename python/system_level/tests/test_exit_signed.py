"""Signed Exit TAGE. Outcome evidence ends at the deciding BTQ record."""
from collections import Counter
from contextlib import redirect_stdout
from io import StringIO
from itertools import product
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from system_level.__main__ import main
from system_level.config import configure, load_config, variant_config, RECORD_DEPTHS
from system_level.frontend import Bundle, PredictorSet
from system_level.predictor_hardware import hardware_estimate
from system_level.tests.test_exit_packed import ADAPT, SELECT, put, decide, value
from system_level.tests.test_independent import I, machine
from system_level.tests.test_version_b import START, INTERIOR, train

MODES = ("prefix_nt", "bundle_nt", "slot_nt")
CONFIG = Path(__file__).parents[1] / "config"


def settings(mode="prefix_nt", ways=1, divide=1, pc="fetch_start", policy="longest", adapt="conservative"):
    predictor = dict(type="tage_exit", pc_mode=pc, ways=ways, policy=policy, retarget_policy=adapt)
    if mode:
        predictor["nt_mode"] = mode
    profile = dict(name="signed", predictor=predictor, sets=[n // divide for n in RECORD_DEPTHS])
    return configure(dict(architectures=dict(enabled=["normal_ooo"]), frontends=["branch_prediction"],
                          branch_prediction=dict(profiles=[profile])))


def table(*args, **kw):
    cfg = settings(*args, **kw)
    f = variant_config(cfg, cfg["architectures"]["enabled"][0])["frontend"]
    return PredictorSet(f, 42, "test").tage


def lookup(t, slots=(1, 3, 7), taken=(1, 3, 7), pc=START, stats=None):
    bim = {slot: (slot in taken, None) for slot in slots}
    return t.predict_exit(t.read_rows(pc, 0, 300), bim, stats if stats is not None else Counter())


def request(mode, base=START, slots=(1, 3, 7), jump=None):
    code = []
    for i in range(8):
        pc = base + 4*i
        if i == jump:
            code.append(I("jump", pc=pc, static_target=base+64, next_pc=base+64, taken=True))
        elif i in slots:
            code.append(I("branch", pc=pc, static_target=base+64, next_pc=pc+4, taken=False))
        else:
            code.append(I("alu", pc=pc, next_pc=pc+4))
    cfg = settings(mode)
    fe = machine(code, cfg["architectures"]["enabled"][0], config=cfg).frontend
    bim = fe.predictors.tage_base
    for slot in slots:
        bim.table.set(bim.index(base+4*slot), 3)
    return fe


def deliver(fe, pc, seq=1):
    b = Bundle(seq, pc, 300, fe.slots(pc), 0, entered=300)
    b.lookup = fe.direction_lookup(b, 0)
    fe.finalize(b, 302)
    return b


class SignedExit(TestCase):
    def test_modes_and_cli(self):
        path = CONFIG / "exit-nt-modes.yaml"
        cfg = load_config(path)
        archs = cfg["architectures"]["enabled"]
        self.assertEqual(len(set(archs)), 12)
        for arch, (mode, ways) in zip(archs, product(("taken_only", *MODES), (1, 2, 4)), strict=True):
            t = variant_config(cfg, arch)["frontend"]["tage"]
            self.assertEqual((t["exit_tage_nt_mode"], t["exit_tage_ways"]), (mode, ways))
            self.assertEqual([b["entries"] for b in t["tables"]], RECORD_DEPTHS)
        out = StringIO()
        with patch("sys.argv", ["sim", "--dry-run", "--config", str(path)]), redirect_stdout(out):
            main()
        self.assertIn("Jobs 12", out.getvalue())
        self.assertEqual(settings(None), settings("taken_only"))
        with self.assertRaisesRegex(ValueError, "nt_mode"):
            settings("negative")

    def test_storage(self):
        for mode, (ways, divisor, bits) in product(MODES, [(1, 1, 21504), (2, 2, 21504),
                                                           (4, 4, 21504), (2, 1, 38912)]):
            cfg = settings(mode, ways, divisor)
            resolved = variant_config(cfg, cfg["architectures"]["enabled"][0])
            hw = hardware_estimate(resolved)
            self.assertEqual(hw["layouts"]["selected"]["groups"]["direction"]["sram_bits"], bits)
            self.assertEqual(hw["btq"]["record_snapshot_bits"], 133 if divisor == ways else 139)

    def test_matmult_cold_and_recovery(self):
        base = 0x103c0
        for mode in MODES:
            fe = request(mode, base, (3, 7))
            t = fe.predictors.tage
            b = deliver(fe, base)
            self.assertEqual((b.exit, len(b.fetched)), (3, 4))
            self.assertEqual(list(b.lookup), [0x103cc, 0x103dc])
            branch = b.fetched[3]
            self.assertTrue(branch.mispredict)
            self.assertEqual(fe.corrected_bits(branch, False), (1, 0))
            self.assertEqual(branch.meta["tage"]["last_slot"], 7)
            fe.btq.allocate(1, 0, 3, branch, 303)
            fe.btq.resolve(1, 304, False, base+64, False)
            fe.pc, fe.history = base+16, 37
            fe.train(305)
            self.assertEqual(sum(t.valid), 0)
            fe.btq.confirm(1, 306)
            fe.btq.advance(2, 307)
            for cycle in (308, 309):
                fe.train(cycle)
                t.age(cycle, fe.stats.counts)
            self.assertEqual(fe.stats.counts["tage_training_operations"], 1)
            self.assertEqual(fe.stats.counts["exit_negative_allocations"], int(mode != "bundle_nt"))
            fe.history = 0
            repeated = deliver(fe, base, 2)
            m = repeated.lookup[0x103cc][1]["tage"]
            if mode == "bundle_nt":
                self.assertIsNone(m["provider"])
                self.assertEqual(repeated.exit, 3)
                continue
            self.assertEqual(repeated.exit, 7)
            self.assertEqual(repeated.bits, (2, 1))
            self.assertEqual(m["provider"], 0)
            self.assertEqual(m["saved"][0][0].slot, 3)
            self.assertEqual(m["saved"][0][1:], (-1, 0))
            self.assertEqual(m["alternate_exit"], 3)
            self.assertEqual(m["locations"][0][0][0], (base >> 2) & 127)

    def test_cold_single_and_sign_reversal(self):
        for mode in MODES:
            t = table(mode)
            stats = Counter()
            m = lookup(t, (3,))
            decide(t, m, 3, False, stats)
            self.assertEqual(value(t, 0), (3, -1, 0))
            m = lookup(t, (3,))
            self.assertIsNone(m["winner"])
            decide(t, m, 3, True, stats)
            self.assertEqual(value(t, 0), (3, 0, 0))
            self.assertEqual(lookup(t, (3,), ())["winner"], 3)
            self.assertEqual(stats["tage_allocations"], 1)
            self.assertEqual(stats["exit_retargets_exhaustion"], 1)

    def test_modes_and_boundary(self):
        for mode, anchor, expected in [("prefix_nt", 3, 7), ("slot_nt", 3, 1), ("bundle_nt", 7, None)]:
            fe = request(mode)
            put(fe.predictors.tage, 5, anchor, -1)
            self.assertEqual(deliver(fe, START).exit, expected)
        for mode, anchor in [("prefix_nt", 3), ("bundle_nt", 7)]:
            fe = request(mode, jump=5)
            put(fe.predictors.tage, 5, anchor, -2)
            b = deliver(fe, START)
            self.assertEqual((b.exit, b.next_pc, b.bits), (5, START+64, (2, 0)))
            self.assertEqual(list(b.lookup), [START+4, START+12])

    def test_all_policies_and_keys(self):
        for mode, ways, pc, select, adapt in product(MODES, (1, 2, 4), ("bundle", "fetch_start"), SELECT, ADAPT):
            t = table(mode, ways, pc=pc, policy=select, adapt=adapt)
            put(t, 5, 7, 2, pc=INTERIOR)
            put(t, 4, 5, -4, pc=INTERIOR)
            put(t, 3, 5, 1, pc=INTERIOR)
            m = lookup(t, (5, 7), pc=INTERIOR)
            self.assertEqual(m["provider"], 4 if select == "confidence" else 5)
            self.assertEqual(m["locations"][5][0][0], 5 if pc == "fetch_start" else 0)
            self.assertEqual(lookup(t, (7,), pc=INTERIOR)["provider"],
                             4 if select == "confidence" and mode == "bundle_nt" else 5)

    def test_retarget_pre_update_u_and_saturation(self):
        for policy in ADAPT:
            t = table(adapt=policy)
            for u, c in product(range(4), range(-4, 4)):
                put(t, 5, 3, c, u)
                stats = Counter()
                if c >= 0:
                    decide(t, lookup(t, (3,), ()), 3, False, stats)
                else:
                    decide(t, lookup(t, (3,)), 3, True, stats)
                switch = c in (-1, 0) or (u == 0 and (policy == "aggressive" or
                                                      (policy == "balanced" and c in (-2, 1))))
                weak = -1 if c >= 0 else 0
                weakened = c-1 if c >= 0 else c+1
                self.assertEqual(value(t), (3, weak if switch else weakened, max(0, u-1)))
                self.assertEqual(stats["exit_retargets"], int(switch))
                self.assertEqual(stats["exit_retargets_exhaustion"], int(c in (-1, 0)))
                put(t, 5, 3, c, u)
                decide(t, lookup(t, (3,), (3,) if c < 0 else ()), 3, c >= 0, Counter())
                self.assertEqual(value(t), (3, min(3, c+1) if c >= 0 else max(-4, c-1), min(3, u+1)))

    def test_zero_allocation_and_confidence_pairs(self):
        for mode in MODES:
            t = table(mode, policy="confidence")
            m = lookup(t, (3,), ())
            self.assertEqual(t.training_banks(dict(m, slot=3, prediction=False), True), {0})
            decide(t, m, 3, True, Counter())
            self.assertEqual(value(t, 0), (3, 0, 0))
            self.assertEqual(t.valid[0], 1)
            self.assertEqual(lookup(t, (3,), ())["winner"], 3)
            for level, (positive, negative) in enumerate(((0, -1), (1, -2), (2, -3), (3, -4)), 1):
                for longer, shorter in ((positive, negative), (negative, positive)):
                    put(t, 5, 3, longer)
                    put(t, 4, 3, shorter)
                    stats = Counter()
                    answer = lookup(t, (3,), (), stats=stats)
                    self.assertEqual(answer["provider"], 5)
                    self.assertEqual(answer["winner"], 3 if longer >= 0 else None)
                    self.assertEqual(stats[f"exit_confidence_{level}"], 1)

    def test_four_steps_each_direction_and_delayed_zero_forwarding(self):
        t = table()
        put(t, 5, 3, 3)
        stats = Counter()
        for taken, sequence in [(False, (2, 1, 0, -1)), (True, (0, 1, 2, 3))]:
            for expected in sequence:
                decide(t, lookup(t, (3,)), 3, taken, stats)
                self.assertEqual(value(t)[1], expected)
                self.assertEqual(t.valid[5], 1)
        self.assertEqual(stats["exit_retargets_exhaustion"], 2)
        self.assertEqual(stats["exit_invalidations"], 0)
        put(t, 5, 3, 1)
        old = lookup(t, (3,))
        decide(t, old, 3, False, stats)
        self.assertEqual(t.recent.banks[5][0, 0].counter, 0)
        decide(t, old, 3, True, stats)
        self.assertEqual(value(t)[1], 1)

    def test_scoped_feedback_and_unknown(self):
        t = table()
        put(t, 0, 3, -1)
        stats = Counter()
        m = lookup(t)
        for s in (1, 3, 7):
            decide(t, m, s, False, stats)
        self.assertEqual(stats["tage_training_operations"], 1)
        self.assertEqual(value(t, 0), (3, -2, 1))  # Suppressing 1 was right even though 7 missed.
        self.assertEqual(value(t, 1), (7, -1, 0))
        decide(t, lookup(t, taken=(7,)), 7, True, stats)
        self.assertEqual(value(t, 1), (7, 0, 0))
        put(t, 5, 3, -1, 2)
        m = lookup(t)
        self.assertEqual(m["alternate_exit"], 7)
        decide(t, m, 1, True, stats)
        self.assertEqual(value(t), (1, 0, 2))  # Both tagged predictions missed slot 1.
        t = table("slot_nt")
        put(t, 5, 3, -2, 1)
        decide(t, lookup(t), 1, False, stats)
        self.assertEqual(value(t), (3, -2, 1))
        self.assertEqual(stats["exit_unknown_provider"], 1)
        t = table("bundle_nt")
        m = lookup(t, (3,))
        del m["last_slot"]
        decide(t, m, 3, False, stats)
        self.assertEqual(sum(t.valid), 0)
        put(t, 5, 3, 1, 3)
        decide(t, lookup(t), 3, False, stats)
        self.assertEqual(value(t), (3, 0, 3))
        decide(t, lookup(t), 3, False, stats)
        self.assertIsNone(value(t))
        self.assertTrue(t.recent.banks[5][0, 0].invalidates_exit)

    def test_sign_stale_and_way_mask(self):
        for ways in (1, 2, 4):
            t = table(ways=ways)
            for i in range(ways):
                put(t, 5, 3, -2 if i else 0, 2 if i else 1, i, START+i*512)
            old = lookup(t, (3,), ())
            pending = t.prepare_training(old, Counter())
            t.storage = [Mock(wraps=bank) for bank in t.storage]
            held = t.read_rows(START, 0, 300)
            self.assertEqual([bank.get.call_count for bank in t.storage], [1]*6)
            t.storage = [bank._mock_wraps for bank in t.storage]
            stats = Counter()
            decide(t, old, 3, False, stats)
            self.assertEqual(held[5][2].counter, 0)
            self.assertEqual(value(t), (3, -1, 0))
            train(t, dict(old, prediction=True, slot=3), True, stats, pending)
            self.assertEqual(stats["tage_training_suppressed_provider_updates"], 1)
            self.assertEqual(value(t), (3, -1, 0))
            for i in range(1, ways):
                self.assertEqual(value(t, way=i), (3, -2, 2))
                self.assertIsNone(lookup(t, (3,), pc=START+i*512)["winner"])
            self.assertEqual(t.valid[5], ways)

    def test_protected_negative_ways_and_forwarded_magnitude(self):
        for ways in (1, 2, 4):
            t = table(ways=ways, adapt="balanced")
            for bank in range(6):
                for way in range(ways):
                    put(t, bank, 3, -2, 3, way, START+1024*(way+1))
            stats = Counter()
            decide(t, lookup(t), 1, False, stats)
            self.assertEqual(stats["exit_blocked_allocations"], 1)
            self.assertEqual(stats["exit_negative_allocations"], 0)
            self.assertEqual(t.valid, [ways]*6)
            put(t, 5, 3, -2, 0)
            old = lookup(t, (3,), ())
            decide(t, old, 3, False, stats)
            # Forwarded -3 is outside the balanced threshold, despite saved -2.
            decide(t, old, 3, True, stats)
            self.assertEqual(value(t), (3, -2, 0))

    def test_confirmed_prefix_and_discarded_decider(self):
        for discarded in (False, True):
            fe = request("bundle_nt")
            bim = fe.predictors.tage_base
            for i in (1, 3):
                bim.table.set(bim.index(START+4*i), 0)
            b = deliver(fe, START)
            self.assertEqual(b.exit, 7)
            for i in (1, 3, 7):
                fe.btq.allocate(i, 0, i, b.fetched[i], 303)
                fe.btq.resolve(i, 304, False, START+64, False)
            fe.btq.confirm(3, 305)
            if discarded:
                fe.btq.flush_younger(3)
            else:
                fe.btq.confirm(7, 305)
            fe.btq.confirm(1, 306)
            fe.btq.advance(8, 307)
            for cycle in range(308, 313):
                fe.train(cycle)
                fe.predictors.tage.age(cycle, fe.stats.counts)
            self.assertEqual(fe.stats.counts["tage_training_operations"], int(not discarded))
            if discarded:
                self.assertEqual(sum(fe.predictors.tage.valid), 0)
            else:
                self.assertEqual(value(fe.predictors.tage, 0), (7, -1, 0))

    def test_interleaved_original_request_identity(self):
        fe = request("prefix_nt", slots=(3,))
        t = fe.predictors.tage
        put(t, 5, 3, 0)
        for seq in (1, 2):
            fe.history = 0
            b = deliver(fe, START, seq)
            fe.btq.allocate(seq, 0, 3, b.fetched[3], 303)
            fe.btq.resolve(seq, 304, False, START+64, False)
        for seq in (2, 1):
            fe.btq.confirm(seq, 305)
        fe.btq.advance(3, 306)
        for cycle in (307, 308):
            fe.train(cycle)
            t.age(cycle, fe.stats.counts)
        self.assertEqual(value(t), (3, -1, 0))
        self.assertEqual(fe.stats.counts["tage_training_suppressed_provider_updates"], 1)
        self.assertEqual(fe.stats.counts["exit_negative_retargets"], 1)
