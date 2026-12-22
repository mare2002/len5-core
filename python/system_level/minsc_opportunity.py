"""Seed-42 offline diagnostics. Input is frozen, with no writes into any predictor."""
import argparse
from collections import Counter, defaultdict
import csv
from hashlib import sha256
from pathlib import Path

from . import selection_opportunity as op
from .sc_attribution import load
from .sc_report import write_rows
from .sc_study import digest, read
from .selection_inputs import F, Proposals
from .selection_rules import strength

BASES = ("dual__ways14", "dual__ways24")
DENSE = "__dense__snoop__piped__prebound"


def gates(x, hits):
    """Predictions proposed by stateless gates. No actual, timing or alias fields."""
    p, a, b, _ = x.exits
    c, ca = x.counters
    u, ua = x.useful
    bank, _ = x.banks
    if c is None:
        return
    weak = strength(c) == 0
    new = weak and u == 0
    if weak:
        yield "weak_A", a
        yield "weak_B", b
        yield "weak_F", F
        if p != F:
            yield "weak_release", x.suffix
    if new:
        yield "new_A", a
        yield "new_B", b
        if a == b:
            yield "new_AB", a
        if c >= 0:
            yield "new_positive_A", a
            if a == b:
                yield "new_positive_AB", a
        else:
            yield "new_negative_A", a
            if a == b:
                yield "new_negative_AB", a
        if bank < 4:
            yield "new_short_A", a
        if ca is not None and strength(ca) >= 2:
            yield "new_strong_A", a
            if ua:
                yield "new_strong_used_A", a
            if a == b:
                yield "new_strong_AB", a
        if ca is None and x.bim:
            yield "new_strong_BIM_only", b
        if x.bim:
            yield "new_strong_BIM", b
    if a is not None and a != p:
        pivot = min(a,p)
        lower = [(s == pivot and v >= 0, strength(v), value) for _, s, v, value in hits[:-1] if s >= pivot]
        if len(lower) >= 2 and all(sign == (a == pivot) for sign, _, _ in lower[-2:]):
            if weak:
                yield "two_weak", a
            if new:
                yield "two_new", a
            if any(q >= 2 for _, q, _ in lower[-2:]) and u == 0:
                yield "two_strong", a
        if ca is not None and strength(ca) > strength(c) and ua and not u:
            yield "stronger_used_A", a
        if ca is not None and strength(ca) == 3 and weak:
            yield "saturated_A", a
    # An earlier T can reappear under two vetoes, even if P, A and B agree.
    if c < 0 and x.prefix >= 0:
        earlier = [s for _,s,v,_ in hits if v >= 0 and s <= x.prefix]
        if earlier:
            if weak:
                yield "weak_buried", earlier[-1]
            if new:
                yield "new_buried", earlier[-1]
            if len(earlier) >= 2 and earlier[-1] == earlier[-2]:
                yield "buried_pair", earlier[-1]
                if not u:
                    yield "buried_pair_U0", earlier[-1]


def stateless(rows,program,totals):
    for r in rows:
        if not r["deciding"]:
            continue
        x = Proposals(*r["features"])
        actual = op.complete_offline(r,program)
        assert actual is not None
        for gate,q in gates(x, [h[:4] for h in r["hits"]]):
            if q is None or q == x.exits[0]:
                continue
            assert q == F or q in r["eligible"]
            z = totals[gate]
            z["changes"] += 1
            z["new_slot"] += q not in x.exits
            z["fixes"] += q == actual
            z["damages"] += not r["miss"]
            z["different_wrong"] += q != actual and r["miss"]
            z["net"] += int(q == actual)-int(not r["miss"])
            z["fixes_after_cutoff"] += q == actual and not r["actual"] and r["slot"] != r["eligible"][-1]


