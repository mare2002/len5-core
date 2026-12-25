"""Fixed-trajectory diagnostics, including warm-up. No performance inference.

On each authorized operand use the actual older *live* writes. A different
result is scored locally but never injected back into the reference stream.
Up to the first different physical write this is an ordered differential test.
"""
import argparse
from collections import Counter
import gzip
import json
from pathlib import Path

from .metasc import Recent, Snapshot
from .metasc_observe import increment
from .sc_report import write_rows


def step(values,bias,taken):
    score = 2*sum(values)+6+bias
    eligible = (score>0)!=taken or abs(score)<16
    masks = tuple(increment(w,taken) if eligible and increment(w,taken)!=w else None for w in values)
    return score,eligible,masks


def replay(path):
    work,profile,_ = path.name.split(".")
    configs = [(mode,d,0,False) for mode in ("global","age") for d in (0,1,2,4,8,16)]
    configs += [(mode,2,0,False) for mode in ("bank","merge")]
    configs += [("age",2,8,False),("global",2,0,True),("age",4,0,True)]
    fifos = {k:Recent(*k[:2],2,k[2]) for k in configs}
    by_phase = {(k,p):Counter() for k in configs for p in (0,1)}
    first = {}
    seq = 0
    with gzip.open(path,"rt") as f:
        for line in f:
            cycle,issued,start,end,s,rows,before,actual,bias,taken,phase = json.loads(line)
            assert seq==end and start<=end
            want,learn,writes = step(actual,bias,taken)
            if any(x is not None for x in writes):
                seq+=1
            for k,recent in fifos.items():
                st = by_phase[k,phase]
                st["services"] += 1
                snap = Snapshot(before,None,s,age=end-start)
                values,ok = recent.resolve(rows,snap,st)
                if ok and k[0]=="age":
                    assert list(values)==actual
                score,gate,candidate = step(values,bias,taken)
                if not ok:
                    candidate = (None,)*6
                st["skips"] += not ok
                st["errors"] += int(ok and list(values)!=actual)
                st["different_gate"] += int(ok and learn!=gate)
                lost = sum((a if y is None else y)!=(a if x is None else x)
                           for x,y,a in zip(writes,candidate,actual))
                st["different_fields"] += lost
                st["different_masks"] += writes!=candidate
                if writes!=candidate and (k,phase) not in first:
                    first[k,phase] = dict(first_service=cycle,issue=issued,packets=end-start,
                        physical_slot=s,addresses=rows,launch=before,current=actual,used=values,
                        score_reference=want,score_delayed=score,valid=ok,
                        masks=writes,proposal=candidate)
                data = writes
                if k[3] and seq!=end:
                    data = tuple(v if w is None else w for v,w in zip(actual,writes))
                recent.publish(rows,s,data,st)
    for (k,phase),st in by_phase.items():
        yield dict(profile=profile,work=work,phase="timed" if phase else "warm",
                   mode=k[0],depth=k[1],trail=k[2],carry=k[3],**st,**first.get((k,phase),{}))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("root",type=Path)
    ap.add_argument("labels",nargs="+")
    args = ap.parse_args()
    rows = []
    for label in args.labels:
        for path in sorted((args.root/label/"events").glob("*.gz")):
            rows.extend(dict(label=label,**r) for r in replay(path))
    assert rows
    write_rows(args.root/"replay.csv",rows)


if __name__=="__main__":
    main()
