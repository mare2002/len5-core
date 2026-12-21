"""Postprocess immutable parent and chooser records. No prediction, training or IPC estimates."""
import argparse
from collections import Counter, defaultdict
import csv
from hashlib import sha256
from pathlib import Path

from . import native_study as native
from .sc_attribution import load
from .sc_report import relative, write_rows
from .sc_study import digest, read
from .selection_inputs import F, Proposals
from .selection_opportunity import PARENTS, complete_offline, evidence, order
from .selection_rules import labels, strength


def bucket(c):
    return "missing" if c is None else "NT" if c < 0 else "T"


def group(x):
    """Feature names use the original signed representative, not the final supplier."""
    p,a,b,_ = x.exits
    c,d = x.counters
    u,v = x.useful
    agree = ("A_missing" if a is None else "PAB" if p==a==b else "PA" if p==a else
             "PB" if p==b else "AB" if a==b else "distinct")
    prefix = "none" if x.prefix < 0 else "complete" if x.prefix==7 else "finite"
    return dict(all="all",P_sign=bucket(c),A_sign=bucket(d),P_q=strength(c),A_q=strength(d),
                P_U=u,A_U=v,P_C=c,A_C=d,agree=agree,prefix=prefix,bim=x.bim,order=order(p,a),
                P_q_U=f"{strength(c)}/{u}",A_q_U=f"{strength(d)}/{v}",
                signed_pair=f"{c}/{d}",q_pair=f"{strength(c)}/{strength(d)}",
                pair_U=f"{u}/{v}",prefix_bim=f"{prefix}/{x.bim}",density=x.mask.bit_count(),
                bank=x.banks[0])


def claim(profile,x,r,i,actual):
    """Raw P/A credit on original and reconstructed evidence, distinct from merged credit."""
    bank,counter,u = x.banks[i],x.counters[i],x.useful[i]
    if bank is None:
        assert counter is None and u is None
        return None,None
    if profile == "full":
        s = x.exits[1] if i and x.exits[1] in r["eligible"] else x.decisive
        assert any(j==bank and h==s and c-4==counter and k==u for j,h,c,k,_ in r["hits"])
        visible = (counter>=0)==(r["actual"] and s==r["slot"]) if s<=r["slot"] else None
        offline = (counter>=0)==(actual==s) if s<=actual else None
        # A per-lane prediction masked by an earlier actual T is never observed.
        return visible,offline
    s, = (h for j,h,c,k,_ in r["hits"] if j==bank and c==counter and k==u)
    if counter>=0:
        return labels((s,),r["slot"],r["actual"],r["eligible"][-1])[0], s==actual
    if r["actual"]:
        online = r["slot"]>s
    else:
        online = True if r["slot"]>=s or r["slot"]==r["eligible"][-1] else None
    return online,actual>s


def calibrate(profile,obs,program,table):
    for r in obs:
        if not r["deciding"]:
            continue
        x = Proposals(*r["features"])
        y,actual = evidence(r,x,program)
        assert actual is not None
        p,a,b,f = x.exits
        scopes = ["all"]
        if len(set(x.exits)-{None})>1:
            scopes.append("distinct")
        if a is not None and p!=a:
            scopes.append("P!=A")
        if p!=b:
            scopes.append("P!=B")
        facts = []
        for i,s in enumerate(x.exits):
            raw,raw_off = claim(profile,x,r,i,actual) if i<2 else (None,None)
            assert raw is None or raw==raw_off
            facts.append((s is not None,y[i],s==actual,raw,raw_off))
        facts = tuple(facts)
        for name,level in group(x).items():
            for scope in scopes:
                table[profile,scope,name,"missing" if level is None else str(level)][facts]+=1


def rate(a,b):
    return "" if not b else round(a/b,7)


def calibration_rows(table):
    data = []
    for (profile,scope,feature,level),acc in sorted(table.items()):
        for i,source in enumerate("PABF"):
            t = Counter()
            for facts,n in acc.items():
                valid,known,offline,raw,raw_off = facts[i]
                if not valid:
                    continue
                t["n"] += n
                t["graded"] += n*(known is not None)
                t["known_right"] += n*(known is True)
                t["offline_right"] += n*offline
                t["raw_graded"] += n*(raw is not None)
                t["raw_known_right"] += n*(raw is True)
                t["raw_offline_graded"] += n*(raw_off is not None)
                t["raw_offline_right"] += n*(raw_off is True)
                t["raw_right_wrong_successor"] += n*(raw_off is True and not offline)
                t["known_win"] += n*(known is True and not facts[0][2])
                t["known_loss"] += n*(known is False and facts[0][2])
                t["offline_win"] += n*(offline and not facts[0][2])
                t["offline_loss"] += n*(not offline and facts[0][2])
            if t["n"]:
                data.append(dict(profile=profile,scope=scope,feature=feature,level=level,source=source,
                    contexts=sum(acc.values()),**t,known_accuracy=rate(t["known_right"],t["graded"]),
                    accuracy=rate(t["offline_right"],t["n"]),
                    raw_known_accuracy=rate(t["raw_known_right"],t["raw_graded"]),
                    raw_accuracy=rate(t["raw_offline_right"],t["raw_offline_graded"]),
                    offline_net_rate=rate(t["offline_win"]-t["offline_loss"],t["n"])))
    return data


