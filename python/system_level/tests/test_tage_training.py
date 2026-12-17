"""Directed training hazards with independent expected counters and write destinations."""

from copy import deepcopy
from pathlib import Path
from random import Random
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from system_level.btq import BTQ
from system_level.config import TAGE_TRAINING_POLICIES, configure, load_config, variant_config
from system_level.frontend_plots import plot_training_comparison
from system_level.metrics import Metrics
from system_level.predictors import TAGE, TageEntry
from system_level.tage_training import TaggedWrite


class TrainingRig:
    pc = 0x2004
    history = 0b101101

    def __init__(self, policy, *, banks=3, period=4096, depth=None):
        spec = configure()["frontend"]["tage"]
        spec.update(training_policy=policy, training_buffer_depth=depth, tables=spec["tables"][:banks],
                    use_alt_on_weak=False, useful_reset_period=period)
        self.tage = TAGE(spec, 4, Random(23), columns=4)
        self.stats = Metrics(False)
        self.counts = self.stats.counts
        self.queue = BTQ(16, self.stats, self.tage)

    def location(self, bank):
        row, tag = self.tage.location(bank, self.pc, self.history)
        return (bank, row, 1), tag

    def resident(self, bank):
        location, _ = self.location(bank)
        return self.tage.storage[bank][location[1:]]

    def predict(self, base=False):
        return self.tage.predict(self.pc, self.history, base)[1]

    def seed(self, bank, counter, useful, *, matching=True):
        location, tag = self.location(bank)
        self.tage.storage[bank][location[1:]] = TageEntry(tag if matching else tag ^ 1, counter, useful)

    def write(self, bank, counter, useful, *, matching=True):
        location, tag = self.location(bank)
        self.tage._tagged_write(TaggedWrite(*location, tag if matching else tag ^ 1, counter,
                                            useful, self.tage.useful_max), self.counts)

    def enqueue(self, uid, prediction, cycle=0):
        self.queue.allocate(uid, 0, uid, SimpleNamespace(meta={"tage": prediction}), cycle)
        return self.queue.by_uid[uid].tage_training

    def train(self, taken=True, cycle=0):
        self.queue.commit(self.queue.entries[0].uid, cycle)
        entry = self.queue.pop()
        self.tage.train(entry.fetched.meta["tage"], taken, self.counts, self.stats.histograms, entry.tage_training)

    def count(self, field):
        return self.counts["tage_training_" + field]


