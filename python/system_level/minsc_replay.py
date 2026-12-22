"""Diagnostic service replay on the fixed measured parent stream, with no IPC estimate.

Use archived PC, incoming history, effective P/A, reached slots and observed service
cycles. BIM lane counters outside those fields are unknown. Consequently we only
admit tests whose *first dispute* does not require them. This is a cold start for
the added array only and cannot include feedback from a different fetch trajectory.
"""
from .minsc_study import study, validate
from .minsc_report import PAIR
from .sc_attribution import load
from .sc_report import write_rows
from .minsc import Minimal, Evidence
from .selection_rules import F
from collections import Counter
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
import argparse
import gzip
import json
import time


def expand(obs,services=None):
    events=[]
    for i,r in enumerate(obs):
        slot=r["slot"]
        p=F if r["winner"] is None else r["winner"]
        assert slot<=p
        assert (slot==p)==r["raw"]
        # No BIM bits are needed by the admitted updates.
        owner=tuple(r["hits"][-1][:4]) if r["hits"] else None
        e=Evidence(slot,p,F if r["alt"] is None else r["alt"],0,r["provider"],owner)
        if services is None and "service" in r:
            events.append((r["service"],1,i,(r["start"],r["history"],e,r["actual"],None)))
        if not r["deciding"]:
            continue
        items=[(r["start"]&~31)+4*s for s in r["eligible"]]
        x=r["features"]
        assert x[0][0]==p
        hits=tuple(tuple(h[:4]) for h in r["hits"])
        if services is None and not any(h[2] in (-1,0) for h in hits):
            continue
        if r["provider"] is not None:
            assert hits[-1][0]==r["provider"]
        # Fillers preserve only the first BIM-T direction. All selected slots
        # must have tagged confidence. Never infer the remaining BIM counters.
        m=dict(selection_hits=hits,sc_hits=(),winner=r["winner"],alternate_exit=r["alt"],provider=r["provider"])
        if r["provider"] is not None:
            b,s,c,u=hits[-1]
            m["saved"]={b:(SimpleNamespace(slot=s),c,u)}
        counters=r.get("bim_lanes") if services is not None else None
        if services is not None:
            assert counters is not None
        entries=[(pc,s==p,dict(m,slot=s,bim=(0,counters[j] if counters else 2 if s==x[0][2] else 1),prediction=s==p))
                 for j,(pc,s) in enumerate(zip(items,r["eligible"]))]
        events.append((r["lookup"],0,i,(r,items,entries)))
    if services is not None:
        for cy,pc,h,s,p,a,bim,bank,taken,idx,*extra in services:
            owner,busy=extra or (None,None)
            e=Evidence(s,F if p is None else p,F if a is None else a,bim,bank,owner)
            events.append((cy,1,idx,(pc,h,e,taken,busy)))
    return sorted(events)


