"""Verify previous complete-call evidence without starting a simulator or regenerating a trace."""
import argparse
from copy import deepcopy
import csv
from hashlib import sha256
from pathlib import Path

from . import sc_study as study
from .config import variant_config
from .sc_report import ledger, score, write_rows
from .sc_study import atomic, digest, native, read


NATIVE = ("full", "dual", "dual_fast", "dual_live", "dual_tail")
FRESH = {
    "full": "full", "full_sc": "full__dense__ring",
    "exit_1w": "dual", "exit_1w_sc": "dual__dense__ring",
    "exit_2w4w": "dual__ways24", "exit_2w4w_fast_nt": "dual__ways24__fast",
    "exit_2w4w_sc": "dual__ways24__dense__ring",
    "exit_4w": "dual_four", "exit_4w_sc": "dual_four__dense__ring",
    "edge_tier": "small", "compact_dual": "small_dual",
}
MACHINE = ("execution", "basic_block", "memory", "branch", "smt")


def normalized(config):
    # The first controls predate these two optional, disabled switches.
    cfg = deepcopy(config)
    tage = cfg["frontend"]["tage"]
    for key in ("corrector", "experiment"):
        tage.setdefault(key, None)
    return cfg


def check_machine(cfg):
    sim, fe = cfg["simulation"], cfg["frontend"]
    assert cfg["architectures"]["enabled"] == ["basic_block_ooo_commit"]
    assert cfg["smt"]["mode"] == "disabled"
    assert [sim[k] for k in ("dispatch_width", "cdb_width", "commit_width", "rob_size")] == [4,4,4,32]
    assert cfg["execution"]["units"]["alu"]["count"] == 2
    registers = cfg["basic_block"]["registers"]
    assert registers["integer_physical"] == registers["fp_physical"] == 64
    assert fe["fetch_width"] == 8 and fe["instruction_bytes"] == 4
    assert [fe["btq"][k] for k in ("capacity", "allocation_width", "training_width")] == [16,4,1]
    assert fe["l0_btb"]["layout"] == fe["l1_btb"]["layout"] == "single"
    assert fe["tage"]["counter_bits"] == 3 and fe["tage"]["useful_bits"] == 2


def native_check(row, cfg):
    name, profile = row["name"], row["profile"]
    if profile == "dual_tail":
        batch = "hotspots" if name in ("cubic", "sglib-combined") else "tail_check"
    else:
        batch = "reference" if profile == "full" else "candidates"
    folder = native.ROOT / batch
    before = read(folder / f"{name}.{profile}.json")
    spec = read(folder / "designs.json")[profile]
    assert normalized(spec["config"]) == cfg
    spec["config"]["simulation"]["warmup_instructions"] = row["warmup"]
    assert digest(spec["config"]) == before["fingerprint"]
    for key in ("cycles", "misses", "stream", "signature", "warmup", "n", "bits", "total"):
        assert row[key] == before[key], (name, profile, key)


def fresh_inputs(names, inputs, windows):
    """Cross-check only identical configurations from the separate fresh run."""
    root = native.BUILD / "benchmarks" / "tage-sc-fresh"
    cache = native.BUILD / "trace_artifacts" / "benchmarks-tage-sc-fresh"
    pairs = {}
    if not (root / "per_seed_results.csv").is_file():
        return pairs
    with (root / "per_seed_results.csv").open() as f:
        for r in csv.DictReader(f):
            label = r["profile"].split(".")[0]
            if label in FRESH and int(r["seed"]) == 42:
                key = (r["benchmark"], FRESH[label])
                assert key not in pairs
                pairs[key] = r
    assert len(pairs) == len(names)*len(FRESH)
    for name in names:
        cfg_file = root / "individual_benchmarks" / name / "config.yaml"
        cfg = native.yaml.load(cfg_file.read_text(), Loader=getattr(native.yaml,"CSafeLoader",native.yaml.SafeLoader))
        old = native.manifest(name)
        for key in MACHINE:
            assert cfg[key] == old[key]
        assert cfg["simulation"]["warmup_instructions"] == windows[name][1]
        for key, value in old["workload"].items():
            if key not in ("trace", "elf"):
                assert cfg["workload"][key] == value
        for path in (cache/name/"spike-trace.log", cache/name/"spike/main.elf"):
            assert sha256(path.read_bytes()).hexdigest() == inputs[name][path.name]
        for profile in FRESH.values():
            r = pairs[name, profile]
            fe = variant_config(cfg, r["architecture"])["frontend"]
            fe.pop("variants")
            r["frontend_sha256"] = digest(fe)
    return pairs


