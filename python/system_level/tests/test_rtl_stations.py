"""LEN5 physical slot priority, acceptance rounds and retained CDB offers."""

import unittest

from system_level.config import RTL_BLOCK
from system_level.instruction import Instruction as I
from system_level.workload import Timing
from test_pipeline import cycles, events, make


def machine(program, *, rows=None, policy="auto", timings=None, **alu):
    units = {"alu": {"count": 2, "rs_size": 8, "rs_issue_width": 4, **alu},
             "branch": {"rs_issue_width": 1}, "lsu": {"rs_issue_width": 1}}
    return make(program, RTL_BLOCK, timings or [Timing(0, "l1", 1, False, 0)] * len(program),
                architectures={"enabled": [RTL_BLOCK]}, execution={"units": units},
                simulation={"dispatch_width": 4, "cdb_policy": "static",
                            "cdb_rows": rows or ["ALU,DIV", "MUL,ALU[1]", "BR,STORE", "LOAD,FPU"],
                            "result_policy": {"alu": policy}})


class RTLStationTests(unittest.TestCase):
    def test_high_slot_allocation_low_slot_rr_and_fixed_row_priority(self):
        for rr, first in ((True, 1), (False, 0)):
            with self.subTest(rr=rr):
                sim = machine([I("alu"), I("alu"), I("mul")], rtl_rr=rr)
                sim.step()
                self.assertEqual([e.rs_index for e in sim.rs.values() if e.kind == "alu"], [7, 6])
                r = sim.run()
                self.assertEqual([(e["cycle"], e["index"], e["channel"]) for e in events(r, "broadcast")],
                                 [(3, first, 0), (3, 2, 1), (4, 1 - first, 1)])

    def test_old_round_precedes_lower_slot_newcomers(self):
        r = machine([I("alu")] * 6, rs_issue_width=3).run()
        self.assertEqual([(e["index"], e["lane"]) for e in events(r, "issue")],
                         [(2, 0), (1, 1), (0, 0), (5, 1), (4, 0), (3, 1)])

    def test_stalled_single_unit_holds_execution_grant(self):
        r = machine([I("alu")] * 3, count=1, rs_issue_width=1, initiation_interval=3,
                    rows=["ALU,DIV", "MUL", "BR,STORE", "LOAD,FPU"]).run()
        self.assertEqual([(e["index"], e["cycle"]) for e in events(r, "issue")],
                         [(0, 2), (1, 5), (2, 8)])

    def test_occupied_through_transfer_and_no_same_edge_reuse(self):
        r = machine([I("alu")] * 8, rs_size=4).run()
        self.assertEqual(cycles(r, "dispatch"), [1] * 4 + [4, 4, 5, 5])
        self.assertEqual(cycles(r, "broadcast"), [3, 3, 4, 4, 6, 6, 7, 7])

    def test_denied_offer_cannot_move_or_be_overtaken(self):
        for policy in ("eu_static", "rs_shared"):
            with self.subTest(policy=policy):
                r = machine([I("alu"), I("alu"), I("mul")] * 2,
                            rs_issue_width=2, policy=policy).run()
                self.assertEqual([(e["cycle"], e["channel"]) for e in events(r, "broadcast", 0)], [(5, 1)])
                self.assertEqual(cycles(r, "broadcast", 3), [5 if policy == "rs_shared" else 6])

    def test_rs_static_uses_physical_slot_and_sparse_outputs(self):
        rows = ["ALU[7],MUL,DIV", "LOAD", "BR,STORE,ALU[2]", "FPU"]
        r = machine([I("alu")] * 2, policy="rs_static", rows=rows).run()
        self.assertEqual([(e["index"], e["output"]) for e in events(r, "broadcast")], [(0, 7), (1, 2)])

    def test_dispatch_bandwidth_is_shared_by_load_store_and_branch_jump(self):
        r = machine([I("load", address=8, size=8), I("store", address=16, size=8),
                     I("branch"), I("jump")]).run()
        self.assertEqual(cycles(r, "dispatch"), [1, 2, 2, 3])

    def test_data_wakeup_prepares_two_stores_but_only_one_result_transfers(self):
        src = (("x", 2), ("x", 1))
        r = machine([I("alu", destination=("x", 1)), I("store", src, address=0, size=8),
                     I("store", src, address=8, size=8)]).run()
        self.assertEqual(cycles(r, "store_prepare"), [3, 3])
        self.assertEqual(cycles(r, "broadcast"), [3, 4, 5])

    def test_killed_inflight_op_keeps_return_index(self):
        timings = [Timing(0, "", 0, True, 1)] + [Timing(8, "", 0, False, 0)] * 2
        r = machine([I("branch"), I("alu"), I("alu")], timings=timings, rs_size=2).run()
        self.assertEqual(cycles(r, "dispatch", 1), [1, 11])
        self.assertEqual(cycles(r, "broadcast", 1), [21])

    def test_redirect_withdraws_held_result_before_arbitration(self):
        timings = [Timing(0, "", 0, True, 1)] + [Timing(0, "", 0, False, 0)] * 3
        r = machine([I("branch"), I("alu"), I("alu"), I("mul")], timings=timings, policy="rs_shared").run()
        self.assertEqual(cycles(r, "mispredict"), [4])
        self.assertEqual([e["uid"] for e in events(r, "broadcast", 1)], [5])
        self.assertEqual([e["uid"] for e in events(r, "rob_release")], [1, 6, 7, 5])
