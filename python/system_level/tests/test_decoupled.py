"""Directed tests for the decoupled LEN5 predictors (gshare_len5, tage_len5) and their global histories.

Every run also exercises the simulator's built-in invariants: history generated once per bundle, the
confirmed history extended only in program order by committed instructions, merged and published blocks
continuing the confirmed history, and block recovery histories matching the branch checkpoints.
"""

from itertools import chain, cycle, repeat
from random import Random
import unittest

from system_level.config import SEPARATE_ARCHITECTURES, configure, variant_config
from system_level.history import NONE, append, attribute, combine
from system_level.image import static
from system_level.predictors import mask
from system_level.simulator import Simulator
from system_level.smt import SMT
from system_level.workload import Timing
from test_frontend import addi, bne, config, execute, jal, jalr, loop_with_call

DIV = (1 << 25) | (12 << 20) | (11 << 15) | (4 << 12) | (10 << 7) | 0x33  # div x10, x11, x12


def outcome_history(program, length: int) -> int:
    """Reference full history: one actual-direction bit per committed conditional branch."""
    history = 0
    for insn in program:
        if static(insn).cfi == "branch":
            history = ((history << 1) | (insn.next_pc != insn.pc + 4)) & mask(length)
    return history


def simulate(program, architecture="basic_block_ooo_commit", latency=None, **frontend):
    cfg = config(**frontend)
    timings = [Timing(latency.get(i.kind, 1) if latency else 1, "", 0, False, 0) for i in program]
    sim = Simulator(architecture, cfg, program, timings, seed=1)
    report = sim.run()
    assert report["committed"] == len(program)
    return sim, report


def random_branches(iterations: int = 120, seed: int = 7):
    """Loop with a data-dependent forward branch: frequent mispredictions and recoveries."""
    code = {0x1000: addi(5, 5), 0x1004: bne(5, 6, 8), 0x1008: addi(7, 7), 0x100c: addi(8, 8), 0x1010: bne(5, 6, -16)}
    rng = Random(seed)
    outcomes = chain.from_iterable((rng.random() < .5, i < iterations - 1) for i in range(iterations))
    return execute(code, 0x1000, outcomes, 5 * iterations)


def aliasing_loop(iterations: int = 150):
    """A branch to pc+4 in the last bundle slot, aliased in a one-entry BIM with taken branches.

    Its early (BIM) direction is taken while GShare learns not taken; the next PC is the same either way,
    so GShare's response changes only the history.
    """
    code = {0x1000: addi(5, 5), 0x1004: addi(7, 7), 0x1008: addi(8, 8), 0x100c: bne(5, 6, 4),
            0x1010: addi(9, 9), 0x1014: bne(5, 6, 8), 0x1018: addi(11, 11), 0x101c: bne(5, 6, -28)}
    return execute(code, 0x1000, cycle([True]), 7 * iterations)


class HistoryAttributionTests(unittest.TestCase):
    def test_bundle_without_conditional_branches_appends_nothing(self):
        for mode in ("per_branch", "per_bundle"):
            self.assertEqual(attribute([None, "jal", None], [False, True, False], mode), [NONE] * 3)

    def test_multiple_not_taken_branches(self):
        kinds = ["branch", None, "branch", "branch"]
        self.assertEqual(attribute(kinds, [False] * 4, "per_branch"), [(1, 0), NONE, (1, 0), (1, 0)])
        self.assertEqual(attribute(kinds, [False] * 4, "per_bundle"), [NONE, NONE, NONE, (1, 0)])

    def test_taken_branch_masks_younger_slots(self):
        # Only delivered slots (up to the taken exit) are attributed.
        self.assertEqual(attribute(["branch", "branch"], [False, True], "per_branch"), [(1, 0), (1, 1)])
        self.assertEqual(attribute(["branch", "branch"], [False, True], "per_bundle"), [NONE, (1, 1)])

    def test_jal_and_jalr_terminate_without_history_bits(self):
        for kind in ("jal", "jalr"):
            self.assertEqual(attribute(["branch", kind], [False, True], "per_branch"), [(1, 0), NONE])
            self.assertEqual(attribute(["branch", kind], [False, True], "per_bundle"), [(1, 0), NONE])

    def test_combining_contributions_is_order_preserving_and_associative(self):
        rng = Random(3)
        for _ in range(500):
            length = rng.randint(1, 20)
            parts = [(n, rng.getrandbits(n) if n else 0) for n in (rng.randint(0, 6) for _ in range(3))]
            history = rng.getrandbits(length)
            sequential = history
            for part in parts:
                sequential = append(sequential, part, length)
            merged = combine(combine(parts[0], parts[1], length), parts[2], length)
            self.assertEqual(append(history, merged, length), sequential)
            self.assertEqual(combine(parts[0], combine(parts[1], parts[2], length), length), merged)


