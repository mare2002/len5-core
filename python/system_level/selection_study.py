"""Checkpointed selection study. Reuse native data, validation and the SC process budget."""
import argparse
from datetime import datetime, timezone, timedelta
import fcntl
from pathlib import Path
import time

from . import sc_study as study
from . import selection_diagnosis, selection_inputs, selection, selection_rules, selection_profiles

study.STAGES.update(
    focus=({"cubic":90000,"sglib-combined":58000,"matmult-int":27000,"st":4500,"slre":16500},3000,5000),
    bias=({"cubic":120000,"matmult-int":42000},4553,4528),
    biasfix=({"aha-mont64":0,"sglib-combined":8599},4553,4527),
    pivot=({"cubic":115000,"sglib-combined":21000,"matmult-int":36200,"st":2800},5000,7000),
    reserved_middle=(dict.fromkeys(study.EXTRA,120000),10000,20000))


for module in (selection_diagnosis, selection_inputs, selection, selection_rules, selection_profiles):
    path=Path(module.__file__)
    study.SOURCES[path.name]=path.read_bytes()
study.SOURCES[Path(__file__).name]=Path(__file__).read_bytes()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("stage", choices=[*study.STAGES, "whole"])
    parser.add_argument("label")
    parser.add_argument("profiles", nargs="+")
    parser.add_argument("--work", nargs="+")
    parser.add_argument("--trace", nargs="+", default=[])
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=5)
    parser.add_argument("--mode", choices=["cycle","0","4","12"],default="cycle")
    args = parser.parse_args(argv)
    if not __debug__:
        parser.error("assertions required")
    if args.stage!="whole" and not args.stage.startswith("reserved"):
        for work in args.work or study.STAGES[args.stage][0]:
            offset,warm,n=study.window(args.stage,work)
            _,available,end=study.window("whole",work)
            if not (0<=offset and 0<=warm<=available+offset and 0<n<end-offset):
                parser.error(f"invalid cached window for {work} at {offset} with {warm} warm and {n} measured")
    root = args.root
    root.mkdir(exist_ok=True,parents=True)
    with (root/"queue.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if not (root/"clock.json").exists():
            now = datetime.now(timezone.utc)
            start = datetime.fromisoformat(study.read(root/"start.json")["start"]) if (root/"start.json").exists() else now
            study.atomic(root/"clock.json",dict(start=start.isoformat(),
                monotonic_start=time.monotonic()-(now-start).total_seconds(),
                target=(start+timedelta(hours=10)).isoformat(),deadline=(start+timedelta(hours=11)).isoformat(),
                boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip()))
        clock=study.read(root/"clock.json")
        study.sc_diagnosis.watch = selection_diagnosis.watch
        study.run(args, root, clock)


if __name__=="__main__":
    main()
