"""Summarize saved exit_sequence_study stages as Markdown. No simulations."""
import argparse
from collections import Counter
import json
from pathlib import Path
from math import log2
from statistics import geometric_mean

from .positive_report import BUILD, header, redirects, row


def percent(n, d):
    return f"{n/d:.2%}" if d else "—"


def pooled(records):
    counts = Counter()
    for record in records:
        counts.update(record)
    return counts


def storage(designs):
    print("\n### Logical storage in bits\n")
    print("SRAM, output and register columns sum to the integrated estimate. Snapshot width is "
          "shown separately as an increment over standard metadata and is already charged in the ledger.")
    header("Profile|Direction SRAM|Other SRAM|SRAM outputs|Direction regs|History|BTQ|Fetch|Other regs|"
           "Integrated|Saved vs full|Record snapshot")
    for name, design in designs.items():
        groups = design["groups"]
        total = pooled(groups.values())
        direction = groups["direction"]["sram_bits"]
        regs = [groups[k]["reg_bits"] for k in ("direction", "history", "btq", "frontend")]
        assert sum(total.values()) == design["total"]
        row(name, direction, total["sram_bits"] - direction, total["output_bits"], *regs,
            total["reg_bits"] - sum(regs), design["total"],
            percent(designs["full"]["total"] - design["total"], designs["full"]["total"]),
            design["btq"].get("record_snapshot_bits", 0))


def comparisons(designs, samples, names):
    print("\n### Paired comparisons\n")
    print("Geometric IPC change weights each window equally. Pooled IPC uses total commits over total "
          "cycles. Both changes and cycle deltas reference full TAGE. The frontier maximizes geometric "
          "IPC and minimizes pooled conditional MPKI and integrated bits within each group.")
    header("Windows|Profile|Cycles|Δ cycles|Δ IPC geo|Δ IPC pooled|Worst IPC change|MPKI|Miss T/NT|"
           "Exit accuracy|L1/final/backend|Frontier")
    for omit in (False, True):
        group = [n for n in names if not omit or n != "nsichneu"]
        if not group or omit and group == names:
            continue
        ref = {n: samples[n, "full"]["cycles"] for n in group}
        metrics = {}
        lines = {}
        for p, design in designs.items():
            rs = [samples[n, p] for n in group]
            c, d = (pooled(r[k] for r in rs) for k in ("counts", "detail"))
            ipc = {r["name"]: ref[r["name"]] / r["cycles"] for r in rs}
            worst = min(ipc, key=ipc.get)
            geo = geometric_mean(ipc.values())
            cycles = sum(r["cycles"] for r in rs)
            mpki = 1000 * sum(r["misses"] for r in rs) / sum(r["n"] for r in rs)
            metrics[p] = (-geo, mpki, design["total"])
            lines[p] = ("No nsichneu" if omit else "All", p, cycles, f"{cycles-sum(ref.values()):+}",
                        f"{geo-1:+.3%}", f"{sum(ref.values())/cycles-1:+.3%}",
                        f"{worst} {ipc[worst]-1:+.3%}" if p != "full" else "—", f"{mpki:.3f}",
                        f'{c["bp_cond_misses_taken"]}/{c["bp_cond_misses_nt"]}',
                        percent(d["correct_exit"], d["requests"]), redirects(c))
        for p, m in metrics.items():
            dominated = any(v != m and all(a <= b for a, b in zip(v, m)) for v in metrics.values())
            row(*lines[p], "—" if dominated else "yes")


def windows(samples, names, designs):
    print("\n### Measured windows\n")
    print("Offset is relative to timed function entry. Warm-up commits and cycles are excluded. "
          "Overhang counts measured commits published in the last warm-up cycle. First usable is "
          "the lookup cycle of the first measured conditional with a direction snapshot, including "
          "any overlap with warm-up. Exit accuracy scores one decision per reached conditional "
          "request including cold fallback. A false taken truncating the request is an error. "
          "T/NT splits misses by actual direction. Redirects are observed events per stage.")
    header("Program + offset|Profile|Warm N/cycles|Overhang|N|Cycles|Δ cycles|IPC|Δ IPC|Conditional MPKI|"
           "Miss T/NT|Exit correct/scored|Exit accuracy|L1/final/backend|First usable|No snapshot misses/branches")
    for n in names:
        ref = samples[n, "full"]
        for p in designs:
            r = samples[n, p]
            c, d = Counter(r["counts"]), Counter(r["detail"])
            for k in ("n", "warmup", "signature"):
                assert r[k] == ref[k], (n, p, k)
            assert c["bp_cond_instructions"] == ref["counts"].get("bp_cond_instructions", 0)
            row(f'{n} +{r["signature"]["offset"]}', p, f'{r["warmup"]}/{r["warmup_cycles"]}',
                r["boundary_overhang"], r["n"], r["cycles"], f'{r["cycles"]-ref["cycles"]:+}',
                f'{r["ipc"]:.5f}', f'{ref["cycles"]/r["cycles"]-1:+.3%}', f'{r["mpki"]:.3f}',
                f'{c["bp_cond_misses_taken"]}/{c["bp_cond_misses_nt"]}', f'{d["correct_exit"]}/{d["requests"]}',
                percent(d["correct_exit"], d["requests"]), redirects(c), d.get("first_usable_cycle", "—"),
                f'{d["no_snapshot_miss"]}/{d["no_snapshot"]}')


