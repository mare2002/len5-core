"""Declared hardware storage and estimated 65 nm costs for the LEN5 predictor."""
from dataclasses import dataclass

AREA_DEFAULTS = {
    "sram_min_depth": 32, "rf_min_depth": 16, "width_quantum": 8,
    "scenarios": {
        "low": {"sram_bit": 1.0, "sram_fixed": 250, "rf_bit": 1.6, "rf_fixed": 100, "reg_bit": 6, "control": .05},
        "central": {"sram_bit": 1.6, "sram_fixed": 600, "rf_bit": 2.5, "rf_fixed": 200, "reg_bit": 10, "control": .15},
        "high": {"sram_bit": 3.0, "sram_fixed": 1200, "rf_bit": 4.5, "rf_fixed": 500, "reg_bit": 18, "control": .30},
    },
}


def log_width(size: int) -> int:
    return (size - 1).bit_length()


def ebtb_owner_bits(sets: int, ways: int, slots: int, depth: int, tag: int, owner: str,
                    *, rtl_declared: bool = False) -> int:
    if not depth:
        return 0
    residual = log_width(sets) - log_width(depth)
    if owner == "full":
        return (62 - log_width(slots) - log_width(depth)
                + max(int(rtl_declared), log_width(ways)) + max(int(rtl_declared), log_width(slots)))
    return residual + log_width(ways) + log_width(slots) + (tag if owner == "l1" else 0)


def history_live_bound(config: dict) -> int | None:
    f = config["frontend"]
    iq, rob = f["issue_queue"]["capacity"], config["simulation"]["rob_size"]
    if not isinstance(iq, int) or not isinstance(rob, int):
        return None
    hw = f["hardware"]
    return (5 + 2 * hw["decode_spill"]) * f["fetch_width"] + iq + 2 * rob + 2 * hw["commit_spill"]


def tag_groups(tage):
    sizes = tage.get("tag_group_size", 1)
    return sizes if isinstance(sizes, list) else [sizes] * len(tage["tables"])


def table_payloads(f):
    """Logical data bits per bundle row. Slot, kind and counter qualify single-exit writes."""
    lanes = f["fetch_width"]
    slot = log_width(lanes)
    l0, l1 = f["l0_btb"], f["l1_btb"]
    first = 2 + l0["counter_bits"] + l0["offset_bits"] - 2
    second = 4 + l1["offset_bits"] - 2 + bool(l1["extended_entries"])
    l0_row = first + slot if l0["layout"] == "single" else lanes * first
    l1_row = {"per_slot": lanes * second, "single": second + slot,
              "rtl": lanes * 14, "shared": lanes * 14 + 11 + slot}[l1["layout"]]
    return l0_row, l1_row


def geometry(config: dict) -> dict | None:
    """Resolve finite RTL geometry. Python's flat base counter capacity is rows × slots."""
    f, sim = config["frontend"], config["simulation"]
    l0, l1, tage = (f[key] for key in ("l0_btb", "l1_btb", "tage"))
    if (not f["enabled"] or f["predictor"] not in ("gshare_len5", "tage_len5")
            or not l1["rtl_compatible"] or l1["offset_bits"] < 13):
        return None
    banks = tage["tables"] if f["predictor"] == "tage_len5" else []
    direction = f["bim"] if banks else f["gshare"]
    fetch, iq, rob, depth = f["fetch_width"], f["issue_queue"]["capacity"], sim["rob_size"], f["btq"]["capacity"]
    requests, ras = f["memory_fifo"]["depth"], f["ras"]["depth"] if f["ras"]["enabled"] else 0
    l0_entries = l0["entries"] if l0["enabled"] else 0
    sizes = [iq, rob, depth, requests, ras, l0_entries, l1["sets"], l1["extended_entries"], direction["entries"]]
    if any(not isinstance(size, int) or (size and size & (size - 1)) for size in sizes):
        return None
    if (not isinstance(config["execution"]["units"]["branch"]["rs_size"], int)
            or direction["entries"] < fetch or (not banks and direction["organization"] != "per_bundle")
            or any(not isinstance(b["entries"], int) or b["entries"] & (b["entries"] - 1) for b in banks)):
        return None
    history = max(b["history_length"] for b in banks) if banks else direction["history_length"]
    history = max(history, f["hardware"]["history_bits"])
    bound = history_live_bound(config)
    capacity = f["hardware"]["history_capacity"] or (1 << log_width(history + bound))
    if capacity < history + bound:
        return None
    ident, ptr = log_width(2 * bound + 1), log_width(capacity)
    way = max(1, log_width(l1["ways"]))
    base_rows, base_counter = direction["entries"] // fetch, direction["counter_bits"]
    counter = max((bank.get("counter_bits", tage["counter_bits"]) for bank in banks), default=1)
    useful = max((bank.get("useful_bits", tage["useful_bits"]) for bank in banks), default=1)
    direction_meta = 1 + base_counter + 4 + 2 * max(1, log_width(len(banks) or 1)) + counter + useful
    l1_meta = 3 + way
    key = log_width(fetch) + max(
        l0["tag_bits"] if l0_entries else 0, log_width(l1["sets"]) + l1["tag_bits"], log_width(base_rows),
        max((log_width(b["entries"]) + b["tag_bits"] for b in banks), default=0))
    return dict(fetch=fetch, iq=iq, rob=rob, depth=depth, requests=requests, ras=ras, l0_entries=l0_entries,
                ident=ident, ptr=ptr, way=way, banks=banks, base_rows=base_rows, base_counter=base_counter,
                counter=counter, useful=useful, direction_meta=direction_meta, l1_meta=l1_meta, key=key)


