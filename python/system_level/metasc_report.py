"""Reconcile metadata-training checkpoints. All throughput numbers use closed-loop calls."""
from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import argparse
import os

from .minsc_report import DENSE, NEXT, PAIR, SEEDS, cost, needed, parent
from .sc_report import frontier, ledger, relative, score, secondary, write_rows
from .sc_study import digest, read


LIVE = {p: p + "__mbound6__mcpeak__mshare24__" + gate
        for p, gate in zip(PAIR, ("msunanimous", "mthreshold2"))}
FULL = dict(full="full", full_sc="full__dense__ring", staged="full"+DENSE,
            deep="full"+DENSE+"__backdeep", original="full__ref")
METRICS = ("cycles", "misses")


def load(root, tables, exclude):
    """Validate archived code, selected machine, inputs, dynamic stream and timing per call."""
    specs, machine, signatures, panels, calls = {}, {}, {}, {}, {}
    seen_source = set()
    for path in sorted(root.glob("*/plan.json")):
        folder = path.parent
        label = folder.name
        plan = read(path)
        if label in exclude or plan.get("mode") != "cycle":
            tables["excluded"].append(dict(label=label, reason="excluded batch or non-cycle job"))
            continue
        seed, stage = plan["seed"], plan["stage"]
        source, plan_hash = digest(plan["code"]), digest(plan)
        if source not in seen_source:
            for filename, sha in plan["code"].items():
                assert sha256((root/"sources"/source/filename).read_bytes()).hexdigest() == sha, filename
            seen_source.add(source)
        designs = read(folder/"designs.json")
        works = tuple(sorted(plan["windows"]))
        cpu = wall = peak = done = 0
        for name in plan["profiles"]:
            s = designs[name]
            assert digest(s) == plan["designs"][name]
            cfg = deepcopy(s["config"])
            t = cfg["frontend"].pop("tage")
            assert cfg["simulation"].pop("seed") == seed and cfg["analysis"].pop("seeds") == [seed]
            assert cfg == machine.setdefault("common", cfg), (label, name, "machine")
            assert digest(t) == machine.setdefault(name, digest(t)), (label, name, "seed-dependent design")
            t.pop("corrector", None)
            assert t == machine.setdefault((seed, parent(name)), t), (label, name, "parent")
            assert s == specs.setdefault((seed, name), s), (label, name, "configuration changed")
            complete = True
            for w in works:
                dest = folder/f"{w}.{name}.json"
                if not dest.exists():
                    tables["excluded"].append(dict(label=label, profile=name, work=w, reason="missing"))
                    complete = False
                    continue
                row = read(dest)
                assert row["fingerprint"] == digest((plan_hash, w, name)), dest
                assert (row["seed"], row["name"], row["profile"]) == (seed, w, name), dest
                assert [row["warmup"], row["n"]] == plan["windows"][w][1:], dest
                assert row["signature"]["elf"] == plan["inputs"][w]["main.elf"], dest
                assert (row["bits"], row["total"]) == (s["bits"], s["total"]), dest
                sig = (plan["inputs"][w], plan["windows"][w], row["committed_pc"], row["stream"],
                       row["counts"].get("bp_cond_instructions", 0))
                assert sig == signatures.setdefault((stage, w), sig), (dest, "architectural work")
                draw = (row["timing"], row["signature"])
                assert draw == signatures.setdefault((stage, w, seed), draw), (dest, "timing")
                key = stage, seed, name, w
                old = calls.setdefault(key, row)
                assert all(row[k] == old[k] for k in METRICS), (dest, "conflicting duplicate")
                done += 1
                cpu += row["cpu"]
                wall += row["seconds"]
                peak = max(peak, row["rss_kib"])
                tables["manifest"].append(dict(label=label, stage=stage, profile=name, seed=seed, work=w,
                    plan_sha256=plan_hash, code=source, design=plan["designs"][name], input=digest(plan["inputs"][w]),
                    job=row["fingerprint"], pcs=row["committed_pc"], stream=row["stream"], timing=row["timing"],
                    elf=row["signature"]["elf"], work_digest=row["signature"]["work"]))
            if complete:
                panels.setdefault((stage, seed, works, name), label)
        status = read(folder/"status.json") if (folder/"status.json").exists() else {}
        tables["resources"].append(dict(label=label, calls=done, cpu_seconds=cpu, job_seconds=wall,
            peak_worker_kib=peak, elapsed=status.get("seconds"), pending=len(works)*len(designs)-done,
            failures=len(status.get("failures", ())), finished=status.get("finished", False)))
    return specs, panels, calls


