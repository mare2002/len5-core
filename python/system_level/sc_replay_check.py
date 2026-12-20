"""Match the predictor replay to production at each reached branch of cold windows."""
import argparse
from collections import Counter
import gzip
import json
from pathlib import Path

from .sc_report import write_rows
from .sc_study import ROOT, read


def records(root, label, work, name):
    with gzip.open(root/"diagnosis"/label/f"{work}.{name}.gz") as fp:
        trace = json.load(fp)
    if "writes" in trace:
        for row in trace["observations"]:
            if "events" in row and any(w[5] for w in trace["writes"][row["begin"]:row["end"]]):
                row["events"].append("tage_training_allocations")
    return trace["observations"]


def paired(cycle, replay):
    result = Counter()
    for original, r in zip(cycle, replay, strict=True):
        assert (original["pc"], original["actual"]) == (r["pc"], r["actual"])
        result["reached"] += 1
        result["cycle_misses"] += original["miss"]
        result["replay_misses"] += r["miss"]
        result["same_vote"] += original["miss"] == r["miss"]
        if not original["snapshot"]:
            result["no_snapshot"] += 1
            continue
        if (original["start"],original["history"]) != (r["start"],r["history"]):
            result["other_key"] += 1
            continue
        result["same_key"] += 1
        for k in ("provider","allocation","raw","miss"):
            result["same_key_same_"+k] += original[k] == r[k]
        if "events" in original and "service" in r:
            result["paired_service"] += 1
            for k, enabled in zip(("tage_training_provider_updates","tage_training_allocations","sc_updates"),
                                  r["service"], strict=True):
                issued = k in original["events"]
                result[k+"_either"] += issued or enabled
                result[k+"_both"] += issued and enabled
    return result


def compare(root):
    records_by_work = []
    totals = []
    plan = read(root/"cold"/"plan.json")
    for delay in (0, 4, 12):
        label = "replay"+str(delay)
        second = read(root/label/"plan.json")
        for k in ("seed","profiles","trace","inputs","windows"):
            assert plan[k] == second[k]
        for profile in plan["profiles"]:
            total = Counter()
            for work in plan["trace"]:
                reference = read(root/"cold"/f"{work}.{profile}.json")
                sample = read(root/label/f"{work}.{profile}.json")
                assert reference["signature"] == sample["signature"]
                c = paired(records(root,"cold",work,profile),records(root,label,work,profile))
                assert c["cycle_misses"] == reference["misses"]
                assert c["replay_misses"] == sample["misses"]
                assert c["reached"] == sample["counts"]["seen"]
                records_by_work.append(dict(work=work,profile=profile,delay=delay,**c))
                total.update(c)
            totals.append(dict(work="all",profile=profile,delay=delay,**total))
    write_rows(root/"replay_paired.csv", totals+records_by_work)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=ROOT)
    compare(ap.parse_args().root)

