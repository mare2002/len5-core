"""Configuration defaults and validation for simulation and sweeps."""

from copy import deepcopy
from dataclasses import dataclass
from math import inf, isfinite
from pathlib import Path
from random import Random
import re
from sys import float_info

import yaml

from .predictor_hardware import AREA_DEFAULTS, EXIT_BTB_SCORES

UNLIMITED = "unlimited"
VARIANT_SEPARATOR = "@"


class Names(tuple):
    """Architecture-name tuple whose membership test ignores an ``@frontend_variant`` suffix."""

    def __contains__(self, name: object) -> bool:
        if isinstance(name, str):
            name = name.partition(VARIANT_SEPARATOR)[0]
        return tuple.__contains__(self, name)


def limit(value: int | str | None) -> float:
    """Numeric capacity or bandwidth; ``unlimited`` becomes infinity (never a large finite constant)."""
    return inf if value == UNLIMITED else value


def head(items: list, count: float) -> list:
    return items if count == inf else items[:count]


def upto(count: float):
    """Iteration budget for a per-cycle bandwidth that may be unlimited."""
    from itertools import count as forever
    return forever() if count == inf else range(count)


DEFAULT_ARCHITECTURES = ("normal_ooo", "len5_ooo_commit", "basic_block_ooo_commit")
BLOCK_PRF = "basic_block_unified_prf"
RTL_BLOCK = "basic_block_rtl"
IDEAL = "ideal_commit"
IDEAL_OOO = "ideal_commit_ooo"
UNIFIED_SUFFIX = "_unified_rs"
BRANCH_FORWARDING_SUFFIX = "_unified_rs_branch_forwarding"
SEPARATE_ARCHITECTURES = (*DEFAULT_ARCHITECTURES, IDEAL, IDEAL_OOO)
UNIFIED_ARCHITECTURES = tuple(name + UNIFIED_SUFFIX for name in SEPARATE_ARCHITECTURES)
BRANCH_FORWARDING_ARCHITECTURES = tuple(name + BRANCH_FORWARDING_SUFFIX for name in SEPARATE_ARCHITECTURES)
WRAPPER_ARCHITECTURES = (*UNIFIED_ARCHITECTURES, *BRANCH_FORWARDING_ARCHITECTURES)
SMT_ARCHITECTURES = Names((*SEPARATE_ARCHITECTURES, *WRAPPER_ARCHITECTURES, BLOCK_PRF))
ARCHITECTURES = Names((*SMT_ARCHITECTURES, RTL_BLOCK))
WRAPPER_ARCHITECTURES = Names(WRAPPER_ARCHITECTURES)
BRANCH_FORWARDING_ARCHITECTURES = Names(BRANCH_FORWARDING_ARCHITECTURES)
UNIFIED_ARCHITECTURES = Names(UNIFIED_ARCHITECTURES)


def commit_architecture(name: str) -> str:
    return backend_name(name).removesuffix(BRANCH_FORWARDING_SUFFIX).removesuffix(UNIFIED_SUFFIX)


def backend_name(name: str) -> str:
    return name.partition(VARIANT_SEPARATOR)[0]


def frontend_variant(name: str) -> str | None:
    return name.partition(VARIANT_SEPARATOR)[2] or None


IDEAL_ARCHITECTURES = Names(name for name in ARCHITECTURES
                            if commit_architecture(name) in (IDEAL, IDEAL_OOO))
BLOCK_ARCHITECTURES = Names(name for name in ARCHITECTURES
                            if commit_architecture(name) in (DEFAULT_ARCHITECTURES[2], IDEAL_OOO, BLOCK_PRF, RTL_BLOCK))
SMT_MODES = ("disabled", "enabled", "both")
KINDS = ("alu", "mul", "div", "branch", "jump", "load", "store", "fp")
INTEGER_UNITS = ("alu", "mul", "div")
UNIFIED_RS = "unified_int"
UNIT_FOR = {**{kind: kind for kind in KINDS[:3]}, "branch": "branch", "jump": "branch",
            "load": "lsu", "store": "lsu", "fp": "fp"}


@dataclass(frozen=True)
class CDBPort:
    channel: int
    rank: int
    output: int


def rtl_options(config: dict) -> dict:
    """Resolve the per-backend limits and len5_config_pkg.default_cdb_row."""
    options = config["simulation"].copy()
    units = config["execution"]["units"]
    if config["smt"]["mode"] != "disabled" or options["mode"] != "event_driven" or config["execution"]["shared_rs"]:
        raise ValueError("basic_block_rtl requires single-thread event_driven execution with separate stations")
    width = options["cdb_width"] or options["dispatch_width"]
    integer(width, "basic_block_rtl CDB width", 1, 8)
    integer(options["dispatch_width"], "basic_block_rtl dispatch width", 1, 8)
    integer(options["rob_size"], "basic_block_rtl ROB size")
    integer(config["basic_block"]["max_active_blocks"], "basic_block_rtl block depth")
    for name, eu in units.items():
        integer(eu["count"], f"{name} count", 0, 8)
        integer(eu["rs_size"], f"{name} station depth")
    if units["lsu"]["count"] not in (0, 2) or units["branch"]["count"] not in (0, 1):
        raise ValueError("basic_block_rtl supports one branch lane and separate load and store lanes")
    options["commit_width"] = 1
    if options["cdb_policy"] != "static":
        rows = {
            1: ["STORE,LOAD,BR,ALU,MUL,DIV,FPU"],
            2: ["ALU,MUL,DIV,BR", "LOAD,ALU[1],STORE,FPU"],
            3: ["ALU,MUL,DIV", "LOAD,ALU[1]", "BR,ALU[2],STORE,FPU"],
        }.get(width, ["ALU,MUL,DIV", "LOAD,ALU[1]", "BR,ALU[2],STORE", "FPU,ALU[3]"]
              + [f"ALU[{i}]" for i in range(4, width)])
        enabled = {port for key, port in (("lsu", "LOAD"), ("lsu", "STORE"), ("branch", "BR"),
                                         ("mul", "MUL"), ("div", "DIV"), ("fp", "FPU")) if units[key]["count"]}
        enabled.update(f"ALU[{i}]" if i else "ALU" for i in range(units["alu"]["count"]))
        options.update(cdb_policy="static", cdb_width=width,
                       cdb_rows=[",".join(p for p in row.split(",") if p in enabled) or "NONE" for row in rows])
    return options


def static_cdb_ports(simulation: dict, units: dict) -> dict[str, tuple[CDBPort, ...]]:
    """Resolve each instruction kind's result ports in ascending local output order."""
    rows = simulation.get("cdb_rows")
    if simulation["cdb_policy"] != "static":
        if rows is not None:
            raise ValueError("simulation.cdb_rows requires simulation.cdb_policy=static")
        return {}
    if simulation["mode"] != "event_driven" or any(unit["count"] == UNLIMITED for unit in units.values()):
        raise ValueError("static CDBs require event_driven mode and finite execution unit counts")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 8:
        raise ValueError("simulation.cdb_rows must list 1 to 8 priority rows")
    if simulation["cdb_width"] not in (None, len(rows)) or len(rows) > limit(simulation["dispatch_width"]):
        raise ValueError("static CDB row count must match cdb_width and fit dispatch_width")

    station = {"alu": "ALU", "mul": "MUL", "div": "DIV", "fp": "FPU",
               "branch": "BR", "jump": "BR", "load": "LOAD", "store": "STORE"}
    counts = {name: units[UNIT_FOR[kind]]["count"] for kind, name in station.items()}
    ports = {name: {} for name in counts}
    for channel, row in enumerate(rows):
        if not isinstance(row, str) or len(row.split(",")) > 8:
            raise ValueError(f"CDB[{channel}] requires a comma-separated list of up to 8 ports")
        padding = False
        for rank, pair in enumerate(row.split(",")):
            if pair == "NONE":
                padding = True
                continue
            location = f"CDB[{channel}] rank {rank}"
            match = re.fullmatch(r"([A-Z]+)(?:\[([0-7])\])?", pair)
            if padding or not match or match[1] not in counts:
                raise ValueError(f"invalid port or padding at {location}: {pair}")
            name, output = match[1], int(match[2] or 0)
            if not counts[name] or (name in ("LOAD", "STORE", "BR") and output):
                raise ValueError(f"disabled or invalid port at {location}: {pair}")
            if previous := ports[name].get(output):
                raise ValueError(f"duplicate {name}[{output}] at CDB[{previous.channel}] rank {previous.rank} "
                                 f"and {location}")
            ports[name][output] = CDBPort(channel, rank, output)
    for name, count in counts.items():
        if count and not ports[name]:
            raise ValueError(f"missing CDB path for {name}")
    for kind, policy in simulation["result_policy"].items():
        name = station[kind]
        if policy == "eu_static" and len(ports[name]) > counts[name]:
            raise ValueError(f"more CDB output ports than execution units for {name}")
    return {kind: tuple(ports[name][i] for i in sorted(ports[name])) for kind, name in station.items()}


def fixed(value: int) -> dict:
    return {"type": "fixed", "value": value}