class DecoupledFrontendTests(unittest.TestCase):
    def assert_confirmed(self, sim, program):
        frontend = sim.frontend
        self.assertEqual(frontend.confirmed, outcome_history(program, frontend.predictors.history_length))

    def test_confirmed_history_matches_actual_outcomes_on_every_backend(self):
        program = random_branches()
        for architecture in SEPARATE_ARCHITECTURES:
            for predictor in ("gshare_len5", "tage_len5"):
                for wrong_path in ("frontend", "full"):
                    with self.subTest(architecture=architecture, predictor=predictor, wrong_path=wrong_path):
                        sim, report = simulate(program, architecture, predictor=predictor, wrong_path=wrong_path)
                        self.assert_confirmed(sim, program)
                        self.assertGreater(report["counts"]["mispredictions"], 0)

    def test_predecode_tracks_branch_history_before_btb_training(self):
        # The first pass misses in the BTB. RTL allocates its potential target even when not taken.
        code = {0x1000: addi(5, 5), 0x1004: bne(5, 6, 8), 0x1008: addi(7, 7), 0x100c: bne(5, 6, -12)}
        program = execute(code, 0x1000, chain.from_iterable((False, i < 59) for i in range(60)), 4 * 60)
        sim, _ = simulate(program, "normal_ooo", predictor="tage_len5", l0_btb={"enabled": False})
        hit = sim.frontend.predictors.l1.predict(0x1004)
        self.assertEqual((hit.target, hit.taken), (0x100c, False))
        self.assertGreater(sim.stats.counts["bp_l1_misses"], 0)
        self.assertIsNotNone(sim.frontend.predictors.l1.predict(0x100c))
        self.assert_confirmed(sim, program)

    def test_gshare_and_tage_override_early_predictions(self):
        program = loop_with_call(150)
        sim, report = simulate(program, "normal_ooo", predictor="gshare_len5", gshare={"latency": 3})
        self.assertGreater(report["counts"]["fe_redirects:hdp"], 0)
        self.assertGreater(report["counts"]["hdp_flushed_iq_instructions"], 0)
        self.assert_confirmed(sim, program)
        sim, report = simulate(random_branches(), "normal_ooo", predictor="tage_len5", tage={"latency": 3})
        self.assertGreater(report["counts"]["hdp_agreements"], 0)

    def test_history_only_corrections_regenerate_and_replay_younger_predictions(self):
        program = aliasing_loop()
        for architecture in ("normal_ooo", "basic_block_ooo_commit"):
            with self.subTest(architecture=architecture):
                sim, report = simulate(program, architecture, predictor="gshare_len5", bim={"entries": 1},
                                       gshare={"latency": 8}, icache={"perfect": True})
                counts = report["counts"]
                self.assertGreater(counts["hdp_history_only_corrections"], 0)
                self.assertGreater(counts["fe_history_regenerations"], 0)
                self.assertGreater(counts["hdp_replays"], 0)
                self.assertGreater(counts["hdp_stale_responses"], 0)
                self.assert_confirmed(sim, program)

    def test_history_is_generated_exactly_once_per_finalized_bundle(self):
        sim, report = simulate(aliasing_loop(60), "normal_ooo", predictor="gshare_len5", bim={"entries": 1},
                               gshare={"latency": 5}, icache={"perfect": True})
        generated = report["samples"]["fe_history_bits_per_bundle"]["samples"]
        self.assertEqual(generated, report["counts"]["fe_bundles_finalized"])

    def test_variable_memory_latency_and_simultaneous_responses(self):
        # Instruction responses and 3-cycle TAGE responses arrive both before and after predecode.
        program = random_branches(150)
        icache = {"l1": {"miss_probability": .4, "latency": 3}, "l2": {"miss_probability": .5, "latency": 6},
                  "llc": {"miss_probability": .5, "latency": 9}}
        sim, report = simulate(program, "basic_block_ooo_commit", predictor="tage_len5", tage={"latency": 3},
                               icache=icache)
        counts = report["counts"]
        self.assertGreater(counts["hdp_used_at_predecode"], 0)
        self.assertGreater(counts.get("hdp_agreements", 0) + counts.get("hdp_redirects", 0), 0)
        self.assert_confirmed(sim, program)

    def test_backpressure_and_dispatch_waits_for_final_prediction(self):
        program = loop_with_call(80)
        sim, report = simulate(program, "normal_ooo", predictor="tage_len5", tage={"latency": 4},
                               issue_queue={"capacity": 8}, memory_fifo={"depth": 1},
                               pipeline={"stage_capacity": 1})
        self.assertGreater(report["counts"]["dispatch_stall:frontend_prediction_pending"], 0)
        self.assertGreater(report["counts"]["fe_stall:fetch_fifo_full"], 0)
        self.assert_confirmed(sim, program)

    def test_fifo_wraparound_drops_stale_responses(self):
        program = random_branches(150, seed=11)
        for drain in (True, False):
            with self.subTest(drain_on_flush=drain):
                sim, report = simulate(program, "normal_ooo", predictor="tage_len5", tage={"latency": 3},
                                       memory_fifo={"depth": 2, "drain_on_flush": drain})
                self.assertGreater(report["counts"]["hdp_stale_responses"], 0)
                self.assert_confirmed(sim, program)

    def test_block_merging_in_different_completion_orders(self):
        # A long division keeps older blocks incomplete while younger ones finish and merge.
        code = {0x1000: DIV, 0x1004: bne(5, 6, 8), 0x1008: addi(7, 7), 0x100c: addi(8, 8), 0x1010: bne(5, 6, -16)}
        rng = Random(5)
        program = execute(code, 0x1000, chain.from_iterable((rng.random() < .3, i < 79) for i in range(80)), 5 * 80)
        for mode in ("per_branch", "per_bundle"):
            with self.subTest(mode=mode):
                sim, report = simulate(program, "basic_block_ooo_commit", {"div": 9}, predictor="tage_len5",
                                       history={"update": mode}, basic_block={"merging": {"width": 2}})
                self.assertGreater(report["counts"]["merges"], 0)
                if mode == "per_branch":
                    self.assert_confirmed(sim, program)

    def test_multiple_blocks_from_one_fetch_bundle_count_the_bundle_bit_once(self):
        # Three not-taken branches in one fetch bundle create three blocks but one bundle-history bit.
        code = {0x1000: bne(5, 6, 0x40), 0x1004: bne(5, 6, 0x40), 0x1008: bne(5, 6, 0x40), 0x100c: jal(0, -12)}
        program = execute(code, 0x1000, repeat(False), 4 * 60)
        full = simulate(program, "basic_block_ooo_commit", predictor="tage_len5")[1]
        bundle = simulate(program, "basic_block_ooo_commit", predictor="tage_len5", history={"update": "per_bundle"})[1]
        self.assertGreater(bundle["counts"]["blocks_created"], 2 * 60)
        full_bits = full["samples"]["fe_history_bits_per_bundle"]["mean"]
        bundle_bits = bundle["samples"]["fe_history_bits_per_bundle"]["mean"]
        self.assertGreater(full_bits, 2.5)
        self.assertLessEqual(bundle_bits, 1)

    def test_block_flush_sends_recovery_history(self):
        program = random_branches(150, seed=3)
        sim, report = simulate(program, "basic_block_ooo_commit", predictor="gshare_len5", wrong_path="full")
        self.assertGreater(report["counts"]["block_history_recoveries"], 0)
        self.assertEqual(report["counts"]["block_history_recoveries"], report["counts"]["mispredictions"])
        self.assert_confirmed(sim, program)

    def test_jalr_terminates_bundle_in_both_history_modes(self):
        code = {0x1000: bne(5, 6, 8), 0x1004: jalr(0, 6), 0x1008: addi(7, 7), 0x2000: bne(5, 6, 8),
                0x2004: jal(0, -0x1004)}
        program = execute(code, 0x2000, repeat(False), 60, indirect={0x1004: 0x2000})
        for mode in ("per_branch", "per_bundle"):
            with self.subTest(mode=mode):
                sim, _ = simulate(program, "normal_ooo", predictor="tage_len5", history={"update": mode})
                if mode == "per_branch":
                    self.assert_confirmed(sim, program)

    def test_smt_threads_keep_independent_histories(self):
        cfg = configure({"frontend": {"enabled": True, "predictor": "tage_len5", "wrong_path": "full"},
                         "smt": {"mode": "enabled", "measurement": {"reference_thread": 0}}})
        p0, p1 = random_branches(60, seed=1), loop_with_call(25)
        timings = tuple([Timing(1, "", 0, False, 0) for _ in p] for p in (p0, p1))
        smt = SMT("basic_block_ooo_commit", cfg, p0, timings, other_program=p1, seed=3, reference_thread=0)
        smt.run()
        first, second = (thread.frontend for thread in smt.threads)
        self.assertEqual(first.confirmed, outcome_history(p0, first.predictors.history_length))
        self.assertNotEqual(first.confirmed, second.confirmed)


class ConfigurationTests(unittest.TestCase):
    def test_models_and_history_modes(self):
        cfg = configure({"frontend": {"history": {"update": "bundle"}}})
        self.assertEqual(cfg["frontend"]["history"]["update"], "per_bundle")
        self.assertEqual(configure({"frontend": {"history": {"update": "full"}}})["frontend"]["history"]["update"],
                         "per_branch")
        for variant, predictor, mode in (("tage_len5", "tage_len5", "per_branch"),
                                         ("gshare_len5_bundle", "gshare_len5", "per_bundle"),
                                         ("tage_bundle", "tage", "per_bundle")):
            frontend = variant_config(configure(), "normal_ooo@" + variant)["frontend"]
            self.assertEqual((frontend["predictor"], frontend["history"]["update"]), (predictor, mode))

    def test_existing_models_are_unchanged(self):
        # The original models keep their blocking final stage: no decoupled lookups or corrections.
        _, report = simulate(loop_with_call(60), "normal_ooo", predictor="tage")
        self.assertNotIn("hdp_lookups", report["counts"])
        self.assertNotIn("dispatch_stall:frontend_prediction_pending", report["counts"])


if __name__ == "__main__":
    unittest.main()
