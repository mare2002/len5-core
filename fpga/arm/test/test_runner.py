#!/usr/bin/env python3
"""Compile the portable runner against a C slave, then test UART capture and replay."""
import argparse
import contextlib
import io
import json
import os
import pty
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

ARM = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ARM))
import uart

BIG = "254b1c41d32b43b269e1eb4660f9eb24b24fba3aa38c7ab998da735d75c43b50"
SMALL = "a0c74c21437373b76d0cc4815cc4b2ae5d1cd9c116977c27f5ee3fef2d1678fe"
PLAN = {"cases": [
    dict(id="coremark/performance", suite="coremark", benchmark="coremark", iterations=0,
         mode="performance", sha256=BIG, diagnostic=0),
    dict(id="embench/matmult-int", suite="embench", benchmark="matmult-int", iterations=1,
         mode="embench", sha256=SMALL, diagnostic=0),
    dict(id="diag/coremark-2", suite="coremark", benchmark="coremark", iterations=1,
         mode="smoke-performance", sha256=BIG, diagnostic=1),
]}


def run(binary, scenario, expect):
    proc = subprocess.run([binary, scenario], stdout=subprocess.PIPE, timeout=5)
    assert proc.returncode == expect, (scenario, proc.returncode, proc.stdout)
    return proc.stdout


def capture_test(raw, output, command):
    master, slave = pty.openpty()
    ready = output / "capture-ready"
    ready.unlink(missing_ok=True)
    try:
        with subprocess.Popen([*command, "--port", os.ttyname(slave), "--timeout", "3",
                               "--ready-file", ready]) as proc:
            deadline = time.monotonic() + 2
            while not ready.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert ready.exists()
            os.write(master, raw)
            assert proc.wait(5) == 0
        assert (output / "raw.log").read_bytes() == raw
    finally:
        os.close(master)
        os.close(slave)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    binary = out / "mock"
    compile_cmd = [*shlex.split(os.environ.get("HOST_CC", "cc")), "-std=c11", "-Wall", "-Wextra",
                   "-Werror", "-pedantic", "-I", ARM, "-I", args.config.resolve(),
                   ARM / "runner.c", ARM / "test/mock.c", "-o", binary]
    env = dict(os.environ, CCACHE_DISABLE="1")
    subprocess.run([*compile_cmd, "-DBAD_IMAGES"], check=True, cwd=out, env=env)
    malformed = run(binary, "malformed", 1)
    assert b"shortfall=13" in malformed
    for text in ("missing-source", "dmem-size", "bad-segment", "overlap", "image-crc",
                 "bad-entry", "bad-descriptor", "bad-layout"):
        assert ("reason=" + text + " ").encode() in malformed, text
    assert b"planned=8 passed=0 failed=7 timeout=0 unsupported=1" in malformed
    subprocess.run(compile_cmd, check=True, cwd=out, env=env)
    failures = {
        "timeout": ("deadline", "TIMEOUT PASS PASS"),
        "stuck": ("abort-failed", "TIMEOUT NOT_RUN NOT_RUN"),
        "lost": ("lost-session", "FAIL NOT_RUN NOT_RUN"),
        "corrupt": ("readback", "FAIL PASS PASS"),
        "overflow": ("output-overflow", "FAIL PASS PASS"),
        "count": ("bad-count", "FAIL PASS PASS"),
        "invalid": ("target-check", "FAIL PASS PASS"),
        "crc": ("coremark-crc", "FAIL PASS PASS"),
        "short": ("short-coremark", "FAIL PASS PASS"),
        "exit": ("exit-code", "FAIL PASS PASS"),
        "bad-id": ("hardware-mismatch", "NOT_RUN NOT_RUN NOT_RUN"),
        "stale": ("stale-state", "NOT_RUN NOT_RUN NOT_RUN"),
    }
    for scenario, (reason, outcomes) in failures.items():
        raw = run(binary, scenario, 1)
        with contextlib.redirect_stdout(io.StringIO()):
            assert uart.save(raw, PLAN, out / scenario) == 1
        cases = json.loads((out / scenario / "cases.json").read_text())
        summary = json.loads((out / scenario / "summary.json").read_text())
        assert [r["status"] for r in cases] == outcomes.split(), (scenario, cases)
        assert cases[0]["reason"] == reason, (scenario, cases[0])
        assert summary["groups"]["FINAL/all"]["status"] == "FAIL"
        assert not summary["missing"]
    raw = run(binary, "ok", 0)
    assert uart.save(raw, PLAN, out / "ok") == 0
    first = next(line for line in raw.splitlines(keepends=True) if line.startswith(b"@LEN5 CASE"))
    for broken in (raw.replace(first, b""), raw.replace(first, first * 2), raw[:-1],
                   raw.replace(b"run=10", b"run=11"), raw.replace(b"0xe714", b"0xd714"),
                   raw.replace(b"planned=3", b"planned=2"), raw + first,
                   re.sub(rb"(?<!\d)\d{8,}\b", lambda m: b"0" * (len(m[0])-1) + b"1", raw)):
        try:
            uart.parse(broken, PLAN, [], {"groups": {}, "diagnostics": []})
        except ValueError:
            continue
        raise AssertionError("bad report accepted")
    manifest = out / "plan.json"
    manifest.write_text(json.dumps(PLAN))
    cmd = [sys.executable, ARM / "uart.py", "--manifest", manifest, "--output", out]
    capture_test(raw, out, cmd)
    (out / "truncated.log").write_bytes(raw[:-10])
    assert subprocess.run([*cmd, "--input", out / "truncated.log"], stdout=subprocess.PIPE).returncode == 1
    print("PASS MMIO, validation, recovery, image guards, UART framing, PTY capture and negative cases")


if __name__ == "__main__":
    main()
