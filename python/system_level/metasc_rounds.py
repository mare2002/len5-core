"""Chronological, paired comparisons from metasc_report tables. No simulator imports."""
import argparse
from collections import defaultdict
import csv
from datetime import datetime
import json
from pathlib import Path


SEEDS = ("42", "17", "93")
CAPACITY = {"dual__ways14": "dual__ways24", "dual__ways24": "dual_four"}
COUNTS = ("cycles", "misses")
ROLES = ("base", "live", "direct", "matched", "cross", "full", "full_sc")


def whole(root, name):
    with (root / (name + ".csv")).open(newline="") as stream:
        for row in csv.DictReader(stream):
            if row["cohort"] == "whole" and row["seed"] in SEEDS:
                yield (row["seed"], row["profile"]), row


def save(root, name, data):
    path = root / name
    temp = path.with_suffix(path.suffix + ".part")
    if isinstance(data, str):
        temp.write_text(data)
    else:
        fields = dict.fromkeys(k for r in data for k in r)
        with temp.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(data)
    temp.replace(path)


def change(c, m):
    if c == m == 0:
        return "tie"
    if c < 0 and m < 0:
        return "strict gain"
    if c <= 0 and m <= 0:
        return "one gain"
    if c >= 0 and m >= 0:
        return "loss"
    return "tradeoff"


def pareto(point, group):
    return not any(y != point and all(a <= b for a,b in zip(y, point, strict=True)) for y in group)


def load(root):
    start = datetime.fromisoformat(json.loads((root/"clock.json").read_text())["start"]).timestamp()
    jobs, comparisons = defaultdict(dict), defaultdict(dict)
    for key, r in whole(root, "calls"):
        work = r["work"]
        assert work not in jobs[key]
        jobs[key][work] = {k:int(r[k]) for k in (*COUNTS, "n", "conditionals")}
    for key, r in whole(root, "comparisons"):
        if r["reference"] in ROLES:
            comparisons[key][r["reference"]] = r
    suites = {}
    for key, r in whole(root, "whole"):
        assert key not in suites and len(jobs[key]) == int(r["workloads"]) == 13
        for k in ("n", "conditionals", *COUNTS):
            assert int(r[k]) == sum(call[k] for call in jobs[key].values()), (key,k)
        # Atomic result writes mark completion of individual calls, even after resumption.
        stamp = max((root/r["label"]/f"{w}.{key[1]}.json").stat().st_mtime for w in jobs[key])
        summary = dict(elapsed_s=round(stamp-start,3))
        summary.update({k:r[k] for k in ("label","seed","parent","profile","mode","depth","rule",
                       "service_delay","n","conditionals","ipc","mpki","sc_fixed","sc_harmed",
                       "sc_meta_incorrect","sc_meta_suppressed","live_retained_cycles","live_retained_misses")
                       if k in r})
        for k in ("bits","delta","added_registers","added_sram",*COUNTS):
            summary[k] = int(r[k])
        summary["metadata"] = r["mode"] not in ("", "live")
        summary["safe"] = (summary["metadata"] and r["protected"] == "True"
                           and r.get("sc_meta_incorrect") == "0" and int(r.get("sc_meta_operands") or 0) > 0)
        suites[key] = summary
    return suites, jobs, comparisons


def pair(r, ref, role, calls, other, detail):
    """Use signed deltas and retain both biggest losses and the workload driving the net change."""
    assert calls.keys() == other.keys()
    delta = {k:r[k]-ref[k] for k in ("bits", *COUNTS)}
    result = dict(profile=ref["profile"], **delta, result=change(*[delta[k] for k in COUNTS]))
    for work, a in calls.items():
        b = other[work]
        assert (a["n"],a["conditionals"]) == (b["n"],b["conditionals"])
        c, m = a["cycles"]-b["cycles"], a["misses"]-b["misses"]
        detail[work].update({role+"_cycles":c, role+"_misses":m, role+"_result":change(c,m)})
    for k in COUNTS:
        values = {w:a[role+"_"+k] for w,a in detail.items()}
        assert sum(values.values()) == delta[k]
        best, worst = min(values, key=values.get), max(values, key=values.get)
        driver = (best if delta[k] < 0 else worst) if delta[k] else max(values, key=lambda w:abs(values[w]))
        result.update({k+"_best_work":best, k+"_best":values[best], k+"_worst_work":worst,
                       k+"_worst":values[worst], k+"_driver":driver if values[driver] else "",
                       k+"_driver_delta":values[driver], k+"_without_driver":delta[k]-values[driver],
                       k+"_wins":sum(v < 0 for v in values.values()), k+"_losses":sum(v > 0 for v in values.values()),
                       k+"_worst_loo":delta[k]-values[best]})
    r.update({role+"_"+k:v for k,v in result.items()})


