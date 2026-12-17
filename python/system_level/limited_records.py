"""Cold, single-worker record-TAGE comparison from existing Embench traces only."""
import argparse
import csv
from hashlib import sha256
from itertools import islice
import json
from pathlib import Path
import signal
from time import monotonic

import yaml

from .benchmarks import select_benchmarks
from .config import configure, load_config, variant_config, RECORD_DEPTHS
from .profiles import describe, display
from .simulator import Simulator
from .spike import records
from .workload import load_program, sample_timing, validate_program

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "build/simulation"
STUDY = "tage-b-embench-len5-eu-rob64-prf96"
ARCHS = [f"basic_block_ooo_commit@fe_tage_{model}__single_both__tage_fetch_start"
         for model in ("single_table_raw_first", "two_record_raw_first", "exit")]
LIMIT = 3000


class CheckedBlocks(Simulator):
    """Verify each published block against the input indices without retaining an event log."""

    def publish_blocks(self, width=None):
        pos = self.committed
        groups = list(self.blocks.groups)
        count = super().publish_blocks(width)
        for group in groups[:self.blocks.published_groups]:
            for span in group.spans:
                if span.start != pos or pos + span.count > len(self.program):
                    raise AssertionError(f"noncontiguous publication at {pos}, span {span.start}/{span.count}")
                pos += span.count
        if pos != self.committed:
            raise AssertionError("publication count mismatch")
        return count


def settings():
    cfg = load_config(Path(__file__).with_name("config") / (STUDY + ".yaml"))
    cfg["architectures"]["enabled"] = ARCHS
    cfg["simulation"].update(warmup_instructions=0, record_events=False, max_cycles=200_000,
                             parallel={"workers": 1}, seed=42)
    cfg = configure(cfg)
    for arch in ARCHS:
        f = variant_config(cfg, arch)["frontend"]
        if (f["fetch_width"] != 8 or f["tage_pc_mode"] != "fetch_start"
                or [b["entries"] for b in f["tage"]["tables"]] != RECORD_DEPTHS
                or any(f[level + "_btb"]["layout"] != "single" or f[level + "_pc_mode"] != "bundle"
                       for level in ("l0", "l1"))):
            raise ValueError("unexpected study settings")
    return cfg


def exit_settings(path):
    raw = yaml.safe_load(path.read_text())
    bp = raw["branch_prediction"]
    if raw["frontends"] != ["branch_prediction"] or "sweep" in bp or len(bp["profiles"]) != 3:
        raise ValueError("limited comparison requires three explicit profiles only")
    info = {}
    cfg = load_config(path, plan_info=info)
    old = settings()
    for section in cfg.keys() - {"architectures", "frontend"}:
        if cfg[section] != old[section]:
            raise ValueError(f"incorrect limited comparison settings in {section}")
    archs = cfg["architectures"]["enabled"]
    expected = [(1, "longest", "taken_only"), (2, "longest", "taken_only"), (2, "tier", "taken_only")]
    if [p["name"] for p in bp["profiles"]] == ["exit_taken_1w", "exit_prefix_1w", "exit_prefix_2w"]:
        expected = [(1, "longest", "taken_only"), (1, "longest", "prefix_nt"), (2, "longest", "prefix_nt")]
    for arch, (ways, policy, mode) in zip(archs, expected, strict=True):
        wanted = variant_config(old, ARCHS[-1])["frontend"]
        wanted.pop("variants")
        wanted["tage"].update(record_mode="exit_packed", exit_tage_ways=ways,
                              exit_tage_policy=policy, exit_tage_nt_mode=mode)
        for table, rows in zip(wanted["tage"]["tables"], RECORD_DEPTHS):
            table["entries"] = rows // ways
        actual = variant_config(cfg, arch)["frontend"]
        actual.pop("variants")
        if not arch.startswith("basic_block_ooo_commit@bp.") or actual != wanted:
            raise ValueError(f"incorrect limited profile {arch}")
    return cfg, info


def inputs(name, cfg):
    folder = BUILD / "trace_artifacts" / ("benchmarks-" + STUDY) / name
    symbols = (folder / "symbols.txt").read_text().splitlines()
    entry = next(int(fields[0], 16) for fields in map(str.split, symbols)
                 if len(fields) == 3 and fields[2] == "benchmark")
    trace = folder / "spike-trace.log"
    elf = folder / "spike/main.elf"
    # Bound the search for the timed call too. No generation, simulation or warm-up of the prefix.
    if not elf.is_file() or not any(pc == entry for pc, *_ in islice(records(trace, 0), 500_000)):
        raise ValueError("missing ELF or no timed entry within cached prefix")
    window = dict(cfg["workload"], type="spike", trace=str(trace), elf=str(elf), trace_hart=0,
                  trace_start_pc=entry, trace_stop_after_call=entry, trace_stop_at_self_jump=True,
                  trace_skip=0, instructions=LIMIT)
    program = load_program(window, 42)
    if not 0 < len(program) <= LIMIT or program[0].pc != entry:
        raise ValueError("invalid instruction window")
    validate_program(program, cfg["execution"])
    return program, sample_timing(program, cfg, 42), str(elf)