class TageTrainingTests(unittest.TestCase):
    def test_config_has_three_matched_policies_on_each_backend(self):
        path = Path(__file__).resolve().parents[1] / "config" / "train.config"
        config = load_config(path)
        backends = ("normal_ooo", "len5_ooo_commit", "basic_block_ooo_commit",
                    "basic_block_ooo_commit_unified_rs_branch_forwarding")
        self.assertEqual(config["architectures"]["enabled"], [
            f"{backend}@{policy}" for backend in backends for policy in TAGE_TRAINING_POLICIES
        ])
        profiles = []
        for backend in backends:
            for policy, depth in zip(TAGE_TRAINING_POLICIES, (2, 0, 2)):
                c = variant_config(config, f"{backend}@{policy}")
                self.assertEqual(c.pop("architectures")["enabled"], [backend])
                self.assertEqual(c["frontend"]["predictor"], "tage_len5")
                self.assertEqual(c["frontend"]["btq"]["capacity"], 16)
                tage = c["frontend"]["tage"]
                self.assertEqual(tage.pop("training_policy"), policy)
                self.assertEqual(tage.pop("training_buffer_depth"), depth)
                profiles.append(c)
        self.assertTrue(all(c == profiles[0] for c in profiles[1:]))
        with self.assertRaisesRegex(ValueError, "training_buffer_depth"):
            configure({"frontend": {"predictor": "tage_len5", "tage": {
                "training_policy": "btq_broadcast", "training_buffer_depth": 2,
            }}})

    def test_plot_ratios_use_the_same_backend_baseline(self):
        rows = [{"benchmark": "crc32", "architecture": architecture, "metric": "ipc", "mean": ipc}
                for architecture, ipc in (
                    ("normal_ooo@tage_buffer", 0.5),
                    ("normal_ooo@btq_hybrid", 0.6),
                    ("len5_ooo_commit@tage_buffer", 1.0),
                    ("len5_ooo_commit@btq_hybrid", 0.8),
                )]
        with patch("system_level.frontend_plots.bars") as bars:
            plot_training_comparison(rows, ["crc32"], Path("plots"))
        ratios = {path.parts[-3]: series["BTQ Hybrid"][0]
                  for call in bars.call_args_list
                  for path, _, _, series, _ in [call.args]
                  if path.parts[-2:] == ("normalized", "ipc.png")}
        self.assertEqual(ratios, {"normal_ooo": 1.2, "len5_ooo_commit": 0.8})

    def test_queued_counter_and_usefulness_forward_without_changing_predictions(self):
        for policy in TAGE_TRAINING_POLICIES:
            with self.subTest(policy=policy):
                r = TrainingRig(policy)
                r.seed(0, 4, 0)
                snapshots = [r.predict() for _ in range(3)]
                original = deepcopy(snapshots)
                states = [r.enqueue(i, m) for i, m in enumerate(snapshots)]
                r.train(cycle=1)
                self.assertEqual((r.resident(0).counter, r.resident(0).useful), (5, 1))
                self.assertEqual([m.counter for m in states[1:]], [4, 4] if policy == "tage_buffer" else [5, 5])
                r.train(cycle=2)
                r.train(cycle=3)
                self.assertEqual((r.resident(0).counter, r.resident(0).useful), (7, 3))
                self.assertEqual(snapshots, original)
                self.assertEqual(r.count("broadcast_max_entries"), 0 if policy == "tage_buffer" else 2)
                self.assertEqual(r.count("buffer_hits"), 2 if policy == "tage_buffer" else 0)
                self.assertIs(r.tage.recent is None, policy == "btq_broadcast")
                self.assertIsNone(r.tage.bypass)

    def test_hybrid_write_hit_refresh_and_eviction_before_issue(self):
        r = TrainingRig("btq_hybrid")
        r.seed(0, 4, 0)
        prediction = r.predict()
        (bank, row, column), tag = r.location(0)
        r.write(0, 5, 1)
        r.tage._tagged_write(TaggedWrite(bank, row + 1, column, tag, 2, 0, 3), r.counts)
        r.write(0, 6, 2)
        self.assertEqual(len(r.tage.recent), 2)
        r.tage._tagged_write(TaggedWrite(bank, row + 2, column, tag, 2, 0, 3), r.counts)
        self.assertEqual(list(r.tage.recent.banks[0]), [(row, column), (row + 2, column)])
        self.assertEqual(r.count("buffer_updates_on_hits"), 1)
        self.assertEqual(r.enqueue(0, prediction).counter, 6)
        for other in (3, 4):
            r.tage._tagged_write(TaggedWrite(bank, row + other, column, tag, 2, 0, 3), r.counts)
        self.assertEqual(r.enqueue(1, prediction).counter, 4)
        self.assertEqual(r.count("buffer_evictions"), 3)
        self.assertEqual(r.count("stale_at_insertion"), 2)

    def test_only_hybrid_forwards_at_issue_without_future_writes(self):
        for policy in TAGE_TRAINING_POLICIES:
            with self.subTest(policy=policy):
                r = TrainingRig(policy, banks=1)
                r.seed(0, 3, 0)
                prediction = r.predict()
                r.write(0, 5, 1)
                incoming = r.enqueue(1, prediction)
                self.assertEqual(incoming.counter, 5 if policy == "btq_hybrid" else 3)
                r.train()
                self.assertEqual(r.resident(0).counter, 4 if policy == "btq_broadcast" else 6)
                self.assertEqual(r.count("stale_unresolved_at_training"), int(policy == "btq_broadcast"))
                self.assertEqual(r.count("incorrect_provider_writes"), int(policy == "btq_broadcast"))
                self.assertEqual(r.count("stale_corrected_after_insertion"), 0)

    def test_older_training_corrects_stale_insertion_in_same_cycle(self):
        r = TrainingRig("btq_broadcast", banks=1)
        r.seed(0, 4, 0)
        stale = r.predict()
        r.write(0, 5, 1)
        r.enqueue(1, r.predict(), cycle=9)
        incoming = r.enqueue(2, stale, cycle=9)
        self.assertEqual(incoming.counter, 4)
        r.train(cycle=9)
        self.assertEqual((incoming.counter, incoming.useful), (6, 2))
        self.assertEqual(r.count("stale_at_insertion"), 1)
        self.assertEqual(r.count("stale_corrected_after_insertion"), 1)
        r.train(cycle=10)
        self.assertEqual(r.resident(0).counter, 7)
        self.assertEqual(r.count("stale_unresolved_at_training"), 0)

    def test_replaced_provider_is_suppressed_and_identity_is_preserved(self):
        for policy in TAGE_TRAINING_POLICIES:
            with self.subTest(policy=policy):
                r = TrainingRig(policy, banks=1)
                r.seed(0, 5, 1)
                snapshot = r.predict()
                saved_tag = r.location(0)[1]
                state = r.enqueue(1, snapshot)
                r.write(0, 2, 1, matching=False)
                r.train()
                self.assertEqual(r.resident(0).tag, saved_tag ^ 1)
                self.assertEqual(r.count("suppressed_provider_updates"), 1)
                self.assertEqual(r.count("provider_replacement_hazards"), 1)
                self.assertEqual(snapshot["provider"], 0)
                self.assertEqual(state.provider_tag, saved_tag)

    def test_candidate_usefulness_can_block_then_reenable_allocation(self):
        for policy in TAGE_TRAINING_POLICIES:
            with self.subTest(policy=policy):
                r = TrainingRig(policy, banks=2)
                r.seed(0, 1, 0)
                snapshot = r.predict()
                self.assertEqual(snapshot["allocation"], 1)
                r.enqueue(1, snapshot)
                next_state = r.enqueue(2, snapshot)
                r.write(1, 5, 2, matching=False)
                r.train()
                self.assertEqual(r.resident(1).useful, 2)
                self.assertEqual(r.count("suppressed_allocations"), 1)
                r.tage._tagged_write(TaggedWrite(*r.location(1)[0], useful_mask=2), r.counts)
                self.assertEqual(next_state.candidate_useful, 0)
                writes = r.count("writes")
                r.train()
                self.assertEqual(r.count("writes") - writes, 2)  # provider and allocation banks
                self.assertEqual(r.resident(1).tag, r.location(1)[1])
                self.assertEqual(r.resident(1).counter, 4)
                self.assertEqual(r.count("allocations"), 1)

    def test_same_candidate_and_multiple_writes_broadcast_in_one_training(self):
        r = TrainingRig("btq_broadcast", banks=2)
        r.seed(0, 0, 0)
        first, second = r.predict(), r.predict()
        self.assertEqual(first["allocation"], second["allocation"])
        r.enqueue(1, first)
        younger = r.enqueue(2, second)
        r.train()
        self.assertEqual(r.count("broadcasts"), 2)
        self.assertEqual(r.count("allocation_forwarding_hits"), 1)
        self.assertEqual((younger.counter, younger.candidate_useful), (1, 0))
        r.train()
        self.assertEqual(r.count("allocations"), 2)

    def test_partial_buffer_write_and_periodic_aging(self):
        for policy in TAGE_TRAINING_POLICIES:
            with self.subTest(policy=policy):
                r = TrainingRig(policy, banks=2, period=1)
                r.seed(0, 7, 3)
                r.seed(1, 2, 2, matching=False)
                location, _ = r.location(1)
                r.tage._tagged_write(TaggedWrite(*location, useful_mask=1), r.counts)
                if policy == "btq_hybrid":
                    event = r.tage.recent.banks[1][location[1:]]
                    self.assertIsNone(event.tag)
                    self.assertIsNone(event.counter)
                    self.assertEqual(event.useful_mask, 1)
                snapshot = r.predict()
                r.enqueue(1, snapshot)
                state = r.enqueue(2, snapshot)
                r.train()
                self.assertEqual((r.resident(0).counter, r.resident(0).useful), (7, 1))
                self.assertEqual((r.resident(1).counter, r.resident(1).useful), (2, 0))
                self.assertEqual(r.count("aging_writes"), 2)
                if policy != "tage_buffer":
                    self.assertEqual((state.counter, state.useful), (7, 1))
                r.train(taken=False)
                self.assertEqual(r.resident(0).useful, 0)

    def test_no_candidate_emits_masked_clear(self):
        r = TrainingRig("btq_hybrid", banks=2)
        r.seed(0, 1, 0)
        r.seed(1, 2, 3, matching=False)
        prediction = r.predict()
        self.assertIsNone(prediction["allocation"])
        r.enqueue(1, prediction)
        r.train()
        self.assertEqual(r.resident(1).counter, 2)
        self.assertEqual(r.resident(1).tag, r.location(1)[1] ^ 1)
        self.assertEqual(r.resident(1).useful, 0)
        self.assertEqual(r.count("usefulness_only_writes"), 1)

    def test_flush_and_refill_targets_only_live_queue_entries(self):
        r = TrainingRig("btq_hybrid", banks=1)
        r.seed(0, 4, 0)
        snapshot = r.predict()
        r.enqueue(1, snapshot)
        discarded = r.enqueue(2, snapshot)
        r.queue.flush_younger(1)
        reused = r.enqueue(2, snapshot)
        r.train()
        self.assertEqual(discarded.counter, 4)
        self.assertEqual(reused.counter, 5)
        self.assertEqual(r.count("broadcast_max_entries"), 1)
        self.assertEqual(r.stats.counts["btq_flushed"], 1)

    def test_full_btq_drops_without_consulting_the_hybrid_buffer(self):
        r = TrainingRig("btq_hybrid", banks=1, depth=3)
        r.queue.capacity = 1
        r.seed(0, 4, 0)
        snapshot = r.predict()
        r.enqueue(1, snapshot)
        misses = r.count("buffer_misses")
        self.assertFalse(r.queue.allocate(2, 0, 2, SimpleNamespace(meta={"tage": snapshot}), 0))
        self.assertEqual(r.count("buffer_misses"), misses)
        self.assertEqual(r.stats.counts["btq_dropped"], 1)
        self.assertEqual(r.tage.recent.depth, 3)
        r.train()
        self.assertEqual(r.resident(0).counter, 5)

    def test_buffer_miss_does_not_use_current_allocation_usefulness(self):
        for policy in TAGE_TRAINING_POLICIES:
            with self.subTest(policy=policy):
                r = TrainingRig(policy, banks=2)
                r.seed(0, 1, 0)
                prediction = r.predict()
                r.write(1, 5, 3, matching=False)
                (bank, row, column), tag = r.location(1)
                for offset in (1, 2):
                    r.tage._tagged_write(TaggedWrite(bank, row + offset, column, tag, 3, 0, 3), r.counts)
                r.enqueue(1, prediction)
                r.train()
                self.assertEqual(r.resident(1).tag, tag)
                self.assertEqual(r.count("allocation_conflicts"), 1)
                self.assertEqual(r.count("incorrect_allocation_writes"), 1)

    def test_broadcast_does_not_cross_instruction_columns_or_banks(self):
        r = TrainingRig("btq_broadcast", banks=2)
        r.seed(0, 4, 0)
        state = r.enqueue(1, r.predict())
        (bank, row, col), tag = r.location(0)
        r.tage._tagged_write(TaggedWrite(bank, row, col + 1, tag, 6, 2, 3), r.counts)
        r.tage._tagged_write(TaggedWrite(bank + 1, row, col, tag, 6, 2, 3), r.counts)
        self.assertEqual(state.counter, 4)
        self.assertEqual(r.count("provider_forwarding_hits"), 0)

    def test_lower_saturation(self):
        r = TrainingRig("btq_hybrid", banks=1)
        r.seed(0, 0, 0)
        r.enqueue(1, r.predict(base=True))
        r.train(taken=False)
        self.assertEqual(r.resident(0).counter, 0)
        self.assertEqual(r.resident(0).useful, 1)
        r.seed(0, 3, 0)
        other = r.predict(base=True)
        r.enqueue(2, other)
        r.train(taken=True)
        self.assertEqual(r.resident(0).useful, 0)


if __name__ == "__main__":
    unittest.main()
