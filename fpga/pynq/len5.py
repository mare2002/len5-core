# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
"""Notebook and command-line access to the LEN5 benchmark runner on PYNQ."""
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import struct
import time
import zlib

if __package__:
    from .hardware_info import read_hardware
    from ..arm import uart
else:  # Standalone export uploaded via Jupyter.
    from hardware_info import read_hardware
    import uart


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _uint(value):
    _require(type(value) is int and 0 <= value < 2**32, "invalid unsigned integer")
    return value


def _check_board(expected):
    # Linux images may set BOARD to just "Kria". Require a carrier-specific
    # identification and reject conflicting device-tree or image information.
    names = [os.getenv("BOARD", "")]
    for name in ("model", "compatible", "chosen/pynq_board"):
        path = Path("/proc/device-tree") / name
        if path.is_file():
            names.append(path.read_bytes().decode(errors="ignore"))
    identity = " ".join(names).lower()
    found = set(re.findall(r"(?:k[rdv]\d{3}|zcu\d{3})", identity))
    _require(found, "Unknown carrier. Confirm the physical board first, then set os.environ['BOARD'].")
    if "kria" in identity or "sm-k26" in identity:
        _require(expected == "kr260", "Cannot program a ZCU104 overlay on a Kria")
    _require(found == {expected}, f"Expected {expected}, detected {sorted(found)}. Check the board and PYNQ image.")


def _loaded(bit):
    from pynq import PL

    # Overlay(download=False) can set the active device's bitfile_name itself.
    # Check the previously programmed state *before* constructing the object.
    path = PL.bitfile_name
    _require(path and Path(path).resolve() == bit, "Matching overlay is not loaded. Run program.py first.")
    try:
        from pynq.pl_server.global_state import bitstream_hash, global_state_file_exists, load_global_state
    except ImportError:  # Older PYNQ exposes only the PL filename.
        return
    if global_state_file_exists():
        state = load_global_state()
        _require(Path(state.bitfile_name).resolve() == bit and state.bitfile_hash == bitstream_hash(str(bit)),
                 "Overlay changed since programming. Run program.py again.")


def _check_bundle(manifest, payload, cfg):
    config = manifest["config"]
    for name in ("IMEM_BASE_ADDR", "DMEM_BASE_ADDR", "IMEM_SIZE_BYTES", "DMEM_SIZE_BYTES",
                 "SERIAL_ADDR", "EXIT_ADDR", "BOOT_PC", "FREQ_MHZ", "LOG_SIZE_BYTES",
                 "IMEM_LATENCY", "DMEM_LATENCY", "RAM_IMPL", "LEN5_CONFIG_ID"):
        _require(name in config and name in cfg and _uint(config[name]) == cfg[name],
                 f"Benchmark configuration mismatch for {name}")
    # A software-only build may know just the nominal clock. Use the actual
    # hardware frequency for the report and ten-second minimum on this board.
    _require(math.isclose(_uint(config["PL_CLOCK_HZ"]), cfg["PL_CLOCK_HZ"], rel_tol=0.001),
             "Benchmark configuration mismatch for PL_CLOCK_HZ")
    _require(_uint(manifest["payload_size"]) == len(payload) and
             manifest["payload_sha256"] == hashlib.sha256(payload).hexdigest(), "Invalid payload size or SHA-256")
    cases = manifest["cases"]
    _require(isinstance(cases, list) and cases and _uint(manifest["case_count"]) == len(cases),
             "Empty or incomplete manifest")
    ids = set()
    index = 0
    for case in cases:
        name = case["id"]
        _require(re.fullmatch(r"[a-z0-9-]+/[a-z0-9-]+", name) and name not in ids, "Invalid or duplicate case ID")
        ids.add(name)
        _require(case["suite"] in ("coremark", "embench") and re.fullmatch(r"[a-z0-9-]+", case["benchmark"])
                 and _uint(case["diagnostic"]) in (0, 1) and isinstance(case["mode"], str)
                 and isinstance(case["unsupported"], str) and isinstance(case["sha256"], str), f"Bad case {name}")
        if case["diagnostic"]:
            _require(name.startswith("diag/"), f"Bad diagnostic ID {name}")
        elif case["suite"] == "coremark":
            _require(name == "coremark/" + case["mode"].split("-")[-1] and case["benchmark"] == "coremark",
                     f"Bad CoreMark ID {name}")
        else:
            _require(name == "embench/" + case["benchmark"], f"Bad Embench ID {name}")
        _require(isinstance(case["segments"], list) and _uint(case["first_segment"]) == index
                 and _uint(case["segment_count"]) == len(case["segments"]), f"Bad segment count for {name}")
        index += len(case["segments"])
    _require(_uint(manifest["segment_count"]) == index, "Incomplete segment table")
    _require(manifest["unsupported"] == [c["id"] for c in cases if c["unsupported"]], "Bad unsupported list")


