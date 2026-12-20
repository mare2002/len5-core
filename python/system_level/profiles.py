"""Compile the two public frontend choices into existing, independent variant jobs."""

from copy import deepcopy
from hashlib import sha256
from itertools import product
import json
import re

from .config import BUILTIN_VARIANTS, EXIT_SWITCHES, boolean, configure, overlay, variant_config

FRONTEND_CHOICES = ("ideal", "branch_prediction")
ALIASES = {"tage_slot": "fe_tage_exit", "tage_exit": "fe_tage_exit", "tage_exit_legacy": "fe_tage_exit",
           "tage_two_record": "fe_tage_two_record", "tage_single_table": "fe_tage_single_table_configured",
           "legacy_tage_len5": "tage_len5", "legacy_gshare_len5": "gshare_len5",
           "perfect_direction": "ideal", "l0_l1": "fe_l0_l1", "tage_len5": "fe_tage_g1", "gshare_len5": "fe_per_slot"}
EXIT_OPTIONS = ("ways", "victim", "policy", "retarget_policy", "nt_mode", "hysteresis", *EXIT_SWITCHES)


def merge(base, overrides):
    if not isinstance(overrides, dict):
        raise ValueError("expected a mapping")
    result = deepcopy(base)
    for k, v in overrides.items():
        result[k] = merge(result[k], v) if isinstance(v, dict) and isinstance(result.get(k), dict) else deepcopy(v)
    return result


