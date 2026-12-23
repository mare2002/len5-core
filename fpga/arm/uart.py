#!/usr/bin/env python3
"""Optional KR260 serial capture and strict offline replay of one ARM session."""
import argparse
import io
import json
import os
import re
import select
import termios
import time
import tty
from collections import Counter
from pathlib import Path

STATES = dict(PASS="passed", FAIL="failed", TIMEOUT="timeout", UNSUPPORTED="unsupported", NOT_RUN="not_run")
BEGIN = "count freq_mhz pl_clock_hz imem_latency dmem_latency imem_bytes dmem_bytes log_bytes ram_impl session runs"
CASE = ("index id suite benchmark mode diagnostic image status reason validation verified run session "
        "flags fault bytes exit cycles instructions iterations")
CRCS = {
    "performance": (0xe9f5, 0xe714, 0x1fd7, 0x8e3a),
    "validation": (0x18f2, 0xe3c1, 0x0747, 0x8d84),
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def fields(words, names):
    pairs = dict(x.split("=", 1) for x in words)
    require(len(words) == len(pairs) and set(pairs) == set(names.split()), f"bad fields {words!r}")
    return pairs


def check_case(row, case, body, config):
    name = row["id"]
    for key in ("id", "benchmark", "suite", "mode", "diagnostic"):
        require(row[key] == str(case[key]), f"{name} wrong {key}")
    require(row["image"] == case["sha256"], f"{name} wrong image")
    require(row["verified"] in ("0", "1") and row["diagnostic"] in ("0", "1"),
            f"{name} invalid flags")
    for key in ("run", "session", "flags", "fault"):
        require(0 <= int(row[key], 0) < 2 ** 32, f"{name} invalid {key}")
    require(int(row["bytes"]) == len(body), f"{name} wrong byte count")
    require(row["status"] in STATES, f"{name} unknown status")
    if row["status"] != "PASS":
        require(row["reason"] not in ("", "-"), f"{name} missing reason")
        return
    require(row["verified"] == "1" and row["reason"] == "-" and row["exit"] == "0" and
            int(row["flags"], 0) == 5 and not case.get("unsupported"), f"{name} invalid PASS")
    require(re.fullmatch("[a-f0-9]{64}", row["image"]), f"{name} missing digest")
    marker = re.search(rb"(?:^|\n)LEN5 ([0-9]+) ([0-9]+) ([0-9]+) 1\n\Z", body)
    require(marker and body.count(b"LEN5 ") == 1, f"{name} invalid validation marker")
    for key, field in zip(("cycles", "instructions", "iterations"), marker.groups()):
        require(0 < int(row[key]) == int(field) < 2 ** 64, f"{name} invalid {key}")
    if case["iterations"]:
        require(int(row["iterations"]) == case["iterations"], f"{name} wrong repetitions")
    if case["suite"] == "coremark":
        mode = row["mode"]
        require(row["validation"] == "crc", f"{name} missing CRC result")
        if not mode.startswith("smoke-"):
            require(int(row["cycles"]) >= config["pl_clock_hz"] * 10, f"{name} short CoreMark")
        crc = CRCS[mode.split("-")[-1]]
        for key, value in zip((b"seedcrc", b"[0]crclist", b"[0]crcmatrix", b"[0]crcstate"), crc):
            hits = re.findall(rb"^" + re.escape(key) + rb"[ \t]*:[ \t]*0x([0-9a-fA-F]{4})$", body, re.M)
            require(len(hits) == 1 and int(hits[0], 16) == value, f"{name} wrong {key!r}")
    else:
        require(row["validation"] == "oracle", f"{name} missing oracle result")


def totals(rows):
    counts = Counter(row["status"] for row in rows)
    return {"planned": len(rows), **{field: counts[key] for key, field in STATES.items()},
            "status": "PASS" if counts["PASS"] == len(rows) else "FAIL"}


def expected_totals(rows):
    standard = [r for r in rows if r["diagnostic"] == "0"]
    result = {("TOTAL", "standard"): totals(standard),
              ("DIAGNOSTIC", "repeat"): totals([r for r in rows if r["diagnostic"] == "1"]),
              ("FINAL", "all"): totals(rows)}
    for key in ("suite", "benchmark"):
        for name in {r[key] for r in standard}:
            result[key.upper(), name] = totals([r for r in standard if r[key] == name])
    return result


def parse(raw, manifest, rows, summary):
    plan = manifest["cases"]
    ids = [case["id"] for case in plan]
    require(ids and len(set(ids)) == len(ids), "empty or duplicate manifest")
    require(manifest.get("case_count", len(ids)) == len(ids), "manifest count mismatch")
    config, groups = {}, {}
    stream = io.BytesIO(raw)
    body = b""
    ended = False
    for line in stream:
        if not line.startswith(b"@LEN5 "):
            require(not config or ended or line == b"\n", "unexpected serial data")
            continue
        require(not ended and line.endswith(b"\n"), "duplicate session or truncated record")
        kind, *words = line[6:].decode("ascii").split()
        if kind == "ERROR":
            summary["diagnostics"].append(" ".join(words))
            continue
        if kind == "BEGIN":
            require(not config, "duplicate BEGIN")
            config = {k: int(v, 0) for k, v in fields(words, BEGIN).items()}
            summary["config"] = config
            require(config["count"] == len(plan), "wrong planned count")
            for key in ("FREQ_MHZ", "PL_CLOCK_HZ", "LOG_SIZE_BYTES", "RAM_IMPL", "IMEM_SIZE_BYTES", "DMEM_SIZE_BYTES", "IMEM_LATENCY", "DMEM_LATENCY"):
                if key in manifest.get("config", {}):
                    require(config[key.lower().replace("_size", "")] == manifest["config"][key],
                            f"run disagrees with manifest {key}")
            require(config["freq_mhz"] > 0 and config["imem_latency"] in (1, 2) and
                    config["dmem_latency"] in (1, 2), "bad hardware configuration")
            runs = config["runs"]
            continue
        require(config, "missing BEGIN")
        if kind in ("CASE", "OUTPUT"):
            require(not groups and len(rows) < len(plan), f"unexpected {kind}")
            row = fields(words, CASE if kind == "CASE" else "index id bytes")
            require(int(row["index"]) == len(rows) + 1 and row["id"] == ids[len(rows)],
                    f"missing, duplicate or out of order result at {row['id']}")
            if kind == "OUTPUT":
                size = int(row["bytes"])
                require(not body and 0 < size <= config["log_bytes"], "invalid OUTPUT")
                body = stream.read(size)
                require(len(body) == size and stream.read(1) == b"\n", "truncated payload")
                continue
            check_case(row, plan[len(rows)], body, config)
            if row["verified"] == "1" and row["reason"] not in ("abort-failed", "lost-session"):
                runs = (runs + 1) & 0xffffffff
                require(int(row["run"]) == runs and int(row["session"]) == config["session"] != 0,
                        "inconsistent run counter or PL session")
            row["output"] = body.decode("utf-8", errors="replace")
            rows.append(row)
            body = b""
        else:
            require(len(rows) == len(plan) and not body, "summary before last case")
            row = fields(words, "name planned passed failed timeout unsupported not_run status")
            key = (kind, row.pop("name"))
            require(key not in groups, f"duplicate summary {key}")
            groups[key] = {k: int(v) if k != "status" else v for k, v in row.items()}
            summary["groups"]["/".join(key)] = groups[key]
            ended = kind == "FINAL"
    require(ended, "truncated log, missing FINAL")
    require(groups == expected_totals(rows), "summary mismatch")
    require(groups["FINAL", "all"]["status"] == "PASS" and not summary["diagnostics"],
            "one or more cases failed or were incomplete")


def save(raw, manifest, output):
    output.mkdir(parents=True, exist_ok=True)
    (output / "raw.log").write_bytes(raw)
    rows = []
    summary = {"groups": {}, "diagnostics": [], "status": "FAIL"}
    try:
        parse(raw, manifest, rows, summary)
        summary["status"] = "PASS"
    except (ValueError, KeyError, TypeError) as exc:
        summary["error"] = str(exc)
        print("LEN5 capture failed", exc)
    seen = {r["id"] for r in rows}
    summary["missing"] = [c["id"] for c in manifest["cases"] if c["id"] not in seen]
    (output / "cases.json").write_text(json.dumps(rows, indent=2) + "\n")
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"LEN5 {summary['status']} ({len(rows)} results in {output})")
    return int(summary["status"] != "PASS")


