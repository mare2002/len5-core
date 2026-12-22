"""Roll up the closed-loop minimum-storage campaign, including sensitivity."""
import argparse
from collections import Counter, defaultdict
from itertools import groupby
from pathlib import Path

from .minsc_progress import rows
from .minsc_report import DENSE, NEXT, PAIR, REFS, SEEDS, eligible, needed
from .sc_report import write_rows
from .sc_study import atomic, read


def compact(name):
    return name.replace("dual__ways","").replace("__dense__snoop__piped__prebound","__D")


def delta(r,prefix):
    return f"{int(r[prefix+'_cycles']):+d}/{int(r[prefix+'_misses']):+d}"


def targets(by_name):
    records=[]
    for name,g in by_name.items():
        parent=g[0]["parent"]
        if parent not in PAIR or not eligible(g):
            continue
        if g[0]["schedule"] not in ("mux","staged"):
            continue
        goals=["minimum"]
        if g[0]["extra_array"]:
            goals.append("learned")
        if all(r["base_cycles"]<0 and r["base_misses"]<0 for r in g):
            goals.append("strict")
        for key in ("cross","fdense","fdeep"):
            if all(r[key+"_bits"]<0 and r[key+"_cycles"]<0 and r[key+"_misses"]<0 for r in g):
                goals.append(key+"_strict")
        for pct in (50,75,90,95,100):
            if all(r[k]<=needed(r[k]-r["base_"+k],r[k]-r["dense_"+k],pct)
                   for r in g for k in ("cycles","misses")):
                goals.append("retain"+str(pct))
        for goal in goals:
            records.append((parent,goal,max(float(r["elapsed_min"]) for r in g),g[0]["delta"],name))
    for (parent,goal),items in groupby(sorted(records),lambda x:x[:2]):
        best=None
        for _,_,t,cost,name in items:
            if best is None or cost<best:
                best=cost
                yield dict(parent=parent,goal=goal,elapsed_min=t,profile=name,bits=cost)


def validated(root,whole,costs):
    groups=defaultdict(list)
    hist=[]
    calls=defaultdict(list)
    for call in rows(root,"calls"):
        if call["stage"]=="whole":
            calls[call["label"],call["profile"]].append(call)
    for row in whole:
        typed={k:int(v) if v and v.lstrip("-").isdigit() else v for k,v in row.items()}
        typed["elapsed_min"]=float(row["elapsed_min"] or 0)
        groups[row["profile"]].append(typed)
        if row["parent"] not in PAIR:
            continue
        group=calls[row["label"],row["profile"]]
        assert len(group)==13
        assert len({r["work"] for r in group})==13
        worst=max(group,key=lambda r:int(r["delta_cycles"]))
        best=min(group,key=lambda r:int(r["delta_cycles"]))
        h=costs[row["profile"]]
        rec=dict(parent=row["parent"],profile=row["profile"],seed=row["seed"],label=row["label"],
                 worst_call=worst["work"],worst_dc=worst["delta_cycles"],best_call=best["work"],
                 best_dc=best["delta_cycles"],bits=row["bits"],delta=row["delta"],schedule=row["schedule"],
                 saves_vs_dense=41603-typed["delta"],schedule_break_even=row["clock_ratio"],
                 padded=h["padded"],rf=h["rf"],sram=h["sram_bits"],flops=h["flops"])
        assert sum(int(rec[k]) for k in ("sram","rf","flops"))==typed["bits"]
        for k in ("cycles","misses"):
            dc=typed["base_"+k]
            den=typed["dense_"+k]-dc
            denbase=typed[k]-dc
            loss=[int(v["delta_"+k]) for v in group]
            assert sum(loss)==dc
            rec[k+"_saved_pct"]=-100*dc/denbase
            rec[k+"_retained_pct"]=-100*dc/den if den>0 else ""
            rec[k+"_regressions"]=sum(x>0 for x in loss)
            rec[k+"_omissions_losing"]=sum(dc>x for x in loss)
            rec[k+"_worst_omit"]=group[loss.index(min(loss))]["work"]
            rec[k+"_worst_loo"]=dc-min(loss)
            rec[k+"_worst_call_loss"]=max(loss)
            assert dc-min(loss)==typed["worst_loo_"+k]
        hist.append(rec)
    progress=list(targets(groups))
    write_rows(root/"milestones.csv",progress)
    write_rows(root/"robustness.csv",hist)
    for r in rows(root,"practical_targets"):
        choices=[x["bits"] for x in progress if x["parent"]==r["parent"] and x["goal"]==r["goal"]]
        if choices:
            assert min(choices)==int(r["delta"])
    return groups


