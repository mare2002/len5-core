"""Serial, cold, cached-input Exit TAGE study. No trace generation or child jobs."""
import argparse
from collections import Counter
from hashlib import sha256
from itertools import islice
import json
from pathlib import Path
import signal
from statistics import geometric_mean
from time import monotonic

import yaml

from .config import configure, variant_config
from .frontend import actual_direction
from .limited_records import BUILD, CheckedBlocks, LIMIT
from .predictor_hardware import hardware_estimate
from .spike import records
from .workload import load_program, sample_timing, validate_program

STUDY = "tage-exit-nt-embench-2alu-rob32-prf64-2"
SOURCE = BUILD / "benchmarks" / STUDY / "individual_benchmarks"
SPEC = Path(__file__).with_name("config") / "exit-compact.yaml"
SCREEN = ("matmult-int", "sglib-combined", "cubic")
HOLDOUT = ("ud", "aha-mont64", "statemate", "slre", "edn", "nsichneu")
CONTROLS = ("exit_prefix_1w", "full")
REDUCED = ("half", "compact", "small", "middle")
OPTIONS = ("chooser", "merge", "train_alternate", "extend_prefix", "bias_filter", "uniform")
SEED = 42


def design(name, raw, refinement=None):
    profiles = raw["branch_prediction"]["profiles"]
    cfg = dict(raw, branch_prediction=dict(raw["branch_prediction"],
               profiles=[next(p for p in profiles if p["name"] == name)]))
    if refinement:
        p = cfg["branch_prediction"]["profiles"][0].copy()
        p["name"] = name + "_" + refinement
        if refinement == "uniform":
            p["sets"] = [64]*6
        else:
            p["predictor"] = {**p["predictor"], refinement: True}
        cfg["branch_prediction"]["profiles"] = [p]
    cfg = configure(cfg)
    arch, = cfg["architectures"]["enabled"]
    resolved = variant_config(cfg, arch)
    f = resolved["frontend"]
    f.pop("variants")
    if (not arch.startswith("basic_block_ooo_commit@") or f["fetch_width"] != 8 or
            f["tage_pc_mode"] != "fetch_start" or f["tage"]["latency"] != 1 or
            any(f[k+"_pc_mode"] != "bundle" or f[k+"_btb"]["layout"] != "single" for k in ("l0", "l1"))
            or cfg["simulation"]["warmup_instructions"] or cfg["simulation"]["record_events"]
            or cfg["smt"]["mode"] != "disabled" or cfg["simulation"]["seed"] != SEED):
        raise ValueError("unexpected comparison settings")
    hw = hardware_estimate(resolved)
    layout = hw["layouts"]["selected"]
    print(arch, layout["groups"]["direction"]["sram_bits"], layout["total_bits"], flush=True)
    if name == CONTROLS[0] and not arch.endswith(".7d8d5aa3df5b"):
        raise ValueError("unexpected Exit control identity")
    return arch, cfg, dict(config=resolved, ledger=layout["memories"], btq=hw["btq"],
                           total=layout["total_bits"], groups=layout["groups"])


def cached(name, cfg):
    """Read only an existing timed function, without executing the warm-up prefix."""
    manifest = yaml.safe_load((SOURCE/name/"config.yaml").read_text())
    for section in ("execution", "memory", "basic_block", "branch"):
        if manifest[section] != cfg[section]:
            raise ValueError("different saved " + section)
    for key in ("dispatch_width", "commit_width", "cdb_width", "rob_size", "mode", "seed"):
        if manifest["simulation"][key] != cfg["simulation"][key]:
            raise ValueError("different saved " + key)
    w = manifest["workload"]
    pc = w["trace_stop_after_call"]
    folder = BUILD/"trace_artifacts"/("benchmarks-"+STUDY)/name
    trace, elf = folder/"spike-trace.log", folder/"spike/main.elf"
    if not pc or not elf.is_file() or not any(r[0] == pc for r in islice(records(trace, 0), 500_000)):
        raise ValueError("no cached timed entry or ELF")
    # The same immutable trace, at most the bounded search plus LIMIT and one successor.
    window = dict(w, trace=str(trace), elf=str(elf), trace_start_pc=pc, trace_skip=0,
                  trace_hart=0, instructions=LIMIT, trace_stop_at_self_jump=True)
    if window["type"] != "spike":
        raise ValueError("expected cached instructions")
    program = load_program(window, SEED)
    if not 0 < len(program) <= LIMIT or program[0].pc != pc:
        raise ValueError("bad window")
    validate_program(program, cfg["execution"])
    times = sample_timing(program, cfg, SEED)
    return program, times, str(elf), dict(entry=pc, elf=sha256(elf.read_bytes()).hexdigest(),
                                         work=sha256(repr((program, times)).encode()).hexdigest())


