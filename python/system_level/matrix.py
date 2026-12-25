"""Compact seed-paired views of one saved benchmark suite, indexed by thread order."""

from collections import defaultdict
from math import isfinite

from .analysis import BLOCKS, IDEAL, LEN5, NORMAL, PAIRS
from .config import ARCHITECTURES, BLOCK_PRF, BRANCH_FORWARDING_SUFFIX, UNIFIED_RS, UNIFIED_SUFFIX, backend_name
from .results import metric_summary

# Labels include units and describe the denominator for every normalized metric.
LABELS = {
    "ipc": "SMT aggregate IPC (instructions/cycle)",
    "thread_0_ipc": "Thread 0 IPC (instructions/cycle)",
    "thread_1_ipc": "Thread 1 IPC (instructions/cycle)",
    "weighted_speedup": "Weighted speedup (× isolated throughput)",
    "vs_normal": "IPC relative to normal OoO (×)",
    "vs_len5": "IPC relative to LEN5 OoO (×)",
    "vs_blocks": "IPC relative to basic-block OoO (×)",
    "vs_block_prf": "IPC relative to basic-block unified PRF (×)",
    "vs_ideal": "IPC relative to Ideal Commit (×)",
    "vs_ideal_block": "IPC relative to Ideal Block Commit (×)",
    "rob_occupancy": "ROB occupancy (entries)",
    "cdb_utilization": "CDB bandwidth utilization (fraction)",
    "issue_utilization": "Execution issue utilization (fraction)",
    "cdb_contention": "Cycles with CDB contention (fraction)",
    "retire_blocked": "Cycles with work in ROB and no retirement (fraction)",
    "recovery_wait": "Detection to backend flush (cycles/event)",
    "squash_rate": "Squashed instructions per 1,000 commits",
    "unified_prf_occupancy": "Unified PRF occupancy (registers)",
    "block_occupancy": "Active basic blocks (slots)",
    "merge_utilization": "Block merge bandwidth utilization (fraction)",
    "merge_rate": "Block merges per core cycle",
    "flush_utilization": "Block flush bandwidth utilization (fraction)",
    "cycles": "Completion time (core cycles)",
    "storage_bits": "Modeled hardware storage (bits)",
    "unified_rs_occupancy": "Unified integer RS occupancy (entries)",
    "unified_forwarding_backlog": "Results waiting for local forwarding (entries)",
    "unified_forwarding_delay": "Local forwarding arbitration delay (cycles/result)",
    "unified_buffer_stalls": "Cycles with wrapper completion buffer stalls (fraction)",
    "unified_rs_full": "Cycles with unified RS full stalls (fraction)",
    "wrapper_port_utilization": "Mean wrapper issue-port utilization (fraction)",
    "branch_direct_wakeups": "Branch RS wakeups through the wrapper",
    "branch_cdb_wakeups": "Branch RS wakeups through the CDB",
    "branch_direct_wakeup_lead": "Branch wakeup lead over producer CDB broadcast (cycles)",
    "retirement_utilization": "Commit bandwidth utilization (fraction)",
}
# Frontend summary fields (simulator.py), present only when the frontend is modeled.
FRONTEND_LABELS = {
    "fetch_ipc": "Fetch IPC, all paths (instructions/cycle)",
    "correct_path_fetch_ipc": "Correct-path fetch IPC (instructions/cycle)",
    "issue_ipc": "Dispatch IPC, all paths (instructions/cycle)",
    "frontend_starvation": "Cycles with dispatch starved by an empty frontend (fraction)",
    "backend_starvation": "Backend dispatch stalls per cycle",
    "wrong_path_fetch_fraction": "Wrong-path fetched instructions (fraction)",
    "mpki": "Mispredictions per 1,000 commits",
    "conditional_mpki": "Conditional-branch mispredictions per 1,000 commits",
    "target_mpki": "Target mispredictions per 1,000 commits",
    "return_mpki": "Return mispredictions per 1,000 commits",
    "final_accuracy": "Final prediction accuracy (fraction)",
    "final_direction_accuracy": "Final direction accuracy (fraction)",
    "final_target_accuracy": "Final target accuracy (fraction)",
    "l0_accuracy": "L0 prediction accuracy (fraction)",
    "l0_direction_accuracy": "L0 direction accuracy (fraction)",
    "l0_target_accuracy": "L0 target accuracy (fraction)",
    "l1_accuracy": "L1 prediction accuracy (fraction)",
    "l1_direction_accuracy": "L1 direction accuracy (fraction)",
    "l1_target_accuracy": "L1 target accuracy (fraction)",
    "l0_btb_hit_rate": "L0 BTB hit rate (fraction)",
    "l1_btb_hit_rate": "L1 BTB hit rate (fraction)",
    "icache_hit_rate": "I-cache hit rate (fraction)",
    "return_accuracy": "Return target accuracy (fraction)",
    "ras_coverage": "Returns with a valid RAS entry (fraction)",
    "ras_accuracy": "RAS prediction accuracy (fraction)",
    "ras_l1_fallback_accuracy": "L1 BTB fallback accuracy for returns (fraction)",
    "ras_l0_fallback_accuracy": "L0 BTB fallback accuracy for returns (fraction)",
    "btq_drop_rate": "Dropped branch-training updates (fraction)",
    "tage_bypass_hit_rate": "TAGE bypass hits per training update",
    "predictor_storage_bits": "Modeled predictor storage (bits)",
    "direction_accuracy": "GShare/TAGE direction accuracy (fraction)",
    "l1_redirect_pki": "L1 redirects per 1,000 commits",
    "predecode_redirect_pki": "Predecode corrections per 1,000 commits",
    "hdp_redirect_pki": "GShare/TAGE redirects per 1,000 commits",
    "history_only_correction_pki": "History-only corrections per 1,000 commits",
    "hdp_replay_pki": "GShare/TAGE replays per 1,000 commits",
    "correction_cycles_pki": "Frontend correction cycles per 1,000 commits",
    "prediction_pending_stall": "Cycles with dispatch waiting for GShare/TAGE (fraction)",
    "history_regeneration_stall": "Cycles with predecode waiting for history regeneration (fraction)",
    "history_bits_per_bundle": "History bits appended per fetch bundle",
    "wrong_path_icache_fraction": "Wrong-path instruction memory requests (fraction)",
    "hdp_latency_from_request": "GShare/TAGE response after the memory request (cycles)",
    "hdp_latency_from_issue_queue": "GShare/TAGE response after issue-queue insertion (cycles)",
    "block_history_recovery_pki": "Block history recoveries per 1,000 commits",
    "tage_lookup_provider_rate": "Speculative TAGE provider hit rate (fraction)",
    "hardware_direction_sram_bits": "Direction SRAM (bits)",
    "ebtb_physical_conflict_rate": "EBTB physical conflicts per candidate (fraction)",
    "extension_displacements": "Shared offset owner changes",
    "tage_stale_allocations": "Stale group allocations",
    "tage_stale_clears": "Stale usefulness clears",
    "tage_group_replacements": "Tag groups replaced",
    "tage_siblings_lost": "Valid siblings lost",
    "tage_shared_u_blocked": "Candidate banks blocked by shared U",
    "tage_stale_group_writes": "Stale group writes beyond bypass",
    "tage_provider_base": "TAGE provider: base predictor (fraction)",
    **{f"tage_provider_t{i}": f"TAGE provider: table {i} (fraction)" for i in range(16)},
}
LABELS.update(FRONTEND_LABELS)