def profile_config(base, profile, options, implicit_width):
    """Apply compact settings after the native preset, then run the ordinary validator."""
    spec = deepcopy(profile)
    pred = spec.pop("predictor", {})
    if not isinstance(pred, dict):
        raise ValueError("predictor must be a mapping")
    kind = pred.pop("type", base["frontend"]["predictor"])
    if not isinstance(kind, str) or kind in ("ideal", "ideal_frontend", "ideal_both"):
        raise ValueError(f"invalid predictor.type {kind!r}")
    sequence = pred.pop("sequence", None)
    if sequence is not None and (kind != "tage_exit" or not isinstance(sequence, dict)):
        raise ValueError("predictor.sequence requires a tage_exit mapping")
    positive = pred.pop("positive", None)
    if positive is not None and kind not in ("tage_exit", "tage_single_table"):
        raise ValueError("predictor.positive requires tage_exit or tage_single_table")
    preset = ALIASES.get(kind, kind)
    if preset not in BUILTIN_VARIANTS and not preset.startswith("fe_") and preset not in base["frontend"]["variants"]:
        raise ValueError(f"unknown predictor.type {kind!r}")
    try:
        cfg = variant_config(base, "normal_ooo@" + preset, validate=False)
    except ValueError as exc:
        if "unknown frontend variant" in str(exc):
            raise ValueError(f"unknown predictor.type {kind!r}") from exc
        raise ValueError(f"predictor.type {kind!r}: {exc}") from exc
    f = cfg["frontend"]
    t = f["tage"]
    if implicit_width and t["record_mode"] in ("exit", "two"):
        f["fetch_width"] = 8
    if kind == "gshare_len5":
        f["predictor"] = kind
        t.update(rtl_compatible=False, training_policy=None, training_buffer_depth=None)
    for level in ("l0", "l1"):
        settings = spec.pop(level, {})
        if not isinstance(settings, dict):
            raise ValueError(f"{level} must be a mapping")
        if "storage" in settings:
            storage = settings.pop("storage")
            if "layout" in settings:
                raise ValueError(f"overlapping {level}.layout and {level}.storage")
            settings["layout"] = "single" if storage == "single_exit" else storage
        if "pc_mode" in settings:
            f[level + "_pc_mode"] = settings.pop("pc_mode")
        key = level + "_btb"
        f[key] = overlay(f[key], settings, level)
    for key in ("bim", "ras", "btq", "history"):
        if key in spec:
            f[key] = overlay(f[key], spec.pop(key), key)
    tage = f["predictor"] in ("tage", "tage_len5")
    if sequence is not None:
        flags = dict(partial=False, deepen=False, credit=False, fold=False, agree=False, transition=False)
        t["sequence"] = overlay(flags, sequence, "predictor.sequence")
        t.update(exit_tage_precise_guard=True, exit_tage_compact_snapshot=True, exit_tage_nt_mode="prefix_nt")
    if kind == "tage_single_table" and positive is None and "hysteresis" in pred:
        t["exit_tage_hysteresis"] = pred.pop("hysteresis")
    if positive is not None:
        slots = kind == "tage_single_table"
        defaults = dict(selection="earliest" if slots else "longest", base=False, fold=False, confirm=False)
        t["positive"] = dict(overlay(defaults, positive, "predictor.positive"),
                             family="slots" if slots else "exit")
        t.update(exit_tage_precise_guard=True, exit_tage_compact_snapshot=True)
        if slots:
            t["direction_policy"] = "raw"
    if kind in ("tage_exit", "tage_slot") or positive is not None:
        if kind == "tage_slot":
            t.update(record_mode="slot_packed", direction_policy="raw", exit_tage_ways=2)
            if pred.keys() & {"nt_mode", "policy", "retarget_policy"}:
                raise ValueError("tage_slot uses raw per-slot directions")
        else:
            t["record_mode"] = "exit_packed"
            pred.update(options)
        for key in EXIT_OPTIONS:
            if key in pred:
                t["exit_tage_" + key] = pred.pop(key)
    if "pc_mode" in pred:
        if not tage:
            raise ValueError("predictor.pc_mode applies only to TAGE")
        f["tage_pc_mode"] = pred.pop("pc_mode")
    if "sets" in spec:
        sets = spec.pop("sets")
        if not tage or not isinstance(sets, list) or len(sets) != len(t["tables"]) or "tables" in pred:
            raise ValueError("sets requires one complete TAGE depth vector and no predictor.tables")
        for bank, rows in zip(t["tables"], sets):
            if type(rows) is not int or rows < 1 or rows & (rows - 1):
                raise ValueError(f"sets must contain positive power-of-two depths, got {sets}")
            bank["entries"] = rows
    if isinstance(pred.get("experiment"),dict) and "tags" in pred["experiment"]:
        widths=pred["experiment"]["tags"]
        if not isinstance(widths,list) or len(widths)!=len(t["tables"]):
            raise ValueError("experimental widths require one value per bank")
        for bank,bits in zip(t["tables"],widths):
            bank["tag_bits"]=bits
    if spec:
        raise ValueError(f"unknown key {next(iter(spec))}")
    if pred:
        target = "tage" if tage else "gshare" if f["predictor"] in ("gshare", "gshare_len5") else None
        for key in pred:
            if (not target or key in ("single_table", "record_mode") or key.startswith("exit_tage_")
                    or (key in ("exit_policy", "direction_policy") and (not t["single_table"] or kind == "tage_exit"))):
                raise ValueError(f"unsupported predictor.{key} for {kind}")
        f[target] = overlay(f[target], pred, "predictor")
    if positive is not None:
        if f["tage"]["positive"]["base"]:
            f["tage"]["tables"].insert(0, dict(history_length=0, entries=32, tag_bits=7))
        if f["tage"]["exit_policy"] != "first" or "direction_policy" in pred:
            raise ValueError("use positive.selection for strict proposals")
    f.pop("variants")
    # Keep native execution overrides (for example ideal_backend) without copying unrelated sections.
    changes = {"frontend": f}
    for key in ("simulation", "execution", "basic_block", "memory", "branch"):
        if cfg[key] != base[key]:
            changes[key] = cfg[key]
    configure(overlay(base, changes))
    return changes


def axis_overrides(axes, values):
    nested = {}
    for path, value in zip(axes, values):
        dest = nested
        *parents, last = path.split(".")
        for key in parents:
            dest = dest.setdefault(key, {})
        dest[last] = value
    return nested


