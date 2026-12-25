# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
"""Exercise transfers using tiny stand-in archives, never a hardware tool."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import portable as flow
from profiles import cpu_settings, flow_settings, sv_package
from hardware_info import digest, read_hardware
from test_runner import Fabric, make_package, package


ROOT = Path(__file__).resolve().parents[1]


def run(*args, env=None, cwd=ROOT, fails=False):
    proc = subprocess.run(args, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if bool(proc.returncode) != fails:
        raise AssertionError(f"{args}: {proc.stdout}")
    return proc.stdout


def hwh(board, cfg):
    part, package, speed, _ = flow.PARTS[board].split("-")
    params = dict(PSU__CRL_APB__PL0_REF_CTRL__ACT_FREQMHZ=str(cfg["FREQ_MHZ"] * 0.99999),
                  PSU__MAXIGP0__DATA_WIDTH="32", C_MAXIGP0_DATA_WIDTH="32",
                  PSU__USE__M_AXI_GP0="1", PSU__FPGA_PL0_ENABLE="1")
    runner = {k: cfg[k] for k in ("IMEM_SIZE_BYTES", "DMEM_SIZE_BYTES", "FREQ_MHZ",
                                   "IMEM_LATENCY", "DMEM_LATENCY")}

    def module(name, values):
        args = "".join(f'<PARAMETER NAME="{k}" VALUE="{v}"/>' for k, v in values.items())
        return f'<MODULE MODTYPE="{name}"><PARAMETERS>{args}</PARAMETERS></MODULE>'

    return f'''<EDKSYSTEM>
        <SYSTEMINFO DEVICE="{part}" PACKAGE="{package}" SPEEDGRADE="-{speed}"
                    BOARD="xilinx.com:{flow.PRESETS[board]}"/>
        <MEMRANGE INSTANCE="len5" MASTERBUSINTERFACE="M_AXI_HPM0_FPD"
                  BASEVALUE="{cfg['PL_BASE']}" HIGHVALUE="{cfg['PL_BASE'] + cfg['PL_RANGE'] - 1}"/>
        {module("zynq_ultra_ps_e", params)}
        {module("len5_bd", runner)}
    </EDKSYSTEM>'''.encode()


class Portable(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=os.environ["FPGA_HW"])
        self.addCleanup(scratch.cleanup)
        self.work = Path(scratch.name)
        self.server = self.work / "server"
        self.dest = self.work / "exports"
        self.laptop = self.work / "laptop"
        self.package = self.dest / "hardware"
        self.overlay = self.dest / "pynq"

    def env(self, board, folder):
        return dict(os.environ, FPGA_BOARD_DIR=str(ROOT / "boards" / board),
                    FPGA_HW=str(folder), FPGA_EXPORT=str(self.dest), FPGA_BENCHMARK_HW="",
                    HARDWARE=str(self.package), RETIMING="1", FREQ_MHZ="50", IMEM_LATENCY="1",
                    DMEM_LATENCY="2", IMEM_SIZE_BYTES="65536", DMEM_SIZE_BYTES="262144")

    def fixture(self, board):
        server, client = self.env(board, self.server), self.env(board, self.laptop)
        for env in (server, client):
            run(sys.executable, "-B", "scripts/config.py", env=env)
        config = self.server / "config/map.tcl"
        cfg = {k: int(v) for k, v in re.findall(r"set (\w+) (\d+)", config.read_text())}
        data = hwh(board, cfg)
        bit, xsa = self.server / "len5.bit", self.server / "len5.xsa"
        bit.write_bytes(b"fixture only")
        with zipfile.ZipFile(xsa, "w") as z:
            z.writestr("wrapper.bit", bit.read_bytes())
            z.writestr("interconnect.hwh", "<EDKSYSTEM/>")
            z.writestr("system.hwh", data)
        edam = self.server / "fixture.eda.yml"
        edam.write_text(str(self.server))
        files = (bit, xsa, config, edam, ROOT / "rtl/runner_pkg.sv", ROOT / "len5_fpga.core", ROOT / "boards/system.tcl",
                 ROOT / "boards/runs.tcl", ROOT / "boards/reports.tcl", ROOT / f"boards/{board}/board.tcl")
        (self.server / "hardware.json").write_text(json.dumps({str(p): digest(p) for p in files}))
        return server, client, cfg, data

    def notebook(self, board, client, cfg):
        cases = package.select("all", "all", "all", False, True)
        make_package(self.laptop, dict(cfg, PL_CLOCK_HZ=50_000_000), cases)
        run(sys.executable, "-B", "scripts/portable.py", "export-benchmarks",
            env=dict(client, FPGA_SW=str(self.laptop)))
        upload = self.work / "upload" / "pynq"
        shutil.unpack_archive(self.dest / "pynq.zip", upload.parent)
        shutil.unpack_archive(self.laptop / "benchmarks.zip", upload)
        fabric = Fabric(dict(cfg, PL_CLOCK_HZ=49_999_500), cases)
        previous = Path.cwd()
        with patch.dict(sys.modules, pynq=fabric), patch.dict(os.environ, BOARD=board.upper()), \
                patch.object(sys, "path", [str(upload), *sys.path]), redirect_stdout(io.StringIO()):
            # Import only the generated driver and its uploaded support modules.
            for name in ("len5", "hardware_info", "uart"):
                sys.modules.pop(name, None)
            try:
                os.chdir(upload)
                kernel = {}
                for cell in json.loads(Path("LEN5.ipynb").read_text())["cells"]:
                    if cell["cell_type"] == "code":
                        exec(cell["source"], kernel)
                for name in ("len5", "hardware_info", "uart"):
                    self.assertEqual(Path(sys.modules[name].__file__).parent, upload)
            finally:
                os.chdir(previous)
        self.assertEqual(fabric.downloads, 1)
        self.assertEqual(fabric.commands, ["clear", "start"] * len(cases))
        self.assertEqual(json.loads((upload / "results/summary.json").read_text())["passed"], len(cases))

    def transfer(self, board):
        server, client, cfg, data = self.fixture(board)
        for target in ("export-hardware", "export-pynq"):
            run(sys.executable, "-B", "scripts/portable.py", target, env=server)
        for folder in (self.package, self.overlay):
            with zipfile.ZipFile(folder.with_suffix(".zip")) as z:
                self.assertEqual(set(z.namelist()), {folder.name + "/" + f.name for f in folder.iterdir()})
                self.assertIsNone(z.testzip())
            text = (folder / "hardware.json").read_text()
            self.assertNotIn(str(ROOT.parent), text)
            self.assertNotIn("fixture.eda.yml", text)
            info = read_hardware(folder / "hardware.json")
            self.assertEqual(info["config"], dict(cfg, PL_CLOCK_HZ=49999500))
            self.assertEqual((folder / "len5.hwh").read_bytes(), data)
        self.assertFalse((self.overlay / "len5.xsa").exists())
        for file in self.overlay.glob("*.py"):
            compile(file.read_text(), str(file), "exec")
        self.notebook(board, client, cfg)
        code = "from len5 import LEN5; LEN5('hardware.json')"
        run(sys.executable, "-B", "-c", code, cwd=self.overlay)
        for cli in ("run.py", "program.py"):
            run(sys.executable, "-B", cli, "--help", cwd=self.overlay)
        # The exported driver pins this exact map and checks both copied artifacts.
        manifest = self.overlay / "hardware.json"
        original = manifest.read_bytes()
        manifest.write_bytes(original + b" ")
        run(sys.executable, "-B", "-c", code, cwd=self.overlay, fails=True)
        manifest.write_bytes(original)
        (self.overlay / "len5.bit").write_bytes(b"foreign")
        run(sys.executable, "-B", "-c", code, cwd=self.overlay, fails=True)

        portable = (sys.executable, "-B", "scripts/portable.py", "import-hardware")
        run(*portable, env=client)
        run(sys.executable, "-B", "scripts/hardware.py", "check-xsa", env=client)
        local = (self.laptop / "hardware.json").read_text()
        self.assertNotIn(str(self.server), local)
        self.assertIn(str(self.laptop / "len5.xsa"), local)
        run(*portable, env=dict(client, RETIMING="0"), fails=True)
        run(sys.executable, "-B", "scripts/config.py",
            env=dict(client, FPGA_BENCHMARK_HW=str(self.package)), cwd=ROOT)
        self.assertIn("PL_CLOCK_HZ 49999500U", (self.laptop / "config/runner_map.h").read_text())
        run(sys.executable, "-B", "scripts/config.py",
            env=dict(client, FPGA_BENCHMARK_HW=str(self.package), IMEM_LATENCY="2"), fails=True)
        src = self.package / "hardware.json"
        info = json.loads(src.read_text())
        info["config"]["LEN5_CONFIG_ID"] ^= 1
        src.write_text(json.dumps(info))
        run(*portable, env=client, fails=True)
        run(sys.executable, "-B", "scripts/config.py",
            env=dict(client, FPGA_BENCHMARK_HW=str(self.package)), fails=True)
        info["config"]["LEN5_CONFIG_ID"] = cfg["LEN5_CONFIG_ID"]
        original = info["sources"].copy()
        info["sources"]["../outside"] = "test"
        src.write_text(json.dumps(info))
        self.assertIn("Invalid hardware source path", run(*portable, env=client, fails=True))
        info["sources"] = original
        info["sources"]["fpga/rtl/runner_pkg.sv"] = "wrong"
        src.write_text(json.dumps(info))
        self.assertIn("source mismatch", run(*portable, env=client, fails=True))
        (self.package / "len5.xsa").write_bytes(b"corrupt")
        self.assertIn("mismatched len5.xsa", run(*portable, env=client, fails=True))
        self.assertEqual((self.laptop / "hardware.json").read_text(), local)
        (self.laptop / "len5.bit").write_bytes(b"stale")
        run(sys.executable, "-B", "scripts/hardware.py", "check-xsa", env=client, fails=True)

    def test_kr260(self):
        self.transfer("kr260")

    def test_zcu104(self):
        self.transfer("zcu104")

    def test_guard_wrong_board_mapping_and_width(self):
        _, _, cfg, data = self.fixture("kr260")
        for bad in (data.replace(b'xck26', b'xczu7ev'), data.replace(b'HPM0', b'HPM1'),
                    data.replace(b'DATA_WIDTH" VALUE="32', b'DATA_WIDTH" VALUE="64'),
                    data.replace(b'IMEM_LATENCY" VALUE="1', b'IMEM_LATENCY" VALUE="2')):
            with self.assertRaises(ValueError):
                flow.check_hwh(bad, "kr260", cfg)
        with self.assertRaises(ValueError):
            flow.check_hwh(data, "zcu104", cfg)
        # A valid checksum for each file cannot make unrelated bitstreams a pair.
        (self.server / "len5.bit").write_bytes(b"another build")
        with self.assertRaisesRegex(ValueError, "bitstream differs"):
            flow.inspect_xsa(self.server)

    def test_no_implicit_build(self):
        profile = self.work / "portable.config"
        template = (ROOT / "fpga.config").read_text()
        env = dict(os.environ, MAKEFLAGS="", GNUMAKEFLAGS="", MAKEOVERRIDES="")
        make = ("make", "-n", f"FPGA_CONFIG={profile}", f"LEN5_CONFIG={ROOT / 'len5.config'}")
        for board in flow.PARTS:
            profile.write_text(re.sub(r"^BOARD\s*=.*$", f"BOARD={board}", template, flags=re.M))
            plan = run(*make, "export-pynq", "export-benchmarks", "export-hardware", "import-hardware", env=env)
            self.assertNotRegex(plan, r"\b(vivado|vitis|xsdb|fusesoc|hardware\.py)\b")
            plan = run(*make, "bitstream", "pynq", "export-hardware", env=env)
            self.assertEqual(plan.count("fusesoc run"), 1)
            self.assertRegex(plan, rf"(?s)rm -f .*hardware\.json.*fusesoc run .*--target={board} .*portable\.py export-pynq")
            # FPGA_BOARD selects the target, build directory and guards instead of the profile.
            for other in flow.PARTS:
                plan = run(*make, "pynq", f"FPGA_BOARD={other}", env=env)
                self.assertEqual(re.findall(r"--target=(\w+)", plan), [other])
                shown = run("make", "-s", *make[2:], f"FPGA_BOARD={other}", "help", env=env)
                self.assertIn(f"build/fpga/{other} ", shown)
            run(*make, "help", "FPGA_BOARD=pynq-z2", env=env, fails=True)
            run(*make, "program", "FPGA_BOARD=zcu104", env=env, fails=True)
            run(*make, "program", "FPGA_BOARD=kr260", env=env)
            if board == "zcu104":
                run(*make, "program", env=env, fails=True)
        for setting in ("BOARD=kr260", "FREQ_MHZ=100", "FPU_PIPE_CONFIG=3", "SUITE=all", "TYPO=1"):
            run(*make, "help", setting, env=env, fails=True)

    def test_board_repo(self):
        with patch.dict(os.environ, BOARD_REPO=""):
            self.assertEqual(flow.hardware.board_inputs(), {})
        repo = self.work / "board-files"
        with patch.dict(os.environ, BOARD_REPO=str(self.work / "board files")):
            with self.assertRaisesRegex(SystemExit, "spaces"):
                flow.hardware.board_inputs()
        with patch.dict(os.environ, BOARD_REPO=str(repo)):
            for board, folder in (("zcu104", "zcu104/1.1"), ("kr260", "kr260_som/2.0")):
                with patch.object(flow.hardware, "board", ROOT / "boards" / board):
                    with self.assertRaisesRegex(SystemExit, "BOARD_REPO"):
                        flow.hardware.board_inputs()
                    files = repo / folder
                    files.mkdir(parents=True)
                    (files / "board.xml").touch()
                    preset = files / "preset.xml"
                    preset.touch()
                    previous = flow.hardware.board_inputs()
                    preset.write_text("changed")
                    self.assertNotEqual(flow.hardware.board_inputs(), previous)

    def test_cdb_rows(self):
        cpu = self.work / "cdb.config"
        settings = "ISSUE_WIDTH=2\nALU_NUM_UNITS=2\nNUM_CDB=2\nCDB_ROW0=STORE,MUL,ALU\n"
        cpu.write_text(settings + "CDB_ROW1=ALU[1],BR,LOAD,DIV,FPU\n")
        values, digest = cpu_settings(cpu)
        self.assertEqual(values["CDB_ROW1"], "64'h70602030c")
        self.assertIn("cfg.CDB_ROWS[0] = 64'h40501;", sv_package(values))
        self.assertIn("cfg.CDB_ROWS[1] = 64'h70602030c;", sv_package(values))
        cpu.write_text(settings + "CDB_ROW1=0x70602030c\n")
        self.assertEqual(cpu_settings(cpu)[1], digest)

    def test_profile_selection(self):
        profile = self.work / "flow settings.config"
        cpu = self.work / "processor settings.config"
        settings = flow_settings(ROOT / "fpga.config")
        settings.pop("BOARD_REPO")
        profile.write_text("".join(f"{k}={v}\n" for k, v in settings.items()))
        self.assertEqual(flow_settings(profile)["BOARD_REPO"], "")
        settings["BOARD_REPO"] = "../build/board files"
        settings.update(BOARD="kr260", FREQ_MHZ="100", RETIMING="1", VIVADO_THREADS="8")
        env = dict(os.environ, MAKEFLAGS="", GNUMAKEFLAGS="", MAKEOVERRIDES="",
                   FREQ_MHZ="30", FPU_PIPE_CONFIG="AFTER")

        def selected():
            profile.write_text("".join(f"{k}={v}\n" for k, v in settings.items()))
            plan = run("make", "-s", f"FPGA_CONFIG={profile}", f"LEN5_CONFIG={cpu}", "help", env=env)
            return plan.split("Hardware ")[-1].strip()

        cpu.write_text("FPU_PIPE_CONFIG=DISTRIBUTED\nFPU_SPILL_SKIP=0\n")
        original = selected()
        self.assertEqual(flow_settings(profile)["BOARD_REPO"], str(ROOT.parent / "build/board files"))
        self.assertRegex(original, r"^100MHz-.*-retimed-cpu[0-9a-f]{12}$")
        values, digest = cpu_settings(cpu)
        self.assertTrue(original.endswith(digest[:12]))
        self.assertIn("cfg.FPU_PIPE_CONFIG = 32'h3;", sv_package(values))
        self.assertIn("cfg.FPU_SPILL_SKIP = 1'h0;", sv_package(values))
        settings.update(SUITE="embench", VIVADO_THREADS="1", SMOKE="1")
        cpu.write_text("FPU_SPILL_SKIP = 0\nFPU_PIPE_CONFIG = 3 # same placement\n")
        self.assertEqual(selected(), original)
        for change in ("FPU_SPILL_SKIP=1\nFPU_PIPE_CONFIG=3", "FPU_SPILL_SKIP=0\nFPU_PIPE_CONFIG=0"):
            cpu.write_text(change)
            self.assertNotEqual(selected(), original)
        cpu.write_text("LDBUFF_PIPE_DEP_EN=0\n")
        direct = selected()
        cpu.write_text("LDBUFF_PIPE_DEP_EN=1\n")
        self.assertNotEqual(selected(), direct)
        self.assertIn("cfg.LDBUFF_PIPE_DEP_EN = 1'h1;", sv_package(cpu_settings(cpu)[0]))
        for bad in ("FPU_PIPE_CONFIG=4", "FPU_PIPE_CONFIG=bad", "FPU_SPILL_SKIP=2", "LDBUFF_PIPE_DEP_EN=2",
                    "BOOT_PC=0", "UNRECOGNIZED=0", "ISSUE_WIDTH=1\nISSUE_WIDTH=2"):
            cpu.write_text(bad)
            run("make", "-n", f"LEN5_CONFIG={cpu}", "synth", env=env, fails=True)
        for bad in ("BOARD=zcu104", "MISSPELLED=1"):
            profile.write_text((ROOT / "fpga.config").read_text() + "\n" + bad)
            run("make", "-n", f"FPGA_CONFIG={profile}", "synth", env=env, fails=True)


if __name__ == "__main__":
    unittest.main()