def hardware(specs, tables):
    """Recompute storage widths and multiplicities, independently of simulation counters."""
    costs = {}
    for (seed, name), spec in specs.items():
        if name in costs:
            assert costs[name]["implementation_bits"] == ledger(spec)["implementation_bits"]
            continue
        p = parent(name)
        if (seed, p) not in specs:
            continue
        base = specs[seed, p]
        fields, changes = cost(spec, base)
        costs[name] = fields
        tables["costs"].append(dict(profile=name, parent=p, **fields))
        for r in changes:
            tables["fields"].append(dict(profile=name, parent=p, **r))
    return costs


def totals(jobs):
    jobs = tuple(jobs)
    return dict(n=sum(r["n"] for r in jobs), cycles=sum(r["cycles"] for r in jobs),
                misses=sum(r["misses"] for r in jobs))


def diff(a, b):
    assert a["n"] == b["n"] > 0
    return dict(cycles=a["cycles"]-b["cycles"], misses=a["misses"]-b["misses"],
                ipc_pct=100*(b["cycles"]/a["cycles"]-1), cycles_pct=100*(a["cycles"]/b["cycles"]-1),
                misses_pct=100*(a["misses"]/b["misses"]-1) if b["misses"] else "",
                mpki_delta=1000*(a["misses"]-b["misses"])/a["n"])


def measured(jobs):
    result = score(jobs)
    def total(key):
        return sum(job["counts"].get(key,0) for job in jobs)
    # The target-only counters cover taken unconditional transfers.
    # Conditional directions are graded separately in prediction_statistics.
    if total("bp_final_predictions") == total("bp_final_conditional")+total("bp_final_target_predictions"):
        result["nonconditional_target_misses"] = total("bp_final_target_predictions")-total("bp_final_target_correct")
        result["conditional_target_only"] = (total("bp_final_direction_correct")+
                                             total("bp_final_target_correct")-total("bp_final_correct"))
        assert result["conditional_target_only"] >= 0
    if total("sc_reached"):
        result["sc_unchanged_reached"] = total("sc_reached")-total("sc_accepted")
    if "__mshare24" in jobs[0]["profile"] and total("sc_stage_bypasses"):
        reads, rem = divmod(total("sc_physical_reads"),6)
        assert rem == 0 and reads >= total("sc_stage_bypasses")
        result["sc_long_responses"] = reads-total("sc_stage_bypasses")
    return result


