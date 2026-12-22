"""Audit matched streams and build the pooled LEN5 SC tables. Never estimates IPC from replay."""
import argparse
import csv
from collections import Counter, defaultdict
from copy import deepcopy
from io import StringIO
from math import prod
from pathlib import Path

from .sc_study import ROOT, atomic, read, digest
from .predictor_hardware import exit_ways


def write_rows(path, data):
    buf = StringIO()
    keys = dict.fromkeys(k for row in data for k in row)
    writer = csv.DictWriter(buf, fieldnames=list(keys), lineterminator="\n")
    writer.writeheader()
    writer.writerows(data)
    atomic(path, buf.getvalue())


def ledger(s):
    layout = s["layout"]
    mem = layout["memories"]
    g = layout["groups"]
    t = s["config"]["frontend"]["tage"]
    sc = t.get("corrector") or {}
    regarray = sum(m["array_bits"] for k,m in mem.items()
                   if m["group"]=="direction" and not m["sram"]
                   and (k.endswith("_live") or k in ("bim","bim_hysteresis")))
    weights = 0
    if "minimal" in sc:
        weights=sum(m["array_bits"] for k,m in mem.items() if k.startswith("sc") and k.endswith(("_live","_weights")))
    elif sc.get("history"):
        rows = sc["rows"]
        n = sum(rows) if isinstance(rows,list) else rows*len(sc["history"])
        width = sc.get("lanes",8) if sc.get("unit","lanes")=="lanes" else 1
        weights = n*width*sc.get("bits",5)*(2 if sc.get("partition")=="sign" else 1)
        if "selector" in sc:
            from .selection_rules import CONTEXT_ROWS, fields
            rule = sc["selector"]
            weights = (n*rule.get("columns",1) + CONTEXT_ROWS[rule.get("context","none")])*fields(rule)*sc["bits"]
            weights += mem.get("sc_reliability_live",{}).get("array_bits",0)
    groups = {k:sum(v.values()) for k,v in g.items()}
    controls = sum(mem.get(k,{}).get("array_bits",0) for k in ("sc_adapter","sc_trust"))
    logical = g["direction"]["sram_bits"]+regarray+controls
    assert logical == s["bits"], (logical,s["bits"])
    total = layout["total_bits"]
    assert sum(groups.values())==total==s["total"]
    f = s["config"]["frontend"]
    b = s["btq"]
    bim = f["bim"]["entries"]*(5 if t["exit_tage_hysteresis"]==4 else 8)//4
    local = mem.get("sc_local_live",{}).get("array_bits",0)
    cursors = 0
    if (t.get("experiment") or {}).get("victim")=="pointer":
        cursors = sum(rows*(w-1).bit_length() for rows,w in zip(s["geometry"][0],exit_ways(t)))
    tagged = logical-bim-weights-local-controls-cursors
    padding = sum((max(m["depth"],32)*((m["word_bits"]+7)//8)*8-m["depth"]*m["word_bits"])*m["instances"]
                  for m in mem.values() if m["sram"] and m["group"]=="direction")
    # Linear array proxies. Each b-bit row read costs b*(n-1) 2:1 muxes
    # in a flat binary tree. RF prediction and service use distinct read trees.
    muxes = sum((m["depth"]-1)*m["word_bits"]*m["instances"] for k,m in mem.items()
                if not m["sram"] and (k.endswith("_live") or k in ("bim","bim_hysteresis")))
    def word(m):
        return m["word_bits"]*m["instances"]
    selected = sum(word(m) for k,m in mem.items() if m["group"]=="direction" and
                   (m["sram"] or k.endswith("_live") or k in ("bim","bim_hysteresis")))
    # Include all SRAM output latches, live registers, bypasses and ring in the direction subtotal.
    family="C" if f["bim"]["entries"]!=2048 else "B" if t["single_table"] else "A"
    # Price the launch-edge comparison before synchronous way selection as a
    # separate implementation sensitivity, preserving the archived ledger.
    visibility=(t.get("training") or {}).get("visibility","snapshot")
    collision=0
    if t["record_mode"]=="exit_packed" and visibility not in ("strict","context"):
        collision=sum(2+(w-1).bit_length() for w in exit_ways(t))
    held=8-mem["sc_old_allow"]["array_bits"] if "sc_old_allow" in mem else 0
    held+=8 if sc.get("adaptive") and "sc_gate_at_read" not in mem else 0
    if "selector" in sc:
        late=CONTEXT_ROWS[rule.get("context","none")]
        if sc.get("storage")!="rf":
            held+=len(sc["history"])*(rule.get("columns",1).bit_length()+fields(rule)*sc["bits"])
        if late and fields(rule):
            held+=late.bit_length()+fields(rule)*sc["bits"]
        held+=6*int(bool(rule.get("calibrate")))+3*int(bool(rule.get("adaptive")))
    if sc.get("snoop"):
        columns=width*(2 if sc.get("partition")=="sign" else 1)
        held+=len(sc["history"])*(1+sc["bits"]+(columns-1).bit_length())
    return dict(family=s.get("family",family),rows="/".join(map(str,s["geometry"][0])),
                histories="/".join(map(str,s["geometry"][1])),tags="/".join(map(str,s["geometry"][2])),
                ways=t["exit_tage_ways"] if t["single_table"] else "8 columns",
                bim_bits=bim,tagged_bits=tagged,sc_array_bits=weights,sc_local_bits=local,
                sc_control_bits=controls,replacement_bits=cursors,direction_bits=logical,
                rf_mux2_two_reads=2*muxes,direction_word_bits=selected,direction_padding32x8=padding,
                direction_and_history_bits=groups["direction"]+groups["history"],integrated_bits=total,
                sram_bits=layout["sram_bits"],direction_sram_bits=g["direction"]["sram_bits"],
                direction_rf_bits=regarray,registers_other_bits=layout["reg_bits"]-regarray,
                sram_output_bits=layout["output_bits"],btq_slot=b["btq_selected_slot_bits"],
                btq_direction_pointer=b["btq_history_pointer_bits"],sc_transport=b.get("sc_training_bits",0),
                snapshot=b.get("record_snapshot_bits",0),fetch_start=b["request_slot_bits"],
                forward_bits=sum(m["array_bits"] for k,m in mem.items() if k.endswith("_forward")
                                 and m["group"]=="direction"),
                extra_latency=sc.get("extra_cycle",0),visibility=visibility,
                launch_collision_bits=collision,hold_reserve_bits=held,
                implementation_bits=total+collision+held,
                implementation_direction_history=groups["direction"]+groups["history"]+collision+held,
                **{k+"_bits":v for k,v in groups.items() if k!="direction"})


def score(rows):
    c,d,b = Counter(),Counter(),Counter()
    n = cycles = misses = delay = samples = 0
    for r in rows:
        n += r["n"]
        cycles += r["cycles"]
        misses += r["misses"]
        c.update(r["counts"])
        d.update(r["detail"])
        delay += r["delay"]["total"]
        samples += r["delay"]["samples"]
        for bank in r["banks"]:
            b.update(bank)
    assert misses==c["bp_cond_misses_taken"]+c["bp_cond_misses_nt"]
    assert c["sc_accepted"]==c["sc_fixed"]+c["sc_harmed"]
    assert c["sc_changed"]==sum(c[k] for k in ("sc_exit_rescue","sc_exit_damage",
                                                  "sc_exit_different_wrong","sc_inconclusive"))
    result = dict(n=n,cycles=cycles,misses=misses,ipc=n/cycles,mpki=1000*misses/n,
                  conditionals=c["bp_cond_instructions"],missed_taken=c["bp_cond_misses_taken"],
                  false_taken=c["bp_cond_misses_nt"],requests=d["requests"],truncated=d["truncated"],
                  cond_accuracy=1-misses/c["bp_cond_instructions"] if c["bp_cond_instructions"] else "",
                  exit_accuracy=d["correct_exit"]/d["requests"] if d["requests"] else "",
                  delay=delay/samples if samples else "",mean_residence=b["lifetime_sum"]/b["lifetimes"] if b["lifetimes"] else "",
                  installs=b["installs_observed"],reused=b["reused"],evictions=b["evictions"],
                  invalidations=b["invalidations"],aliases=b["aliases"],hits=b["hits"],
                  tag_reads=d["tag_reads"],bim_reads=d["bim_reads"],bim_writes=d["bim_writes"])
    if c["sc_reached"]:
        result["sc_boundary_excluded"]=c["bp_dir_predictions"]-c["sc_reached"]
    for stage in ("l0","l1","final"):
        observed=c[f"bp_{stage}_conditional"]
        result[stage+"_accuracy"]=c[f"bp_{stage}_direction_correct"]/observed if observed else ""
    for stage in ("l1","final","backend"):
        result[stage+"_redirects"]=c["fe_redirects:"+stage]
    for k in ("btq_dropped","btq_dropped_correct_path","btq_trained","tage_replacements","exit_no_candidate",
              "exit_skip_failed_clear","exit_retargets","exit_silent","exit_alt_updates","compatible_extension",
              "compatible_promotion","promotion_graded","promotion_wrong","exit_partial_updates","exit_forked",
              "exit_inhibited","exit_fork_spared","pressure_age_requested","exit_victim_rotations",
              "exit_blocked_allocations","exit_cut_credit","live_cu_reads","live_bim_updates","fe_history_repairs",
              "tage_age_deferred","tage_allocation_failures","live_tag_reads","live_bim_row_reads","exit_released"):
        result[k]=c[k]
    result["no_snapshot"]=d["no_snapshot"]
    result["no_snapshot_miss"]=d["no_snapshot_miss"]
    result["sc_extra_write_slots"]=c["sc_writes"]-c["sc_mask_joins"]
    for prefix in ("sc_","rf_","tage_training_","u_change:"):
        result.update({k:c[k] for k in sorted(c) if k.startswith(prefix)})
    result.update({k:d[k] for k in sorted(d) if k.startswith(("C","U"))})
    return result


def relative(rows, base):
    assert len(rows)==len(base)
    for x,y in zip(rows,base):
        assert all(x[k]==y[k] for k in ("seed","name","n","warmup","stream","signature")), x["profile"]
    cycles = sum(r["cycles"] for r in rows)
    old = sum(r["cycles"] for r in base)
    return old/cycles, cycles-old, sum(r["misses"]-q["misses"] for r,q in zip(rows,base))


def secondary(rows, base):
    ratios=[a["cycles"]/b["cycles"] for a,b in zip(base,rows)]
    worst=ratios.index(min(ratios))
    result=dict(geo_rel=prod(ratios)**(1/len(ratios)),worst=rows[worst]["name"],worst_rel=ratios[worst])
    if len(rows)>1:
        omit=[relative(rows[:i]+rows[i+1:],base[:i]+base[i+1:])[0] for i in range(len(rows))]
        result.update(loo_min=min(omit),loo_max=max(omit))
    return result


def frontier(points):
    def dominates(y,x):
        return all(a<=b for a,b in zip(y,x)) and any(a<b for a,b in zip(y,x))
    return {k for k,x in points.items() if not any(dominates(y,x) for y in points.values())}


def without_sc(s):
    f=deepcopy(s["config"]["frontend"])
    t=f["tage"]
    t.pop("corrector",None)
    exp=t.get("experiment") or {}
    # These interventions cannot occur with SC disabled. On signed exits
    # corrected-policy usefulness reduces exactly to the raw exact-exit rule.
    exp.pop("rescue",None)
    exp.pop("feedback",None)
    if exp.get("reread")=="both":
        exp["reread"]="tag"
    elif exp.get("reread") in ("error","idle","wait"):
        exp.pop("reread")
    if exp.get("fork")=="rescue":
        exp.pop("fork")
    if exp.get("u")=="policy":
        if t["record_mode"]=="standard":
            exp.pop("u")
        else:
            exp["u"]="exact"
    if not exp:
        t.pop("experiment",None)
    return digest(f)



def collect(root, rejected=None):
    """Reject stale checkpoints, mismatched streams and duplicate results at a paired point."""
    matrix=defaultdict(dict)
    bank_rows=[]
    replay_rows=[]
    host=[]
    for plan_file in sorted(root.glob("*/plan.json")):
        folder=plan_file.parent
        tag=folder.name
        plan=read(plan_file)
        fp=digest(plan)
        status=read(folder/"status.json")
        specs=read(folder/"designs.json")
        seed,stage=plan["seed"],plan["stage"]
        omitted=set((rejected or {}).get(tag,()))
        if omitted:
            assert stage!="whole" and omitted < set(plan["windows"])
            assert not any((folder/f"{w}.{p}.json").exists() for w in omitted for p in plan["profiles"])
        index=(stage,seed,tuple(sorted(set(plan["windows"])-omitted)))
        cpu=seconds=peak=0
        complete=0
        finished=0
        for name in plan["profiles"]:
            s=specs[name]
            assert digest(s)==plan["designs"][name]
            jobs=[]
            for work in index[2]:
                path=folder/f"{work}.{name}.json"
                if not path.exists():
                    continue
                row=read(path)
                assert row["fingerprint"]==digest((fp,work,name))
                assert (row["name"],row["profile"],row["seed"])==(work,name,seed)
                complete+=1
                cpu+=row["cpu"]
                seconds+=row["seconds"]
                peak=max(peak,row["rss_kib"])
                if plan["mode"]!="cycle":
                    replay_rows.append(dict(label=tag,seed=seed,work=work,profile=name,delay=plan["mode"],**row["counts"]))
                    continue
                assert [row["warmup"],row["n"]]==plan["windows"][work][1:]
                assert row["bits"]==s["bits"] and row["total"]==s["total"]
                jobs.append(row)
                for bank in row["banks"]:
                    bank_rows.append(dict(label=tag,seed=seed,work=work,profile=name,**bank))
            if len(jobs)!=len(index[2]):
                continue
            finished+=1
            if name in matrix[index]:
                previous=matrix[index][name][2]
                assert relative(jobs,previous)==(1,0,0)
                assert [(r["cycles"],r["misses"]) for r in jobs]==[(r["cycles"],r["misses"]) for r in previous]
                continue
            matrix[index][name]=(tag,s,jobs)
        host.append(dict(label=tag,seed=seed,mode=plan["mode"],stage=stage,start=status["start"],now=status["now"],
                         elapsed=status["seconds"],calls=complete,profiles=finished,remaining=len(status["remaining"]),
                         failures=len(status["failures"]),cpu=cpu,job_seconds=seconds,peak_kib=peak,
                         cpu_with_setup=sum(x["seconds"] for x in status["worker_usage"]),
                         **{k:v for k,v in status["resources"].items() if k not in ("pressure","load")}))
    write_rows(root/"replay.csv",replay_rows)
    write_rows(root/"banks.csv",bank_rows)
    write_rows(root/"resources.csv",host)
    return matrix


def window_checks(windows,detail):
    """Extrapolate each screen only to its own workload subset, never to suite IPC."""
    whole={(r["seed"],r["profile"],r["work"]):r for r in detail}
    groups=defaultdict(list)
    for r in windows:
        key=r["seed"],r["profile"],r["work"]
        if r["workloads"]>1 and key in whole and "cycles_vs_full" in r:
            groups[r["stage"],r["seed"],r["profile"]].append((r,whole[key]))
    for (stage,seed,name),pairs in sorted(groups.items()):
        assert len(pairs)==pairs[0][0]["workloads"]
        result=dict(stage=stage,seed=seed,profile=name,workloads=len(pairs),
                    measured=sum(r["n"] for r,w in pairs),represented=sum(w["n"] for r,w in pairs))
        for metric in ("cycles","misses"):
            key=metric+"_vs_full"
            result["screen_"+metric]=sum(r[key] for r,w in pairs)
            result["estimated_"+metric]=sum(r[key]*w["n"]/r["n"] for r,w in pairs)
            result["measured_"+metric]=sum(w[key] for r,w in pairs)
        yield result


def report(root,reference,matrix=None):
    if matrix is None:
        matrix=collect(root)
    detail,aggregate,windows,sensitivity,seeds=[],[],[],[],[]
    for (stage,seed,works),profiles in matrix.items():
        whole=stage=="whole" and len(works)==13
        frontier_names=frontier({name:(s["total"],sum(r["cycles"] for r in calls),sum(r["misses"] for r in calls))
                                 for name,(_,s,calls) in profiles.items()})
        parents={without_sc(s):name for name,(_,s,_) in profiles.items() if not s["config"]["frontend"]["tage"].get("corrector")}
        any_control=next(iter(profiles.values()))[2]
        for name,(tag,s,calls) in profiles.items():
            relative(calls,any_control)
            control=parents.get(without_sc(s))
            identity=dict(seed=seed,profile=name,label=tag,stage=stage,workloads=len(works),
                          parent=control or "",frontier=int(name in frontier_names))
            hw=ledger(s)
            if whole:
                assert sum(r["n"] for r in calls)==475123
                assert sum(r["warmup"] for r in calls)==486434
                assert sum(r["counts"]["bp_cond_instructions"] for r in calls)==62958
                if name=="full":
                    for r in calls:
                        seeds.append(dict(seed=seed,benchmark=r["name"],committed=r["n"],warmup=r["warmup"],
                                          conditions=r["stream"],**r["signature"]))
            pts=[(calls,"all")]+[([row],row["name"]) for row in calls]
            for rows,work in pts:
                row=dict(**identity,work=work,**score(rows),**hw)
                for base,alias in (("full","full"),("dual_tail","tail"),("dual","one"),
                                   (control,"parent"),(reference,"full_sc")):
                    if base not in profiles:
                        continue
                    _,old,ref=profiles[base]
                    oldrows=ref if work=="all" else [ref[works.index(work)]]
                    ratio,cycles,misses=relative(rows,oldrows)
                    row.update({f"rel_{alias}":ratio,f"cycles_vs_{alias}":cycles,
                                f"misses_vs_{alias}":misses,f"bits_vs_{alias}":s["total"]-old["total"]})
                    if base=="full" and alias=="full" and work=="all":
                        row.update(secondary(rows,ref))
                        if whole:
                            for omit in ({"nsichneu"},{"cubic","sglib-combined"},*({w} for w in works if w!="nsichneu")):
                                a,b=[[r for r in rr if r["name"] not in omit] for rr in (rows,ref)]
                                sensitivity.append(dict(seed=seed,profile=name,omit="+".join(sorted(omit)),
                                                        rel_full=relative(a,b)[0],
                                                        **{k:v for k,v in score(a).items() if k in ("n","cycles","misses","ipc","mpki")}))
                if not whole:
                    windows.append(row)
                elif work=="all":
                    aggregate.append(row)
                else:
                    detail.append(row)
    aggregate.sort(key=lambda r:(r["seed"],r["cycles"],r["misses"]))
    base={r["benchmark"]:r for r in seeds if r["seed"]==42}
    for r in seeds:
        if r["benchmark"] in base:
            ref=base[r["benchmark"]]
            assert all(r[k]==ref[k] for k in ("elf","conditions","first_pc","warmup","committed"))
            r["input_and_timing_changed"]=int(r["work"]!=ref["work"])
    write_rows(root/"seedcheck.csv",seeds)
    write_rows(root/"window_validation.csv",list(window_checks(windows,detail)))
    for path,records in (("whole",aggregate),("workloads",detail),("windows",windows),("sensitivity",sensitivity)):
        write_rows(root/(path+".csv"),records)
    print(f"{len(aggregate)} matched complete suites, {len(detail)} calls. Separate sampled and replay tables.")


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root",type=Path,default=ROOT)
    ap.add_argument("--reference",default="full__ref")
    args=ap.parse_args()
    report(args.root,args.reference)