PERCENT_METRICS = {"cdb_utilization", "issue_utilization", "cdb_contention", "retire_blocked",
                   "merge_utilization", "flush_utilization"}
PERCENT_METRICS.update(("unified_buffer_stalls", "unified_rs_full", "wrapper_port_utilization", "retirement_utilization"))
PERCENT_METRICS.update(m for m, label in FRONTEND_LABELS.items() if label.endswith("(fraction)"))
RATIO_METRICS = {NORMAL: "vs_normal", LEN5: "vs_len5", BLOCKS: "vs_blocks", IDEAL: "vs_ideal",
                 "ideal_commit_ooo": "vs_ideal_block"}
for architecture, metric in tuple(RATIO_METRICS.items()):
    for suffix, label in ((UNIFIED_SUFFIX, "unified RS"),
                          (BRANCH_FORWARDING_SUFFIX, "unified RS + branch forwarding")):
        RATIO_METRICS[architecture + suffix] = metric + suffix
        LABELS[metric + suffix] = LABELS[metric].replace(" (×)", f" ({label}) (×)")
RATIO_METRICS[BLOCK_PRF] = "vs_block_prf"


def heatmap_label(value: float | None, metric: str) -> str:
    """Format cell labels while keeping the underlying values in their recorded units."""
    if value is None:
        return "—"
    if metric in PERCENT_METRICS:
        return f"{value:.1%}"
    if metric in {"cycles", "storage_bits", "predictor_storage_bits"}:
        return f"{value / 1000:.1f}k" if value >= 1000 else f"{value:.0f}"
    return f"{value:.2f}"