def totals(root):
    data=rows(root,"resources")
    samples=[]
    with (root/"resources.jsonl").open() as f:
        import json
        for line in f:
            samples.append(json.loads(line))
    return dict(jobs=sum(int(r["calls"]) for r in data),
                cpu_sec=sum(float(r["cpu"]) for r in data),
                with_setup_sec=sum(float(r["cpu_with_setup"]) for r in data),
                failures=sum(int(r["failures"]) for r in data),
                remaining=sum(int(r["remaining"]) for r in data),
                peak_job_kib=max(int(r["peak_kib"]) for r in data),
                peak_resident_pool_mib=max(sum(s["rss"].values()) for s in samples),
                lowest_available_mib=min(s["available"] for s in samples),
                disk_floor_mib=min(s["disk"] for s in samples),
                swap_pages=sum(max(0,s["swap_pages"]) for s in samples),
                admission_samples=dict(Counter(s["limit"] for s in samples)),
                samples=len(samples), batches=len(data),start=read(root/"clock.json")["start"])


def cross_checks(root,whole,keep):
    """Check whether crossing the next capacity point depends on a single program."""
    labels={(r["profile"],r["seed"]):r["label"] for r in whole}
    calls=defaultdict(dict)
    for r in rows(root,"calls"):
        k=r["profile"],r["seed"]
        if k[0] in keep and labels.get(k)==r["label"]:
            calls[k][r["work"]]=r
    pairs=[]
    checks=[]
    for r in whole:
        profile,seed=r["profile"],r["seed"]
        if profile not in keep or r["parent"] not in NEXT:
            continue
        other=NEXT[r["parent"]]
        a,b=calls[profile,seed],calls[other,seed]
        assert a.keys()==b.keys() and len(a)==13
        info=dict(profile=profile,seed=seed,comparison=other,bit_delta=r["cross_bits"])
        summary=info.copy()
        deltas={}
        for k in ("cycles","misses"):
            d={w:int(a[w][k])-int(b[w][k]) for w in a}
            deltas[k]=d
            assert sum(d.values())==int(r["cross_"+k])
            summary[k]=sum(d.values())
            summary[k+"_omit_hard"]=sum(d.values())-d["cubic"]-d["sglib-combined"]
            summary[k+"_worst_loo"]=sum(d.values())-min(d.values())
            summary[k+"_critical_call"]=min(d,key=d.get)
            summary[k+"_worst"]=max(d.values())
            summary[k+"_worst_call"]=max(d,key=d.get)
        checks.append(summary)
        for w in a:
            assert a[w]["n"]==b[w]["n"] and a[w]["conditionals"]==b[w]["conditionals"]
            pairs.append(dict(info,work=w,n=a[w]["n"],**{k:d[w] for k,d in deltas.items()}))
    write_rows(root/"cross_calls.csv",pairs)
    write_rows(root/"cross_robust.csv",checks)


