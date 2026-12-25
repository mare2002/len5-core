"""Fresh metadata study. Reuse the native simulator, mask only two new RTL-only
keys for the archived input reader. No historical performance assertions.
"""
from . import minsc_study as runner
from . import metasc, metasc_observe
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import gzip
import json
import os
import resource
import sys
import time

study = runner.study
whole_input = study.native.whole
screen_input = study.native.cached


def input_config(cfg):
    result = deepcopy(cfg)
    assert result["execution"]["units"]["alu"].pop("rtl_rr") is True
    assert result["basic_block"]["merging"].pop("rtl_direction") == "backward"
    return result


def whole(name, cfg):
    return whole_input(name, input_config(cfg))


def screen(name, cfg, offset, n):
    return screen_input(name, input_config(cfg), offset, n)


def measure(folder, plan, work, profile, spec, data, key):
    t0, cpu = time.monotonic(), time.process_time()
    cfg, desc = spec
    cfg["simulation"]["warmup_instructions"] = plan["windows"][work][1]
    details = {}
    def probe(sim):
        frontend = sim.frontend
        assert (frontend.btq.capacity,frontend.btq_width,frontend.f["btq"]["training_width"])==(16,4,1)
        assert (sim.options["dispatch_width"],sim.cdb_width,sim.commit_width,sim.options["rob_size"])==(4,4,4,32)
        assert frontend.f["tage"] == desc["config"]["frontend"]["tage"]
        model = sim.frontend.predictors.tage.sc
        if isinstance(model, metasc.MetadataSC):
            assert model.spec == frontend.f["tage"]["corrector"]
            model.observer = metasc_observe.Observer(sim, model)
            if (model.reference and not model.delay and model.rule=="score" and
                    work in plan["trace"] and model.shared.n==2):
                model.observer.trace = []
            return lambda obs: details.update(model.observer.report())
    row, obs = study.native.sample(work, profile, desc["arch"], cfg, data, seed=plan["seed"], probe=probe)
    if events:=details.pop("events",None):
        out = folder/"events"/f"{work}.{profile}.gz"
        out.parent.mkdir(exist_ok=True)
        temp = out.with_suffix(".part")
        with gzip.open(temp,"wt",compresslevel=2) as f:
            for event in events:
                print(json.dumps(event,separators=(",",":")),file=f)
        temp.replace(out)
    if details:
        row["forwarding"] = details
    row["counts"] = {k.removeprefix("bp_") if k.startswith("bp_sc_") else k:v
                     for k,v in row["counts"].items()}
    if desc["config"]["frontend"]["tage"]["corrector"]:
        assert row["counts"].get("sc_reached",0) == row["counts"].get("bp_dir_predictions",0)
    sig = [(r["index"],r["pc"],r["actual"]) for r in obs]
    row.update(stream=sha256(str(sig).encode()).hexdigest(),
               committed_pc=study.digest([p.pc for p in data[0]]),timing=sha256(repr(data[1]).encode()).hexdigest(),
               seed=plan["seed"],fingerprint=key,bits=desc["bits"],total=desc["total"],
               implementation=runner.sc_report.ledger(desc)["implementation_bits"],
               cpu=time.process_time()-cpu,seconds=time.monotonic()-t0,
               rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    if work in plan["trace"]:
        out = folder/"samples"/f"{work}.{profile}.gz"
        out.parent.mkdir(exist_ok=True)
        temp = out.with_suffix(".part")
        with gzip.open(temp,"wt",compresslevel=2) as f:
            for r in obs:
                print(json.dumps({k:v for k,v in r.items() if k in (
                    "index","pc","actual","miss","start","history","winner","slot","provider","lookup",
                    "sc_score","sc_raw","sc_raw_exit","sc_proposed","sc_accept")},separators=(",",":")),file=f)
        temp.replace(out)
    study.atomic(folder/f"{work}.{profile}.json",row)
    print(work,profile,row["cycles"],row["misses"],round(row["seconds"],2),flush=True)


def main():
    root = Path(sys.argv[1])
    root.mkdir(parents=True, exist_ok=True)
    if not (root/"clock.json").exists():
        now = datetime.now(timezone.utc)
        start = study.read(root/"start.json") if (root/"start.json").exists() else {}
        study.atomic(root/"clock.json",dict(start=start.get("utc",now.isoformat()),
            target=start.get("target",(now+timedelta(hours=10)).isoformat()),
            monotonic_start=start.get("uptime",time.monotonic()),
            boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip()))
    # Include each loaded generation in the same immutable study archive.
    study.native.whole = whole
    study.native.cached = screen
    study.run_one = measure
    for path in (Path(__file__),Path(metasc.__file__),Path(metasc_observe.__file__)):
        study.SOURCES[path.name] = path.read_bytes()
    runner.main()


if __name__ == "__main__":
    main()
