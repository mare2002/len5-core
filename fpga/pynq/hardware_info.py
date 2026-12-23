# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
"""Validate a portable LEN5 handoff before opening an overlay or mapping MMIO."""
import hashlib
import json
from pathlib import Path


PARTS = {"kr260": "xck26-sfvc784-2LV-c", "zcu104": "xczu7ev-ffvc1156-2-e"}
# The exporter binds each generated driver to its exact verified address map.
METADATA_SHA256 = None


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_hardware(path):
    path = Path(path)
    if METADATA_SHA256 and digest(path) != METADATA_SHA256:
        raise ValueError("hardware.json differs from the exported driver")
    info = json.loads(path.read_text())
    board = info.get("board")
    if (info.get("schema") != 1 or board not in PARTS or info.get("part") != PARTS[board]
            or info.get("retiming") not in (0, 1)):
        raise ValueError("Invalid hardware schema, board, part or retiming")
    files = info["files"]
    if set(files) not in ({"len5.bit", "len5.hwh"}, {"len5.bit", "len5.hwh", "len5.xsa"}):
        raise ValueError("Incomplete hardware file list")
    for name, expected in files.items():
        artifact = path.parent / name
        if not artifact.is_file() or not artifact.stat().st_size or digest(artifact) != expected:
            raise ValueError(f"Missing or mismatched {name}")
    cfg = info["config"]
    if any(type(n) is not int or not 0 <= n < 2**32 for n in cfg.values()):
        raise ValueError("Invalid runner map")
    nominal = cfg["FREQ_MHZ"] * 1000000
    if not nominal or abs(cfg["PL_CLOCK_HZ"] - nominal) > nominal * .001:
        raise ValueError("Invalid PL frequency")
    # Never permit overlapping loader regions, unaligned accesses or address wrap.
    end = 0
    for kind in ("LOG", "IMEM", "DMEM"):
        start, size = cfg[kind + "_OFFSET"], cfg[kind + "_SIZE_BYTES"]
        if start < end or start % 4 or not size or size % 4:
            raise ValueError(f"Invalid {kind} window")
        end = start + size
    if end > cfg["PL_RANGE"] or cfg["PL_BASE"] % 4096 or cfg["PL_BASE"] + cfg["PL_RANGE"] > 2**32:
        raise ValueError("Invalid PL aperture")
    regs = [n for name, n in cfg.items() if name.startswith("REG_")]
    if len(set(regs)) != len(regs) or any(n % 4 or n + 4 > cfg["LOG_OFFSET"] for n in regs):
        raise ValueError("Overlapping or unaligned registers")
    return info
