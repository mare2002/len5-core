"""Pair reached conditional occurrences and summarize operand lifetimes."""
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
import argparse
import csv
import gzip
import json

from .metasc_report import LIVE
from .sc_report import write_rows
from .sc_study import read


def samples(file):
    with gzip.open(file,"rt") as f:
        return [json.loads(line) for line in f]


def quantile(c, pct):
    remain = (sum(c.values())*pct+99)//100
    for k in sorted(c):
        remain -= c[k]
        if remain<=0:
            return k


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("--labels",nargs="+")
    args = parser.parse_args()
    root = args.root
    grouped = defaultdict(dict)
    scope = {}
    with (root/"manifest.csv").open() as f:
        for j in csv.DictReader(f):
            folder = root/j["label"]
            if args.labels and j["label"] not in args.labels:
                continue
            k = j["stage"],j["seed"],j["profile"]
            grouped[k][j["work"]] = folder
            scope[j["stage"],j["seed"],j["profile"],j["work"]] = folder
    details = defaultdict(list)
    # Two immutable controls on three sampled calls per parent and seed.
    reference_samples = lru_cache(maxsize=6)(samples)
    for (stage,seed,p),works in sorted(grouped.items()):
        prefix = dict(stage=stage,seed=seed,profile=p)
        parent = next((q for q in LIVE if p.startswith(q+"__")),None)
        if parent is None:
            continue
        hist = defaultdict(Counter)
        for work,folder in works.items():
            row = read(folder/f"{work}.{p}.json")
            stats = row["counts"]
            if data:=row.get("forwarding"):
                for k,d in data["hist"].items():
                    hist[k].update({int(i):n for i,n in d.items()})
                for event in data["examples"][:2]:
                    details["examples"].append(dict(prefix,work=work,**event))
            if not (path:=folder/"samples"/f"{work}.{p}.gz").exists():
                continue
            events = samples(path)
            for q in (parent,LIVE[parent]):
                ref = scope.get((stage,seed,q,work))
                if not ref or p==q or not (other:=ref/"samples"/f"{work}.{q}.gz").exists():
                    continue
                by_pc = defaultdict(Counter)
                first = {}
                label = dict(prefix,reference=q,work=work)
                for a,b in zip(events,reference_samples(other),strict=True):
                    assert all(a[k]==b[k] for k in ("index","pc","actual"))
                    c = by_pc[a["pc"]]
                    c["calls"] += 1
                    c["fixed"] += int(b["miss"] and not a["miss"])
                    c["harmed"] += int(a["miss"] and not b["miss"])
                    c["delta"] += a["miss"]-b["miss"]
                    raw = a.get("sc_raw",a["winner"]==a["slot"])!=a["actual"]
                    c["local"] += a["miss"]-raw
                    c["trajectory"] += raw-b["miss"]
                    c["missed_t"] += int(a["actual"] and a["miss"])
                    c["false_t"] += int(not a["actual"] and a["miss"])
                    c["different_start"] += a["start"]!=b["start"]
                    if a.get("sc_accept"):
                        c["local_rescue" if raw else "local_damage"] += 1
                        score = abs(a["sc_score"])
                        c[f"{'good' if raw else 'bad'}_{min(score,11)}"] += 1
                    for kind,changed in (("decision",a["miss"]!=b["miss"]),("override",a.get("sc_accept")),
                            ("score",a.get("sc_score")!=b.get("sc_score") and "sc_score" in b)):
                        if changed and kind not in first:
                            first[kind] = dict(label,event=kind,pc=hex(a["pc"]),index=a["index"],
                                               active=json.dumps(a),control=json.dumps(b))
                details["first"].extend(first.values())
                for pc,c in by_pc.items():
                    assert c["delta"]==c["local"]+c["trajectory"]
                    details["pcs"].append(dict(label,pc=hex(pc),**c))
        for k,c in hist.items():
            details["lifetimes"].append(dict(prefix,workloads=len(works),metric=k,samples=sum(c.values()),
                mean=sum(x*n for x,n in c.items())/sum(c.values()),maximum=max(c),
                **{f"p{pct}":quantile(c,pct) for pct in (50,90,95,99)},
                **{f"above{d}":sum(n for v,n in c.items() if v>d) for d in (0,1,2,4,8,16)}))
    for name,rows in details.items():
        write_rows(root/(name+".csv"),rows)


if __name__=="__main__":
    main()