def unit(count: int, latency: int, interval: int, rs: int, width: int) -> dict:
    return {"count": count, "latency": fixed(latency), "initiation_interval": interval,
            "rs_size": rs, "rs_issue_width": width}


# gshare_len5 / tage_len5: the same tables as gshare / tage, with history generated from predecoded
# bundles and non-blocking GShare/TAGE lookups that correct the early prediction (frontend.py).
EBTB_OWNERS = ("full", "l1", "physical")
PREDICTORS = ("l0_only", "l1_bim", "gshare", "tage", "len5", "ideal", "gshare_len5", "tage_len5")
TAGE_TRAINING_POLICIES = ("tage_buffer", "btq_broadcast", "btq_hybrid")
HISTORY_MODES = {"full": "per_branch", "bundle": "per_bundle"}  # Accepted aliases of history.update
# BOOM-like TAGE geometry: per-table entries, partial tag width and global history length.
TAGE_TABLES = [{"entries": e, "tag_bits": t, "history_length": h}
               for e, t, h in ((256, 7, 2), (256, 7, 4), (512, 8, 8), (512, 8, 16), (256, 9, 32), (256, 9, 64))]

EXIT_SWITCHES = ("merge", "chooser", "train_alternate", "extend_prefix", "precise_guard",
                 "compact_snapshot", "bias_filter")

EXIT_TRAINING = {
    "age": ("normal", "tail", "fast"),
    "base": ("standard", "fifo8", "register"),
    "visibility": ("snapshot", "ideal", "register", "minimal", "all", "reselect", "split", "strict", "context"),
    "exception": ("mistake", "suffix", "free", "protect", "fork", "adaptive"),
    "footprint": ("full", "pair"),
    "initial": ("weak", "firm", "firm_nt", "firm_t"),
    "expand": ("none", "nt", "taken", "both", "carry", "fresh", "guarded"),
    "penalty": ("unit", "early", "late", "reserve"),
    "utility": ("relative", "decay", "reset", "whole", "retain"),
    "allocate": ("normal", "short", "hard", "weak", "unique", "taken"),
    "silent": (False, True), "incremental": (False, True),
}

FRONTEND = {
    "enabled": False,
    "predictor": "tage",
    # Named configuration overlays selectable as ``<architecture>@<name>`` in architectures.enabled.
    "variants": {},
    "compact_transport": False,
    "l0_pc_mode": "bundle", "l1_pc_mode": "bundle", "tage_pc_mode": "bundle",
    "fetch_width": 4,               # RTL LEN5_MULTIPLE_ISSUES: instructions per aligned fetch block
    "instruction_bytes": 4,         # Slot size used to align fetch blocks
    "redirect_delay": 2,            # RTL branch_cu MIS -> MIS_LOAD_PC + issue_cu S_FLUSH
    "wrong_path": "frontend",       # bubble | frontend | full
    "unresolved_indirect": "fallthrough",
    "pipeline": {"predecode_latency": 1, "output_latency": 1, "stage_capacity": 2},
    "memory_fifo": {"depth": 8, "drain_on_flush": True},
    "icache": {"perfect": False, "l1": {"miss_probability": .02, "latency": 1},
               "l2": {"miss_probability": .2, "latency": 8}, "llc": {"miss_probability": .3, "latency": 20},
               "dram_latency": {"type": "uniform", "min": 40, "max": 80}, "queue_delay": fixed(0),
               "max_outstanding": UNLIMITED, "request_width": 1, "response_width": 1},
    "issue_queue": {"capacity": 16, "enqueue_width": UNLIMITED},
    "history": {"update": "per_branch", "stale_policy": "relookup"},
    "l0_btb": {"layout": "per_slot", "enabled": True, "entries": 16, "ways": 16, "tag_bits": 12, "offset_bits": 13,
               "counter_bits": 2, "training": "counter", "replacement": "lru", "latency": 0, "organization": "per_bundle"},
    "l1_btb": {"layout": "per_slot", "split_target": False, "sets": 128, "ways": 2, "tag_bits": 13, "offset_bits": 13, "extended_entries": 128,
               "extended_offset_bits": "full", "extended_owner": "full", "rtl_compatible": False,
               "training": "counter", "replacement": "lru", "latency": 2, "organization": "per_bundle",
               "read_ports": 1, "write_ports": 1, "single_port": False},
    "bim": {"entries": 2048, "counter_bits": 2, "read_ports": 1, "write_ports": 1, "single_port": False},
    "gshare": {"entries": 4096, "history_length": 16, "counter_bits": 2, "latency": 1, "start": "response",
               "organization": "per_slot", "history_compression": "xor_fold", "history": "speculative",
               "train_index": "saved", "bypass_entries": 4, "read_ports": 1, "write_ports": 1,
               "single_port": False},
    "tage": {"single_table": False, "record_mode": "standard", "positive": None, "sequence": None, "training": None,
             "corrector": None, "experiment": None,
             "exit_tage_ways": 1, "exit_tage_victim": "first",
             "exit_tage_policy": "longest", "exit_tage_retarget_policy": "conservative",
             "exit_tage_nt_mode": "taken_only", "exit_tage_hysteresis": 1,
             **{"exit_tage_" + name: False for name in EXIT_SWITCHES},
             "direction_policy": "weak_alt", "exit_policy": "first",
             "tag_group_size": 1, "weak_tagged_alt": True, "defer_aging": False,
             "rtl_compatible": False, "tables": TAGE_TABLES, "counter_bits": 3, "useful_bits": 2, "useful_reset_period": 4096,
             "use_alt_on_weak": True, "latency": 1, "start": "response", "bypass_entries": 4,
             "training_policy": None, "training_buffer_depth": None,
             "read_ports": 1, "write_ports": 1, "single_port": False},
    "ras": {"enabled": True, "depth": 16, "access_stage": "predecode", "organization": "circular",
            "address_format": "full_address", "speculative": True, "perfect": False,
            "recovery": {"mode": "pointer_and_saved_top", "invalidate_corrupted_entries": True,
                         "full_stack_checkpoint": False},
            "target_priority": ["ras", "l1_btb", "l0_btb"]},
    "btq": {"capacity": 32, "training_width": 1, "allocation_width": None, "coalesce": True},
    "smt_predictors": "shared",
    "hardware": {"decode_spill": True, "commit_spill": False, "history_bits": 0, "history_capacity": 0},
}

# Default dispatch, CDB, commit and per-station issue width: the fetch width (RTL has no total issue limit).
WIDTH = FRONTEND["fetch_width"]
DEFAULTS = {
    "predictor_area": AREA_DEFAULTS,
    "architectures": {"enabled": list(DEFAULT_ARCHITECTURES)},
    "simulation": {"mode": "event_driven", "seed": 42, "dispatch_width": WIDTH,
                   "cdb_width": None, "cdb_rows": None, "commit_width": None, "rob_size": 32,
                   "result_policy": dict.fromkeys((*INTEGER_UNITS, "fp"), "auto"),
                   "max_cycles": 1_000_000, "cdb_policy": "oldest_completed", "record_events": False,
                   "warmup_instructions": 0,
                   "parallel": {"workers": "auto"}},
    "smt": {"mode": "disabled", "threads": 2, "initial_priority": 0,
            "dispatch_policy": "majority_feedback", "tie_policy": "retain_priority",
            "workloads": {"thread_0": None, "thread_1": None}, "benchmark_pairs": [],
            "measurement": {"policy": "reference_completion", "reference_thread": "auto"}},
    "execution": {"units": {"alu": {**unit(2, 1, 1, 12, WIDTH), "rtl_rr": True}, "mul": unit(1, 3, 1, 6, WIDTH),
                            "div": {**unit(1, 8, 8, 4, WIDTH),
                                    "latency": {"type": "uniform", "min": 6, "max": 14}},
                            "branch": unit(1, 1, 1, 8, WIDTH), "lsu": unit(2, 1, 1, 12, WIDTH),
                            "fp": unit(1, 4, 1, 8, WIDTH)},
                  "shared_rs": None, "unified_issue_width": None},
    "basic_block": {
        "max_active_blocks": 16, "max_stores_per_new_block": 1, "max_instructions": 32,
        "registers": {"unified_physical": 128, "integer_physical": 64, "fp_physical": 64,
                      "reuse_destination_within_block": True},
        "merging": {"width": 1, "rtl_direction": "backward", "require_younger_complete": True, "require_older_complete": False,
                    "reject_store_conflicts": True, "selection_policy": "oldest_eligible"},
        "flushing": {"width": 2, "direction": "youngest_first",
                     "immediate_logical_invalidation": True,
                     "incremental_resource_reclamation": True, "allow_unaffected_merges": True}},
    "branch": {"misprediction_probability": .05,
               "recovery_latency": {"type": "uniform", "min": 5, "max": 12}},
    "memory": {"l1": {"miss_probability": .12, "latency": 2},
               "l2": {"miss_probability": .3, "latency": 7},
               "llc": {"miss_probability": .35, "latency": 16},
               "dram_latency": {"type": "uniform", "min": 40, "max": 80},
               "queue_delay": fixed(0), "store_latency": fixed(4),
               "max_outstanding_loads": 10, "mshr_capacity": 5, "response_width": 2,
               "load_buffer_capacity": 16, "store_buffer_capacity": 12, "store_drain_width": 1},
    "workload": {"type": "random", "instructions": 3000, "trace": None, "trace_hart": 0,
                 "trace_skip": 0, "trace_start_pc": None, "trace_stop_at_self_jump": False, "elf": None,
                 "trace_stop_after_call": None, "region": "main", "exclude_benchmarks": [],
                 "mix": dict(zip(KINDS, [52, 8, 4, 10, 3, 12, 8, 3])),
                 "dependencies": {"probability": .65, "max_count": 3,
                                  "distance": {"type": "uniform", "min": 1, "max": 24},
                                  "chain_probability": .25, "load_density": .25,
                                  "register_locality": .65, "hot_registers": 8},
                 "memory_addresses": 128, "branch_taken_probability": .6},
    "frontend": FRONTEND,
    "storage": {"integer_width": 64, "fp_width": 64, "address_width": 64},
    "analysis": {"seeds": [42, 43, 44], "confidence": .95},
    "plotting": {"preset": "essential"},
}