def generate(root):
    whole=rows(root,"whole")
    costs={r["profile"]:r for r in rows(root,"costs")}
    groups=validated(root,whole,costs)
    summary=totals(root)
    summary.update(suites=len(whole),distinct_profiles=len(costs),whole_profiles=len(groups),
                   new_suites=sum(not r["label"].startswith("archive/") for r in whole),
                   inherited=read(root/"audit/manifest.json")["jobs"],fixed_trials=len(rows(root,"trials")))
    atomic(root/"accounting.json",summary)
    print(summary)
    table=["# Three-seed comparisons","","Regenerate with `python -m system_level.minsc_results RUN` after reconciliation.",
           "D denotes ordinary staged dense prebound. The two numbers in each delta are cycles / misses relative to the indicated design. Positive means more. Each row uses 475,123 commits, 62,958 conditionals and 486,434 warm-up instructions.",""]
    goals=rows(root,"practical_targets")
    keep=set(REFS.values()) | set(PAIR) | set(NEXT.values()) | {p+DENSE for p in PAIR}
    table.extend(["| Cheapest verified goal | 1/4 | 2/4 |","|---|---|---|"])
    for goal in dict.fromkeys(r["goal"] for r in goals):
        data=[]
        for p in PAIR:
            r=next(r for r in goals if r["parent"]==p and r["goal"]==goal)
            if r["profile"]:
                keep.add(r["profile"])
                data.append(f"`{r['profile'][len(p)+2:]}` +{r['delta']}")
            else:
                data.append("unmet")
        table.append("| "+" | ".join([goal,*data])+" |")
    table.extend(["","Each target is independent. Thresholds are in `practical_thresholds.csv`. Candidates must first clear both own-parent and Full tests at every timing seed. Workload fragility still matters. The table includes charged stages and simple muxes. A single stage assumption still requires a timing check.",""])
    write_rows(root/"finalists.csv",[r for r in whole if r["profile"] in keep])
    cross_checks(root,whole,keep)
    for p in ("full","dual_four",*PAIR):
        table.extend(["## "+compact(p),"","| Profile | Added | Total | Seed | Cycles | Misses | IPC | MPKI | Δ parent | Δ Full | Δ next | Δ Full D | Δ Full D deep |",
                     "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"])
        for name in sorted(keep,key=lambda k:(int(costs[k]["implementation_bits"]),k)):
            for r in sorted(groups[name],key=lambda v:SEEDS.index(v["seed"])):
                if r["parent"]!=p:
                    continue
                table.append(f"| `{compact(name)}` | {r['delta']} | {r['bits']} | {r['seed']} | {r['cycles']} | {r['misses']} | {float(r['ipc']):.6f} | {float(r['mpki']):.4f} | "+
                             " | ".join(delta(r,k) if k+"_cycles" in r and r[k+"_cycles"]!="" else "—"
                                       for k in ("base","full","cross","fdense","fdeep"))+" |")
        table.append("")
    table.extend(["## Validation windows","","Separate from the timed calls. Each paired delta uses only the listed panel. The last column excludes nbody.","",
                  "| Panel | Profile | Instructions | Cycles | Misses | Δ parent | Δ without nbody |",
                  "|---|---|---:|---:|---:|---:|---:|"])
    for r in rows(root,"windows"):
        if r["stage"].startswith("reserved") and (r["profile"] in keep or not r["label"].startswith("archive/")):
            table.append(f"| {r['stage']} | `{compact(r['profile'])}` | {r['n']} | {r['cycles']} | {r['misses']} | {delta(r,'base')} | {delta(r,'omit_nbody')} |")
    table.extend(["","## Calls by target","","Entries are Δ cycles / Δ misses from the matching plain parent. An unchanged program is still included. The last two rows separate reached errors directly changed by correction from differences in raw errors along the new trajectory. They add to the net miss delta.",""])
    calls=defaultdict(dict)
    for r in rows(root,"calls"):
        if r["stage"]=="whole" and r["profile"] in keep:
            calls[r["profile"],r["work"]][int(r["seed"])]=r
    for name in sorted({r["profile"] for r in goals if r["profile"]}):
        table.extend([f"### `{compact(name)}`","","| Program | 42 | 17 | 93 |","|---|---:|---:|---:|"])
        entries=sorted((w,g) for (p,w),g in calls.items() if p==name)
        assert len(entries)==13
        for w,g in entries:
            table.append("| "+w+" | "+" | ".join(delta(g[s],"delta") for s in SEEDS)+" |")
        for col,title in (("direct","Direct misses"),("feedback","Raw misses")):
            table.append("| "+title+" | "+" | ".join(f"{sum(int(g[s][col]) for _,g in entries):+d}" for s in SEEDS)+" |")
        table.append("")
    table.extend(["## All whole-suite attempts on the two bases","",
                  "Dashes mark unmeasured seeds. These are paired changes from each own parent. See `iterations.csv` for questions, rejected neighbors and next steps. Separate screen and replay results are in `windows.csv` and `trials.csv`.","",
                  "| Profile | Timing | Added | 42 | 17 | 93 |","|---|---|---:|---:|---:|---:|"])
    for name,g in sorted(groups.items(),key=lambda t:(t[1][0]["parent"],t[1][0]["delta"],t[0])):
        first=g[0]
        if first["parent"] in PAIR:
            d={r["seed"]:delta(r,"base") for r in g}
            table.append(f"| `{compact(name)}` | {first['schedule']} | {first['delta']} | "+
                         " | ".join(d.get(s,"—") for s in SEEDS)+" |")
    table.extend(["","## Warmed cycle screens","","These are distinct development panels. Compare only columns within a row. The naming after the base is identical for both unless a base is missing. A dash denotes an unavailable pair.","",
                  "| Stage | Mechanism | Commits | Added | Δ 1/4 | Δ 2/4 |","|---|---|---:|---:|---:|---:|"])
    panels=defaultdict(dict)
    for r in rows(root,"windows"):
        p=r["parent"]
        if r["stage"]=="whole" or r["stage"].startswith("reserved") or p not in PAIR or not r.get("base_cycles"):
            continue
        key=r["stage"],r["profile"][len(p)+2:],r["n"],r["delta"]
        panels[key][p]=delta(r,"base")
    for (stage,name,n,added),s in sorted(panels.items()):
        table.append(f"| {stage} | `{name or 'plain'}` | {n} | {added} | "+
                     " | ".join(s.get(p,"—") for p in PAIR)+" |")
    atomic(root/"Tables.md","\n".join(table)+"\n")


if __name__=="__main__":
    arg=argparse.ArgumentParser(description=__doc__)
    arg.add_argument("root",type=Path)
    generate(arg.parse_args().root)