def outcome(raw,chosen):
    if raw is None:
        return "inconclusive"
    if chosen:
        assert raw is False
        return "rescue"
    return "harm" if raw else "different_wrong"


def compare(ref,candidate,program,check,pcs,examples,cohorts,filters):
    job = candidate["job"]
    work,profile = job["name"],job["profile"]
    _,cycles,misses = relative([job],[ref["job"]])
    assert [cycles,misses] == [int(check[k]) for k in ("delta_cycles","delta_misses")]
    totals = Counter()
    reached = {}
    for r,old in zip(candidate["observations"],ref["observations"],strict=True):
        assert all(r[k] == old[k] for k in ("index","pc","actual"))
        addr = hex(r["pc"])
        pc = pcs[profile,work,addr]
        pc["visits"]+=1
        pc["loss"]+=r["miss"] and not old["miss"]
        pc["gain"]+=old["miss"] and not r["miss"]
        if "selected" not in r:
            assert not r["miss"]
            reached[r["slot"]] = (r,old)
            continue
        reached[r["slot"]] = (r,old)
        assert len({z["request"] for z,_ in reached.values()})==1
        x = Proposals(*r["features"])
        exits,scores,choice,gap,tie,keys = r["selected"]
        assert exits==x.exits
        p,a,b,f = exits
        winner = F if r["winner"] is None else r["winner"]
        assert exits[choice]==winner
        actual = complete_offline(r,program)
        assert actual is not None and (actual!=winner)==r["miss"]
        y = labels(exits,r["slot"],r["actual"],r["eligible"][-1])
        assert y[choice]==(not r["miss"])
        totals["requests"]+=1
        totals["local_raw_errors"]+=p!=actual
        if p==winner:
            reached.clear()
            continue
        after = outcome(p==actual,actual==winner)
        event = outcome(y[0],y[choice])
        source = "PABF"[choice]
        pivot = min(p,winner)
        early = winner<p
        facts = dict(changed=1,**{event:1,"offline_"+after:1},tie=tie,earlier=early,
                     cut_loser=event=="inconclusive", update="sc_updates" in r.get("events",[]))
        if pivot in reached:
            lane,parent_lane = reached[pivot]
            assert lane["sc_accept"]
            gain = parent_lane["miss"] and not lane["miss"]
            loss = lane["miss"] and not parent_lane["miss"]
            same = all(lane[k]==parent_lane[k] for k in ("start","history"))
            facts.update(pivot_fix=not lane["miss"],pivot_harm=lane["miss"],
                         pivot_paired_gain=gain,pivot_paired_loss=loss,same_key=same)
            addr=hex(lane["pc"])
            pcs[profile,work,addr].update(facts)
            # Keep a bounded example set. Same PC, same offered exits and same override.
            key=profile,work,addr,hex(lane["start"]),tuple(exits),source
            if event in ("rescue","harm") and (gain or loss) and same:
                examples[key].setdefault(event,dict(profile=profile,work=work,pivot_pc=addr,
                    start=hex(lane["start"]),index=lane["index"],decision_index=r["index"],
                    history=hex(lane["history"]),slots=str(r["eligible"]),exits=str(exits),
                    C=str(x.counters),U=str(x.useful),banks=str(x.banks),BIM=x.bim,
                    prefix=x.prefix,keys=str(keys),scores=str(scores),source=source,gap=gap,
                    old_miss=parent_lane["miss"],last=r["slot"],taken=r["actual"],
                    labels=str(y),actual=actual,event=event,service=r.get("service"),
                    events=str(r.get("events",[]))))
        else:
            assert r["actual"] and r["slot"]<pivot and after=="different_wrong"
            facts["unreached"]=1
        reached.clear()
        totals.update(facts)
        q = strength(x.counters[0])
        protected = x.prefix>=0 and winner<=x.prefix
        state = "BIM" if q is None else "saturated" if q==3 else "other"
        factors = dict(group(x),source=source,gap=gap,protected=protected,
            direction="earlier" if early else "later",cross=f"{state}/{source}",
            risk=f"{state}/{'earlier' if early else 'later'}",
            response=f"{state}/{'earlier' if early else 'later'}/{source}")
        for name,value in factors.items():
            cohorts[check["batch"],profile,name,str(value)].update(facts)
        # Rejected interventions keep raw P. This is a post-hoc sensitivity,
        # with no assumed effects on request boundaries, timing or learning.
        weak = q is not None and q<=1
        gates = dict(unfiltered=True,protect_max=q!=3,require_lead=gap>=3,
                     protect_U=not (p!=a and x.useful[0]==3),weak=weak,
                     weak_lead=weak and gap>=3,weak_new=q==0 and x.useful[0]==0,
                     weak_new_lead=q==0 and x.useful[0]==0 and gap>=3,
                     weak_earlier=weak and early,weak_earlier_lead=weak and early and gap>=3)
        for gate,accept in gates.items():
            record = filters[check["batch"],profile,work,gate]
            record["opportunities"] += 1
            if accept:
                record.update(facts)
    assert not reached
    for k in ("requests","rescue","harm","different_wrong","inconclusive","changed"):
        assert totals[k]==int(check.get(k) or 0), (profile,work,k,totals[k],check.get(k))
    assert totals["pivot_fix"]+totals["pivot_harm"]+totals["unreached"]==totals["changed"]
    assert totals["offline_harm"]-totals["offline_rescue"]+totals["local_raw_errors"]==job["misses"]
    return dict(profile=profile,work=work,cycles_delta=cycles,misses_delta=misses,
                parent_errors=ref["job"]["misses"],final_errors=job["misses"],**totals)