DISTRIBUTIONS = {"latency", "recovery_latency", "dram_latency", "queue_delay", "store_latency", "distance"}


@dataclass(frozen=True)
class Distribution:
    low: int
    high: int
    values: tuple[int, ...] = ()
    weights: tuple[float, ...] = ()

    def sample(self, rng: Random) -> int:
        if self.values:
            return rng.choices(self.values, self.weights)[0]
        return self.low if self.low == self.high else rng.randint(self.low, self.high)


def integer(value: object, path: str, minimum: int = 1, maximum: int | None = None,
            *, unlimited: bool = False) -> None:
    if unlimited and value == UNLIMITED:
        return
    if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
        limit = f"..{maximum}" if maximum is not None else " or greater"
        raise ValueError(f"{path} must be an integer in {minimum}{limit}")


def number(value: object, path: str, maximum: float = float("inf")) -> None:
    if type(value) not in (int, float) or not 0 <= value <= min(maximum, float_info.max):
        raise ValueError(f"{path} must be a finite number between 0 and {maximum}")


def choice(value: object, options: tuple, path: str) -> None:
    if value not in options:
        raise ValueError(f"{path} must be one of {options}")


def distribution(spec: dict, path: str = "distribution", minimum: int = 1) -> Distribution:
    if not isinstance(spec, dict):
        raise ValueError(f"{path} must be a distribution mapping")
    kind = spec.get("type")
    choice(kind, ("fixed", "uniform", "weighted"), f"{path}.type")
    fields = {"fixed": {"value"}, "uniform": {"min", "max"}, "weighted": {"values", "weights"}}[kind]
    if set(spec) != fields | {"type"}:
        raise ValueError(f"{path} ({kind}) requires exactly these fields: {', '.join(sorted(fields))}")
    if kind == "fixed":
        integer(spec["value"], path, minimum)
        return Distribution(spec["value"], spec["value"])
    if kind == "uniform":
        integer(spec["min"], f"{path}.min", minimum)
        integer(spec["max"], f"{path}.max", spec["min"])
        return Distribution(spec["min"], spec["max"])
    values, weights = spec["values"], spec["weights"]
    if not isinstance(values, list) or not isinstance(weights, list) or not values or len(values) != len(weights):
        raise ValueError(f"{path}.values and weights must be nonempty lists of equal length")
    for value, weight in zip(values, weights):
        integer(value, f"{path}.values", minimum)
        number(weight, f"{path}.weights")
    if not isfinite(sum(weights)) or not sum(weights):
        raise ValueError(f"{path}.weights must have a finite positive sum")
    return Distribution(min(values), max(values), tuple(values), tuple(weights))


def overlay(base: dict, changes: dict, path: str = "") -> dict:
    if not isinstance(changes, dict):
        raise ValueError(f"{path or 'configuration'} must be a mapping")
    result = deepcopy(base)
    for key, value in changes.items():
        name = f"{path}.{key}" if path else str(key)
        if key not in base:
            raise ValueError(f"unknown parameter {name}")
        if isinstance(base[key], dict) and key != "variants" and not (
            key in DISTRIBUTIONS and "type" in base[key]
        ):
            value = overlay(base[key], value, name)
        result[key] = deepcopy(value)
    return result