def sample(name, arch, cfg, program, timings, elf):
    sim = CheckedBlocks(arch, cfg, program, timings, seed=42, elf=elf)
    result = sim.run()
    if result["committed"] != len(program) or sim.cursor != len(program):
        raise AssertionError("different committed work")
    c, f = sim.stats.counts, result["frontend"]
    row = dict(benchmark=name, architecture=result["architecture"], committed=len(program),
               digest=sha256(repr(program).encode()).hexdigest(), cycles=result["cycles"], ipc=result["ipc"])
    for field in ("conditional_mpki", "exit_accuracy", "bim_helpful", "bim_harmful",
                  "record_tag_conflicts", "slot_conflicts", "hardware_direction_sram_bits",
                  "record_snapshot_bits", "extra_metadata_bits", "btq_selected_slot_bits"):
        row[field] = f.get(field, 0)
    for key in ("bp_measured_mispredictions:conditional", "bp_exit_correct", "bp_exit_decisions",
                "bp_bim_compared", "bp_bim_unresolved", "record_bank_reads", "fe_redirects:l1",
                "fe_redirects:final", "fe_redirects:backend", "tage_training_operations", "exit_retargets",
                "exit_invalidations", "tage_training_incorrect_provider_writes", "tage_stale_allocations",
                "tage_training_suppressed_provider_updates", "tage_training_suppressed_allocations"):
        row[key] = c[key]
    if "@bp." in arch:
        row["profile"] = display(arch.partition("@")[2])
        for field in ("exit_tage_nt_mode", "exit_tage_ways", "exit_tage_sets", "exit_policy",
                      "exit_tage_retarget_policy"):
            row[field] = f[field]
        for key in ("bp_cond_misses_taken", "bp_cond_misses_nt", "bp_cond_instructions",
                    "bp_dir_predictions", "bp_slot_bim_misses", "bp_slot_bim_helpful", "bp_slot_bim_harmful",
                    "btq_dropped_correct_path", "tage_lookups",
                    "bim_lost_updates", "bim_stale_metadata", "bim_bypass_hits"):
            row[key] = c[key]
        assert c["bp_cond_misses_taken"] + c["bp_cond_misses_nt"] == c["bp_measured_mispredictions:conditional"]
        for key in ("partial_aliases", "blocked_allocations", "retargets_early", "retargets_exhaustion",
                    "negative_allocations", "negative_hits", "negative_retargets", "unknown_provider",
                    "multi_hits", "disagree_tier", "disagree_confidence", *(f"confidence_{i}" for i in range(1, 8))):
            row["exit_" + key] = c["exit_" + key]
    return row


def stop(*_):
    raise TimeoutError("comparison deadline")


def main():
    start = monotonic()
    signal.signal(signal.SIGALRM, stop)
    signal.alarm(590)  # Allow time to flush partial results before the external hard stop.
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--config", type=Path, help="validated equal-storage Exit comparison")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    out = args.output or BUILD / ("limited-exit" if args.config else "limited-records")
    cfg, info = exit_settings(args.config) if args.config else (settings(), {})
    archs = cfg["architectures"]["enabled"]
    names = select_benchmarks(ROOT, "embench", "", cfg["workload"]["exclude_benchmarks"])
    if len(names) != 13 or len(archs) != 3:
        raise ValueError("expected 13 groups of three")
    print(f"{len(names)} x 3, <= {LIMIT} commits, cold, seed 42, serial, no events, 590s stop", flush=True)
    pending = [(name, arch) for name in names for arch in archs]
    if args.config or args.dry_run:
        describe(cfg, info, len(pending), detailed=args.dry_run)
        print("Benchmarks", names, flush=True)
    if args.dry_run:
        signal.alarm(0)
        return
    out.mkdir(parents=True, exist_ok=False)
    (out / "config.json").write_text(json.dumps(cfg, indent=2))
    for arch in archs:
        resolved = variant_config(cfg, arch)
        resolved["frontend"].pop("variants")
        (out / (arch + ".json")).write_text(json.dumps(resolved, indent=2))
    (out / "plan.json").write_text(json.dumps(pending))
    errors = {}
    try:
        with (out / "samples.csv").open("x") as stream:
            writer = None
            for name in names:
                try:
                    data = inputs(name, cfg)
                except (ValueError, FileNotFoundError, StopIteration) as exc:
                    errors[name] = str(exc) or "no benchmark symbol"
                    continue
                for arch in archs:
                    row = sample(name, arch, cfg, *data)
                    if writer is None:
                        writer = csv.DictWriter(stream, fieldnames=list(row))
                        writer.writeheader()
                    writer.writerow(row)
                    stream.flush()
                    pending.remove((name, arch))
                print(name, len(data[0]), round(monotonic() - start, 2), flush=True)
    except TimeoutError as exc:
        errors["timeout"] = str(exc)
    finally:
        signal.alarm(0)
        report = dict(seconds=monotonic() - start, completed=39-len(pending), incomplete=pending, errors=errors)
        (out / "status.json").write_text(json.dumps(report, indent=2))
        print(report)
    if pending:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
