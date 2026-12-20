"""Render matched cycle, replay and directed tables from training_study output."""
from collections import Counter, defaultdict
import json
from statistics import geometric_mean

from .training_study import OUT


def read(labels):
    result = {}
    for label in labels.split():
        directory = OUT / label
        specs = json.loads((directory / "designs.json").read_text())
        with (directory / "rows.jsonl").open() as stream:
            for line in stream:
                r = json.loads(line)
                spec = specs[r["profile"]]
                r.update(bits=spec["bits"], total=spec["total"])
                result[r["profile"], r["name"]] = r
    return result


def row(*cells):
    print("|" + "|".join(map(str, cells)) + "|")


def header(labels):
    print()
    print("|" + labels + "|")
    row(*(["---"] * (labels.count("|")+1)))


def sums(rows, key):
    return sum((Counter(r[key]) for r in rows), Counter())


def pct(n, d):
    return f"{100*n/d:.2f}" if d else "–"


def cycles(title, samples, exclusions=()):
    print("\n##", title)
    by_model = defaultdict(dict)
    matched = {}
    for (model, name), r in samples.items():
        if name not in exclusions:
            work = r["signature"], r["n"], r["digest"]
            assert matched.setdefault(name, work) == work
            by_model[model][name] = r
    for rs in by_model.values():
        assert rs.keys() == matched.keys()
    print("\nMeasured instructions per model", sum(r["n"] for r in by_model["full"].values()))

    def performance():
        header("Window|Model|Cycles|IPC|vs full %|vs prefix %|vs vb %|MPKI|Miss T/NT|Exit %|L0 %|L1 %|L1/final/backend redirects|Direction/total bits")

    def line(program, model, rs):
        c, d = sums(rs, "counts"), sums(rs, "detail")
        n = sum(r["n"] for r in rs)
        misses = sum(r["misses"] for r in rs)
        assert misses == d["requests"] - d["correct_exit"]
        ratios = [geometric_mean(by_model[b][r["name"]]["cycles"]/r["cycles"] for r in rs)
                  for b in ("full", "prefix", "vb")]
        row(program, model, sum(r["cycles"] for r in rs), f'{geometric_mean(r["ipc"] for r in rs):.5f}',
            *(f"{100*(v-1):+.3f}" for v in ratios), f"{1000*misses/n:.3f}",
            f'{c["bp_cond_misses_taken"]}/{c["bp_cond_misses_nt"]}', pct(d["correct_exit"], d["requests"]),
            *(pct(c[f"bp_{k}_correct"], c[f"bp_{k}_predictions"]) for k in ("l0", "l1")),
            "/".join(str(c["fe_redirects:"+k]) for k in ("l1", "final", "backend")),
            f'{rs[0]["bits"]}/{rs[0]["total"]}')

    performance()
    for model, rs in by_model.items():
        line("GM", model, list(rs.values()))
    if exclusions:
        return
    print("\n### Measured events and final occupancy")
    header("Model|Ncond|Decisions|Truncated|BTQ drops|Tagged ops|Installs|Retargets|Extend/promote|Wrong/graded|Invalid T/L0/L1|Skipped same|Tagged R/W|BIM R/W|L1 R/W|EBTB R/W|Helpful/harmful final|C histogram|U histogram")
    for model, samples in by_model.items():
        c = sums(samples.values(), "counts")
        d = sums(samples.values(), "detail")

        def fields(*names):
            return "/".join(str(c[k]) for k in names)

        row(model, c["bp_cond_instructions"], d["requests"], d["truncated"], c["btq_dropped_correct_path"],
            c["tage_training_operations"], c["tage_allocations"], c["exit_retargets"],
            fields("compatible_extension", "compatible_promotion"), fields("promotion_wrong", "promotion_graded"),
            fields("exit_invalidations", "l0_btb_invalidations", "l1_btb_invalidations"), c["exit_silent"],
            f'{d["tag_reads"]}/{c["tage_training_writes"]}', f'{d["bim_reads"]}/{d["bim_writes"]}',
            fields("ebtb_lookup_requests", "l1_btb_payload_writes"), fields("ebtb_lookup_requests", "ebtb_writes"),
            fields("bp_override_useful:final", "bp_override_harmful:final"),
            "/".join(str(d[f"C{i}"]) for i in (range(8) if model in ("full","vb") else range(-4,4))),
            "/".join(str(d[f"U{i}"]) for i in range(4)))
    print("\n### Per workload")
    performance()
    for program in matched:
        for model, rs in by_model.items():
            line(program, model, [rs[program]])


