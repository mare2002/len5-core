"""Run the TAGE comparison on the saved Embench calls without a firmware build or Spike."""

import argparse
from copy import deepcopy
from pathlib import Path

from .native_study import BUILD, STUDY, manifest
from .analysis import experiments, plan, write_csv
from .benchmarks import select_benchmarks
from .config import load_config
from .results import benchmark_summary, reserve, save_benchmarks


CONFIG = Path(__file__).with_name("config") / "tage-sc-embench-2alu-rob32-prf64.yaml"


def cached_requests(config):
    names = select_benchmarks(CONFIG.parents[3], "embench", "", config["workload"]["exclude_benchmarks"])
    requests = {}
    for name in names:
        previous = manifest(name)
        cfg = deepcopy(config)
        cfg["simulation"]["warmup_instructions"] = previous["simulation"]["warmup_instructions"]
        cfg["workload"] = previous["workload"]
        folder = BUILD / "trace_artifacts" / ("benchmarks-" + STUDY) / name
        for field, path in (("trace", folder / "spike-trace.log"), ("elf", folder / "spike/main.elf")):
            if not path.is_file():
                raise FileNotFoundError(path)
            cfg["workload"][field] = str(path)
        requests[name] = cfg, {}
    return requests


def pooled(report):
    for seed in report["seeds"]:
        expected = None
        for arch in report["architectures"]:
            rows = [r for r in report["runs"] if r["seed"] == seed and r["architecture"] == arch]
            work = {r["benchmark"]: r["committed"] for r in rows}
            if expected is None:
                expected = work
            if len(rows) != len(report["benchmarks"]) or set(work) != set(report["benchmarks"]) or work != expected:
                raise ValueError(f"Missing or mismatched benchmark work for {arch}, seed {seed}")
            instructions = sum(work.values())
            cycles = sum(r["cycles"] for r in rows)
            misses = sum(r["counts"].get("bp_measured_mispredictions:conditional", 0) for r in rows)
            yield dict(profile=arch.split(".")[1], seed=seed, committed=instructions, cycles=cycles,
                       ipc=instructions / cycles, conditional_misses=misses, conditional_mpki=1000 * misses / instructions)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, choices=range(1, 7), default=6)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    config = load_config(CONFIG)
    config["simulation"]["parallel"]["workers"] = args.jobs
    requests = cached_requests(config)
    seeds = config["analysis"]["seeds"]
    if args.dry_run:
        print(f"{len(requests)} cached calls, {len(plan(requests, seeds)[2])} simulations, seeds {seeds}")
        return
    destination = reserve(BUILD, "benchmarks", "tage-sc-mixed")
    print(destination, flush=True)
    batch = experiments(requests, seeds, keep_partial=True)
    report = benchmark_summary("embench", batch)
    save_benchmarks(report, destination)
    if report["failures"]:
        raise SystemExit("Incomplete results. See failures in summary.json.")
    write_csv(destination / "pooled.csv", list(pooled(report)))
    print(destination / "pooled.csv")


if __name__ == "__main__":
    main()
