import csv
import json
from pathlib import Path
import unittest

from system_level.analysis import experiment, write_tables
from system_level.benchmarks import instructions_before
from system_level.config import (ARCHITECTURES, DEFAULT_ARCHITECTURES, IDEAL_ARCHITECTURES,
                                 configure, distribution, fixed, load_config)
from system_level.instruction import Instruction
from system_level.spike import decode, read_spike
from system_level.storage import estimate
from system_level.workload import make_workload, sample_timing

from test_integration import temporary_build

PACKAGE = Path(__file__).resolve().parents[1]
TRACE = Path(__file__).parent / "fixtures" / "hello-world.spike.log"


class WorkloadsTests(unittest.TestCase):
    def test_execution_latency_distributions_sample_zero(self):
        for spec, expected in (
            (fixed(0), {0}),
            ({"type": "uniform", "min": 0, "max": 3}, {0, 1, 2, 3}),
            ({"type": "weighted", "values": [0, 2], "weights": [0.8, 0.2]}, {0, 2}),
        ):
            with self.subTest(spec=spec):
                config = configure({"execution": {"units": {"alu": {"latency": spec}}}})
                timings = sample_timing([Instruction("alu")] * 100, config, 42)
                self.assertEqual({t.execution for t in timings}, expected)

    def test_real_len5_log_and_commit_address(self):
        p = read_spike(TRACE)
        self.assertEqual(len(p), 9)
        self.assertEqual((p[4].pc, p[4].kind, p[4].sources, p[4].address, p[4].size),
                         (0x10238, "store", (("x", 2), ("x", 1)), 0x80628, 8))
        self.assertEqual((p[5].pc, p[5].taken, p[5].next_pc, p[5].destination),
                         (0x1023c, True, 0x107ac, ("x", 1)))
        self.assertEqual((p[-1].kind, p[-1].destination, p[-1].address),
                         ("load", ("x", 15), 0x502d0))
        self.assertEqual(read_spike(TRACE, start_pc=0x1023c, limit=1), [p[5]])
        c = configure({"workload": {"type": "spike", "trace": str(TRACE), "instructions": None}})
        self.assertTrue(all(row["committed"] == 9 for row in experiment(c, [42])["runs"]))

    def test_decoder_fp_forms_compressed_and_unsupported_system(self):
        self.assertEqual(decode(0, 0x023100d3, "fadd.d").sources, (("f", 2), ("f", 3)))
        self.assertEqual(decode(0, 0x00312087, "flw").destination, ("f", 1))
        self.assertEqual(decode(0, 0xa23120d3, "feq.d").destination, ("x", 1))
        self.assertEqual(decode(0, 0x0305, "c.addi").sources, (("x", 6),))
        for word in (0xf1402573, 0x73, 0x100f, 0x9002):
            with self.assertRaisesRegex(ValueError, "unsupported Spike instruction"):
                decode(0x1008, word, "unsupported")

    def test_fetch_only_branch_direction_and_uncommitted_trap(self):
        with temporary_build() as tmp:
            path = Path(tmp) / "trace.log"
            path.write_text("core   0: 0x1000 (0x00000463) beqz zero, pc + 8\n"
                            "core   0: 0x1008 (0x0000006f) j pc + 0\n")
            p = read_spike(path, stop_at_self_jump=True)
            self.assertEqual((len(p), p[0].taken, p[0].next_pc), (1, True, 0x1008))
            path.write_text("core   0: 3 0x1000 (0x00000013)\n"
                            "core   0: 0x1004 (0x00000073) ecall\n")
            with self.assertRaisesRegex(ValueError, "unsupported Spike instruction at PC 0x1004"):
                read_spike(path)

    def test_benchmark_region_stops_at_the_return_of_the_starting_call(self):
        def jal(rd, offset):
            return (((offset >> 20) & 1) << 31 | ((offset >> 1) & 0x3ff) << 21 | ((offset >> 11) & 1) << 20
                    | ((offset >> 12) & 0xff) << 12 | rd << 7 | 0x6f)
        nop, ret = 0x00000013, 0x00008067
        # main calls benchmark(), which calls a helper, then tail-calls another function that returns to main.
        records = [(0x1000, nop), (0x1004, jal(1, 0xffc)),
                   (0x2000, nop), (0x2004, jal(1, 0xffc)), (0x3000, nop), (0x3004, ret),
                   (0x2008, jal(0, 0x1ff8)), (0x4000, nop), (0x4004, ret),
                   (0x1008, nop), (0x100c, 0x73)]  # back in main; ecall must never be decoded
        with temporary_build() as tmp:
            path = Path(tmp) / "trace.log"
            path.write_text("".join(f"core   0: {pc:#x} ({word:#010x})\n" for pc, word in records))
            region = read_spike(path, start_pc=0x1000, stop_after_call=0x2000)
            self.assertEqual([i.pc for i in region],
                             [0x1000, 0x1004, 0x2000, 0x2004, 0x3000, 0x3004, 0x2008, 0x4000, 0x4004])
            self.assertEqual(region[-1].next_pc, 0x1008)
            self.assertEqual(instructions_before(path, 0x1000, 0, 0x2000), 2)
            # main's prefix is simulated as warm-up; only the 7 instructions of the call are measured.
            config = configure({"workload": {"type": "spike", "trace": str(path), "instructions": None,
                                             "trace_start_pc": 0x1000, "trace_stop_after_call": 0x2000},
                                "simulation": {"warmup_instructions": 2}})
            for row in experiment(config, [42])["runs"]:
                self.assertEqual(row["committed"], 7)
                self.assertEqual(row["warmup"]["instructions"], 2)
        with self.assertRaisesRegex(ValueError, "workload.region"):
            configure({"workload": {"region": "kernel"}})

    def test_fp_csr_is_decoded_and_serializes_dispatch_on_every_backend(self):
        csr = decode(0x1004, 0x001022f3, "frflags t0")  # csrrs t0, fflags, zero
        self.assertEqual((csr.kind, csr.sources, csr.destination, csr.serializing), ("alu", (), ("x", 5), True))
        self.assertFalse(decode(0x1000, 0x00000013, "nop").serializing)
        words = [0x00100093, 0x00200113, 0x001022f3, 0x00308193, 0x00410213, 0x00129073, 0x00518293]
        with temporary_build() as tmp:
            path = Path(tmp) / "trace.log"
            path.write_text("".join(f"core   0: {0x1000 + 4 * i:#x} ({w:#010x})\n" for i, w in enumerate(words)))
            for architecture in (*ARCHITECTURES, "basic_block_ooo_commit@tage_len5", "normal_ooo@tage"):
                with self.subTest(architecture=architecture):
                    config = configure({"architectures": {"enabled": [architecture]},
                                        "workload": {"type": "spike", "trace": str(path), "instructions": None}})
                    (row,) = experiment(config, [42])["runs"]
                    self.assertEqual(row["committed"], len(words))
                    self.assertGreater(row["counts"]["dispatch_stall:csr_serialize"], 0)

    def test_random_and_timing_are_paired_across_hardware_parameters(self):
        c = configure({"workload": {"instructions": 150}})
        b = configure({"workload": {"instructions": 150}, "basic_block": {"flushing": {"width": 4}}})
        p = make_workload(c, 42)
        self.assertEqual(p, make_workload(b, 42))
        self.assertEqual(sample_timing(p, c, 42), sample_timing(p, b, 42))
        self.assertNotEqual(p, make_workload(c, 43))
        self.assertTrue(any(len(insn.sources) > 1 for insn in p))


