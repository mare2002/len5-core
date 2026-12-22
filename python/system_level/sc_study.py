"""Bounded, single-machine scheduler for the statistical corrector investigation."""
from . import native_study as native   # caps numerical libraries before imports

import argparse
import csv
from datetime import datetime, timedelta
import fcntl
import gc
from hashlib import sha256
import json
import os
from pathlib import Path
import resource
import shutil
import signal
import sys
import time
import traceback
from zoneinfo import ZoneInfo

from . import sc_diagnosis, sc_live, statistical  # include lazily loaded engines in source archive
from .exit_sequence_diagnostics import observe
from .sc_profiles import design
from .spike import records

ROOT = native.BUILD / "sc-20261220"
RESERVED = native.BUILD/"trace_artifacts"/"benchmarks-embench-50"
EXTRA = ("huffbench","nbody","picojpeg","qrduino","wikisort")
STAGES = dict(native.STAGES, hot=({"cubic":68000, "sglib-combined":48000}, 6000, 12000),
              reserved=(dict.fromkeys(EXTRA,64000),20000,40000),
              reserved_late=(dict.fromkeys(EXTRA,180000),30000,50000),
              screen=({"cubic":68000, "sglib-combined":48000, "slre":11000, "st":4000}, 2000, 5000))
ZONE = ZoneInfo("Europe/Zurich")
# Waiting for the previous queue to release the lock may take minutes. Archive
# the exact imported generation even if the next research change lands meanwhile.
MODULES = {k.split(".")[-1] for k in sys.modules if k.startswith("system_level.")}
SOURCES = {p.name:p.read_bytes() for p in Path(__file__).parent.glob("*.py") if p.stem in MODULES}


def atomic(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+".part")
    tmp.write_text(data if isinstance(data,str) else json.dumps(data,indent=1))
    tmp.replace(path)


def digest(obj):
    return sha256(json.dumps(obj,sort_keys=True).encode()).hexdigest()


def read(path):
    return json.loads(path.read_text())


def inputs(name):
    if name in EXTRA:
        folder=RESERVED/name
        result={}
        for file in (folder/"spike-trace.log",folder/"spike/main.elf",folder/"symbols.txt"):
            h=sha256()
            with file.open("rb") as stream:
                while chunk:=stream.read(1<<20):
                    h.update(chunk)
            result[file.name]=h.hexdigest()
        return result
    folder=native.BUILD/"trace_artifacts"/("benchmarks-"+native.STUDY)/name
    return {file.name:sha256(file.read_bytes()).hexdigest() for file in
            (folder/"spike-trace.log",folder/"spike/main.elf",native.SOURCE/name/"config.yaml",
             native.SOURCE/name/"per_seed_results.csv")}


def reserved(name,cfg,offset,warm,n,seed):
    """Additional inputs excluded from the archived suite. No outcome-based sampling."""
    folder=RESERVED/name
    trace,elf=folder/"spike-trace.log",folder/"spike/main.elf"
    entry,=(int(line.split()[0],16) for line in (folder/"symbols.txt").read_text().splitlines()
            if line.split()[-1:]==["benchmark"])
    begin=next(i for i,r in enumerate(records(trace,0)) if r[0]==entry)
    skip=begin+offset-warm
    assert skip>=begin
    info=dict(native.manifest("cubic")["workload"],trace=str(trace),elf=str(elf),trace_hart=0,
              trace_start_pc=None,trace_stop_after_call=None,trace_skip=skip,
              trace_stop_at_self_jump=True,instructions=n+warm)
    program=native.load_program(info,seed)
    assert len(program)==n+warm
    native.validate_program(program,cfg["execution"])
    times=native.sample_timing(program,cfg,seed)
    signature=dict(entry=entry,offset=offset,skip=skip,first_pc=program[warm].pc,
                   study=RESERVED.name,elf=sha256(elf.read_bytes()).hexdigest(),
                   work=sha256(repr((program,times)).encode()).hexdigest())
    return program,times,str(elf),signature