def compare(info, jobs, refs, costs, tables):
    """Pair one treatment with the same named calls even for a restricted screen."""
    row = dict(info, **measured(jobs), warmup=sum(r["warmup"] for r in jobs))
    for ref, (name, baseline) in refs.items():
        ratio, dc, dm = relative(jobs, baseline)
        diffs = diff(row, totals(baseline))
        assert (dc, dm) == (diffs["cycles"], diffs["misses"])
        diffs["bits"] = row["bits"]-costs[name]["implementation_bits"]
        row.update({ref+"_"+k:v for k,v in diffs.items()})
        changes = [diff(a,b) for a,b in zip(jobs, baseline)]
        extremes = {}
        for k in METRICS:
            for label, choose in (("best", min), ("worst", max)):
                i = choose(range(len(jobs)), key=lambda j:changes[j][k])
                extremes[label+"_"+k] = changes[i][k]
                extremes[label+"_"+k+"_work"] = jobs[i]["name"]
        tables["comparisons"].append(dict(info, reference=ref, compared_with=name,
            break_even_clock=1/ratio, **diffs, **extremes, **secondary(jobs, baseline)))
        if ref == "base":
            row.update(extremes, break_even_clock=1/ratio, **secondary(jobs, baseline))
            row["direct_miss_delta"] = row.get("sc_harmed", 0)-row.get("sc_fixed", 0)
            row["trajectory_delta"] = dm-row["direct_miss_delta"]
        if len(jobs) < 2:
            continue
        names = {a["name"] for a in jobs}
        omissions = [(a["name"],) for a in jobs]
        if {"cubic", "sglib-combined"} < names:
            omissions.append(("cubic", "sglib-combined"))
        for omit in omissions:
            x = totals(r for r in jobs if r["name"] not in omit)
            y = totals(r for r in baseline if r["name"] not in omit)
            tables["sensitivity"].append(dict(info, reference=ref, omit="+".join(omit), **x,
                ipc=x["n"]/x["cycles"], mpki=1000*x["misses"]/x["n"],
                delta_cycles=x["cycles"]-y["cycles"], delta_misses=x["misses"]-y["misses"],
                ipc_pct=100*(y["cycles"]/x["cycles"]-1)))
    for i, job in enumerate(jobs):
        detail = dict(info, work=job["name"], warmup=job["warmup"], warmup_cycles=job["warmup_cycles"],
                      overhang=job["boundary_overhang"], **measured([job]))
        for ref, (_, baseline) in refs.items():
            detail.update({ref+"_"+k:v for k,v in diff(job, baseline[i]).items()})
        if "base" in refs:
            direct = detail.get("sc_harmed", 0)-detail.get("sc_fixed", 0)
            detail.update(direct_miss_delta=direct, trajectory_delta=detail["base_misses"]-direct)
        tables["calls"].append(detail)
    return row


def algorithm(spec):
    sc = dict(spec["config"]["frontend"]["tage"].get("corrector") or {})
    meta = sc.pop("metadata", {})
    return digest((sc, meta.get("rule", "score"), meta.get("delay", 0), meta.get("wiring","parity"))), meta


def fractions(row, refs):
    """A nonpositive reference gain has no retention denominator."""
    if "base" not in refs:
        return
    base = totals(refs["base"][1])
    for role in ("live", "matched"):
        if role not in refs:
            continue
        ref = totals(refs[role][1])
        row[role+"_profile"] = refs[role][0]
        for k in METRICS:
            gain = base[k]-ref[k]
            row[role+"_retained_"+k] = (base[k]-row[k])/gain if gain > 0 else ""


def join(specs, panels, calls, tables, protected):
    costs = hardware(specs, tables)
    live = {}
    for (seed, name), s in specs.items():
        key, meta = algorithm(s)
        if name in LIVE.values():
            live[seed, parent(name), key] = name
        elif meta.get("mode") == "live":
            live.setdefault((seed, parent(name), key), name)
    for (stage, seed, works, name), label in sorted(panels.items()):
        p = parent(name)
        if p not in costs or name not in costs:
            tables["excluded"].append(dict(label=label, profile=name, reason="missing plain design"))
            continue
        key, meta = algorithm(specs[seed, name])
        mode = meta.get("mode", "")
        jobs = [calls[stage, seed, name, w] for w in works]
        c, base = costs[name], costs[p]
        assert all(r["implementation"] == c["implementation_bits"] for r in jobs)
        whole = stage == "whole" and len(works) == 13
        cohort = "whole" if whole else stage+"-"+"+".join(works)
        info = dict(stage=stage, cohort=cohort, label=label, seed=seed, profile=name, parent=p,
                    workloads=len(works), mode=mode, depth=meta.get("depth", ""), rule=meta.get("rule", "score"),
                    service_delay=meta.get("delay",0),
                    protected=(name in protected if protected else mode in ("refresh", "kill", "age")),
                    bits=c["implementation_bits"], delta=c["implementation_bits"]-base["implementation_bits"],
                    added_sram=c["sram_bits"]-base["sram_bits"], added_rf=c["rf"]-base["rf"],
                    added_flops=c["flops"]-base["flops"], transport=c["sc_transport"])
        info["added_registers"] = info["added_flops"]+info["added_rf"]
        assert info["added_registers"]+info["added_sram"] == info["delta"]
        candidates = dict(FULL, base=p)
        if p in PAIR:
            candidates.update(cross=NEXT[p], live=LIVE[p], direct=LIVE[p]+"__zglobal2",
                              matched=live.get((seed,p,key)))
        refs = {}
        for role, other in candidates.items():
            if other in costs and all((stage,seed,other,w) in calls for w in works):
                refs[role] = other, [calls[stage, seed, other, w] for w in works]
        row = compare(info, jobs, refs, costs, tables)
        fractions(row, refs)
        if mode and mode != "live":
            for event in ("hits", "useful", "stale", "incorrect"):
                n = row.get("sc_meta_operands", 0)
                row[event+"_pct"] = 100*row.get("sc_meta_"+event, 0)/n if n else ""
            tables["depth"].append(dict(info, **{k:v for k,v in row.items() if k.startswith("sc_meta_")
                or k in ("n", "cycles", "misses", "mpki", "ipc", "hits_pct", "stale_pct", "incorrect_pct",
                         "useful_pct", "sc_writes", "sc_fixed", "sc_harmed", "base_cycles", "base_misses")}))
        tables["whole" if whole else "windows"].append(row)


