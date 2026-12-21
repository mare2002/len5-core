"""Matched SC study report with verified prior controls and explicit screen separation."""
import argparse
import csv
import shlex
from datetime import datetime,timezone
from pathlib import Path
from hashlib import sha256
from collections import defaultdict

from . import sc_report as report
from .sc_study import ROOT as ARCHIVE, read, digest, atomic
from .sc_report import write_rows


def iterations(root,matrix):
    """Reconcile every completed comparison with the human experiment notebook."""
    notes={}
    if (root/"rounds.tsv").exists():
        with (root/"rounds.tsv").open() as stream:
            for item in csv.DictReader(stream,delimiter="\t"):
                notes[item.pop("batch")]=item
    out=[]
    suites={seed:group for (stage,seed,work),group in matrix.items() if stage=="whole" and len(work)==13}
    for (stage,seed,work),group in matrix.items():
        controls=suites.get(seed,{}) | group if stage=="whole" else group
        parents={report.without_sc(s):p for p,(_,s,_) in controls.items()
                 if not s["config"]["frontend"]["tage"].get("corrector")}
        totals={p:(report.ledger(s)["implementation_bits"],sum(r["cycles"] for r in rows),sum(r["misses"] for r in rows))
                for p,(_,s,rows) in group.items()}
        pareto=report.frontier(totals)
        for p,(label,s,rows) in group.items():
            if label.startswith("archived/"):
                continue
            root_name=p.split("__")[0]
            parent=parents.get(report.without_sc(s))
            if parent==p or parent is None:
                parent=root_name if root_name in controls else "full"
            if parent in group:
                _,base,ref=group[parent]
            elif parent in controls:
                _,base,calls=controls[parent]
                ref=[r for r in calls if r["name"] in work]
            else:
                continue
            ratio,dc,dm=report.relative(rows,ref)
            delta=[(r["cycles"]-b["cycles"],r["misses"]-b["misses"],r["name"]) for r,b in zip(rows,ref)]
            loss=max(delta)
            err=max(delta,key=lambda t:t[1])
            cost=totals[p][0]
            cheap=[(c,m,name) for name,(bits,c,m) in totals.items() if bits<=cost]
            best=min(cheap)
            result=("reference" if p==parent else "tie" if not (dc or dm) else
                    "both" if dc<0 and dm<0 else "speed only" if dc<0 else
                    "accuracy only" if dm<0 else "neither")
            out.append(dict(batch=label,stage=stage,seed=seed,calls=len(work),profile=p,reference=parent,
                            bits=s["total"],added=s["total"]-base["total"],cycles=totals[p][1],misses=totals[p][2],
                            delta_cycles=dc,delta_misses=dm,ipc_percent=(ratio-1)*100,frontier=int(p in pareto),
                            strict_bits=cost,strict_added=cost-report.ledger(base)["implementation_bits"],
                            result=result,official=int(stage=="whole" and len(work)==13),
                            most_accurate_within_budget=min(cheap,key=lambda t:(t[1],t[0]))[2],
                            fastest_within_budget=best[2],delta_best_cycles=totals[p][1]-best[0],
                            delta_best_misses=totals[p][2]-best[1],worst_cycles=loss[2],loss=loss[0],
                            worst_misses=err[2],errors=err[1],biggest_gain=min(delta)[2],gain=-min(delta)[0],
                            excluding_biggest=dc-min(delta)[0],**notes.get(label,{})))
    write_rows(root/"iterations.csv",out)


