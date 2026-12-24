"""Use Edalize's project and source dependencies. Never synthesize on the launch path."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

root = Path(os.environ["FPGA_ROOT"])
hw = Path(os.environ["FPGA_HW"])
board = Path(os.environ["FPGA_BOARD_DIR"])
common = root / "boards/kr260"
flow = hw / "project" / (board.name + "-vivado")
stamp = hw / "project.json"
handoff = hw / "hardware.json"
PRESETS = {"kr260": "kr260_som:part0:2.0", "zcu104": "zcu104:part0:1.1"}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def board_inputs():
    repo = os.environ.get("BOARD_REPO")
    if not repo:
        return {}
    name, _, version = PRESETS[board.name].split(":")
    folder = Path(repo) / name / version
    for filename in ("board.xml", "preset.xml"):
        if not (folder / filename).is_file():
            raise SystemExit(f"Missing {folder / filename}. Set BOARD_REPO in fpga.config to the "
                             f"directory containing {name}/{version}/ or leave it empty for Vivado defaults.")
    return {str(path): digest(path) for path in folder.glob("*.xml")}


def build_runs(stage):
    pending = hw / "pending-run"
    completed = set()
    while True:
        pending.unlink(missing_ok=True)
        subprocess.run(["vivado", "-mode", "batch", "-source", common / "hardware.tcl",
                        "-tclargs", stage, *sorted(completed)], cwd=hw, check=True)
        if not pending.exists():
            return
        directory, target = pending.read_text().splitlines()
        run = Path(directory).resolve()
        if flow not in run.parents or target not in ("synth_design", "route_design") or target in completed:
            raise RuntimeError(f"Unexpected or incomplete project run {target} in {directory}")
        # Execute the Vivado-generated script synchronously, one job at a time.
        subprocess.run(["bash", "runme.sh"], cwd=run, check=True)
        if (run / ".vivado.error.rst").exists() or not (run / ".vivado.end.rst").exists():
            raise RuntimeError(f"Vivado {target} failed, see {run / 'runme.log'}")
        dcp = run / ("system_wrapper.dcp" if target == "synth_design" else "system_wrapper_routed.dcp")
        if not dcp.is_file() or not dcp.stat().st_size:
            raise RuntimeError(f"Missing Vivado checkpoint {dcp}")
        completed.add(target)


def prepare(stage):
    preset = board_inputs()
    import yaml  # FuseSoC dependency, only needed during hardware setup
    params = ["FREQ_MHZ", "IMEM_SIZE_BYTES", "DMEM_SIZE_BYTES", "IMEM_LATENCY", "DMEM_LATENCY"]
    # --setup clears its work directory, including any existing Vivado project.
    # Regenerate it only when filesets, parameters or part selection change.
    metadata = [root / "len5_fpga.core", root.parent / "fusesoc.conf", hw / "config/map.tcl"]
    metadata += sorted((root.parent / "rtl").rglob("*.core"))
    setup = hw / "filesets.json"
    keys = {str(path): digest(path) for path in metadata}
    if not (flow / "Makefile").exists() or not setup.exists() or json.loads(setup.read_text()) != keys:
        subprocess.run(["fusesoc", "run", "--no-export", "--target=" + board.name, "--tool=vivado",
                        "--build-root", hw / "project", "--setup", "polito:len5:fpga",
                        *(f"--{key}={os.environ[key]}" for key in params)], cwd=root.parent, check=True)
        setup.write_text(json.dumps(keys, indent=2))
    edam, = flow.glob("*.eda.yml")
    design = yaml.safe_load(edam.read_text())
    # Edalize supplies include_dirs. BD module references also require the
    # included headers themselves to be registered in the project.
    os.environ["FPGA_HEADERS"] = "\n".join(
        str((flow / f["name"]).resolve()) for f in design["files"] if f.get("is_include_file"))
    files = [flow / f["name"] for f in design["files"]]
    files += [edam, *metadata]
    files += [board / "board.tcl", common.parent / "system.tcl",
              common / "clock.xdc.in", common / "threads.tcl"]
    inputs = {str(path.resolve()): digest(path) for path in files}
    if stage == "setup":
        print(f"Resolved {len(design['files'])} files in {edam}")
        return
    xpr = flow / (design["name"] + ".xpr")
    # Board files affect the cached block design but stay local to the hardware host.
    project_inputs = {**inputs, **preset}
    if not xpr.exists() or not stamp.exists() or json.loads(stamp.read_text()) != project_inputs:
        stamp.unlink(missing_ok=True)
        subprocess.run(["make", "-j1", "-B", xpr.name], cwd=flow, check=True)
        stamp.write_text(json.dumps(project_inputs, indent=2))
    os.environ["FPGA_XPR"] = str(xpr)
    if stage in ("bitstream", "xsa"):
        handoff.unlink(missing_ok=True)
    build_runs(stage)
    if stage == "xsa":
        for path in (hw / "len5.xsa", hw / "len5.bit", common / "hardware.tcl"):
            inputs[str(path)] = digest(path)
        handoff.write_text(json.dumps(inputs, indent=2))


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
    else:
        prepare(stage)
