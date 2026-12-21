"""Join real conditional occurrences, never match executions by request number."""
import argparse
import csv
from collections import Counter, defaultdict
from pathlib import Path

from .sc_attribution import load
from .sc_report import relative,write_rows
from .sc_study import read
from .selection_inputs import Proposals,F
from .selection_rules import labels,strength


def compare(root,label,baseline,parents=None):
    pairs,decisions,sources,examples,strata = [],[],[],[],[]
    folder=root/"diagnosis"
    if not (folder/label).exists():
        return
    controls={}
    if parents is None:
        designs=read(root/baseline/"designs.json")
        names=[p for p,d in designs.items() if not d["config"]["frontend"]["tage"].get("corrector")]
    for path in sorted((folder/label).glob("*.gz")):
        w,p=path.stem.split(".",1)
        # Prefer the matching multi-way control if the study recorded one.
        if parents is None:
            parent=max((name for name in names if p.startswith(name+"__")
                        and (folder/baseline/f"{w}.{name}.gz").exists()),key=len,default=None)
        else:
            parent,baseline=parents.get((label,w,p),(None,None))
        if not parent:
            continue
        key=w,parent
        if key not in controls:
            original=load(folder/baseline/f"{w}.{parent}.gz")
            anchor=folder/"anchors"/f"{w}.{parent}.gz"
            if baseline=="opportunities" and anchor.exists():
                traced=load(anchor)
                assert relative([traced["job"]],[original["job"]])==(1,0,0)
                original=traced
                del traced
            controls[key]=(original["job"],[(r["index"],r["pc"],r["actual"],r["miss"],r["start"],r["history"],
                                              r["provider"],r.get("allocation","missing"))
                                           for r in original["observations"]])
            del original
        old,ref=controls[key]
        model=load(path)
        current=model["job"]
        ratio,cycles,extra=relative([current],[old])
        pc=defaultdict(Counter)
        cohorts=defaultdict(Counter)
        src=[Counter() for _ in range(4)]
        total=Counter()
        header=dict(batch=label,work=w,profile=p,parent=parent,seed=current["seed"])
        details={}
        direct=Counter()
        for r,(idx,addr,outcome,miss,start,h,provider,allocation) in zip(model["observations"],ref,strict=True):
            assert (idx,addr,outcome)==(r["index"],r["pc"],r["actual"])
            b=pc[addr]
            b["visits"]+=1
            b["baseline"]+=int(miss)
            b["candidate"]+=int(r["miss"])
            b["loss"]+=r["miss"] and not miss
            b["gain"]+=miss and not r["miss"]
            b["delta"]+=int(r["miss"])-int(miss)
            b["changed_key"]+=(start,h)!=(r["start"],r["history"])
            b["changed_supplier"]+=provider!=r["provider"]
            if allocation!="missing" and "allocation" in r:
                b["allocation_comparisons"]+=1
                b["changed_allocation_bank"]+=allocation!=r["allocation"]
            same=(start,h)==(r["start"],r["history"])
            if same:
                b["same_key_changed_supplier"]+=provider!=r["provider"]
                if allocation!="missing" and "allocation" in r:
                    b["same_key_changed_allocation_bank"]+=allocation!=r["allocation"]
                b["same_key_loss"]+=r["miss"] and not miss
                b["same_key_gain"]+=miss and not r["miss"]
            b["false_T"]+=r["miss"] and not outcome
            b["miss_T"]+=r["miss"] and outcome
            if r.get("sc_accept"):
                b["harm" if r["miss"] else "fix"]+=1
                direct["harm" if r["miss"] else "fix"]+=1
            if "features" not in r:
                continue
            ctx=Proposals(*r["features"])
            decision=r["selected"]
            slot,last=r["slot"],r["eligible"][-1]
            winner=r["winner"] if r["winner"] is not None else F
            active=decision[0] if decision else ctx.exits
            expected=active[decision[2]] if decision else winner
            raw=active[0]
            if "sc_raw_exit" in r:
                assert raw==(F if r["sc_raw_exit"] is None else r["sc_raw_exit"])
            values=labels((*active,winner),slot,outcome,last)
            selectable=tuple(s if decision and decision[1][i] is not None else None for i,s in enumerate(active))
            assert values[-1]==(not r["miss"])
            changed=raw!=winner
            event=("hold" if not changed else "inconclusive" if values[0] is None else
                   "rescue" if values[-1] else "harm" if values[0] else "different_wrong")
            z=Counter(requests=1,dispute=len(set(active)-{None})>1,changed=changed,partial=not outcome and slot!=last,
                      withheld=expected!=winner,slot_change=changed and F not in (raw,winner),
                      disagrees=expected!=raw,drop=r["training"]=="drop",miss=r["miss"],
                      tie=bool(decision and decision[4]),unoffered=outcome and slot not in active)
            z[event]+=1
            if decision:
                z["selectable_dispute"]+=len(set(selectable)-{None})>1
                z["selectable_unoffered"]+=outcome and slot not in selectable
                z["available_outcomes"]+=len(set(selectable)-{None})
            total.update(z)
            k=decision[2] if decision and changed else 0 if not changed else None
            for i,(q,c) in enumerate(zip(active,src)):
                c["requests"]+=1
                if q is None:
                    c["unavailable"]+=1
                    continue
                c["nominated"]+=1
                c["same_as_P"]+=q==raw
                c["sole_correct"]+=values[i] is True and values[:4].count(True)==1
                c["correct"]+=values[i] is True
                c["unknown"]+=values[i] is None
                c["opportunity"]+=values[i] is True and values[0] is False
                if selectable[i] is not None:
                    c["available"]+=1
                    c["available_win"]+=values[i] is True and values[0] is False
                    c["available_unique"]+=values[i] is True and sum(
                        v is True for v,s in zip(values,selectable) if s is not None)==1
                c["selected"]+=i==k
                c["generated"]+=q!=ctx.exits[i]
                c["proposed"]+=bool(decision and i==decision[2])
                c["abstain"]+=bool(decision and i==decision[2] and expected!=winner)
                if i==k:
                    c[event]+=1
            delay=r.get("service")
            age=(delay-r["lookup"]) if delay is not None else None
            origin="".join(s for s,e in zip("PABF",ctx.exits) if e==winner) or "new"
            for field,value in (("bank",ctx.banks[0]),("alternate_bank",ctx.banks[1]),("C",ctx.counters[0]),
                                ("origin",origin),("raw_covered",winner in ctx.exits),
                                ("q",strength(ctx.counters[0])),("U",ctx.useful[0]),("slot",slot),
                                ("prefix",ctx.prefix),("density",len(r["eligible"])),("order","earlier" if winner<raw else "later" if winner>raw else "same"),
                                ("delay","absent" if age is None else min(8,age//8)*8),
                                ("redirect","+".join(map(str,r["redirects"])) or "-")):
                cohorts[field,value].update(z)
            if changed and event not in details:
                details[event]=dict(**header,index=idx,pc=hex(addr),request=r["request"],lookup=r["lookup"],
                    service=delay,start=hex(r["start"]),history=hex(r["history"]),slots=str(r["eligible"]),
                    nominations=str(active),counters=str(ctx.counters),U=str(ctx.useful),banks=str(ctx.banks),
                    scores=str(decision[1]) if decision else r.get("sc_score"),keys=str(decision[5]) if decision else "",
                    winner=winner,slot=slot,actual=outcome,labels=str(values[:4]),outcome=event,old_miss=miss,
                    train=r["training"],events=str(r.get("events",[])))
        assert sum(b["delta"] for b in pc.values())==extra
        for k in ("harm","fix"):
            assert direct[k]==current["counts"].get("sc_"+k+"ed",0)
        direct_error=direct["harm"]-direct["fix"]
        if "sc_decisions" in current["counts"]:
            assert total["requests"]==current["counts"]["sc_decisions"]
        for addr,b in sorted(pc.items(),key=lambda item:-item[1]["delta"]):
            b["drift"]=b["delta"]-(b["harm"]-b["fix"])
            pairs.append(dict(**header,pc=hex(addr),**b))
        decisions.append(dict(**header,delta_cycles=cycles,delta_misses=extra,
            lane_delta=direct_error,drift=extra-direct_error,
            **{k:current["counts"].get("fe_redirects:"+k,0)-old["counts"].get("fe_redirects:"+k,0)
               for k in ("l1","final","backend")},**total))
        if any(r.get("selected") for r in model["observations"]):
            sources.extend(dict(**header,source=i,**b) for i,b in zip("PABF",src))
        examples.extend(details.values())
        strata.extend(dict(**header,feature=k,level=v,**c) for (k,v),c in cohorts.items())
    base=root/("feedback_tables" if parents is None else "matched")/label
    base.mkdir(parents=True,exist_ok=True)
    for k,v in dict(pcs=pairs,decisions=decisions,sources=sources,examples=examples,strata=strata).items():
        write_rows(base/f"{k}.csv",v)
    print(label,len(decisions),"paired calls",len(pairs),"PCs",len(examples),"examples")


def matched(root, labels):
    """Only pair traced whole calls with a present SC-off configuration on that seed."""
    with (root/"whole.csv").open() as f:
        rows={(int(r["seed"]),r["profile"]):r for r in csv.DictReader(f)}
    traces={}
    for plan in sorted(root.glob("*/plan.json")):
        d=read(plan)
        if d["stage"]=="whole" and d["mode"]=="cycle":
            for path in (root/"diagnosis"/plan.parent.name).glob("*.gz"):
                w,p=path.stem.split(".",1)
                traces[d["seed"],w,p]=plan.parent.name
    parents={}
    for (seed,w,p),label in traces.items():
        if label not in labels or (seed,p) not in rows:
            continue
        parent=rows[seed,p]["parent"]
        if parent and p!=parent and (seed,w,parent) in traces:
            parents[label,w,p]=(parent,traces[seed,w,parent])
    return parents


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("labels",nargs="+")
    parser.add_argument("--baseline",default="opportunities")
    parser.add_argument("--exact",action="store_true")
    args=parser.parse_args()
    parents=matched(args.root,args.labels) if args.exact else None
    for task in args.labels:
        compare(args.root,task,args.baseline,parents)