def comparisons(root,reference):
    """Separate strict hardware budgets and extra-cycle results by seed and parent."""
    suites=defaultdict(dict)
    with (root/"whole.csv").open() as f:
        for r in csv.DictReader(f):
            suites[int(r["seed"])][r["profile"]]=r
    pairs,budgets=[],[]
    for seed,group in suites.items():
        points={k:tuple(int(r[c]) for c in ("implementation_bits","cycles","misses"))
                for k,r in group.items()}
        pareto=report.frontier(points)
        for p,r in group.items():
            cost,cycles,misses=points[p]
            assert int(r["n"])==475123
            peers=dict(full="full",tail="dual_tail",one="dual",full_sc=reference,off=r["parent"])
            base=dict(seed=seed,profile=p,parent=r["parent"],family=r["family"],label=r["label"],
                      extra_latency=r["extra_latency"],implementation_bits=cost,frontier=int(p in pareto),
                      direction_bits=r["direction_bits"],cycles=cycles,misses=misses,ipc=r["ipc"],mpki=r["mpki"])
            comp=base.copy()
            for key,name in peers.items():
                if name not in points:
                    continue
                b,c,m=points[name]
                comp[key+"_cycles"]=cycles-c
                comp[key+"_misses"]=misses-m
                comp[key+"_bits"]=cost-b
                comp[key+"_ipc_percent"]=100*(c/cycles-1)
                comp[key+"_break_even_clock"]=cycles/c
            pairs.append(comp)
            tests={}
            if r["family"]=="C":
                tests["entire_array"]=int(r["direction_bits"])
                tests["entire_direction_history"]=int(r["implementation_direction_history"])
            if r["parent"] in group and r["parent"]!=p:
                parent=group[r["parent"]]
                tests["additional_array"]=int(r["direction_bits"])-int(parent["direction_bits"])
                tests["additional_implementation"]=comp["off_bits"]
            for test,amount in tests.items():
                budgets.append(dict(**base,basis=test,charged=amount,fit3000=int(amount<=3000),fit4000=int(amount<=4000)))
    write_rows(root/"comparison.csv",pairs)
    write_rows(root/"budgets.csv",budgets)


def append_controls(root,matrix):
    """Only import a complete seed/variant after rechecking the audit and every row."""
    if not (root/"audit/workloads.csv").is_file():
        return
    with (root/"audit/workloads.csv").open() as stream:
        audited={(int(r["seed"]),r["profile"],r["work"]):r for r in csv.DictReader(stream)}
    wanted = set("""full full__dense__ring full__dense__ring__piped full__extra1 full__cap3__trust0__ring full__cap4__justweak__choice__ring
        dual dual_fast dual_live dual_tail dual__dense__ring dual_tail__dense__ring dual_tail__extratail
        dual_tail__stripe3__ring dual_tail__cap3__trust0__ring dual__cap3__trust0__ring dual_tail__duel__ring
        dual__plus5 dual__plus4 dual_last3 dual__ways24 dual__ways24__dense__ring dual__ways24__fast
        dual_four dual_four__dense__ring dual__ways14 dual_tail__first dual__ways3tail
        dual_tail__strict dual_tail__strict__gaps dual_tail__context dual_tail__context__gaps
        dual_tail__context__livefirstbound__gaps dual_tail__context__gaps__skewwide__rf
        small_long small_dual small small_long__m3 small_long__m4""".split())
    with (root/"audit/profiles.csv").open() as stream:
        for r in csv.DictReader(stream):
            if r["family"]=="C" and int(r["direction_bits"]) <= 4100:
                wanted.add(r["profile"])
    for (stage,seed,names),group in matrix.items():
        if stage!="whole" or len(names)!=13:
            continue
        for p in sorted(wanted-group.keys()):
            rows=[]
            for w in names:
                a=audited.get((seed,p,w))
                if not a:
                    break
                folder=ARCHIVE/a["label"]
                path=folder/f"{w}.{p}.json"
                assert sha256(path.read_bytes()).hexdigest()==a["result_sha256"]
                rows.append(read(path))
            if len(rows)==len(names):
                spec=read(folder/"designs.json")[p]
                group[p]=("archived/"+folder.name,spec,rows)


def rejected_windows(root):
    path=root/"rejected_windows.json"
    return read(path) if path.exists() else {}


