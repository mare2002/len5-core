"""Record and verify what FuseSoC built. Never start a build from here."""
import hashlib
import json
import os
from pathlib import Path
import sys

root = Path(os.environ["FPGA_ROOT"])
hw = Path(os.environ["FPGA_HW"])
board = Path(os.environ["FPGA_BOARD_DIR"])
common = root / "boards/kr260"
flow = hw / "project" / (board.name + "-vivado")
handoff = hw / "hardware.json"
PRESETS = {"kr260": "kr260_som:part0:2.0", "zcu104": "zcu104:part0:1.1"}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def board_inputs():
    repo = os.environ.get("BOARD_REPO")
    if not repo:
        return {}
    name, _, version = PRESETS[board.name].split(":")
    if " " in repo:
        raise SystemExit("BOARD_REPO cannot contain spaces, FuseSoC splits board_repo_paths at them.")
    folder = Path(repo) / name / version
    for filename in ("board.xml", "preset.xml"):
        if not (folder / filename).is_file():
            raise SystemExit(f"Missing {folder / filename}. Set BOARD_REPO in fpga.config to the "
                             f"directory containing {name}/{version}/ or leave it empty for Vivado defaults.")
    return {str(path): digest(path) for path in folder.glob("*.xml")}


def fingerprints():
    """Hash every input that FuseSoC resolved, plus the scripts used by the run hooks."""
    import yaml  # FuseSoC dependency, only needed on the hardware host
    edam, = flow.glob("*.eda.yml")
    design = yaml.safe_load(edam.read_text())
    files = [flow / f["name"] for f in design["files"]]
    files += [edam, root / "len5_fpga.core", root.parent / "fusesoc.conf", hw / "config/map.tcl"]
    files += sorted((root.parent / "rtl").rglob("*.core"))
    files += [common.parent / "reports.tcl", common.parent / "export.tcl",
              common / "clock.xdc.in", common / "threads.tcl"]
    return {str(path.resolve()): digest(path) for path in files}


def record():
    """Post-build hook. Exports and the launch path only accept hardware listed here."""
    inputs = fingerprints()
    for path in (hw / "len5.xsa", hw / "len5.bit"):
        inputs[str(path)] = digest(path)
    temp = handoff.with_suffix(".tmp")
    temp.write_text(json.dumps(inputs, indent=2))
    temp.replace(handoff)
    print(f"Recorded {len(inputs)} inputs in {handoff}")


def check(platform):
    if not handoff.exists():
        raise SystemExit(f"No verified hardware in {hw}. Build with make xsa on the server "
                         "or set HARDWARE in fpga.config and run make import-hardware.")
    for name, expected in json.loads(handoff.read_text()).items():
        if not Path(name).is_file() or digest(Path(name)) != expected:
            raise SystemExit(f"Changed or missing {name}. Rebuild bitstream xsa platform and program once.")
    if platform:
        ready = hw / "platform/ready.json"
        if not ready.exists() or json.loads(ready.read_text())["xsa"] != digest(hw / "len5.xsa"):
            raise SystemExit("Missing or stale standalone BSP. Run make platform for this configuration.")


if __name__ == "__main__":
    stage = sys.argv[1]
    if stage in ("check-xsa", "check-platform"):
        check(stage == "check-platform")
    elif stage == "check-board":
        board_inputs()
    elif stage == "record":
        record()
    else:
        raise SystemExit(f"Unknown stage {stage}")
