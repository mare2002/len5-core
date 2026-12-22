"""Attribute losses on the first disputed physical direction without supplying unseen labels."""
from .minsc_report import PAIR
from .sc_attribution import load
from .sc_report import write_rows
from .selection_rules import F, strength
from collections import defaultdict,Counter
from pathlib import Path
import sys


def analyze(root):
    stats=defaultdict(Counter)
    seen=defaultdict(Counter)
    for parent in PAIR:
        files=sorted((root/"diagnosis"/"observed").glob(f"*.{parent}.gz"))
        assert len(files)==13
        for f in files:
            work=f.name.split(".")[0]
            for r in load(f)["observations"]:
                if not r["deciding"]:
                    continue
                x=r["features"]
                p,a,b,_=x[0]
                first=r["eligible"][0]
                raw=r["slot"]
                if r["miss"]:
                    seen[parent,work][raw]+=1
                if not r["hits"] or p==a or min(p,a)>raw:
                    continue
                k,s,c,u,alias=r["hits"][-1]
                if strength(c)>0 or u!=0:
                    continue
                d=min(p,a)
                adv=p>d
                win=int(adv==(raw==d and r["actual"]))
                hist=r["history"]
                hlen=(2,4,8,16,32,64)[k]
                sub=hist&((1<<hlen)-1)
                repeat=hist^(hist>>8)
                sign=c>=0
                features=dict(bank=k,sign=int(sign),hits=min(3,len(r["hits"])),prior=x[3][1],
                         alt=x[1][1],alias=int(alias),adv=int(adv),bim_q=x[4],bim_partner='A' if a==b else 'P' if p==b else 'other',
                         stable=int(sub in (0,(1<<hlen)-1)),hist8=hist&7,
                         repeated=int(repeat&255==0),provider_end=s,slot=d,
                         last=int(d==r["eligible"][-1]),first=int(d==first),
                         density=min(3,len(r["eligible"])),vote="exact" if s==d else "covered",
                         origin=int((r["start"]>>2&7)!=0),takenmask=str((p!=F,a!=F,b!=F)))
                for title,condition in (("new",True),("solo_nt",c<0 and len(r["hits"])==1),
                                        ("shallow",k<4),("deep",k>=4),("short_neg",k<4 and not sign),
                                        ("short_pos",k<4 and sign)):
                    if not condition:
                        continue
                    for kind,value in features.items():
                        for name in ("all",work):
                            z=stats[parent,name,title,kind,str(value)]
                            z.update(dict(wins=win,harms=1-win,net=2*win-1,count=1))
    write_rows(root/"opportunity"/"first_dispute.csv",[
        dict(parent=p,work=w,group=g,feature=k,value=v,**s) for (p,w,g,k,v),s in sorted(stats.items())])
    write_rows(root/"opportunity"/"slots.csv",[
        dict(parent=p,work=w,**{f"s{i}":s[i] for i in range(8)}) for (p,w),s in seen.items()])


if __name__=="__main__":
    analyze(Path(sys.argv[1]))