def targets(tables):
    """Require every paired seed on the same 13-call cohort, checking each count with integer ceilings."""
    groups = defaultdict(dict)
    for r in tables["whole"]:
        groups[r["profile"]][r["seed"]] = r
    for seed in SEEDS:
        for scope in ("all", *PAIR):
            by_name = {name:g[seed] for name,g in groups.items() if seed in g
                       and (scope == "all" or g[seed]["parent"] == scope)}
            for view in ("bits", "added_registers"):
                if scope == "all" and view != "bits":
                    continue
                points = {p:(r[view],r["cycles"],r["misses"]) for p,r in by_name.items()}
                for name in sorted(frontier(points), key=lambda x:(points[x],x)):
                    x, c, m = points[name]
                    tables["frontier"].append(dict(scope=scope, seed=seed, profile=name, view=view, cost=x,
                        cycles=c, misses=m, integrated_bits=by_name[name]["bits"]))
    for p in PAIR:
        base = groups[p]
        profiles = [g for g in groups.values() if all(s in g for s in SEEDS) and g[42]["parent"] == p
                    and g[42]["mode"] not in ("", "live")]
        for pct in (50, 75, 90, 95, 100):
            for ref in ("live", "matched"):
                def retains(g):
                    if any(s not in base or not g[s].get(ref+"_profile") for s in SEEDS):
                        return False
                    for s in SEEDS:
                        reference = groups[g[s][ref+"_profile"]].get(s)
                        if not reference or any(g[s][k] > needed(base[s][k], reference[k], pct) for k in METRICS):
                            return False
                    return True
                options = [g for g in profiles if retains(g)]
                for group in ("all metadata", "protected"):
                    fits = [g for g in options if group == "all metadata" or g[42]["protected"]]
                    for key in ("delta", "added_registers"):
                        out = dict(parent=p, percent=pct, reference=ref, scope=group, minimize=key,
                                   profiles_tested=len(profiles), passing=len(fits))
                        if fits:
                            g = min(fits, key=lambda a:(a[42][key], a[42]["delta"],
                                    max(a[s]["base_cycles"] for s in SEEDS), a[42]["profile"]))
                            out.update({k:g[42][k] for k in ("profile","delta","bits","added_registers",ref+"_profile")})
                            for s in SEEDS:
                                out[f"cycles_{s}"] = g[s]["cycles"]
                                out[f"misses_{s}"] = g[s]["misses"]
                        tables["retention"].append(out)
        for s in SEEDS:
            if s not in base or s not in groups[LIVE[p]]:
                continue
            ref = groups[LIVE[p]][s]
            for pct in (50, 75, 90, 95, 100):
                tables["thresholds"].append(dict(parent=p, seed=s, percent=pct,
                    undefined=",".join(k for k in METRICS if base[s][k] <= ref[k]),
                    **{k:needed(base[s][k],ref[k],pct) for k in METRICS}))


