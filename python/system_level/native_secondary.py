"""Serial bounded capacity ablations, after the original-depth primary study."""
from . import native_study as native  # sets all library thread limits before imports

import gc
from collections import Counter
from hashlib import sha256
import json
from statistics import geometric_mean

from .config import configure, variant_config
from .frontend import PredictorSet
from .predictor_hardware import hardware_estimate


OUT = native.BUILD / "native-secondary-v1"
STAGES = {"dev": native.STAGES["dev"], "mid": native.STAGES["mid"], "warm": (native.DEV, 1000, 3000)}
CONTROLS = ("full", "edge", "agree", "small", "small_prefix")
QUARTER = [n//4 for n in native.DEPTH]
TRIM = [32, 64, 64, 32, 32, 16]
# The first seven lines complete the three-factor design with edge.
CASES = {
    "edge_h": (native.DEPTH, 2048, 4),
    "edge_b": (native.DEPTH, 512, 1),
    "edge_q": (QUARTER, 2048, 1),
    "edge_bh": (native.DEPTH, 512, 4),
    "edge_qh": (QUARTER, 2048, 4),
    "edge_qb": (QUARTER, 512, 1),
    "edge_qbh": (QUARTER, 512, 4),
    "edge_half": ([n//2 for n in native.DEPTH], 2048, 1),
    "edge_m": (native.DEPTH, 1024, 1),
    "edge_qmh": (QUARTER, 1024, 4),
    "edge_trim_bh": (TRIM, 512, 4),
    "edge_trim_mh": (TRIM, 1024, 4),
    "agree_qbh": (QUARTER, 512, 4),
    "agree_qmh": (QUARTER, 1024, 4),
    "agree_trim_bh": (TRIM, 512, 4),
    "agree_trim_mh": (TRIM, 1024, 4),
}


def design(name, warm):
    if name in CONTROLS:
        return native.design(name, warm)
    depths, entries, hysteresis = CASES[name]
    base = name.split("_")[0]
    raw, profiles = native.options()
    p = profiles[base]
    p.update(name=name, sets=depths, bim=dict(entries=entries))
    p["predictor"]["hysteresis"] = hysteresis
    raw["branch_prediction"]["profiles"] = [p]
    raw["simulation"]["warmup_instructions"] = warm
    cfg = configure(raw)
    arch, = cfg["architectures"]["enabled"]
    d = variant_config(cfg, arch)
    d["frontend"].pop("variants")
    # Check the complete effective config against the matched native control.
    _, reference = native.design(base, warm)
    control = reference["config"]
    f = control["frontend"]
    for bank, rows in zip(f["tage"]["tables"], depths, strict=True):
        bank["entries"] = rows
    f["tage"]["exit_tage_hysteresis"] = hysteresis
    f["bim"]["entries"] = entries
    control["architectures"] = d["architectures"]
    assert d == control and not f["tage"]["sequence"]["fold"]
    hw = hardware_estimate(d)
    layout = hw["layouts"]["selected"]
    bits = layout["groups"]["direction"]["sram_bits"]
    assert bits == sum(n*(tag+9) for n, tag in zip(depths, native.TAGS)) + entries + entries//hysteresis
    return cfg, dict(arch=arch, config=d, bits=bits, total=layout["total_bits"], btq=hw["btq"])


def save(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj))
    tmp.replace(path)


def inspect_aliases(best):
    """Post-selection diagnostic. Map the same observed inputs through both bank hashes."""
    path = OUT / "matmult-aliases.json"
    if path.exists():
        assert json.loads(path.read_text())["profile"] == best
        return
    bench = "matmult-int"
    offsets, warm, n = STAGES["mid"]
    cfg, spec = design(best, warm)
    data = native.cached(bench, cfg, offsets[bench], n)
    row, obs = native.sample(bench, best, spec["arch"], cfg, data)
    old = json.loads((OUT / "mid" / f"{bench}.{best}.json").read_text())
    assert all(old[k] == row[k] for k in ("signature", "cycles", "misses", "counts"))
    native_spec = native.design(best.split("_")[0], warm)[1]
    compact, original = [PredictorSet(s["config"]["frontend"], native.SEED, "alias").tage
                         for s in (spec, native_spec)]
    groups = {}
    for r in obs:
        if not r["deciding"] or r["provider"] != 5:
            continue
        pc, history = r["start"], r["history"]
        alias = next(h[-1] for h in r["hits"] if h[0] == 5)
        key = (pc, history, compact.location(5, pc, history), original.location(5, pc, history))
        g = groups.setdefault(key, Counter())
        g.update(occurrences=1, alias=int(alias), misses=int(r["miss"]), taken=int(r["actual"]))
    save(path, dict(profile=best, contexts=[dict(pc=hex(pc), history=hex(h), compact=a, native=b, **counts)
                                           for (pc, h, a, b), counts in groups.items()]))


def run(stage, profiles):
    offsets, warm, n = STAGES[stage]
    folder = OUT / stage
    folder.mkdir(parents=True, exist_ok=True)
    previous = folder if stage == "warm" else native.ROOT / {"dev": "controls", "mid": "phase"}[stage]
    specs = {name: design(name, warm) for name in profiles}
    save(folder / "designs.json", {k: v[1] for k, v in specs.items()})
    results = {name: [] for name in profiles}
    for bench, offset in offsets.items():
        data = native.cached(bench, specs[profiles[0]][0], offset, n)
        stream = None
        for name, (cfg, spec) in specs.items():
            path = folder / f"{bench}.{name}.json"
            old = previous / path.name
            digest = sha256(json.dumps(spec["config"], sort_keys=True).encode()).hexdigest()
            if path.exists() or old.exists():
                row = json.loads((path if path.exists() else old).read_text())
                assert row["fingerprint"] == digest
            else:
                row, obs = native.sample(bench, name, spec["arch"], cfg, data)
                row["stream"] = sha256(str([(r["index"], r["pc"], r["actual"]) for r in obs]).encode()).hexdigest()
                row.update(fingerprint=digest, bits=spec["bits"], total=spec["total"])
            assert row["signature"] == data[-1] and row["warmup"] == warm and row["n"] == n
            assert (row["bits"], row["total"]) == (spec["bits"], spec["total"])
            assert (bench, name) == (row["name"], row["profile"])
            if name != "full":
                c = row["counts"]
                assert row["misses"] == (c.get("bp_slot_bim_misses", 0) - c.get("bp_slot_bim_helpful", 0)
                                         + c.get("bp_slot_bim_harmful", 0) + row["detail"].get("no_snapshot_miss", 0))
            if stream is None:
                stream = row["stream"]
            assert row["stream"] == stream
            if not path.exists():
                save(path, row)
                print(stage, bench, name, row["cycles"], row["misses"], flush=True)
            results[name].append(row)
            gc.collect()
    metrics = {}
    for name, rows in results.items():
        counts = [r["counts"] for r in rows]
        metrics[name] = dict(bits=rows[0]["bits"], total=rows[0]["total"],
                             geo=geometric_mean(r["ipc"] for r in rows),
                             cycles=sum(r["cycles"] for r in rows),
                             mpki=1000*sum(r["misses"] for r in rows)/sum(r["n"] for r in rows),
                             evictions=sum(b.get("evictions", 0) for r in rows for b in r["banks"]))
        if name != "full":
            metrics[name].update(bim=sum(c.get("bp_slot_bim_misses", 0) for c in counts),
                                 overrides=sum(c.get("bp_slot_bim_helpful", 0) - c.get("bp_slot_bim_harmful", 0)
                                               for c in counts),
                                 missing=sum(r["detail"].get("no_snapshot_miss", 0) for r in rows))
    save(folder / "metrics.json", metrics)
    return metrics


def main():
    if not __debug__:
        raise RuntimeError("run with assertions enabled")
    factors = ["edge", "edge_h", "edge_b", "edge_q", "edge_bh", "edge_qh", "edge_qb", "edge_qbh"]
    assert sum(STAGES["mid"][1:]) + sum(len(work)*(warm+n)*num for (work, warm, n), num in
               ((STAGES["dev"], len(CONTROLS)+len(CASES)), (STAGES["mid"], len(CONTROLS)+1),
                (STAGES["warm"], len(factors)+1))) <= 1_000_000
    dev = run("dev", [*CONTROLS, *CASES])
    small = [name for name in CASES if dev[name]["total"] <= .3*dev["full"]["total"]]
    best = min(small, key=lambda name: (-dev[name]["geo"], dev[name]["mpki"], dev[name]["total"]))
    print("Dev selection", best, flush=True)
    save(OUT / "selection.json", dict(candidates=small, best=best))
    run("mid", [*CONTROLS, best])
    inspect_aliases(best)
    run("warm", list(dict.fromkeys([*factors, best])))


if __name__ == "__main__":
    main()