def inventory(root):
    """Recover the commands from the actual plans. Pending invocations are kept separate."""
    plans={}
    rejected=rejected_windows(root)
    for path in root.glob("*/plan.json"):
        plan=read(path)
        label=path.parent.name
        work=[w for w in plan["windows"] if w not in rejected.get(label,())]
        traced=[w for w in plan["trace"] if w in work]
        command=[plan["stage"],label,*plan["profiles"],"--mode",plan["mode"],
                 "--seed",str(plan["seed"]),"--work",*work]
        if traced:
            command.extend(["--trace",*traced])
        plans[label]=(read(path.parent/"status.json")["start"],shlex.join(command))
    pending={}
    for path in sorted(root.glob("*.queue"),key=lambda p:p.stat().st_mtime):
        if path.name in ("reproduce.queue","pending.queue"):
            continue
        for line in path.read_text().splitlines():
            parts=shlex.split(line,comments=True)
            if parts and parts[1] not in plans:
                pending[parts[1]]=line
    atomic(root/"pending.queue","".join(s+"\n" for s in pending.values()))
    atomic(root/"reproduce.queue","".join(s+"\n" for _,s in sorted(plans.values())))
    return len(pending)


def progress(root,matrix):
    clock=read(root/"clock.json")
    rejected=rejected_windows(root)
    start=datetime.fromisoformat(clock["start"])
    files=[]
    for path in sorted(root.glob("*/plan.json")):
        plan=read(path)
        fp=digest(plan)
        for p in plan["profiles"]:
            for w in plan["windows"]:
                f=path.parent/f"{w}.{p}.json"
                files.append(dict(stage=plan["stage"],mode=plan["mode"],batch=path.parent.name,
                    seed=plan["seed"],profile=p,work=w,complete=int(f.exists()),plan=fp,
                    rejected_window=int(w in rejected.get(path.parent.name,())),
                    config=plan["designs"][p],sources=digest(plan["code"]),inputs=digest(plan["inputs"][w]),
                    result=sha256(f.read_bytes()).hexdigest() if f.exists() else ""))
    write_rows(root/"manifest.csv",files)
    history=[]
    for (stage,seed,names),group in matrix.items():
        if stage!="whole" or len(names)!=13:
            continue
        latest=[]
        for p,(label,spec,rows) in group.items():
            if label.startswith("archived/"):
                continue
            complete=max((root/label/f"{w}.{p}.json").stat().st_mtime for w in names)
            latest.append((complete,p,report.ledger(spec)["implementation_bits"],sum(r["cycles"] for r in rows),sum(r["misses"] for r in rows)))
        fastest=accurate=None
        for t,p,b,c,m in sorted(latest):
            fastest=min((c,p),fastest or (c,p))
            accurate=min((m,p),accurate or (m,p))
            history.append(dict(seed=seed,hours=(t-start.timestamp())/3600,profile=p,bits=b,
                                cycles=c,misses=m,best_cycles=fastest[0],best_speed=fastest[1],
                                best_misses=accurate[0],best_accuracy=accurate[1]))
    write_rows(root/"timeline.csv",history)
    with (root/"resources.csv").open() as stream:
        usage=list(csv.DictReader(stream))
    clock.update(now=datetime.now(timezone.utc).isoformat(),elapsed_s=datetime.now(timezone.utc).timestamp()-start.timestamp(),
                 unlaunched_batches=inventory(root),
                 cpu_s=sum(float(u["cpu"]) for u in usage),peak_worker_kib=max(int(u["peak_kib"]) for u in usage),
                 complete=sum(f["complete"] for f in files),planned=len(files),
                 complete_whole=sum(f["complete"] for f in files if f["stage"]=="whole"),
                 rejected_windows=sum(f["rejected_window"] for f in files),
                 failed=sum(int(u["failures"]) for u in usage))
    atomic(root/"summary.json",clock)
    print(clock)


def main(root,reference="full__dense__snoop"):
    matrix=report.collect(root,rejected_windows(root))
    append_controls(root,matrix)
    report.report(root,reference,matrix)
    comparisons(root,reference)
    iterations(root,matrix)
    progress(root,matrix)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("--reference",default="full__dense__snoop")
    args=parser.parse_args()
    main(args.root,args.reference)
