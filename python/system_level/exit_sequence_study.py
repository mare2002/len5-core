"""Bounded, serial LEN5 comparisons on saved inputs. The default is a dry run."""

import argparse
import csv
from hashlib import sha256
from itertools import islice
import json
from pathlib import Path
import signal
from time import monotonic

import yaml

from .config import UniqueLoader, configure, variant_config
from .limited_records import BUILD, CheckedBlocks
from .positive_study import SEED, SOURCE, STUDY
from .predictor_hardware import hardware_estimate
from .spike import records
from .workload import load_program, sample_timing, validate_program


SPEC = Path(__file__).with_name("config") / "exit-sequence.yaml"
SECONDS = 260
# Offset from the timed function's entry to the first *measured* instruction,
# then measured length. Warm-up always precedes the selected dynamic interval.
WINDOWS = {
    "screen": {
        "matmult-int": (3524, 3000),
        "sglib-combined": (0, 3000),
        "cubic": (20000, 3000),
    },
    "validate": {
        "slre": (1024, 3000),
        "aha-mont64": (1024, 3000),
        "ud": (0, 1400),
        "nsichneu": (0, 2000),
        "cubic": (90000, 3000),
        "sglib-combined": (36000, 3000),
    },
}
WINDOWS["refine"] = WINDOWS["screen"]
WARMUP = {"screen": 0, "refine": 0, "validate": 1024}
MAX_JOBS = {"screen": 30, "refine": 9, "validate": 36}


class MeasuredBlocks(CheckedBlocks):
    """Expose any publication past the cutoff on the last warm-up cycle."""

    overhang = 0

    def begin_measurement(self):
        self.overhang = self.committed - self.options["warmup_instructions"]
        super().begin_measurement()


def resolve(stage, profiles):
    raw = yaml.load(SPEC.read_text(), Loader=UniqueLoader)
    bp = raw["branch_prediction"]
    jobs = len(WINDOWS[stage]) * len(profiles)
    enabled = {p["name"]: p for p in bp["profiles"] if p.get("enabled", True)}
    if (raw["frontends"] != ["branch_prediction"] or "sweep" in bp or not profiles
            or raw["analysis"]["seeds"] != [SEED] or jobs > MAX_JOBS[stage]
            or len(set(profiles)) != len(profiles) or not set(profiles) <= enabled.keys()):
        raise ValueError(f"expected distinct enabled profiles from {list(enabled)} within the job limit")
    print(f"{stage}: {jobs} jobs, one worker, seed {SEED}, {SECONDS}s including setup, no trace generation.")
    warm = WARMUP[stage]
    for name, (offset, n) in WINDOWS[stage].items():
        if not 0 < n <= 3000 or warm + n > 4500:
            raise ValueError("window exceeds study limit")
        print(f"  {name}: {warm} warm-up then {n} measured from timed entry +{offset}")

    bp["profiles"] = [enabled[k] for k in profiles]
    raw["simulation"]["warmup_instructions"] = warm
    cfg = configure(raw)
    designs = {}
    for name, arch in zip(profiles, cfg["architectures"]["enabled"], strict=True):
        resolved = variant_config(cfg, arch)
        f, sim = resolved["frontend"], resolved["simulation"]
        f.pop("variants")
        if (not arch.startswith("basic_block_ooo_commit@") or f["fetch_width"] != 8
                or f["tage"]["latency"] != 1 or sim["seed"] != SEED or sim["record_events"]
                or sim["parallel"]["workers"] != 1 or resolved["smt"]["mode"] != "disabled"
                or any(f[k + "_pc_mode"] != "bundle" or f[k + "_btb"]["layout"] != "single"
                       for k in ("l0", "l1"))):
            raise ValueError(f"unexpected comparison settings for {name}")
        hw = hardware_estimate(resolved)
        layout = hw["layouts"]["selected"]
        designs[name] = dict(arch=arch, config=resolved, ledger=layout["memories"], btq=hw["btq"],
                             total=layout["total_bits"], groups=layout["groups"])
        bits = layout["groups"]["direction"]["sram_bits"]
        print(f"  {name}: {arch} {f['tage_pc_mode']} {bits} direction, {layout['total_bits']} total bits",
              flush=True)
    return cfg, designs