def without_extra(row, old):
    """Drop only new H2..H16 hits at identical contexts. Unknown BIM suffix is unresolved."""
    prior={i for i,*_ in old["hits"]}
    extra={i for i,*_ in row["hits"] if i<4 and i not in prior}
    if not extra:
        return None, extra
    bound=-1
    for i,s,c,_,_ in reversed(row["hits"]):
        if i in extra or s<=bound:
            continue
        if c>=0:
            return s,extra
        bound=s
    if bound>=row["eligible"][-1]:
        return F,extra
    b=Proposals(*row["features"]).exits[2]
    return (b if b>bound else None),extra


def dense_observation(r):
    changed = r["sc_accept"]
    assert (r["sc_raw"] != r["actual"]) == (r["miss"] != changed)
    return "harm" if changed and r["miss"] else "repair" if changed else "skip"


def compare(left,right,dense,stats,examples,work):
    """One count per dynamic branch. Classify error changes without stitching requests."""
    end={r["request"]:r for r in right if r["deciding"]}
    for a,b in zip(left,right,strict=True):
        key=(a["index"],a["pc"],a["actual"])
        assert key==(b["index"],b["pc"],b["actual"])
        same=all(a[k]==b[k] for k in ("start","history","eligible"))
        removed=None
        extra=set()
        if same and b["request"] in end:
            removed,extra=without_extra(end[b["request"]],a)
        effect=removed is not None and (removed == b["slot"]) != b["raw"]
        change=("both_miss" if b["miss"] else "fixed") if a["miss"] else ("lost" if b["miss"] else "both_correct")
        z=stats[change]
        z["branches"]+=1
        z["same_key"]+=same
        z["new_short_hit"]+=bool(extra)
        z["short_unresolved"]+=bool(extra) and removed is None
        z["short_decisive"]+=effect
        for i in extra:
            z[f"also_H{2<<i}"]+=effect
        if dense:
            c,d=(rows[a["index"]] for rows in dense)
            assert all(key==(r["index"],r["pc"],r["actual"]) for r in (c,d))
            f,g=map(dense_observation,(c,d))
            z["panel"]+=1
            z["D14_"+f]+=1
            z["D24_"+g]+=1
            z[f+"14_"+g+"24"]+=1
            z["short_decisive_D14_repair"]+=effect and f=="repair"
            z["short_decisive_D24_harm"]+=effect and g=="harm"
            z["matching_D14_repair"]+=f=="repair" and c["start"]==a["start"] and c["history"]==a["history"]
            if effect and change in ("fixed","lost"):
                k=work,change,f,g
                if k not in examples:
                    examples[k]=dict(work=work,index=a["index"],pc=hex(a["pc"]),slot=a["slot"],actual=a["actual"],
                        start=hex(a["start"]),history=hex(a["history"]),hits14=a["hits"],hits24=b["hits"],
                        P14=a["winner"],P24=b["winner"],removed=removed,change=change,D14=f,D24=g)
    assert sum(a["miss"]-b["miss"] for a,b in zip(left,right))==stats["fixed"]["branches"]-stats["lost"]["branches"]