class AnalysisTests(unittest.TestCase):
    def test_validation_and_width_defaults(self):
        for changes, pattern in [
            ({"basic_block": {"merging": {"width": 0}}}, "merging.width"),
            ({"basic_block": {"flushing": {"width": True}}}, "flushing.width"),
            ({"basic_block": {"flushing": {"immediate_logical_invalidation": False}}}, "logical_invalidation"),
            ({"basic_block": {"registers": {"fp_physical": 32}}}, "fp_physical"),
            ({"simulation": {"unknown": 1}}, "unknown parameter"),
            ({"simulation": {"issue_width": 4}}, "unknown parameter simulation.issue_width"),
            ({"memory": {"l1": {"miss_probability": 2}}}, "miss_probability"),
            ({"memory": {"dram_latency": fixed(0)}}, "memory.dram_latency"),
            ({"execution": {"units": {"alu": {"latency": fixed(-1)}}}}, "execution.units.alu.latency"),
            ({"workload": {"type": "random", "instructions": None}}, "instructions"),
            ({"execution": {"units": {"fp": {"count": 0}}}}, "requires execution"),
        ]:
            with self.subTest(pattern=pattern), self.assertRaisesRegex(ValueError, pattern):
                configure(changes)
        with self.assertRaisesRegex(ValueError, "equal length"):
            distribution({"type": "weighted", "values": [1], "weights": []})
        with temporary_build() as tmp:
            path = Path(tmp) / "duplicate.yaml"
            path.write_text("simulation:\n  commit_width: 1\n  commit_width: 2\n")
            with self.assertRaisesRegex(ValueError, "duplicate YAML key"):
                load_config(path)
        self.assertIsNone(load_config(PACKAGE / "config.yaml")["simulation"]["cdb_width"])

    def test_storage_breakdown_and_independent_banks(self):
        c = configure({"basic_block": {"max_active_blocks": 4, "registers": {
            "integer_physical": 48, "fp_physical": 128}}})
        a, b, block = [estimate(c, name) for name in DEFAULT_ARCHITECTURES]
        for name in IDEAL_ARCHITECTURES:
            ideal = estimate(c, name)
            self.assertIsNone(ideal["rob_bits"])
            self.assertIsNone(ideal["total_bits"])
        self.assertEqual(a["register_file_bits"], (31 + 32) * 64)
        self.assertEqual(b["rob_bits"] - a["rob_bits"], 32 * 3)
        self.assertEqual(a["mapping_bits"], 0)
        self.assertEqual(block["register_file_bits"], (48 + 128) * 64)
        self.assertEqual(block["mapping_bits_per_block"], 31 * 6 + 32 * 7)
        self.assertEqual(block["ownership_bits"], (48 + 128) * 4)
        self.assertEqual(block["total_bits"], sum(v for k, v in block.items() if k in (
            "rob_bits", "register_file_bits", "mapping_bits", "ownership_bits",
            "checkpoint_bits", "additional_control_bits", "reservation_station_bits",
            "load_buffer_bits", "store_buffer_bits", "cdb_result_buffer_bits")))

    def test_paired_sweeps_and_serialization_with_identical_useful_work(self):
        c = configure({"workload": {"instructions": 100}, "branch": {"recovery_latency": fixed(1)}})
        grid = {"basic_block.merging.width": [1, 2], "basic_block.flushing.width": [1, 4]}
        r = experiment(c, [42, 43], grid)
        self.assertEqual(r, experiment(c, [42, 43], grid))
        self.assertEqual(len(r["runs"]), 24)
        self.assertEqual({run["committed"] for run in r["runs"]}, {100})
        self.assertEqual(len(r["paired_ipc_improvement"]), 12)
        self.assertTrue(all(row["ci_low"] <= row["mean"] <= row["ci_high"] for row in r["ipc_summary"]))
        self.assertEqual(len({row["ipc"] for row in r["runs"]
                              if row["architecture"] == ARCHITECTURES[0] and row["seed"] == 42}), 1)
        with temporary_build() as tmp:
            output = Path(tmp)
            write_tables(r, output)
            self.assertEqual(len(json.loads((output / "report.json").read_text())["runs"]), 24)
            with (output / "runs.csv").open() as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 24)
            self.assertIn("storage.total_bits", rows[0])