def compare(suites, jobs, comparisons):
    rounds, details = [], []
    for key, r in sorted(suites.items(), key=lambda item:(item[1]["elapsed_s"],item[0])):
        seed, name = key
        calls = jobs[key]
        detail = {w:dict(seed=seed, profile=name, label=r["label"], work=w, **calls[w]) for w in sorted(calls)}
        for role, ref in comparisons[key].items():
            other = seed, ref["compared_with"]
            if other not in suites:
                continue
            pair(r, suites[other], role, calls, jobs[other], detail)
            assert all(r[role+"_"+k] == int(ref[k]) for k in ("bits",*COUNTS))
        pool = [v for v in suites.values() if v["parent"] == r["parent"] and v["seed"] == seed
                and (v["metadata"] or v["profile"] == r["parent"])]
        cheaper = [v for v in pool if v["bits"] < r["bits"]]
        if cheaper:
            ref = min(cheaper, key=lambda v:(-v["bits"],v["cycles"],v["misses"],v["profile"]))
            pair(r, ref, "cheaper", calls, jobs[seed,ref["profile"]], detail)
        if r["metadata"]:
            def point(v):
                return v["bits"],v["cycles"],v["misses"]
            now = [v for v in pool if v["elapsed_s"] <= r["elapsed_s"]]
            r["frontier_at_completion"] = pareto(point(r), map(point,now))
            r["frontier_now"] = pareto(point(r), map(point,pool))
            for k in COUNTS:
                best = min(now, key=lambda v:(v[k],v["bits"],v["profile"]))
                r["best_so_far_"+k] = best[k]
                r["best_so_far_"+k+"_profile"] = best["profile"]
        rounds.append(r)
        details.extend(detail.values())
    return rounds, details


def crosses(suites):
    """Compare each metadata design with the next plain base on all six counts."""
    rows, points = [], {}
    for name in sorted({v["profile"] for v in suites.values() if v["metadata"]}):
        g = {s:suites[s,name] for s in SEEDS if (s,name) in suites and "cross_cycles" in suites[s,name]}
        if not g:
            continue
        one = next(iter(g.values()))
        p = one["parent"]
        assert all(v["cross_profile"] == CAPACITY[p] and v["bits"] == one["bits"] for v in g.values())
        row = dict(profile=name, parent=p, cross=CAPACITY[p], bits=one["bits"], added_registers=one["added_registers"],
                   cross_bits=one["cross_bits"], seeds="/".join(g), complete=len(g)==len(SEEDS))
        for s,v in g.items():
            row[s+"_cycles"] = v["cross_cycles"]
            row[s+"_misses"] = v["cross_misses"]
        if row["complete"]:
            pairs = tuple(g[s] for s in SEEDS)
            row["elapsed_s"] = max(v["elapsed_s"] for v in pairs)
            row["safe"] = all(v["safe"] for v in pairs)
            row["own_gain"] = all(v["base_"+k] < 0 for v in pairs for k in COUNTS)
            row["performance_win"] = all(v["cross_"+k] < 0 for v in pairs for k in COUNTS)
            row["strict"] = row["cross_bits"] < 0 and row["performance_win"]
            row["match_or_better"] = row["cross_bits"] < 0 and all(v["cross_"+k] <= 0 for v in pairs for k in COUNTS)
            row["safe_strict"] = row["strict"] and row["safe"]
            row["strict_after_any_omission"] = row["strict"] and all(
                v["cross_"+k+"_worst_loo"] < 0 for v in pairs for k in COUNTS)
            for k in COUNTS:
                v = max(pairs, key=lambda a:a["cross_"+k])
                row["worst_"+k] = v["cross_"+k]
                row["worst_"+k+"_seed"] = v["seed"]
            points[name] = (one["bits"], *(v[k] for v in pairs for k in COUNTS))
        rows.append(row)
    for r in rows:
        if r["complete"]:
            alternatives = [q for q in rows if q["complete"] and q["parent"] == r["parent"]]
            r["frontier"] = pareto(points[r["profile"]], (points[q["profile"]] for q in alternatives))
            if r["safe"]:
                r["safe_frontier"] = pareto(points[r["profile"]], (points[q["profile"]] for q in alternatives if q["safe"]))
    return rows


def short(name):
    if name in CAPACITY:
        return "plain"
    for p, gate in zip(CAPACITY, ("msunanimous", "mthreshold2")):
        prefix = p+"__mbound6__mcpeak__mshare24__"+gate+"__"
        if name.startswith(prefix):
            return name.removeprefix(prefix)
    return name


def delta(r, role):
    if role+"_cycles" not in r:
        return "—"
    return f'{r[role+"_cycles"]:+,} / {r[role+"_misses"]:+,}'