def verify(root, anchors):
    names = sorted(p.parent.name for p in native.SOURCE.glob("*/config.yaml"))
    assert len(names) == 13
    inputs = {w:study.inputs(w) for w in names}
    windows = {w:list(study.window("whole",w)) for w in names}
    originals = {w:native.manifest(w) for w in names}
    fresh = fresh_inputs(names, inputs, windows)
    raw = []
    totals = []
    archives = {}
    controls = {}
    sources = {}
    streams = {}
    with (study.ROOT / "whole.csv").open() as f:
        summary = {(r["label"],r["profile"]):r for r in csv.DictReader(f)}
    here = root / anchors
    base_plan = read(here / "plan.json")
    assert base_plan["windows"] == windows and base_plan["inputs"] == inputs
    assert base_plan["stage"] == "whole" and base_plan["seed"] == 42
    base_specs = read(here / "designs.json")
    assert set(base_specs) == {"full","dual","dual_tail"}
    for name,spec in base_specs.items():
        assert digest(spec) == base_plan["designs"][name]
        assert spec["geometry"] == [native.DEPTH,native.HISTORY,[7,7,8,8,9,9]]
        fe = spec["config"]["frontend"]
        assert (fe["bim"]["entries"],fe["bim"]["counter_bits"]) == (2048,2)
        assert fe["tage"]["latency"] == 1
        assert fe["tage"]["single_table"] == (name != "full")
        assert fe["tage"]["exit_tage_ways"] == ([1,1,1,1,2,2] if name=="dual_tail" else 1)
    for file in sorted(study.ROOT.glob("*/plan.json")):
        plan = read(file)
        if plan["stage"] != "whole":
            continue
        folder, seed = file.parent, plan["seed"]
        assert plan["windows"] == windows and plan["inputs"] == inputs and plan["mode"] == "cycle"
        code = digest(plan["code"])
        if code not in sources:
            for filename, expected in plan["code"].items():
                src = study.ROOT / "sources" / code / filename
                assert sha256(src.read_bytes()).hexdigest() == expected
            sources[code] = sorted(k for k,v in plan["code"].items() if base_plan["code"].get(k)!=v)
        archives[folder.name] = dict(plan_sha256=digest(plan), source_bundle=code)
        specs = read(folder / "designs.json")
        for profile in plan["profiles"]:
            key = (folder.name, profile)
            spec = specs[profile]
            assert digest(spec) == plan["designs"][profile]
            cfg = normalized(spec["config"])
            check_machine(cfg)
            current = study.design(profile,seed)[1]
            assert digest(cfg) == digest(current["config"]), key
            cost = ledger(spec)
            assert cost["direction_bits"] == current["bits"]
            assert spec["total"] <= current["total"] <= cost["implementation_bits"]
            rows = []
            for w in names:
                for section in MACHINE:
                    assert cfg[section] == originals[w][section], (key,w,section)
                path = folder / f"{w}.{profile}.json"
                r = read(path)
                assert r["fingerprint"] == digest((archives[folder.name]["plan_sha256"],w,profile))
                assert (r["name"], r["profile"], r["seed"]) == (w,profile,seed)
                assert [0,r["warmup"],r["n"]] == windows[w]
                assert [r["bits"],r["total"]] == [spec["bits"],spec["total"]]
                assert r["signature"]["elf"] == inputs[w]["main.elf"]
                assert r["signature"]["first_pc"] == originals[w]["workload"]["trace_stop_after_call"]
                c = r["counts"]
                assert r["misses"] == c.get("bp_cond_misses_nt",0)+c.get("bp_cond_misses_taken",0)
                stream = (r["stream"],c["bp_cond_instructions"])
                assert streams.setdefault(w, stream) == stream
                assert controls.setdefault((w,seed), r["signature"]) == r["signature"]
                if seed == 42 and profile in NATIVE:
                    native_check(r,cfg)
                if seed == 42 and (w,profile) in fresh:
                    f = fresh[w,profile]
                    assert f["frontend_sha256"] == digest(cfg["frontend"])
                    assert [int(f[k]) for k in ("committed","cycles")] == [r["n"],r["cycles"]]
                    for k in ("bp_cond_instructions", "bp_cond_misses_taken", "bp_cond_misses_nt"):
                        assert int(f["counts."+k] or 0) == c.get(k,0), (key,w,k)
                if seed == 42 and profile in base_specs:
                    assert cfg == normalized(base_specs[profile]["config"])
                    other = read(here / path.name)
                    assert other["fingerprint"] == digest((digest(base_plan),w,profile))
                    for k in ("stream","signature","n","warmup","warmup_cycles","boundary_overhang",
                              "cycles","misses","bits","total"):
                        assert r[k] == other[k], (key,w,k)
                rows.append(r)
                raw.append(dict(label=folder.name,seed=seed,profile=profile,work=w,
                                result_sha256=sha256(path.read_bytes()).hexdigest(),
                                stream=r["stream"],work_sha256=r["signature"]["work"],warmup=r["warmup"],
                                warmup_cycles=r["warmup_cycles"],boundary_overhang=r["boundary_overhang"],
                                n=r["n"],cycles=r["cycles"],misses=r["misses"],conditionals=stream[1],
                                missed_taken=c.get("bp_cond_misses_taken",0),false_taken=c.get("bp_cond_misses_nt",0)))
            counts = score(rows)
            archived = summary.pop(key)
            for k in ("n","cycles","misses","conditionals","direction_bits","integrated_bits","implementation_bits"):
                assert int(archived[k]) == (counts | cost)[k], (key,k)
            totals.append(dict(label=folder.name,seed=seed,profile=profile,parent=archived["parent"],
                               config_sha256=digest(cfg),current_total=current["total"],
                               warmup=sum(r["warmup"] for r in rows),**counts,**cost))
    assert not summary
    seeds = sorted({seed for _,seed in controls})
    for w in names:
        assert len({controls[w,seed]["work"] for seed in seeds}) == len(seeds)
    audit = root / "audit"
    write_rows(audit / "workloads.csv", raw)
    write_rows(audit / "profiles.csv", totals)
    manifest = dict(inputs=inputs, windows=windows, seeds=seeds, branch_streams=streams,
                    work={seed:{w:controls[w,seed] for w in names} for seed in seeds},
                    plans=archives, source_changes_from_anchor=sources,
                    anchor=anchors, anchor_plan_sha256=digest(base_plan),
                    archived_calls=len(raw), archived_profiles=len(totals), checked_fresh=len(fresh),
                    checked_native=len(NATIVE)*len(names), checked_selection=len(base_specs)*len(names))
    atomic(audit / "manifest.json",manifest)
    print(audit, len(raw), "archived calls,", len(totals), "profile/seed pairs verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--anchors", default="anchors")
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires enabled assertions")
    verify(args.root, args.anchors)
