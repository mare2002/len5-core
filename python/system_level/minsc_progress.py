"""Record round outcomes from individually matched jobs and attributed conditional events."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
from pathlib import Path

from .sc_report import write_rows
from .minsc_report import main as report, PAIR, eligible
from .sc_study import read, atomic


def rows(folder,name):
    with (folder/f"{name}.csv").open() as f:
        return list(csv.DictReader(f))


def note(root,labels,question,why,next_step):
    file=root/"hypotheses.json"
    data=read(file) if file.exists() else {}
    for label in labels.split():
        assert label not in data,label
        data[label]=dict(hypothesis=question,evidence=why,next=next_step,
                         at=datetime.now(timezone.utc).isoformat())
    atomic(file,data)


def log(root):
    data=read(root/"hypotheses.json")
    calls=defaultdict(list)
    whole=rows(root,"whole")
    screen=rows(root,"windows")
    for r in rows(root,"calls"):
        calls[r["label"],r["profile"]].append(r)
    def integer(r,k):
        return int(r.get(k) or 0)
    def stamp(r):
        return float(r.get("elapsed_min",0) or 0)
    def cost(r):
        return integer(r,"delta")
    def less(r):
        return (integer(r,"cycles"),integer(r,"misses"))
    rounds=[]
    expected={}
    groups=defaultdict(list)
    best={}
    path=[]
    for r in sorted(whole+screen,key=stamp):
        parent,name,tag=r["parent"],r["profile"],r["label"]
        if parent not in PAIR or parent==name or not r.get("base_cycles"):
            continue
        stage=r["stage"]
        if stage=="whole":
            groups[name].append({k:integer(r,k) for k in
                              ("seed","base_cycles","base_misses","full_cycles","full_misses")})
        if tag.startswith("archive/"):
            continue
        compared=[o for o in (whole if stage=="whole" else screen)
                  if o["parent"]==parent and o["stage"]==stage and o["group"]==r["group"]
                  and r["seed"]==o["seed"] and stamp(o)<=stamp(r) and o["profile"]!=name]
        cheaper=min((o for o in compared if cost(o)<cost(r)),key=less,default=None)
        faster=min((o for o in compared if less(o)[0]<less(r)[0]),key=cost,default=None)
        q=dict(data.get(tag,{}))
        q.update(batch=tag,parent=parent,profile=name,stage=stage,seed=r['seed'])
        for x in ("elapsed_min","delta","extra_array","cycles","misses","base_cycles","base_misses",
                  "sc_fixed","sc_harmed","sc_inconclusive","sc_writes","sc_quiet_skip","sc_stale",
                  "sc_stage_bypasses","sc_overlap_reads","sc_overlap_replays","direct_miss_delta","trajectory_delta"):
            q[x]=integer(r,x) if x.startswith("sc_") else r.get(x,"")
        if tag not in expected:
            expected[tag]=read(root/tag/"sc_diff.json")
        q["expected_bits"]=expected[tag][name]["delta"]
        assert q["expected_bits"]==cost(r)
        for mode,other in (("faster",faster),("cheaper",cheaper)):
            if other is not None:
                q[mode]=other["profile"]
                for k in ("cycles","misses","delta"):
                    q[k+"_vs_"+mode]=integer(r,k)-integer(other,k)
        for k in ("cycles","misses"):
            x=max(calls[tag,name],key=lambda v:int(v["delta_"+k]))
            q["worst_"+k]=x["work"]
            q["loss_"+k]=x["delta_"+k]
        ok=int(r["base_cycles"])<=0 and int(r["base_misses"])<=0
        guard=stage=="whole" and int(r["full_cycles"])<0 and int(r["full_misses"])<0
        if stage!="whole":
            q["result"]="screen improved both" if ok else "screen loss or tie"
        elif eligible(groups[name]):
            q["result"]="verified across seeds"
        else:
            q["result"]="provisional" if ok and guard else "fails parent or Full"
        if name.endswith("__mshadow"):
            assert int(r["base_cycles"])==int(r["base_misses"])==0
            q["result"]="equivalent control"
        rounds.append(q)
        if stage=="whole" and ok and guard and not name.endswith("__mshadow"):
            for goal,value in (("cycles",int(r["cycles"])),("misses",int(r["misses"])),("bits",cost(r))):
                key=parent,r["seed"],goal
                if value<best.get(key,1<<30):
                    best[key]=value
                    path.append(dict(parent=parent,profile=name,seed=r["seed"],elapsed_min=stamp(r),goal=goal,value=value))
    write_rows(root/"iterations.csv",rounds)
    write_rows(root/"history.csv",path)
    trial=[]
    for fn in sorted((root/"screening").glob("*/replay.csv")):
        stage=fn.parent.name
        for r in rows(fn.parent,"replay"):
            if r["work"]=="all":
                trial.append(dict(data.get(stage,{}),batch=stage,**r))
    write_rows(root/"trials.csv",trial)
    counts=Counter()
    for r in rows(root,"resources"):
        counts.update({k:integer(r,k) for k in ("calls","failures","remaining")})
    print(counts,len(rounds),"paired rounds,",len(trial),"fixed-context trials")
    if missing:=sorted(set(r["batch"] for r in rounds+trial)-data.keys()):
        print("Need interpretation",*missing)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("--note",nargs=4,metavar=("LABELS","HYPOTHESIS","EVIDENCE","NEXT"))
    parser.add_argument("--reuse",action="store_true")
    a=parser.parse_args()
    if a.note:
        note(a.root,*a.note)
    else:
        if not a.reuse:
            report(a.root)
        log(a.root)