def sweep_label(axes, values):
    fields = []
    for path, value in zip(axes, values):
        key = path.removeprefix("predictor.").replace(".storage", "").replace(".", "-")
        text = re.sub("[^A-Za-z0-9_-]+", "-", str(value)).strip("-")
        fields.append(key + "-" + text.replace("single_exit", "single"))
    return "_".join(fields)[:90]


def resolve(raw, options=None, info=None):
    raw = deepcopy(raw)
    selected = raw.pop("frontends", ["branch_prediction"])
    bp = raw.pop("branch_prediction", {})
    if (not isinstance(selected, list) or not selected or any(x not in FRONTEND_CHOICES for x in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError("frontends must select ideal and/or branch_prediction once each")
    base = configure(raw)
    backends = base["architectures"]["enabled"]
    if any("@" in name for name in backends):
        raise ValueError("frontends requires bare backend names in architectures.enabled")
    variants, seen, names, skipped = {}, {}, set(), []
    axes = {}
    options = options or {}
    implicit = "fetch_width" not in raw.get("frontend", {})

    def add(name, profile, generated=False):
        try:
            changes = profile_config(base, profile, options, implicit)
        except (ValueError, TypeError, KeyError) as exc:
            raise ValueError(f"profile {name} {profile!r}: {exc}") from exc
        tage = changes["frontend"]["tage"]
        if tage["record_mode"] != "exit_packed":
            # An Exit-only option must not change the fingerprints of existing controls.
            tage.pop("exit_tage_nt_mode")
        # Default-off additions must preserve previous control IDs.
        fingerprint = deepcopy(changes)
        for level in ("l0_btb", "l1_btb"):
            if fingerprint["frontend"][level]["training"] == "counter":
                del fingerprint["frontend"][level]["training"]
        params = fingerprint["frontend"]["tage"]
        for option in ("corrector", "experiment"):
            if params[option] is None:
                del params[option]
        if params["exit_tage_victim"] == "first":
            del params["exit_tage_victim"]
        if params["training"] is None:
            del params["training"]
        if params["sequence"] is None:
            del params["sequence"]
        elif not params["sequence"]["transition"]:
            del params["sequence"]["transition"]
        if params["positive"] is None:
            del params["positive"]
        flags = [flag for flag in EXIT_SWITCHES if params["exit_tage_" + flag]]
        for flag in EXIT_SWITCHES:
            if flag not in flags:
                del params["exit_tage_" + flag]
        share = params["exit_tage_hysteresis"]
        if share == 1:
            del params["exit_tage_hysteresis"]
        identity = json.dumps(fingerprint, sort_keys=True)
        if tage.get("exit_tage_nt_mode", "taken_only") != "taken_only":
            # Separate signed runs from older results that reserved C=0 for exhaustion.
            identity += "|signed-zero-taken"
        if generated and identity in seen:
            skipped.append((name, seen[identity]))
            return
        seen.setdefault(identity, name)
        digest = sha256(identity.encode()).hexdigest()[:12]
        policy = ""
        if tage["record_mode"] == "exit_packed":
            depths = "-".join(str(b["entries"]) for b in tage["tables"])
            ways = tage["exit_tage_ways"]
            if isinstance(ways, list):
                ways = "-".join(map(str, ways))
            policy = (f".{tage['exit_tage_retarget_policy']}.{tage['exit_tage_nt_mode']}."
                      f"{ways}w.{depths}.{tage['exit_tage_policy']}")
            if tage["exit_tage_victim"] != "first":
                policy += "." + tage["exit_tage_victim"]
        if tage["record_mode"] == "slot_packed":
            policy = ".slot2." + "-".join(str(b["entries"]) for b in tage["tables"])
        bim = changes["frontend"]["bim"]["entries"]
        if pos := tage["positive"]:
            policy = f".positive.{pos['family']}.{pos['selection']}." + depths
            policy += "".join("." + key for key in ("base", "fold", "confirm") if pos[key])
        elif flags or share != 1 or (tage["record_mode"] in ("exit_packed", "slot_packed") and bim != 2048):
            policy += f".b{bim // 8}h{share}" + "".join("." + flag for flag in flags)
        if seq := tage["sequence"]:
            policy += ".seq" + "".join("." + k for k in sorted(seq) if seq[k])
        if generated and name in names:
            name += "-" + digest[:6]
        key = f"bp.{name}{policy}.{digest}"
        names.add(name)
        variants[key] = changes

    if "branch_prediction" in selected:
        if not isinstance(bp, dict) or set(bp) - {"profiles", "defaults", "sweep"}:
            raise ValueError("branch_prediction accepts defaults, profiles and sweep")
        defaults, profiles = bp.get("defaults", {}), bp.get("profiles", [])
        if not isinstance(defaults, dict) or not isinstance(profiles, list):
            raise ValueError("branch_prediction.defaults must be a mapping and profiles a list")
        for entry in profiles:
            if not isinstance(entry, dict):
                raise ValueError("branch_prediction.profiles must contain mappings")
            name = entry.pop("name", None)
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,89}", name) or name in names:
                raise ValueError(f"invalid or duplicate profile name {name!r}")
            names.add(name)
            enabled = entry.pop("enabled", True)
            boolean(enabled, name + ".enabled")
            if enabled:
                add(name, merge(defaults, entry))
        if "sweep" in bp:
            axes = bp["sweep"]
            if not isinstance(axes, dict) or not axes:
                raise ValueError("branch_prediction.sweep requires at least one axis")
            if not all(isinstance(path, str) and all(path.split(".")) for path in axes):
                raise ValueError(f"invalid sweep paths {list(axes)}")
            for path, choices in axes.items():
                if not isinstance(choices, list) or not choices:
                    raise ValueError(f"sweep {path} requires a nonempty list, got {choices!r}")
                if any(other.startswith(path + ".") for other in axes):
                    raise ValueError(f"overlapping sweep path {path}")
                if path.startswith("predictor.") and path[10:] in options:
                    raise ValueError(f"sweep {path} overlaps a CLI override")
            for values in product(*axes.values()):
                label = sweep_label(axes, values)
                try:
                    add(label, merge(defaults, axis_overrides(axes, values)), True)
                except ValueError as exc:
                    raise ValueError(f"sweep {dict(zip(axes, values))}: {exc}") from exc
        if not variants:
            raise ValueError("branch_prediction needs an enabled profile or a nonempty sweep")
        if options and not any(v["frontend"]["tage"]["record_mode"] == "exit_packed" for v in variants.values()):
            raise ValueError("Exit TAGE options require predictor.type tage_exit")
    if info is not None:
        info.update(axes={k: len(v) for k, v in axes.items()}, skipped=skipped, profiles=len(variants))
    base["frontend"]["variants"].update(variants)
    runs = ["ideal_frontend"] if "ideal" in selected else []
    base["architectures"]["enabled"] = [backend + "@" + variant for backend in backends
                                        for variant in runs + list(variants)]
    return configure(base)


def display(name):
    """Keep the fingerprint for identity, omit it in human-readable labels."""
    if name == "ideal_frontend":
        return "ideal"
    return name[3:].rsplit(".", 1)[0] if name.startswith("bp.") else name


def describe(config, info, jobs, *, detailed):
    print(f"Axes {info.get('axes', {})}, skipped duplicates {info.get('skipped', [])}, "
          f"deduplicated profiles {info.get('profiles', 0)}")
    for arch in config["architectures"]["enabled"]:
        backend, _, variant = arch.partition("@")
        frontend = "ideal" if variant == "ideal_frontend" else "branch_prediction"
        label = display(variant) if frontend == "branch_prediction" else ""
        print(f"{backend} {frontend} {label}".rstrip())
        if detailed:
            resolved = variant_config(config, arch, validate=False)["frontend"].copy()
            resolved.pop("variants")
            print(json.dumps(resolved, sort_keys=True))
    print(f"Jobs {jobs}", flush=True)