def color_limits(values, centered: bool = False) -> tuple[float, float]:
    """One scale for every architecture, including filtered views of the same metric."""
    values = [v for v in values if v is not None and isfinite(v)]
    if centered:
        radius = max((abs(v - 1) for v in values), default=0) or .01
        return max(0, 1 - radius), 1 + radius
    return 0, max(values, default=0) or 1


def measured(run: dict) -> dict:
    values = {key: run[key] for key in ("ipc", "cycles", "weighted_speedup", "issue_utilization",
                                          "cdb_utilization", "merge_utilization", "flush_utilization",
                                          "retirement_utilization")
              if run.get(key) is not None}
    for key, source in (("rob_occupancy", "rob_occupancy"), ("block_occupancy", "block_occupancy"),
                        ("merge_rate", "merge_operations_per_cycle"),
                        ("unified_prf_occupancy", "unified_prf_occupancy"),
                        ("recovery_wait", "recovery_detection_to_flush"),
                        ("unified_rs_occupancy", "rs_occupancy:" + UNIFIED_RS),
                        ("unified_forwarding_delay", "unified_forwarding_delay"),
                        ("unified_forwarding_backlog", "unified_forwarding_backlog"),
                        ("branch_direct_wakeup_lead", "branch_direct_wakeup_lead")):
        sample = run.get("samples", {}).get(source, {})
        if sample.get("samples") and sample.get("mean") is not None:
            values[key] = sample["mean"]
    if run.get("cycles") and "counts" in run:
        for key, source in (("cdb_contention", "cdb_contention_cycles"),
                            ("retire_blocked", "retire_blocked_cycles")):
            values[key] = run["counts"].get(source, 0) / run["cycles"]
        if run.get("committed"):
            values["squash_rate"] = 1000 * run["counts"].get("squashed_instructions", 0) / run["committed"]
    if wrappers := run.get("wrappers"):
        values["wrapper_port_utilization"] = sum(w["issue_utilization"] for w in wrappers.values()) / len(wrappers)
        values["unified_buffer_stalls"] = run["counts"].get("unified_completion_buffer_stall_cycles", 0) / run["cycles"]
        values["unified_rs_full"] = run["counts"].get("unified_rs_full_cycles", 0) / run["cycles"]
    for key in ("branch_direct_wakeups", "branch_cdb_wakeups"):
        if key in run.get("counts", {}):
            values[key] = run["counts"][key]
    if run.get("storage", {}).get("total_bits") is not None:
        values["storage_bits"] = run["storage"]["total_bits"]
    for key in FRONTEND_LABELS:
        if type(value := run.get("frontend", {}).get(key)) in (int, float):
            values[key] = value
    return values


def _point_signature(run: dict) -> tuple:
    return (run.get("point", 0), tuple(sorted((k, repr(v)) for k, v in run.get("parameters", {}).items())),
            run.get("mode"), tuple(run.get("workloads", ())))


