"""Compare full printf bytes, timing and exit status with passed TC_SRAM images."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "arm"))
import uart


def main():
    sw = Path(os.environ["FPGA_SW"])
    ref = Path(os.getenv("FPGA_REF", Path(os.environ["FPGA_HW"]) / "reference"))
    manifest = json.loads((sw / "manifest.json").read_text())
    reference = {r["id"]: r for r in json.loads((ref / "verified.json").read_text())}
    rows = []
    uart.parse((sw / "system.log").read_bytes(), manifest, rows, {"diagnostics": [], "groups": {}})
    failures = []
    for row in rows:
        name = row["id"]
        value = reference.get(name)
        if not value or value["sha256"] != row["image"]:
            failures.append(f"{name} missing or mismatched TC_SRAM image")
        elif (ref / value["dir"] / "serial.txt").read_bytes() != row["output"].encode():
            failures.append(f"{name} different printf bytes")
    if failures:
        raise SystemExit("\n".join(failures))
    print(f"PASS {len(rows)} images matched TC_SRAM including timing, full output and exit")


if __name__ == "__main__":
    main()