def _image(case, payload, cfg):
    """Check the entire image before any writes. Native VMA offsets select RAM."""
    _require(_uint(case["entry"]) == cfg["BOOT_PC"], "bad-entry")
    _require(_uint(case["timeout_ms"]) > 0 and case["segments"], "bad-descriptor")
    iterations = _uint(case["iterations"])
    if case["suite"] == "coremark":
        mode = case["mode"]
        _require(mode in ("performance", "validation", "smoke-performance", "smoke-validation")
                 and iterations == int(mode.startswith("smoke-")), "bad-mode")
    else:
        _require(case["mode"] == "embench" and iterations, "bad-mode")

    data = bytearray()
    records = []
    vectors = entry_loaded = False
    data_top = zero_tail = 0
    for segment in case["segments"]:
        bank, pos, size, length, start, lma = (_uint(segment[key]) for key in
                                               ("bank", "offset", "file_size", "mem_size", "payload_offset", "paddr"))
        end = pos + length
        _require(bank < 2 and length and size <= length and lma + length <= 2**32
                 and start + size <= len(payload), "bad-segment")
        name = ("IMEM", "DMEM")[bank]
        capacity = cfg[name + "_SIZE_BYTES"]
        _require(end <= capacity, f"{name} capacity {capacity}, shortfall {end - capacity} bytes")
        base = cfg[name + "_OFFSET"]
        address = base + pos
        for _, other, blob in records:
            _require(address + length <= other or address >= other + len(blob), "overlap")
        if size and lma != cfg[name + "_BASE_ADDR"] + pos:
            _require(any(cfg[key + "_BASE_ADDR"] <= lma and
                         lma + size <= cfg[key + "_BASE_ADDR"] + cfg[key + "_SIZE_BYTES"]
                         for key in ("IMEM", "DMEM")), "bad-lma")
        if bank:
            if end > data_top:
                data_top, zero_tail = end, length - size
        else:
            _require((pos | size | length) % 4 == 0, "unaligned-IMEM")
            vectors |= pos == 0 and size >= 256
            pc = cfg["BOOT_PC"] - cfg["IMEM_BASE_ADDR"]
            entry_loaded |= pos <= pc and pc + 4 <= pos + size
        blob = payload[start:start + size]
        data.extend(blob)
        records.append((name, address, blob + bytes(length - size)))
    stack, heap = _uint(case["stack"]), _uint(case["heap"])
    _require(vectors and entry_loaded and stack and heap and data_top % 16 == 0 and
             stack + heap + _uint(case["bss"]) <= zero_tail, "bad-layout")
    _require(_uint(case["crc32"]) == zlib.crc32(data) and case["sha256"] == hashlib.sha256(data).hexdigest(),
             "image-integrity")
    return records


def _transfer(mmio, records, verify):
    # The bridge supports aligned 32-bit accesses. Adjacent records can share
    # a word. Preserve the unowned byte lanes in writes and ignore them in reads.
    for name, address, blob in records:
        lead, tail = address % 4, -(address + len(blob)) % 4
        first = address - lead
        blob = bytes(lead) + blob + bytes(tail)
        for i, (word,) in enumerate(struct.iter_unpack("<I", blob)):
            pos = first + i * 4
            mask = 0xffffffff
            if i == 0:
                mask &= 0xffffffff << (8 * lead)
            if i * 4 + 4 == len(blob):
                mask &= 0xffffffff >> (8 * tail)
            if verify:
                got = int(mmio.read(pos)) & mask
                if got != word:
                    raise ValueError(f"readback {name} AXI offset {pos:#x} expected {word:#010x} "
                                     f"actual {got:#010x} mask {mask:#010x}")
            else:
                if mask != 0xffffffff:
                    word |= int(mmio.read(pos)) & ~mask
                mmio.write(pos, word)


