"""Bounded cold comparisons on existing cached inputs, never generating a trace."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
from itertools import islice
import json
from pathlib import Path
import signal
from statistics import geometric_mean
from time import monotonic

import yaml

from .exit_study import SCREEN, SEED, design
from .frontend import actual_direction
from .limited_records import BUILD, CheckedBlocks, LIMIT
from .spike import records
from .workload import load_program, sample_timing, validate_program

SPEC = Path(__file__).with_name("config") / "positive-exit.yaml"
STUDY = "tage-exit-compact-embench-2alu-rob32-prf64"
SOURCE = BUILD / "benchmarks" / STUDY / "individual_benchmarks"
CONTROLS = ("prefix", "vb")
CANDIDATES = ("exit", "slots", "hybrid", "base", "refine")
PROFILES = CONTROLS + CANDIDATES
HOLDOUT = ("ud", "aha-mont64", "slre", "nsichneu")
BOUNDARY = 512
SECONDS = 575


class StudyBlocks(CheckedBlocks):
    """Mark the publication crossing 512 instructions, including any block overhang."""

    def publish_blocks(self, width=None):
        previous = self.committed
        published = super().publish_blocks(width)
        if previous < BOUNDARY <= self.committed:
            self.stats.counts["boundary_cycle"] = self.cycle
            self.stats.counts["boundary_committed"] = self.committed
        return published


def plan():
    raw = yaml.safe_load(SPEC.read_text())
    bp = raw["branch_prediction"]
    if (raw["frontends"] != ["branch_prediction"] or "sweep" in bp
            or tuple(p["name"] for p in bp["profiles"]) != PROFILES
            or raw["analysis"]["seeds"] != [SEED] or LIMIT != 3000):
        raise ValueError("expected the seven explicit profiles and a single seed")
    return raw


def resolve(raw, name):
    arch, cfg, summary = design(name, raw)
    bits = summary["groups"]["direction"]["sram_bits"]
    if (bits > 4992 or (name in CONTROLS and bits != 4992)
            or cfg["simulation"]["parallel"]["workers"] != 1):
        raise ValueError(f"unexpected capacity or worker count for {name}")
    return arch, cfg, summary


def cached(name, cfg):
    """Use a bounded PC scan only. The simulator starts cold at the selected record."""
    folder = SOURCE / name
    manifest = yaml.safe_load((folder / "config.yaml").read_text())
    for section in ("execution", "memory", "basic_block", "branch"):
        if manifest[section] != cfg[section]:
            raise ValueError("different saved " + section)
    for key in ("dispatch_width", "commit_width", "cdb_width", "rob_size", "mode", "seed"):
        if manifest["simulation"][key] != cfg["simulation"][key]:
            raise ValueError("different saved " + key)
    w = manifest["workload"]
    entry = w["trace_stop_after_call"]
    artifacts = BUILD / "trace_artifacts" / ("benchmarks-" + STUDY) / name
    trace, elf = artifacts / "spike-trace.log", artifacts / "spike/main.elf"
    if not entry or w["type"] != "spike" or not elf.is_file():
        raise ValueError("no cached timed call or ELF")
    stream = islice(records(trace, 0), 500_000)
    start = next((i for i, record in enumerate(stream) if record[0] == entry), None)
    if start is None:
        raise ValueError("no timed call within the bounded cache prefix")
    offset, length = 0, LIMIT
    if name == "matmult-int":
        # Limit even the PC-only scan to this timed call, using its saved retired length.
        with (folder / "per_seed_results.csv").open() as f:
            end = int(next(csv.DictReader(f))["committed"])
        hit = next((i for i, rec in enumerate(islice(stream, end - 1), 1) if rec[0] == 0x103cc), None)
        if hit is not None:
            offset = max(0, hit - BOUNDARY)
            length = min(LIMIT, end - offset)
    window = dict(w, trace=str(trace), elf=str(elf), trace_hart=0, trace_skip=start+offset,
                  trace_start_pc=None, trace_stop_after_call=None if offset else entry,
                  trace_stop_at_self_jump=True, instructions=length)
    program = load_program(window, SEED)
    if not 0 < len(program) <= LIMIT or (not offset and program[0].pc != entry):
        raise ValueError("unexpected measurement region")
    if offset and program[BOUNDARY].pc != 0x103cc:
        raise ValueError("unexpected matmult-int loop alignment")
    validate_program(program, cfg["execution"])
    times = sample_timing(program, cfg, SEED)
    signature = dict(entry=entry, offset=offset, first_pc=program[0].pc,
                     elf=sha256(elf.read_bytes()).hexdigest(),
                     work=sha256(repr((program, times)).encode()).hexdigest())
    return program, times, str(elf), signature


def observe(sim):
    """Copy existing row-read results. Keep no live row, snapshot guard or predictor reference in logs."""
    fe = sim.frontend
    t = fe.predictors.tage
    read, lookup, score = t.read_rows, fe.direction_lookup, fe.record_prediction
    check_history = fe.ring_check
    observations, requests, counts = {}, {}, Counter()
    hits, aliases = [], None

    def ring_check(event, pointer, expected):
        key = f"bp_ring_mismatch:{event}"
        before = sim.stats.counts.get(key, 0)
        check_history(event, pointer, expected)
        if sim.stats.counts.get(key, 0) > before:
            state = "pending" if fe.recovery is not None else "other"
            counts[f"history_mismatch:{state}:{event}"] += 1

    def read_rows(*args, **kwargs):
        nonlocal hits, aliases
        rows = read(*args, **kwargs)
        aliases = getattr(rows, "aliases", None)
        hits = [(bank, entry.tag.slot, entry.counter, entry.useful)
                for bank, (_, tag, entry) in enumerate(rows) if entry and entry.tag.tag == tag]
        return rows

    def direction(bundle, history):
        response = lookup(bundle, history)
        slots = [s.pc >> 2 & 7 for s in fe.conditional_slots(bundle)]
        if slots and response:
            counts.setdefault("first_usable_cycle", bundle.entered)
        bim = {}
        for pc, (_, info) in response.items():
            snapshot = info["tage"].get("bim")
            if snapshot and (pc >> 2 & 7) in slots:
                bim[pc >> 2 & 7] = snapshot[1]
        requests[bundle.seq] = (slots, [hit for hit in hits if hit[1] in slots], bim, aliases)
        return response

    def record(f):
        score(f)
        if f is None or f.index is None or f.static.cfi != "branch":
            return
        ins = sim.program[f.index]
        if ins.next_pc is None or (ins.taken is None and f.static.target == f.static.fallthrough):
            return
        actual = actual_direction(f.static, ins)
        b = f.source
        eligible, candidates, bim, partial_aliases = requests[b.seq]
        selected = b.slots[b.exit] if b.exit is not None else None
        winner = selected.pc >> 2 & 7 if selected and selected.cfi == "branch" else None
        meta = f.meta.get("tage", {})
        if meta:
            counts.setdefault("first_scored_cycle", b.entered)
        else:
            counts["no_snapshot"] += 1
            counts["no_snapshot_miss"] += f.mispredict
        slot = ins.pc >> 2 & 7
        pred = b.stage_preds["final"][f.slot]
        early = {stage: next((item.pc >> 2 & 7 for item, p in zip(b.slots, preds) if p and p.taken), None)
                 for stage, preds in b.stage_preds.items() if stage in ("l0", "l1")}
        assert f.index not in observations
        observations[f.index] = dict(index=f.index, pc=ins.pc, actual=actual, taken=f.taken,
            miss=f.mispredict, request=b.seq, start=b.pc, history=b.lookup_history, slot=slot,
            eligible=eligible, winner=winner, snapshot=bool(meta), provider=meta.get("provider"),
            alt=meta.get("alternate_exit") if t.exit else meta.get("alt"),
            bim=meta.get("bim_exit") if t.exit else meta.get("base"),
            hits=candidates, early=early, bim_counters=bim, partial_aliases=partial_aliases,
            source=pred.source if pred else None, lookup=b.entered,
            predicted=f.predicted, committed=sim.cycle)
        phase = "first" if f.index < BOUNDARY else "post"
        counts[phase+"_cond"] += 1
        counts[phase+"_miss"] += f.mispredict
        if ins.pc in (0x103cc, 0x103dc):
            counts[f"{ins.pc:#x}_seen"] += 1
            counts[f"{ins.pc:#x}_miss"] += f.mispredict
        # Only a reached taken branch or a complete NT suffix proves a whole exit.
        if actual:
            counts["missed_with_hit"] += f.mispredict and any(hit[1] == slot for hit in candidates)
        elif f.mispredict and eligible and slot != eligible[-1]:
            counts["truncated"] += 1

    t.read_rows = read_rows
    fe.direction_lookup = direction
    fe.record_prediction = record
    fe.ring_check = ring_check
    return observations, counts


def sample(name, profile, spec, data, reference, out):
    arch, cfg, _ = spec
    program, timings, elf, signature = data
    sim = StudyBlocks(arch, cfg, program, timings, seed=SEED, elf=elf)
    obs, detail = observe(sim)
    result = sim.run()
    if result["committed"] != len(program) or sim.cursor != len(program):
        raise AssertionError("different committed work")
    counts = sim.stats.counts
    misses = sum(r["miss"] for r in obs.values())
    assert len(obs) == counts["bp_cond_instructions"]
    assert misses == counts["bp_measured_mispredictions:conditional"]
    pairs = {}
    for control in CONTROLS:
        prev = reference.get((name, control))
        if prev is None:
            continue
        assert prev.keys() == obs.keys()
        assert all((prev[i]["pc"], prev[i]["actual"]) == (r["pc"], r["actual"]) for i, r in obs.items())
        pairs[control] = dict(fixed=sum(prev[i]["miss"] and not r["miss"] for i, r in obs.items()),
                              lost=sum(r["miss"] and not prev[i]["miss"] for i, r in obs.items()))
    if profile in CONTROLS:
        reference[name, profile] = obs
    branches = [obs[i] for i in sorted(obs)]
    (out / f"{name}.{profile}.branches.json").write_text(json.dumps(branches))
    metrics = dict(counts)
    metrics["bp_cond_instructions"] = len(obs)
    for i in range(len(sim.frontend.predictors.tage.tables)):
        metrics[f"rows_touched:t{i}"] = len(set().union(*(
            sim.stats.histograms[f"rows:t{i}:{start}"] for start in ("aligned", "interior"))))
    return dict(name=name, profile=profile, signature=signature, counts=metrics, pairs=pairs,
                detail=detail, cycles=result["cycles"], n=len(program), misses=misses)


def summarize(rows, names):
    table = {(r["name"], r["profile"]): r for r in rows}
    for profile in PROFILES:
        if not all((name, profile) in table for name in names):
            continue
        matched = [table[name, profile] for name in names]
        mpki = 1000 * sum(r["misses"] for r in matched) / sum(r["n"] for r in matched)
        print(profile, f"MPKI {mpki:.3f}", end=" ")
        for control in CONTROLS:
            if all((name, control) in table for name in names):
                base = [table[name, control]["cycles"] for name in names]
                delta = [r["cycles"] - c for r, c in zip(matched, base)]
                ratio = geometric_mean(c/r["cycles"] for r, c in zip(matched, base))
                print(control, delta, f"IPC {ratio-1:+.3%}", end=" ")
        print(flush=True)


def main():
    start = monotonic()

    def deadline(*_):
        raise TimeoutError("study deadline")

    signal.signal(signal.SIGALRM, deadline)
    signal.alarm(SECONDS)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="otherwise validate and print only")
    parser.add_argument("--output", type=Path, default=BUILD / "positive-study")
    parser.add_argument("--freeze", nargs=2, choices=CANDIDATES, help="noninteractive replication")
    args = parser.parse_args()
    if args.freeze and len(set(args.freeze)) != 2:
        parser.error("freeze two different candidates")
    raw = plan()
    print(f"Dry plan. One worker, 37 jobs, <=3000 commits each, no warm-up, seed {SEED}, {SECONDS}s total.")
    print("Screen 18", SCREEN, PROFILES[:-1], "then refine 3", SCREEN)
    print("Validate 16", HOLDOUT, CONTROLS, args.freeze or "two frozen candidates", flush=True)
    designs = {name: resolve(raw, name) for name in PROFILES}
    if not args.run:
        signal.alarm(0)
        return
    out = args.output
    out.mkdir(parents=True, exist_ok=False)
    rows, errors, cache, reference = [], {}, {}, {}
    attempted, frozen = [], None

    def save():
        (out / "designs.json").write_text(json.dumps({k: v[2] for k, v in designs.items()}, indent=2))

    def group(name, profiles):
        if name in errors:
            return
        try:
            if name not in cache:
                cache[name] = cached(name, designs["prefix"][1])
            for profile in profiles:
                if len(attempted) >= 37 or monotonic()-start >= SECONDS:
                    deadline()
                attempted.append((name, profile))
                row = sample(name, profile, designs[profile], cache[name], reference, out)
                with (out / "rows.jsonl").open("a") as stream:
                    stream.write(json.dumps(row)+"\n")
                rows.append(row)
                print(len(attempted), name, profile, row["n"], row["cycles"], row["misses"], flush=True)
        except (ValueError, FileNotFoundError, AssertionError, RuntimeError) as exc:
            errors[name] = repr(exc)
            print("Incomplete", name, repr(exc), flush=True)

    try:
        save()
        for name in SCREEN:
            group(name, PROFILES[:-1])
        summarize(rows, SCREEN)
        if not rows:
            return
        if args.freeze is None:
            input("Update only the refine profile if needed, then press Enter > ")
            updated = plan()
            raw["branch_prediction"]["profiles"][-1] = updated["branch_prediction"]["profiles"][-1]
            if updated != raw:
                raise ValueError("screening settings changed")
            designs["refine"] = resolve(raw, "refine")
            save()
        for name in SCREEN:
            group(name, ("refine",))
        summarize(rows, SCREEN)
        frozen = tuple(args.freeze or input("Freeze two candidate names separated by a space > ").split())
        if len(frozen) != 2 or len(set(frozen)) != 2 or not set(frozen) <= set(CANDIDATES):
            raise ValueError("freeze two different candidates")
        (out / "freeze.json").write_text(json.dumps(dict(freeze=frozen)))
        for name in HOLDOUT:
            group(name, CONTROLS+frozen)
        summarize(rows, HOLDOUT)
    except TimeoutError as exc:
        errors["deadline"] = str(exc)
    finally:
        signal.alarm(0)
        jobs = [(n, p) for n in SCREEN for p in PROFILES]
        jobs += [(n, p) for n in HOLDOUT for p in CONTROLS + (frozen or ("candidate1", "candidate2"))]
        completed = {(r["name"], r["profile"]) for r in rows}
        status = dict(seconds=monotonic()-start, attempts=len(attempted), completed=len(rows),
                      errors=errors, freeze=frozen, missing=[j for j in jobs if j not in completed])
        (out / "status.json").write_text(json.dumps(status, indent=2))
        print(status)


if __name__ == "__main__":
    main()
