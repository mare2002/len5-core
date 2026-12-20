"""Diagnostic upper bounds from reached decisions. No oracle supplies the simulator."""
from collections import Counter, defaultdict
from pathlib import Path
import argparse
import gzip
import json

from .sc_study import ROOT
from .sc_report import write_rows


def groups(observations):
    """Potential savings if an oracle selected repeated history groups on this path.

    Within each key count whether the primary erred on that reached branch.
    Also ask if a second component could have generalized after half the call.
    Never train using these partitions in the real predictor.
    """
    seen = Counter()
    local = defaultdict(int)
    rows = []
    middle = len(observations)//2
    for i,r in enumerate(observations):
        pc,h = r["pc"],r["history"]
        # A compressed proposal is only graded on a reached physical slot.
        provider = r["provider"]
        rows.append((pc,h,local[pc],r["miss"],i>=middle,r["raw"],r["start"],provider))
        local[pc]=((local[pc]<<1) | int(r["actual"]))&65535
        seen[pc]+=r["miss"]
    return rows,seen


def profile(rows, feature, width, offset, condition):
    stats = defaultdict(lambda: [0,0,0,0])
    for pc,h,l,miss,second,raw,start,p in rows:
        if feature=="local":
            value=l
        elif feature=="mixed":
            value=((h&255)<<8) ^ (l&255)
        else:
            value=h
        key=(pc,value>>offset & ((1<<width)-1))
        if condition=="start":
            key+=start,
        if condition=="bank":
            key+=p,
        key+=raw,
        stats[key][int(second)*2+int(miss)]+=1
    miss = sum(a[1]+a[3] for a in stats.values())
    possible=sum(max(0,y+w-x-z) for x,y,z,w in stats.values())
    reliable=sum(max(0,y+w-x-z) for x,y,z,w in stats.values() if x+y+z+w>=4)
    # No feedback assumed during the second half. A blind offline partition is diagnostic only.
    good=sum(w for x,y,z,w in stats.values() if y>=x+2)
    harm=sum(z for x,y,z,w in stats.values() if y>=x+2)
    return dict(feature=feature,width=width,offset=offset,condition=condition,keys=len(stats),
                misses=miss,oracle=possible,repeated_oracle=reliable,
                second_fixed=good,second_harmed=harm,second_net=good-harm)


def go(root):
    output=[]
    for work in ("cubic","sglib-combined"):
        for name in ("full","dual_tail"):
            with gzip.open(root/"diagnosis"/"anchors"/f"{work}.{name}.gz") as stream:
                rows,errors=groups(json.load(stream)["observations"])
            for pc in [None]+[p for p,_ in errors.most_common(4)]:
                data=[r for r in rows if pc is None or r[0]==pc]
                for feature,width,offset in (
                        [("global",w,0) for w in (0,4,8,12,16,20,24,32,48,64)]+
                        [("global",8,off) for off in (8,16,24,32,40,48,56)]+
                        [("local",w,0) for w in (4,8,16)]+[("mixed",16,0)]):
                    for cond in (("none","bank","start") if offset==0 and width in (0,8,16) else ("none",)):
                        output.append(dict(work=work,profile=name,pc=hex(pc) if pc else "all",count=len(data),
                                           **profile(data,feature,width,offset,cond)))
    write_rows(root/"feature_bounds.csv",output)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=ROOT)
    go(parser.parse_args().root)

