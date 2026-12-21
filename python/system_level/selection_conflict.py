"""Diagnose where a useful shorter contributor could reject an early raw exit."""
from collections import Counter, defaultdict
from pathlib import Path
from random import Random
import argparse

from .predictors import TAGE
from .sc_attribution import load
from .sc_report import write_rows
from .sc_study import read
from .selection_inputs import Proposals
from .selection_rules import labels


def inspect(root, batches):
    groups=defaultdict(Counter)
    collisions=[]
    for name in batches:
        specs=read(root/name/"designs.json")
        for path in sorted((root/"diagnosis"/name).glob("*.gz")):
            w,p=path.stem.split(".",1)
            fe=specs[p]["config"]["frontend"]
            tage=TAGE(fe["tage"],4,Random(42),8,pc_mode=fe["tage_pc_mode"])
            observed=load(path)["observations"]
            suspect=set()
            for r in observed:
                if "features" not in r:
                    continue
                x=Proposals(*r["features"])
                primary,alt,bim,_=x.exits
                cp,ca=x.counters
                up,ua=x.useful
                if not (cp is not None and cp>=0 and ca==-4 and up==0 and ua>=2 and primary<alt):
                    continue
                slot=r["slot"]
                truth=labels(x.exits,slot,r["actual"],r["eligible"][-1])
                # The first distinct decision is to continue through P or take it.
                event=("before" if slot<primary else "take" if slot==primary and r["actual"] else "pass")
                alt_result=("unknown" if truth[1] is None else "right" if truth[1] else "wrong")
                g=groups[name,w,p,cp,*x.banks,primary,bim==primary,hex(r["start"])]
                g[event]+=1
                g[alt_result]+=1
                g["changed"]+=r["sc_accept"] if "sc_accept" in r else 0
                g["followed_p"]+=r["winner"]==primary
                if event=="pass" and x.banks[0]==5:
                    suspect.add(tage.location(5,r["start"],r["history"]))
            if not suspect:
                continue
            # Only report histories present at the same live H64 provider.
            seen=Counter()
            for r in observed:
                if r["provider"]!=5 or "features" not in r:
                    continue
                key=tage.location(5,r["start"],r["history"])
                if key in suspect:
                    seen[(*key,r["start"],r["history"],r["pc"],r["actual"],r["miss"])]+=1
            for (row,tag,start,h,pc,taken,miss),n in sorted(seen.items()):
                collisions.append(dict(batch=name,work=w,profile=p,row=row,tag=tag,start=hex(start),
                                       history=hex(h),pc=hex(pc),taken=taken,miss=miss,count=n))
    keys="batch work profile c bank shorter slot bim_agrees start".split()
    records=[]
    for k,g in sorted(groups.items()):
        records.append(dict(zip(keys,k),**{s:g[s] for s in
            "take pass before right wrong unknown changed followed_p".split()}))
    write_rows(root/"conflict.csv",records)
    write_rows(root/"h64.csv",collisions)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("batches",nargs="+")
    args=parser.parse_args()
    inspect(args.root,args.batches)
