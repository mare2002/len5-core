"""Replay chooser learning on a fixed order of real issue/BTQ events. Never estimate IPC."""
from . import native_study as native
from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from pathlib import Path
from .sc_attribution import load
from .sc_report import write_rows
from .sc_study import digest,read
from . import selection_profiles
from .sc_profiles import design
from .selection import ExitSelector,generated,F
from .selection_inputs import Proposals
from .selection_opportunity import complete_offline

def events(raw):
    rows,actions=[],[]
    for r in raw:
        if "features" not in r:
            continue
        i=len(rows)
        x=Proposals(*(tuple(a) if isinstance(a,list) else a for a in r["features"]))
        rows.append((r,x))
        actions.append((r["lookup"],0,i))
        if r.get("service") is not None:
            assert r["lookup"]<=r["service"]
            actions.append((r["service"],1,i))
    return rows,sorted(actions)


def replay(spec,stream,check=False):
    sc=ExitSelector(spec)
    assert not sc.join and sc.rule.get("alternate","effective")=="effective"
    assert sc.rule.get("confidence","owner")=="owner" and "qualify" not in sc.rule
    if sc.rule.get("filter") in ("cover","coverall"):
        raise ValueError("the fixed replay does not preserve a raw alternate bound")
    counts=Counter()
    rows,actions=stream
    pending={}
    changes=[]
    for cycle,update,i in actions:
        r,x=rows[i]
        if update:
            # Original service cutoff and drops. Updates use observed evidence only.
            sc.apply(pending.pop(i),r["slot"],r["actual"],r["eligible"][-1],counts,cycle)
            continue
        ctx=generated(x,sc.rule)
        b=sc.evaluate_request(r["start"],r["history"],ctx,{},counts,original=x.exits)
        pending[i]=b
        d=b.decision
        final=ctx.exits[d.choice] if b.enabled and b.trusted else ctx.exits[0]
        if check:
            actual=r["selected"]
            pred=[list(ctx.exits),list(d.scores),d.choice,d.gap,d.tie,list(b.keys)]
            assert actual==pred,(r["index"],cycle,actual,pred)
            assert final==(F if r["winner"] is None else r["winner"])
        if final!=ctx.exits[0]:
            changes.append((i,final))
    return changes,counts


def study(root,keys,work,output="replay_fixed.csv"):
    checks,results=[],[]
    cold=read(root/"cold/plan.json")
    for w in cold["trace"]:
        for p,s in read(root/"cold/designs.json").items():
            spec=s["config"]["frontend"]["tage"].get("corrector") or {}
            if "selector" not in spec:
                continue
            data=load(root/"diagnosis"/"cold"/f"{w}.{p}.gz")
            stream=events(data["observations"])
            changes,c=replay(spec,stream,True)
            checks.append(dict(work=w,profile=p,reads=len(stream[0]),services=c["sc_service_decisions"],
                               updates=c["sc_updates"],changes=len(changes)))
    write_rows(root/"replay_verified.csv",checks)
    print("verified",sum(r["reads"] for r in checks),"issued decisions",flush=True)
    plan=read(root/"opportunities/plan.json")
    specs={k:design("dual_tail__"+k)[1]["config"]["frontend"]["tage"]["corrector"] for k in keys}
    for w in work:
        cache=native.BUILD/"trace_artifacts"/("benchmarks-"+native.STUDY)/w/"spike-trace.log"
        assert sha256(cache.read_bytes()).hexdigest()==plan["inputs"][w][cache.name]
        program=native.load_program(dict(native.manifest(w)["workload"],trace=str(cache)),plan["seed"])
        for parent in plan["profiles"]:
            data=load(root/"diagnosis"/"opportunities"/f"{w}.{parent}.gz")
            assert data["job"]["fingerprint"]==digest((digest(plan),w,parent))
            stream=events(data["observations"])
            # Only the reporting pass sees reconstructed outcomes. Neither
            # the weights nor the issue/service order use these labels.
            truth=[complete_offline(r,program) for r,x in stream[0]]
            for k,spec in specs.items():
                chosen,c=replay(spec,stream)
                score=Counter()
                for i,slot in chosen:
                    old=stream[0][i][1].exits[0]
                    name=("unknown" if truth[i] is None else "gain" if slot==truth[i]
                          else "harm" if old==truth[i] else "different_wrong")
                    score[name]+=1
                assert sum(score.values())==len(chosen)
                results.append(dict(work=w,parent=parent,choice=k,changed=len(chosen),
                    delta=score["harm"]-score["gain"],writes=c["sc_writes"],
                    **{j:score[j] for j in ("gain","harm","different_wrong","unknown")}))
            write_rows(root/output,results)
            print(w,parent,len(specs),flush=True)


if __name__=="__main__":
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("keys",nargs="*")
    parser.add_argument("--work",nargs="+")
    parser.add_argument("--output",default="replay_fixed.csv")
    args=parser.parse_args()
    study(args.root,args.keys,args.work or [],args.output)