def plot(root, depth):
    """Show the same paired set of calls on both axes, keeping tuning screens separate."""
    panels = defaultdict(lambda: defaultdict(dict))
    for r in depth:
        if r["seed"] != 42 or not isinstance(r["depth"], int) or r["rule"] != "score":
            continue
        if r["profile"] != LIVE.get(r["parent"], "")+"__z"+r["mode"]+str(r["depth"]):
            continue
        panels[r["cohort"]][r["parent"], r["mode"]][r["depth"]] = r
    pairs = {k:g for k,g in panels.items() if all(len(g[p,"global"]) >= 2 for p in PAIR)}
    if not pairs:
        return
    os.environ.setdefault("MPLCONFIGDIR", str(root/"mpl"))
    from matplotlib import use
    use("Agg")
    from matplotlib import pyplot as plt
    cohort = max(pairs, key=lambda k:(k == "whole", len(pairs[k][PAIR[0],"global"])))
    series = pairs[cohort]
    ticks = sorted({x for group in series.values() for x in group})
    quantities = (("cycles","Cycles"), ("mpki","Conditional MPKI"), ("incorrect_pct","Stale after forwarding (%)"),
                  ("added_registers","Additional register bits"))
    fig, axes = plt.subplots(2, 4, figsize=(15, 6.3), sharex=True)
    modes = sorted({m for p,m in series if len(series[p,m]) > 1})
    for i,p in enumerate(PAIR):
        for j,(k,title) in enumerate(quantities):
            ax = axes[i,j]
            ax.spines[["top","right"]].set_visible(False)
            ax.grid(axis="y", linewidth=.6, alpha=.3)
            ax.ticklabel_format(axis="y", style="plain", useOffset=False)
            if i == 0:
                ax.set_title(title)
            if j == 0:
                ax.set_ylabel(f"{i+1}/4 signed Exit", fontweight="bold")
            for index,m in enumerate(modes):
                points = [(ticks.index(x),r[k]) for x,r in sorted(series[p,m].items()) if r[k] != ""]
                if points:
                    ax.plot(*zip(*points), color=f"C{index%10}", marker="o", ms=4, label=m)
            ax.set_xticks(range(len(ticks)), ticks)
    fig.suptitle(f"Recent writes per buffer  ·  Seed 42  ·  {cohort}", fontweight="bold")
    handles = {line.get_label():line for ax in axes[:,0] for line in ax.get_lines()}
    fig.legend(handles.values(), handles, ncol=len(handles), loc="lower center", frameon=False)
    fig.tight_layout(rect=(0,.06,1,1))
    fig.savefig(root/"depth.part.svg", format="svg")
    plt.close(fig)
    (root/"depth.part.svg").replace(root/"depth.svg")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--exclude", nargs="+", default=[], help="Superseded batch names")
    parser.add_argument("--protected", nargs="+", default=[], help="Override the list of freshness-guarded profiles")
    parser.add_argument("--no-plot", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Assertions are required for input checks")
    tables = defaultdict(list)
    specs, panels, calls = load(args.root, tables, args.exclude)
    join(specs, panels, calls, tables, args.protected)
    targets(tables)
    for key in ("manifest", "resources", "costs", "fields", "calls", "whole", "windows", "comparisons",
                "sensitivity", "frontier", "depth", "retention", "thresholds", "excluded"):
        write_rows(args.root/(key+".csv"), tables[key])
    if not args.no_plot:
        plot(args.root, tables["depth"])
    print(len(tables["manifest"]), "calls,", len(tables["whole"]), "whole rows,",
          len(tables["windows"]), "screens,", len(tables["excluded"]), "missing/excluded")


if __name__ == "__main__":
    main()
