"""Print the matched full-run evidence for the positive-exit study. No simulation."""

import csv
import json
import math
from collections import Counter
from pathlib import Path
from statistics import geometric_mean

import yaml


ROOT = Path("build/simulation/benchmarks/tage-exit-compact-embench-2alu-rob32-prf64")
BLOCK = "basic_block_ooo_commit"
NORMAL = "normal_ooo"
PROFILES = {
    "Full": "full",
    "B": "vb_raw_first_start_tage",
    "B2": "vb_two_raw_first_start_tage",
    "Taken": "exit_1w",
    "Prefix": "exit_prefix_1w",
    "Merge": "small_merge",
    "Small": "small",
    "Weak": "vb_weak_alt_first_start_tage",
}


def load():
    """Match only saved points with the same workload, seed and measurement boundaries."""
    with (ROOT / "per_seed_results.csv").open() as stream:
        index = {}
        for row in csv.DictReader(stream):
            backend, variant = row["architecture"].split("@")
            key = row["benchmark"], backend, row["profile"].split(".")[0]
            assert key not in index and row["seed"] == "42"
            index[key] = variant
    workloads = sorted({w for w, _, _ in index})
    runs = {(b, p): {} for b in (BLOCK, NORMAL) for p in PROFILES}
    settings = {}
    for w in workloads:
        folder = ROOT / "individual_benchmarks" / w
        cfg = yaml.load((folder / "config.yaml").read_text(), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
        sim = cfg["simulation"]
        assert cfg["workload"]["region"] == "benchmark" and not sim["record_events"]
        assert sim["seed"] == 42 and sim["rob_size"] == 32 and cfg["execution"]["units"]["alu"]["count"] == 2
        work = set()
        for (backend, p), results in runs.items():
            variant = index[w, backend, PROFILES[p]]
            fe = cfg["frontend"]["variants"][variant]["frontend"]
            assert settings.setdefault(p, fe) == fe
            assert fe["tage_pc_mode"] == "fetch_start" and fe["fetch_width"] == 8
            for level in ("l0", "l1"):
                assert fe[level + "_btb"]["layout"] == "single" and fe[level + "_pc_mode"] == "bundle"
            path = folder / "individual_runs/point-0" / f"{backend}@{variant}" / "disabled/seed-42.json"
            r = json.loads(path.read_text())
            assert r["seed"] == 42 and r["warmup"]["instructions"] == sim["warmup_instructions"]
            work.add((r["committed"], r["counts"]["bp_cond_instructions"]))
            results[w] = r
        assert len(work) == 1, f"Unmatched work for {w}"
    assert dict(settings["Small"]["tage"], exit_tage_merge=True) == settings["Merge"]["tage"]
    assert dict(settings["B"]["tage"], direction_policy="weak_alt") == settings["Weak"]["tage"]
    return runs, len(index)


def table(header):
    print("\n| " + header + " |")
    print("|" + "---|" * (header.count("|") + 1))


def row(*fields):
    print("| " + " | ".join(map(str, fields)) + " |")


def totals(results):
    c = Counter()
    for r in results.values():
        c.update(r["counts"])
        c["cycles"] += r["cycles"]
        c["work"] += r["committed"]
    return c


def latency(results, key):
    hist = Counter()
    for r in results.values():
        hist.update(r["histograms"].get(key, {}))
    if not hist:
        return "—"
    return f"{sum(int(k) * v for k, v in hist.items()) / sum(hist.values()):.2f}"


def comparison(runs, backend):
    print(f"\n## {backend}")
    ref = runs[backend, "Full"]
    base = next(iter(ref.values()))["frontend"]
    table("Model | Direction bits | Saved | Total bits | Saved | IPC GM | IPC vs Full | Cycles | "
          "Conditional MPKI | Miss T | Miss NT | L1 / final / backend redirects")
    for p in PROFILES:
        group = runs[backend, p]
        c = totals(group)
        ipc = geometric_mean(r["ipc"] for r in group.values())
        ratio = geometric_mean(ref[w]["cycles"] / r["cycles"] for w, r in group.items())
        bits = []
        for field in ("hardware_direction_sram_bits", "hardware_selected_total_bits"):
            value, = {r["frontend"][field] for r in group.values()}
            bits.extend([value, f"{1 - value / base[field]:.2%}"])
        misses = c["bp_cond_misses_taken"] + c["bp_cond_misses_nt"]
        assert misses == c["bp_measured_mispredictions:conditional"]
        redirects = " / ".join(str(c["fe_redirects:" + k]) for k in ("l1", "final", "backend"))
        row(p, *bits, f"{ipc:.5f}", f"{ratio - 1:+.3%}", c["cycles"], f"{1000 * misses / c['work']:.3f}",
            c["bp_cond_misses_taken"], c["bp_cond_misses_nt"], redirects)


def losses(groups):
    print("\n## Block commit by workload\n")
    print("Δcycles is model minus Full. Each error cell counts missed T / false T on reached NT. "
          "The final columns compare both prefix models directly with single-record B.")
    profiles = ("Full", "B", "Prefix", "Merge", "Taken", "B2")
    table("Workload | Work | Cond | Full cycles | Full T/NT | " +
          " | ".join(p + " Δcycles | " + p + " T/NT" for p in profiles[1:]) + " | Prefix−B | Merge−B")
    for w, ref in groups["Full"].items():
        fields = []
        for p in profiles:
            c = Counter(groups[p][w]["counts"])
            cycles = groups[p][w]["cycles"]
            fields.extend([cycles if p == "Full" else f"{cycles - ref['cycles']:+}",
                           f"{c['bp_cond_misses_taken']}/{c['bp_cond_misses_nt']}"])
        row(w, ref["committed"], ref["counts"]["bp_cond_instructions"], *fields,
            *(f"{groups[p][w]['cycles'] - groups['B'][w]['cycles']:+}" for p in ("Prefix", "Merge")))
    print("\nLargest losses first. Positive log points are losses. For each workload the contribution "
          "is 100 × ln(model cycles / reference cycles) / workload count. "
          "Exponentiating the negative sum divided by 100 recovers the paired geometric IPC ratio.")
    for p, baseline in (("B", "Full"), ("Prefix", "Full"), ("Merge", "Full"), ("Prefix", "B"), ("Merge", "B")):
        cycles, logs = {}, {}
        for w, r in groups[p].items():
            ref = groups[baseline][w]["cycles"]
            cycles[w] = r["cycles"] - ref
            logs[w] = 100 * math.log(r["cycles"] / ref) / len(groups[p])
        print(f"\n**{p} relative to {baseline}** ({math.exp(-sum(logs.values()) / 100) - 1:+.3%} IPC, "
              f"{sum(cycles.values()):+} cycles)\n")
        for unit, values in (("Cycles", cycles), ("Log points", logs)):
            fmt = "+" if unit == "Cycles" else "+.3f"
            print(f"- {unit} — " + ", ".join(f"{w} {values[w]:{fmt}}" for w in sorted(values, key=values.get, reverse=True)))


def diagnostics(groups):
    print("\n## Saved block-commit diagnostics\n")
    print("Raw BIM errors − helpful overrides + harmful overrides equals conditional errors. "
          "This identity uses the reached slot's own BIM bit. Counts of different-tag bank conflicts, "
          "matching partial tags with different PC/history origins and missing providers include speculative lookups. "
          "They cannot be added to committed misses. A dash means unavailable.")
    table("Model | Raw BIM errors | Helpful | Harmful | Final errors | Different tags | Partial aliases | "
          "No eligible tagged exit | No allocation candidate | Blocked allocations | Merge changes")
    for p, results in groups.items():
        c = totals(results)
        miss = c["bp_measured_mispredictions:conditional"]
        bim = [c["bp_slot_bim_" + k] for k in ("misses", "helpful", "harmful")]
        assert c["bp_dir_predictions"] == c["bp_cond_instructions"]
        if p != "Full":
            assert bim[0] - bim[1] + bim[2] == miss
        packed = p in ("Prefix", "Merge", "Taken", "Small")
        row(p, *(bim if p != "Full" else ["—"] * 3), miss, c["record_tag_conflicts"] if p != "Full" else "—",
            c["exit_partial_aliases"] if packed else "—",
            c["tage_lookups"] - c["tage_provider_hits"] if packed else "—",
            c["exit_no_candidate"] if packed else "—", c["exit_blocked_allocations"] if packed else "—",
            c["exit_merge_changes"] if p == "Merge" else "—")
    print("\nMissing providers count eligible-region lookups without a tagged winner. No allocation candidate "
          "counts proven corrections without a saved victim, including cases that retarget instead. "
          "Blocked allocations count failures when a higher bank exists. These can overlap.\n")
    table("Model | Unchanged | U changed | Counter changed | Sign changed | Identity lost")
    for p in ("Prefix", "Merge", "Taken", "Small"):
        c = totals(groups[p])
        effects = [c["exit_suppressed_effect:" + k] for k in ("unchanged", "useful", "counter", "sign", "identity")]
        assert sum(effects) == c["tage_training_suppressed_provider_updates"]
        row(p, *effects)
    print("\nThe saved suppression diagnostics compare the resident provider with the original snapshot. "
          "Identity loss takes precedence over a change of sign, then counter, then U. Equal final contents "
          "cannot exclude an intervening replacement. No suppression is treated as a recoverable win.\n")
    table("Model | Correct path BTQ drops | Provider / allocation suppressed | Stale C / U | "
          "Flagged provider writes | History mismatch lookup / training | Mean L1 / final / backend delay | Recovery to issue")
    for p, results in groups.items():
        c = totals(results)
        t = {k.removeprefix("tage_training_"): v for k, v in c.items() if k.startswith("tage_training_")}
        row(p, c["btq_dropped_correct_path"], f"{t.get('suppressed_provider_updates', 0)} / {t.get('suppressed_allocations', 0)}",
            f"{t.get('stale_direction_operands', 0)} / {t.get('stale_usefulness_operands', 0)}",
            c["tage_training_incorrect_provider_writes"], f"{c['bp_ring_mismatch:lookup']} / {c['bp_ring_mismatch:train']}",
            " / ".join(latency(results, "fe_redirect_latency:" + k) for k in ("l1", "final", "backend")),
            latency(results, "recovery_to_first_correct_issue"))
    print("\nL1 and final delay start at request creation. Backend delay starts at detection. Recovery to issue "
          "counts cycles after redirection until the first correct issue. These latencies overlap other work. "
          "They provide no per-miss cycle attribution. Backend redirects also include non-conditionals.\n")
    print("Lookup disagreement compares the finite ring with speculative incoming history. Resolution may repair "
          "the ring ahead of redirection. Training checks its own saved history. The flagged-write diagnostic "
          "checks provider identity on Exit. Other models also flag stale operands that alter a write. "
          "These diagnostics do not establish a causal IPC gain.\n")
    print("No event streams or per-occurrence outcomes were saved. Dynamic PC pairing, conflict-caused misses, "
          "cold errors, correct prefixes followed by wrong suffixes, and the cost of individual drops or discarded "
          "alternates are unknown. Small versus Merge and B versus Weak isolate configured selection changes. "
          "Subsequent paths and training can diverge.")


def main():
    runs, count = load()
    groups = {p: runs[BLOCK, p] for p in PROFILES}
    work = totals(groups["Full"])
    warmup = sum(r["warmup"]["instructions"] for r in groups["Full"].values())
    print(f"# Saved full study\n\nSource `{ROOT}`. Read {count} per-seed index rows, resolved workload YAML and selected "
          "individual JSON results. The directory also contains summary CSV, Markdown and JSON reports, occupancy, "
          "speedup tables, plots and a dashboard. No replay.\n")
    print(f"Each profile covers {len(groups['Full'])} benchmark regions at seed 42, {warmup} warmup instructions "
          f"and {work['work']} measured instructions with {work['bp_cond_instructions']} conditionals. "
          "Counts match per workload. No dynamic work digest was saved. Eight-wide fetch, bundle-indexed "
          "single-exit L0/L1, fetch-start tagged tables, two ALUs and ROB 32. "
          "Both savings columns use Full as reference. Total is the saved integrated logical ledger. "
          "IPC uses equal workload weights and MPKI pools measured instructions.\n")
    for p, profile in PROFILES.items():
        print(f"- {p} — `{profile}`")
    for backend in (BLOCK, NORMAL):
        comparison(runs, backend)
    losses(groups)
    diagnostics(groups)


if __name__ == "__main__":
    main()
