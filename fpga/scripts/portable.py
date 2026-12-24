# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
"""Transfer a verified hardware build or software bundle without running AMD tools."""
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from xml.etree import ElementTree as ET
import zipfile

import hardware

root, hw, board = hardware.root, hardware.hw, hardware.board.name
sys.path.insert(0, str(root / "pynq"))
from hardware_info import PARTS, digest, read_hardware

PRESETS = {"kr260": "kr260_som:part0:2.0", "zcu104": "zcu104:part0:1.1"}
MAP = hw / "config/map.tcl"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_hwh(data, board_name, cfg):
    """Use the top-level handoff, never the nested SmartConnect block design."""
    doc = ET.fromstring(data)
    info = doc.find("SYSTEMINFO")
    require(info is not None and info.get("BOARD") == "xilinx.com:" + PRESETS[board_name],
            "Wrong XSA board preset")
    part = info.get("DEVICE", "") + "-" + info.get("PACKAGE", "") + info.get("SPEEDGRADE", "")
    require(part.lower() == PARTS[board_name].rsplit("-", 1)[0].lower(), "Wrong device or speed grade")
    windows = [m for m in doc.iter("MEMRANGE") if m.get("INSTANCE", "").split("/")[-1] == "len5"]
    require(len(windows) == 1, "Expected one LEN5 window")
    window = windows[0]
    require(window.get("MASTERBUSINTERFACE") == "M_AXI_HPM0_FPD" and
            int(window.get("BASEVALUE", "0"), 0) == cfg["PL_BASE"] and
            int(window.get("HIGHVALUE", "0"), 0) + 1 == cfg["PL_BASE"] + cfg["PL_RANGE"],
            "Wrong LEN5 AXI aperture")

    def params(module):
        return {p.get("NAME"): p.get("VALUE") for p in doc.findall(
            f".//MODULE[@MODTYPE='{module}']/PARAMETERS/PARAMETER")}

    ps = params("zynq_ultra_ps_e")
    require(ps.get("PSU__USE__M_AXI_GP0") == "1" and ps.get("PSU__FPGA_PL0_ENABLE") == "1"
            and ps.get("PSU__MAXIGP0__DATA_WIDTH") == ps.get("C_MAXIGP0_DATA_WIDTH") == "32",
            "Expected PL0 and 32-bit HPM0")
    runner = params("len5_bd")
    for key in ("FREQ_MHZ", "IMEM_SIZE_BYTES", "DMEM_SIZE_BYTES", "IMEM_LATENCY", "DMEM_LATENCY"):
        require(int(runner.get(key, "-1")) == cfg[key], f"HWH mismatch for {key}")
    mhz = float(ps["PSU__CRL_APB__PL0_REF_CTRL__ACT_FREQMHZ"])
    require(abs(mhz - cfg["FREQ_MHZ"]) <= cfg["FREQ_MHZ"] * .001, "Wrong PL0 clock")
    return round(mhz * 1000000)


def inspect_xsa(directory):
    cfg = {k: int(v) for k, v in re.findall(r"^set (\w+) (\d+)$", MAP.read_text(), re.M)}
    with zipfile.ZipFile(directory / "len5.xsa") as archive:
        bits = [n for n in archive.namelist() if n.endswith(".bit")]
        require(len(bits) == 1 and archive.read(bits[0]) == (directory / "len5.bit").read_bytes(),
                "Programming bitstream differs from XSA")
        handoffs = (archive.read(n) for n in archive.namelist() if n.endswith(".hwh"))
        tops = [data for data in handoffs if ET.fromstring(data).find(".//MODULE[@MODTYPE='len5_bd']") is not None]
        require(len(tops) == 1, "Expected exactly one top-level LEN5 HWH in XSA")
    cfg["PL_CLOCK_HZ"] = check_hwh(tops[0], board, cfg)
    return tops[0], cfg


def relative_sources():
    # The server already checked the generated Edalize manifest. Its paths are
    # host-specific. Preserve every actual source hash and compare the map separately.
    sources = {}
    for name, checksum in json.loads(hardware.handoff.read_text()).items():
        path = Path(name)
        if hw in path.parents:
            continue
        sources[str(path.relative_to(root.parent))] = checksum
    return sources


def local_sources(sources):
    """Translate a portable receipt into the same local checks used after make xsa."""
    repo = root.parent.resolve()
    required = {"fpga/rtl/runner_pkg.sv", "fpga/len5_fpga.core", "fpga/boards/kr260/hardware.tcl",
                "fpga/boards/system.tcl",
                f"fpga/boards/{board}/board.tcl"}
    require(required.issubset(sources), "Missing hardware source fingerprints")
    result = {}
    for name, checksum in sources.items():
        path = (repo / name).resolve()
        require(repo in path.parents and path.relative_to(repo).as_posix() == name,
                "Invalid hardware source path")
        require(path.is_file() and digest(path) == checksum, f"Hardware source mismatch: {name}")
        result[str(path)] = checksum
    return result


def write_json(path, obj):
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n")


def publish(directory, name):
    """Write a portable directory and a single file for browser upload."""
    target = directory.parent / name
    target.mkdir(exist_ok=True)
    archive = target.with_suffix(".zip")
    paths = sorted(directory.iterdir())
    with zipfile.ZipFile(directory / ".package", "w", zipfile.ZIP_DEFLATED) as z:
        for path in paths:
            z.write(path, name + "/" + path.name)
    for path in paths:
        path.replace(target / path.name)
    (directory / ".package").replace(archive)
    print(f"Exported {target} and {archive}")


