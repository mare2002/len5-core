"""Integration checks for registered block commit, recovery and backend selection."""

from pathlib import Path
import unittest

from system_level.analysis import pairs_for
from system_level.config import BLOCK_PRF, RTL_BLOCK, configure, load_config, rtl_options
from system_level.instruction import Instruction as I
from system_level.storage import estimate
from system_level.workload import Timing, sample_timing
from test_pipeline import cycles, events, make, x


class RTLBackendTests(unittest.TestCase):
    def test_profile_preserves_random_execution_and_pairs_with_legacy(self):
        config = load_config(Path(__file__).parents[1] / "config/rtl-block.yaml")
        name, = config["architectures"]["enabled"]
        self.assertEqual(name, RTL_BLOCK + "@fe_tage_g1")
        old = BLOCK_PRF + "@fe_tage_g1"
        self.assertEqual(pairs_for([old, name]), [(name, old)])
        self.assertEqual(estimate(config, name)["register_file_bits"], 128 * 64)
        program = [I("div")] * 32
        samples = sample_timing(program, config, 42)
        self.assertEqual(samples, sample_timing(program, configure(), 42))
        self.assertGreater(len({t.execution for t in samples}), 1)

    def test_defaults_are_local_and_invalid_combinations_fail_early(self):
        enabled = {"architectures": {"enabled": [RTL_BLOCK]}}
        config = configure(enabled)
        self.assertEqual(rtl_options(config)["cdb_rows"], ["ALU,MUL,DIV", "LOAD,ALU[1]", "BR,STORE", "FPU"])
        self.assertIsNone(config["simulation"]["cdb_rows"])
        for changes in ({"smt": {"mode": "both"}}, {"simulation": {"mode": "statistical"}},
                        {"basic_block": {"merging": {"rtl_direction": "unknown"}}},
                        {"execution": {"units": {"lsu": {"count": 1}}}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                configure(enabled | changes)

    def test_registered_release_and_publication(self):
        r = make([I("alu", destination=x(1)), I("alu", (x(1),))], RTL_BLOCK,
                 [Timing(0, "", 0, False, 0)] * 2, simulation={"rob_size": 1},
                 basic_block={"max_instructions": 1}).run()
        self.assertEqual(cycles(r, "broadcast"), [3, 7])
        self.assertEqual(cycles(r, "rob_release"), [4, 8])
        self.assertEqual(cycles(r, "dispatch"), [1, 5])
        self.assertEqual(cycles(r, "block_publish"), [5, 9])

    def test_registered_redirect_cancels_sibling_writeback(self):
        for direction in ("none", "forward", "backward"):
            with self.subTest(direction=direction):
                r = make([I("branch"), I("alu", destination=x(1))], RTL_BLOCK,
                         [Timing(0, "", 0, True, 0), Timing(0, "", 0, False, 0)],
                         basic_block={"merging": {"rtl_direction": direction}}).run()
                self.assertEqual(cycles(r, "broadcast", 0), [3])
                self.assertEqual(cycles(r, "mispredict"), [4])
                self.assertEqual(cycles(r, "dispatch", 1), [1, 5])
                self.assertEqual([e["uid"] for e in events(r, "prf_write")], [3])

    def test_csr_read_port_and_pending_flags(self):
        read = I("alu", encoding=0x003020f3, destination=x(1))
        r = make([I("fp"), read, I("alu"), read], RTL_BLOCK,
                 [Timing(0, "", 0, False, 0)] * 4, basic_block={"max_instructions": 1}).run()
        self.assertEqual(cycles(r, "block_publish")[0], 5)
        self.assertEqual(cycles(r, "dispatch"), [1, 6, 6, 7])

    def test_csr_write_drains_older_stores(self):
        r = make([I("store", address=8, size=8), I("alu", encoding=0x00129073), I("alu")],
                 RTL_BLOCK).run()
        self.assertGreater(cycles(r, "dispatch", 1)[0], cycles(r, "store_complete")[0])
        self.assertGreater(cycles(r, "dispatch", 2)[0], cycles(r, "broadcast", 1)[0])
