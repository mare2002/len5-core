"""Join compatible native pairs and audit the strict cost and per-seed Pareto tests."""
from .minsc_study import BASES, parent
from .sc_report import collect, score, ledger, relative, secondary, frontier, write_rows
from .sc_study import read, digest
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from functools import lru_cache
import argparse
import csv


PAIR=("dual__ways14","dual__ways24")
SEEDS=(42,17,93)
DENSE="__dense__snoop__piped__prebound"
NEXT={PAIR[0]:PAIR[1],PAIR[1]:"dual_four"}
REFS=dict(full="full",fdeep="full"+DENSE+"__backdeep",fdense="full"+DENSE)
COSTS=(0,1,2,4,8,16,32,64,128,256,512,1024,2048,3000,4000)
METRICS=("cycles","misses")


def imported(root,matrix):
    """Use only checked jobs. Revalidate the import index including its per-file hashes."""
    @lru_cache(12)
    def specs(path):
        return read(Path(path))
    groups=defaultdict(list)
    with (root/"audit"/"imports.csv").open() as f:
        for r in csv.DictReader(f):
            groups[r["stage"],int(r["seed"]),r["profile"]].append(r)
    for (stage,seed,name),g in groups.items():
        g.sort(key=lambda x:x["work"])
        data=[]
        for r in g:
            job=Path(r["job"])
            assert sha256(job.read_bytes()).hexdigest()==r["result_sha256"]
            data.append(read(job))
        spec=specs(r["design"])[name]
        assert digest(spec)==r["spec_sha256"]
        assert ledger(spec)["implementation_bits"]==int(r["implementation_bits"])
        key=stage,seed,tuple(e["work"] for e in g)
        assert len(g)==(13 if stage=="whole" else 5)
        if name in matrix[key]:
            assert relative(matrix[key][name][2],data)==(1,0,0)
            continue
        matrix[key][name]=("archive/"+r["label"],spec,data)


