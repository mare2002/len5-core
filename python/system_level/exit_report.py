"""Read a completed exit_study directory. Print paired comparisons without replay."""
from collections import Counter
import json
from pathlib import Path
from statistics import geometric_mean
import sys

from .exit_study import BUILD, CONTROLS, HOLDOUT, SCREEN


def report(path):
    status = json.loads((path/"status.json").read_text())
    designs = json.loads((path/"designs.json").read_text())
    rows = [json.loads(line) for line in (path/"rows.jsonl").read_text().splitlines()]
    samples = {(r["name"], r["profile"]): r for r in rows}
    assert len(samples) == len(rows) == status["completed"]
    chosen = status["freeze"]
    print("# Cold Exit TAGE comparison\n")
    print(f'{len(samples)} samples in {status["seconds"]:.2f} seconds. The frozen profile was `{chosen}`.')
    print("One worker, seed 42, no warm-up, first timed call capped at 3,000 commits.")
    print("E denotes the signed Exit control and F denotes full TAGE. Both use fetch-start.")
    print("IPC changes are geometric means of paired ratios. MPKI pools conditional misses per 1,000 commits.")
    print("Cycle deltas are candidate minus control. Redirects are L1 / final / backend.")
    print("Only complete groups appear below. Missing samples are listed separately.")
    print("\n## Logical storage in bits\n")
    print("|Design|Direction SRAM|Other SRAM|Outputs|Bypass|Scrub, folds, maintenance and control|BTQ|Frontend|Other registers|Total|")
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for k, d in designs.items():
        groups = d["groups"]
        direction = groups["direction"]
        bypass = sum(m["array_bits"] for n,m in d["ledger"].items()
                     if n.endswith("_forward") and m["group"] == "direction")
        bits = [direction["sram_bits"], sum(g["sram_bits"] for g in groups.values())-direction["sram_bits"],
                sum(g["output_bits"] for g in groups.values()), bypass, direction["reg_bits"]-bypass,
                groups["btq"]["reg_bits"], groups["frontend"]["reg_bits"],
                sum(g["reg_bits"] for key,g in groups.items() if key not in ("direction","btq","frontend"))]
        assert sum(bits) == d["total"]
        print("", k, *bits, d["total"], "", sep="|")

    def compare(title, workloads, profiles):
        print(f"\n## {title}\n")
        missing = [(name,k) for name in workloads for k in profiles if (name,k) not in samples]
        if missing:
            print("Missing", missing)
        names = [n for n in workloads if all((n,k) in samples for k in profiles)]
        if not names:
            return
        for name in names:
            control = samples[name,CONTROLS[0]]
            for k in profiles:
                r = samples[name,k]
                assert control["n"] == r["n"] and control["signature"] == r["signature"]
                assert control["counts"]["bp_cond_instructions"] == r["counts"]["bp_cond_instructions"]
        n = sum(samples[name,CONTROLS[0]]["n"] for name in names)
        print(f"{n:,} matched instructions per design.\n")
        print("|Design|Cycles|IPC vs E|IPC vs F|T misses|NT misses|MPKI|Redirects|Worst IPC vs E|Worst IPC vs F|")
        print("|---|---:|---:|---:|---:|---:|---:|---:|---|---|")
        points = {}
        for k in profiles:
            group = [samples[name,k] for name in names]
            c = sum((Counter(r["counts"]) for r in group), Counter())
            cycles = sum(r["cycles"] for r in group)
            misses = sum(r["misses"] for r in group)
            points[k] = (geometric_mean(r["cycles"]/r["n"] for r in group), misses, designs[k]["total"])
            ratios, worst = [], []
            for base in CONTROLS:
                rel = {r["name"]:samples[r["name"],base]["cycles"]/r["cycles"] for r in group}
                low = min(rel, key=rel.get)
                ratios.append(f"{geometric_mean(rel.values())-1:+.3%}")
                worst.append(f"{low} {rel[low]-1:+.3%}" if rel[low] < 1 else "none")
            redirects = "/".join(str(c["fe_redirects:"+s]) for s in ("l1","final","backend"))
            print("", k, cycles, *ratios, c["bp_cond_misses_taken"], c["bp_cond_misses_nt"],
                  f"{1000*misses/n:.3f}", redirects, *worst, "", sep="|")
        frontier = [k for k,point in points.items() if not any(
            p != point and all(x <= y for x,y in zip(p,point)) for p in points.values())]
        print("\nPareto frontier for geometric IPC, MPKI and total logical bits —", ", ".join(frontier))
        print("\n|Workload|Design|Commits|Cycles|IPC|Δ cycles E|Δ cycles F|Δ IPC E|Δ IPC F|T / NT misses|Redirects|Replacements|")
        print("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for name in names:
            for k in profiles:
                r = samples[name,k]
                c = Counter(r["counts"])
                base = [samples[name,key]["cycles"] for key in CONTROLS]
                cycles = r["cycles"]
                redirects = "/".join(str(c["fe_redirects:"+s]) for s in ("l1","final","backend"))
                print("", name, k, r["n"], cycles, f'{r["n"]/cycles:.5f}', *(cycles-b for b in base),
                      *(f"{b/cycles-1:+.3%}" for b in base),
                      f'{c["bp_cond_misses_taken"]}/{c["bp_cond_misses_nt"]}', redirects,
                      c["tage_replacements"], "", sep="|")

    compare("Screen and refinement", SCREEN, list(designs))
    compare("Held-out validation", HOLDOUT, (*CONTROLS, chosen))
    compare("Combined, includes selection data", SCREEN+HOLDOUT, (*CONTROLS, chosen))


if __name__ == "__main__":
    report(Path(sys.argv[1]) if len(sys.argv) > 1 else BUILD/"compact-exit")
