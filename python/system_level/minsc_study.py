"""Run opt-in minimum-cost SC batches with one lock, worker cap and original clock."""
from .selection_study import study
import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import fcntl
import json
from multiprocessing import RawArray, Value
import os
from pathlib import Path
import shlex
import time

from . import selection_diagnosis, sc_report, minsc, minsc_profiles, minsc_codes
from .predictor_hardware import exit_ways

BASES = {"dual__ways14":(35328,75902), "dual__ways24":(48128,88780),
         "full":(118784,157954), "dual_four":(73728,114524)}
study.STAGES["reserved_far"] = (dict.fromkeys(study.EXTRA,250000),10000,20000)
study.STAGES["edge"] = ({"cubic":114000,"sglib-combined":40500,"matmult-int":37000,"ud":0},2000,4500)


def watch(sim):
    finish=selection_diagnosis.watch(sim)
    fe=sim.frontend
    if not getattr(fe.predictors.tage.sc,"shadow",False):
        return finish
    # The earlier probes omit warm service. Keep only primitive immutable
    # evidence, and only for the shadow reference used in service replay.
    service=fe.train_client
    lookup=fe.direction_lookup
    events=[]
    operands={}
    def train(entry,cycle,client):
        if client=="tage" and (m:=entry.fetched.meta.get("tage")):
            f=entry.fetched
            e=minsc.Evidence.read(m,owner_fields=True)
            events.append((cycle,f.source.pc,f.source.lookup_history,m["slot"],m["winner"],
                           m["alternate_exit"],m["bim"][1],m["provider"],entry.resolution[0],entry.index,
                           e.owner,any(b.lookup is not None and not b.done for b in fe.predecode)))
        service(entry,cycle,client)
    def read(bundle,history):
        out=lookup(bundle,history)
        if out:
            operands[bundle.seq]=tuple(info["tage"]["bim"][1] for _,info in out.values())
        return out
    def save(obs,path):
        for r in obs:
            if r["deciding"] and r["snapshot"]:
                r["bim_lanes"]=operands[r["request"]]
                assert len(r["eligible"])==len(r["bim_lanes"])
        study.sc_diagnosis.save(events,path.parent.parent.parent/"services"/path.parent.name/path.name)
        finish(obs,path)
    fe.direction_lookup,fe.train_client=read,train
    return save


for path in (Path(__file__),Path(sc_report.__file__),Path(minsc.__file__),Path(minsc_profiles.__file__),Path(minsc_codes.__file__)):
    study.SOURCES[path.name]=path.read_bytes()


def parent(profile):
    return next(p for p in BASES if profile==p or profile.startswith(p+"__"))


def validate(names,seed):
    diff={}
    for name in names:
        p=parent(name)
        base=study.design(p,seed)[1]
        assert (base["bits"],sc_report.ledger(base)["implementation_bits"])==BASES[p]
        d=study.design(name,seed)[1]
        cfg=deepcopy(d["config"])
        t=cfg["frontend"]["tage"]
        assert d["geometry"]==[[128,128,256,256,128,128],[2,4,8,16,32,64],[7,7,8,8,9,9]]
        assert (t["counter_bits"],t["useful_bits"],cfg["frontend"]["bim"]["entries"])==(3,2,2048)
        if p.startswith("dual__"):
            assert list(exit_ways(t))==[int(p[-2])]*4+[4,4]
        diff[name]=dict(parent=p,parent_hash=study.digest(base["config"]),corrector=t["corrector"],
                        delta=sc_report.ledger(d)["implementation_bits"]-BASES[p][1])
        t["corrector"]=None
        assert cfg==base["config"],name
    return diff