def _validate(case, row, body, hz):
    marker = re.search(rb"(?:^|\n)LEN5 (\d{1,20}) (\d{1,20}) (\d{1,20}) ([01])\n\Z", body)
    _require(marker and body.count(b"LEN5 ") == 1 and b"\0" not in body, "missing-result")
    cycles, instructions, iterations, valid = map(int, marker.groups())
    _require(all(0 < n < 2**64 for n in (cycles, instructions, iterations)) and
             (not case["iterations"] or iterations == case["iterations"]), "bad-measurement")
    row.update(cycles=cycles, instructions=instructions, iterations=iterations, ipc=instructions / cycles,
               seconds=cycles / hz)
    coremark = case["suite"] == "coremark"
    if coremark:
        crcs = uart.CRCS[case["mode"].split("-")[-1]]
        for key, expected in zip((b"seedcrc", b"[0]crclist", b"[0]crcmatrix", b"[0]crcstate"), crcs):
            hits = re.findall(rb"^" + re.escape(key) + rb"[ \t]*:[ \t]*0x([0-9a-fA-F]{4})$", body, re.M)
            _require(len(hits) == 1 and int(hits[0], 16) == expected, "coremark-crc")
        _require(case["mode"].startswith("smoke-") or cycles >= 10 * hz, "short-coremark")
    _require(valid, "target-check")
    _require(row["exit"] == 0, "exit-code")
    row.update(status="PASS", reason="-", validation="crc" if coremark else "oracle")


