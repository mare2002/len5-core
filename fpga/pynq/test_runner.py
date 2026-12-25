# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
"""Exercise the exported notebook and CLI APIs against a CPU-only PYNQ model."""
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

HERE = Path(__file__).resolve().parent
FPGA = HERE.parent
sys.path[:0] = [str(HERE), str(FPGA / "arm"), str(FPGA)]
from firmware import package
from scripts import config
from len5 import LEN5
import uart


def make_package(directory, cfg, cases):
    """Use the real packer format with tiny, identifiable images and shared words."""
    payload = bytearray()
    segments = []
    for index, case in enumerate(cases, 1):
        code = struct.pack("<I", index) + bytes(380) + b"\x13\x00\x00\x00"
        data = b"\x11\x22\x33\x44\x55" if case["suite"] == "coremark" else b"\x99"
        records = [(0, 0, code, len(code)), (1, 1, data[:1], 1), (1, 2, data[1:], 30)]
        case.update(entry=cfg["BOOT_PC"], stack=8, heap=8, bss=15-len(data), data=len(data),
                    imem=len(code), dmem=32, sha256=hashlib.sha256(code + data).hexdigest(),
                    crc32=zlib.crc32(code + data), timeout_ms=3, first_segment=len(segments),
                    segment_count=len(records), segments=[])
        for bank, offset, blob, size in records:
            segment = dict(bank=bank, offset=offset, file_size=len(blob), mem_size=size,
                           payload_offset=len(payload), paddr=cfg[package.BANKS[bank] + "_BASE_ADDR"] + offset)
            payload.extend(blob)
            segments.append(segment)
            case["segments"].append(segment)
    keys = ("IMEM_BASE_ADDR DMEM_BASE_ADDR IMEM_SIZE_BYTES DMEM_SIZE_BYTES SERIAL_ADDR EXIT_ADDR "
            "BOOT_PC FREQ_MHZ PL_CLOCK_HZ LOG_SIZE_BYTES IMEM_LATENCY DMEM_LATENCY RAM_IMPL LEN5_CONFIG_ID").split()
    package.emit(directory, {k: cfg[k] for k in keys}, cases, segments, payload)


