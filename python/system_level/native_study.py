"""Original-depth LEN5 study. One process per workload, incremental matched checkpoints."""
import os
for variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS",
                 "VECLIB_MAXIMUM_THREADS", "BLIS_NUM_THREADS"):
    os.environ[variable] = "1"

import argparse
import csv
import gc
from hashlib import sha256
import json
from multiprocessing import get_context
from pathlib import Path
import resource
import time
import traceback

import yaml

from .config import configure, variant_config
from .exit_sequence_study import (BUILD, SEED, SOURCE, STUDY, cached, sample, load_program,
                                  validate_program, sample_timing)
from .predictor_hardware import hardware_estimate
from .profiles import merge
from .training_study import profiles, replay

ROOT = BUILD / "native-live-v1"
DEPTH = [128, 128, 256, 256, 128, 128]
HISTORY = [2, 4, 8, 16, 32, 64]
TAGS = [7, 7, 8, 8, 9, 9]
DEV = {"sglib-combined": 0, "cubic": 20000, "matmult-int": 3524, "slre": 3500,
       "edn": 17000, "aha-mont64": 1024}
MID = {"sglib-combined": 26000, "cubic": 60000, "matmult-int": 26500, "slre": 11000, "edn": 23000}
LATE = {"sglib-combined": 60000, "cubic": 136000, "matmult-int": 47500, "slre": 19000,
        "edn": 34000, "nettle-aes": 44000, "nettle-sha256": 4000, "st": 5300, "crc32": 9800}
STAGES = {"pressure": ({"sglib-combined": 48000, "cubic": 60000}, 30000, 20000),
          "dev": (DEV, 0, 3000), "mid": (MID, 1500, 10000), "late": (LATE, 2000, 3000),
          "long": ({"sglib-combined": 16000, "matmult-int": 10000, "cubic": 38000}, 3000, 30000)}
CASES = list("ABCDEFGHIJKLMNOPQRSTUVWXYZ") + ["AA", "AB", "AC", "AD", "AE", "AF", "AG", "AH"]