def diagnostics(groups):
    print("\n### Coverage and training\n")
    print("Eligible width uses the mask before direction selection. All NT requires a complete "
          "request. Truncated counts false taken predictions with an unseen conditional suffix. "
          "Training counts follow measured write cycles and may include delayed warm-up work.")
    header("Profile|Eligible 1/2/3/4+|Taken/all NT/truncated|BTQ trained/dropped|Provider writes/suppressed|"
           "Allocations/suppressed/failed|Retargets/invalidations|Deepened|Merge/order changes|Incorrect provider writes|Stale C/U|"
           "Ring checks failed pending/other")
    causes = {}
    for p, rs in groups.items():
        c, d = (pooled(r[k] for r in rs) for k in ("counts", "detail"))
        t = "tage_training_"
        pending = sum(v for k, v in d.items() if k.startswith("ring:pending:"))
        other = sum(v for k, v in d.items() if k.startswith("ring:other:"))
        row(p, "/".join(str(d[f"eligible:{i}"]) for i in range(1, 4)) + "/" +
            str(sum(d[f"eligible:{i}"] for i in range(4, 9))), f'{d["taken"]}/{d["all_nt"]}/{d["truncated"]}',
            f'{c["btq_trained"]}/{c["btq_dropped"]}',
            f'{c[t+"provider_updates"]}/{c[t+"suppressed_provider_updates"]}',
            f'{c["tage_allocations"]}/{c[t+"suppressed_allocations"]}/{c["tage_allocation_failures"]}',
            f'{c["exit_retargets"]}/{c["exit_invalidations"]}', c["sequence_deepened"],
            f'{c["exit_merge_changes"]}/{c["positive_order_changes"]}', c[t+"incorrect_provider_writes"],
            f'{c[t+"stale_direction_operands"]}/{c[t+"stale_usefulness_operands"]}', f"{pending}/{other}")
        causes[p] = Counter({k.removeprefix("miss_t:"): v for k, v in d.items() if k.startswith("miss_t:")})
        assert sum(causes[p].values()) == c["bp_cond_misses_taken"]

    print("\nMissed T classes are exclusive in probe priority order. Available means a matching positive "
          "proposal existed. Prior loss is an observed disappearance of a matching positive. The after "
          "columns describe feedback for the previous taken at that start and PC, including warm-up. "
          "Pending means no earlier feedback was observed by lookup. These associations alone cannot prove causality.")
    keys = sorted(set().union(*causes.values()))
    header("|".join(["Profile", "Miss T", *keys]))
    for p, c in causes.items():
        row(p, sum(c.values()), *(c[k] for k in keys))

    print("\n### Bank activity\n")
    print("Banks are zero based. Probes count scored snapshots per deciding request for exit predictors "
          "and per reached conditional for direction predictors. Hit rates use probes. Alias hits differ "
          "from the installing key or history. Accuracy covers graded providers. Help/harm compares the "
          "raw provider with its saved alternate on observable evidence, including prefix credit where "
          "enabled. These counts describe local credit and cannot measure cycle impact. End occupancy pools final valid "
          "records over capacity. Allocations per thousand probes use measured writes. Reuse counts "
          "measured installs hit before cutoff. Mean lifetime covers only evicted or invalidated generations "
          "and may include warm-up. A dash denotes an empty denominator.")
    header("Profile|Bank/history|End occupancy|Probes|Hits|Hit rate|Aliases|Provider graded/selected|"
           "Accuracy|Help/harm|Writes|Allocations|Alloc/k|Evicted/invalidated|Reused/installed|Reuse|Mean cycles")
    for p, rs in groups.items():
        for entries in zip(*(r["banks"] for r in rs), strict=True):
            b = pooled(entries)
            row(p, f'{entries[0]["bank"]}/{entries[0]["history"]}', percent(b["occupied"], b["capacity"]),
                b["probes"], b["hits"], percent(b["hits"], b["probes"]), b["aliases"],
                f'{b["graded"]}/{b["providers"]}', percent(b["correct"], b["graded"]),
                f'{b["helpful"]}/{b["harmful"]}', b["writes"], b["allocations"],
                f'{1000*b["allocations"]/b["probes"]:.2f}' if b["probes"] else "—",
                f'{b["evictions"]}/{b["invalidations"]}', f'{b["reused"]}/{b["installs_observed"]}',
                percent(b["reused"], b["installs_observed"]),
                f'{b["lifetime_sum"]/b["lifetimes"]:.1f}' if b["lifetimes"] else "—")