def capture(args):
    baud = getattr(termios, f"B{args.baud}", None)
    require(baud, "unsupported baud")
    data = bytearray()
    pos = 0
    start = time.monotonic()
    with open(args.port, "rb", buffering=0) as port:
        saved = termios.tcgetattr(port)
        try:
            tty.setraw(port)
            attrs = termios.tcgetattr(port)
            attrs[4] = attrs[5] = baud
            termios.tcsetattr(port, termios.TCSAFLUSH, attrs)
            if args.ready_file:
                args.ready_file.write_text("ready\n")
            while time.monotonic() - start < args.timeout:
                if not select.select([port], [], [], 0.25)[0]:
                    continue
                chunk = os.read(port.fileno(), 4096)
                if not chunk:
                    break
                data.extend(chunk)
                while (end := data.find(b"\n", pos)) != -1:
                    line = data[pos:end]
                    pos = end + 1
                    if line.startswith(b"@LEN5 FINAL "):
                        return bytes(data)
                    header = re.fullmatch(rb"@LEN5 OUTPUT .* bytes=(\d{1,8})", line)
                    if header:
                        pos += int(header[1]) + 1
        finally:
            termios.tcsetattr(port, termios.TCSANOW, saved)
    return bytes(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", type=Path)
    source.add_argument("--port")
    parser.add_argument("--timeout", type=float, default=600)
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--ready-file", type=Path)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text())
    raw = args.input.read_bytes() if args.input else capture(args)
    return save(raw, manifest, args.output)


if __name__ == "__main__":
    raise SystemExit(main())
