"""Offline opportunity bounds on immutable parent requests. No model updates."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

from . import native_study as native
from .frontend import actual_direction
from .image import static
from .sc_attribution import load
from .sc_report import write_rows
from .sc_study import digest, read
from .selection_inputs import Proposals
from .selection_rules import F, labels, strength


NAMES = "PABF"
PARENTS = ("full","dual","dual_tail")


def complete_offline(row, program):
    """After a false T, require contiguous retired PCs, branches and slot membership.

    This is a diagnostic counterfactual. Nothing here is an input to labels() or
    to the closed-loop predictor. A new request retains its own prediction history.
    """
    if row["actual"]:
        return row["slot"]
    for s in range(row["slot"]+1, row["eligible"][-1]+1):
        pos = row["index"] + s-row["slot"]
        if pos >= len(program):
            return None
        ins = program[pos]
        branch = static(ins)
        if (ins.pc != row["pc"]+4*(s-row["slot"]) or ins.fetch_fault or branch.size != 4 or
                branch.cfi not in (None,"branch") or (branch.cfi=="branch") != (s in row["eligible"])):
            return None
        if branch.cfi == "branch":
            if ins.next_pc is None or (ins.taken is None and branch.target == branch.fallthrough):
                return None
            if actual_direction(branch,ins):
                return s
    return F


def evidence(row, x, program):
    slot = row["slot"]
    assert x.mask == sum(1 << s for s in row["eligible"])
    assert all(s in (*row["eligible"],F,None) for s in (*x.exits,x.raw_alt,x.suffix))
    assert x.exits[0] == (row["winner"] if row["winner"] is not None else F)
    assert row["selected"] is None
    ins = program[row["index"]]
    branch = static(ins)
    assert ins.pc == row["pc"] and branch.cfi == "branch"
    assert actual_direction(branch,ins) == row["actual"]
    assert not row["actual"] or branch.target == ins.next_pc
    y = labels(x.exits,slot,row["actual"],row["eligible"][-1])
    # Direct targets are known to predecode. Any discrepancy requires a
    # separate target audit, not another direction miss.
    assert y[0] == (not row["miss"])
    actual = complete_offline(row, program)
    assert all(value is None or value == (s == actual)
               for s,value in zip(x.exits,y) if actual is not None)
    return y, actual


def pattern(sources):
    return "".join(k for k,v in zip(NAMES,sources) if v) or "none"


def order(p, a):
    if a is None:
        return "absent"
    if a == p:
        return "same"
    if p == F or a == F:
        return "P_fallthrough" if p == F else "A_fallthrough"
    return "earlier" if a < p else "later"


def classify(p,actual):
    if actual is None:
        return "unresolved"
    if actual == p:
        return "correct"
    if p == F:
        return "missed_taken"
    if actual == F:
        return "false_taken"
    return "too_early" if p < actual else "too_late"


def calibration(x,r):
    c,a = x.counters
    u,v = x.useful
    p,alt,b,_ = x.exits
    delay = r.get("service",r["lookup"])-r["lookup"]
    age = "missing" if "service" not in r else "<16" if delay<16 else "16-31" if delay<32 else "32+"
    return dict(c=c, q=strength(c), u=u, sign=None if c is None else ("NT" if c<0 else "T"),
                bank=x.banks[0], alt_bank=x.banks[1], alt_c=a, alt_q=strength(a), alt_u=v,
                signed_U=f"{c}/{u}", pair=f"{c}/{a}", bim=x.bim, mask=x.mask,
                backup=f"{c}/{u}/{a}/{v}", backup_work=f"{r['pc']>>2 & 7}/{strength(c)}/{strength(a)}",
                prefix=x.prefix, density=x.mask.bit_count(), pslot=p, aslot=alt, bslot=b,
                start=(r["start"]>>2)&7, order=order(p,alt), delay=age,
                redirects="+".join(r["redirects"]) or "none", training=r["training"])


def process(profile,work,obs,program,counts,sources,strata,pcs,examples,full_misses):
    contexts = {h:defaultdict(Counter) for h in (0,4,16,32,64)}
    seen = set()
    for r in obs:
        loss = bool(r["miss"] and r["index"] not in full_misses)
        if r["index"] in full_misses and not r["miss"]:
            counts["fixed_vs_full"] += 1
            pcs[hex(r["pc"])]["fixed_vs_full"] += 1
        if not r["deciding"]:
            assert not r["miss"]
            continue
        assert r["request"] not in seen
        seen.add(r["request"])
        x = Proposals(*r["features"])
        y,actual = evidence(r,x,program)
        p,a,b,f = x.exits
        assert f == F
        known = tuple(value is True for value in y)
        partial = not r["actual"] and r["slot"] != r["eligible"][-1]
        possible = [s for s in r["eligible"] if s>r["slot"]] + [F] if partial else [actual]
        distinct = set(x.exits)-{None}
        wins = tuple(s is not None and s==actual for s in x.exits)
        unique = sum(wins)==1
        disagree = len(distinct)>1
        offers = (x.raw_alt,x.suffix,next((s for s in r["eligible"] if s not in distinct),None))
        potential = dict(zip(("raw","suffix","unoffered"),offers))
        omitted = actual is not None and not any(wins)
        miss = int(r["miss"])
        recoverable = int(miss and any(wins))
        c,ca=x.counters
        u,ua=x.useful
        if a is not None and a!=p and c in (-1,0):
            for mode,eligible in (
                    ("strong",ca is not None and strength(ca)>=2),
                    ("strong_proven",ca is not None and strength(ca)>=2 and ua and u==0),
                    ("strong_new",ca is not None and strength(ca)>=2 and u==0),
                    ("negative_base",c==-1 and ca is None),
                    ("negative_strong",c==-1 and ca is not None and strength(ca)>=2),
                    ("endorsed",ua and u==0)):
                if eligible:
                    counts[mode+"_help"]+=wins[1]
                    counts[mode+"_harm"]+=wins[0]
        if loss:
            counts["lost_vs_full"] += 1
            counts["lost_selectable"] += recoverable
            counts["lost_absent"] += omitted
            counts["lost_partial"] += partial
            counts["lost_suffix_extra"] += omitted and x.suffix == actual
            counts["lost_unoffered_extra"] += omitted and offers[-1] == actual
            counts["lost_all_F"] += distinct == {F}
            counts["lost_alias"] += any(hit[-1] for hit in r["hits"])
            counts["lost_evicted"] += r["prior_loss"] == "evicted"
            counts["lost_dropped"] += r["training"] == "drop"
            counts["lost_too_early"] += classify(p,actual)=="too_early"
            counts["lost_too_late"] += classify(p,actual)=="too_late"
            counts["lost_false_taken"] += classify(p,actual)=="false_taken"
            counts["lost_missed_taken"] += classify(p,actual)=="missed_taken"
        if profile != "full" and x.prefix >= 0:
            assert x.end is not None and x.counters[0] < 0
            if r["actual"]:
                right = r["slot"] > x.end
            else:
                right = True if r["slot"] >= x.end or not partial else None
            if right is None:
                counts["raw_NT_unproven"] += 1
            elif right:
                counts["raw_NT_correct"] += 1
                counts["raw_NT_suppressed_A"] += a is not None and a <= x.end
                counts["raw_NT_correct_wrong_exit"] += miss
                counts["raw_NT_suppressed_A_wrong_exit"] += miss and a is not None and a <= x.end
            else:
                counts["raw_NT_wrong"] += 1
        # Compare only requests in which the parent actually made a mistake.
        counts["requests"] += 1
        counts["wrong"] += miss
        counts["partial"] += partial
        counts["offline_unresolved"] += actual is None
        counts["distinct_"+str(len(distinct))] += 1
        counts["disagree"] += disagree
        counts["outcome_"+classify(p,actual)] += 1
        counts["truth_"+pattern(wins)] += 1
        counts["confirmed_"+("partial" if partial else pattern(known))] += 1
        counts["confirmed_repair"] += miss and any(known)
        counts["possible_repair"] += miss and any(s in distinct for s in possible)
        counts["guaranteed_represented"] += miss and all(s in distinct for s in possible)
        counts["offline_repair"] += recoverable
        counts["raw_instead_of_effective"] += miss and actual in (x.raw_alt,b,f) and actual is not None
        counts["raw_alt_changed"] += x.raw_alt != a
        counts["raw_alt_help"] += x.raw_alt != a and x.raw_alt == actual
        counts["raw_alt_harm"] += x.raw_alt != a and a == actual
        counts["confirmed_repair_with_service"] += miss and any(known) and "service" in r
        counts["swap_gain"] += omitted and x.raw_alt==actual
        counts["swap_loss"] += unique and wins[1] and x.raw_alt!=actual
        for j in range(1,5):
            counts["oracle_"+NAMES[:j]] += any(wins[:j])
        for j,name in enumerate(NAMES):
            counts["oracle_without_"+name] += any(wins[:j]+wins[j+1:])
            ss = sources[name]
            ss["available"] += x.exits[j] is not None
            ss["unavailable"] += x.exits[j] is None
            ss["known_right"] += known[j]
            ss["known_wrong"] += y[j] is False
            ss["unknown"] += y[j] is None and x.exits[j] is not None
            ss["correct"] += wins[j]
            ss["unique_correct"] += wins[j] and unique
            ss["differs_from_P"] += x.exits[j] is not None and x.exits[j] != p
            ss["fixes_P"] += wins[j] and miss
            ss["harms_P"] += wins[0] and not wins[j] and x.exits[j] is not None
            ss["different_wrong"] += miss and x.exits[j] not in (p,None,actual) and actual is not None
        for name,proposal in potential.items():
            counts[name+"_available"] += proposal is not None and proposal not in distinct
            counts[name+"_extra"] += omitted and proposal==actual
            counts[name+"_risk"] += proposal is not None and proposal not in distinct and wins[0]
        counts["both_extra"] += omitted and actual in offers[1:]
        counts["all_F"] += distinct == {F}
        counts["all_F_miss"] += distinct == {F} and miss
        counts["all_F_first"] += distinct == {F} and miss and actual == offers[-1]
        counts["new_suffix_partial"] += partial and omitted and actual == x.suffix
        if actual is not None:
            for h,table in contexts.items():
                identity = (r["start"],r["history"] & ((1<<h)-1),x.mask)
                table[identity][actual] += 1
        for factor,value in calibration(x,r).items():
            z = strata[factor, "missing" if value is None else str(value)]
            z["requests"] += 1
            z["partial"] += partial
            z["wrong"] += miss
            z["disagree"] += disagree
            z["wrong_disagree"] += miss and disagree
            z["selectable"] += recoverable
            z["missing_candidate"] += omitted
            z["A_repair"] += wins[1] and miss
            z["B_repair"] += wins[2] and miss
            z["F_repair"] += wins[3] and miss
            z["all_F"] += distinct == {F}
            z["all_F_miss"] += distinct == {F} and miss
            z["available_A"] += a is not None
            z["A_disagree"] += a is not None and p != a
            z["A_harm"] += a is not None and p != a and wins[0]
            z["B_harm"] += p != b and wins[0]
            z["F_harm"] += p != f and wins[0]
        if not miss:
            continue
        alias = any(hit[-1] for hit in r["hits"])
        for group in ("misses","absent" if omitted else "selectable"):
            counts[group+"_any_alias"] += alias
            counts[group+"_owner_missing"] += x.counters[0] is None
            counts[group+"_eviction"] += r["prior_loss"] == "evicted"
            counts[group+"_dropped"] += r["training"] == "drop"
            counts[group+"_unserviced"] += "service" not in r
            counts[group+"_partial"] += partial
        pc = pcs[hex(r["pc"])]
        pc["lost_vs_full"] += loss
        pc["wrong"] += 1
        pc["taken"] += r["actual"]
        pc["selectable"] += recoverable
        pc["absent"] += omitted
        pc["suffix_extra"] += omitted and x.suffix == actual
        pc["new_first_extra"] += omitted and offers[-1] == actual
        pc["all_F"] += distinct == {F}
        example_key = (profile,work,pattern(wins),partial,omitted and offers[-1]==actual)
        if example_key not in examples:
            examples[example_key] = dict(profile=profile,work=work,index=r["index"],pc=hex(r["pc"]),
                start=hex(r["start"]),history=hex(r["history"]),eligible=str(r["eligible"]),
                counters=str(x.counters),useful=str(x.useful),banks=str(x.banks),exits=str(x.exits),
                known_labels=str(y),last_reached=r["slot"],actual_taken=r["actual"],offline_actual=actual,
                pattern=pattern(wins),partial=partial,unoffered=offers[-1],suffix=x.suffix,
                redirects=str(r["redirects"]),training=r["training"])
    for h,table in contexts.items():
        counts["static_errors_H"+str(h)] = sum(sum(c.values())-max(c.values()) for c in table.values())
        counts["ambiguous_keys_H"+str(h)] = sum(len(c)>1 for c in table.values())


def analyze(root, label):
    plan = read(root/label/"plan.json")
    assert plan["stage"] == "whole" and set(plan["profiles"]) == set(PARENTS)
    counts, sources = defaultdict(Counter), defaultdict(lambda:defaultdict(Counter))
    strata, pcs = defaultdict(lambda:defaultdict(Counter)), defaultdict(lambda:defaultdict(Counter))
    examples = {}
    for work,(_,warm,n) in plan["windows"].items():
        cache = native.BUILD/"trace_artifacts"/("benchmarks-"+native.STUDY)/work/"spike-trace.log"
        assert sha256(cache.read_bytes()).hexdigest() == plan["inputs"][work][cache.name]
        info = dict(native.manifest(work)["workload"],trace=str(cache))
        program = native.load_program(info,plan["seed"])
        assert len(program) == warm+n
        full_misses = set()
        for p in PARENTS:
            trace = load(root/"diagnosis"/label/f"{work}.{p}.gz")
            obs,job = trace["observations"],trace["job"]
            assert job["fingerprint"] == digest((digest(plan),work,p))
            anchor = read(root/"anchors"/f"{work}.{p}.json")
            for k in ("stream","n","warmup","signature","cycles","misses"):
                assert anchor[k] == job[k]
            assert job["stream"] == sha256(str([(r["index"],r["pc"],r["actual"]) for r in obs]).encode()).hexdigest()
            key = p,work
            if p == "full":
                full_misses = {r["index"] for r in obs if r["miss"]}
            process(p,work,obs,program,counts[key],sources[key],strata[p],pcs[key],examples,full_misses)
            assert counts[key]["wrong"] == job["misses"]
            assert counts[key]["lost_vs_full"]-counts[key]["fixed_vs_full"] == job["misses"]-len(full_misses)
            assert counts[key]["requests"] == job["detail"]["requests"]
            assert counts[key]["partial"] == job["detail"].get("truncated",0)
            assert not counts[key]["offline_unresolved"], "incomplete offline evidence, retain bounds only"
            assert counts[key]["confirmed_repair"] <= counts[key]["guaranteed_represented"] <= (
                counts[key]["offline_repair"]) <= counts[key]["possible_repair"]
            assert counts[key]["oracle_PABF"] == counts[key]["requests"]-counts[key]["truth_none"]
            counts[p,"all"].update(counts[key])
            for name in NAMES:
                sources[p,"all"][name].update(sources[key][name])
        del program
    output = root/"opportunity"
    write_rows(output/"coverage.csv", [dict(profile=p,work=w,**c) for (p,w),c in counts.items()])
    write_rows(output/"sources.csv", [dict(profile=p,work=w,source=k,**c) for (p,w),s in sources.items()
                                     for k,c in s.items()])
    write_rows(output/"calibration.csv", [dict(profile=p,factor=k,value=v,**c) for p,s in strata.items()
                                         for (k,v),c in sorted(s.items())])
    write_rows(output/"pcs.csv", [dict(profile=p,work=w,pc=k,**c) for (p,w),s in pcs.items()
                                 for k,c in sorted(s.items(),key=lambda item:-item[1]["wrong"])])
    write_rows(output/"examples.csv",list(examples.values()))
    for p in PARENTS:
        c = counts[p,"all"]
        print(p,c["requests"],"decisions,",c["wrong"],"errors,",c["offline_repair"],"selectable")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("--label",default="opportunities")
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires enabled assertions")
    analyze(args.root,args.label)