class Results:
    """One selection, including failed, unsupported and skipped images."""

    def __init__(self, cases, metadata):
        self.cases = cases
        self.metadata = metadata
        rows = [dict(row, diagnostic=str(row["diagnostic"])) for row in cases]
        self.groups = {"/".join(key): value for key, value in uart.expected_totals(rows).items()}

    def summary(self):
        return self.groups["FINAL/all"]

    def save(self, path):
        dest = Path(path)
        dest.mkdir(parents=True, exist_ok=True)
        summary = {**self.summary(), "groups": self.groups, "metadata": self.metadata}
        (dest / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        (dest / "results.json").write_text(json.dumps(self.cases, indent=2) + "\n")
        with (dest / "results.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=self.cases[0])
            writer.writeheader()
            writer.writerows(self.cases)


class LEN5:
    """Explicit overlay programming, then any number of independently selected runs."""

    def __init__(self, hardware="hardware.json"):
        self.path = Path(hardware).resolve()
        self.hardware = read_hardware(self.path)
        self.cfg = self.hardware["config"]
        self.bit = self.path.with_name("len5.bit")
        self.overlay = self.mmio = self.manifest = None

    def program(self):
        """Download the selected overlay once, leaving LEN5 held for loading."""
        self._connect(True)

    def attach(self):
        """Use the matching active overlay, without programming the fabric."""
        self._connect(False)

    def _connect(self, program):
        from pynq import MMIO, Overlay

        self.overlay = self.mmio = None
        _require(read_hardware(self.path) == self.hardware, "Hardware changed. Create a new LEN5 object.")
        _check_board(self.hardware["board"])
        if not program:
            _loaded(self.bit)
        overlay = Overlay(str(self.bit), download=False)
        cfg = self.cfg
        _require(any(ip.get("phys_addr") == cfg["PL_BASE"] and ip.get("addr_range") == cfg["PL_RANGE"]
                     for ip in overlay.ip_dict.values()), "PYNQ address map does not match hardware.json")
        if program:
            overlay.download()
        self.overlay = overlay
        self._check_clock()
        self.mmio = MMIO(cfg["PL_BASE"], cfg["PL_RANGE"])
        self._check_identity()

    def _check_clock(self):
        from pynq import Clocks

        _require(self.overlay and self.overlay.is_loaded(), "Overlay unavailable. Program or attach first.")
        mhz = float(Clocks.fclk0_mhz)
        _require(math.isclose(mhz * 1e6, self.cfg["PL_CLOCK_HZ"], rel_tol=0.001),
                 f"Unexpected PL0 frequency {mhz} MHz")
        return mhz

    def _read(self, name):
        return int(self.mmio.read(self.cfg["REG_" + name]))

    def _check_identity(self):
        cfg = self.cfg
        expected = dict(ID=cfg["RUNNER_ID"], VERSION=cfg["RUNNER_VERSION"], BOOT_PC=cfg["BOOT_PC"],
                        IMEM_BASE=cfg["IMEM_BASE_ADDR"], DMEM_BASE=cfg["DMEM_BASE_ADDR"],
                        IMEM_SIZE=cfg["IMEM_SIZE_BYTES"], DMEM_SIZE=cfg["DMEM_SIZE_BYTES"],
                        LOG_SIZE=cfg["LOG_SIZE_BYTES"], IMPL=cfg["RAM_IMPL"], FREQ_MHZ=cfg["FREQ_MHZ"],
                        LATENCY=cfg["DMEM_LATENCY"] << 16 | cfg["IMEM_LATENCY"])
        for name, value in expected.items():
            got = self._read(name)
            _require(got == value, f"REG_{name} expected {value:#x}, actual {got:#x}")

    def info(self):
        """Return live hardware details suitable for display in a notebook."""
        _require(self.mmio is not None, "Program or attach first")
        _loaded(self.bit)
        mhz = self._check_clock()
        self._check_identity()
        return dict(board=self.hardware["board"], part=self.hardware["part"], pl_mhz=mhz,
                    pl_clock_hz=round(mhz * 1e6), hwh_clock_hz=self.cfg["PL_CLOCK_HZ"],
                    timing_source="LEN5 timed-region cycles / pynq.Clocks.fclk0_mhz in Hz",
                    retiming=self.hardware["retiming"],
                    imem_bytes=self.cfg["IMEM_SIZE_BYTES"], dmem_bytes=self.cfg["DMEM_SIZE_BYTES"],
                    imem_latency=self.cfg["IMEM_LATENCY"], dmem_latency=self.cfg["DMEM_LATENCY"],
                    log_bytes=self.cfg["LOG_SIZE_BYTES"], ram_impl=self.cfg["RAM_IMPL"],
                    bitstream_sha256=self.hardware["files"]["len5.bit"],
                    session=self._read("SESSION"), runs=self._read("RUNS"), flags=self._read("STATUS"))

    def load_benchmarks(self, directory=None):
        """Validate the supplied package. Loading a package never writes PL memory."""
        self.manifest = None
        directory = Path(directory) if directory is not None else self.path.parent / "benchmarks"
        manifest = json.loads((directory / "manifest.json").read_text())
        payload = (directory / "payload.bin").read_bytes()
        try:
            _check_bundle(manifest, payload, self.cfg)
        except (KeyError, TypeError) as exc:
            raise ValueError(f"Invalid benchmark manifest ({exc})") from exc
        self.manifest, self.payload = manifest, payload

    def list_benchmarks(self):
        _require(self.manifest, "Load benchmarks first")
        return [case["id"] for case in self.manifest["cases"]]

    def run_all(self):
        return self._run()

    def run_suite(self, name):
        return self._run() if name == "all" else self._run("suite", name)

    def run_benchmark(self, name):
        return self._run("benchmark", name)

    def run_case(self, name):
        return self._run("id", name)

    def _command(self, name):
        self.mmio.write(self.cfg["REG_CMD"], self.cfg["CMD_" + name])

    def _wait(self, timeout_ms=100, done=False):
        target = self.cfg["STATUS_READY"] | (self.cfg["STATUS_DONE"] if done else 0)
        mask = target | self.cfg["STATUS_RUNNING"]
        deadline = time.monotonic() + timeout_ms / 1000
        while self._read("STATUS") & mask != target:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.0005)
        return True

    def _execute(self, case, row, hz):
        cfg = self.cfg
        if case["unsupported"]:
            row.update(status="UNSUPPORTED", reason=case["unsupported"])
            return
        try:
            records = _image(case, self.payload, cfg)
        except (ValueError, KeyError, TypeError) as exc:
            row.update(status="FAIL", reason=str(exc))
            return
        if not self._wait():
            raise RuntimeError("not-ready")
        self._command("CLEAR")
        if (self._read("STATUS") != cfg["STATUS_READY"] or self._read("COUNT") or
                self._read("SESSION") != self.session or self._read("RUNS") != self.runs):
            raise RuntimeError("stale-state")

        row["status"] = "FAIL"
        _transfer(self.mmio, records, verify=False)
        try:
            _transfer(self.mmio, records, verify=True)
        except ValueError as exc:
            row["reason"] = str(exc)
            return
        row["verified"] = True
        try:
            self._command("START")
            self.runs = (self.runs + 1) & 0xffffffff
            timed_out = not self._wait(case["timeout_ms"], done=True)
        except KeyboardInterrupt:
            self._command("ABORT")
            self._wait()
            raise
        if timed_out:
            row.update(status="TIMEOUT", reason="deadline")
            self._command("ABORT")
            if not self._wait():
                row.update(flags=self._read("STATUS"), fault=self._read("FAULT"))
                raise RuntimeError("abort-failed")

        row.update(run=self._read("RUNS"), session=self._read("SESSION"), flags=self._read("STATUS"),
                   fault=self._read("FAULT"))
        if row["session"] != self.session or row["run"] != self.runs:
            raise RuntimeError("lost-session")
        count = self._read("COUNT")
        if count > cfg["LOG_SIZE_BYTES"]:
            row["reason"] = "bad-count"
            return
        body = b"".join(int(self.mmio.read(cfg["LOG_OFFSET"] + i)).to_bytes(4, "little")
                        for i in range(0, count, 4))[:count]
        row.update(bytes=count, output=body.decode("utf-8", errors="replace"))
        if timed_out:
            return
        if not row["flags"] & (cfg["STATUS_ABORTED"] | cfg["STATUS_ERROR"]):
            row["exit"] = self._read("EXIT")
        if row["flags"] & cfg["STATUS_OVERFLOW"]:
            row["reason"] = "output-overflow"
        elif row["flags"] != cfg["STATUS_READY"] | cfg["STATUS_DONE"]:
            row["reason"] = "pl-fault"
        else:
            try:
                _validate(case, row, body, hz)
            except ValueError as exc:
                row["reason"] = str(exc)

    def _run(self, field=None, name=None):
        _require(self.manifest, "Load benchmarks first")
        cases = [c for c in self.manifest["cases"] if not field or
                 (c[field] == name and (field == "id" or not c["diagnostic"]))]
        _require(cases, f"No packaged {field} matches {name}")
        metadata = self.info()
        self.session = ((metadata["session"] + 1) & 0xffffffff) or 1
        self.runs = metadata["runs"]
        metadata.update(session=self.session, case_count=len(cases),
                        firmware_clock_hz=self.manifest["config"]["PL_CLOCK_HZ"],
                        payload_sha256=self.manifest["payload_sha256"])
        fatal = ""
        if not self._wait():
            fatal = "not-ready"
        else:
            self.mmio.write(self.cfg["REG_SESSION"], self.session)
            if self._read("SESSION") != self.session:
                fatal = "session-write"
        rows = []
        for index, case in enumerate(cases, 1):
            print(f"[{index}/{len(cases)}] {case['id']} ({case['mode']})", flush=True)
            row = dict(index=index, id=case["id"], suite=case["suite"], benchmark=case["benchmark"],
                       mode=case["mode"], diagnostic=case["diagnostic"], image=case["sha256"],
                       status="NOT_RUN", reason=fatal, validation=None, verified=False, run=None,
                       session=self.session, flags=None, fault=None, bytes=0, output="", exit=None,
                       cycles=None, instructions=None, iterations=None, ipc=None, seconds=None)
            if not fatal:
                try:
                    self._execute(case, row, metadata["pl_clock_hz"])
                except (RuntimeError, OSError) as exc:
                    fatal = row["reason"] = str(exc)
            if row["output"]:
                print(row["output"], end="" if row["output"].endswith("\n") else "\n")
            print(f"{row['status']} {row['reason']}  cycles={row['cycles']}  instructions={row['instructions']}",
                  flush=True)
            rows.append(row)
        results = Results(rows, metadata)
        for label, group in results.groups.items():
            if label != "FINAL/all":
                print(label, group)
        print("FINAL/all", results.summary())
        return results
