"""Frontend, branch-prediction, RAS, training-queue and occupancy figures.

Figures are drawn only when the corresponding statistics exist, so backend-only reports produce none.
Single-workload reports compare architectures (including ``arch@variant`` frontend variants) at the
first sweep point; suite reports use benchmark x architecture heatmaps with annotated values.
"""

from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
from statistics import fmean

from .profiles import display

STAGES = ("l0", "l1", "final")
REDIRECTS = ("l0", "l1", "final", "hdp", "ras_repair", "backend")
# Decoupled LEN5 models and their baselines with identical tables; "_bundle" variants use bundle history.
PAIRS = (("gshare_len5", "gshare"), ("tage_len5", "tage"))
CORRECTIONS = {"L1 redirects": "l1_redirect_pki", "predecode corrections": "predecode_redirect_pki",
               "GShare/TAGE redirects": "hdp_redirect_pki", "history-only corrections": "history_only_correction_pki",
               "GShare/TAGE replays": "hdp_replay_pki"}
RAS_EVENTS = ("ras_wraparounds", "ras_overflows", "ras_underflows", "ras_overflow_losses",
              "ras_overwritten_addresses", "ras_entries_invalidated", "ras_saved_top_restored", "ras_recoveries")
BTQ_EVENTS = ("btq_allocated", "btq_dropped", "btq_trained", "btq_flushed", "btq_confirmed_flushed")
LATENCIES = ("btq_prediction_to_training", "btq_issue_to_confirmation", "btq_confirmation_to_training",
             "btq_residence")
RECOVERY = ("branch_resolution_to_recovery", "recovery_to_first_correct_fetch", "recovery_to_first_correct_issue")
IDEAL_WORDS = ("ideal", "perfect", "unlimited")
LATENCY_HISTOGRAMS = ("fe_redirect_latency:final", "fe_redirect_latency:l1", "fe_redirect_latency:backend",
                      "recovery_to_first_correct_fetch", "recovery_to_first_correct_issue")


def _pyplot():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


