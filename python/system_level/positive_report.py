"""Print matched positive_study results as Markdown without replaying any work."""
import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import geometric_mean

from .positive_study import BOUNDARY, BUILD, CONTROLS, HOLDOUT, PROFILES, SCREEN


def row(*values):
    print("", *values, "", sep="|")


def header(fields):
    print()
    row(*fields.split("|"))
    row(*(["---"] * (1 + fields.count("|"))))


def redirects(counts):
    return "/".join(str(counts["fe_redirects:" + stage]) for stage in ("l1", "final", "backend"))


def compare(title, workloads, profiles, samples, *, breakdown=True):
    print(f"\n## {title}\n")
    names = [n for n in workloads if all((n, p) in samples for p in profiles)]
    if not names:
        print("No complete matched groups.")
        return
    for name in names:
        base = samples[name, CONTROLS[0]]
        for p in profiles:
            r = samples[name, p]
            assert (r["n"], r["signature"]) == (base["n"], base["signature"])
            assert r["counts"].get("bp_cond_instructions", 0) == base["counts"].get("bp_cond_instructions", 0)
    n = sum(samples[name, CONTROLS[0]]["n"] for name in names)
    print(f"{n:,} committed instructions per design across {', '.join(names)}.")
    header("Profile|Cycles|IPC vs prefix|IPC vs vb|T misses|NT misses|MPKI|L1/final/backend|Worst vs prefix|Worst vs vb")
    totals = {}
    for p in profiles:
        group = [samples[name, p] for name in names]
        c = sum((Counter(r["counts"]) for r in group), Counter())
        totals[p] = c
        misses = sum(r["misses"] for r in group)
        assert misses == c["bp_cond_misses_taken"] + c["bp_cond_misses_nt"]
        ratios, worst = [], []
        for control in CONTROLS:
            ipc = {name: samples[name, control]["cycles"] / samples[name, p]["cycles"] for name in names}
            low = min(ipc, key=ipc.get)
            ratios.append(f"{geometric_mean(ipc.values())-1:+.3%}")
            worst.append(f"{low} {ipc[low]-1:+.3%}" if ipc[low] < 1 else "none")
        row(p, sum(r["cycles"] for r in group), *ratios, c["bp_cond_misses_taken"],
            c["bp_cond_misses_nt"], f"{1000*misses/n:.3f}", redirects(c), *worst)

    header("Profile|Provider writes|Suppressed|Allocations|Failed|Retargets|Invalidations|BTQ drops|"
           "Incorrect writes|Stale C/U|Ring mismatches pending/other lookup/non-lookup|Changed ranking")
    for p, c in totals.items():
        t = "tage_training_"
        pending = sum(samples[name, p]["detail"].get("history_mismatch:pending:lookup", 0) for name in names)
        other = sum(v for k, v in c.items() if k.startswith("bp_ring_mismatch:") and not k.endswith(":lookup"))
        row(p, c[t+"provider_updates"], c[t+"suppressed_provider_updates"], c["tage_allocations"],
            c["tage_allocation_failures"], c["exit_retargets"], c["exit_invalidations"], c["btq_dropped"],
            c[t+"incorrect_provider_writes"], f'{c[t+"stale_direction_operands"]}/{c[t+"stale_usefulness_operands"]}',
            f'{pending}/{c["bp_ring_mismatch:lookup"]-pending}/{other}', c["positive_order_changes"])

    if not breakdown:
        return
    header("Workload|Profile|N|Cycles|IPC|Δ cycles prefix/vb|Δ IPC prefix/vb|T/NT misses|L1/final/backend|"
           "First lookup/scored|Boundary cycle/N|No snapshot misses/branches|First misses/branches|Later misses/branches")
    for name in names:
        bases = [samples[name, control]["cycles"] for control in CONTROLS]
        for p in profiles:
            r = samples[name, p]
            c, d, cycles = Counter(r["counts"]), Counter(r["detail"]), r["cycles"]
            row(name, p, r["n"], cycles, f'{r["n"]/cycles:.5f}', "/".join(f"{cycles-b:+}" for b in bases),
                "/".join(f"{b/cycles-1:+.3%}" for b in bases), f'{c["bp_cond_misses_taken"]}/{c["bp_cond_misses_nt"]}',
                redirects(c), f'{d.get("first_usable_cycle", "—")}/{d.get("first_scored_cycle", "—")}',
                f'{c["boundary_cycle"]}/{c["boundary_committed"]}' if c["boundary_committed"] else "—",
                f'{d["no_snapshot_miss"]}/{d["no_snapshot"]}', f'{d["first_miss"]}/{d["first_cond"]}',
                f'{d["post_miss"]}/{d["post_cond"]}')


