"""Audit first measured divergence, repeated exposures and raw service in traced calls."""
from collections import Counter
from pathlib import Path
import argparse

from .selection_feedback import matched
from .sc_attribution import load
from .sc_report import relative, write_rows


def describe(a,b):
    return dict(index=a["index"],pc=hex(a["pc"]),slot=a["slot"],taken=a["actual"],
                plain_miss=b["miss"],miss=a["miss"],lookup=a["lookup"],service=a.get("service"),
                start=hex(a["start"]),history=hex(a["history"]),original=a.get("sc_raw_exit",a["winner"]),
                delivered=a["winner"],a=a["alt"],
                claims=str(a["hits"]),plain_claims=str(b["hits"]),original_allocation=b.get("allocation"),
                allocation=a.get("allocation"),score=a.get("sc_score"),changed=a.get("sc_accept"),
                events=" ".join(a.get("events",())))


def compare(x,y):
    _,dc,dm=relative([x["job"]],[y["job"]])
    first={}
    count=Counter()
    pending={}
    for a,b in zip(x["observations"],y["observations"],strict=True):
        assert (a["index"],a["pc"],a["actual"])==(b["index"],b["pc"],b["actual"])
        correct=a.get("sc_accept",False)
        actual=a["actual"]
        raw_wrong=bool(a.get("sc_raw",actual!=a["miss"]))!=actual
        count["drift"]+=int(raw_wrong)-int(b["miss"])
        count["direct"]+=int(a["miss"])-int(raw_wrong)
        count["matched_loss"]+=a["miss"] and not b["miss"]
        count["matched_gain"]+=not a["miss"] and b["miss"]
        if correct:
            assert raw_wrong!=a["miss"]
            key=(a["start"],a["pc"])
            status="harm" if a["miss"] else "fix"
            count[f'{status}_s{a["slot"]}']+=1
            count[status]+=1
            if pending.get(key,-1)>=a["lookup"]:
                count["repeated"]+=1
                for event in a.get("events",()):
                    count["repeat_"+event]+=1
            if "service" in a:
                pending[key]=max(pending.get(key,-1),a["service"])
            if status not in first:
                first[status]=describe(a,b)
        for k,cond in (("claims",a["hits"]!=b["hits"]),("changed key",a["start"]!=b["start"] or a["history"]!=b["history"]),
                       ("allocation",a.get("allocation")!=b.get("allocation")),
                       ("error",a["miss"]!=b["miss"]),("displaced",raw_wrong and not b["miss"])):
            if cond and k not in first:
                first[k]=describe(a,b)
    assert count["drift"]+count["direct"]==dm==count["matched_loss"]-count["matched_gain"]
    assert count["harm"]-count["fix"]==count["direct"]
    return dict(dc=dc,dm=dm,**count),first


def analyze(root,labels):
    pairs=matched(root,labels)
    summary=[]
    events=[]
    last=ref=None
    for (label,w,p),(parent,key) in sorted(pairs.items(),key=lambda item:(item[1],item[0][1])):
        if (key,parent,w)!=last:
            ref=load(root/"diagnosis"/key/f"{w}.{parent}.gz")
            last=key,parent,w
        model=load(root/"diagnosis"/label/f"{w}.{p}.gz")
        header=dict(label=label,work=w,parent=parent,profile=p,seed=model["job"]["seed"])
        s,f=compare(model,ref)
        summary.append(dict(header,**s))
        events.extend(dict(header,kind=k,**entry) for k,entry in f.items())
    out=root/"trajectories"
    out.mkdir(exist_ok=True)
    for label in labels:
        for name,data in (("counts",summary),("first",events)):
            found=[v for v in data if v["label"]==label]
            if found:
                write_rows(out/f"{label}_{name}.csv",found)
    print(len(summary),"traced pairs",len(events),"first differences")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("labels",nargs="+")
    args=parser.parse_args()
    analyze(args.root,args.labels)