def observe(sim):
    """Record outcomes only at retirement. Diagnostic candidate lists never enter training."""
    fe = sim.frontend
    t = fe.predictors.tage
    score, choose = fe.record_prediction, t.predict_exit
    observed, counts = {}, Counter()

    def candidates(rows, bim, stats):
        meta = choose(rows, bim, stats)
        hits = {}
        for bank, (_, tag, entry) in enumerate(rows):
            if t.eligible_exit(entry, tag, bim):
                hits[bank] = t._effective_exit((entry.tag, entry.counter, entry.useful), bim)
        meta["_study"] = hits
        return meta

    def record(f):
        score(f)
        if f is None or f.index is None or f.static.cfi != "branch":
            return
        ins = sim.program[f.index]
        if ins.taken is None and f.static.target == f.static.fallthrough:
            return
        actual = actual_direction(f.static, ins)
        assert f.index not in observed
        observed[f.index] = (ins.pc, actual, f.mispredict)
        meta = f.meta.get("tage")
        if ins.pc in (0x103cc, 0x103dc):
            counts[f"{ins.pc:#x}_seen"] += 1
            counts[f"{ins.pc:#x}_miss"] += f.mispredict
        if ins.pc in (0x103cc, 0x103dc) and f.mispredict and meta:
            counts[f"{ins.pc:#x}_provider:{meta['provider']}"] += 1
        if not meta:
            counts["no_snapshot"] += 1
            counts["no_snapshot_miss"] += f.mispredict
            return
        if not t.exit:
            return
        slot = meta["slot"]
        if not (actual or meta["prediction"] or slot == meta["last_slot"]):
            return
        bank = meta["provider"]
        if bank is None:
            reason = "bim"
        else:
            tag, c, _ = meta["saved"][bank]
            if c >= 0:
                reason = "positive"
            elif slot > tag.slot:
                reason = "suffix"
            else:
                reason = "negative"
        counts[reason] += 1
        counts[reason+"_miss"] += f.mispredict
        # A redirect before the last slot can disprove an exit but cannot prove a later one.
        if actual or slot == meta["last_slot"]:
            correct = [i for i, exit_slot in meta["_study"].items()
                       if exit_slot == (slot if actual else None)]
            counts["discarded_correct"] += f.mispredict and bool(correct)
            if len(correct) == 1 and (slot if actual else None) != meta["bim_exit"]:
                counts[f"unique:t{correct[0]}"] += 1
        elif f.mispredict:
            counts["truncated"] += 1

    t.predict_exit = candidates
    fe.record_prediction = record
    return observed, counts


def sample(name, profile, design_spec, data, reference):
    arch, cfg, _ = design_spec
    program, timings, elf, signature = data
    sim = CheckedBlocks(arch, cfg, program, timings, seed=SEED, elf=elf)
    obs, detail = observe(sim)
    result = sim.run()
    if result["committed"] != len(program) or sim.cursor != len(program):
        raise AssertionError("unmatched work")
    counts = sim.stats.counts
    assert len(obs) == counts["bp_cond_instructions"]
    assert sum(r[2] for r in obs.values()) == counts["bp_measured_mispredictions:conditional"]
    # Single thread. Sorted dynamic index fixes occurrence order even for repeated PCs.
    pairs = {}
    for control in CONTROLS:
        if (name, control) not in reference:
            continue
        prev = reference[name, control]
        assert prev.keys() == obs.keys() and all(prev[i][:2] == r[:2] for i,r in obs.items())
        pairs[control] = dict(fixed=sum(prev[i][2] and not r[2] for i,r in obs.items()),
                              lost=sum(r[2] and not prev[i][2] for i,r in obs.items()))
    if profile in CONTROLS:
        reference[name, profile] = obs
    keys = ("bp_cond_", "bp_slot_bim_", "btq_dropped_", "fe_redirects:", "exit_", "tage_training_",
            "tage_valid_entries:", "tage_capacity:", "tage_providers:", "tage_hits:", "tage_allocations:",
            "tage_replacements", "tage_conflicts:", "bim_", "bp_ring_", "record_tag_conflicts")
    metrics = {k:v for k,v in counts.items() if k.startswith(keys)}
    for i in range(6):
        metrics[f"rows_touched:t{i}"] = len(set().union(*(
            sim.stats.histograms[f"rows:t{i}:{start}"] for start in ("aligned", "interior"))))
    for key in ("tage_stale_allocations", "tage_stale_clears", "tage_allocations", "tage_allocation_failures",
                "bp_dir_predictions", "bp_exit_decisions", "bp_exit_correct"):
        metrics[key] = counts[key]
    return dict(name=name, profile=profile, signature=signature, counts=metrics, pairs=pairs,
                detail=detail, cycles=result["cycles"], n=len(program), misses=sum(r[2] for r in obs.values()))