def options():
    raw, old = profiles()
    raw["branch_prediction"]["defaults"].update(sets=DEPTH, bim=dict(entries=2048))
    raw["simulation"]["max_cycles"] = 2000000
    p = {"full": old["full"], "folded": old["edge_tier_native"]}
    def add(name, base="edge", l0=None, l1=None, **pred):
        extra = {k: v for k, v in (("l0", l0), ("l1", l1)) if v}
        p[name] = merge(p[base], dict(name=name, predictor=pred, **extra))
    p["folded"]["name"] = "folded"
    p["vb"] = dict(name="vb", predictor=dict(type="tage_single_table", direction_policy="raw", exit_policy="first"))
    p["prefix"] = dict(name="prefix", predictor=dict(type="tage_exit", nt_mode="prefix_nt"))
    add("merge", "prefix", merge=True)
    add("agree", "folded", sequence=dict(fold=False))
    add("edge", "agree", sequence=dict(agree=False))
    for name in ("stay no_credit no_merge no_edge alternate chooser balanced aggressive silent incremental "
                 "adapt_short short_guard").split() + [k for k in old if k.startswith(("expand_", "penalty_", "utility_", "allocate_"))]:
        add(name, **merge(old[name]["predictor"], dict(hysteresis=1, sequence=dict(fold=False, agree=False))))
    for level in ("l0", "l1"):
        for rule in ("taken invalidate hyst hyst_strong useful_weak useful_mid useful xs dominant fast_nt guard "
                     "early jump plru hash").split():
            target = dict(replacement=rule) if rule in ("plru", "hash") else dict(training=rule)
            add(level+"_"+rule, **{level: target})
    pair = dict(l0=dict(training="fast_nt"), l1=dict(training="guard"))
    add("pair", **pair)
    add("quiet_pair", "silent", **pair)
    add("historical_pair", "folded", **pair)
    for name, ways in dict(two=2, three=3, four=4, short=[2,2,1,1,1,1], middle=[1,1,2,2,1,1],
                           tail=[1,1,1,1,2,2], first=[2,1,1,1,1,1]).items():
        add(name, ways=ways)
    add("weak_victim", "two", victim="weak")
    for mode in ("ideal", "register", "minimal", "all", "reselect", "split"):
        add(mode, training=dict(visibility=mode))
    for mode in ("suffix","free","adaptive"):
        add(mode, "stay", training=dict(exception=mode))
    for mode in ("protect","fork"):
        add(mode, training=dict(exception=mode))
    for mode in ("firm","firm_nt","firm_t"):
        add(mode, training=dict(initial=mode))
    add("slim", training=dict(footprint="pair"))
    for depth in (4,8):
        add(f"buf{depth}", training_buffer_depth=depth)
    add("longest", policy="longest")
    add("preserve", "protect", policy="longest")
    add("specialize", "protect", chooser=True)
    add("fork_long", "fork", policy="longest")
    add("firm_long", "firm", policy="longest")
    add("dual", "fork_long", training=dict(silent=True,footprint="pair"))
    add("dual_full", "fork_long", training=dict(silent=True))
    add("dual_chooser", "dual", chooser=True)
    add("dual_agree", "dual", sequence=dict(agree=True))
    add("dual_short", "dual", training=dict(allocate="short"))
    add("dual_plain", "dual", sequence=dict(transition=False))
    add("dual_flat", "dual", merge=False)
    add("dual_hold", "dual", sequence=dict(deepen=False))
    add("dual_init", "dual", training=dict(initial="firm"))
    add("dual_pair", "dual", **pair)
    add("dual_dom", "dual", l0=dict(training="dominant"))
    add("dual_fast", "dual", l1=dict(training="fast_nt"))
    add("dual_guard", "dual", l1=dict(training="guard"))
    add("dual_both", "dual_dom", l1=dict(training="fast_nt"))
    add("dual_live", "dual_full", training=dict(visibility="minimal"))
    add("dual_reselect", "dual_full", training=dict(visibility="reselect"))
    add("dual_split", "dual_full", training=dict(visibility="split"))
    add("dual_two", "dual", ways=2)
    add("dual_first", "dual", ways=[2,2,1,1,1,1])
    add("score0", l0=dict(training="dominant",replacement="score"))
    add("score1", l1=dict(training="fast_nt",replacement="score"))
    add("dual_score", "dual", l0=dict(training="dominant",replacement="score"),
        l1=dict(training="fast_nt",replacement="score"))
    add("dual_tail", "dual", ways=[1,1,1,1,2,2])
    add("dual_last3", "dual", ways=[1,1,1,2,2,2])
    add("dual_four", "dual", ways=4)
    add("dual_age", "dual", training=dict(age="tail"))
    add("dual_age_all", "dual", training=dict(age="fast"))
    add("base8", "dual", training=dict(base="fifo8"))
    add("base_rf", "dual", training=dict(base="register"))
    add("dual_buf", "dual", training_buffer_depth=4)
    for name, spec in dict(small="edge_tier", small_b="vb", small_prefix="prefix").items():
        p[name] = dict(old[spec], name=name, sets=[32,32,64,64,32,32], bim=dict(entries=512))
    for name, base, size, rows in (
            ("small_dual", "dual", 512, [32,32,64,64,32,32]),
            ("small_match", "dual_agree", 1024, [32,32,64,64,32,32]),
            ("small_long", "dual", 512, [32,32,32,32,32,128]),
            ("small_shift", "dual", 512, [32,32,32,32,64,128])):
        add(name, base, hysteresis=4)
        p[name].update(sets=rows,bim=dict(entries=size))
    return raw, p