def trial(events,spec,*,warm=False,verify=False,audit=None):
    sc=Minimal(spec)
    if sc.subbanks:
        raise ValueError("fixed replay omits competing speculative reread ports")
    if sc.backward or sc.qualifier or sc.late_permit or sc.target_filter:
        raise ValueError("observations omit target signs, early steering and the mixer clock")
    if sc.stable_bim and not warm:
        raise ValueError("only the warm observation includes lane strength")
    expect_owner=sc.selective or sc.learn_pivot or sc.approve or sc.policy in ("score","freeze")
    if not warm and (sc.approve or sc.policy in ("score","freeze")):
        raise ValueError("this cold trace omits the true service BIM counter")
    assert warm or sc.guard in ("weak","new","fresh","shallow","deep","solo","solot","solont","positive","negative",
                        "adv","veto","bound","last","single","two","flat","uniform","startbank","fall","relax",
                        "rescind","loose","lone","terminal","interior","run","rail","repeat","folded","shortflat",
                        "weakflat","relaxed","outer","h2","endrun","step","easy","rise","ripple")
    assert warm or sc.action in ("alt","stop","flip","second","echo")
    c=Counter()
    for cycle,train,_,data in events:
        if train:
            if sc.rows:
                pc,h,e,taken,busy=data
                if sc.quiet:
                    assert busy is not None,"use --second for a quiet service trace"
                    if busy:
                        c["sc_quiet_skip"]+=1
                        continue
                if expect_owner and e.bank is not None:
                    assert e.owner is not None,"use --second for original owner fields"
                if audit:
                    audit.before(sc,pc,h,e)
                sc.update(pc,h,e,taken,c)
                if audit:
                    audit.after(sc,pc,h,e,cycle)
            continue
        r,items,entries=data
        lookup={pc:(direction,dict(tage=m.copy())) for pc,direction,m in entries}
        sc.choose(r["start"],r["history"],items,lookup,True,c)
        if verify:
            vote=lookup[r["pc"]][1]["tage"]["sc_vote"]
            assert (vote.score,vote.proposed)==(r["sc_score"],r["sc_proposed"]), (r["index"],vote,r)
            c["checked"]+=1
        m=lookup[items[0]][1]["tage"]
        new=F if m["sc_exit"] is None else m["sc_exit"]
        p=r["features"][0][0]
        if p==new:
            continue
        pivot=min(p,new)
        if pivot>r["slot"]:
            c["unseen"]+=1
            continue
        disputed=lookup[(r["start"]&~31)+4*pivot][1]["tage"]["sc_vote"]
        assert warm or disputed.tagged
        win=(r["actual"] and pivot==r["slot"])==(new==pivot)
        if audit:
            audit.dispute(sc,lookup[(r["start"]&~31)+4*pivot][1]["tage"],r,win,cycle)
        c["right" if win else "harm"]+=1
        c["new_slot"]+=new not in r["features"][0]
        c["hidden"]+=not r["actual"] and r["slot"]!=r["eligible"][-1] and new>r["slot"]
        if r["actual"] or r["slot"]==r["eligible"][-1]:
            c["verified"]+=(new==(r["slot"] if r["actual"] else F))
    return {k:c[k] for k in ("right","harm","hidden","new_slot","unseen","verified","checked","sc_updates",
                                "sc_writes","sc_silent","sc_collisions","sc_installs","sc_evictions","sc_quiet_skip",
                                "sc_permission_services","sc_permission_writes")}


def explore(root,label,names,works,warm=False,second=False):
    folder=root/"screening"/label
    warm=warm or second
    source="shadow_owner" if second else "shadow" if warm else "observed"
    reference="mcenter" if second else "mex"
    plan=study.read(root/source/"plan.json")
    specs={n:study.design(PAIR[0]+"__"+n)[1]["config"]["frontend"]["tage"]["corrector"] for n in names}
    fp=study.digest(dict(parent=study.digest(plan),specs=specs,work=works,
          code={k:sha256(study.SOURCES[k]).hexdigest() for k in ("minsc.py","minsc_codes.py","statistical.py","selection_rules.py")},
          driver=sha256(Path(__file__).read_bytes()).hexdigest()))
    meta=folder/"settings.json"
    if meta.exists():
        assert study.read(meta)["hash"]==fp
    study.atomic(meta,dict(hash=fp,specs=specs,work=list(works)))
    rows=[]
    for base in PAIR:
        totals={n:Counter() for n in names}
        for work in works:
            events=None
            for n,spec in specs.items():
                path=folder/(work+"."+base+"__"+n+".json")
                if path.is_file():
                    line=study.read(path)
                    assert line["fingerprint"]==fp
                else:
                    if events is None:
                        name=base+"__"+reference+"__mshadow" if warm else base
                        blob=load(root/"diagnosis"/source/f"{work}.{name}.gz")
                        assert blob["job"]["fingerprint"]==study.digest((study.digest(plan),work,name))
                        services=None
                        if warm:
                            with gzip.open(root/"services"/source/f"{work}.{name}.gz","rt") as f:
                                services=json.load(f)["observations"]
                        events=expand(blob["observations"],services)
                    start=time.process_time()
                    c=trial(events,spec,warm=warm,verify=warm and n==reference)
                    line=dict(work=work,parent=base,design=n,**c,net=c["right"]-c["harm"],
                              cpu=time.process_time()-start,fingerprint=fp)
                    study.atomic(path,line)
                totals[n].update({k:v for k,v in line.items() if type(v) in (int,float)})
                rows.append(line)
            print(base,work,len(names),flush=True)
        for n in names:
            rows.append(dict(parent=base,work="all",design=n,**totals[n]))
        write_rows(folder/"replay.csv",rows)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("label")
    parser.add_argument("profiles",nargs="+")
    parser.add_argument("--warm",action="store_true",help="include measured parent warm-up services")
    parser.add_argument("--second",action="store_true",help="use the live-score shadow with owner fields and stalls")
    parser.add_argument("--work",nargs="+")
    args=parser.parse_args()
    works=args.work or sorted(study.read(args.root/"observed/plan.json")["windows"])
    explore(args.root,args.label,args.profiles,works,args.warm,args.second)
