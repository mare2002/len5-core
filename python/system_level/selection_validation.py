"""Freeze complete profiles before paired timing seeds and a disjoint input region."""
from . import selection_study
from .sc_report import write_rows
from .sc_study import ROOT, atomic, digest, read
from .selection_audit import normalized, check_machine
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import argparse
import csv
import shlex


def rows(root, table):
    with (root/(table+".csv")).open() as stream:
        return list(csv.DictReader(stream))


def freeze(root, profiles, traced):
    stamp=root/"finalists.json"
    if stamp.exists() or (root/"validation.queue").exists():
        raise FileExistsError("keep the original freeze and queue")
    assert {"full","dual","dual_tail"}<=set(profiles)
    assert len(set(profiles))==len(profiles) and set(traced)<=set(profiles)
    anchor=read(root/"anchors/plan.json")
    scores={r["profile"]:r for r in rows(root,"whole") if r["seed"]=="42"}
    previous={(int(r["seed"]),r["profile"]) for r in rows(root,"audit/profiles")}
    checks={}
    for p in profiles:
        r=scores[p]
        path=r["label"]
        folder=ROOT/path[9:] if path.startswith("archived/") else root/path
        d=read(folder/"designs.json")[p]
        assert int(r["n"])==475123
        cfg=normalized(d["config"])
        check_machine(cfg)
        assert digest(cfg)==digest(selection_study.study.design(p)[1]["config"])
        checks[p]=dict(seed42=path,config=digest(cfg),bits=int(r["implementation_bits"]),
                       cycles=int(r["cycles"]),misses=int(r["misses"]))
    cmds=[]
    if traced:
        cmds.append(["whole","source17",*traced,"--seed","17","--trace",*sorted(anchor["windows"])])
    for seed in (17,93):
        pending=[p for p in profiles if (seed,p) not in previous and not (seed==17 and p in traced)]
        for i in range(0,len(pending),5):
            cmds.append(["whole",f"validate{seed}_{i//5}",*pending[i:i+5],"--seed",str(seed)])
    cmds.append(["reserved_middle","holdout",*profiles])
    plan=dict(utc=datetime.now(timezone.utc).isoformat(),finalists=checks,trace17=traced,
              python={k:sha256(v).hexdigest() for k,v in selection_study.study.SOURCES.items()},
              inputs=digest(anchor["inputs"]),commands=cmds)
    atomic(stamp,plan)
    atomic(root/"validation.queue","".join(shlex.join(c)+"\n" for c in cmds))
    print(plan["utc"],len(profiles),"frozen profiles",len(cmds),"batches")


def verify(root):
    plan=read(root/"finalists.json")
    for c in plan["commands"]:
        folder=root/c[1]
        status=read(folder/"status.json")
        assert status["finished"] and not status["remaining"] and not status["failures"]
        metadata=read(folder/"plan.json")
        assert metadata["stage"]==c[0]
        assert metadata["profiles"]==c[2:c.index("--seed") if "--seed" in c else len(c)]
        assert metadata["seed"]==(int(c[c.index("--seed")+1]) if "--seed" in c else 42)
        assert metadata["code"]==plan["python"]
        if c[0]=="whole":
            assert digest(metadata["inputs"])==plan["inputs"]
        else:
            assert set(metadata["windows"])==set(selection_study.study.EXTRA)
            assert all(v==[120000,10000,20000] for v in metadata["windows"].values())
    names=plan["finalists"]
    joined=[r for r in rows(root,"whole") if r["profile"] in names]
    windows=rows(root,"windows")
    for s in (42,17,93):
        assert {r["profile"] for r in joined if int(r["seed"])==s}==set(names)
        for r in joined:
            if int(r["seed"])==s:
                assert int(r["implementation_bits"])==names[r["profile"]]["bits"]
    extra=[r for r in windows if r["label"]=="holdout" and r["work"]=="all"]
    assert {r["profile"] for r in extra}==set(names)
    assert all(int(r["n"])==100000 for r in extra)
    write_rows(root/"finalists.csv",joined+extra)
    write_rows(root/"final_calls.csv",[r for r in rows(root,"workloads") if r["profile"] in names]
               +[r for r in windows if r["label"]=="holdout" and r["work"]!="all"])
    print(len(joined),"paired whole suites,",len(extra),"five-region panels")
    variant="dual_tail__pick__onweak__min4__ring__piped__quickhigh"
    for a,b in (("numerics","leadwire"),("lookahead","packetbudget")):
        if (root/b/"plan.json").exists():
            works=read(root/b/"plan.json")["windows"]
            for w in works:
                before=read(root/a/f"{w}.{variant}.json")
                after=read(root/b/f"{w}.{variant}__pack40.json")
                for key in ("cycles","n","misses","counts","signature","stream","banks","warmup"):
                    assert before[key]==after[key],(a,b,w,key)
                assert before["total"]-after["total"]==18
            print(len(works),"equivalent packed-stage jobs",a,b)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("--freeze",nargs="+")
    parser.add_argument("--trace17",nargs="+",default=[])
    args=parser.parse_args()
    if not __debug__:
        parser.error("assertions required")
    if args.freeze:
        freeze(args.root,args.freeze,args.trace17)
    else:
        verify(args.root)