def btq_target_layout_bits(config: dict) -> dict:
    g = geometry(config)
    if g is None:
        return {}
    depth, key, ptr, ident = (g[k] for k in ("depth", "key", "ptr", "ident"))
    rob = log_width(g["rob"])
    l1 = config["frontend"]["l1_btb"]
    extended, fmt = l1["extended_entries"], l1["extended_offset_bits"]
    l1_meta, raw_dir = g["l1_meta"], g["direction_meta"]
    direction = raw_dir if g["banks"] else 1 + g["base_counter"]
    common = ident + key + 2 + 5
    cond = l1_meta + direction + ptr + 12 + 1
    l0 = config["frontend"]["l0_btb"]
    near = max(l0["offset_bits"] if l0["enabled"] else 0, l1["offset_bits"])
    far = 62 if fmt == "full" else fmt - 2
    # Beyond 13 bits the short class still needs room for the jump subtype.
    jump = max(min(62, near), far) if extended else min(62, near - 1)
    current = ident + rob + 2 + l1_meta + raw_dir + ptr + 3 + 7 + 128
    previous = common + rob + l1_meta + 2 + max(direction + ptr + 12, 63 if extended else 12)
    final = common + max(cond, jump)
    owner = l1["extended_owner"]
    high_source = max(0, 62 - key) if extended and owner == "full" else 0
    # Retain the resident tags/valid for delayed clears, plus the allocation U.
    grouped = [b for b, size in zip(g["banks"], tag_groups(config["frontend"]["tage"])) if size > 1]
    saved = sum(1 + b["tag_bits"] for b in grouped) + (2 if grouped else 0)
    if config["frontend"]["compact_transport"]:
        common = rob + key + 2 + 2  # ROB index, PC key, class and four states
        if l1["layout"] == "shared":
            jump = 62 if extended else 22
    f = config["frontend"]
    # The compact PC key contains the branch slot. A distinct request slot
    # becomes necessary only once instructions leave their original bundle.
    start = log_width(g["fetch"]) if any(f[k + "_pc_mode"] == "fetch_start"
        for k in ("l0", "l1", "tage") if k != "tage" or g["banks"]) else 0
    local = int(f["tage"]["single_table"] and f["tage"]["exit_policy"] != "first")
    # Conservative per-conditional snapshot for revalidating delayed allocation and clears.
    mode = f["tage"]["record_mode"]
    snapshot = 0
    if mode != "standard" and g["banks"]:
        # Two: tag valid + record valid/code. Exit: valid + full slot.
        snapshot = sum(b["tag_bits"] + 4 for b in g["banks"]) + g["useful"]
        t = f["tage"]
        if mode in ("exit_packed", "slot_packed"):
            if t["exit_tage_compact_snapshot"]:
                # Provider identity, allocation tag and U, and a context match mask.
                tag = max(b["tag_bits"] for b in g["banks"])
                snapshot = 2 * tag + 3 + 2 + len(g["banks"])
            if t["exit_tage_precise_guard"]:
                snapshot += len(g["banks"])  # dirty since lookup, one per selected way
            if t["exit_tage_chooser"]:
                snapshot += 2  # qualifying disagreement and switch
            if t["exit_tage_train_alternate"]:
                snapshot += log_width(len(g["banks"])+1) + 5
                if t["exit_tage_compact_snapshot"]:
                    snapshot += tag + 3
            # A write snoops the saved set index and can invalidate that bank alone.
            snapshot += sum(log_width(b["entries"]) + log_width(f["tage"]["exit_tage_ways"]) + 1
                            for b in g["banks"])
        if mode in ("exit", "exit_packed"):
            # Both exits are effective slots after suppression. The last flag proves full coverage.
            # Signed C reuses the provider counter. No BIM mask survives the selection stage.
            snapshot += 9  # winner and alternate including presence, last-conditional flag
    common += start
    selected = common + max(cond + saved + local + snapshot, jump + high_source)
    control = 2 * max(1, log_width(depth)) + (1 if config["frontend"]["compact_transport"] else log_width(depth + 1) + 6)
    result = {"btq_common_bits": common, "btq_conditional_bits": cond, "btq_jump_bits": jump,
              "btq_control_bits": control, "btq_key_bits": key, "btq_cfi_id_bits": ident,
              "btq_history_pointer_bits": ptr, "btq_storage_savings_bits": depth * (current - final)}
    if config["frontend"]["compact_transport"]:
        result.update(btq_conditional_bits=cond + saved, btq_cfi_id_bits=0)
    result["btq_conditional_bits"] += local + snapshot
    if snapshot:
        result["record_snapshot_bits"] = snapshot
        if f["tage"]["exit_tage_compact_snapshot"]:
            # One last-slot index in place of the per-lane last flag until IQ insertion.
            result["shared_snapshot_savings"] = (g["fetch"]-1)*snapshot - (log_width(g["fetch"])-1)
    result["request_slot_bits"] = start
    result["local_direction_bits"] = local
    result["btq_extra_bits"] = depth * (selected - (common - start + max(cond + saved, jump + high_source)))
    if grouped:
        result["btq_group_snapshot_bits"] = saved
    for name, slot in (("current", current), ("previous", previous), ("proposed", final),
                       ("conservative", final + rob), ("selected", selected)):
        result[f"btq_{name}_slot_bits"] = slot
        result[f"btq_{name}_storage_bits"] = depth * slot + control
    return result