def configure(changes: dict | None = None) -> dict:
    if changes and ("frontends" in changes or "branch_prediction" in changes):
        from .profiles import resolve
        return resolve(changes)
    c = overlay(DEFAULTS, {} if changes is None else changes)
    enabled = c["architectures"]["enabled"]
    if (not isinstance(enabled, list) or not enabled or any(not isinstance(name, str) for name in enabled) or
            any(backend_name(name) not in ARCHITECTURES for name in enabled) or len(set(enabled)) != len(enabled)):
        raise ValueError(f"architectures.enabled must contain unique names from {tuple(ARCHITECTURES)}, "
                         f"optionally suffixed with @<frontend variant>")
    validate_frontend(c["frontend"], "frontend")
    enabled = list(dict.fromkeys(canonical_architecture(name, c["frontend"]) for name in enabled))
    c["architectures"]["enabled"] = enabled
    area = c["predictor_area"]
    for key in ("sram_min_depth", "rf_min_depth", "width_quantum"):
        integer(area[key], f"predictor_area.{key}")
    for name, costs in area["scenarios"].items():
        for key, value in costs.items():
            if type(value) not in (int, float) or not 0 <= value < float("inf"):
                raise ValueError(f"predictor_area.scenarios.{name}.{key} must be finite and nonnegative")
    for name in enabled:
        if frontend_variant(name) is not None:
            # Each variant must produce a valid complete configuration.
            configure(variant_config(c, name, validate=False))

    s = c["simulation"]
    choice(s["mode"], ("event_driven", "statistical"), "simulation.mode")
    choice(s["cdb_policy"], ("oldest_completed", "len5_priority", "static"), "simulation.cdb_policy")
    for kind, policy in s["result_policy"].items():
        choice(policy, ("auto", "eu_static", "rs_static", "rs_shared"), "simulation.result_policy." + kind)
        if policy != "auto" and s["cdb_policy"] != "static":
            raise ValueError("simulation.result_policy requires simulation.cdb_policy=static")
    for key in ("dispatch_width", "rob_size", "max_cycles"):
        integer(s[key], "simulation." + key, unlimited=key != "max_cycles")
    for key in ("cdb_width", "commit_width"):
        if s[key] is not None:
            integer(s[key], "simulation." + key, unlimited=True)
    integer(s["seed"], "simulation.seed", 0)
    integer(s["warmup_instructions"], "simulation.warmup_instructions", 0)
    boolean(s["record_events"], "simulation.record_events")
    if s["parallel"]["workers"] != "auto":
        integer(s["parallel"]["workers"], "simulation.parallel.workers")
    smt = c["smt"]
    choice(smt["mode"], SMT_MODES, "smt.mode")
    if (c["frontend"]["tage"]["training"] or {}).get("visibility") in ("strict", "context"):
        if smt["mode"] != "disabled" or any(backend_name(n) != "basic_block_ooo_commit" for n in enabled):
            raise ValueError("reconstructed live history needs single-thread basic_block_ooo_commit publication")
    integer(smt["threads"], "smt.threads", 2, 2)
    integer(smt["initial_priority"], "smt.initial_priority", 0, 1)
    choice(smt["dispatch_policy"], ("majority_feedback",), "smt.dispatch_policy")
    choice(smt["tie_policy"], ("retain_priority",), "smt.tie_policy")
    measurement = smt["measurement"]
    choice(measurement["policy"], ("reference_completion",), "smt.measurement.policy")
    reference = measurement["reference_thread"]
    if reference != "auto":
        integer(reference, "smt.measurement.reference_thread", 0, 1)
    for thread, workload in smt["workloads"].items():
        path = "smt.workloads." + thread
        if isinstance(workload, dict):
            settings = workload.copy()
            if "name" in settings:
                workload_name(settings.pop("name"), path + ".name")
            configure({"execution": c["execution"], "workload": overlay(c["workload"], settings, path)})
        elif workload is not None:
            workload_name(workload, path)
    pairs = smt["benchmark_pairs"]
    if not isinstance(pairs, list) or any(not isinstance(pair, list) or len(pair) != 2 for pair in pairs):
        raise ValueError("smt.benchmark_pairs must be a list of two-name lists")
    for pair in pairs:
        for name in pair:
            workload_name(name, "smt.benchmark_pairs")

    execution = c["execution"]
    if execution["unified_issue_width"] is not None:
        integer(execution["unified_issue_width"], "execution.unified_issue_width", unlimited=True)
    if execution["shared_rs"] is not None:
        shared = execution["shared_rs"]
        if not isinstance(shared, dict) or set(shared) != {"size", "issue_width"}:
            raise ValueError("execution.shared_rs must provide size and issue_width")
        for key, value in shared.items():
            integer(value, "execution.shared_rs." + key, unlimited=True)
    for name, eu in execution["units"].items():
        path = f"execution.units.{name}"
        integer(eu["count"], path + ".count", 0, unlimited=True)
        integer(eu["initiation_interval"], path + ".initiation_interval")
        for key in ("rs_size", "rs_issue_width"):
            integer(eu[key], path + "." + key, unlimited=True)
        distribution(eu["latency"], path + ".latency", minimum=0)
    if static_cdb_ports(s, execution["units"]):
        s["cdb_width"] = len(s["cdb_rows"])
    boolean(execution["units"]["alu"]["rtl_rr"], "execution.units.alu.rtl_rr")
    if RTL_BLOCK in enabled:
        static_cdb_ports(rtl_options(c), execution["units"])

    b = c["basic_block"]
    for key in ("max_active_blocks", "max_stores_per_new_block"):
        integer(b[key], "basic_block." + key, unlimited=key == "max_active_blocks")
    if b["max_instructions"] is not None:
        integer(b["max_instructions"], "basic_block.max_instructions")
    registers = b["registers"]
    integer(registers["unified_physical"], "basic_block.registers.unified_physical", 64)
    integer(registers["integer_physical"], "basic_block.registers.integer_physical", 32, unlimited=True)
    integer(registers["fp_physical"], "basic_block.registers.fp_physical", 33, unlimited=True)
    required(registers["reuse_destination_within_block"], "basic_block.registers.reuse_destination_within_block")
    merge, flush = b["merging"], b["flushing"]
    choice(merge["rtl_direction"], ("none", "backward", "forward"), "basic_block.merging.rtl_direction")
    for name, policy in (("merging", merge), ("flushing", flush)):
        integer(policy["width"], f"basic_block.{name}.width", unlimited=True)
    for key in ("require_younger_complete", "reject_store_conflicts"):
        required(merge[key], "basic_block.merging." + key)
    boolean(merge["require_older_complete"], "basic_block.merging.require_older_complete")
    choice(merge["selection_policy"], ("oldest_eligible",), "basic_block.merging.selection_policy")
    choice(flush["direction"], ("youngest_first",), "basic_block.flushing.direction")
    for key in ("immediate_logical_invalidation", "incremental_resource_reclamation"):
        required(flush[key], "basic_block.flushing." + key)
    boolean(flush["allow_unaffected_merges"], "basic_block.flushing.allow_unaffected_merges")

    branch, memory = c["branch"], c["memory"]
    number(branch["misprediction_probability"], "branch.misprediction_probability", 1)
    distribution(branch["recovery_latency"], "branch.recovery_latency", 0)
    for level in ("l1", "l2", "llc"):
        number(memory[level]["miss_probability"], f"memory.{level}.miss_probability", 1)
        integer(memory[level]["latency"], f"memory.{level}.latency")
    for key in ("dram_latency", "queue_delay", "store_latency"):
        distribution(memory[key], "memory." + key, int(key != "queue_delay"))
    for key in ("max_outstanding_loads", "mshr_capacity", "response_width", "load_buffer_capacity",
                "store_buffer_capacity", "store_drain_width"):
        integer(memory[key], "memory." + key, unlimited=True)

    w = c["workload"]
    choice(w["type"], ("random", "spike"), "workload.type")
    if w["instructions"] is not None:
        integer(w["instructions"], "workload.instructions")
    elif w["type"] == "random":
        raise ValueError("workload.instructions is required for random generation")
    if (w["type"] == "spike" or w["trace"] is not None) and (
        not isinstance(w["trace"], str) or not w["trace"].strip()
    ):
        raise ValueError("workload.trace must be a Spike log path")
    for key in ("trace_hart", "trace_skip"):
        integer(w[key], "workload." + key, 0)
    if w["trace_start_pc"] is not None:
        integer(w["trace_start_pc"], "workload.trace_start_pc", 0)
    boolean(w["trace_stop_at_self_jump"], "workload.trace_stop_at_self_jump")
    choice(w["region"], ("main", "benchmark"), "workload.region")
    if not isinstance(w["exclude_benchmarks"], list):
        raise ValueError("workload.exclude_benchmarks must be a list of benchmark names")
    for name in w["exclude_benchmarks"]:
        workload_name(name, "workload.exclude_benchmarks")
    if w["trace_stop_after_call"] is not None:
        integer(w["trace_stop_after_call"], "workload.trace_stop_after_call", 0)
    if w["elf"] is not None and (not isinstance(w["elf"], str) or not w["elf"].strip()):
        raise ValueError("workload.elf must be an ELF path or null")
    integer(w["memory_addresses"], "workload.memory_addresses")
    number(w["branch_taken_probability"], "workload.branch_taken_probability", 1)
    for kind, weight in w["mix"].items():
        number(weight, "workload.mix." + kind)
        if w["type"] == "random" and weight and not execution["units"][UNIT_FOR[kind]]["count"]:
            raise ValueError(f"workload.mix.{kind} requires execution.units.{UNIT_FOR[kind]}.count > 0")
    if not isfinite(sum(w["mix"].values())) or not sum(w["mix"].values()):
        raise ValueError("workload.mix must have a finite positive sum")
    dep = w["dependencies"]
    for key in ("probability", "chain_probability", "load_density", "register_locality"):
        number(dep[key], "workload.dependencies." + key, 1)
    integer(dep["max_count"], "workload.dependencies.max_count", 0, 3)
    integer(dep["hot_registers"], "workload.dependencies.hot_registers", 1, 31)
    distribution(dep["distance"], "workload.dependencies.distance")
    for key, value in c["storage"].items():
        integer(value, "storage." + key)
    choice(c["plotting"]["preset"], ("essential", "detailed", "none"), "plotting.preset")
    a = c["analysis"]
    if not isinstance(a["seeds"], list) or not a["seeds"]:
        raise ValueError("analysis.seeds must be a nonempty list of unique seeds")
    for seed in a["seeds"]:
        integer(seed, "analysis.seeds", 0)
    if len(set(a["seeds"])) != len(a["seeds"]):
        raise ValueError("analysis.seeds must be unique")
    number(a["confidence"], "analysis.confidence", 1)
    if not 0 < a["confidence"] < 1:
        raise ValueError("analysis.confidence must be strictly between 0 and 1")
    return c


PREDICTOR_PRESETS = {name: {"predictor": name} for name in PREDICTORS}
# RTL defaults (len5_config_pkg): BPU_BTB_BITS=4 direct-mapped full-tag BTB, BPU_HLEN=4 gshare with history
# updated at resolution and the training index recomputed from it (R08 Policy A), RAS_DEPTH=4.
PREDICTOR_PRESETS["len5"] = {
    "predictor": "len5",
    "l0_btb": {"entries": 16, "ways": 1, "tag_bits": 58, "offset_bits": 64, "latency": 0,
               "organization": "per_slot", "replacement": "lru"},
    "gshare": {"entries": 16, "history_length": 4, "history": "committed", "train_index": "recompute",
               "history_compression": "truncate", "latency": 0, "start": "pc", "bypass_entries": 0,
               "organization": "per_slot"},
    "ras": {"depth": 4},
}
IDEAL_FRONTEND = {"predictor": "ideal", "icache": {"perfect": True, "max_outstanding": UNLIMITED,
                                                  "request_width": UNLIMITED, "response_width": UNLIMITED},
                  "memory_fifo": {"depth": UNLIMITED}, "issue_queue": {"capacity": UNLIMITED},
                  "ras": {"perfect": True, "depth": UNLIMITED},
                  "btq": {"capacity": UNLIMITED, "training_width": UNLIMITED}}
IDEAL_BACKEND = {
    "simulation": {"rob_size": UNLIMITED, "cdb_width": UNLIMITED, "commit_width": UNLIMITED},
    "execution": {"units": {name: {"count": UNLIMITED, "rs_size": UNLIMITED, "rs_issue_width": UNLIMITED}
                            for name in ("alu", "mul", "div", "branch", "lsu", "fp")}},
    "basic_block": {"max_active_blocks": UNLIMITED,
                    "registers": {"integer_physical": UNLIMITED, "fp_physical": UNLIMITED},
                    "merging": {"width": UNLIMITED}, "flushing": {"width": UNLIMITED}},
    "memory": {key: UNLIMITED for key in ("max_outstanding_loads", "mshr_capacity", "response_width",
                                          "load_buffer_capacity", "store_buffer_capacity", "store_drain_width")},
}
# Built-in variants. Unlimited capacity, unlimited bandwidth and perfect prediction remain separate keys.
BUILTIN_VARIANTS = {
    **{name: {"frontend": overrides} for name, overrides in PREDICTOR_PRESETS.items()},
    "ideal_frontend": {"frontend": IDEAL_FRONTEND},
    "ideal_backend": {"frontend": {"predictor": "tage"}, **IDEAL_BACKEND},
    "ideal_both": {"frontend": IDEAL_FRONTEND, **IDEAL_BACKEND},
    "unlimited_tage": {"frontend": {"predictor": "tage", "tage": {"tables": [
        dict(table, entries=UNLIMITED) for table in TAGE_TABLES]}, "bim": {"entries": UNLIMITED},
        "l1_btb": {"sets": UNLIMITED}, "l0_btb": {"entries": UNLIMITED}}},
    "unlimited_ras": {"frontend": {"ras": {"depth": UNLIMITED}}},
    "perfect_ras": {"frontend": {"ras": {"perfect": True}}},
    "no_ras": {"frontend": {"ras": {"enabled": False}}},
    "ideal_icache": {"frontend": {"icache": {"perfect": True}}},
    "unlimited_btq": {"frontend": {"btq": {"capacity": UNLIMITED, "training_width": UNLIMITED}}},
    # One bit per fetch bundle; the plain predictor names use one bit per conditional branch.
    **{name + "_bundle": {"frontend": {"predictor": name, "history": {"update": "per_bundle"}}}
       for name in ("gshare", "tage", "gshare_len5", "tage_len5")},
}