def host():
    mem = {s.split(":")[0]:int(s.split()[1])//1024 for s in Path("/proc/meminfo").read_text().splitlines()
           if s.startswith(("MemAvailable:", "SwapFree:"))}
    vm = dict(s.split() for s in Path("/proc/vmstat").read_text().splitlines() if s.startswith(("pswpin ","pswpout ")))
    return dict(**mem, **vm, disk_mib=shutil.disk_usage(native.BUILD).free>>20,
                load=os.getloadavg(),pressure={k:Path("/proc/pressure/"+k).read_text().splitlines()[0]
                                              for k in ("cpu","memory")})


def remaining(clock):
    end=datetime.fromisoformat(clock["deadline"])
    left=(end-datetime.now(ZONE)).total_seconds()
    if Path("/proc/sys/kernel/random/boot_id").read_text().strip()==clock["boot_id"]:
        span=(end-datetime.fromisoformat(clock["start"])).total_seconds()
        left=min(left,span-(time.monotonic()-clock["monotonic_start"]))
    return left


def run_one(folder, plan, work, profile, spec, data, key):
    started=time.monotonic()
    cpu=time.process_time()
    dest=folder/f"{work}.{profile}.json"
    cfg,s=spec
    cfg["simulation"]["warmup_instructions"]=plan["windows"][work][1]
    def watch(sim):
        save=sc_diagnosis.watch(sim)
        return lambda obs:save(obs,folder.parent/"diagnosis"/folder.name/f"{work}.{profile}.gz")
    use_probe=work in plan["trace"]
    if plan["mode"]=="cycle":
        row,obs=native.sample(work,profile,s["arch"],cfg,data,seed=plan["seed"],probe=watch if use_probe else None)
        row["counts"]={k[3:] if k.startswith("bp_sc_") else k:v for k,v in row["counts"].items()}
        if s["config"]["frontend"]["tage"].get("corrector"):
            c=row["counts"]
            assert c.get("sc_reached",0)==c.get("bp_dir_predictions",0), "measured SC coverage"
        row["stream"]=sha256(str([(r["index"],r["pc"],r["actual"]) for r in obs]).encode()).hexdigest()
        if plan["stage"]=="whole" and plan["seed"]==42:
            ref=read(native.ROOT/"reference"/f"{work}.full.json")
            for field in ("stream","signature","n","warmup"):
                assert ref[field]==row[field], (work,field)
            if profile in ("full","dual_tail","dual","dual_fast","dual_live"):
                group=("hotspots" if work in ("cubic","sglib-combined") else "tail_check") if profile=="dual_tail" else (
                       "reference" if profile=="full" else "candidates")
                old=read(native.ROOT/group/f"{work}.{profile}.json")
                assert (old["cycles"],old["misses"])==(row["cycles"],row["misses"])
    else:
        observations=[] if use_probe else None
        counts=native.replay(s["config"],data,int(plan["mode"]),audit=observations)
        if use_probe:
            sc_diagnosis.save(observations,folder.parent/"diagnosis"/folder.name/f"{work}.{profile}.gz")
        row=dict(name=work,profile=profile,counts=dict(counts),signature=data[-1],
                 n=len(data[0]),misses=counts["miss"],stream=counts["seen"])
    row.update(seed=plan["seed"],fingerprint=key,bits=s["bits"],total=s["total"],
               seconds=time.monotonic()-started,cpu=time.process_time()-cpu,
               rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    atomic(dest,row)
    print(work,profile,row.get("cycles","replay"),row["misses"],round(row["seconds"],2),flush=True)


def worker(folder,plan,jobs,specs,clock):
    os.nice(8)
    work0=data=None
    for work,profile,key,estimate in jobs:
        if remaining(clock)<max(900,estimate+300):
            break
        try:
            if work!=work0:
                data=None
                gc.collect()
                cfg=specs[profile][0]
                offset,warm,n=plan["windows"][work]
                cfg["simulation"]["warmup_instructions"]=warm
                if plan["stage"]=="whole":
                    native.SEED=plan["seed"]
                    data=native.whole(work,cfg)
                elif work in EXTRA:
                    data=reserved(work,cfg,offset,warm,n,plan["seed"])
                else:
                    assert plan["seed"]==42
                    data=native.cached(work,cfg,offset,n)
                work0=work
            run_one(folder,plan,work,profile,specs[profile],data,key)
            gc.collect()
        except Exception:
            work0=data=None
            error=traceback.format_exc()
            atomic(folder/"failures"/f"{work}.{profile}.txt",error)
            print("FAILED",work,profile,error,flush=True)


def window(stage,w):
    if stage=="whole":
        with (native.SOURCE/w/"per_seed_results.csv").open() as f:
            n=int(next(csv.DictReader(f))["committed"])
        return (0,native.manifest(w)["simulation"]["warmup_instructions"],n)
    offsets,warm,n=STAGES[stage]
    return offsets[w],warm,n


def run(args,root,clock):
    start=time.monotonic()
    folder=root/args.label
    assert folder.parent==root and args.label not in ("diagnosis","sources")
    names=sorted(p.parent.name for p in native.SOURCE.glob("*/config.yaml"))
    assert len(names)==13 and len(args.profiles)==len(set(args.profiles))
    if args.stage.startswith("reserved"):
        names=list(EXTRA)
    work=args.work or (names if args.stage=="whole" else list(STAGES[args.stage][0]))
    assert len(work)==len(set(work)) and set(work)<=set(names) and set(args.trace)<=set(work)
    assert args.mode=="cycle" or args.stage=="dev"
    specs={p:design(p,args.seed) for p in args.profiles}
    windows={w:window(args.stage,w) for w in work}
    # Freeze loaded simulator and research sources. Workers fork this exact generation.
    code={name:sha256(content).hexdigest() for name,content in SOURCES.items()}
    archive=root/"sources"/digest(code)
    archive.mkdir(exist_ok=True,parents=True)
    for f in code:
        target=archive/f
        if not target.exists():
            tmp=archive/(f+".part")
            tmp.write_bytes(SOURCES[f])
            tmp.replace(target)
        assert sha256(target.read_bytes()).hexdigest()==code[f]
    plan=dict(stage=args.stage,mode=args.mode,windows=windows,profiles=args.profiles,seed=args.seed,
              trace=args.trace,code=code,inputs={w:inputs(w) for w in work},
              designs={p:digest(s) for p,(_,s) in specs.items()})
    plan_file=folder/"plan.json"
    if plan_file.exists():
        assert digest(plan)==digest(read(plan_file)), "different code, design or input, use new label"
    atomic(folder/"designs.json",{p:s for p,(_,s) in specs.items()})
    atomic(plan_file,plan)
    pending=[]
    expected={}
    for w in work:
        for name,(_,s) in specs.items():
            key=digest((digest(plan),w,name))
            dest=folder/f"{w}.{name}.json"
            expected[dest]=key
            if dest.exists():
                assert read(dest)["fingerprint"]==key
                continue
            est=(sum(windows[w][1:])*.00065+2)*(1.5 if w in args.trace else 1)
            pending.append((w,name,key,est))
    if not pending and (folder/"status.json").exists():
        status = read(folder/"status.json")
        if status["finished"] and not status["remaining"]:
            print(folder,"already verified",flush=True)
            return
    print(folder, "jobs",len(pending),"seed",args.seed,"remaining",int(remaining(clock)),flush=True)
    for p,(_,s) in specs.items():
        print(p,s['geometry'],s['bits'],s['total'],flush=True)
    # Longest first, keep a decoded workload hot for the other profiles in each bin.
    available=len(os.sched_getaffinity(0))
    limit=Path("/sys/fs/cgroup/cpu.max")
    if limit.is_file():
        quota,period=limit.read_text().split()
        if quota!="max":
            available=min(available,max(1,int(quota)//int(period)))
    admission=getattr(args,"admission",None)
    if admission:
        admission.distribute(pending)
    bins=[[] for _ in range(min(args.workers,len(pending),max(1,available-1)))]
    for job in sorted(pending,key=lambda j:-j[3]):
        min(bins,key=lambda b:sum(j[3] for j in b)).append(job)
    todo=[sorted(b,key=lambda j:(-j[3],j[0])) for b in bins]
    live={}
    peaks=[]
    status=folder/"status.json"
    clock_start=datetime.now(ZONE).isoformat()
    def update(done=False):
        left=[p.stem for p in expected if not p.exists()]
        stats=dict(start=clock_start,now=datetime.now(ZONE).isoformat(),seconds=time.monotonic()-start,
                   completed=len(expected)-len(left),remaining=left,finished=done,workers=list(live),
                   failures=[p.stem for p in (folder/"failures").glob("*.txt") if p.stem in left],
                   resources=host(),worker_usage=peaks,deadline=clock["deadline"])
        atomic(status,stats)
        atomic(root/"progress.txt",f"{stats['now']}  {folder.name}  {stats['completed']}/{len(expected)} finished"
               f"  {len(live)} workers  {len(stats['failures'])} failed\nNext jobs\n"+"\n".join(left))
        return left
    update()
    while todo or live:
        h=host()
        if admission:
            admission.sample(h,live)
            if admission.position.value>=len(pending):
                todo.clear()
        if remaining(clock)<1800 or h["disk_mib"]<2048:
            todo.clear()
        while todo and (h["MemAvailable"]>3000+500*len(live) or (not live and h["MemAvailable"]>1600)):
            if admission and len(live)>=admission.limit:
                break
            b=todo.pop(0)
            if sum(j[3] for j in b)>remaining(clock)-1800:
                print("Deferring jobs past report reserve",flush=True)
                continue
            pid=os.fork()
            if not pid:
                try:
                    worker(folder,plan,admission.take(clock) if admission else b,specs,clock)
                finally:
                    os._exit(0)
            live[pid]=b
            if admission:
                admission.publish(live)
        if remaining(clock)<600:
            for pid in live:
                os.kill(pid,signal.SIGTERM)
        for pid in list(live):
            result,rc,u=os.wait4(pid,os.WNOHANG)
            if result:
                peaks.append(dict(pid=pid,status=rc,seconds=u.ru_utime+u.ru_stime,rss_kib=u.ru_maxrss))
                del live[pid]
        update()
        if live or todo:
            time.sleep(2)
    left=update(True)
    if left:
        raise SystemExit(f"{len(left)} uncompleted jobs, see {status}")


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--overnight",action="store_true",required=True)
    ap.add_argument("stage",choices=[*STAGES,"whole"])
    ap.add_argument("label")
    ap.add_argument("profiles",nargs="+")
    ap.add_argument("--work",nargs="+")
    ap.add_argument("--trace",nargs="+",default=[])
    ap.add_argument("--seed",type=int,default=42)
    ap.add_argument("--workers",type=int,choices=range(1,7),default=5)
    ap.add_argument("--mode",choices=["cycle","0","4","12"],default="cycle")
    ap.add_argument("--root",type=Path,default=ROOT)
    args=ap.parse_args()
    if not __debug__:
        ap.error("assertions required")
    root=args.root
    root.mkdir(exist_ok=True,parents=True)
    with (root/"queue.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        clock=root/"clock.json"
        if not clock.exists():
            start=datetime.now(ZONE)
            end=min(start+timedelta(hours=8),start.replace(hour=9,minute=0,second=0,microsecond=0))
            if start>=end:
                ap.error("morning cutoff already reached")
            atomic(clock,dict(start=start.isoformat(),monotonic_start=time.monotonic(),
                    target=min(end,start+timedelta(hours=6)).isoformat(),deadline=end.isoformat(),
                    boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip()))
        run(args,root,read(clock))


if __name__=="__main__":
    main()