def prior_refined(path):
    """Classify previous positive misses without using another request for training."""
    files = sorted(path.glob("*.refine.branches.json"))
    if not files:
        return
    print("\n## Archived positive study\n")
    print("Only the old refined windows enter these counts. Missed T categories are mutually "
          "exclusive in table order. Prior T means reached, irrespective of training.")
    header("Workload|No snapshot|First PC|First T|Other start|New H2|New H64|Same H64|Base T wins|All T wins")
    totals, ordinal, physical = Counter(), Counter(), Counter()
    keys = ("no_snap", "first", "first_t", "start", "h2", "h64", "repeat", "base", "wins")
    for file in files:
        c, seen = Counter(), set()
        for r in sorted(json.loads(file.read_text()), key=lambda r: r["index"]):
            pc, slot, history = r["pc"], r["slot"], r["history"]
            start = (r["start"], slot)
            contexts = (pc, ("T", pc), start, (*start, history & 3, 2), (*start, history, 64))
            if r["actual"] and r["miss"]:
                reason = "no_snap" if not r["snapshot"] else next(
                    (key for key, ctx in zip(keys[1:], contexts) if ctx not in seen), "repeat")
                c[reason] += 1
                assert all(h[1] != slot for h in r["hits"])
            if r["actual"]:
                seen.update(contexts)
                if not r["miss"]:
                    c["wins"] += 1
                    c["base"] += r["provider"] == 0
            seen.add(pc)
            if r["actual"] or slot == r["eligible"][-1]:
                ordinal[r["eligible"].index(slot)+1 if r["actual"] else 0] += 1
                physical[slot if r["actual"] else -1] += 1
            elif r["winner"] == slot:
                c["truncated"] += 1
        row(file.name.split(".")[0], *(c[k] for k in keys))
        totals.update(c)
    row("Total", *(totals[k] for k in keys))
    n = sum(ordinal.values())
    def entropy(counts):
        return -sum((k/n) * log2(k/n) for k in counts.values())

    print(f'\n{n} complete and {totals["truncated"]} censored requests. '
          f'Ordinal counts (0 means fall-through) {dict(sorted(ordinal.items()))}. '
          f'Unconditional entropies {entropy(ordinal):.3f} ordinal and {entropy(physical):.3f} physical bits.')