def analyze(root,archive):
    assert __debug__
    plan=read(root/"observed"/"plan.json")
    status=read(root/"observed"/"status.json")
    assert status["finished"] and not status["remaining"]
    assert plan["seed"]==42 and plan["stage"]=="whole" and len(plan["windows"])==13 and set(plan["profiles"])==set(BASES)
    with (root/"audit"/"imports.csv").open() as source:
        anchors={(r["work"],r["profile"]):Path(r["job"]) for r in csv.DictReader(source)
                 if r["stage"]=="whole" and r["seed"]=="42"}
    counts,sources=defaultdict(Counter),defaultdict(lambda:defaultdict(Counter))
    strata,pcs=defaultdict(lambda:defaultdict(Counter)),defaultdict(lambda:defaultdict(Counter))
    rules,pair=defaultdict(lambda:defaultdict(Counter)),defaultdict(lambda:defaultdict(Counter))
    examples, causal={},{}
    for w,(_,warm,n) in plan["windows"].items():
        cache=op.native.BUILD/"trace_artifacts"/("benchmarks-"+op.native.STUDY)/w/"spike-trace.log"
        assert sha256(cache.read_bytes()).hexdigest()==plan["inputs"][w][cache.name]
        program=op.native.load_program(dict(op.native.manifest(w)["workload"],trace=str(cache)),42)
        assert len(program)==warm+n

        def probes(folder,label,p):
            trace=load(folder/"diagnosis"/label/f"{w}.{p}.gz")
            job,rows=trace["job"],trace["observations"]
            generation=read(folder/label/"plan.json")
            assert job["fingerprint"]==digest((digest(generation),w,p))
            anchor=read(anchors[w,p])
            assert all(job[k]==anchor[k] for k in ("stream","n","warmup","signature","cycles","misses","seed"))
            assert job["stream"]==sha256(str([(r["index"],r["pc"],r["actual"]) for r in rows]).encode()).hexdigest()
            return job,rows

        full={r["index"] for r in probes(archive,"opportunities","full")[1] if r["miss"]}
        raw=[]
        for p in BASES:
            job,rows=probes(root,"observed",p)
            raw.append(rows)
            c=counts[p,w]
            op.process(p,w,rows,program,c,sources[p,w],strata[p],pcs[p,w],examples,full)
            assert c["wrong"]==job["misses"] and c["lost_vs_full"]-c["fixed_vs_full"]==job["misses"]-len(full)
            assert c["requests"]==job["detail"]["requests"] and c["partial"]==job["detail"].get("truncated",0)
            assert not c["offline_unresolved"]
            assert c["confirmed_repair"]<=c["guaranteed_represented"]<=c["offline_repair"]<=c["possible_repair"]
            assert c["offline_repair"]+c["truth_none"]==c["wrong"]
            stateless(rows,program,rules[p,w])
            counts[p,"all"].update(c)
            for k in op.NAMES:
                sources[p,"all"][k].update(sources[p,w][k])
            for k,v in rules[p,w].items():
                assert v["changes"]==v["fixes"]+v["damages"]+v["different_wrong"]
                rules[p,"all"][k].update(v)
        dense=[]
        if (archive/"diagnosis"/"boundscale"/f"{w}.{BASES[0]}{DENSE}.gz").exists():
            for p in BASES:
                _,rows=probes(archive,"boundscale",p+DENSE)
                dense.append({r["index"]:r for r in rows})
        compare(*raw,dense,pair[w],causal,w)
        for k,v in pair[w].items():
            pair["all"][k].update(v)
        del raw,program,rows,dense
        print(w,counts[BASES[0],w]["wrong"],counts[BASES[1],w]["wrong"],flush=True)
    output=root/"opportunity"
    write_rows(output/"coverage.csv",[dict(profile=p,work=w,**c) for (p,w),c in counts.items()])
    write_rows(output/"sources.csv",[dict(profile=p,work=w,source=k,**c) for (p,w),s in sources.items() for k,c in s.items()])
    write_rows(output/"calibration.csv",[dict(profile=p,factor=k,value=v,**c) for p,s in strata.items()
                                          for (k,v),c in sorted(s.items())])
    write_rows(output/"pcs.csv",[dict(profile=p,work=w,pc=k,**c) for (p,w),s in pcs.items()
                                 for k,c in sorted(s.items(),key=lambda item:-item[1]["wrong"])])
    write_rows(output/"examples.csv",list(examples.values()))
    write_rows(output/"stateless.csv",[dict(profile=p,work=w,gate=k,**c) for (p,w),z in rules.items() for k,c in z.items()])
    write_rows(output/"short_hits.csv",[dict(work=w,effect=k,**c) for w,z in pair.items() for k,c in z.items()])
    write_rows(output/"short_examples.csv",list(causal.values()))
    for p in BASES:
        c=counts[p,"all"]
        print(p,c["wrong"],c["offline_repair"],c["confirmed_repair"],c["truth_none"])
        for k,v in sorted(rules[p,"all"].items(),key=lambda kv:-kv[1]["net"])[:6]:
            print(k,v)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root",type=Path)
    cli.add_argument("archive",type=Path)
    args=cli.parse_args()
    analyze(args.root,args.archive)