def cached(name, cfg, offset, n):
    """Locate a partial region by PC, then decode only the bounded slice plus successor."""
    folder = SOURCE / name
    manifest = yaml.safe_load((folder / "config.yaml").read_text())
    for section in ("execution", "memory", "basic_block", "branch"):
        if manifest[section] != cfg[section]:
            raise ValueError("different saved " + section)
    for key in ("dispatch_width", "commit_width", "cdb_width", "rob_size", "mode", "seed"):
        if manifest["simulation"][key] != cfg["simulation"][key]:
            raise ValueError("different saved " + key)
    with (folder / "per_seed_results.csv").open() as f:
        end = int(next(csv.DictReader(f))["committed"])
    if offset + n >= end:
        raise ValueError("measurement must end before the end of the timed function")
    w = manifest["workload"]
    entry = w["trace_stop_after_call"]
    artifacts = BUILD / "trace_artifacts" / ("benchmarks-" + STUDY) / name
    trace, elf = artifacts / "spike-trace.log", artifacts / "spike/main.elf"
    if not entry or w["type"] != "spike" or not elf.is_file():
        raise ValueError("no cached timed call or ELF")
    # For the shortest tests the last 1024 cached instructions before the timed
    # call warm the machine. The simulator never executes the skipped prefix.
    warm = cfg["simulation"]["warmup_instructions"]
    stream = islice(records(trace, 0), 500_000)
    start = next((i for i, record in enumerate(stream) if record[0] == entry), None)
    if start is None or start + offset < warm:
        raise ValueError("no timed call with sufficient warm-up inside the cached prefix")
    skip = start + offset - warm
    window = dict(w, trace=str(trace), elf=str(elf), trace_hart=0, trace_skip=skip,
                  trace_start_pc=None, trace_stop_after_call=None,
                  trace_stop_at_self_jump=True, instructions=n + warm)
    program = load_program(window, SEED)
    if len(program) != n + warm or (not offset and program[warm].pc != entry):
        raise ValueError("unexpected measurement region")
    if name == "matmult-int" and offset == 3524 and warm == 0 and program[512].pc != 0x103cc:
        raise ValueError("unexpected matmult-int loop alignment")
    validate_program(program, cfg["execution"])
    times = sample_timing(program, cfg, SEED)
    signature = dict(entry=entry, offset=offset, skip=skip, first_pc=program[warm].pc, study=STUDY,
                     elf=sha256(elf.read_bytes()).hexdigest(),
                     work=sha256(repr((program, times)).encode()).hexdigest())
    return program, times, str(elf), signature


def sample(name, profile, arch, cfg, data, *, seed=SEED, probe=None):
    from .exit_sequence_diagnostics import observe

    program, times, elf, signature = data
    warm = cfg["simulation"]["warmup_instructions"]
    sim = MeasuredBlocks(arch, cfg, program, times, seed=seed, elf=elf)
    finish = observe(sim, warm)
    save = probe(sim) if probe else None
    result = sim.run()
    n, cycles = result["committed"], result["cycles"]
    if n + warm != len(program) or sim.cursor != len(program):
        raise AssertionError("different committed work")
    diagnostics = finish()
    obs = sorted(diagnostics.pop("observations"), key=lambda r: r["index"])
    if save:
        save(obs)
    counts = sim.stats.counts
    misses = sum(r["miss"] for r in obs)
    if (len(obs) != counts["bp_cond_instructions"] or len({r["index"] for r in obs}) != len(obs)
            or misses != counts["bp_measured_mispredictions:conditional"]
            or misses != counts["bp_cond_misses_taken"] + counts["bp_cond_misses_nt"]):
        raise AssertionError("measured conditional accounting mismatch")
    row = dict(name=name, profile=profile, signature=signature, counts=dict(counts), **diagnostics,
               boundary_overhang=sim.overhang, delay=sim.stats.samples["btq_prediction_to_training"].report(),
               warmup=warm, warmup_cycles=result.get("warmup", {}).get("cycles", 0),
               n=n, cycles=cycles, misses=misses, ipc=n / cycles, mpki=1000 * misses / n)
    return row, obs


def deadline(*_):
    raise TimeoutError("stage deadline")


def main():
    start = monotonic()
    signal.signal(signal.SIGALRM, deadline)
    signal.alarm(SECONDS)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", required=True, choices=WINDOWS)
    parser.add_argument("--profiles", nargs="+", required=True)
    parser.add_argument("--out", type=Path, default=BUILD / "exit-sequence",
                        help="parent for new stage directories, existing stages are never overwritten")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true")
    mode.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    cfg, designs = resolve(args.stage, args.profiles)
    if not args.run:
        signal.alarm(0)
        return
    out = args.out / args.stage
    out.mkdir(parents=True, exist_ok=False)
    windows = WINDOWS[args.stage]
    errors, attempted, completed = {}, [], []
    try:
        (out / "designs.json").write_text(json.dumps(designs, indent=2))
        with (out / "rows.jsonl").open("x") as stream:
            for name, (offset, n) in windows.items():
                try:
                    data = cached(name, cfg, offset, n)
                    reference = None
                    for profile, design in designs.items():
                        if len(attempted) >= MAX_JOBS[args.stage] or monotonic() - start >= SECONDS:
                            deadline()
                        attempted.append((name, profile))
                        row, obs = sample(name, profile, design["arch"], cfg, data)
                        work = [(r["index"], r["pc"], r["actual"]) for r in obs]
                        if reference is not None and work != reference:
                            raise AssertionError("unmatched measured conditionals")
                        reference = work
                        (out / f"{name}.{profile}.branches.json").write_text(json.dumps(obs))
                        stream.write(json.dumps(row) + "\n")
                        stream.flush()
                        completed.append((name, profile))
                        print(len(completed), name, profile, n, row["cycles"], row["misses"], flush=True)
                except (ValueError, FileNotFoundError, AssertionError, RuntimeError) as exc:
                    errors[name] = repr(exc)
                    print("Incomplete", name, repr(exc), flush=True)
    except TimeoutError as exc:
        errors["deadline"] = str(exc)
    finally:
        signal.alarm(0)
        missing = [(name, p) for name in windows for p in designs if (name, p) not in completed]
        status = dict(seconds=monotonic() - start, attempts=len(attempted), completed=len(completed),
                      attempted=attempted, errors=errors, missing=missing, windows=windows)
        (out / "status.json").write_text(json.dumps(status, indent=2))
        print(f"{len(completed)}/{len(completed) + len(missing)} completed in {status['seconds']:.2f}s")
    if missing:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
