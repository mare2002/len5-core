"""Attribute relevant weights to their last physical modifier in fixed-stream trials.

Shadow identities and full labels stay on this side of Minimal's interface.
This is a description of overlap. Only reruns can measure causal improvements.
"""
import argparse
from collections import Counter
import gzip
import json
from pathlib import Path

from .minsc_replay import PAIR, study, Evidence, load, expand, trial, write_rows


class LastWrite:
    def __init__(self):
        self.writers={}
        self.stats=Counter()

    def before(self,sc,pc,h,e):
        self.keys=tuple(sc.address(pc,h))
        self.old=[bank[k] for bank,k in zip(sc.tables,self.keys)]

    def after(self,sc,pc,h,e,cycle):
        for b,(bank,k,old) in enumerate(zip(sc.tables,self.keys,self.old)):
            for col,(a,z) in enumerate(zip(old,bank[k])):
                if a!=z:
                    self.writers[b,k,col]=(pc,h,e.slot,cycle)

    def dispute(self,sc,m,r,win,cycle):
        e=Evidence.read(m)
        pc,h=r["start"],r["history"]
        same=interference=seen=0
        outcome="fix" if win else "harm"
        for b,(key,value) in enumerate(zip(sc.address(pc,h),m["sc_vote"].weights)):
            if value is None:
                continue
            seen+=1
            sign="opposed" if (value>=0)!=e.primary else "supports"
            col=(next(i for i,z in enumerate(sc.tables[b][key]) if z and z[:2]==sc.identity(pc,e))
                 if sc.sparse else sc.column(e,b,pc,h))
            last=self.writers.get((b,key,col))
            why="cold"
            if last is not None:
                start,hist,slot,t=last
                assert t<cycle
                if slot!=e.slot:
                    why="other slot"
                elif pc>>5!=start>>5:
                    why="other bundle"
                elif pc!=start:
                    why="other start"
                elif (hist^h)&((1<<sc.history[b])-1):
                    why="same PC, folded collision"
                elif hist!=h:
                    why="same suffix"
                else:
                    why="same history"
                same+=why in ("same suffix","same history")
                interference+=why in ("other bundle","other slot")
            self.stats[b,why,sign,outcome]+=1
        sample="all same" if same==seen else "all spatial" if interference==seen else "mixed"
        self.stats["decision",sample,"combined",outcome]+=1


def run(root,names,works):
    rows=[]
    for parent in PAIR:
        for work in works:
            path=work+"."+parent+"__mex__mshadow.gz"
            blob=load(root/"diagnosis"/"shadow"/path)
            with gzip.open(root/"services"/"shadow"/path,"rt") as f:
                events=expand(blob["observations"],json.load(f)["observations"])
            for name in names:
                spec=study.design(parent+"__"+name)[1]["config"]["frontend"]["tage"]["corrector"]
                assert spec["minimal"] in ("sparse","lane")
                audit=LastWrite()
                result=trial(events,spec,warm=True,audit=audit,verify=name=="mex")
                for what,out in (("fix","right"),("harm","harm")):
                    assert sum(n for (b,_,_,k),n in audit.stats.items() if b=="decision" and k==what)==result[out]
                for (bank,cause,sign,outcome),n in audit.stats.items():
                    rows.append(dict(parent=parent,design=name,work=work,bank=bank,origin=cause,
                                     vote=sign,outcome=outcome,n=n))
            write_rows(root/"interference.csv",rows)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    args=parser.parse_args()
    h="mcenter__mpdirection__mdeep__"
    run(args.root,["mex","mex__mrows16","mex__mrows16__mtag3",h+"mrows64",h+"mrows256",
         h+"mrows256__mlanes4",h+"mrows256__mlanes4__mcstagger"],
        ["cubic","sglib-combined","matmult-int","st","ud","aha-mont64","nsichneu"])