class Fabric:
    """Single overlay and persistent RAM. Only control accesses are legal in RUN."""

    def __init__(self, cfg, cases):
        self.cfg = cfg
        self.cases = cases
        self.r = {cfg["REG_" + name]: cfg[key] for name, key in {
            "ID": "RUNNER_ID", "VERSION": "RUNNER_VERSION", "IMPL": "RAM_IMPL", "BOOT_PC": "BOOT_PC",
            "IMEM_BASE": "IMEM_BASE_ADDR", "DMEM_BASE": "DMEM_BASE_ADDR", "FREQ_MHZ": "FREQ_MHZ",
            "IMEM_SIZE": "IMEM_SIZE_BYTES", "DMEM_SIZE": "DMEM_SIZE_BYTES", "LOG_SIZE": "LOG_SIZE_BYTES"
        }.items()}
        self.r[cfg["REG_LATENCY"]] = cfg["DMEM_LATENCY"] << 16 | cfg["IMEM_LATENCY"]
        self.r.update({cfg["REG_SESSION"]: 17, cfg["REG_RUNS"]: 9, cfg["REG_STATUS"]: 5,
                       cfg["REG_FAULT"]: 0, cfg["REG_EXIT"]: 0, cfg["REG_COUNT"]: 7})
        self.ram = bytearray(b"\xaa") * cfg["PL_RANGE"]
        self.commands = []
        self.error = ""
        self.downloads = 0
        self.unverified = set()
        self.ip_dict = {"len5": dict(phys_addr=cfg["PL_BASE"], addr_range=cfg["PL_RANGE"])}
        self.Clocks = SimpleNamespace(fclk0_mhz=cfg["PL_CLOCK_HZ"] / 1e6)
        self.PL = SimpleNamespace(bitfile_name=None)

    def Overlay(self, path, download=True):
        self.bitfile_name = str(path)
        if download:
            self.download()
        return self

    def download(self):
        self.downloads += 1
        self.PL.bitfile_name = self.bitfile_name

    def is_loaded(self):
        return self.PL.bitfile_name == self.bitfile_name

    def MMIO(self, base, length):
        assert self.is_loaded()
        assert (base, length) == (self.cfg["PL_BASE"], self.cfg["PL_RANGE"])
        return self

    def bank(self, addr):
        return any(self.cfg[b+"_OFFSET"] <= addr < self.cfg[b+"_OFFSET"] + self.cfg[b+"_SIZE_BYTES"]
                   for b in package.BANKS)

    def read(self, addr):
        c = self.cfg
        assert addr % 4 == 0
        if self.error == "interrupt" and addr == c["REG_STATUS"] and self.r[addr] == c["STATUS_RUNNING"]:
            raise KeyboardInterrupt
        if addr in self.r:
            return self.r[addr]
        assert self.r[c["REG_STATUS"]] & c["STATUS_READY"]
        if self.bank(addr):
            self.unverified.discard(addr)
        else:
            assert 0 <= addr - c["LOG_OFFSET"] < min(c["LOG_SIZE_BYTES"], self.r[c["REG_COUNT"]])
        word, = struct.unpack_from("<I", self.ram, addr)
        if addr == c["IMEM_OFFSET"] and self.error == "corrupt":
            self.error = ""
            return word ^ 1
        return word

    def write(self, addr, value):
        c, r = self.cfg, self.r
        assert addr % 4 == 0
        if addr == c["REG_CMD"] and value == c["CMD_ABORT"]:
            self.commands.append("abort")
            if self.error != "stuck":
                r[c["REG_STATUS"]] = 5 | c["STATUS_ERROR"] | c["STATUS_ABORTED"]
                self.error = ""
            return
        assert r[c["REG_STATUS"]] & c["STATUS_READY"]
        if addr == c["REG_SESSION"]:
            r[addr] = value
        elif addr == c["REG_CMD"] and value == c["CMD_CLEAR"]:
            self.commands.append("clear")
            r[c["REG_STATUS"]] = c["STATUS_READY"]
            r[c["REG_COUNT"]] = 7 if self.error == "stale" else 0
            r[c["REG_EXIT"]] = r[c["REG_FAULT"]] = 0
            self.unverified.clear()
        elif addr == c["REG_CMD"] and value == c["CMD_START"]:
            assert self.commands[-1] == "clear" and not self.unverified
            assert r[c["REG_COUNT"]] == 0 and r[c["REG_SESSION"]]
            self.commands.append("start")
            self.start()
        else:
            assert self.commands[-1] == "clear" and self.bank(addr)
            self.unverified.add(addr)
            struct.pack_into("<I", self.ram, addr, value)

    def start(self):
        c, r = self.cfg, self.r
        r[c["REG_RUNS"]] = (r[c["REG_RUNS"]] + 1) & 0xffffffff
        index, = struct.unpack_from("<I", self.ram, c["IMEM_OFFSET"])
        assert 1 <= index <= len(self.cases)
        imem = c["IMEM_OFFSET"]
        assert self.ram[imem+4:imem+388] == bytes(380) + b"\x13\x00\x00\x00"
        case = self.cases[index - 1]
        coremark = case["suite"] == "coremark"
        data = b"\x11\x22\x33\x44\x55" if coremark else b"\x99"
        dmem = c["DMEM_OFFSET"]
        assert self.ram[dmem:dmem+32] == (b"\xaa" + data).ljust(32, b"\0")
        self.ram[dmem+16:dmem+32] = b"\xbb" * 16  # Dirty the stack and heap between images.
        if self.error in ("stuck", "timeout", "interrupt"):
            r[c["REG_STATUS"]] = c["STATUS_RUNNING"]
            return
        error, self.error = self.error, ""
        r[c["REG_STATUS"]] = c["STATUS_READY"] | c["STATUS_DONE"]
        if error == "lost":
            r[c["REG_SESSION"]] += 1
        if error == "overflow":
            r[c["REG_STATUS"]] |= c["STATUS_OVERFLOW"]
        if error == "fault":
            r[c["REG_STATUS"]] |= c["STATUS_ERROR"]
            r[c["REG_FAULT"]] = 0xfeed
        r[c["REG_EXIT"]] = int(error == "exit")
        text = ""
        cycles = 12345
        if coremark:
            crcs = ("18f2", "e3c1", "0747", "8d84") if case["mode"].endswith("validation") else (
                "e9f5", "e714", "1fd7", "8e3a")
            text = "seedcrc : 0x%s\n[0]crclist : 0x%s\n[0]crcmatrix : 0x%s\n[0]crcstate : 0x%s\n" % crcs
            if error == "crc":
                text = text.replace("e714", "dead")
            if not case["mode"].startswith("smoke-"):
                cycles = c["PL_CLOCK_HZ"] * 10 - int(error == "short")
        if error != "missing":
            text += f"LEN5 {cycles} 1234 {case['iterations'] or 1000} {int(error != 'invalid')}\n"
        self.ram[c["LOG_OFFSET"]:c["LOG_OFFSET"]+len(text)] = text.encode()
        r[c["REG_COUNT"]] = c["LOG_SIZE_BYTES"] + 1 if error == "count" else len(text)


