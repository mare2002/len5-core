"""Rebuild the native comparison from completed native_study checkpoints."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
from random import Random
from statistics import geometric_mean

from .native_study import ROOT, design
from .positive_saved import load, BLOCK

DOC = Path(__file__).resolve().parents[2]/"private/python/system_level"
FINAL = ("full","edge","dual","dual_fast","dual_live")
SUITES = ("controls","targets","phase","iteration","live","refine","refine_cold","longer","validation")
DETAIL = ("bim_reads bim_writes tag_reads requests correct_exit taken all_nt truncated first_pc no_snapshot "
          "no_snapshot_miss C-4 C-3 C-2 C-1 C0 C1 C2 C3 C4 C5 C6 C7 U0 U1 U2 U3").split()
BANK = ("allocations evictions lifetimes lifetime_sum reused installs_observed hits aliases writes "
        "helpful harmful providers graded correct occupied capacity").split()
COUNTS = ("bp_cond_instructions bp_cond_misses_taken bp_cond_misses_nt bp_l0_predictions bp_l0_correct "
          "bp_l1_predictions bp_l1_correct bp_l0_direction_correct bp_l1_direction_correct "
          "fe_redirects:l1 fe_redirects:final fe_redirects:backend btq_allocated btq_dropped_correct_path "
          "btq_dropped_wrong_path tage_training_operations tage_training_provider_updates exit_alt_updates "
          "tage_allocations tage_allocation_failures exit_no_candidate exit_skip_failed_clear "
          "tage_training_suppressed_allocations tage_training_suppressed_provider_updates "
          "tage_training_stale_at_insertion tage_training_unresolved_hazards tage_training_writes "
          "tage_training_aging_writes tage_training_incorrect_provider_writes tage_training_incorrect_allocation_writes "
          "tage_training_resolved_by_buffer tage_replacements exit_retargets exit_invalidations "
          "exit_forked exit_protected exit_silent compatible_extension compatible_promotion promotion_wrong promotion_graded "
          "live_changed_victim live_changed_cu live_changed_choice live_changed_provider live_changed_alternate "
          "live_tag_reads live_cu_reads live_bim_row_reads live_bim_updates bim_lost_updates "
          "bp_ring_checks:train bp_ring_mismatch:train bp_ring_overwritten:train "
          "bp_slot_bim_misses bp_slot_bim_helpful bp_slot_bim_harmful l0_btb_payload_writes l1_btb_payload_writes "
          "l0_btb_invalidations l1_btb_invalidations exit_suffix_error exit_suffix_correct_path").split()


def read(f):
    return json.loads(f.read_text())


def rows(root,label):
    folder = root/label
    plan = read(folder/"plan.json")
    if plan["stage"]=="synth":
        return
    assert not read(folder/"status.json")["failed"]
    for w in plan["work"]:
        for a in plan["profiles"]:
            yield read(folder/f"{w}.{a}.json")


def csv_write(path,data):
    with path.open("w") as f:
        writer=csv.DictWriter(f,fieldnames=data[0].keys())
        writer.writeheader()
        writer.writerows(data)


def percentage(n,d):
    return round(n*100/d,4) if d else None


storage = {}

def metrics(label,a,rs,ref,edge):
    cs,ds,banks=Counter(),Counter(),Counter()
    count=len(rs)
    for w,r in rs.items():
        for other in (ref,edge):
            x=other[w]
            assert (x["signature"],x["stream"],x["n"])==(r["signature"],r["stream"],r["n"])
        cs.update(r["counts"])
        ds.update(r["detail"])
        for b in r["banks"]:
            banks.update(b)
    total=lambda k:sum(r[k] for r in rs.values())
    normalized=lambda other:geometric_mean(other[w]["cycles"]/r["cycles"] for w,r in rs.items())
    ratio={w:ref[w]["cycles"]/r["cycles"] for w,r in rs.items()}
    worst=min(ratio,key=ratio.get)
    n,cycles,misses=total("n"),total("cycles"),total("misses")
    assert misses==cs["bp_cond_misses_taken"]+cs["bp_cond_misses_nt"]
    delay=sum(r["delay"]["total"] for r in rs.values())
    events=sum(r["delay"]["samples"] for r in rs.values())
    one=next(iter(rs.values()))
    diagnostic = label in ("pressure","bim_pressure","hotspots")
    if a not in storage:
        storage[a] = design(a,0)[1]["layout"]
    layout = storage[a]
    assert layout["total_bits"] == one["total"]
    return dict(stage=label,profile=a,work=next(iter(rs)) if count==1 else f"all-{count}",
                measured=n,cycles=cycles,ipc=geometric_mean(r["ipc"] for r in rs.values()),
                ipc_vs_control=normalized(ref),ipc_vs_edge=None if diagnostic else normalized(edge),
                ipc_vs_dual=normalized(edge) if diagnostic else None,misses=misses,mpki=1000*misses/n,
                sram=layout["sram_bits"],registers=layout["reg_bits"],outputs=layout["output_bits"],
                worst=worst,worst_ratio=ratio[worst],direction_bits=one["bits"],integrated_bits=one["total"],
                accuracy=percentage(cs["bp_cond_instructions"]-misses,cs["bp_cond_instructions"]),
                exit_accuracy=percentage(ds["correct_exit"],ds["requests"]),
                l0_accuracy=percentage(cs["bp_l0_correct"],cs["bp_l0_predictions"]),
                l1_accuracy=percentage(cs["bp_l1_correct"],cs["bp_l1_predictions"]),
                delay=round(delay/events,3) if events else 0,peak=max(r["delay"]["peak"] for r in rs.values()),
                mean_lifetime=round(banks["lifetime_sum"]/banks["lifetimes"],3) if banks["lifetimes"] else None,
                reused_pct=percentage(banks["reused"],banks["installs_observed"]),
                **{k:cs[k] for k in COUNTS},**{k:ds[k] for k in DETAIL},**{"bank_"+k:banks[k] for k in BANK})


def generate(root,doc):
    doc.mkdir(exist_ok=True,parents=True)
    lines=[]
    def table(header,body):
        lines.extend(["| "+" | ".join(header)+" |","|"+"|".join(["---"]*len(header))+"|"])
        lines.extend("| "+" | ".join(map(str,r))+" |" for r in body)
        lines.append("")
    aggregate,detail,bank_rows=[],[],[]
    all_runs={}
    def compare(label,entries):
        designs={}
        for r in entries:
            w,a=r["name"],r["profile"]
            designs.setdefault(a,{})[w]=r
            if a in ("full","edge"):
                all_runs[label,a]=designs[a]
        if label=="iteration":
            # Free and adaptive were rerun after qualifying the optional operand forward.
            for a in ("free","adaptive"):
                designs[a]={r["name"]:r for r in rows(root,"refine") if r["profile"]==a}
        origin={"targets":"controls","iteration":"phase","refine":"phase","live":"controls"}.get(label,label)
        ref=all_runs[origin,"full"]
        edge=all_runs[origin,"edge"]
        results=[]
        for a,rs in designs.items():
            assert rs.keys()==ref.keys()
            for w,r in rs.items():
                detail.append(metrics(label,a,{w:r},ref,edge))
                for b in r["banks"]:
                    bank_rows.append(dict(stage=label,profile=a,work=w,bank=b["bank"],history=b["history"],
                                          **{k:b.get(k,0) for k in BANK}))
            result=metrics(label,a,rs,ref,edge)
            results.append(result)
            aggregate.append(result)
            if label=="whole":
                for drop in ({"nsichneu"},{"cubic","sglib-combined"}):
                    reduced={w:r for w,r in rs.items() if w not in drop}
                    aggregate.append(metrics("without_"+"_".join(sorted(drop)),a,reduced,ref,edge))
        return results,designs

    def summary(results):
        table(["Profile","Bits dir / total","IPC","vs full","vs Edge","Cycles","Misses","MPKI","Acc %","Exit %","L0 %","L1 %","Tag writes","Suppressed P / A","Worst vs full"],
              [[r["profile"],f"{r['direction_bits']} / {r['integrated_bits']}",f"{r['ipc']:.5f}",
                f"{r['ipc_vs_control']:.5f}",f"{r['ipc_vs_edge']:.5f}",r["cycles"],r["misses"],f"{r['mpki']:.3f}",
                r["accuracy"],r["exit_accuracy"],r["l0_accuracy"],r["l1_accuracy"],r["tage_training_writes"],
                f"{r['tage_training_suppressed_provider_updates']} / {r['tage_training_suppressed_allocations']}",
                f"{r['worst']} {r['worst_ratio']-1:+.2%}"] for r in results])

    lines.extend(["# LEN5 native measurements","",
        "All primary comparisons use the original depths 128/128/256/256/128/128, history 2/4/8/16/32/64, tags 7/7/8/8/9/9, "
        "2,048 independent two-bit BIM lanes, three-bit confidence, two-bit usefulness per tag and one-cycle direction latency. "
        "Only the named historical controls folded and historical_pair change PC indexing. Each table uses equal workload weights for IPC "
        "and normalized IPC, and pooled conditional misses per thousand measured instructions. L0/L1 accuracy is correct successor on measured CFIs. "
        "Exit counts refer to deciding observed conditional sequences, including truncated errors. P and A denote provider and allocation. "
        "The [main report](NATIVE_RESEARCH.md) explains how to interpret the comparisons.",""])
    for label in SUITES:
        results,designs=compare(label,rows(root,label))
        lines.extend([f"## {label}",""])
        summary(results)
    replay=[]
    lines.extend(["## Predictor-only replay","","Every row covers 18,000 instructions on the six development slices after scrub. Delay is in requests. No IPC is inferred.",""])
    for label in ("methods","latency0","latency4","latency12"):
        data={}
        for r in rows(root,label):
            data.setdefault(r["profile"],Counter()).update(r["counts"])
        lines.extend([f"### {label}",""])
        body=[]
        for a,c in sorted(data.items(),key=lambda x:x[1]["miss"]):
            assert c["seen"]==next(iter(data.values()))["seen"]
            body.append([a,c["miss"],c["miss_t"],c["truncated"],c["tage_allocations"],c["exit_retargets"],
                         c["tage_training_writes"],c["btq_dropped_correct_path"]])
            replay.append(dict(label=label,profile=a,**{k:c[k] for k in ("seen","miss","miss_t","truncated",*COUNTS)}))
        table(["Profile","Misses","Missed T","Truncated","Alloc","Retarget","Writes","Dropped"],body)
    csv_write(root/"replay.csv",replay)
    lines.extend(["## Complete timed calls",""])
    results,designs=compare("whole",(r for label in ("reference","native_reference","candidates") for r in rows(root,label)))
    assert tuple(designs)==FINAL and len(designs["full"])==13
    summary(results)
    for kind in ("without_nsichneu","without_cubic_sglib-combined"):
        lines.extend([f"### {kind}",""])
        summary([r for r in aggregate if r["stage"]==kind])
    lines.extend(["### Each cell shows measured IPC, MPKI and cycles",""])
    table(["Benchmark","N",*FINAL],[[w,designs["full"][w]["n"],
        *[f"{x['ipc']:.4f} / {x['mpki']:.3f} / {x['cycles']}" for x in (designs[a][w] for a in FINAL)]]
        for w in sorted(designs["full"])])
    archive,n=load()
    checks=[]
    for w,r in designs["full"].items():
        old=archive[BLOCK,"Full"][w]
        checks.append([w,r["n"],r["cycles"]-old["cycles"],r["misses"]-old["counts"].get("bp_measured_mispredictions:conditional",0)])
        assert r["n"]==old["committed"] and r["counts"]["bp_cond_instructions"]==old["counts"]["bp_cond_instructions"]
    lines.extend([f"### Independent archive check across {n} indexed results",""])
    table(["Workload","Measured","Cycle delta vs archived full","Miss delta vs archived full"],checks)
    lines.extend(["## Follow-up after the frozen comparison","",
                  "Dual with a second way on the last two tables was selected after inspecting the full calls. The following results are exploratory.",""])
    tail=[r for label in ("hotspots","tail_check") for r in rows(root,label) if r["profile"]=="dual_tail"]
    for a in ("full","edge"):
        all_runs["post",a]=designs[a]
    post,variants=compare("post",tail)
    summary(post)
    tail=variants["dual_tail"]
    assert tail.keys()==designs["full"].keys()
    table(["Workload","IPC","vs full","MPKI","Misses","Cycles","Δ cycles vs full"],
          [[w,round(r["ipc"],5),round(designs["full"][w]["cycles"]/r["cycles"],5),
            round(r["mpki"],3),r["misses"],r["cycles"],r["cycles"]-designs["full"][w]["cycles"]]
           for w,r in sorted(tail.items())])
    for drop in ({"nsichneu"},{"cubic","sglib-combined"},{"nsichneu","aha-mont64"}):
        reduced={w:r for w,r in tail.items() if w not in drop}
        aggregate.append(metrics("without_"+"_".join(sorted(drop)),"dual_tail",reduced,designs["full"],designs["edge"]))
    lines.extend(["### Sensitivity of normalized IPC","",
                  "Wins, ties and losses are relative to the complete full TAGE call. Leave-one-out drops one entire workload. "
                  "The last column resamples 13 workload ratios with replacement 10,000 times with Python Random(42). "
                  "The central 95% range is descriptive sensitivity to the mix, not a timing confidence interval.",""])
    sensitivity=[]
    for name,group in list(designs.items()) + [("dual_tail", tail)]:
        ratios=[designs["full"][w]["cycles"]/r["cycles"] for w,r in group.items()]
        loo=[geometric_mean(ratios[:i]+ratios[i+1:]) for i in range(len(ratios))]
        rng=Random(42)
        sample=sorted(geometric_mean(rng.choices(ratios,k=13)) for _ in range(10000))
        sensitivity.append([name,sum(x>1 for x in ratios),ratios.count(1),sum(x<1 for x in ratios),
                            f"{min(loo):.5f} to {max(loo):.5f}",f"{sample[249]:.5f} to {sample[9749]:.5f}"])
    table(["Profile","Wins","Ties","Losses","Leave one out","Resampled range"],sensitivity)

    for label,reference in (("tail_late","validation"),("secondary_train","phase"),("secondary_late","validation")):
        if not (root/label/"status.json").exists():
            continue
        for a in ("full","edge"):
            all_runs[label,a]=all_runs[reference,a]
        results,_=compare(label,rows(root,label))
        lines.extend([f"### {label}",""])
        summary(results)
    for label in ("pressure","bim_pressure","hotspots"):
        if not (root/label/"status.json").exists():
            continue
        extra=list(rows(root,label))
        names={r["name"] for r in extra}
        base = ("reference","native_reference","candidates") if label=="hotspots" else ("pressure",)
        refs = [r for folder in base for r in rows(root,folder)
                if r["profile"] in ("full","dual") and r["name"] in names]
        # Use the matched single-way dual reference for the second ratio in this section.
        all_runs[label,"full"]={r["name"]:r for r in refs if r["profile"]=="full"}
        all_runs[label,"edge"]={r["name"]:r for r in refs if r["profile"]=="dual"}
        results, selected=compare(label,extra)
        lines.extend([f"## {label} · exploratory","",
                      "The second ratio in this section and the corresponding CSV rows uses Dual, the matched one-way baseline.",""])
        table(["Policy","Bits","vs full","vs Dual","Cubic cycles / misses","Sglib cycles / misses","Tag writes"],
              [[r["profile"],r["integrated_bits"],round(r["ipc_vs_control"],5),round(r["ipc_vs_dual"],5),
                *[str(selected[r["profile"]][w]["cycles"])+" / "+str(selected[r["profile"]][w]["misses"])
                  for w in ("cubic","sglib-combined")],r["tage_training_writes"]] for r in results])

    synth=root/"synthetic"
    lines.extend(["## Synthetic sequences","","Misses per 64 requests, including startup. Y delays service by eight requests.",""])
    choices=read(synth/"plan.json")["profiles"]
    from .native_study import CASES
    table(["Case",*choices], [[c,*[read(synth/f"{c}.{a}.json")["counts"].get("miss",0) for a in choices]] for c in CASES])
    for case,policy,first,last in (("AF","edge",1,6),("AF","dual",1,7),("T","dual",15,21),
                                   ("O","dual",4,9),("J","free",3,9),("Y","minimal",10,16),
                                   ("AG","dual",1,5),("AH","dual",1,6)):
        lines.extend([f"### {case} · {policy}","",
                      "Address shows provider row and tag, or the candidate when no provider hit. P is the provider, Alt and Win use physical slots. "
                      "F means no taken conditional, a dash means absent. State is slot, signed C, U. The victim and new install are observed at service.",""])
        entries=[]
        for r in read(synth/f"{case}.{policy}.json")["log"][first-1:last]:
            bank=r["provider"]
            if bank is None and r.get("candidate"):
                bank=r["candidate"][0]
            value=lambda z: "F" if z is None else str(z)
            entries.append([r["i"],r["pc"],r["h"],r["addresses"][bank] if bank is not None else "-",
                            r["provider"] if r["provider"] is not None else "BIM",value(r["alt"]),value(r["winner"]),
                            " ".join(str(k)+("T" if v else "N") for k,v in r["observed"]),
                            r["before"] or "-",r["after"] or "-",r.get("victim") if r.get("replaced") else "-",
                            r.get("allocation","-"),int(r.get("stale",False)),int(r["miss"])])
        table(["n","PC","H","Addr","P","Alt","Win","Observed","Before","After","Evicted","Installed","Killed","Miss"],entries)

    csv_write(root/"aggregate.csv",aggregate)
    csv_write(root/"workloads.csv",detail)
    csv_write(root/"banks.csv",bank_rows)
    (doc/"NATIVE_RESULTS.md").write_text("\n".join(lines)+"\n")
    runs=[]
    for folder in sorted(root.glob("*/plan.json")):
        path=folder.parent
        plan=read(folder)
        if plan["stage"]=="synth":
            continue
        if not (path/"status.json").exists():
            runs.append(dict(label=path.name,**plan,status="incomplete"))
            continue
        records=list(rows(root,path.name))
        runs.append(dict(label=path.name,**plan,**read(path/"status.json"),
                         peak_worker_kib=max(r["rss_kib"] for r in records),
                         worker_seconds=round(sum(r["seconds"] for r in records),3)))
    (root/"runs.json").write_text(json.dumps(runs,indent=2))
    plot(doc,detail,aggregate)


def plot(doc,detail,aggregate):
    import matplotlib
    matplotlib.use("Agg")
    matplotlib.rcParams["svg.hashsalt"]="LEN5"
    import matplotlib.pyplot as plt
    from matplotlib.ticker import PercentFormatter

    fig, (left,right) = plt.subplots(1,2, figsize=(12,5.7), layout="constrained")
    colors={"dual_tail":"#007364","dual":"#2662a2","edge":"#9a5337","dual_live":"#745295",
            "full":"#212b33","dual_fast":"#b66075"}
    rows=[r for r in detail if r["stage"] in ("whole","post")]
    names=sorted(r["work"] for r in rows if r["profile"]=="full")
    for a,marker in (("edge","."),("dual","s"),("dual_tail","D")):
        values={r["work"]:r["ipc_vs_control"]-1 for r in rows if r["profile"]==a}
        left.scatter([values[n] for n in names],names,s=43,color=colors[a],marker=marker,label=a,zorder=3)
    left.axvline(0,color="#333333",linewidth=1)
    left.xaxis.set_major_formatter(PercentFormatter(1))
    left.set_xlabel("IPC change vs full TAGE")
    left.set_title("Complete timed calls",loc="left",weight="bold")
    left.legend(ncols=3,loc="lower left",bbox_to_anchor=(0,1.07),frameon=False)
    for r in aggregate:
        if r["stage"] not in ("whole","post"):
            continue
        a=r["profile"]
        x,y=r["integrated_bits"]/1000,r["mpki"]
        right.scatter(x,y,color=colors[a],s=64)
        offset={"dual":(10,12),"dual_fast":(20,-12),"dual_live":(-12,-27),"full":(-23,12)}.get(a,(10,0))
        right.annotate(a,(x,y),xytext=offset,textcoords="offset points",color=colors[a],
                       arrowprops=dict(arrowstyle="-",color=colors[a],lw=.7))
    right.set(xlabel="Integrated storage (thousands of bits)", ylabel="Pooled conditional MPKI",xlim=(51,165),ylim=(8.5,13.2))
    right.set_title("Training and storage trade-off",loc="left",weight="bold")
    for ax in (left,right):
        ax.grid(color="#e1e5e9",lw=.7)
        ax.spines[["top","right"]].set_visible(False)
        ax.set_axisbelow(True)
    fig.savefig(doc/"NATIVE_COMPARISON.svg",bbox_inches="tight",metadata={"Date":None})
    plt.close(fig)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=ROOT)
    parser.add_argument("--doc",type=Path,default=DOC)
    args=parser.parse_args()
    generate(args.out,args.doc)