def analyze(root):
    plan = read(root/"opportunities"/"plan.json")
    parent_rates,cohorts,pcs = defaultdict(Counter),defaultdict(Counter),defaultdict(Counter)
    filters = defaultdict(Counter)
    pairs,examples = [],defaultdict(dict)
    checks = {}
    for batch in ("first","matloop"):
        directory = root/"feedback_tables"/batch
        with (directory/"decisions.csv").open() as f:
            for row in csv.DictReader(f):
                if "__pick" in row["profile"] or row["profile"].endswith("__pcpa"):
                    checks[batch,row["profile"],row["work"]]=row
    for work,(_,warm,n) in plan["windows"].items():
        trace = native.BUILD/"trace_artifacts"/("benchmarks-"+native.STUDY)/work/"spike-trace.log"
        assert sha256(trace.read_bytes()).hexdigest()==plan["inputs"][work][trace.name]
        data = dict(native.manifest(work)["workload"],trace=str(trace))
        program = native.load_program(data,plan["seed"])
        assert len(program)==warm+n
        for p in PARENTS:
            ref = load(root/"diagnosis"/"opportunities"/f"{work}.{p}.gz")
            assert ref["job"]["fingerprint"]==digest((digest(plan),work,p))
            calibrate(p,ref["observations"],program,parent_rates)
            for (batch,profile,w),r in checks.items():
                if r["parent"]!=p or w!=work:
                    continue
                m = load(root/"diagnosis"/batch/f"{w}.{profile}.gz")
                assert m["job"]["fingerprint"]==digest((digest(read(root/batch/"plan.json")),w,profile))
                pairs.append(compare(ref,m,program,r,pcs,examples,cohorts,filters))
                del m
            del ref
        del program
    assert len(pairs)==len(checks)
    for batch in ("first","matloop"):
        with (root/"feedback_tables"/batch/"pcs.csv").open() as f:
            for r in csv.DictReader(f):
                if (batch,r["profile"],r["work"]) in checks:
                    c=pcs[r["profile"],r["work"],r["pc"]]
                    assert all(c[k]==int(r[k]) for k in ("visits","loss","gain"))
    output = root/"calibration_tables"
    write_rows(output/"rates.csv",calibration_rows(parent_rates))
    write_rows(output/"changes.csv",[dict(batch=batch,profile=p,feature=k,level=v,**c,
        offline_delta=c["offline_harm"]-c["offline_rescue"],
        paired_pivot_delta=c["pivot_paired_loss"]-c["pivot_paired_gain"])
        for (batch,p,k,v),c in sorted(cohorts.items())])
    write_rows(output/"gates.csv",[dict(batch=batch,profile=p,work=w,gate=gate,
        changes=c["opportunities"],retained=c["changed"],visible_wins=c["rescue"],
        visible_harms=c["harm"],unknown=c["inconclusive"],offline_wins=c["offline_rescue"],
        offline_harms=c["offline_harm"],different_wrong=c["offline_different_wrong"],
        offline_delta=c["offline_harm"]-c["offline_rescue"])
        for (batch,p,w,gate),c in sorted(filters.items())])
    write_rows(output/"pairs.csv",pairs)
    write_rows(output/"pivots.csv",[dict(profile=p,work=w,pc=addr,**c)
                                   for (p,w,addr),c in pcs.items() if c["changed"]])
    write_rows(output/"opposed.csv",[r for d in examples.values() if len(d)==2 for r in d.values()])
    print(len(pairs),"chooser calls,",sum(len(d)==2 for d in examples.values()),"opposed example pairs")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    args=parser.parse_args()
    if not __debug__:
        parser.error("requires enabled assertions")
    analyze(args.root)