def _comparison_key(run: dict) -> tuple | None:
    if run.get("smt_mode") != "enabled":
        return _point_signature(run)
    if run.get("measurement_policy") != "reference_completion" or run.get("reference_thread") not in (0, 1):
        return None
    threads = sorted(run.get("threads", ()), key=lambda t: t["thread_id"])
    workload_signature = tuple((t.get("benchmark"), t.get("instructions_per_iteration")) for t in threads)
    return (*_point_signature(run), run["reference_thread"], run.get("reference_benchmark"), workload_signature)


def _trial_views(joint: dict | None, alone: dict, paired: bool) -> dict:
    """A sequential baseline runs one full iteration of each program on its own."""
    views = {}
    if not paired:
        if alone:
            views["isolated"] = measured(next(iter(alone.values())))
        return views

    isolated = {}
    isolated_cycles = {}
    for tid, run in alone.items():
        isolated[f"thread_{tid}_ipc"] = run["ipc"]
        isolated_cycles[tid] = run["cycles"]
        if run.get("storage", {}).get("total_bits") is not None:
            isolated["storage_bits"] = run["storage"]["total_bits"]
    if joint:
        smt = views["smt"] = measured(joint)
        relative = {}
        for thread in joint.get("threads", ()):
            tid = thread["thread_id"]
            key = f"thread_{tid}_ipc"
            smt[key] = thread["ipc"]
            if thread.get("isolated_ipc") is not None and thread.get("isolated_cycles"):
                isolated[key] = thread["isolated_ipc"]
                isolated_cycles[tid] = thread["isolated_cycles"]
            if isolated.get(key):
                relative[key] = smt[key] / isolated[key]
        if "weighted_speedup" in smt:
            relative["weighted_speedup"] = smt["weighted_speedup"]
        if relative:
            views["relative"] = relative
    if isolated_cycles.keys() == {0, 1}:
        cycles = sum(isolated_cycles.values())
        isolated["cycles"] = cycles
        isolated["ipc"] = sum(isolated[f"thread_{tid}_ipc"] * n for tid, n in isolated_cycles.items()) / cycles
    if isolated:
        views["isolated"] = isolated
    return views


def _pooled_ipc(rows, benchmarks, seeds, architectures):
    """Pool raw counts only for complete single-thread benchmark panels."""
    if len(benchmarks) < 2 or not seeds:
        return None
    totals = {}
    for arch in sorted(architectures):
        runs = [rows[label].get(seed, {}).get(arch, {}).get(0, {})
                for label in benchmarks for seed in seeds]
        if any(r.get("committed") is None or not r.get("cycles") for r in runs):
            continue
        committed = sum(r["committed"] for r in runs)
        cycles = sum(r["cycles"] for r in runs)
        totals[arch] = dict(committed=committed, cycles=cycles, ipc=committed / cycles)
    return totals or None