# Persistent-table experiments share the same fetch path. Geometry comes from
# the parent configuration so a row-budget sweep does not change issue width.
FRONTENDS = {
    "fe_rtl": ("per_slot", "rtl", None),
    "fe_l0_l1": ("per_slot", "per_slot", None),
    "fe_per_slot": ("per_slot", "per_slot", None),
    "fe_single_l0": ("single", "per_slot", None),
    "fe_single_l1": ("per_slot", "single", None),
    "fe_single_both": ("single", "single", None),
    "fe_shared_offset": ("per_slot", "shared", None),
    **{f"fe_tage_g{n}": ("per_slot", "per_slot", n) for n in (1, 2, 4, 8)},
    "fe_tage_mixed": ("per_slot", "per_slot", [4, 4, 4, 4, 2, 2]),
    "fe_combined": ("single", "shared", 4),
}


# Matched-budget experiments scale only tagged rows, in pairs of adjacent banks.
BUDGET_ROWS = {"fe_tage_g2_budget": (128, 512, 128), "fe_tage_g4_budget": (256, 256, 512),
               "fe_tage_g8_budget": (256, 512, 512)}
for name in BUDGET_ROWS:
    FRONTENDS[name] = FRONTENDS[name.removesuffix("_budget")]


PC_LEVELS = ("l0", "l1", "tage")
PC_PRESETS = {
    "l0_l1_fetch_start": ("l0", "l1"), "tage_fetch_start": ("tage",),
    "all_fetch_start": PC_LEVELS, "l0_fetch_start": ("l0",), "l1_fetch_start": ("l1",),
    "l0_tage_fetch_start": ("l0", "tage"), "l1_tage_fetch_start": ("l1", "tage"),
}
DIRECTIONS = ("raw", "weak_alt", "weak_u0")
EXITS = ("first", "longest", "confidence")
SINGLE_TABLE = {f"fe_tage_single_table_{direction}_{exit_policy}": (direction, exit_policy)
                for direction in DIRECTIONS for exit_policy in EXITS}
TWO_RECORD = {name.replace("single_table", "two_record"): policies for name, policies in SINGLE_TABLE.items()}
RECORD_DEPTHS = [128, 128, 256, 256, 128, 128]
RECORD_MODELS = {*SINGLE_TABLE, *TWO_RECORD, "fe_tage_exit"}
FRONTENDS.update({name: ("per_slot", "per_slot", 1) for name in sorted(RECORD_MODELS)})
LAYOUTS = {name[3:]: pair[:2] for name, pair in FRONTENDS.items()
           if name in ("fe_single_l0", "fe_single_l1", "fe_single_both", "fe_shared_offset", "fe_combined")}


def split_variant(name, variants):
    options = []
    while name not in variants and "__" in name:
        name, _, option = name.rpartition("__")
        options.append(option)
    return name, options


def canonical_architecture(name: str, f: dict) -> str:
    """Resolve aliases before scheduling so identical runs share one key."""
    variant = frontend_variant(name)
    if not variant or (variant.startswith("bp.") and variant in f["variants"]):
        return name
    # Keep existing user-defined names (including double underscores) intact.
    base, options = split_variant(variant, f["variants"])
    if base == "fe_tage_single_table":
        base = "fe_tage_single_table_weak_alt_first"
    if base == "fe_tage_single_table_configured":
        base = f"fe_tage_single_table_{f['tage']['direction_policy']}_{f['tage']['exit_policy']}"
    if base.startswith("fe_") and base[3:] in PC_PRESETS:
        options.append(base[3:])
        base = "fe_tage_g1"
    if base == "fe_tage_two_record":
        base += f"_{f['tage']['direction_policy']}_{f['tage']['exit_policy']}"
    if base in RECORD_MODELS and not any(opt in LAYOUTS for opt in options):
        layout = (f["l0_btb"]["layout"], f["l1_btb"]["layout"])
        options.extend(key for key, pair in LAYOUTS.items() if pair == layout)
    if not any(opt in PC_PRESETS for opt in options):
        override = f["variants"].get(base, {})
        settings = override.get("frontend", {}) if isinstance(override, dict) else {}
        levels = tuple(k for k in PC_LEVELS if settings.get(k + "_pc_mode", f[k + "_pc_mode"]) == "fetch_start")
        options.extend(key for key, pair in PC_PRESETS.items() if pair == levels)
    return backend_name(name) + "@" + "__".join([base, *sorted(options, key=lambda x: x in PC_PRESETS)])