def cost(spec,base):
    """Independently reconstruct all logical bits, physical padding and the additions."""
    fields=[]
    l=ledger(spec)
    arrays=spec["layout"]["memories"]
    old=base["layout"]["memories"]
    assert old.keys()<=arrays.keys()
    subtotal=dh=sram=flop=rf=padding=0
    for k,m in arrays.items():
        bits=m["instances"]*m["depth"]*m["word_bits"]
        assert bits==m["array_bits"]
        q=m["held_output_bits"]
        subtotal+=bits+q
        if m["sram"]:
            sram+=bits
            padding+=max(m["depth"],32)*((m["word_bits"]+7)//8)*8*m["instances"]-bits
        elif k.endswith("_live") or k=="sc_trust":
            rf+=bits
        else:
            flop+=bits
        flop+=q
        if m["group"] in ("direction","history"):
            dh+=bits+q
        before=old.get(k,{})
        delta=bits+q-before.get("array_bits",0)-before.get("held_output_bits",0)
        if delta:
            fields.append(dict(field=k,increment=delta,**m))
    reserve=l["hold_reserve_bits"]+l["launch_collision_bits"]
    diff=reserve-ledger(base)["launch_collision_bits"]
    if diff:
        fields.append(dict(field="additional guard/hold",increment=diff))
    assert subtotal==sram+rf+flop==spec["total"]
    assert subtotal+reserve==l["implementation_bits"]
    assert dh+reserve==l["implementation_direction_history"]
    assert sum(r["increment"] for r in fields)==subtotal+reserve-ledger(base)["implementation_bits"]
    return dict(l,rf=rf,flops=flop+reserve,padded=subtotal+reserve+padding),fields


def needed(plain,dense,r):
    return plain-(r*max(0,plain-dense)+99)//100


def schedule(s):
    """Separate the single-mux response option from larger unpipelined models."""
    sc=s["config"]["frontend"]["tage"].get("corrector")
    if not sc:
        return "plain"
    if sc.get("shadow"):
        return "shadow"
    if sc.get("extra_cycle"):
        return "staged"
    if (sc.get("minimal") in ("fixed","permit") and sc.get("action","alt") in ("alt","bim","stop","flip")
            and len(sc.get("history",()))<=1 and sc.get("threshold",0)==0):
        return "mux"
    return "same-response sensitivity"


def join(root,matrix):
    parents=read(root/"audit/parents.json")
    inputs={p.stem:read(p) for p in (root/"audit/inputs").glob("*.json")}
    tables=defaultdict(list)
    costs={}
    start=datetime.fromisoformat(read(root/"clock.json")["start"])
    for (stage,seed,works),vals in matrix.items():
        for name,(label,s,jobs) in vals.items():
            p=parent(name)
            if name not in costs:
                base=parents[f"{seed}/{p}"]
                fields,details=cost(s,base)
                costs[name]=fields
                tables["costs"].append(dict(profile=name,parent=p,**fields))
                tables["fields"].extend(dict(profile=name,parent=p,**v) for v in details)
            fields=costs[name]
            assert fields["implementation_bits"]==ledger(s)["implementation_bits"]
            full=stage=="whole" and len(works)==13
            if stage=="whole":
                for r in jobs:
                    ref=inputs[r["name"]]
                    assert r["signature"]==ref["signatures"][str(seed)]
                    assert r["stream"]==ref["stream"]
            if full:
                assert sum(r["warmup"] for r in jobs)==486434
            cohort="whole" if full else stage+"-"+str(len(works))
            row=dict(profile=name,parent=p,stage=stage,seed=seed,label=label,workloads=len(works),group=cohort,
                     bits=fields["implementation_bits"],delta=fields["implementation_bits"]-BASES[p][1],
                     extra_array=fields["direction_bits"]-BASES[p][0],schedule=schedule(s),**score(jobs))
            if full:
                assert (row["n"],row["conditionals"])==(475123,62958)
            if not label.startswith("archive/"):
                path=root/label
                done=max((path/f"{w}.{name}.json").stat().st_mtime for w in works)
                row["elapsed_min"]=round((done-start.timestamp())/60,2)
            else:
                row["elapsed_min"]=0
            comparisons=dict(REFS,base=p,dense=p+DENSE)
            if p in NEXT:
                comparisons["cross"]=NEXT[p]
            for ref,other in comparisons.items():
                if other not in vals:
                    continue
                orig=vals[other][2]
                ratio,dc,dm=relative(jobs,orig)
                row.update({f"{ref}_cycles":dc,f"{ref}_misses":dm,f"{ref}_ipc_pct":100*(ratio-1),
                            f"{ref}_bits":row["bits"]-ledger(vals[other][1])["implementation_bits"]})
                if ref=="base":
                    row.update(secondary(jobs,orig))
                    row["clock_ratio"]=1/ratio
                    row["overhead_pct"]=100*row["delta"]/BASES[p][1]
                    if row["delta"]:
                        row["cycles_saved_per100"]=-100*dc/row["delta"]
                        row["misses_saved_per100"]=-100*dm/row["delta"]
                    for exclude in (("cubic","sglib-combined"),("nbody",)):
                        sub=[(a,b) for a,b in zip(jobs,orig) if a["name"] not in exclude]
                        if 0<len(sub)<len(jobs):
                            _,cc,mm=relative(*zip(*sub))
                            row["omit_"+exclude[0]+"_cycles"]=cc
                            row["omit_"+exclude[0]+"_misses"]=mm
                    row["worst_loo_misses"]=max(dm-a["misses"]+b["misses"] for a,b in zip(jobs,orig))
                    row["worst_loo_cycles"]=max(dc-a["cycles"]+b["cycles"] for a,b in zip(jobs,orig))
                    row["direct_miss_delta"]=row.get("sc_harmed",0)-row.get("sc_fixed",0)
                    row["trajectory_delta"]=dm-row["direct_miss_delta"]
                    for a,b in zip(jobs,orig):
                        delta=a["misses"]-b["misses"]
                        direct=a["counts"].get("sc_harmed",0)-a["counts"].get("sc_fixed",0)
                        tables["calls"].append(dict(profile=name,parent=p,seed=seed,label=label,stage=stage,
                                work=a["name"],delta_cycles=a["cycles"]-b["cycles"],delta_misses=delta,
                                direct=direct,feedback=delta-direct,**score([a])))
            tables["whole" if full else "windows"].append(row)
    for key,rows in tables.items():
        write_rows(root/(key+".csv"),rows)
    return tables["whole"]


def eligible(group):
    if len(group)!=3 or {r["seed"] for r in group}!=set(SEEDS):
        return False
    return all(r["full_cycles"]<0 and r["full_misses"]<0 and r["base_cycles"]<=0 and r["base_misses"]<=0
               for r in group) and any(r["base_cycles"]<0 or r["base_misses"]<0 for r in group)


def fronts(root,rows,prefix=""):
    groups=defaultdict(list)
    out,targets,thresholds,caps=[],[],[],[]
    for r in rows:
        groups[r["profile"]].append(r)
    for g in groups.values():
        g.sort(key=lambda v:SEEDS.index(v["seed"]))
    for who in ("all",*PAIR):
        for seed in SEEDS:
            subset={r["profile"]:r for r in rows if r["seed"]==seed and (who=="all" or r["parent"]==who)}
            for measure in ("bits","extra_array"):
                key=measure if who=="all" or measure=="extra_array" else "delta"
                pts={k:(v[key]+(BASES[v["parent"]][0] if who=="all" and key=="extra_array" else 0),
                        v["cycles"],v["misses"]) for k,v in subset.items()}
                for k in sorted(frontier(pts),key=lambda k:pts[k]):
                    out.append(dict(scope=who,seed=seed,view=measure,profile=k,cost=pts[k][0],cycles=pts[k][1],misses=pts[k][2]))
            if who=="all":
                continue
            for cap in sorted(set(COSTS+(BASES[who][1]//100,BASES[NEXT[who]][1]-BASES[who][1]-1,41603))):
                choices=[r for k,r in subset.items() if r["delta"]<=cap]
                passing=[r for r in choices if eligible(groups[r["profile"]])]
                qualified=[r for r in passing if r["schedule"] in ("staged","mux")]
                for key,order,all_options in (("validated",("delta","cycles","misses"),passing),
                                              ("practical",("delta","cycles","misses"),qualified),
                                              ("practical_speed",("cycles","misses","delta"),qualified),
                                              ("practical_accuracy",("misses","cycles","delta"),qualified),
                                              ("speed",("cycles","misses","delta"),choices),
                                              ("accuracy",("misses","cycles","delta"),choices)):
                    entry=dict(parent=who,seed=seed,ceiling=cap,goal=key)
                    if all_options:
                        v=min(all_options,key=lambda r:tuple(r[field] for field in order))
                        entry.update({k:v[k] for k in ("profile","delta","cycles","misses")})
                        entry["tested_seeds"]=len(groups[v["profile"]])
                        entry["schedule"]=v["schedule"]
                    caps.append(entry)
        if who=="all":
            continue
        verified=[g for g in groups.values() if g[0]["parent"]==who and eligible(g)]
        def best(goal,fn):
            fits=[g for g in verified if all(fn(r) for r in g)]
            entry=dict(parent=who,goal=goal)
            if fits:
                g=min(fits,key=lambda g:(g[0]["delta"],max(r["worst_loo_cycles"] for r in g),
                        max(r["base_cycles"] for r in g),max(r["base_misses"] for r in g),g[0]["profile"]))
                entry.update(profile=g[0]["profile"],delta=g[0]["delta"],bits=g[0]["bits"],schedule=g[0]["schedule"])
                for r in g:
                    entry[str(r["seed"])]=str(r["cycles"])+"/"+str(r["misses"])
            targets.append(entry)
        best("minimum",lambda r:True)
        best("learned",lambda r:r["extra_array"]>0)
        best("strict",lambda r:r["base_cycles"]<0 and r["base_misses"]<0)
        for ref in ("cross","fdense","fdeep"):
            best(ref+"_strict",lambda r:r.get(ref+"_bits",0)<0 and all(r[ref+"_"+k]<0 for k in METRICS))
            best(ref+"_match",lambda r:r.get(ref+"_bits",0)<0 and all(r[ref+"_"+k]<=0 for k in METRICS))
        if len(groups[who+DENSE])!=3:
            continue
        for pct in (50,75,90,95,100):
            limits={}
            for a,b in zip(groups[who],groups[who+DENSE],strict=True):
                assert a["seed"]==b["seed"]
                limits[a["seed"]]={k:needed(a[k],b[k],pct) for k in METRICS}
                thresholds.append(dict(parent=who,seed=a["seed"],percent=pct,**limits[a["seed"]],
                        undefined=",".join(k for k in METRICS if a[k]<=b[k])))
            if pct==90:
                assert tuple(limits[42].values())==((352792,3806) if who==PAIR[0] else (350408,3639))
            best("retain"+str(pct),lambda r:all(r[k]<=limits[r["seed"]][k] for k in METRICS))
    for key,data in dict(frontier=out,targets=targets,thresholds=thresholds,budgets=caps).items():
        write_rows(root/(prefix+key+".csv"),data)


def main(root):
    matrix=collect(root)
    imported(root,matrix)
    whole=join(root,matrix)
    fronts(root,whole)
    fronts(root,[r for r in whole if r["schedule"] in ("plain","staged","mux")],"practical_")
    print(len(whole),"whole profiles across seeds")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    main(parser.parse_args().root)