@dataclass(frozen=True)
class Storage:
    group: str
    depth: int
    width: int
    # SRAM arrays have one synchronous held output per instance.
    sram: bool = False
    count: int = 1

    @property
    def bits(self) -> int:
        return self.count * self.depth * self.width


def ledger(config: dict, g: dict, btq: dict, layout: str) -> dict[str, Storage]:
    current = layout == "current"
    f = config["frontend"]
    l0, l1, hw = (f[k] for k in ("l0_btb", "l1_btb", "hardware"))
    lanes, r, v = g["fetch"], max(1, log_width(l1["sets"])), max(1, log_width(g["fetch"]))
    sets, ways, ext = (l1[k] for k in ("sets", "ways", "extended_entries"))
    ident, ptr, way, requests = (g[k] for k in ("ident", "ptr", "way", "requests"))
    present = bool(ext)
    fmt = l1["extended_offset_bits"]
    payload = (64 if current else 62 if fmt == "full" else fmt - 2) if present else 0
    # Existing RTL carries a full early target regardless of the EBTB format.
    transported = payload if not current else 0
    owner = "full" if current else "physical" if layout == "optimized" else l1["extended_owner"]
    result = {}

    def reg(name, group, width, depth=1):
        result[name] = Storage(group, depth, width)

    def ram(name, group, depth, width, count=1):
        result[name] = Storage(group, depth, width, True, count)

    l0_short = l0["offset_bits"] - 2
    l1_short = l1["offset_bits"] - 2
    # The 13-bit comparison profile still uses the production 10-bit L0 as its baseline.
    rtl_l0 = 10 if l0["offset_bits"] == 13 else l0["offset_bits"]
    if entries := g["l0_entries"]:
        reg("l0_directory", "l0", l0["tag_bits"] + 1, entries)
        reg("l0_columns", "l0", lanes * (2 + l0["counter_bits"] + (rtl_l0 if current else l0_short)), entries)
        reg("l0_victim", "l0", max(1, log_width(l0["ways"])), entries // l0["ways"])
    reg("l1_directory", "l1", l1["tag_bits"] + 1, sets * ways)
    reg("l1_victim", "l1", way, sets)
    reg("l1_lookup", "l1", 64 + ways)
    reg("l1_forward", "l1", 2 * (r + way + v + 2) + 3)
    ram("l1_data", "l1", sets, lanes * (7 + l1_short if current else 4 + l1_short + present), ways)
    selected = layout == "selected"
    compact = selected and f["compact_transport"]
    if selected:
        first, second = table_payloads(f)
        if entries:
            reg("l0_columns", "l0", first, entries)
        if compact:
            reg("l1_directory", "l1", l1["tag_bits"] * ways + 1, sets)
            reg("l1_lookup", "l1", ways + (log_width(sets) - log_width(ext) if ext else 0))
        if l1["layout"] == "single":
            fields = log_width(lanes) + 4
            reg("l1_exit", "l1", fields, sets * ways)
            second -= fields
            del result["l1_forward"]
        if l1["split_target"]:
            payload -= 11
        ram("l1_data", "l1", sets, second, ways)
    if ext:
        ownership = ebtb_owner_bits(sets, ways, lanes, ext, l1["tag_bits"], owner, rtl_declared=current)
        if selected and l1["layout"] == "single" and owner == "physical":
            ownership -= log_width(lanes)
        if selected and owner == "full" and f["l1_pc_mode"] == "fetch_start":
            ownership += log_width(lanes)
        ram("ebtb", "ebtb", ext, ownership + payload)
        if owner != "physical":
            reg("ebtb_valid", "ebtb", ext + 1)

    rows, base_ctr = g["base_rows"], g["base_counter"]
    base_r = max(1, log_width(rows))
    strict = selected and g["banks"] and f["tage"].get("positive")
    if selected and g["banks"] and f["tage"]["exit_tage_hysteresis"] == 4:
        ram("bim", "direction", rows, lanes)
        ram("bim_hysteresis", "direction", rows // 4, lanes)
    elif not strict:
        ram("bim" if g["banks"] else "gshare", "direction", rows, lanes * base_ctr)
    if selected and (f["tage"].get("sequence") or {}).get("transition"):
        reg("sequence_history_flags", "direction", len(g["banks"]))
    if selected and f["tage"]["exit_tage_chooser"]:
        reg("exit_chooser", "direction", 4)
    if selected and f["tage"]["exit_tage_bias_filter"]:
        reg("exit_bias", "l1", 1, sets * ways)
        reg("bias_lookup", "l1", requests + 1)
    if not strict:
        reg("base_forward", "direction", 2 * (base_r + v + base_ctr) + 3)
        reg("base_scrub", "direction", base_r + 2)
    if not g["banks"] and rows > 1:
        reg("gshare_fold", "direction", min(f["gshare"]["history_length"], base_r))
    if g["banks"]:
        reg("tage_lfsr", "direction", 8)
    for bank, spec in enumerate(g["banks"]):
        prefix = f"t{bank}"
        rows, tag, hist = (spec[k] for k in ("entries", "tag_bits", "history_length"))
        order = max(1, log_width(rows))
        tage = f["tage"]
        ctr = spec.get("counter_bits", tage["counter_bits"])
        useful = spec.get("useful_bits", tage["useful_bits"])
        entry = 1 + tag + ctr
        groups = lanes // tag_groups(tage)[bank] if selected else lanes
        width = lanes * (1 + ctr) + groups * tag
        if selected and tage["single_table"]:
            groups = 1
            width = entry + log_width(lanes)
            if tage["record_mode"] == "two":
                width = tag + 2 * (1 + log_width(lanes) - 1 + ctr)
        slot = log_width(lanes) if selected and tage["single_table"] else v
        if selected and tage["record_mode"] in ("exit_packed", "slot_packed"):
            ways = tage["exit_tage_ways"]
            ram(prefix + "_records", "direction", rows, ways * (width + useful))
            slot += log_width(ways)
        else:
            ram(prefix + "_tags", "direction", rows, width)
            ram(prefix + "_useful", "direction", rows, groups * useful)
        reg(prefix + "_forward", "direction", 2 * (order + slot + entry + useful) + 3)
        reg(prefix + "_folds", "direction", min(hist, tag) + (min(hist, order) if rows > 1 else 0))
        reg(prefix + "_maintenance", "direction", tag + 2 * order + 2 + 11 + max(1, log_width(useful)))
    reg("history", "history", (1 << ptr) + ptr)
    ras = g["ras"]
    stack = max(1, log_width(ras)) + log_width(ras + 1) if ras else 0
    checkpoint = 67 + stack + ident if ras else 7
    if ras:
        reg("ras", "ras", ras * (66 + ident) + stack)
    reg("btq", "btq", btq[f"btq_{'proposed' if layout == 'optimized' else layout}_storage_bits"])

    token = log_width(2 * requests)
    meta = g["l1_meta"] + g["direction_meta"]
    reg("l1_launch", "frontend", 129 + (132 if current else 4 + l0_short) * lanes + token)
    reg("request", "frontend", 133 * lanes if current else 64 + (5 + l0_short) * lanes, requests)
    reg("reply", "frontend", 71 * lanes + way if current else (7 + l1_short + present) * lanes + transported + way, requests)
    reg("late", "frontend", 306 * lanes + way if current else 64 + (50 + l0_short + l1_short + present) * lanes + transported + way)
    reg("fetch_results", "frontend", 38 * lanes, requests)
    reg("fetch_controls", "frontend", 4 * token + 1 + 4 * requests + ptr + 1 + ident)
    if compact:
        targets = 62 + 11 + v + 2
        reply = targets + v + 2 + lanes + 3 * lanes + way
        reg("l1_launch", "frontend", 64 + lanes * 15 + v + 2 + 12)
        reg("request", "frontend", 62, requests)
        reg("reply", "frontend", reply, requests)
        reg("late", "frontend", 64 + 39 * lanes + reply + ptr + 1)
        reg("fetch_controls", "frontend", 4 * token + 1 + 3 * requests)
        meta += btq.get("btq_group_snapshot_bits", 0)
    if selected:
        meta += btq["local_direction_bits"] + btq.get("record_snapshot_bits", 0)
    grouped = ident + checkpoint + ptr + ((meta + 169) * lanes if current else 126 + (meta + 40) * lanes)
    sharing = btq.get("shared_snapshot_savings", 0) if selected else 0
    grouped -= sharing
    reg("fetch_spill", "frontend", grouped, 2)
    reg("decode_input_spill", "frontend", grouped, 2)
    if selected:
        meta += btq["request_slot_bits"]
    decoded = 283 if current else 219
    if hw["decode_spill"]:
        reg("decoded_spill", "frontend", checkpoint + ptr + (1 + meta + ident + decoded) * lanes - sharing, 2)
    iq = g["iq"]
    reg("iq", "frontend", decoded + meta + ptr + checkpoint + ident + 3 * (1 + log_width(iq)), iq)
    rob = log_width(g["rob"])
    reference = 2 + max(1, log_width(g["depth"]))
    reg("branch_rs", "branch_rs", (320 if current else 256) + 9 + 3 * rob + ident,
        config["execution"]["units"]["branch"]["rs_size"])
    if compact:
        reg("rob_checkpoint", "recovery", checkpoint, g["rob"])
        reg("commit_recovery", "recovery", 2 * (stack + ptr + 64 + ident + 1))
        reg("restart", "recovery", ident + ptr + (checkpoint if ras else 0))
        return result
    reg("rob_sideband", "recovery", ident + reference + 1 + (checkpoint if ras else 0), g["rob"])
    reg("commit_sideband", "recovery", ident + reference + 1 + checkpoint + 1, 3 if hw["commit_spill"] else 1)
    reg("safe_prefix", "recovery", 2 * ptr + 2 * ident + 1 + (2 * (64 + stack + 1) + 1 if ras else 0))
    reg("restart", "recovery", ident + ptr + (checkpoint if ras else 0))
    return result


def hardware_estimate(config: dict) -> dict:
    g = geometry(config)
    if g is None:
        return {}
    btq = btq_target_layout_bits(config)
    area = config.get("predictor_area", AREA_DEFAULTS)
    result = {"btq": btq, "layouts": {}, "area_assumptions_65nm": area}
    predictor = {"l0", "l1", "ebtb", "direction", "history", "ras"}

    for layout in ("current", "optimized", "selected"):
        memories = ledger(config, g, btq, layout)
        groups = {}
        details = {}
        for name, item in memories.items():
            counts = groups.setdefault(item.group, {"sram_bits": 0, "output_bits": 0, "reg_bits": 0})
            counts["sram_bits" if item.sram else "reg_bits"] += item.bits
            counts["output_bits"] += item.count * item.width if item.sram else 0
            details[name] = {"depth": item.depth, "word_bits": item.width, "instances": item.count,
                             "array_bits": item.bits, "group": item.group, "sram": item.sram,
                             "held_output_bits": item.count * item.width if item.sram else 0}
            if layout == "selected" and name == "l1_data":
                spec = config["frontend"]["l1_btb"]
                lanes = g["fetch"]
                payload = table_payloads(config["frontend"])[1]
                # Unequal masked columns are counted at logical width. An
                # equal-column macro would round the extension to 14 bits.
                padding = 3 - log_width(lanes) if spec["layout"] == "shared" else 0
                details[name].update(logical_payload_bits=payload * item.depth * item.count,
                                     equal_column_padding_bits=padding * item.depth * item.count)
            if name == "ebtb":
                spec = config["frontend"]["l1_btb"]
                mode = ({"current": "full", "optimized": "physical"}).get(layout, spec["extended_owner"])
                owner = ebtb_owner_bits(spec["sets"], spec["ways"], g["fetch"], item.depth, spec["tag_bits"], mode,
                                        rtl_declared=layout == "current")
                if layout == "selected" and spec["layout"] == "single" and mode == "physical":
                    owner -= log_width(g["fetch"])
                if layout == "selected" and mode == "full" and config["frontend"]["l1_pc_mode"] == "fetch_start":
                    owner += log_width(g["fetch"])
                details[name].update(owner_mode=mode, owner_bits=owner, target_bits=item.width - owner)
        totals = {key: sum(x[key] for x in groups.values()) for key in ("sram_bits", "output_bits", "reg_bits")}
        estimates = {}
        for scenario, costs in area["scenarios"].items():
            by_memory = {}
            for name, item in memories.items():
                flop = item.bits * costs["reg_bit"]
                breakdown = {"flops": flop}
                if item.sram:
                    quantum = area["width_quantum"]
                    width = (item.width + quantum - 1) // quantum * quantum
                    output = item.count * item.width * costs["reg_bit"]
                    for kind in ("sram", "rf"):
                        rounded = max(area[kind + "_min_depth"], 1 << log_width(item.depth)) * width * item.count
                        array_area = rounded * costs[kind + "_bit"]
                        fixed_area = item.count * costs[kind + "_fixed"]
                        breakdown[kind] = array_area + fixed_area + output
                        breakdown[kind + "_rounded_bits"] = rounded
                        breakdown[kind + "_array_um2"] = array_area
                        breakdown[kind + "_fixed_um2"] = fixed_area
                    breakdown["output_um2"] = output
                    breakdown["flops"] += output
                by_memory[name] = breakdown
            by_group = {}
            for name, item in memories.items():
                area_group = by_group.setdefault(item.group, dict(sram=0., rf=0., flops=0.))
                for kind in area_group:
                    area_group[kind] += by_memory[name].get(kind, by_memory[name]["flops"])
            summary = {}
            for kind in ("sram", "rf", "flops"):
                bp = sum(by_group[name][kind] for name in predictor & by_group.keys())
                queued = bp + by_group["btq"][kind]
                summary[kind] = {"predictor_um2": bp, "predictor_btq_um2": queued,
                                 "predictor_btq_control_um2": queued * (1 + costs["control"]),
                                 "integrated_um2": sum(group[kind] for group in by_group.values())}
            estimates[scenario] = {"memories": by_memory, "groups": by_group, "totals": summary}
        result["layouts"][layout] = {"groups": groups, "memories": details, "area": estimates,
                                     **totals, "total_bits": sum(totals.values())}
    lanes = g["fetch"]
    result["interfaces"] = {
        "mixer_prediction_bits": {"current": 130 * lanes, "optimized": 126 + lanes},
        "decoded_lane_bits": {"current": 283, "optimized": 219},
        "issued_target_bits_per_lane": {"current": 64, "optimized": 0},
        "btq_issue_pc_bits_per_lane": {"current": 64, "optimized": 0},
        "execution_recovery_target_bits": {"current": 64, "optimized": 64},
    }
    return result