def opportunities(branches, profile):
    """Score a bypassed positive proposal only at an actually reached slot."""
    threshold = {"vb": 4, "prefix": 0}.get(profile, 1)
    counts = Counter()
    for b in branches:
        missed_t = b["miss"] and b["actual"]
        if missed_t and b["slot"] in b.get("early", {}).values():
            counts["early_hit"] += 1
        if b["miss"] and b.get("partial_aliases"):
            counts["alias"] += 1
        if not b["snapshot"]:
            counts["missing"] += missed_t
            continue
        positive = any(slot == b["slot"] and c >= threshold for _, slot, c, _ in b["hits"])
        if missed_t:
            counts["hit" if positive else "absent"] += 1
        if positive and b["winner"] is not None and b["winner"] > b["slot"]:
            counts["hurt" if b["actual"] else "help"] += 1
    return counts


def branch_report(path, samples, frozen):
    print("\n## Reached conditional evidence\n")
    print("Each pair uses the same workload, committed index, PC and outcome. Fixed and lost count individual "
          "direction errors. A positive tag at a missed taken slot is an upper bound on selection opportunities. "
          "Skipping a tagged positive for a later exit helps on an actual NT and hurts on an actual T at that "
          "earlier slot. These counts overlap missed T and cannot establish cycle cost. A false taken before "
          "the last eligible conditional truncates evidence. Early hits match the physical slot in either "
          "BTB proposal. Alias counts flag a miss in a request with any partial-tag alias, including "
          "nonwinning banks. Both diagnostics overlap the miss counts.")
    header("Workload|Profile|Fixed/lost vs prefix|Fixed/lost vs vb|Missed T with/without positive tag|"
           "Missed T without snapshot|Skipped earlier positive NT/T|Truncated NT|Missed T with early hit|"
           "Miss in aliased request|0x103cc misses/seen|0x103dc misses/seen")
    examples, attribution = {}, {}
    for (name, p), r in samples.items():
        branches = json.loads((path / f"{name}.{p}.branches.json").read_text())
        assert len(branches) == r["counts"].get("bp_cond_instructions", 0)
        pairs = []
        for control in CONTROLS:
            if (name, control) not in samples:
                pairs.append("—")
                continue
            baseline = json.loads((path / f"{name}.{control}.branches.json").read_text())
            fixed = lost = 0
            for old, new in zip(baseline, branches, strict=True):
                assert all(old[k] == new[k] for k in ("index", "pc", "actual"))
                if old["miss"] == new["miss"]:
                    continue
                fixed += old["miss"]
                lost += new["miss"]
                if p in frozen and old["snapshot"] and new["snapshot"]:
                    key = p, control, "lost" if new["miss"] else "fixed"
                    rank = (new["index"] >= BOUNDARY, old["start"] == new["start"],
                            old["history"] == new["history"], bool(new["hits"]))
                    if key not in examples or rank > examples[key][0]:
                        examples[key] = (rank, name, old, new)
            assert fixed-lost == samples[name, control]["misses"]-r["misses"]
            pairs.append(f"{fixed}/{lost}")
        o = opportunities(branches, p)
        assert o["hit"]+o["absent"]+o["missing"] == r["counts"].get("bp_cond_misses_taken", 0)
        if p in CONTROLS + frozen:
            c = attribution.setdefault(p, Counter())
            seen = set()
            for branch in branches:
                fresh = branch["pc"] not in seen
                seen.add(branch["pc"])
                if not branch["miss"]:
                    continue
                c["first"] += fresh
                if not branch["snapshot"]:
                    c["missing"] += 1
                elif branch["provider"] is None:
                    c["absent"] += 1
                else:
                    _, slot, counter, _ = next(h for h in branch["hits"] if h[0] == branch["provider"])
                    if p == "prefix" and counter < 0 and slot < branch["slot"]:
                        # Reaching this later slot proves all the earlier conditionals fell through.
                        c["suffix"] += 1
                    elif counter < (4 if p == "vb" else 0):
                        c["negative"] += 1
                    else:
                        c["positive"] += 1
        d = Counter(r["detail"])
        row(name, p, *pairs, f'{o["hit"]}/{o["absent"]}', o["missing"], f'{o["help"]}/{o["hurt"]}', d["truncated"],
            o["early_hit"], o["alias"] if any(b.get("partial_aliases") is not None for b in branches) else "—",
            *(f'{d[k+"_miss"]}/{d[k+"_seen"]}' if d[k+"_seen"] else "—" for k in ("0x103cc", "0x103dc")))

    print("\n### Disjoint miss classification\n")
    print("A reached miss is assigned to the original provider, or to fallback on a miss. "
          "A correct negative prefix with an error later in the request has its own column. "
          "First occurrence at a static PC overlaps these categories. It is a cold-start indicator only.")
    header("Profile|No snapshot|No provider|Positive wrong|Negative wrong|Suffix after correct prefix|First occurrence")
    for p, c in attribution.items():
        parts = [c[k] for k in ("missing", "absent", "positive", "negative", "suffix")]
        assert sum(parts) == sum(r["misses"] for (_, name), r in samples.items() if name == p)
        row(p, *parts, c["first"])

    print("\n### Matched examples with both snapshots\n")
    print("Each hit lists the zero-based bank, physical slot, counter and usefulness. A dash means no conditional exit.")
    for (p, control, outcome), (_, name, old, new) in sorted(examples.items()):
        print(f'\n- {p} {outcome} vs {control} on {name}, committed index {new["index"]}, '
              f'PC {new["pc"]:#x}, actual {"T" if new["actual"] else "NT"}.')
        for profile, b in ((control, old), (p, new)):
            winner = b["winner"] if b["winner"] is not None else "—"
            print(f'  - {profile} fetched {b["start"]:#x} with history {b["history"]:#x}, '
                  f'hits `{b["hits"]}`, BIM `{b["bim_counters"]}`, provider {b["provider"]}, exit {winner}.')