def _save(fig, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(path, dpi=140)
    _pyplot().close(fig)


def heatmap(path: Path, title: str, rows: list[str], columns: list[str], values: dict, fmt: str = "{:.2f}",
            cmap: str = "viridis") -> None:
    """Annotated heatmap; missing cells stay blank."""
    if not rows or not columns or not values:
        return
    plt = _pyplot()
    import numpy as np
    data = np.array([[values.get((r, c), np.nan) for c in columns] for r in rows], dtype=float)
    fig, ax = plt.subplots(figsize=(max(5, 1.2 * len(columns) + 2.5), max(3, .42 * len(rows) + 1.6)))
    image = ax.imshow(data, aspect="auto", cmap=cmap)
    ax.set_xticks(range(len(columns)), columns, rotation=35, ha="right", fontsize=8)
    ax.set_yticks(range(len(rows)), rows, fontsize=8)
    finite = data[np.isfinite(data)]
    middle = (finite.min() + finite.max()) / 2 if finite.size else 0
    for i in range(len(rows)):
        for j in range(len(columns)):
            if np.isfinite(data[i, j]):
                ax.text(j, i, fmt.format(data[i, j]), ha="center", va="center", fontsize=7,
                        color="white" if data[i, j] < middle else "black")
    fig.colorbar(image, ax=ax, fraction=.04)
    ax.set_title(title, fontsize=10)
    _save(fig, path)


def bars(path: Path, title: str, categories: list[str], series: dict[str, list], ylabel: str,
         stacked: bool = False) -> None:
    series = {name: values for name, values in series.items() if any(v is not None for v in values)}
    if not categories or not series:
        return
    plt = _pyplot()
    fig, ax = plt.subplots(figsize=(max(6, 1.1 * len(categories) + 3), 4.4))
    width = .8 if stacked else .8 / len(series)
    bottom = [0.0] * len(categories)
    for offset, (name, values) in enumerate(series.items()):
        values = [v if v is not None else (0 if stacked else float("nan")) for v in values]
        x = [i + (0 if stacked else width * (offset - (len(series) - 1) / 2)) for i in range(len(categories))]
        ax.bar(x, values, width, bottom=bottom if stacked else None, label=name)
        if stacked:
            bottom = [b + v for b, v in zip(bottom, values)]
    ax.set_xticks(range(len(categories)), categories, rotation=25 if len(categories) > 3 else 0,
                  ha="right" if len(categories) > 3 else "center", fontsize=8)
    ax.set_ylabel(ylabel)
    ax.set_title(title, fontsize=10)
    ax.grid(axis="y", alpha=.2)
    ax.legend(fontsize=7, ncol=2)
    _save(fig, path)


def _first_point_rows(rows: list[dict]) -> list[dict]:
    first = min((row["point"] for row in rows), default=0)
    return [row for row in rows if row["point"] == first and row.get("smt_mode", "disabled") == "disabled"
            and row.get("isolated_thread") is None]


def plot_ebtb(rows: list[dict], output: Path) -> None:
    """Paired-seed means by workload, plus equal-weight means across workloads."""
    from .frontend import EBTB_WIDTHS, TARGET_KINDS

    samples = {}
    for row in rows:
        if not row["architecture"].partition("@")[2].startswith("ebtb_"):
            continue
        benchmark = row.get("benchmark", "workload")
        samples.setdefault(benchmark, {}).setdefault(row["architecture"], {})[row["metric"]] = row["mean"]
    if not samples:
        return
    if len(samples) > 1:
        aggregate = defaultdict(lambda: defaultdict(list))
        for variants in samples.values():
            for variant, metrics in variants.items():
                for name, value in metrics.items():
                    if value is not None:
                        aggregate[variant][name].append(value)
        samples["aggregate"] = {variant: {name: fmean(values) for name, values in metrics.items()}
                                for variant, metrics in aggregate.items()}

    metrics = (
        ("Branch misprediction rate", "branch_misprediction_rate"),
        ("Indirect accuracy", "indirect_accuracy"),
        ("Return accuracy", "return_accuracy"),
        ("Owner hit rate", "ebtb_owner_hit_rate"),
        ("Owner miss rate", "ebtb_owner_miss_rate"),
        ("Utilization", "ebtb_utilization"),
        ("Range rejection rate", "ebtb_range_rejection_rate"),
        ("EBTB savings (bits)", "ebtb_storage_savings_bits"),
        ("BTQ savings (bits)", "btq_storage_savings_bits"),
    )
    plt = _pyplot()
    for benchmark, variants in samples.items():
        destination = output / benchmark
        families = {name.partition("@ebtb_")[0] + "@ebtb_" + name.split("@ebtb_", 1)[1].split("_", 1)[0]
                    for name in variants if "@ebtb_" in name}
        for family in sorted(families):
            predictor = family.partition("@ebtb_")[2]
            file_prefix = predictor if len(families) <= 2 and len({x.partition("@")[0] for x in families}) == 1 else family
            data = [m for name, m in variants.items() if name.startswith(family + "_")
                    and "frontend:ebtb_depth" in m]
            if not data:
                continue
            by_config = {(m["frontend:ebtb_depth"], m["frontend:ebtb_displacement_bits"]): m for m in data}
            depths = sorted({depth for depth, _ in by_config})
            widths = sorted({width for _, width in by_config if width})
            fig, axes = plt.subplots(1, 3, figsize=(14, 4))

            def line(ax, points, label):
                points = sorted(points)
                if points:
                    ax.plot(*zip(*points), "o-", label=label)

            for width in widths:
                line(axes[0], [(d, m["ipc"]) for (d, w), m in by_config.items() if w == width or d == 0],
                     "full" if width == 64 else str(width))
            if not widths and (0, 0) in by_config:
                line(axes[0], [(0, by_config[0, 0]["ipc"])], "off")
            for depth in depths:
                if depth:
                    line(axes[1], [(w, m["ipc"]) for (d, w), m in by_config.items() if d == depth], str(depth))
                points = [(m["frontend:predictor_storage_bits"] / 1024, m["ipc"])
                          for (d, _), m in by_config.items() if d == depth and "frontend:predictor_storage_bits" in m]
                if points:
                    axes[2].scatter(*zip(*points), label=str(depth))
            for ax, xlabel in zip(axes, ("EBTB depth", "EBTB payload (64 = full)", "Predictor storage (Kibit)")):
                ax.set(xlabel=xlabel, ylabel="IPC")
                ax.grid(alpha=.2)
                if ax.lines or ax.collections:
                    ax.legend(fontsize=7)
            fig.suptitle(f"{benchmark} · {predictor.upper()} EBTB sweep")
            _save(fig, destination / f"{file_prefix}_ipc.png")

            columns = [f"{d}/{w if w != 64 else 'full'}" if d else "off" for d, w in sorted(by_config)]
            for group, suffix, fmt in ((metrics[:-2], "rates", "{:.3f}"), (metrics[-2:], "storage", "{:.0f}")):
                cells = {(title, column): m["frontend:" + key]
                         for (config, column) in zip(sorted(by_config), columns) for m in (by_config[config],)
                         for title, key in group if "frontend:" + key in m}
                heatmap(destination / f"{file_prefix}_{suffix}.png", f"{benchmark} · {predictor.upper()}",
                        [title for title, _ in group], columns, cells, fmt)

            fig, ax = plt.subplots(figsize=(7, 4))
            # Use the full-width 64-entry baseline for this workload-level distribution.
            baseline = by_config.get((64, 64), next(iter(by_config.values())))
            for kind in TARGET_KINDS:
                line(ax, [(w, baseline[f"frontend:target_coverage_{kind}_{w}"]) for w in EBTB_WIDTHS
                          if f"frontend:target_coverage_{kind}_{w}" in baseline], kind)
            ax.set(xlabel="Signed displacement width (bits)", ylabel="Cumulative aligned target coverage",
                   xticks=EBTB_WIDTHS, ylim=(0, 1.03))
            if ax.lines:
                ax.legend()
            _save(fig, destination / f"{file_prefix}_coverage.png")


def plot_bp_optimization(rows: list[dict], output: Path) -> None:
    """Keep every architecture variant distinct and use the same workloads in group averages."""
    groups = defaultdict(lambda: defaultdict(lambda: defaultdict(dict)))
    for row in rows:
        variant = row["architecture"].partition("@")[2]
        if not variant.startswith("bp_"):
            continue
        group = variant.split("_", 2)[1]
        context = (row.get("point", 0), row.get("smt_mode", "disabled"), row.get("isolated_thread"),
                   json.dumps(row.get("parameters") or {}, sort_keys=True),
                   json.dumps(row.get("measurement_policy"), sort_keys=True))
        metrics = groups[group, context][row.get("benchmark", "workload")][row["architecture"]]
        if row["metric"] in metrics:
            raise ValueError(f"ambiguous branch predictor plot row for {row['architecture']} in {context}")
        metrics[row["metric"]] = row["mean"]

    for (group, context), benchmarks in groups.items():
        point, mode, isolated, parameters, measurement = context
        directory = output / group
        if context != (0, "disabled", None, "{}", "null"):
            digest = sha256(repr(context).encode()).hexdigest()[:12]
            directory /= f"point-{point}-{mode}-{digest}"
        archs = sorted({arch for points in benchmarks.values() for arch in points})
        paired = [points for points in benchmarks.values() if all("ipc" in points.get(a, {}) for a in archs)]
        if len(benchmarks) > 1 and paired:
            average = {}
            for arch in archs:
                fields = set.intersection(*(set(points[arch]) for points in paired))
                average[arch] = {field: fmean(points[arch][field] for points in paired)
                                 for field in fields if all(points[arch][field] is not None for points in paired)}
            benchmarks["aggregate"] = average

        for benchmark, points in benchmarks.items():
            destination = directory / benchmark
            names = sorted(points)
            backends = {arch.partition("@")[0] for arch in names}
            labels = [arch.partition("@")[2].split("_", 2)[2] if len(backends) == 1 else arch for arch in names]

            def values(metric):
                return [points[arch].get(metric) for arch in names]

            title = f"{benchmark} · branch predictor experiment {group}"
            bars(destination / "ipc.png", title, labels, {"IPC": values("ipc")}, "Instructions / cycle")
            bars(destination / "accuracy.png", title, labels,
                 {label: values("frontend:" + field) for label, field in (
                     ("Indirect", "indirect_accuracy"), ("Return", "return_accuracy"),
                     ("All branches", "final_accuracy"))}, "Correct prediction fraction")
            bars(destination / "ownership.png", title, labels,
                 {label: values("frontend:" + field) for label, field in (
                     ("Physical conflict", "ebtb_physical_conflict_rate"), ("Owner miss", "ebtb_owner_miss_rate"),
                     ("Additional alias", "ebtb_source_alias_rate"))}, "Fraction of extended candidates")
            bars(destination / "storage_breakdown.png", title, labels,
                 {label: values("frontend:hardware_selected_" + field + "_bits")
                  for label, field in (("SRAM array", "sram"), ("Read registers", "output"), ("Other registers", "reg"))},
                 "Declared storage (bits)", stacked=True)
            bars(destination / "storage_comparison.png", title, labels,
                 {layout: values(f"frontend:hardware_{layout}_total_bits")
                  for layout in ("current", "optimized", "selected")}, "Affected storage (bits)")
            area_field = "predictor_btq_control_um2"
            bars(destination / "area.png", title, labels,
                 {name: [area / 1e6 if area is not None else None for area in
                         values(f"frontend:estimated_selected_{name}_{area_field}")]
                  for name in ("low", "central", "high")}, "Estimated predictor + BTQ area (mm²)")

            if group == "b" and all("frontend:ebtb_depth" in p and "ipc" in p for p in points.values()):
                plt = _pyplot()
                fig, axes = plt.subplots(1, 2, figsize=(11, 4))
                off = [(0, p["ipc"]) for p in points.values() if p.get("frontend:ebtb_depth") == 0]
                for absolute, width in sorted({
                    (p["frontend:ebtb_absolute"], p["frontend:ebtb_displacement_bits"]) for p in points.values()
                    if p.get("frontend:ebtb_depth")
                }):
                    observations = off + [(p["frontend:ebtb_depth"], p["ipc"]) for p in points.values()
                                          if p.get("frontend:ebtb_depth") and p["frontend:ebtb_absolute"] == absolute
                                          and p["frontend:ebtb_displacement_bits"] == width]
                    axes[0].plot(*zip(*sorted(observations)), "o-", label="absolute" if absolute else f"rel {width}")
                for depth in sorted({p.get("frontend:ebtb_depth") for p in points.values()} - {0, None}):
                    series = sorted((65 if p["frontend:ebtb_absolute"] else p["frontend:ebtb_displacement_bits"],
                                     p["ipc"]) for p in points.values() if p["frontend:ebtb_depth"] == depth)
                    axes[1].plot(*zip(*series), "o-", label=str(depth))
                axes[1].set_xticks([21, 24, 32, 40, 64, 65], ["21", "24", "32", "40", "rel64", "abs64"])
                for ax, label in zip(axes, ("EBTB capacity", "EBTB format")):
                    ax.set(xlabel=label, ylabel="IPC")
                    if ax.lines:
                        ax.legend(fontsize=7)
                _save(fig, destination / "capacity_and_width.png")

            tradeoff = [(area / 1e6, ipc, label) for area, ipc, label in zip(
                values(f"frontend:estimated_selected_central_{area_field}"), values("ipc"), labels)
                        if area is not None and ipc is not None]
            if tradeoff:
                plt = _pyplot()
                fig, ax = plt.subplots(figsize=(8, 5))
                frontier = []
                best = -1.
                # The highest IPC at an equal area is the only point that can advance the frontier.
                for x, y, label in sorted(tradeoff, key=lambda point: (point[0], -point[1])):
                    ax.scatter(x, y, s=18)
                    if y > best:
                        frontier.append((x, y))
                        best = y
                        ax.annotate(label, (x, y), fontsize=7)
                ax.plot(*zip(*frontier), "k--", label="Pareto frontier")
                ax.set(xlabel="Estimated predictor + BTQ area (mm²)", ylabel="IPC", title=title)
                ax.legend()
                _save(fig, destination / "ipc_area_pareto.png")


def plot_independent(rows, output):
    """One series per backend/frontend. Keep every sweep point and measurement view."""
    panels = defaultdict(lambda: defaultdict(dict))
    for row in rows:
        if "@fe_" not in row["architecture"] and "@bp." not in row["architecture"]:
            continue
        metric = row["metric"]
        if metric not in ("storage:total_bits", "ipc", "frontend:mpki"):
            continue
        key = (row.get("benchmark", "workload"), row["smt_mode"], row.get("isolated_thread"))
        values = panels[key][row["architecture"], row["point"]]
        if metric in values:
            raise ValueError(f"duplicate observation for {key}, {row['architecture']}")
        values[metric] = row["mean"]
    for index, (key, points) in enumerate(panels.items()):
        plt = _pyplot()
        fig, axes = plt.subplots(1, 2, figsize=(14, 6))
        for arch in dict.fromkeys(a for a, _ in points):
            series = [v for (a, _), v in points.items() if a == arch and "storage:total_bits" in v]
            for ax, metric, label in zip(axes, ("ipc", "frontend:mpki"), ("IPC", "Branch MPKI")):
                sample = [(v["storage:total_bits"] / 1024, v[metric]) for v in series if metric in v]
                if sample:
                    backend, _, variant = arch.partition("@")
                    ax.scatter(*zip(*sample), label=backend + "@" + display(variant), s=35, alpha=.8)
                ax.set(xlabel="Modeled storage (Kibit)", ylabel=label)
                ax.grid(alpha=.2)
        fig.suptitle("  ·  ".join(str(x) for x in key if x is not None))
        axes[-1].legend(loc="center left", bbox_to_anchor=(1, .5), fontsize=8)
        _save(fig, output / "independent" / f"storage_{index}.png")


def plot_frontend_workload(report: dict, output: Path, labels: dict) -> None:
    from .results import metric_rows
    all_rows = metric_rows(report)
    plot_independent(all_rows, output)
    plot_bp_optimization(all_rows, output / "bp_optimization")
    rows = _first_point_rows(all_rows)
    if not any(row["metric"].startswith("frontend:") for row in rows):
        return
    plot_ebtb(rows, output / "ebtb")
    value = {(row["architecture"], row["metric"]): row["mean"] for row in rows}
    archs = [a for a in dict.fromkeys(row["architecture"] for row in rows)
             if (a, "frontend:fetch_ipc") in value]
    names = [labels.get(a, a) for a in archs]

    def get(metric: str) -> list:
        return [value.get((a, metric)) for a in archs]

    bars(output / "frontend" / "throughput.png", "Fetch, issue and commit throughput", names,
         {"committed IPC": get("ipc"), "fetch IPC": get("frontend:fetch_ipc"),
          "correct-path fetch IPC": get("frontend:correct_path_fetch_ipc"), "issue IPC": get("frontend:issue_ipc")},
         "Instructions per cycle")
    bars(output / "frontend" / "starvation.png", "Dispatch cycles lost to the frontend or backend", names,
         {"frontend starvation": get("frontend:frontend_starvation"),
          "backend starvation": get("frontend:backend_starvation")}, "Fraction of cycles")
    bars(output / "frontend" / "wrong_path.png", "Wrong-path work", names,
         {"fetched": get("count:fe_wrong_path_fetched"), "dispatched": get("count:wrong_path_dispatched"),
          "icache requests": get("count:icache_wrong_path_requests")}, "Instructions or requests")
    bars(output / "branch_prediction" / "accuracy_by_stage.png", "Correct-path prediction accuracy by stage", names,
         {**{stage: get(f"frontend:{stage}_accuracy") for stage in STAGES},
          "GShare/TAGE direction": get("frontend:direction_accuracy")}, "Accuracy")
    bars(output / "branch_prediction" / "corrections.png", "Frontend corrections per 1,000 instructions", names,
         {name: get("frontend:" + metric) for name, metric in CORRECTIONS.items()}, "Events per 1,000 instructions")
    bars(output / "branch_prediction" / "history.png", "Global history", names,
         {"bits appended per bundle": get("frontend:history_bits_per_bundle"),
          "block history recoveries per 1,000 instructions": get("frontend:block_history_recovery_pki")}, "Value")
    bars(output / "frontend" / "prediction_stalls.png", "Cycles lost to prediction corrections and backpressure", names,
         {"dispatch waiting for GShare/TAGE": get("frontend:prediction_pending_stall"),
          "predecode waiting for history regeneration": get("frontend:history_regeneration_stall")},
         "Fraction of cycles")
    bars(output / "frontend" / "prediction_latency.png", "GShare/TAGE response time (mean cycles)", names,
         {"after the instruction memory request": get("frontend:hdp_latency_from_request"),
          "after issue-queue insertion (negative: earlier)": get("frontend:hdp_latency_from_issue_queue"),
          "correction cycles per 1,000 instructions": get("frontend:correction_cycles_pki")}, "Cycles")
    bars(output / "branch_prediction" / "mpki.png", "Backend misprediction MPKI", names,
         {kind: get(f"frontend:{kind}_mpki") for kind in ("conditional", "target", "return")}, "MPKI", stacked=True)
    bars(output / "branch_prediction" / "redirects.png", "Frontend redirects by source", names,
         {source: get("count:fe_redirects:" + source) for source in REDIRECTS}, "Redirects", stacked=True)
    bars(output / "branch_prediction" / "overrides.png", "Useful and harmful prediction overrides", names,
         {f"{kind} {stage}": get(f"count:bp_override_{kind}:{stage}") for stage in ("l1", "final")
          for kind in ("useful", "harmful")}, "Correct-path instructions")
    bars(output / "ras" / "events.png", "RAS events", names,
         {name.removeprefix("ras_").replace("_", " "): get("count:" + name) for name in RAS_EVENTS}, "Events")
    bars(output / "ras" / "accuracy.png", "Return prediction", names,
         {"RAS coverage": get("frontend:ras_coverage"), "RAS accuracy": get("frontend:ras_accuracy"),
          "return accuracy": get("frontend:return_accuracy"),
          "L1 fallback accuracy": get("frontend:ras_l1_fallback_accuracy"),
          "L0 fallback accuracy": get("frontend:ras_l0_fallback_accuracy")}, "Fraction")
    bars(output / "training" / "btq.png", "Branch training queue", names,
         {name.removeprefix("btq_").replace("_", " "): get("count:" + name) for name in BTQ_EVENTS}, "Entries")
    bars(output / "training" / "latency.png", "Training latencies (mean cycles)", names,
         {name.removeprefix("btq_").replace("_", " "): get(name) for name in LATENCIES}, "Cycles")
    bars(output / "training" / "conflicts.png", "Training stalls", names,
         {"head-of-line blocking cycles": get("count:btq_head_of_line_blocking_cycles"),
          "SRAM write conflicts": get("count:btq_sram_conflicts")}, "Cycles")
    bars(output / "recovery" / "frontend_recovery.png", "Recovery latencies (mean cycles)", names,
         {name.replace("_", " "): get(name) for name in RECOVERY}, "Cycles")
    bars(output / "memory" / "icache.png", "Instruction cache", names,
         {"hit rate": get("frontend:icache_hit_rate")}, "Fraction")
    histograms(report, output, labels)
    occupancy_figures(rows, output, labels)
    storage = [(value.get((a, "frontend:predictor_storage_bits")), value.get((a, "ipc")), labels.get(a, a))
               for a in archs]
    storage = [item for item in storage if item[0] is not None and item[1] is not None]
    if len(storage) > 1:
        plt = _pyplot()
        fig, ax = plt.subplots(figsize=(7, 4.4))
        for bits, ipc, name in storage:
            ax.scatter(bits / 8192, ipc)
            ax.annotate(name, (bits / 8192, ipc), fontsize=7, xytext=(3, 3), textcoords="offset points")
        ax.set_xlabel("Modeled predictor storage (KiB)")
        ax.set_ylabel("Instructions per cycle")
        ax.grid(alpha=.2)
        _save(fig, output / "branch_prediction" / "ipc_vs_predictor_storage.png")
    ideal = [a for a in archs if any(word in a for word in IDEAL_WORDS)]
    if ideal:
        bars(output / "ideal_comparison" / "ipc.png", "Realistic versus idealized structures", names,
             {"IPC": get("ipc"), "MPKI": get("frontend:mpki")}, "Value")


def histograms(report: dict, output: Path, labels: dict) -> None:
    """Distributions from the raw runs (TAGE providers, return sources, occupancy histograms)."""
    runs = [run for run in report["runs"] if run["point"] == report["points"][0]["point"]
            and run.get("smt_mode", "disabled") == "disabled" and "frontend" in run]
    if not runs:
        return
    merged: dict[str, dict[str, Counter]] = defaultdict(lambda: defaultdict(Counter))
    allocations: dict[str, Counter] = defaultdict(Counter)
    for run in runs:
        arch = labels.get(run["architecture"], run["architecture"])
        for name in ("tage_provider", "return_target_source", "tage_useful", *LATENCY_HISTOGRAMS):
            merged[name][arch].update(run["histograms"].get(name, {}))
        for key, count in run["counts"].items():
            if key.startswith("tage_allocations:"):
                allocations[arch][key.partition(":")[2]] += count
    for name, title in (("tage_provider", "TAGE provider distribution"),
                        ("return_target_source", "Return target source"), ("tage_useful", "TAGE usefulness counters")):
        data = merged.get(name)
        if not data:
            continue
        keys = sorted({k for counter in data.values() for k in counter}, key=str)
        archs = list(data)
        bars(output / ("ras" if name == "return_target_source" else "branch_prediction") / f"{name}.png", title,
             archs, {str(k): [data[a][k] for a in archs] for k in keys}, "Count", stacked=True)
    latencies = {name: merged[name] for name in LATENCY_HISTOGRAMS if merged.get(name)}
    if latencies:
        plt = _pyplot()
        fig, axes = plt.subplots(1, len(latencies), figsize=(5 * len(latencies), 3.6), squeeze=False)
        for ax, (name, data) in zip(axes.flat, latencies.items()):
            for arch, counter in data.items():
                points = sorted((int(k), v) for k, v in counter.items())
                ax.step([k for k, _ in points], [v for _, v in points], where="mid", label=arch)
            ax.set_title(name.replace("_", " "), fontsize=9)
            ax.set_xlabel("Cycles")
            ax.legend(fontsize=6)
        _save(fig, output / "recovery" / "latency_distributions.png")
    if allocations:
        archs = list(allocations)
        tables = sorted({t for counter in allocations.values() for t in counter})
        bars(output / "branch_prediction" / "tage_allocations.png", "TAGE allocations per table", archs,
             {t: [allocations[a][t] for a in archs] for t in tables}, "Allocations")
    run = runs[0]
    occupancy = {name: record for name, record in run.get("occupancy", {}).items() if record["histogram"]}
    if occupancy:
        plt = _pyplot()
        names = list(occupancy)
        columns = 4
        fig, axes = plt.subplots((len(names) + columns - 1) // columns, columns,
                                 figsize=(14, 2.3 * ((len(names) + columns - 1) // columns)), squeeze=False)
        for ax, name in zip(axes.flat, names):
            histogram = {int(k): v for k, v in occupancy[name]["histogram"].items()}
            ax.bar(list(histogram), list(histogram.values()), width=1)
            ax.set_title(name, fontsize=8)
            ax.tick_params(labelsize=6)
        for ax in list(axes.flat)[len(names):]:
            ax.axis("off")
        fig.suptitle(f"Occupancy histograms (cycles) · {labels.get(run['architecture'], run['architecture'])} · seed {run['seed']}",
                     fontsize=10)
        _save(fig, output / "queue_occupancy" / "histograms.png")


def occupancy_figures(rows: list[dict], output: Path, labels: dict, *, group: str = "architecture") -> None:
    data: dict[str, dict] = defaultdict(dict)
    for row in rows:
        metric = row["metric"]
        if not metric.startswith("occupancy:"):
            continue
        structure, _, field = metric.removeprefix("occupancy:").rpartition(":")
        data[field].setdefault((structure, labels.get(row[group], row[group])), []).append(row["mean"])
    if not data:
        return
    structures = sorted({s for s, _ in data["mean"]})
    columns = list(dict.fromkeys(c for _, c in data["mean"]))
    for field, name, title, fmt in (
            ("mean", "mean.png", "Average occupancy (entries, time weighted)", "{:.1f}"),
            ("mean_percent", "utilization.png", "Average occupancy (% of capacity)", "{:.0f}"),
            ("peak", "peak.png", "Maximum occupancy (entries)", "{:.0f}"),
            ("empty_percent", "empty_percent.png", "Empty cycles (%)", "{:.0f}"),
            ("full_percent", "full_percent.png", "Full cycles (%)", "{:.0f}"),
            ("allocation_failures", "allocation_failures.png", "Allocation failures", "{:.0f}")):
        values = {key: fmean(v) for key, v in data.get(field, {}).items()}
        rows_present = [s for s in structures if any((s, c) in values for c in columns)]
        heatmap(output / "queue_occupancy" / name, title, rows_present, columns, values, fmt)


def plot_training_comparison(rows: list[dict], benchmarks: list[str], output: Path) -> None:
    names = {"tage_buffer": "TAGE Buffer", "btq_broadcast": "BTQ Broadcast", "btq_hybrid": "BTQ Hybrid"}
    by_backend = defaultdict(dict)
    for row in rows:
        backend, _, policy = row["architecture"].partition("@")
        if policy in names:
            by_backend[backend][row["benchmark"], policy, row["metric"]] = row["mean"]
    performance = {
        "ipc": "IPC", "cycles": "Execution cycles",
        "frontend:final_accuracy": "Branch prediction accuracy",
        "frontend:final_direction_accuracy": "Conditional branch prediction accuracy",
        "frontend:mpki": "Branch MPKI", "count:mispredictions": "Branch mispredictions",
        "frontend:frontend_starvation": "Frontend starvation (fraction of cycles)",
    }
    training = {f"count:tage_training_{key}": key.replace("_", " ").capitalize() for key in (
        "stale_direction_operands", "stale_usefulness_operands", "provider_replacement_hazards",
        "allocation_conflicts", "allocations", "suppressed_allocations", "resolved_by_buffer",
        "resolved_by_broadcast", "unresolved_hazards", "broadcasts", "broadcast_entries_updated",
        "broadcast_max_entries", "stale_corrected_after_insertion",
    )}
    extra = {
        "frontend:tage_bypass_hit_rate": "Recent-write buffer hit rate",
        "frontend:tage_broadcast_mean_entries": "Mean BTQ entries updated per broadcast",
        "occupancy:btq:mean": "Average BTQ occupancy",
        "occupancy:btq:peak": "Maximum BTQ occupancy",
        "count:btq_dropped": "Dropped BTQ records",
    }
    for backend, values in by_backend.items():
        directory = output / backend if len(by_backend) > 1 else output
        for metric, title in (performance | training | extra).items():
            filename = metric.removeprefix("count:tage_training_").replace(":", "_") + ".png"
            series = {label: [values.get((benchmark, policy, metric)) for benchmark in benchmarks]
                      for policy, label in names.items()}
            bars(directory / "absolute" / filename, title, benchmarks, series, title)
            baseline = series["TAGE Buffer"]
            ratios = {label: [value / base if value is not None and base else None
                              for value, base in zip(samples, baseline)] for label, samples in series.items()}
            bars(directory / "normalized" / filename, title, benchmarks, ratios, "Ratio to TAGE Buffer")


def plot_frontend_suite(report: dict, output: Path, labels: dict) -> None:
    plot_independent(report.get("metrics", ()), output)
    plot_bp_optimization(report.get("metrics", ()), output / "bp_optimization")
    rows = [row for row in report.get("metrics", ()) if row.get("smt_mode", "disabled") == "disabled"
            and row.get("isolated_thread") is None and row.get("point", 0) == 0]
    if not any(row["metric"].startswith("frontend:") for row in rows):
        return
    benchmarks = list(dict.fromkeys(row["benchmark"] for row in rows))
    plot_training_comparison(rows, benchmarks, output / "training" / "policies")
    plot_ebtb(rows, output / "ebtb")
    archs = list(dict.fromkeys(row["architecture"] for row in rows))
    columns = [labels.get(a, a) for a in archs]
    value = {(row["benchmark"], labels.get(row["architecture"], row["architecture"]), row["metric"]): row["mean"]
             for row in rows}

    def grid(metric: str) -> dict:
        return {(b, c): value[b, c, metric] for b in benchmarks for c in columns if (b, c, metric) in value}

    for directory, metric, title, fmt in (
            ("frontend", "ipc", "Committed IPC by benchmark and architecture", "{:.2f}"),
            ("frontend", "frontend:fetch_ipc", "Fetch IPC", "{:.2f}"),
            ("frontend", "frontend:frontend_starvation", "Frontend starvation (fraction of cycles)", "{:.2f}"),
            ("branch_prediction", "frontend:mpki", "Backend misprediction MPKI", "{:.1f}"),
            ("branch_prediction", "frontend:conditional_mpki", "Conditional-branch MPKI", "{:.1f}"),
            ("branch_prediction", "frontend:final_accuracy", "Final prediction accuracy", "{:.3f}"),
            ("branch_prediction", "frontend:direction_accuracy", "GShare/TAGE direction accuracy", "{:.3f}"),
            ("branch_prediction", "frontend:hdp_redirect_pki", "GShare/TAGE redirects per 1,000 instructions", "{:.1f}"),
            ("branch_prediction", "frontend:history_only_correction_pki",
             "History-only corrections per 1,000 instructions", "{:.2f}"),
            ("frontend", "frontend:prediction_pending_stall", "Dispatch waiting for GShare/TAGE (fraction of cycles)",
             "{:.2f}"),
            ("ras", "frontend:return_accuracy", "Return target accuracy", "{:.3f}"),
            ("ras", "frontend:ras_coverage", "RAS prediction coverage", "{:.2f}"),
            ("ras", "frontend:return_mpki", "Return-target MPKI", "{:.2f}"),
            ("training", "frontend:btq_drop_rate", "Dropped training opportunities (fraction)", "{:.2f}"),
            ("memory", "frontend:icache_hit_rate", "Instruction cache hit rate", "{:.3f}"),
            ("recovery", "recovery_to_first_correct_issue", "Recovery to first correct issue (cycles)", "{:.1f}")):
        heatmap(output / directory / (metric.replace("frontend:", "").replace(":", "_") + "_heatmap.png"),
                title, benchmarks, columns, grid(metric), fmt)
    for stage in STAGES:
        heatmap(output / "branch_prediction" / f"{stage}_accuracy_heatmap.png",
                f"{stage.upper()} stage accuracy", benchmarks, columns, grid(f"frontend:{stage}_accuracy"), "{:.3f}")
    occupancy_figures(rows, output, labels)
    compare_variants(archs, labels, benchmarks, value, output)
    ideal = [c for a, c in zip(archs, columns) if any(word in a for word in IDEAL_WORDS)]
    if ideal:
        reference = {}
        for b in benchmarks:
            for a, c in zip(archs, columns):
                base = next((labels.get(o, o) for o in archs if o.partition("@")[0] == a.partition("@")[0]), c)
                if (b, base, "ipc") in value and (b, c, "ipc") in value and value[b, base, "ipc"]:
                    reference[b, c] = value[b, c, "ipc"] / value[b, base, "ipc"]
        heatmap(output / "ideal_comparison" / "ipc_ratio_heatmap.png",
                "IPC relative to the first variant of the same backend", benchmarks, columns, reference, "{:.2f}",
                cmap="RdBu")


def compare_variants(archs: list[str], labels: dict, benchmarks: list[str], value: dict, output: Path) -> None:
    """IPC ratios for LEN5 versus baseline models and bundle versus full history, per backend."""
    present = set(archs)
    for name, title, pairs in (
            ("len5_vs_baseline", "IPC of the decoupled LEN5 model relative to its baseline",
             [(a, a.replace("@" + new, "@" + old, 1)) for a in archs for new, old in PAIRS
              if a.partition("@")[2] in (new, new + "_bundle")]),
            ("bundle_vs_full", "IPC with bundle history relative to full history",
             [(a, a.removesuffix("_bundle")) for a in archs if a.endswith("_bundle")])):
        ratios, columns = {}, []
        for numerator, baseline in pairs:
            if baseline not in present:
                continue
            column = f"{labels.get(numerator, numerator)} / {labels.get(baseline, baseline)}"
            columns.append(column)
            for b in benchmarks:
                top = value.get((b, labels.get(numerator, numerator), "ipc"))
                bottom = value.get((b, labels.get(baseline, baseline), "ipc"))
                if top is not None and bottom:
                    ratios[b, column] = top / bottom
        heatmap(output / "branch_prediction" / f"{name}_ipc_heatmap.png", title, benchmarks, columns, ratios,
                "{:.3f}", cmap="RdBu")