def outcomes(path, names, designs):
    """Pair reached branches and grade alternative paths only up to observed outcomes."""
    print("\n### Reached evidence by request\n")
    print("Paired wins/losses compare each reached direction to full TAGE. The remaining columns "
          "cover deciding exit requests. Provider classes E/F/P use the sequence encoding. "
          "Legacy signed prefixes retain P even at slot seven. An unknown alternate extends beyond "
          "the observed NT redirect. Replacing the winner with the saved alternate holds training "
          "and all other state fixed. A missing snapshot or a missing tagged provider has no alternate.")
    header("Profile|Wins/losses|Deciding drops|No snapshot/no provider misses|E/F/P selected|"
           "Wrong E/F/P|Correct prefix, suffix missed|Alt would help/hurt/unknown|Provider aliases/errors")
    source = path.parent / "screen" if path.name == "refine" else path
    differences = {}
    comparable = {}
    for p, spec in designs.items():
        c = Counter()
        t = spec["config"]["frontend"]["tage"]
        packed = t["record_mode"] == "exit_packed"
        for n in names:
            ref = json.loads((source / f"{n}.full.branches.json").read_text())
            data = ref if p == "full" else json.loads((path / f"{n}.{p}.branches.json").read_text())
            for a, b in zip(data, ref, strict=True):
                assert (a["index"], a["pc"], a["actual"]) == (b["index"], b["pc"], b["actual"])
                if a["miss"] != b["miss"]:
                    result = "lost" if a["miss"] else "won"
                    c[result] += 1
                    kind = ("different" if a["start"] != b["start"] else
                            "multi" if len(a["eligible"]) > 1 else "single")
                    if n != "nsichneu":
                        c[kind, result] += 1
                if not packed or not a["deciding"]:
                    continue
                c["drop"] += a["training"] == "drop"
                if a["provider"] is None:
                    c["fallback" if a["snapshot"] else "scrub"] += a["miss"]
                    continue
                _, s, confidence, _, alias = next(h for h in a["hits"] if h[0] == a["provider"])
                c["alias"] += alias
                c["aliased_error"] += alias and a["miss"]
                taken, slot, alt = a["actual"], a["slot"], a["alt"]
                kind = "E" if confidence >= 0 else "F" if t.get("sequence") and s == 7 else "P"
                c[kind] += 1
                if kind == "P" and slot > s:
                    c["suffix"] += a["miss"]
                else:
                    c["wrong" + kind] += a["miss"]
                bank = a["provider"]
                if not taken and slot != a["eligible"][-1] and (alt is None or alt > slot):
                    c["unknown"] += 1
                elif (alt == (slot if taken else None)) != (not a["miss"]):
                    key = "help" if a["miss"] else "hurt"
                    c[key] += 1
                    c[key, bank] += 1
        comparable[p] = [f'{c[k, "won"]}/{c[k, "lost"]}' for k in ("single", "multi", "different")]
        if packed:
            differences[p] = [c["hurt", i] - c["help", i] for i in range(len(t["tables"]))]

        def group(*keys):
            return "/".join(str(c[k]) for k in keys) if packed else "—"

        row(p, f'{c["won"]}/{c["lost"]}', group("drop"), group("scrub", "fallback"),
            group("E", "F", "P"), group("wrongE", "wrongF", "wrongP"), group("suffix"),
            group("help", "hurt", "unknown"), group("alias", "aliased_error"))


    print("\nPaired direction wins/losses excluding nsichneu, grouped by request identity. "
          "Identical starts can still have different incoming histories.")
    header("Profile|Same start, one conditional|Same start, multiple conditionals|Different starts")
    for p, values in comparable.items():
        row(p, *values)

    print("\nNet known correct exits gained by keeping the provider over its saved alternate. "
          "The optional PC-only bank appears first in refine. Unresolved outcomes are excluded.")
    header("Profile|Net correct by bank in increasing history order")
    for p, delta in differences.items():
        row(p, " / ".join(f"{v:+}" for v in delta))


def report(path):
    status = json.loads((path / "status.json").read_text())
    designs = json.loads((path / "designs.json").read_text())
    rows = (path / "rows.jsonl").read_text().splitlines() if status["completed"] else []
    assert len(rows) == status["completed"]
    if path.name == "refine":
        control = path.parent / "screen"
        designs = {"full": json.loads((control / "designs.json").read_text())["full"], **designs}
        rows.extend(line for line in (control / "rows.jsonl").read_text().splitlines()
                    if json.loads(line)["profile"] == "full")
    samples = {(r["name"], r["profile"]): r for r in map(json.loads, rows)}
    assert len(samples) == len(rows)
    names = [n for n in status["windows"] if all((n, p) in samples for p in designs)]
    title = {"screen": "Screening", "refine": "Refinement", "validate": "Validation"}[path.name]
    print(f"\n## {title} results\n")
    print(f'{status["completed"]} samples in {status["seconds"]:.2f} seconds. {len(names)} complete matched groups.')
    if status["missing"]:
        print("\nOnly complete groups enter comparisons. Missing", status["missing"], status["errors"])
    if path.name == "refine":
        print("The three full TAGE rows are reused from the screening stage.")
    storage(designs)
    if names:
        comparisons(designs, samples, names)
        windows(samples, names, designs)
        outcomes(path, names, designs)
        diagnostics({p: [samples[n, p] for n in names] for p in designs})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=BUILD / "exit-sequence")
    parser.add_argument("--stage", choices=("screen", "refine", "validate"))
    args = parser.parse_args()
    print("# Compressed exit prediction measurements")
    print("\nSee the [research report](EXIT_SEQUENCE_RESEARCH.md) for profiles, limitations and reproduction.")
    if not args.stage:
        prior_refined(args.out.parent / "positive-study")
    for stage in (args.stage,) if args.stage else ("screen", "refine", "validate"):
        report(args.out / stage)