def frontend_design(f: dict, name: str) -> dict:
    l0, l1, groups = FRONTENDS[name]
    if name == "fe_l0_l1":
        predictor = "l1_bim"  # With RTL-compatible L1, only the BTB counters supply direction.
    elif groups is not None or (name != "fe_rtl" and f["predictor"] == "tage_len5"):
        predictor = "tage_len5"
    else:
        predictor = "gshare_len5"
    tage = predictor == "tage_len5"
    tables = f["tage"]["tables"]
    direction, exit_policy = SINGLE_TABLE.get(name, TWO_RECORD.get(name, ("weak_alt", "first")))
    mode = "two" if name in TWO_RECORD else "exit" if name == "fe_tage_exit" else "standard"
    if mode != "standard" and tables == TAGE_TABLES:
        tables = [dict(bank, entries=depth) for bank, depth in zip(tables, RECORD_DEPTHS)]
    if name in BUDGET_ROWS:
        if len(tables) != 6:
            raise ValueError("budget presets require six tagged banks")
        tables = [dict(bank, entries=BUDGET_ROWS[name][i // 2]) for i, bank in enumerate(tables)]
    return {"frontend": {
        "predictor": predictor, "compact_transport": True,
        "l0_btb": {"layout": l0, "replacement": "fifo", "organization": "per_bundle"},
        "l1_btb": {"layout": l1, "latency": 1, "replacement": "fifo", "rtl_compatible": True,
                   "organization": "per_bundle", "extended_owner": "physical"},
        "gshare": {"organization": "per_bundle", "bypass_entries": 2},
        "tage": {"tables": tables, "single_table": name in RECORD_MODELS, "record_mode": mode,
                 "direction_policy": direction, "exit_policy": exit_policy,
                 "rtl_compatible": tage, "training_policy": "tage_buffer" if tage else None,
                 "training_buffer_depth": 2 if tage else None, "tag_group_size": groups or 1,
                 "weak_tagged_alt": False, "defer_aging": True},
        "btq": {"coalesce": False},
    }}


def variant_config(config: dict, architecture: str, *, validate: bool = True) -> dict:
    """Configuration for one ``architecture[@variant]`` run; a variant always enables the frontend."""
    variant = frontend_variant(canonical_architecture(architecture, config["frontend"]))
    if variant is None:
        return config
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", variant):
        raise ValueError(f"invalid frontend variant name {variant!r}")
    variants = config["frontend"]["variants"]
    variant, options = split_variant(variant, variants)
    if variant in FRONTENDS:
        config = overlay(config, frontend_design(config["frontend"], variant))
    elif variant not in variants and variant not in BUILTIN_VARIANTS:
        raise ValueError(f"unknown frontend variant {variant!r}; define it in frontend.variants "
                         f"or use one of {(*BUILTIN_VARIANTS, *FRONTENDS)}")
    changes = deepcopy(variants.get(variant, BUILTIN_VARIANTS.get(variant, {})))
    if not isinstance(changes, dict):
        raise ValueError(f"frontend.variants.{variant} must be a configuration mapping")
    if set(changes) - {"frontend", "simulation", "execution", "basic_block", "memory", "branch"}:
        raise ValueError(f"frontend.variants.{variant} may override only hardware sections")
    changes.setdefault("frontend", {})["enabled"] = True
    result = overlay(config, changes, f"frontend.variants.{variant}")
    if sum(opt in PC_PRESETS for opt in options) > 1 or sum(opt in LAYOUTS for opt in options) > 1:
        raise ValueError("specify at most one storage layout and one PC preset")
    for opt in options:
        if opt in PC_PRESETS:
            for level in PC_LEVELS:
                result["frontend"][level + "_pc_mode"] = "fetch_start" if level in PC_PRESETS[opt] else "bundle"
        elif opt in LAYOUTS and (variant in RECORD_MODELS or variant == "fe_tage_g1"
                                 or (variant == "fe_l0_l1" and opt == "single_both")):
            result["frontend"]["l0_btb"]["layout"], result["frontend"]["l1_btb"]["layout"] = LAYOUTS[opt]
        else:
            raise ValueError(f"unsupported frontend option {opt!r}")
    result["architectures"]["enabled"] = [backend_name(architecture)]
    if backend_name(architecture) in (BLOCK_PRF, RTL_BLOCK):
        result["basic_block"]["merging"]["width"] = 1
        result["basic_block"]["flushing"]["width"] = 1
    return configure(result) if validate else result


def unlimited_or(value: object, path: str, minimum: int = 1) -> None:
    integer(value, path, minimum, unlimited=True)


def ports(spec: dict, path: str) -> None:
    for key in ("read_ports", "write_ports"):
        unlimited_or(spec[key], f"{path}.{key}")
    boolean(spec["single_port"], path + ".single_port")


def validate_frontend(f: dict, path: str) -> None:
    boolean(f["enabled"], path + ".enabled")
    choice(f["predictor"], PREDICTORS, path + ".predictor")
    if not isinstance(f["variants"], dict) or any(not isinstance(k, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", k)
                                                  for k in f["variants"]):
        raise ValueError(f"{path}.variants must map names (letters, digits, '_', '.', '-') to configuration overlays")
    integer(f["fetch_width"], path + ".fetch_width", 1, 64)
    choice(f["instruction_bytes"], (2, 4), path + ".instruction_bytes")
    integer(f["redirect_delay"], path + ".redirect_delay", 0)
    choice(f["wrong_path"], ("bubble", "frontend", "full"), path + ".wrong_path")
    choice(f["unresolved_indirect"], ("fallthrough",), path + ".unresolved_indirect")
    pipe = f["pipeline"]
    integer(pipe["predecode_latency"], path + ".pipeline.predecode_latency", 0)
    integer(pipe["output_latency"], path + ".pipeline.output_latency", 0)
    unlimited_or(pipe["stage_capacity"], path + ".pipeline.stage_capacity")
    unlimited_or(f["memory_fifo"]["depth"], path + ".memory_fifo.depth")
    boolean(f["memory_fifo"]["drain_on_flush"], path + ".memory_fifo.drain_on_flush")
    ic = f["icache"]
    boolean(ic["perfect"], path + ".icache.perfect")
    for level in ("l1", "l2", "llc"):
        number(ic[level]["miss_probability"], f"{path}.icache.{level}.miss_probability", 1)
        integer(ic[level]["latency"], f"{path}.icache.{level}.latency", 0)
    distribution(ic["dram_latency"], path + ".icache.dram_latency")
    distribution(ic["queue_delay"], path + ".icache.queue_delay", 0)
    for key in ("max_outstanding", "request_width", "response_width"):
        unlimited_or(ic[key], f"{path}.icache.{key}")
    unlimited_or(f["issue_queue"]["capacity"], path + ".issue_queue.capacity")
    unlimited_or(f["issue_queue"]["enqueue_width"], path + ".issue_queue.enqueue_width")
    f["history"]["update"] = HISTORY_MODES.get(f["history"]["update"], f["history"]["update"])
    choice(f["history"]["update"], ("per_branch", "per_bundle"), path + ".history.update")
    choice(f["history"]["stale_policy"], ("relookup", "use_stale"), path + ".history.stale_policy")
    replacement = ("lru", "plru", "random", "fifo", "hash", "score")
    l0 = f["l0_btb"]
    boolean(l0["enabled"], path + ".l0_btb.enabled")
    unlimited_or(l0["entries"], path + ".l0_btb.entries")
    unlimited_or(l0["ways"], path + ".l0_btb.ways")
    if l0["entries"] != UNLIMITED and (l0["ways"] == UNLIMITED or l0["entries"] % l0["ways"]):
        raise ValueError(f"{path}.l0_btb.entries must be a multiple of l0_btb.ways")
    hardware = f["hardware"]
    for key in ("decode_spill", "commit_spill"):
        boolean(hardware[key], f"{path}.hardware.{key}")
    capacity = hardware["history_capacity"]
    integer(capacity, f"{path}.hardware.history_capacity", 0)
    if capacity & (capacity - 1):
        raise ValueError(f"{path}.hardware.history_capacity must be zero or a power of two")
    history_bits = hardware["history_bits"]
    integer(history_bits, f"{path}.hardware.history_bits", 0)
    l1 = f["l1_btb"]
    unlimited_or(l1["sets"], path + ".l1_btb.sets")
    integer(l1["ways"], path + ".l1_btb.ways")
    unlimited_or(l1["extended_entries"], path + ".l1_btb.extended_entries", 0)
    ext_bits = l1["extended_offset_bits"]
    if ext_bits != "full":
        integer(ext_bits, path + ".l1_btb.extended_offset_bits", 2, 64)
    boolean(l1["rtl_compatible"], path + ".l1_btb.rtl_compatible")
    choice(l1["extended_owner"], EBTB_OWNERS, path + ".l1_btb.extended_owner")
    if l1["extended_owner"] != "full" and not l1["rtl_compatible"]:
        raise ValueError(f"{path}.l1_btb reduced ownership requires RTL-compatible geometry")
    if l1["rtl_compatible"]:
        depth, sets, ways = l1["extended_entries"], l1["sets"], l1["ways"]
        if (sets == UNLIMITED or depth == UNLIMITED or sets & (sets - 1) or ways & (ways - 1)
                or depth & (depth - 1) or depth > sets):
            raise ValueError(f"{path}.l1_btb requires finite power-of-two sets, ways and extended_entries <= sets")
        if (f["instruction_bytes"] != 4 or f["fetch_width"] not in (1, 2, 4, 8)
                or l1["organization"] != "per_bundle" or (l1["replacement"] != "fifo" and
                    not (l1["layout"] == "single" and l1["replacement"] in ("hash", "plru", "score")))
                or l1["latency"] != 1 or l1["single_port"]
                or (l1["read_ports"], l1["write_ports"]) != (1, 1)):
            raise ValueError(f"{path}.l1_btb RTL mode requires 4-byte slots, bundled rows and 1R1W latency 1")
        if l1["tag_bits"] > 62 - (f["fetch_width"] - 1).bit_length() - (sets - 1).bit_length():
            raise ValueError(f"{path}.l1_btb.tag_bits exceeds the source PC")
    if (l1["rtl_compatible"] and f["predictor"] == "gshare_len5"
            and (f["gshare"]["train_index"] != "saved" or f["gshare"]["history"] != "speculative")):
        raise ValueError(f"{path}.gshare RTL mode requires saved indices and speculative history")
    boolean(f["compact_transport"], path + ".compact_transport")
    for level in PC_LEVELS:
        mode = f[level + "_pc_mode"]
        choice(mode, ("bundle", "fetch_start"), path + "." + level + "_pc_mode")
        if mode == "fetch_start":
            if f["fetch_width"] not in (1, 2, 4, 8) or f["instruction_bytes"] != 4:
                raise ValueError("fetch_start requires 32-bit instructions and fetch width 1/2/4/8")
            if level != "tage" and f[level + "_btb"]["organization"] != "per_bundle":
                raise ValueError("fetch_start requires a bundled BTB")
    boolean(l1["split_target"], path + ".l1_btb.split_target")
    choice(l0["layout"], ("per_slot", "single"), path + ".l0_btb.layout")
    choice(l1["layout"], ("per_slot", "rtl", "single", "shared"), path + ".l1_btb.layout")
    if l1["split_target"] and (l1["extended_offset_bits"] != "full" or l1["layout"] == "rtl"):
        raise ValueError("split_target requires full absolute targets and available low bits")
    if f["compact_transport"] or l0["layout"] == "single" or l1["layout"] != "per_slot" or l1["split_target"]:
        if (not l1["rtl_compatible"] or l0["organization"] != "per_bundle"
                or l1["offset_bits"] != 13 or l0["offset_bits"] != 13 or l0["counter_bits"] != 2
                or (f["predictor"] not in ("gshare_len5", "tage_len5")
                    and not (f["predictor"] == "l1_bim" and f["compact_transport"]))
                or f["ras"]["access_stage"] != "predecode"):
            raise ValueError("experimental BTBs require bundled LEN5 fetch, 13-bit offsets and predecode RAS")
    ports(l1, path + ".l1_btb")
    for name, spec in (("l0_btb", l0), ("l1_btb", l1)):
        integer(spec["tag_bits"], f"{path}.{name}.tag_bits", 1, 64)
        integer(spec["offset_bits"], f"{path}.{name}.offset_bits", 2, 64)
        integer(spec["latency"], f"{path}.{name}.latency", 0)
        choice(spec["replacement"], replacement, f"{path}.{name}.replacement")
        choice(spec["training"], ("counter", *EXIT_BTB_SCORES), f"{path}.{name}.training")
        if spec["replacement"] == "score" and spec["training"] == "counter":
            raise ValueError(f"{path}.{name} score replacement requires single-exit score training")
        if (spec["training"] != "counter" or spec["replacement"] == "hash"
                or (name == "l1_btb" and spec["rtl_compatible"] and spec["replacement"] == "plru")):
            if spec["layout"] != "single" or not f["compact_transport"]:
                raise ValueError(f"{path}.{name} exit training and replacement require compact single-exit storage")
            if spec["ways"] == UNLIMITED or spec["ways"] & (spec["ways"] - 1):
                raise ValueError(f"{path}.{name} exit policies require power-of-two ways")
        choice(spec["organization"], ("per_slot", "per_bundle"), f"{path}.{name}.organization")
    integer(l0["counter_bits"], path + ".l0_btb.counter_bits", 1, 8)
    bim = f["bim"]
    unlimited_or(bim["entries"], path + ".bim.entries")
    integer(bim["counter_bits"], path + ".bim.counter_bits", 1, 8)
    ports(bim, path + ".bim")
    g = f["gshare"]
    unlimited_or(g["entries"], path + ".gshare.entries")
    integer(g["history_length"], path + ".gshare.history_length", 0, 1024)
    integer(g["counter_bits"], path + ".gshare.counter_bits", 1, 8)
    integer(g["latency"], path + ".gshare.latency", 0)
    choice(g["start"], ("response", "pc"), path + ".gshare.start")
    choice(g["organization"], ("per_slot", "per_bundle"), path + ".gshare.organization")
    choice(g["history_compression"], ("xor_fold", "truncate"), path + ".gshare.history_compression")
    choice(g["history"], ("speculative", "committed"), path + ".gshare.history")
    choice(g["train_index"], ("saved", "recompute"), path + ".gshare.train_index")
    unlimited_or(g["bypass_entries"], path + ".gshare.bypass_entries", 0)
    ports(g, path + ".gshare")
    t = f["tage"]
    if not isinstance(t["tables"], list) or not t["tables"]:
        raise ValueError(f"{path}.tage.tables must be a nonempty list")
    seq = t["sequence"]
    rules = t["training"]
    if t["corrector"] is not None or t["experiment"] is not None:
        from .statistical import validate
        validate(f)
    if rules is not None:
        if not isinstance(rules, dict) or not isinstance(seq, dict) or not seq.get("partial"):
            raise ValueError("predictor.training requires a partial sequence")
        for key, value in rules.items():
            if key not in EXIT_TRAINING:
                raise ValueError(f"unknown predictor.training.{key}")
            if key in ("silent", "incremental"):
                boolean(value, "training." + key)
            else:
                choice(value, EXIT_TRAINING[key], "training." + key)
        if seq.get("deepen") and "expand" in rules:
            raise ValueError("choose either training.expand or sequence.deepen")
        live = rules.get("visibility", "snapshot") != "snapshot"
        fresh = rules.get("visibility") in ("strict", "context")
        if fresh and (seq["agree"] or f["btq"]["capacity"] == UNLIMITED or f["btq"]["capacity"] > 16):
            raise ValueError("current-state learner requires ordinary BIM and at most 16 BTQ entries")
        if live and (t["exit_tage_train_alternate"] or t["exit_tage_chooser"] or rules.get("incremental")
                     or (not fresh and t["exit_tage_hysteresis"] != 1) or t["training_policy"] != "tage_buffer"
                     or f["tage_pc_mode"] != "fetch_start" or f["history"]["update"] != "per_branch"
                     or f["history"]["stale_policy"] != "relookup"):
            raise ValueError("live Exit training requires a single provider, fetch-start and per-branch history")
        if rules.get("base","standard") != "standard" and (live or t["exit_tage_hysteresis"] != 1):
            raise ValueError("base isolation requires unshared BIM and ordinary tagged SRAM")
        if rules.get("exception") == "protect" and rules.get("allocate", "normal") not in ("normal", "short"):
            raise ValueError("protected exceptions require uninhibited allocation")
        if rules.get("footprint") == "pair" and ((live and not fresh) or t["exit_tage_train_alternate"]):
            raise ValueError("pair metadata supports SRAM provider and victim only")
        if rules.get("exception") in ("suffix", "free", "adaptive") and (seq.get("deepen") or "expand" in rules):
            raise ValueError("compatible exceptions own prefix expansion")
    if seq is not None:
        if not isinstance(seq, dict) or set(seq) != {"partial", "deepen", "credit", "fold", "agree", "transition"}:
            raise ValueError("invalid predictor.sequence options")
        for flag, value in seq.items():
            boolean(value, "predictor.sequence." + flag)
        if (t["record_mode"] != "exit_packed" or t["exit_tage_nt_mode"] != "prefix_nt"
                or not t["exit_tage_compact_snapshot"] or not t["exit_tage_precise_guard"]
                or t["exit_tage_bias_filter"] or t["exit_tage_extend_prefix"] or t["positive"]):
            raise ValueError("sequence requires guarded prefix_nt, without bias_filter, extend_prefix or positive")
        if seq["deepen"] and not seq["partial"]:
            raise ValueError("sequence.deepen requires partial")
    positive = t["positive"]
    if positive is not None:
        if not isinstance(positive, dict) or set(positive) != {"family", "selection", "base", "fold", "confirm"}:
            raise ValueError("invalid predictor.positive options")
        choice(positive["family"], ("exit", "slots"), "positive.family")
        choice(positive["selection"], ("longest", "earliest", "rescue"), "positive.selection")
        for flag in ("base", "fold", "confirm"):
            boolean(positive[flag], "positive." + flag)
        if (t["record_mode"] != "exit_packed" or t["exit_tage_nt_mode"] != "taken_only"
                or t["exit_tage_policy"] != "longest" or t["exit_tage_bias_filter"]
                or t["exit_tage_hysteresis"] != 1 or not t["exit_tage_precise_guard"]
                or not t["exit_tage_compact_snapshot"]):
            raise ValueError("positive requires guarded taken-only records without BIM or bias fallback")
        if positive["confirm"] and t["exit_tage_chooser"]:
            raise ValueError("positive.confirm and chooser are separate admission rules")
        if positive["family"] == "slots" and t["exit_tage_retarget_policy"] != "conservative":
            raise ValueError("positive slots uses independent allocation, not retargeting")
    base = bool(positive and positive["base"])
    if base and t["tables"][0] != {"history_length": 0, "entries": 32, "tag_bits": 7}:
        raise ValueError("positive.base requires a 32-row history-free bank")
    for i, table in enumerate(t["tables"]):
        table_path = f"{path}.tage.tables[{i}]"
        fields = {"entries", "tag_bits", "history_length"}
        if not isinstance(table, dict) or not fields <= table.keys() <= fields | {"counter_bits", "useful_bits"}:
            raise ValueError(f"{table_path} requires entries, tag_bits and history_length")
        for field, low in (("counter_bits", 2), ("useful_bits", 1)):
            if field in table:
                if not t["rtl_compatible"]:
                    raise ValueError(f"{table_path}.{field} requires RTL-compatible TAGE")
                integer(table[field], f"{table_path}.{field}", low, 8)
        unlimited_or(table["entries"], table_path + ".entries")
        integer(table["tag_bits"], table_path + ".tag_bits", 1, 32)
        integer(table["history_length"], table_path + ".history_length", 0 if base and i == 0 else 1, 1024)
    boolean(t["weak_tagged_alt"], path + ".tage.weak_tagged_alt")
    boolean(t["defer_aging"], path + ".tage.defer_aging")
    boolean(t["single_table"], path + ".tage.single_table")
    choice(t["record_mode"], ("standard", "two", "exit", "exit_packed", "slot_packed"), path + ".tage.record_mode")
    ways = t["exit_tage_ways"]
    if isinstance(ways, list) and (t["record_mode"] != "exit_packed" or len(ways) != len(t["tables"])):
        raise ValueError("predictor.ways requires one way count per packed Exit TAGE bank")
    for count in ways if isinstance(ways, list) else [ways]:
        integer(count, path + ".tage.exit_tage_ways", 1, 4)
    choice(t["exit_tage_victim"], ("first", "weak"), path + ".tage.exit_tage_victim")
    if t["exit_tage_victim"] != "first" and t["record_mode"] != "exit_packed":
        raise ValueError("predictor.victim requires packed Exit TAGE")
    choice(t["exit_tage_policy"], ("longest", "confidence", "tier"), path + ".tage.exit_tage_policy")
    choice(t["exit_tage_retarget_policy"], ("conservative", "balanced", "aggressive"),
           path + ".tage.exit_tage_retarget_policy")
    slot = t["record_mode"] == "slot_packed"
    packed = slot or t["record_mode"] == "exit_packed"
    sharing = t["exit_tage_hysteresis"]
    integer(sharing, "predictor.hysteresis", 1)
    choice(sharing, (1, 4), "predictor.hysteresis")
    if packed or (t["single_table"] and t["record_mode"] == "standard" and sharing == 4):
        n = bim["entries"]
        if not isinstance(n, int) or n < 8 * sharing or n & (n - 1):
            raise ValueError("packed TAGE needs a power-of-two BIM with complete hysteresis groups")
    elif sharing != 1:
        raise ValueError("predictor.hysteresis requires packed TAGE")
    if slot and (t["exit_tage_ways"] != 2 or t["direction_policy"] != "raw"
                 or t["exit_policy"] != "first" or t["exit_tage_nt_mode"] != "taken_only"):
        raise ValueError("tage_slot requires two ways and raw/first")
    for name in EXIT_SWITCHES:
        value = t["exit_tage_" + name]
        boolean(value, "predictor." + name)
        if value and (not packed or slot):
            raise ValueError(f"predictor.{name} requires tage_exit")
    if (t["exit_tage_merge"] or t["exit_tage_extend_prefix"]) and t["exit_tage_nt_mode"] != "prefix_nt":
        raise ValueError("merge and extend_prefix require prefix_nt")
    if t["exit_tage_bias_filter"] and l1["layout"] != "single":
        raise ValueError("bias_filter needs single-exit L1 ownership")
    choice(t["exit_tage_nt_mode"], ("taken_only", "prefix_nt", "bundle_nt", "slot_nt"),
           path + ".tage.exit_tage_nt_mode")
    if not packed and t["exit_tage_nt_mode"] != "taken_only":
        raise ValueError("predictor.nt_mode requires tage_exit")
    if packed and (t["counter_bits"] != 3 or t["useful_bits"] != 2):
        raise ValueError("packed Exit TAGE requires three confidence and two usefulness bits")
    if packed and (not t["defer_aging"] or t["read_ports"] != 1 or t["write_ports"] != 1
                   or t["single_port"] or f["btq"]["training_width"] != 1 or f["btq"]["coalesce"]):
        raise ValueError("packed Exit TAGE requires 1R1W banks, deferred aging and one uncoalesced BTQ update")
    if t["record_mode"] != "standard":
        history_banks = t["tables"][int(base):]
        depths = [bank["entries"] for bank in history_banks]
        reduced = t["record_mode"] == "two" and depths == [128] * 6
        if (not t["single_table"] or f["fetch_width"] != 8
                or [b["history_length"] for b in history_banks] != [2, 4, 8, 16, 32, 64]
                or [b["tag_bits"] for b in history_banks] != (t.get("experiment") or {}).get("tags",[7, 7, 8, 8, 9, 9])
                or (not packed and f["bim"]["entries"] != 2048) or (t["training_buffer_depth"] != 2
                    and not (packed and seq and t["training_buffer_depth"] in (4, 8)))
                or (not packed and depths != RECORD_DEPTHS and not reduced)):
            raise ValueError("two-record and exit TAGE require eight slots, the six reference banks "
                             "(also 128 rows each for two-record), a finite BIM and two-entry forwarding")
    choice(t["direction_policy"], DIRECTIONS, path + ".tage.direction_policy")
    choice(t["exit_policy"], EXITS, path + ".tage.exit_policy")
    groups = t["tag_group_size"]
    groups = groups if isinstance(groups, list) else [groups] * len(t["tables"])
    if len(groups) != len(t["tables"]):
        raise ValueError("tag_group_size must specify one group size per table")
    for size in groups:
        integer(size, path + ".tage.tag_group_size", 1, f["fetch_width"])
        if size & (size - 1) or f["fetch_width"] % size:
            raise ValueError("tag_group_size must be a power of two dividing fetch_width")
    if t["single_table"] and (f["predictor"] != "tage_len5" or not t["rtl_compatible"]
            or t["training_policy"] != "tage_buffer" or f["fetch_width"] not in (1, 2, 4, 8)
            or f["bim"]["counter_bits"] != 2 or any(n != 1 for n in groups)
            or any(bank.get("counter_bits", t["counter_bits"]) != 3
                   or bank.get("useful_bits", t["useful_bits"]) != 2 for bank in t["tables"])):
        raise ValueError("version B requires bundled LEN5 TAGE with 3-bit counters, 2-bit U and 2-bit BIM")
    if any(n > 1 for n in groups) or (f["compact_transport"] and f["predictor"] == "tage_len5"):
        if not t["rtl_compatible"] or any(bank.get("useful_bits", t["useful_bits"]) != 2 for bank in t["tables"]):
            raise ValueError("grouped TAGE requires RTL TAGE and exactly two usefulness bits per tag")
    lengths = [table["history_length"] for table in t["tables"]]
    if history_bits and f["predictor"] == "tage_len5" and history_bits < max(lengths):
        raise ValueError(f"{path}.hardware.history_bits must cover all TAGE windows")
    if lengths != sorted(set(lengths)):
        raise ValueError(f"{path}.tage.tables must have strictly increasing history lengths")
    integer(t["counter_bits"], path + ".tage.counter_bits", 2, 8)
    integer(t["useful_bits"], path + ".tage.useful_bits", 1, 8)
    unlimited_or(t["useful_reset_period"], path + ".tage.useful_reset_period")
    boolean(t["use_alt_on_weak"], path + ".tage.use_alt_on_weak")
    integer(t["latency"], path + ".tage.latency", 0)
    choice(t["start"], ("response", "pc"), path + ".tage.start")
    unlimited_or(t["bypass_entries"], path + ".tage.bypass_entries", 0)
    boolean(t["rtl_compatible"], path + ".tage.rtl_compatible")
    if t["rtl_compatible"]:
        if (f["predictor"] != "tage_len5" or not l1["rtl_compatible"] or len(t["tables"]) > 8
                or t["training_policy"] != "tage_buffer" or (t["training_buffer_depth"] not in (None, 2)
                    and not (packed and seq and t["training_buffer_depth"] in (4, 8)))
                or any((rows := bank["entries"]) == UNLIMITED or rows & (rows - 1)
                       or rows.bit_length() - 1 + bank["tag_bits"] > 62 - (f["fetch_width"] - 1).bit_length()
                       for bank in t["tables"])):
            raise ValueError(f"{path}.tage RTL mode requires up to eight finite power-of-two banks, "
                             "tage_len5 with the RTL-compatible L1 and two-entry tage_buffer")
    policy, depth = t["training_policy"], t["training_buffer_depth"]
    if policy is not None:
        choice(policy, TAGE_TRAINING_POLICIES, path + ".tage.training_policy")
        if f["predictor"] != "tage_len5":
            raise ValueError(f"{path}.tage.training_policy requires tage_len5")
    if depth is not None:
        if policy is None:
            raise ValueError(f"{path}.tage.training_buffer_depth requires a training policy")
        integer(depth, path + ".tage.training_buffer_depth", 0 if policy == "btq_broadcast" else 1,
                0 if policy == "btq_broadcast" else None)
    ports(t, path + ".tage")
    r = f["ras"]
    for key in ("enabled", "speculative", "perfect"):
        boolean(r[key], f"{path}.ras.{key}")
    unlimited_or(r["depth"], path + ".ras.depth")
    choice(r["access_stage"], ("predecode", "pcgen"), path + ".ras.access_stage")
    choice(r["organization"], ("circular",), path + ".ras.organization")
    choice(r["address_format"], ("full_address",), path + ".ras.address_format")
    required(r["speculative"], path + ".ras.speculative")
    rec = r["recovery"]
    choice(rec["mode"], ("pointer_and_saved_top",), path + ".ras.recovery.mode")
    boolean(rec["invalidate_corrupted_entries"], path + ".ras.recovery.invalidate_corrupted_entries")
    choice(rec["full_stack_checkpoint"], (False,), path + ".ras.recovery.full_stack_checkpoint")
    if r["target_priority"] != ["ras", "l1_btb", "l0_btb"]:
        raise ValueError(f"{path}.ras.target_priority supports only [ras, l1_btb, l0_btb]")
    unlimited_or(f["btq"]["capacity"], path + ".btq.capacity", 0)
    if f["btq"]["allocation_width"] is not None:
        unlimited_or(f["btq"]["allocation_width"], path + ".btq.allocation_width")
    unlimited_or(f["btq"]["training_width"], path + ".btq.training_width")
    boolean(f["btq"]["coalesce"], path + ".btq.coalesce")
    choice(f["smt_predictors"], ("shared", "partitioned"), path + ".smt_predictors")


def workload_name(value: object, path: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{path} must be a nonempty workload name")


def boolean(value: object, path: str) -> None:
    if type(value) is not bool:
        raise ValueError(f"{path} must be a boolean")


def required(value: object, path: str) -> None:
    if value is not True:
        raise ValueError(f"{path} must be true; disabling it is unsupported")


class UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in result:
                raise ValueError(f"invalid or duplicate YAML key {key!r} on line {key_node.start_mark.line + 1}")
            result[key] = self.construct_object(value_node, deep=deep)
        return result


def load_config(path: Path, *, frontends=None, backends=None, exit_options=None, plan_info=None) -> dict:
    with path.open() as stream:
        raw = yaml.load(stream, Loader=UniqueLoader)
    if not isinstance(raw, dict):
        raise ValueError("configuration file must contain a YAML mapping")
    if backends:
        raw["architectures"] = {"enabled": backends}
    if frontends is not None:
        raw["frontends"] = frontends
    if "frontends" in raw or "branch_prediction" in raw:
        from .profiles import resolve
        config = resolve(raw, exit_options, plan_info)
    elif exit_options:
        raise ValueError("Exit TAGE options require a branch_prediction profile")
    else:
        config = configure(raw)
    for workload in (config["workload"], *config["smt"]["workloads"].values()):
        for key in ("trace", "elf"):
            if isinstance(workload, dict) and workload.get(key) is not None:
                workload[key] = str((path.parent / workload[key]).resolve())
    return config