def verify(d, name):
    f, sim = d["frontend"], d["simulation"]
    t, l, m = f["tage"], f["l0_btb"], f["l1_btb"]
    geometry = [[b[k] for b in t["tables"]] for k in ("entries", "history_length", "tag_bits")]
    folded = (t["sequence"] or {}).get("fold", False)
    assert (sim["seed"], sim["rob_size"], sim["dispatch_width"], sim["commit_width"], sim["cdb_width"],
            sim["parallel"]["workers"], sim["record_events"], d["smt"]["mode"]) == (42,32,4,4,4,1,False,"disabled")
    assert d["execution"]["units"]["alu"]["count"] == 2
    assert all(d["basic_block"]["registers"][k+"_physical"] == 64 for k in ("integer","fp"))
    assert (f["fetch_width"], f["tage_pc_mode"], t["latency"], t["start"], t["rtl_compatible"],
            f["history"], f["redirect_delay"]) == (8, "fetch_start", 1, "response", True,
                                                 dict(update="per_branch", stale_policy="relookup"), 2)
    assert (t["counter_bits"], t["useful_bits"], f["bim"]["counter_bits"]) == (3,2,2)
    assert all(set(b) == {"entries","history_length","tag_bits"} for b in t["tables"])
    assert all(f[k+"_btb"]["layout"] == "single" and f[k+"_pc_mode"] == "bundle" for k in ("l0","l1"))
    assert (l["entries"], l["ways"], l["tag_bits"], l["latency"], m["sets"], m["ways"], m["tag_bits"],
            m["extended_entries"], m["latency"], m["extended_owner"]) == (8,8,12,0,128,2,18,64,1,"physical")
    assert f["icache"]["perfect"] and f["memory_fifo"] == dict(depth=8, drain_on_flush=True)
    assert f["pipeline"] == dict(output_latency=1, predecode_latency=1, stage_capacity=2)
    assert (f["ras"]["depth"], f["instruction_bytes"], f["bim"]["read_ports"], f["bim"]["write_ports"]) == (4,4,1,1)
    assert not f["bim"]["single_port"] and t["defer_aging"] and t["tag_group_size"] == 1
    assert f["btq"] == dict(capacity=16, allocation_width=4, training_width=1, coalesce=False)
    if not name.startswith("small"):
        assert geometry == [DEPTH, HISTORY, TAGS]
        assert f["bim"]["entries"] == 2048 and t["exit_tage_hysteresis"] == 1
        assert folded == (name in ("folded", "historical_pair"))
    return geometry


def design(name, warm):
    raw, p = options()
    raw["branch_prediction"]["profiles"] = [p[name]]
    raw["simulation"]["warmup_instructions"] = warm
    cfg = configure(raw)
    arch, = cfg["architectures"]["enabled"]
    assert arch.startswith("basic_block_ooo_commit@")
    d = variant_config(cfg, arch)
    d["frontend"].pop("variants")
    geom = verify(d, name)
    hw = hardware_estimate(d)
    layout = hw["layouts"]["selected"]
    return cfg, dict(config=d, arch=arch, geometry=geom, btq=hw["btq"], layout=layout,
                     bits=layout["groups"]["direction"]["sram_bits"] + sum(
                         entry["array_bits"] for key,entry in layout["memories"].items()
                         if key.endswith("_live") or (key=="bim" and not entry["sram"])), total=layout["total_bits"])


def manifest(name):
    return yaml.load((SOURCE/name/"config.yaml").read_text(), Loader=getattr(yaml,"CSafeLoader",yaml.SafeLoader))


def whole(name, cfg):
    old = manifest(name)
    for k in ("memory", "basic_block", "branch", "execution"):
        assert cfg[k] == old[k]
    w = old["workload"]
    root = BUILD/"trace_artifacts"/("benchmarks-"+STUDY)/name
    trace, elf = root/"spike-trace.log", root/"spike/main.elf"
    program = load_program(dict(w, trace=str(trace), elf=str(elf)), SEED)
    validate_program(program, cfg["execution"])
    times = sample_timing(program, cfg, SEED)
    warm = cfg["simulation"]["warmup_instructions"]
    with (SOURCE/name/"per_seed_results.csv").open() as stream:
        n = int(next(csv.DictReader(stream))["committed"])
    assert len(program) == warm+n and program[warm].pc == w["trace_stop_after_call"]
    digest = sha256()
    for ins in program:
        digest.update(repr(ins).encode())
    digest.update(repr(times).encode())
    return program, times, str(elf), dict(first_pc=program[warm].pc, work=digest.hexdigest(),
                                         elf=sha256(elf.read_bytes()).hexdigest(), study=STUDY)