def notebook():
    cells = [
        ("markdown", "# LEN5 on PYNQ\nUse a dedicated board and the matching overlay. "
         "Run the programming cell once. For an existing session use fpga.attach() instead. "
         "Extract benchmarks.zip here before running the suite."),
        ("code", 'from len5 import LEN5\nfpga = LEN5("hardware.json")'),
        ("code", 'fpga.program()  # Replaces the current PL design\nfpga.info()'),
        ("code", 'fpga.load_benchmarks("benchmarks")\nfpga.list_benchmarks()'),
        ("code", 'results = fpga.run_all()\nresults.summary()'),
        ("code", 'results.save("results")'),
        ("markdown", 'For a subset use `fpga.run_suite("coremark")`, `fpga.run_suite("embench")` '
         'or `fpga.run_benchmark("matmult-int")`. The PL stays configured.'),
    ]
    return dict(nbformat=4, nbformat_minor=4,
                metadata=dict(kernelspec=dict(name="python3", language="python", display_name="Python 3")),
                cells=[dict(cell_type=kind, metadata={}, source=source,
                            **(dict(outputs=[], execution_count=None) if kind == "code" else {}))
                       for kind, source in cells])


def export_hardware(pynq):
    hardware.check(False)
    receipt = json.loads(hardware.handoff.read_text())
    for path in (hw / "len5.bit", hw / "len5.xsa", MAP):
        require(str(path) in receipt, f"Missing local fingerprint: {path}")
    hwh, cfg = inspect_xsa(hw)
    dest = Path(os.environ["FPGA_EXPORT"])
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest) as temp:
        stage = Path(temp)
        (stage / "len5.hwh").write_bytes(hwh)
        shutil.copyfile(hw / "len5.bit", stage / "len5.bit")
        info = dict(schema=1, board=board, part=PARTS[board], config=cfg,
                    retiming=int(os.environ["RETIMING"]))
        if not pynq:
            shutil.copyfile(hw / "len5.xsa", stage / "len5.xsa")
            info["sources"] = relative_sources()
            local_sources(info["sources"])
        info["files"] = {p.name: digest(p) for p in stage.iterdir()}
        manifest = stage / "hardware.json"
        write_json(manifest, info)
        read_hardware(manifest)
        if pynq:
            support = root / "pynq"
            for name in ("len5.py", "program.py", "run.py", "README.md"):
                shutil.copyfile(support / name, stage / name)
            shutil.copyfile(root / "arm/uart.py", stage / "uart.py")
            template = (support / "hardware_info.py").read_text()
            marker = "METADATA_SHA256 = None"
            require(template.count(marker) == 1, "Missing metadata binding")
            (stage / "hardware_info.py").write_text(template.replace(
                marker, f'METADATA_SHA256 = "{digest(manifest)}"'))
            write_json(stage / "LEN5.ipynb", notebook())
        publish(stage, "pynq" if pynq else "hardware")


def import_hardware():
    require(os.getenv("HARDWARE"), "Set HARDWARE=/path/to/unpacked/hardware in fpga.config")
    src = Path(os.environ["HARDWARE"]).resolve()
    path = src / "hardware.json" if src.is_dir() else src
    info = read_hardware(path)
    require("len5.xsa" in info["files"], "Use export-hardware for import, not the PYNQ overlay")
    require(info["board"] == board and info["retiming"] == int(os.environ["RETIMING"]),
            "Select the same BOARD and RETIMING as the server")
    hwh, cfg = inspect_xsa(path.parent)
    require(info["config"] == cfg and (path.parent / "len5.hwh").read_bytes() == hwh,
            "Incompatible hardware configuration or HWH")
    inputs = local_sources(info["sources"])
    inputs[str(MAP)] = digest(MAP)
    for name, checksum in info["files"].items():
        inputs[str(hw / name)] = checksum
    # Verify everything before replacing an existing handoff. Publish the
    # receipt last so an interrupted transfer cannot pass check-platform.
    with tempfile.TemporaryDirectory(dir=hw) as temp:
        stage = Path(temp)
        for name, checksum in info["files"].items():
            shutil.copyfile(path.parent / name, stage / name)
            require(digest(stage / name) == checksum, f"Copy error: {name}")
        write_json(stage / "hardware.json", inputs)
        hardware.handoff.unlink(missing_ok=True)
        for name in info["files"]:
            (stage / name).replace(hw / name)
        (stage / "hardware.json").replace(hardware.handoff)
    print(f"Imported verified {board} hardware in {hw}")


def export_benchmarks():
    sw = Path(os.environ["FPGA_SW"])
    manifest = json.loads((sw / "manifest.json").read_text())
    require(manifest["payload_sha256"] == digest(sw / "payload.bin"), "Stale benchmark bundle")
    with tempfile.TemporaryDirectory(dir=sw) as temp:
        stage = Path(temp)
        for name in ("manifest.json", "payload.bin"):
            shutil.copyfile(sw / name, stage / name)
        publish(stage, "benchmarks")
    if manifest["unsupported"]:
        raise ValueError("Incomplete benchmark package exported with explicit unsupported cases")


if __name__ == "__main__":
    try:
        cmd = sys.argv[1]
        if cmd == "import-hardware":
            import_hardware()
        elif cmd == "export-benchmarks":
            export_benchmarks()
        elif cmd in ("export-hardware", "export-pynq"):
            export_hardware(cmd == "export-pynq")
        else:
            sys.exit("Unknown export target")
    except (OSError, ValueError, KeyError, TypeError, ET.ParseError, zipfile.BadZipFile) as error:
        sys.exit(f"{cmd}: {error}")