def build_matrix(report: dict) -> dict:
    pairs = {label: tuple(pair) for label, pair in report.get("benchmark_pairs", {}).items()}
    for run in report.get("runs", ()):
        if len(run.get("workloads", ())) == 2:
            pairs.setdefault(run["benchmark"], tuple(run["workloads"]))
    rows = defaultdict(dict)
    for run in report.get("runs", ()):
        label = run["benchmark"]
        by_seed = rows[label].setdefault(run["seed"], {})
        arch = by_seed.setdefault(run["architecture"], {})
        slot = "joint" if run.get("smt_mode") == "enabled" else run.get("isolated_thread", 0)
        if slot in arch:
            raise ValueError(f"duplicate benchmark row for {label}, {run['architecture']}, seed {run['seed']}, {slot}")
        arch[slot] = run

    confidence = report.get("confidence") or next(
        (row["confidence"] for row in report.get("metrics", ()) if row.get("confidence")), .95)
    cells = []
    sorting_ipcs = defaultdict(list)
    arch_names = set(report.get("architectures", ()))
    scales = defaultdict(list)
    names = set()
    labels = dict.fromkeys([*report.get("benchmarks", ()), *pairs, *rows])
    for label in labels:
        workloads = pairs.get(label, (label, label))
        names.update(workloads)
        by_arch = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
        reference_ids = set()
        policies = set()
        for trials in rows[label].values():
            by_seed = {}
            keys = {}
            for arch, slots in trials.items():
                joint = slots.get("joint")
                alone = {tid: run for tid, run in slots.items() if tid != "joint"}
                views = _trial_views(joint, alone, label in pairs or joint is not None)
                by_seed[arch] = views
                keys[arch] = {}
                if joint:
                    keys[arch]["smt"] = _comparison_key(joint)
                    if joint.get("reference_thread") in (0, 1):
                        reference_ids.add(joint["reference_thread"])
                    policies.add(joint.get("measurement_policy", "unspecified"))
                if "isolated" in views:
                    source = joint if joint else next(iter(alone.values()))
                    keys[arch]["isolated"] = _point_signature(source)
                if backend_name(arch) == NORMAL and "isolated" in views:
                    for tid, name in enumerate(workloads):
                        ipc = views["isolated"].get(f"thread_{tid}_ipc")
                        if ipc is None and label not in pairs and tid == 0:
                            ipc = views["isolated"].get("ipc")
                        if ipc is not None:
                            # A program reused in several pairs should have one vote per sample.
                            sorting_ipcs[name].append((source["seed"], tid, ipc))
            for arch, views in by_seed.items():
                for view, values in views.items():
                    for numerator, baseline in PAIRS:
                        if backend_name(arch) != numerator:
                            continue
                        metric = RATIO_METRICS[baseline]
                        # A frontend variant compares with the baseline running the same variant.
                        baseline = arch.replace(numerator, baseline, 1)
                        denominator = by_seed.get(baseline, {}).get(view, {}).get("ipc")
                        key = keys[arch].get(view)
                        if denominator and key is not None and key == keys[baseline].get(view) and "ipc" in values:
                            values[metric] = values["ipc"] / denominator
                    for metric, value in values.items():
                        if isfinite(value):
                            by_arch[arch][view][metric].append(value)

        architectures = {}
        for arch, views in by_arch.items():
            arch_names.add(arch)
            variants = architectures[arch] = {}
            for view, metrics in views.items():
                stats = variants[view] = {}
                for metric, values in metrics.items():
                    summary = metric_summary(tuple(values), confidence)
                    mean = summary["mean"]
                    stats[metric] = {"mean": mean, "n": summary["trials"],
                                     "low": summary["ci_low"], "high": summary["ci_high"],
                                     "label": heatmap_label(mean, metric)}
                    scales[view, metric].append(mean)
        reference = next(iter(reference_ids)) if len(reference_ids) == 1 else None
        cells.append({"names": list(workloads), "architectures": architectures,
                      "reference_thread": reference, "reference_benchmark": workloads[reference] if reference is not None else None,
                      "policies": sorted(policies), "label": label})
    limits = {f"{view}/{metric}": color_limits(values, view == "relative" or metric.startswith("vs_"))
              for (view, metric), values in scales.items()}
    limit_labels = {key: [heatmap_label(value, key.split("/")[1]) for value in bounds]
                    for key, bounds in limits.items()}
    rank = {}
    for name, samples in sorting_ipcs.items():
        unique = set(samples)
        rank[name] = sum(ipc for _, _, ipc in unique) / len(unique)
    failures = [{k: f.get(k) for k in ("benchmark", "architecture", "smt_mode", "seed", "phase")}
                for f in report.get("failures", ())]
    return {"suite": report.get("suite", "Benchmark suite"), "names": sorted(names), "pairs": cells,
            "paired": bool(pairs),
            "pooled_ipc": None if pairs else _pooled_ipc(rows, labels, report.get("seeds"), arch_names),
            # Report order first, so `backend@variant` names keep the configured order.
            "architectures": [a for a in dict.fromkeys([*report.get("architectures", ()), *ARCHITECTURES, *sorted(arch_names)])
                              if a in arch_names],
            "sort_ipc": rank, "limits": limits, "limit_labels": limit_labels, "labels": LABELS, "confidence": confidence,
            "seeds": report.get("seeds", []), "failures": failures}