def appendix(rounds, cross):
    metadata = [r for r in rounds if r["metadata"]]
    valid = [x for x in cross if x["complete"]]
    lines = [
        "# Complete-call iteration ledger", "",
        f'{len(rounds)} profile/seed results include {len(metadata)} metadata treatments. '
        f'{len(valid)} metadata profiles have the full paired comparison on all three timing seeds. '
        "Each result covers 13 calls. Development windows and incomplete suites are excluded.", "",
        "Each pair is candidate minus reference in cycles / conditional misses. Negative values favor the candidate. "
        "The short names omit the frozen live profile prefix for that base. "
        "D2 uses the ordinary two-entry shared FIFO. Totals include pipeline and training storage.", "",
        "## Against the next plain design", "",
        "A strict win requires lower integrated cost and both counts strictly lower on every seed. "
        "Safe denotes a freshness guard with zero observed incorrect accepted operands. "
        "A guarded implementation may suppress training. Exact equivalence requires a separate check. "
        "The omission test repeats the strict comparison after removing each workload in turn.", "",
        "| Base | Metadata | Δ bits | Seed 42 | Seed 17 | Seed 93 | Strict | Safe | Strict after omissions |",
        "|---|---|---:|---:|---:|---:|---|---|---|",
    ]
    for p, target in zip(CAPACITY, ("1/4 vs 2/4", "2/4 vs 4/4")):
        ordered = sorted((x for x in valid if x["parent"] == p), key=lambda x:(x["bits"],x["profile"]))
        for x in ordered:
            scores = " | ".join(delta(x, s) for s in SEEDS)
            flags = " | ".join("yes" if x[k] else "no" for k in ("strict","safe","strict_after_any_omission"))
            lines.append(f'| {target} | `{short(x["profile"])}` | {x["cross_bits"]:+,} | {scores} | {flags} |')
        if not ordered:
            lines.append(f"| {target} | No complete pair | — | — | — | — | — | — | — |")
    lines += ["", "## Seed 42 development chronology", "",
        "Time is elapsed minutes to the last atomic call result. A cheaper neighbor is the nearest strictly lower "
        "integrated bit count in the completed same-base metadata set, including plain. "
        "Ties favor fewer cycles, then fewer misses. This retrospective neighbor can finish later. "
        "A star marks the current frontier over bits, cycles and misses. "
        "The driver is the workload contributing most in the direction of the cycle change against live. "
        "A loss or tradeoff against live is bold.", ""]
    for i,p in enumerate(CAPACITY, 1):
        lines += [f"### {i}/4", "",
            "| min | Treatment | Bits | Δ vs live | Δ vs D2 | Cheaper | Δ vs cheaper | Driver vs live |",
            "|---:|---|---:|---:|---:|---|---:|---|"]
        for r in metadata:
            if r["parent"] != p or r["seed"] != "42":
                continue
            live = delta(r, "live")
            if r.get("live_result") in ("loss","tradeoff"):
                live = "**"+live+"**"
            driver = r.get("live_cycles_driver")
            effect = f'{driver} {r["live_cycles_driver_delta"]:+,}' if driver else "—"
            mark = " ★" if r["frontier_now"] else ""
            neighbor = short(r.get("cheaper_profile", "—"))
            lines.append(f'| {r["elapsed_s"]/60:.1f} | `{short(r["profile"])}`{mark} | {r["bits"]:,} | '
                         f'{live} | {delta(r,"direct")} | `{neighbor}` | {delta(r,"cheaper")} | {effect} |')
        lines.append("")
    lines += ["## Evidence", "",
        "[Rounds](rounds.csv) gives absolute results, paired deltas, gains and losses by call, best and worst "
        "workload, omission sensitivity and the frontier at completion. [Per-call results](rounds_calls.csv) "
        "carry every signed comparison. [Cross-capacity results](rounds_cross.csv) retain incomplete seed sets "
        "with blank verdicts. Their validated frontier uses integrated bits and all six seed-specific "
        "performance counts within each metadata family. [Engineering notes](iterations.csv) record hypotheses "
        "and follow-ups.", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run with assertions enabled")
    suites, calls, refs = load(args.root)
    if not suites:
        parser.error("Run metasc_report after at least one complete suite")
    rounds, detail = compare(suites, calls, refs)
    cross = crosses(suites)
    save(args.root, "rounds.csv", rounds)
    save(args.root, "rounds_calls.csv", detail)
    save(args.root, "rounds_cross.csv", cross)
    save(args.root, "ROUNDS.md", appendix(rounds, cross))
    print(len(rounds), "suites,", len(detail), "calls,", sum(x["complete"] for x in cross), "three-seed pairs")


if __name__ == "__main__":
    main()