def summarize(rows, names):
    table = {(r["name"], r["profile"]):r for r in rows}
    for profile in dict.fromkeys(r["profile"] for r in rows):
        if not all((name,profile) in table for name in names):
            continue
        matched = [table[name,profile] for name in names]
        base = [table[name,CONTROLS[0]] for name in names]
        delta = [r["cycles"]-c["cycles"] for r,c in zip(matched,base)]
        ratio = geometric_mean(c["cycles"]/r["cycles"] for r,c in zip(matched,base))
        mpki = 1000 * sum(r["misses"] for r in matched)/sum(r["n"] for r in matched)
        print(profile, delta, f"IPC {ratio-1:+.3%}, MPKI {mpki:.3f}", flush=True)


def main():
    start = monotonic()
    def deadline(*_):
        raise TimeoutError("study deadline")
    signal.signal(signal.SIGALRM, deadline)
    signal.alarm(575)  # Includes plan, inputs, decision pauses and replay. No subprocesses.
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=BUILD/"compact-exit")
    parser.add_argument("--run", action="store_true", help="otherwise print the dry plan only")
    parser.add_argument("--refine", help="screened profile:option, otherwise prompt after screening")
    parser.add_argument("--freeze", help="profile chosen before validation, otherwise prompt")
    args = parser.parse_args()
    raw = yaml.safe_load(SPEC.read_text())
    print("Dry plan. Cold seed 42, one worker, <=3000 commits each, <=39 samples, 575s total.")
    print("Screen 18", SCREEN, "refine 3 (same work), validate 18", HOLDOUT)
    designs = {k:design(k, raw) for k in CONTROLS + REDUCED}
    if not args.run:
        return
    out = args.output
    out.mkdir(parents=True, exist_ok=False)
    rows, errors, cache, reference = [], {}, {}, {}
    attempted = 0
    frozen = refinement = None
    def save():
        (out/"designs.json").write_text(json.dumps({k:v[2] for k,v in designs.items()}, indent=2))

    def group(name, profiles):
        nonlocal attempted
        if name in errors:
            return
        try:
            if name not in cache:
                cache[name] = cached(name, designs[CONTROLS[0]][1])
            for profile in profiles:
                if attempted >= 39 or monotonic()-start >= 575:
                    deadline()
                attempted += 1
                row = sample(name, profile, designs[profile], cache[name], reference)
                with (out/"rows.jsonl").open("a") as stream:
                    stream.write(json.dumps(row)+"\n")
                rows.append(row)
                print(attempted, name, profile, row["n"], row["cycles"], row["misses"], flush=True)
        except (ValueError, FileNotFoundError, AssertionError, RuntimeError) as exc:
            errors[name] = repr(exc)
            print("Incomplete", name, repr(exc), flush=True)

    try:
        save()
        for name in SCREEN:
            group(name, CONTROLS+REDUCED)
        summarize(rows, SCREEN)
        if not any(r["profile"] in REDUCED for r in rows):
            return
        refinement = args.refine or input(f"Refine name:option {OPTIONS} > ")
        base, option = refinement.split(":")
        if base not in REDUCED or option not in OPTIONS:
            raise ValueError("invalid refinement")
        refined = base+"_"+option
        designs[refined] = design(base, raw, option)
        save()
        for name in SCREEN:
            group(name, (refined,))
        summarize(rows, SCREEN)
        frozen = args.freeze or input("Freeze profile > ")
        if frozen not in REDUCED+(refined,):
            raise ValueError("freeze one screened candidate")
        (out/"freeze.json").write_text(json.dumps(dict(refine=refinement, freeze=frozen)))
        for name in HOLDOUT:
            group(name, CONTROLS+(frozen,))
        summarize(rows, HOLDOUT)
    except TimeoutError as exc:
        errors["deadline"] = str(exc)
    finally:
        signal.alarm(0)
        status = dict(seconds=monotonic()-start, attempts=attempted, completed=len(rows), errors=errors,
                      refine=refinement, freeze=frozen)
        (out/"status.json").write_text(json.dumps(status, indent=2))
        print(status)


if __name__ == "__main__":
    main()
