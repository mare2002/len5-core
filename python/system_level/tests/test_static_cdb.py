"""Static CDB topology in the event-driven performance model."""

import unittest

from system_level.config import BLOCK_PRF, DEFAULT_ARCHITECTURES, UNIFIED_ARCHITECTURES, configure
from system_level.instruction import Instruction as I
from system_level.workload import Timing
from test_pipeline import events, make


FULL = ["ALU,MUL,DIV", "LOAD,ALU[1]", "BR,ALU[2],STORE", "FPU,ALU[3]"]
SPARSE = ["ALU,MUL,DIV", "LOAD", "BR,ALU[1],STORE", "FPU"]


def simulate(program, rows, architecture=DEFAULT_ARCHITECTURES[0], policies=None, timings=None, **counts):
    units = {name: {"count": count} for name, count in {"alu": 4, **counts}.items()}
    return make(program, architecture, timings, execution={"units": units},
                simulation={"dispatch_width": 4, "cdb_policy": "static", "cdb_rows": rows,
                            "result_policy": policies or {}}).run()


def transfers(report):
    return [(e["cycle"], e["channel"], e["index"]) for e in events(report, "broadcast")]


class StaticCDBTests(unittest.TestCase):
    def test_fewer_units_than_outputs(self):
        program = [I("alu")] * 4
        for policy in ("auto", "rs_shared", "rs_static"):
            with self.subTest(policy=policy):
                report = simulate(program, FULL, alu=2, policies={"alu": policy})
                self.assertEqual([e["lane"] for e in events(report, "issue")], [0, 1, 0, 1])
                channels = (0, 1, 2, 3) if policy == "rs_static" else (0, 1, 0, 1)
                self.assertEqual(transfers(report), [(4 + i // 2, channels[i], i) for i in range(4)])
        # Two pairs finish together. All four outputs must be available.
        timings = [Timing(cycles, "l1", 3, False, 0) for cycles in (2, 2, 1, 1)]
        report = simulate(program, FULL, alu=2, timings=timings)
        self.assertEqual(transfers(report), [(5, i, i) for i in range(4)])

    def test_shared_loser_keeps_its_output_while_neighbor_is_idle(self):
        rows = ["MUL,ALU,DIV", "ALU[1],LOAD", "BR,STORE", "FPU"]
        report = simulate([I("mul"), I("alu"), I("alu"), I("mul")], rows, policies={"alu": "rs_shared"})
        self.assertEqual(transfers(report), [(4, 0, 0), (4, 1, 2), (5, 0, 3), (6, 0, 1)])

    def test_rs_static_uses_sparse_ports_in_local_index_order(self):
        rows = ["MUL[7],ALU,DIV", "LOAD", "BR,MUL[2],STORE", "FPU"]
        report = simulate([I("mul")] * 4, rows, policies={"mul": "rs_static"})
        self.assertEqual(transfers(report), [(4, 2, 0), (5, 0, 1), (6, 2, 2), (7, 0, 3)])

    def test_all_execution_lanes_can_broadcast_together(self):
        for arch in (*DEFAULT_ARCHITECTURES, BLOCK_PRF, UNIFIED_ARCHITECTURES[0]):
            with self.subTest(architecture=arch):
                report = simulate([I("alu")] * 8, FULL, arch)
                self.assertEqual(report["committed"], 8)
                # The unified scheduler reserves the most flexible wrapper (0) until last.
                order = (1, 2, 3, 0) if arch in UNIFIED_ARCHITECTURES else (0, 1, 2, 3)
                self.assertEqual(transfers(report), sorted((4 + i // 4, order[i % 4], i) for i in range(8)))

    def test_sparse_and_permuted_output_binding_survives_contention(self):
        for rows, channels, outputs in (
                (SPARSE, (0, 2), (0, 1)),
                (["MUL,DIV", "LOAD,ALU", "BR,STORE", "FPU,ALU[1]"], (1, 3), (0, 1)),
                (["ALU[1],MUL,DIV", "LOAD", "BR,ALU,STORE", "FPU"], (2, 0), (0, 1)),
                (["ALU[7],MUL,DIV", "LOAD", "BR,ALU[2],STORE", "FPU"], (2, 0), (2, 7))):
            with self.subTest(rows=rows):
                report = simulate([I("alu")] * 4, rows)
                self.assertEqual([e["lane"] for e in events(report, "issue")], [0, 1, 2, 3])
                self.assertEqual(transfers(report), sorted((4 + i // 2, channels[i % 2], i) for i in range(4)))
                for e in events(report, "broadcast"):
                    self.assertEqual(e["output"], outputs[e["index"] % 2])
                self.assertEqual(report["counts"]["cdb_contention_cycles"], 1)
                self.assertEqual(report["counts"]["cdb_deferred_requests"], 2)

    def test_priority_and_rebinding_are_independent(self):
        program = [I("mul"), I("div"), I("alu")]
        grants = [(4, 0, 2), (5, 0, 0), (6, 0, 1)]
        self.assertEqual(transfers(simulate(program, FULL)), grants)
        self.assertEqual(transfers(simulate(program, ["ALU[0],MUL,DIV", *FULL[1:]])), grants)
        self.assertEqual(transfers(simulate(program, ["DIV,ALU,MUL", *FULL[1:]])),
                         [(4, 0, 1), (5, 0, 2), (6, 0, 0)])
        self.assertEqual(transfers(simulate(program, ["ALU,MUL", *FULL[1:3], "FPU,ALU[3],DIV"])),
                         [(4, 0, 2), (4, 3, 1), (5, 0, 0)])

    def test_two_replicated_stations_and_an_idle_channel(self):
        rows = ["ALU,MUL,DIV,BR", "MUL[1],ALU[1],LOAD,STORE,FPU"]
        report = simulate([I("mul"), I("alu"), I("mul"), I("alu")], rows, mul=2)
        self.assertEqual(report["cdb_width"], 2)
        self.assertEqual(transfers(report), [(4, 0, 1), (4, 1, 2), (5, 0, 0), (5, 1, 3)])
        self.assertEqual(transfers(simulate([I("mul"), I("alu")], rows, mul=2)), [(4, 0, 1), (5, 0, 0)])

    def test_multiple_outputs_can_share_a_row(self):
        rows = ["ALU[1],ALU,MUL,DIV,BR,LOAD,STORE,FPU", "NONE"]
        self.assertEqual(transfers(simulate([I("alu")] * 4, rows)),
                         [(4, 0, 1), (5, 0, 3), (6, 0, 0), (7, 0, 2)])

    def test_nonwriting_and_memory_results_use_real_ports(self):
        report = simulate([I("jump"), I("store", address=8, size=8), I("load", address=16, size=8),
                           I("fp")], SPARSE)
        self.assertEqual(transfers(report), [(4, 2, 0), (4, 3, 3), (5, 2, 1), (7, 1, 2)])
        self.assertEqual(report["counts"]["cdb_broadcasts:2"], 2)

    def test_block_redirect_kills_a_parallel_winner_and_waiting_losers(self):
        program = [I("branch"), I("alu"), I("alu"), I("mul")]
        timings = [Timing(1, "l1", 3, i == 0, 1) for i in range(4)]
        for policy in ("auto", "eu_static", "rs_static", "rs_shared"):
            with self.subTest(policy=policy):
                report = simulate(program, SPARSE, BLOCK_PRF, alu=2, policies={"alu": policy}, timings=timings)
                self.assertEqual([e["uid"] for e in events(report, "broadcast")], [1, 5, 6, 7])
                self.assertEqual(transfers(report), [(4, 2, 0), (8, 0, 1), (8, 2, 2), (9, 0, 3)])
                self.assertEqual(report["committed"], 4)

    def test_invalid_or_unsupported_configurations(self):
        for rows, overrides, units, reason in (
                ([], {}, {}, "1 to 8"),
                (["ALU", "ALU[0]"], {}, {}, r"CDB\[0\] rank 0 and CDB\[1\] rank 0"),
                (["ALU[8]"], {}, {}, "invalid port"),
                (["BR[1]"], {}, {}, "invalid port"),
                (["NONE,ALU"], {}, {}, "padding"),
                (["MUL,DIV,BR,STORE,LOAD,FPU"], {}, {}, "missing CDB path"),
                (SPARSE, {}, {"fp": {"count": 0}}, "disabled"),
                (FULL, {"result_policy": {"alu": "eu_static"}}, {}, "more CDB output ports"),
                (FULL, {"result_policy": {"alu": "bad_policy"}}, {}, "result_policy.alu"),
                (FULL, {"result_policy": {"alu": "rs_static"}, "cdb_policy": "len5_priority"},
                 {}, "result_policy requires"),
                (SPARSE, {"cdb_width": 2}, {}, "match cdb_width"),
                (SPARSE, {"dispatch_width": 2}, {}, "fit dispatch_width"),
                (SPARSE, {"mode": "statistical"}, {}, "event_driven"),
                (SPARSE, {}, {"mul": {"count": "unlimited"}}, "finite"),
                (SPARSE, {"cdb_policy": "oldest_completed"}, {}, "requires")):
            with self.subTest(rows=rows, overrides=overrides, units=units), self.assertRaisesRegex(ValueError, reason):
                configure({"simulation": {"cdb_policy": "static", "cdb_rows": rows, **overrides},
                           "execution": {"units": units}})
        for policy in ("auto", "rs_static", "rs_shared"):
            with self.subTest(policy=policy), self.assertRaisesRegex(ValueError, "more CDB output ports than RS entries"):
                make([I("alu")], simulation={"cdb_policy": "static", "cdb_rows": FULL,
                                             "result_policy": {"alu": policy}},
                     execution={"units": {"alu": {"rs_size": 2}}})