def execute(job):
    name, path, stage, profiles, mode = job
    warm = manifest(name)["simulation"]["warmup_instructions"] if stage=="whole" else STAGES[stage][1]
    data = reference = None
    failed = []
    for profile in profiles:
        out = path/f"{name}.{profile}.json"
        start = time.monotonic()
        try:
            cfg, spec = design(profile, warm)
            fingerprint = sha256(json.dumps(spec["config"],sort_keys=True).encode()).hexdigest()
            if out.exists():
                row = json.loads(out.read_text())
                assert row["fingerprint"] == fingerprint, "incompatible checkpoint"
            else:
                if data is None:
                    if stage=="whole":
                        data = whole(name,cfg)
                    else:
                        offsets, _, n = STAGES[stage]
                        data = cached(name,cfg,offsets[name],n)
                if mode=="cycle":
                    row, obs = sample(name,profile,spec["arch"],cfg,data)
                    row["stream"] = sha256(str([(r["index"],r["pc"],r["actual"]) for r in obs]).encode()).hexdigest()
                    del obs
                else:
                    counts = replay(spec["config"],data,int(mode))
                    row = dict(name=name,profile=profile,counts=dict(counts),signature=data[-1],
                               n=len(data[0]), misses=counts["miss"], stream=counts["seen"])
                row.update(fingerprint=fingerprint,bits=spec["bits"],total=spec["total"],
                           seconds=time.monotonic()-start,rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
            group = (row["signature"],row["n"],row["stream"])
            if reference is None:
                reference = group
            assert reference == group, "unmatched work"
            if not out.exists():
                tmp = out.with_suffix(".tmp")
                tmp.write_text(json.dumps(row))
                tmp.replace(out)
                print(name,profile,row.get("cycles","-"),row["misses"],round(row["seconds"],2),flush=True)
            gc.collect()
        except Exception:
            with (path/"errors.log").open("a") as log:
                print(name,profile,time.monotonic()-start,traceback.format_exc(),file=log)
            print("FAILED",name,profile,flush=True)
            failed.append((name,profile))
    return failed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage",choices=[*STAGES,"whole","synth"])
    parser.add_argument("label")
    parser.add_argument("profiles",nargs="+")
    parser.add_argument("--work",nargs="+")
    parser.add_argument("--mode",choices=["cycle","0","4","12"],default="cycle")
    parser.add_argument("--workers",type=int,choices=range(1,7),default=3)
    parser.add_argument("--out",type=Path,default=ROOT)
    args=parser.parse_args()
    if not __debug__:
        parser.error("validation requires Python assertions")
    start=time.monotonic()
    path = args.out/args.label
    path.mkdir(exist_ok=True,parents=True)
    if args.stage=="whole":
        work = sorted((x.parent.name for x in SOURCE.glob("*/config.yaml")),
                      key=lambda n:-manifest(n)["simulation"]["warmup_instructions"])
        assert len(work)==13 and args.mode=="cycle" and len(args.profiles)<=5
    elif args.stage=="synth":
        work=[]
    else:
        work=list(STAGES[args.stage][0])
        assert args.mode=="cycle" or args.stage=="dev"
    if args.work:
        assert set(args.work)<=set(work)
        work=args.work
    assert len(set(work))==len(work) and len(set(args.profiles))==len(args.profiles)
    specs={name:design(name,0)[1] for name in args.profiles}
    print("depth, history, tags", next(iter(specs.values()))["geometry"],flush=True)
    for name,spec in specs.items():
        print(name,spec["bits"],spec["total"],flush=True)
    plan=dict(stage=args.stage,mode=args.mode,work=work,profiles=args.profiles)
    if (path/"plan.json").exists():
        assert plan==json.loads((path/"plan.json").read_text()),"choose a new label"
    else:
        (path/"plan.json").write_text(json.dumps(plan))
        (path/"designs.json").write_text(json.dumps(specs,indent=2))
    if not (path/"designs.json").exists() or json.loads((path/"designs.json").read_text()) != json.loads(json.dumps(specs)):
        raise ValueError("resolved design changed, select a fresh label")
    if args.stage=="synth":
        for name,spec in specs.items():
            for case in CASES:
                dest=path/f"{case}.{name}.json"
                if dest.exists():
                    continue
                log=[]
                counts=replay(spec["config"],case,8 if case=="Y" else 0,log)
                tmp = dest.with_suffix(".tmp")
                tmp.write_text(json.dumps(dict(log=log,counts=dict(counts))))
                tmp.replace(dest)
        return
    jobs=[(name,path,args.stage,args.profiles,args.mode) for name in work]
    if (path/"status.json").exists() and all((path/f"{w}.{a}.json").exists() for w in work for a in args.profiles):
        for job in jobs:
            if execute(job):
                raise SystemExit(1)
        return
    if args.workers == 1:
        failed = sum(map(execute, jobs), [])
    else:
        with get_context("fork").Pool(min(len(jobs),args.workers),maxtasksperchild=1) as pool:
            failed=sum(pool.map(execute,jobs,chunksize=1),[])
    (path/"status.json").write_text(json.dumps(dict(seconds=time.monotonic()-start,failed=failed,
        workers=args.workers,completed=len(jobs)*len(specs)-len(failed))))
    if failed:
        raise SystemExit(1)


if __name__=="__main__":
    main()