class TestRunner(unittest.TestCase):
    def setUp(self):
        build = FPGA.parent / "build/fpga"
        build.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=build)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.hardware = self.root / "hardware.json"
        self.bench = self.root / "benchmarks"
        self.bench.mkdir()
        self.manifest = self.bench / "manifest.json"
        with patch.dict(os.environ, FPGA_HW=str(self.root), FPGA_BENCHMARK_HW="", FREQ_MHZ="50", IMEM_LATENCY="1",
                        DMEM_LATENCY="2", IMEM_SIZE_BYTES="65536", DMEM_SIZE_BYTES="262144"):
            config.generate()
        text = (self.root / "config/map.tcl").read_text()
        self.cfg = {k: int(v) for k, v in re.findall(r"set (\w+) (\d+)", text)}
        self.cfg["PL_CLOCK_HZ"] = 49_999_500
        self.cases = package.select("all", "all", "all", False, True)
        make_package(self.bench, dict(self.cfg, PL_CLOCK_HZ=50_000_000), self.cases)
        for context in (patch.dict(sys.modules), patch.dict(os.environ), patch("sys.stdout", io.StringIO())):
            context.start()
            self.addCleanup(context.stop)
        self.configure("kr260")

    def configure(self, board):
        os.environ["BOARD"] = board.upper()
        files = {}
        for name in ("len5.bit", "len5.hwh"):
            (self.root / name).write_bytes(name.encode())
            files[name] = hashlib.sha256(name.encode()).hexdigest()
        part = {"kr260": "xck26-sfvc784-2LV-c", "zcu104": "xczu7ev-ffvc1156-2-e"}[board]
        self.hardware.write_text(json.dumps(dict(schema=1, board=board, part=part, retiming=1,
                                                 config=self.cfg, files=files)))
        self.pl = sys.modules["pynq"] = Fabric(self.cfg, self.cases)

    def program(self):
        fpga = LEN5(self.hardware)
        fpga.program()
        fpga.load_benchmarks(self.bench)
        return fpga

    def test_notebook(self):
        for board in ("kr260", "zcu104"):
            with self.subTest(board=board):
                self.configure(board)
                fpga = self.program()
                self.assertEqual(fpga.info()["board"], board)
                self.assertEqual(fpga.list_benchmarks(), [c["id"] for c in self.cases])
                result = fpga.run_all()
                self.assertEqual([r["id"] for r in result.cases], [case["id"] for case in self.cases])
                self.assertEqual(result.summary()["passed"], 24)
                self.assertEqual(result.groups["TOTAL/standard"]["passed"], 21)
                self.assertEqual(result.groups["DIAGNOSTIC/repeat"]["passed"], 3)
                self.assertEqual(result.groups["SUITE/coremark"]["passed"], 2)
                self.assertEqual(result.groups["SUITE/embench"]["passed"], 19)
                self.assertEqual(result.metadata["firmware_clock_hz"], 50_000_000)
                self.assertEqual(result.metadata["pl_clock_hz"], 49_999_500)
                self.assertEqual(result.metadata["hwh_clock_hz"], 49_999_500)
                self.assertEqual(self.pl.commands, ["clear", "start"] * 24)
                self.assertEqual([r["run"] for r in result.cases], list(range(10, 34)))
                self.assertEqual(len({r["session"] for r in result.cases}), 1)
                for case, row in zip(self.cases, result.cases):
                    self.assertTrue(row["verified"])
                    self.assertEqual(row["image"], case["sha256"])
                    self.assertEqual(row["bytes"], len(row["output"].encode()))
                self.assertEqual(result.cases[0]["cycles"], 499995000)
                self.assertEqual(result.cases[0]["instructions"], 1234)
                self.assertEqual(result.cases[0]["seconds"], 10)
                self.assertEqual(result.cases[-1]["cycles"], 12345)
                self.assertEqual(fpga.run_benchmark("matmult-int").summary()["passed"], 1)
                self.assertEqual(fpga.run_suite("coremark").summary()["passed"], 2)
                with self.assertRaises(ValueError):
                    fpga.run_case("embench/missing")
                self.assertEqual(self.pl.downloads, 1)

    def test_notebook_interruption(self):
        fpga = self.program()
        self.pl.error = "interrupt"
        with self.assertRaises(KeyboardInterrupt):
            fpga.run_case("coremark/performance")
        self.assertEqual(self.pl.commands, ["clear", "start", "abort"])
        self.assertEqual(fpga.run_case("coremark/validation").summary()["status"], "PASS")
        self.assertEqual(self.pl.downloads, 1)

    @unittest.skipUnless(os.getenv("PYNQ_REPLAY"), "set PYNQ_REPLAY to a bundle with simulation/raw.log")
    def test_uart_replay(self):
        """Replay an existing Verilator session. Verify all writes against its packaged ELF data."""
        source = Path(os.environ["PYNQ_REPLAY"])
        payload = (source / "payload.bin").read_bytes()
        manifest = json.loads((source / "manifest.json").read_text())
        # Archived runs from before portable export have no bundle digest.
        manifest.setdefault("payload_sha256", hashlib.sha256(payload).hexdigest())
        # Old logs have no CPU identity. Bind the replay fixture to a placeholder
        # on both sides without relaxing the live driver's profile check.
        manifest["config"].setdefault("LEN5_CONFIG_ID", 0)
        rows, summary = [], dict(groups={}, diagnostics=[])
        uart.parse((source / "simulation/raw.log").read_bytes(), manifest, rows, summary)
        self.cfg.update(manifest["config"])
        self.configure("kr260")
        self.manifest.write_text(json.dumps(manifest))
        (self.bench / "payload.bin").write_bytes(payload)
        replay = iter(zip(manifest["cases"], rows))

        def start():
            c, r, ram = self.cfg, self.pl.r, self.pl.ram
            case, row = next(replay)
            for s in case["segments"]:
                addr = c[package.BANKS[s["bank"]] + "_OFFSET"] + s["offset"]
                start, size = s["payload_offset"], s["mem_size"]
                expected = payload[start:start+s["file_size"]].ljust(size, b"\0")
                self.assertEqual(ram[addr:addr+size], expected, case["id"])
            body = row["output"].encode()
            ram[c["LOG_OFFSET"]:c["LOG_OFFSET"]+len(body)] = body
            r[c["REG_RUNS"]] += 1
            r[c["REG_COUNT"]] = len(body)
            r[c["REG_STATUS"]] = int(row["flags"], 0)
            r[c["REG_FAULT"]] = int(row["fault"], 0)
            r[c["REG_EXIT"]] = int(row["exit"])

        self.pl.start = start
        results = self.program().run_all()
        self.assertEqual(self.pl.downloads, 1)
        self.assertEqual(results.groups, summary["groups"])
        self.assertEqual(len(results.cases), len(rows))
        for original, current in zip(rows, results.cases):
            for field in ("id", "image", "validation", "exit", "bytes", "output", "cycles",
                          "instructions", "iterations", "status"):
                self.assertEqual(original[field], str(current[field]), (original["id"], field))

    def test_recovery(self):
        for error, status in (("timeout", "TIMEOUT PASS"), ("stuck", "TIMEOUT NOT_RUN"),
                              ("lost", "FAIL NOT_RUN"), ("corrupt", "FAIL PASS"),
                              ("stale", "NOT_RUN NOT_RUN"), ("overflow", "FAIL PASS"),
                              ("count", "FAIL PASS"), ("invalid", "FAIL PASS"),
                              ("missing", "FAIL PASS"), ("crc", "FAIL PASS"),
                              ("short", "FAIL PASS"), ("fault", "FAIL PASS"), ("exit", "FAIL PASS")):
            with self.subTest(error=error):
                self.configure("kr260")
                fpga = self.program()
                self.pl.error = error
                result = fpga.run_suite("coremark")
                self.assertEqual([r["status"] for r in result.cases], status.split())
                self.assertTrue(result.cases[0]["reason"])
                self.assertEqual(result.summary()["status"], "FAIL")
                self.assertEqual(self.pl.commands.count("abort"), int(error in ("timeout", "stuck")))
                starts = 0 if error == "stale" else 1 if error in ("lost", "corrupt", "stuck") else 2
                self.assertEqual(self.pl.commands.count("start"), starts)
                self.assertEqual(self.pl.downloads, 1)

    def test_bad_image(self):
        original = self.manifest.read_text()
        for bad in ("entry", "oversize", "overlap", "crc32", "sha256", "payload", "stack"):
            with self.subTest(bad=bad):
                self.configure("kr260")
                manifest = json.loads(original)
                case = manifest["cases"][0]
                tail = case["segments"][-1]
                if bad == "oversize":
                    tail["offset"] = self.cfg["DMEM_SIZE_BYTES"] - 1
                elif bad == "overlap":
                    tail["offset"] = 1
                elif bad == "payload":
                    tail["payload_offset"] = manifest["payload_size"]
                elif bad == "sha256":
                    case[bad] = "0" * 64
                else:
                    case[bad] = 0
                self.manifest.write_text(json.dumps(manifest))
                result = self.program().run_suite("coremark")
                self.assertEqual([r["status"] for r in result.cases], ["FAIL", "PASS"])
                self.assertEqual(self.pl.commands, ["clear", "start"])

    def test_bad_package(self):
        fpga = self.program()
        original = self.manifest.read_text()
        for bad in ("duplicate", "count", "config", "processor", "payload"):
            with self.subTest(bad=bad):
                manifest = json.loads(original)
                if bad == "duplicate":
                    manifest["cases"][1]["id"] = manifest["cases"][0]["id"]
                elif bad == "count":
                    manifest["case_count"] -= 1
                elif bad == "config":
                    manifest["config"]["BOOT_PC"] += 4
                elif bad == "processor":
                    manifest["config"]["LEN5_CONFIG_ID"] ^= 1
                else:
                    manifest["payload_sha256"] = "0" * 64
                self.manifest.write_text(json.dumps(manifest))
                with self.assertRaises(ValueError):
                    fpga.load_benchmarks(self.bench)
                with self.assertRaises(ValueError):
                    fpga.run_all()  # A failed reload must not reuse the previous bundle.
                self.assertEqual(self.pl.commands, [])

    def test_unsupported(self):
        manifest = json.loads(self.manifest.read_text())
        valid, skipped = manifest["cases"][:2]
        skipped.update(unsupported="compile_error", sha256="-", segment_count=0, segments=[])
        manifest.update(cases=[valid, skipped], case_count=2, unsupported=[skipped["id"]],
                        segment_count=valid["segment_count"])
        self.manifest.write_text(json.dumps(manifest))
        results = self.program().run_all()
        self.assertEqual([r["status"] for r in results.cases], ["PASS", "UNSUPPORTED"])
        self.assertEqual(results.summary()["status"], "FAIL")
        self.assertEqual(results.summary()["unsupported"], 1)
        self.assertEqual(self.pl.commands, ["clear", "start"])

    def test_hardware_guards(self):
        for bad in ("bitstream", "board", "clock", "id", "latency", "unprogrammed", "address"):
            with self.subTest(bad=bad):
                self.configure("kr260")
                if bad == "bitstream":
                    (self.root / "len5.bit").write_bytes(b"other")
                elif bad == "board":
                    os.environ["BOARD"] = "ZCU104"
                elif bad == "clock":
                    self.pl.Clocks.fclk0_mhz = 100
                elif bad == "address":
                    self.pl.ip_dict["len5"]["phys_addr"] += 0x400000
                elif bad in ("id", "latency"):
                    self.pl.r[self.cfg["REG_" + bad.upper()]] += 1
                with self.assertRaises((ValueError, RuntimeError)):
                    fpga = LEN5(self.hardware)
                    if bad == "unprogrammed":
                        fpga.attach()
                    else:
                        fpga.program()
                if bad in ("bitstream", "board", "unprogrammed", "address"):
                    self.assertEqual(self.pl.downloads, 0)
                self.assertEqual(self.pl.commands, [])

        # Another notebook may have replaced the PL since the last selection.
        self.configure("kr260")
        fpga = self.program()
        state = SimpleNamespace(bitfile_name=self.pl.PL.bitfile_name, bitfile_hash="stale")
        api = SimpleNamespace(global_state_file_exists=lambda: True, bitstream_hash=lambda path: "new",
                              load_global_state=lambda: state)
        with patch.dict(sys.modules, {"pynq.pl_server.global_state": api}):
            with self.assertRaises(ValueError):
                fpga.run_all()
        self.pl.PL.bitfile_name = str(self.root / "other.bit")
        with self.assertRaises(ValueError):
            fpga.run_all()
        self.assertEqual(self.pl.downloads, 1)
        self.assertEqual(self.pl.commands, [])

    def cli(self, name, *args):
        script = shutil.copy(HERE / name, self.root)
        with patch.object(sys, "argv", [name, *args]):
            runpy.run_path(str(script), run_name="__main__")

    def test_cli(self):
        self.cli("program.py")
        dest = self.root / "results"
        args = ["--benchmark", "matmult-int"]
        self.cli("run.py", *args)
        with (dest / "results.csv").open(newline="") as csv_file:
            row, = csv.DictReader(csv_file)
        self.assertEqual(row["id"], "embench/matmult-int")
        self.assertEqual(row["status"], "PASS")
        self.assertIn("LEN5 12345", (dest / "results.json").read_text())
        self.assertEqual(json.loads((dest / "summary.json").read_text())["status"], "PASS")
        self.pl.error = "invalid"
        with self.assertRaises(SystemExit) as exc:
            self.cli("run.py", *args)
        self.assertEqual(exc.exception.code, 1)
        self.assertEqual(json.loads((dest / "summary.json").read_text())["status"], "FAIL")
        self.assertEqual(self.pl.downloads, 1)


if __name__ == "__main__":
    unittest.main()