def previous_windows(samples, designs, profiles):
    """Use saved cold controls only when work hashes and execution settings agree."""
    root = BUILD / "compact-exit"
    if not (root / "rows.jsonl").is_file() or not (root / "designs.json").is_file():
        return
    saved = json.loads((root / "designs.json").read_text())
    if not {"full", "small_merge"} <= saved.keys():
        return
    reference = designs["prefix"]["config"]
    for name in ("full", "small_merge"):
        cfg = saved[name]["config"]
        if any(cfg[k] != reference[k] for k in ("simulation", "execution", "memory", "basic_block", "branch", "smt")):
            return
        if any(v != reference["frontend"][k] for k, v in cfg["frontend"].items() if k not in ("tage", "bim")):
            return
    if dict(saved["small_merge"]["config"]["frontend"]["tage"], positive=None) != reference["frontend"]["tage"]:
        return
    prior = {(r["name"], r["profile"]): r for r in map(json.loads, (root / "rows.jsonl").read_text().splitlines())}
    matched = []
    for name in SCREEN + HOLDOUT:
        if any((name, p) not in samples for p in profiles):
            continue
        r = samples[name, "prefix"]
        old = [prior.get((name, p)) for p in ("full", "small_merge")]
        if any(not x or x["n"] != r["n"] or
               any(r["signature"][k] != x["signature"][k] for k in ("entry", "elf", "work")) for x in old):
            continue
        assert (r["cycles"], r["misses"]) == (old[1]["cycles"], old[1]["misses"])
        matched.append(name)
    if not matched:
        return
    print("\n## Matched cold controls from compact-exit\n")
    print("Matching entry, ELF, work including timing draws, resources and original compact prefix cycles and "
          "misses for " + ", ".join(matched) + ". No additional simulation.")
    header("Workload|Saved full cycles|Saved full misses|" + "|".join(p+" Δcycles" for p in profiles))
    for name in matched:
        full = prior[name, "full"]
        row(name, full["cycles"], full["misses"], *(samples[name, p]["cycles"]-full["cycles"] for p in profiles))
    header("Window group|Profile|Cycles|Conditional MPKI|IPC vs saved full")
    for omit in (False, True):
        group = [n for n in matched if not omit or n != "nsichneu"]
        if not group or omit and group == matched:
            continue
        base = [prior[n, "full"] for n in group]
        for p in ("full", *profiles):
            rs = base if p == "full" else [samples[n, p] for n in group]
            ratio = geometric_mean(a["cycles"]/b["cycles"] for a, b in zip(base, rs))
            mpki = 1000 * sum(r["misses"] for r in rs) / sum(r["n"] for r in rs)
            row("Except nsichneu" if omit else "Matched", p, sum(r["cycles"] for r in rs),
                f"{mpki:.3f}", f"{ratio-1:+.3%}")