class Budget:
    """Stop new work on surplus workers at job boundaries. No external signals."""
    def __init__(self,root,count):
        self.root=root
        self.maximum=count
        self.limit=min(count,4)
        self.votes=RawArray("i",6)
        self.position=Value("i",0)
        self.last=time.monotonic()
        self.swap=None
        self.sample_time=-1e6
        self.sample(study.host(),{})

    def ready(self,pid):
        return pid in self.votes

    def distribute(self,jobs):
        self.queue=sorted(jobs,key=lambda j:(-j[3],j[0]))
        self.position.value=0

    def take(self,clock):
        while self.position.value<len(self.queue) and study.remaining(clock)>1800:
            if not self.ready(os.getpid()):
                time.sleep(.5)
                continue
            with self.position.get_lock():
                i=self.position.value
                if i>=len(self.queue):
                    break
                self.position.value=i+1
            yield self.queue[i]

    def publish(self,workers):
        allowed=list(workers)[:self.limit]
        self.votes[:]=allowed+[0]*(6-len(allowed))

    def sample(self,h,workers):
        now=time.monotonic()
        if workers and now-self.sample_time<4:
            return
        self.sample_time=now
        rss={}
        for pid in workers:
            try:
                for line in Path(f"/proc/{pid}/status").read_text().splitlines():
                    if line.startswith("VmRSS:"):
                        rss[pid]=int(line.split()[1])//1024
            except FileNotFoundError:
                pass
        pressure={k:float(Path("/proc/pressure/"+k).read_text().split()[1].split("=")[-1])
                  for k in ("memory","cpu","io")}
        swap=int(h["pswpout"])+int(h["pswpin"])
        activity=swap-(self.swap or swap)
        self.swap=swap
        mem,load=h["MemAvailable"],h["load"][0]
        cap=self.maximum
        if mem<2200 or pressure["memory"]>1 or pressure["io"]>18 or activity>16384:
            cap=0
        elif mem<3600 or pressure["memory"]>.1 or pressure["io"]>8 or activity>2048 or pressure["cpu"]>40:
            cap=1
        elif mem<5000 or load>8 or pressure["cpu"]>16 or pressure["io"]>4 or activity>128:
            cap=min(2,cap)
        elif mem<6500 or load>6.6 or pressure["cpu"]>6 or activity>32:
            cap=min(4,cap)
        # Recovery is gradual. Require two clean samples per new admission.
        if cap<self.limit or (cap>self.limit and now-self.last>=8):
            self.limit=min(cap,self.limit+1)
            self.last=now
        self.publish(workers)
        record=dict(time=datetime.now(timezone.utc).isoformat(),limit=self.limit,cap=cap,pressure=pressure,
                    allowed=list(workers)[:self.limit], affinity=len(os.sched_getaffinity(0)),
                    load=h["load"],available=mem,swap=h["SwapFree"],swap_pages=activity,rss=rss,disk=h["disk_mib"])
        with (self.root/"resources.jsonl").open("a") as log:
            print(json.dumps(record),file=log)


def run(root,line,budget,clock):
    parser=argparse.ArgumentParser()
    parser.add_argument("stage",choices=[*study.STAGES,"whole"])
    parser.add_argument("label")
    parser.add_argument("profiles",nargs="+")
    parser.add_argument("--seed",type=int,default=42)
    parser.add_argument("--work",nargs="+")
    parser.add_argument("--trace",nargs="+",default=[])
    args=parser.parse_args(line)
    assert Path(args.label).name==args.label and args.label not in (".","..")
    args.workers=budget.maximum
    args.admission=budget
    args.mode="cycle"
    if args.stage!="whole" and not args.stage.startswith("reserved"):
        for w in args.work or study.STAGES[args.stage][0]:
            offset,warm,n=study.window(args.stage,w)
            _,available,end=study.window("whole",w)
            assert 0<=offset and 0<=warm<=available+offset and 0<n<end-offset,(w,offset,warm,n,end)
    diffs=validate(args.profiles,args.seed)
    path=root/args.label/"sc_diff.json"
    if path.exists():
        assert study.read(path)==diffs
    else:
        study.atomic(path,diffs)
    study.run(args,root,clock)


def main():
    study.sc_diagnosis.watch = watch
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("queues",nargs="+",type=Path)
    parser.add_argument("--workers",type=int,choices=range(1,7),default=4)
    args=parser.parse_args()
    root=args.root
    root.mkdir(parents=True,exist_ok=True)
    if not __debug__:
        parser.error("enable assertions")
    with (root/"queue.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if not (root/"clock.json").exists():
            start=datetime.now(timezone.utc)
            study.atomic(root/"clock.json",dict(start=start.isoformat(),target=(start+timedelta(hours=11)).isoformat(),
                local=start.astimezone(study.ZONE).isoformat(),monotonic_start=time.monotonic(),
                boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip()))
        clock=study.read(root/"clock.json")
        clock["deadline"]=(datetime.fromisoformat(clock["target"])+timedelta(minutes=30)).isoformat()
        budget=Budget(root,args.workers)
        batches=[shlex.split(line,comments=True) for path in args.queues for line in path.read_text().splitlines()]
        batches=[line for line in batches if line]
        while batches:
            study.atomic(root/"pending.json",batches)
            if study.remaining(clock)<1800:
                raise SystemExit("target reached")
            run(root,batches[0],budget,clock)
            batches.pop(0)
        study.atomic(root/"pending.json",[])


if __name__=="__main__":
    main()