def compare_replay(title, data):
    print("\n##", title)
    names = list(dict.fromkeys(name for _, name in data))
    print("\nMiss vector order is", ", ".join(names))
    header("Model|Immediate|Total|Delayed|Total|T/NT|Reached|Tagged ops|Allocations|Retargets|Extend/promote|Writes|BTQ drops")
    for p in dict.fromkeys(p for p, _ in data):
        rows = [data[p, n] for n in names]
        c = sums(rows, "4")
        parts = []
        for delay in ("0", "4"):
            vector = [r[delay]["miss"] for r in rows]
            parts.extend(["/".join(map(str, vector)), sum(vector)])
        row(p, *parts, f'{c["miss_t"]}/{c["miss"]-c["miss_t"]}', c["seen"], c["tage_training_operations"],
            c["tage_allocations"], c["exit_retargets"], f'{c["compatible_extension"]}/{c["compatible_promotion"]}',
            c["tage_training_writes"], c["btq_dropped_correct_path"])


def situations():
    data = read("synth")
    cases = list(dict.fromkeys(n for _, n in data))
    print("\n## Synthetic misses per 64 requests")
    for subset in (cases[:15], cases[15:]):
        header("Model|" + "|".join(subset))
        for p in dict.fromkeys(p for p, _ in data):
            row(p, *(data[p, n]["counts"]["miss"] for n in subset))
    print("\n## Worked traces")
    print("\nEach cell triple is slot/C/U. Dash denotes no exit, provider or installation. T and N show only observed lanes. "
          "The left payload is the resident at provider service. Prediction used the earlier snapshot. A stale flag means the write was refused.")
    for case, model, start, end in (("G","short_guard",0,8), ("J","short_guard",0,8), ("J","stay",0,8),
                                    ("N","short_guard",0,6), ("T","short_guard",14,22), ("T","incremental",15,22),
                                    ("AC","short_guard",0,5), ("Y","short_guard",0,10), ("AD","short_guard",16,22)):
        print("\n###", case, model)
        header("i|Start/H|Winner|Observed|Provider|Alt|Before|After|Install|Victim replaced|Stale|Miss")
        for r in data[model, case]["steps"][start:end]:
            def value(k):
                v = r.get(k)
                return "–" if v is None else v

            observed = " ".join(str(s) + ("T" if taken else "N") for s, taken in r["observed"])
            row(r["i"], r["pc"] + "/" + r["h"], value("winner"), observed, value("provider"),
                *(value(k) for k in ("alt", "before", "after", "allocation", "replaced", "stale", "miss")))


if __name__ == "__main__":
    print("""# Training measurements

See [methods and interpretation](TRAINING.md). Cycle GM is geometric IPC and paired geometric change.
MPKI and accuracy pool their own denominators. L0/L1 score direction plus target per scored CFI.
Invalid T means tagged record invalidation. Retarget includes compatible expansion. Wrong/graded counts
the first gradable authorized provider feedback after promotion, including outstanding promotions from warm-up.
Unreused promotions and replacements are censored. Histograms use C from −4 through 3 (0 through 7 for full and vb)
and U from 0 through 3, summing final live entries. Reads include speculative launches after scrub.
The two BIM planes count as one logical access. L1 and EBTB share a request, writes count payload updates.
All replay columns after the immediate total use four-request delay. Replay produces no IPC.""")
    dev = read("direction iteration isolate l0 l1 combos")
    held = read("validation statemate")
    cycles("Held out", held)
    cycles("Held out without nsichneu", held, ("nsichneu",))
    cycles("Held out without nsichneu or statemate", held, ("nsichneu", "statemate"))
    cycles("Development", dev)
    compare_replay("Trace screening", read("replay2 additions"))
    compare_replay("Additional regions", read("pressure additions2"))
    situations()