def report(path):
    status = json.loads((path / "status.json").read_text())
    designs = json.loads((path / "designs.json").read_text())
    rows = (path / "rows.jsonl").read_text().splitlines() if status["completed"] else []
    samples = {(r["name"], r["profile"]): r for r in map(json.loads, rows)}
    assert len(samples) == len(rows) == status["completed"]
    frozen = tuple(status["freeze"] or ())
    print("# Compact positive-exit study\n")
    print(f'{len(rows)} samples in {status["seconds"]:.2f} seconds. Frozen candidates — {", ".join(frozen) or "none"}.')
    if status["missing"]:
        print("Missing samples", status["missing"], status["errors"])
    print(f"Only complete groups enter aggregate comparisons. IPC changes use paired geometric means. "
          f"MPKI pools conditional misses per 1,000 commits. Cycle deltas subtract the control. "
          f"Startup covers the first {BOUNDARY} commits. Lookup cycles denote the first usable response and "
          "first scored snapshot by request cycle. The boundary shows the first block publication crossing "
          "that index, including any overhang. No startup cycles are subtracted. Changed ranking counts "
          "speculative proposals differing from longest history. Version B counts stale counters in "
          "incorrect writes, whereas Exit checks identity. Compare stale operands separately.")
    header("Profile|Direction SRAM|Other SRAM|Outputs|Other registers including BTQ|Total bits")
    for p, d in designs.items():
        groups = d["groups"]
        direction = groups["direction"]["sram_bits"]
        bits = [direction, sum(g["sram_bits"] for g in groups.values()) - direction,
                sum(g["output_bits"] for g in groups.values()), sum(g["reg_bits"] for g in groups.values())]
        assert sum(bits) == d["total"]
        row(p, *bits, d["total"])
    compare("Screen and refinement", SCREEN, PROFILES, samples)
    if frozen:
        compare("Held-out validation", HOLDOUT, CONTROLS + frozen, samples)
        compare("Held-out sensitivity excluding nsichneu", HOLDOUT[:-1], CONTROLS + frozen, samples, breakdown=False)
        compare("Combined finalists including selection data", SCREEN + HOLDOUT, CONTROLS + frozen, samples,
                breakdown=False)
        compare("Combined sensitivity excluding nsichneu", SCREEN + HOLDOUT[:-1], CONTROLS + frozen, samples,
                breakdown=False)
        previous_windows(samples, designs, CONTROLS + frozen)
    branch_report(path, samples, frozen)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=BUILD / "positive-study")
    report(parser.parse_args().out)
