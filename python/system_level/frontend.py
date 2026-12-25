"""Cycle-level LEN5 frontend: PC generation, staged branch prediction, instruction cache, memory
fetch completion FIFO, predecode/early correction, issue queue and branch training.

The structure follows rtl/frontend/fetch_stage.sv:

* ``pc_gen`` issues one aligned fetch block per cycle, steered in the same cycle by the zero-latency
  L0 prediction (RTL ``bpu``). A cycle with any redirect issues no fetch (RTL ``valid_o`` gating).
* ``fetch_mem_if`` forwards the request directly (request spill cell skipped) when the completion FIFO
  has a free reservation; ordered responses fill reserved slots; in drain mode a flushed slot stays
  reserved until its obsolete response returns and is discarded.
* The answer spill cell feeds predecode (``early_jump_unit``) after ``predecode_latency`` cycles. The
  final prediction is applied there, in fetch order, once predecode, direction and BTB data arrived.
* The mixer/output spill cell adds ``output_latency`` cycles before the whole bundle enters the issue
  queue, which the backend reads in the following cycle.

Each dynamic bundle carries the trace position it believes it follows. A redirect from any stage
kills all younger bundles. Wrong-path instructions are never matched against the trace by PC alone.
"""

from collections import Counter, deque
from dataclasses import dataclass, field, replace
from heapq import heappop, heappush
from math import inf
from random import Random

from .btq import BTQ
from .history import NONE, HistoryRing, append, attribute, total
from .config import UNIT_FOR, Distribution, distribution, limit
from .image import Image, Static, pc_add, sign
from .instruction import Instruction
from .metrics import Metrics
from .predictors import BTB, BTBHit, Bimodal, SharedBIM, GShare, Ports, TAGE, displacement, displacement_width, index_bits, mask, train_counter, Bypass
from .predictor_hardware import btb_score_bits, victim_bits, tag_groups, exit_ways, table_payloads, ebtb_owner_bits, history_live_bound
from .ras import RAS, Checkpoint
from .workload import Timing

STAGES = ("l0", "l1", "final")
MULTI_LEVEL = ("l1_bim", "gshare", "tage", "gshare_len5", "tage_len5")
# Decoupled LEN5 models: history from predecoded bundles, non-blocking lookups and later corrections.
DECOUPLED = ("gshare_len5", "tage_len5")


EBTB_WIDTHS = (13, 21, 24, 32, 40, 64)
TARGET_KINDS = ("branch", "jal", "jalr", "ret")


def target_storage_bits(f: dict, address_bits: int = 64) -> dict:
    """Bits in the BTBs and EBTB including replacement state and modeled read registers."""
    l0, l1 = f["l0_btb"], f["l1_btb"]
    width, depth = f["fetch_width"], l1["extended_entries"]
    result = {}
    for short in (False, True):
        label = "packed" if short else "declared"
        offsets = lambda bits: max(0, bits - 2) if short else bits

        l0_bits = l1_bits = ebtb_bits = 0
        if f["predictor"] != "ideal" and l0["enabled"]:
            entries, ways = l0["entries"], l0["ways"]
            if "unlimited" in (entries, ways):
                l0_bits = None
            else:
                slots = width if l0["organization"] == "per_bundle" else 1
                column = 2 + l0["counter_bits"] + offsets(l0["offset_bits"])
                l0_bits = entries * (1 + l0["tag_bits"] + slots * column)
                l0_bits += victim_bits(l0) * (entries // ways)
        if f["predictor"] in MULTI_LEVEL:
            sets, ways = l1["sets"], l1["ways"]
            slots = width if l1["organization"] == "per_bundle" else 1
            way_bits, slot_bits = max(1, index_bits(ways)), max(1, index_bits(slots))
            column = 2 + 2 + (0 if short and depth == 0 else 1) + offsets(l1["offset_bits"])
            if sets == "unlimited":
                l1_bits = None
            else:
                l1_bits = sets * ways * (1 + l1["tag_bits"] + slots * column)
                l1_bits += victim_bits(l1) * sets + address_bits + ways * (1 + slots * column)
                if l1["rtl_compatible"]:
                    l1_bits += 2 * (max(1, index_bits(sets)) + way_bits + slot_bits + 2 + 1) + 1
            if depth == "unlimited":
                ebtb_bits = None
            elif depth:
                owner = address_bits - 2 - index_bits(slots) - index_bits(depth)
                # Idealized non-power-of-two mappings retain the complete owner in the model.
                if depth & (depth - 1) or sets == "unlimited" or sets & (sets - 1) or depth > sets:
                    owner = address_bits - 2 - index_bits(slots)
                mode = l1.get("extended_owner", "full") if short else "full"
                payload = address_bits if not short or l1["extended_offset_bits"] == "full" else l1["extended_offset_bits"]
                owner_fields = (ebtb_owner_bits(sets, ways, slots, depth, l1["tag_bits"], mode)
                                if mode != "full" else owner + way_bits + slot_bits)
                if short and mode == "full" and f["l1_pc_mode"] == "fetch_start":
                    owner_fields += index_bits(slots)
                ebtb_bits = (depth + 1) * (owner_fields + offsets(payload) + (mode != "physical"))
        if short and f["compact_transport"]:
            first, second = table_payloads(f)
            if l0["enabled"] and l0_bits is not None:
                valid = int(l0.get("training", "counter") == "counter")
                l0_bits = entries * (valid + l0["tag_bits"] + first) + victim_bits(l0) * (entries // l0["ways"])
            single = l1["layout"] == "single"
            valid = int(l1.get("training", "counter") == "counter")
            victim = way_bits if l1["replacement"] == "fifo" else victim_bits(l1)
            l1_bits = sets * (ways * (second + l1["tag_bits"]) + valid + victim)
            l1_bits += ways + (index_bits(sets) - index_bits(depth) if depth else 0)
            l1_bits += ways * (second - (index_bits(width) + 2 + btb_score_bits(l1) if single else 0))
            if not single:
                l1_bits += 2 * (max(1, index_bits(sets)) + way_bits + slot_bits + 2) + 3
            if depth:
                omitted = index_bits(width) if single and mode == "physical" else 0
                ebtb_bits -= (depth + 1) * (omitted + 11 * l1["split_target"])
        result.update({f"l0_{label}_bits": l0_bits, f"l1_{label}_bits": l1_bits, f"ebtb_{label}_bits": ebtb_bits})
    return result


def predictor_storage_bits(f: dict, address_bits: int = 64) -> dict:
    """Modeled predictor state bits (None when a structure is unlimited); routing and SRAM overhead excluded."""
    kind = f["predictor"]
    bits: dict[str, int | None] = {}

    def table(entries, width):
        return None if entries == "unlimited" else entries * width

    targets = target_storage_bits(f, address_bits)
    if kind != "ideal" and f["l0_btb"]["enabled"]:
        bits["l0_btb"] = targets["l0_packed_bits"]
    if kind in MULTI_LEVEL:
        bits["l1_btb"] = targets["l1_packed_bits"]
        bits["ebtb"] = targets["ebtb_packed_bits"]
        if not f["l1_btb"]["rtl_compatible"] or kind in ("tage", "tage_len5"):
            bits["bim"] = table(f["bim"]["entries"], f["bim"]["counter_bits"])
    if kind in ("gshare", "len5", "gshare_len5"):
        g = f["gshare"]
        bits["gshare"] = table(g["entries"], g["counter_bits"])
        bits["gshare_bypass"] = table(g["bypass_entries"], 32 + g["counter_bits"])
    if kind in ("tage", "tage_len5"):
        t = f["tage"]
        if t.get("positive"):
            bits.pop("bim", None)
        elif t["exit_tage_hysteresis"] == 4:
            bits["bim"] = f["bim"]["entries"] * 5 // 4
        if (t.get("sequence") or {}).get("transition"):
            bits["sequence_history_flags"] = len(t["tables"])
        if t["exit_tage_bias_filter"]:
            bits["bias"] = f["l1_btb"]["sets"] * f["l1_btb"]["ways"]
        if t["exit_tage_chooser"]:
            bits["chooser"] = 4
        columns = f["fetch_width"] if t["training_policy"] else 1
        sizes = [table(x["entries"], columns * (1 + x.get("counter_bits", t["counter_bits"])) +
                       columns // group * (x["tag_bits"] + x.get("useful_bits", t["useful_bits"])))
                 for x, group in zip(t["tables"], tag_groups(t))]
        if t["record_mode"] == "two":
            sizes = [table(x["entries"], x["tag_bits"] + 2 + 2 * (1 + 2 + 3)) for x in t["tables"]]
        elif t["single_table"]:
            sizes = [table(x["entries"], ways * (x["tag_bits"] + (columns - 1).bit_length() + 6))
                     for x, ways in zip(t["tables"], exit_ways(t), strict=True)]
        bits["tage"] = None if None in sizes else sum(sizes)
        training = t.get("training") or {}
        if training.get("exception") == "adaptive":
            bits["suffix_preference"] = 4
        if t["training_policy"] == "btq_broadcast" or training.get("visibility", "snapshot") != "snapshot":
            bits["tage_bypass"] = 0
        elif t["record_mode"] in ("exit_packed", "slot_packed"):
            depth = t["training_buffer_depth"] or 2
            bits["tage_bypass"] = sum(depth * (max(1, index_bits(x["entries"])) + index_bits(ways)
                                                + x["tag_bits"] + 10) + index_bits(depth)
                                      for x, ways in zip(t["tables"], exit_ways(t), strict=True))
        elif t["training_policy"]:
            depth = t["training_buffer_depth"] or 2
            bits["tage_bypass"] = depth * sum(48 + x["tag_bits"] + t["counter_bits"] + t["useful_bits"]
                                              for x in t["tables"])
        else:
            bits["tage_bypass"] = table(t["bypass_entries"], 48 + t["counter_bits"] + t["useful_bits"])
    if f["ras"]["enabled"] and not f["ras"]["perfect"]:
        depth = f["ras"]["depth"]
        generation = 1 + (0 if depth == "unlimited" else max(1, (depth - 1).bit_length()) + 1)
        bits["ras"] = table(depth, address_bits + 1 + generation)
    bits["total"] = None if None in bits.values() else sum(bits.values())
    return bits


def indirect_btb_target(hit: BTBHit | None) -> int | None:
    return hit.target if hit is not None and hit.cfi in ("jalr", "jump") and hit.taken and hit.target % 4 == 0 else None


def actual_direction(item: Static, instruction: Instruction) -> bool:
    if item.cfi != "branch":
        return item.cfi is not None
    if instruction.taken is not None:
        return instruction.taken
    return instruction.next_pc is not None and instruction.next_pc != ((item.fallthrough) & mask(64))


def forward_branch(item: Static) -> bool:
    """The branch displacement sign is available from predecode and from the BTQ target."""
    return (item.target - item.pc) & (1 << 63) == 0


def training_target(item: Static, instruction: Instruction) -> int | None:
    """Use decoded direct targets, or a successor known to be the taken destination."""
    if item.cfi in ("branch", "jal") and (item.instruction.encoding is not None or
                                               item.instruction.static_target is not None):
        return item.target & mask(64)
    target = instruction.next_pc
    if item.cfi == "branch" and instruction.taken is not True and target == ((item.fallthrough) & mask(64)):
        return None
    return target


def memory_latency(spec: dict, rng: Random, dram: Distribution, queue: Distribution) -> tuple[str, int]:
    """Shared L1/L2/LLC/DRAM sampling for the data and instruction caches."""
    cycles = 0
    for level in ("l1", "l2", "llc"):
        cycles += spec[level]["latency"]
        if rng.random() >= spec[level]["miss_probability"]:
            break
    else:
        level = "dram"
        cycles += dram.sample(rng)
    return level, cycles + queue.sample(rng)


@dataclass(slots=True)
class Pred:
    kind: str                # branch | jal | jalr
    taken: bool
    target: int | None
    source: str = ""


@dataclass(slots=True)
class Fetched:
    """One instruction leaving the frontend, with everything needed for recovery and training."""
    static: Static
    index: int | None        # Correct-path trace index; None on the wrong path
    mispredict: bool         # Final prediction misses the resolved direction or taken target
    bundle: int              # Dynamic fetch-bundle sequence (coalescing key)
    taken: bool
    target: int | None
    history: int             # Speculative global history before this instruction
    ras: object              # RAS checkpoint after this instruction's action (before for exploratory PC-generation RAS)
    action: str              # RAS action applied for this instruction
    meta: dict               # Saved predictor metadata for training
    predicted: int           # Cycle of the final prediction
    wrong: tuple | None = None   # Synthesized (instruction, timing) once a wrong-path entry is dispatched
    slot: int = 0                # Slot in the fetch bundle
    source: object = None        # Owning Bundle (decoupled models)
    history_ptr: int | None = None
    hbits: tuple = NONE          # History contribution attributed to this instruction (decoupled models)


@dataclass(slots=True)
class Bundle:
    seq: int
    pc: int
    created: int
    slots: list
    trace: int | None        # Trace position of the first slot when the bundle is on the correct path
    preds: list = field(default_factory=list)
    stage_preds: dict = field(default_factory=dict)
    hits: dict = field(default_factory=dict)
    l1_read: tuple | None = None
    alternate: tuple | None = None  # lane, source, target at steering
    extended_misses: set[int] = field(default_factory=set)
    terminal: int | None = None    # Final delivered prefix can end at an untaken/unpredicted CFI.
    exit: int | None = None
    next_pc: int = 0
    timers: list = field(default_factory=list)
    alive: bool = True
    arrived: bool = False
    due: int = 0
    entered: int = 0
    final_time: int = 0
    lookup: dict | None = None
    lookup_history: int = 0
    sc_local: int | None = None
    sc_ahead: tuple | None = None
    history_ptr: int | None = None
    done: bool = False
    fetched: list = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    ras_checkpoints: list | None = None   # Per-slot RAS state before each slot's action (pcgen access)
    ras_actions: list | None = None
    ras_reads: list | None = None
    # Decoupled history-dependent prediction (gshare_len5 / tage_len5)
    hist_in: int | None = None    # Speculative history before this bundle, from predecoded older bundles
    bits: tuple = NONE            # This bundle's history contribution
    hdp: dict | None = None       # Latest valid GShare/TAGE response: pc -> (taken, metadata)
    hdp_hist: int | None = None   # History that response used
    hdp_cycle: int | None = None
    inflight: tuple | None = None  # (generation, history) of the outstanding lookup
    gen: int = 0                  # Incremented when outstanding and completed lookups become invalid
    final_pending: bool = False   # Finalized with early directions; GShare/TAGE result still required
    iq_cycle: int | None = None
    final_checkpoints: list | None = None
    final_actions: list | None = None


class ICache:
    """Instruction memory with ordered responses, shared by all hardware threads."""

    def __init__(self, spec: dict, seed: int, stats: Metrics):
        self.spec = spec
        self.rng = Random(f"{seed}:icache")
        self.dram = distribution(spec["dram_latency"])
        self.queue = distribution(spec["queue_delay"], minimum=0)
        self.outstanding: dict[int, deque] = {}
        self.last_due: dict[int, int] = {}
        self.count = 0
        self.cycle = -1
        self.requests = self.responses = 0
        self.stats = stats

    def roll(self, cycle: int) -> None:
        if cycle != self.cycle:
            self.cycle, self.requests, self.responses = cycle, 0, 0

    def can_request(self, cycle: int) -> str:
        self.roll(cycle)
        if self.requests >= limit(self.spec["request_width"]):
            return "icache_request_width"
        if self.count >= limit(self.spec["max_outstanding"]):
            return "icache_outstanding"
        return ""

    def request(self, bundle: Bundle, thread: int, cycle: int, stats: Metrics) -> None:
        level, latency = ("l1", self.spec["l1"]["latency"]) if self.spec["perfect"] else \
            memory_latency(self.spec, self.rng, self.dram, self.queue)
        # The memory contract returns instruction responses in request order.
        bundle.due = max(cycle + latency, self.last_due.get(thread, 0))
        self.last_due[thread] = bundle.due
        self.outstanding.setdefault(thread, deque()).append(bundle)
        self.count += 1
        self.requests += 1
        stats.histograms["icache_outcomes"][level] += 1
        stats.counts["icache_requests"] += 1
        stats.counts["icache_hits" if level == "l1" else "icache_misses"] += 1
        if bundle.trace is None:
            stats.counts["icache_wrong_path_requests"] += 1

    def deliver(self, thread: int, cycle: int, stats: Metrics) -> None:
        self.roll(cycle)
        queue = self.outstanding.get(thread)
        while queue and queue[0].due <= cycle and self.responses < limit(self.spec["response_width"]):
            bundle = queue.popleft()
            bundle.arrived = True
            stats.event(cycle, "fe_memory_response", bundle=bundle.seq, pc=bundle.pc, alive=bundle.alive)
            self.count -= 1
            self.responses += 1
            stats.samples["icache_response_wait"].add(cycle - bundle.due)


class PredictorSet:
    """Branch prediction tables enabled by ``frontend.predictor``; shared or per thread."""

    def __init__(self, f: dict, seed: int, tag: str):
        rng = Random(f"{seed}:predictors:{tag}")
        kind = f["predictor"]
        granule, block = f["instruction_bytes"], f["fetch_width"] * f["instruction_bytes"]
        self.kind = kind
        self.ideal = kind == "ideal"
        self.len5 = kind == "len5"
        l0 = f["l0_btb"]
        self.l0 = None
        if l0["enabled"] and not self.ideal:
            sets = "unlimited" if l0["entries"] == "unlimited" else l0["entries"] // l0["ways"]
            self.l0 = BTB(l0, sets=sets, ways=l0["ways"], granule=granule, block_bytes=block, rng=rng,
                          counter_bits=l0["counter_bits"], pc_mode=f["l0_pc_mode"])
        multi = kind in MULTI_LEVEL
        # Compact l1_bim uses the L0/L1 counters and the same LEN5 predecode path.
        self.decoupled = kind in DECOUPLED or (kind == "l1_bim" and f["compact_transport"])
        l1 = f["l1_btb"]
        self.l1 = BTB(l1, sets=l1["sets"], ways=l1["ways"], granule=granule, block_bytes=block, rng=rng,
                      extended=l1["extended_entries"], level_one=True, pc_mode=f["l1_pc_mode"]) if multi else None
        if self.l1:
            self.l1.bias_filter = f["tage"]["exit_tage_bias_filter"]
        self.l1_ports = Ports(l1) if multi else None
        self.bim = Bimodal(f["bim"], granule) if multi and not l1["rtl_compatible"] else None
        rtl_gshare = kind == "gshare_len5" and l1["rtl_compatible"]
        self.gshare = (GShare(f["gshare"], granule, block, f["fetch_width"], rtl=rtl_gshare)
                       if kind in ("gshare", "len5", "gshare_len5") else None)
        self.tage = (TAGE(f["tage"], granule, rng, f["fetch_width"], pc_mode=f["tage_pc_mode"])
                     if kind in ("tage", "tage_len5") else None)
        strict = self.tage and self.tage.positive
        self.tage_base = Bimodal(f["bim"], granule) if self.tage and not strict and self.bim is None else None
        self.tage_base_bypass = None
        if self.tage_base and self.tage.rtl_compatible:
            if f["tage"]["exit_tage_hysteresis"] == 4:
                self.tage_base.table = SharedBIM(f["bim"]["entries"], f["fetch_width"])
            self.tage_base.table.initial = self.tage_base.table.mid
            if not self.tage.live_base:
                depth = 8 if self.tage.rules.get("base") == "fifo8" else 2
                self.tage_base_bypass = Bypass(depth, refresh_on_hit=False)
        self.direction = self.tage or (self.gshare if kind in ("gshare", "gshare_len5") else None)
        spec = f["tage"] if self.tage else f["gshare"]
        self.direction_latency = spec["latency"] + (spec.get("corrector") or {}).get("extra_cycle", 0)
        self.scrub_rows = (f["bim"]["entries"] // f["fetch_width"] if self.tage and self.tage.rtl_compatible else
                           f["gshare"]["entries"] // f["fetch_width"] if rtl_gshare else 0)
        if strict:
            self.scrub_rows = max(bank["entries"] for bank in self.tage.tables)
        self.direction_start = spec["start"]
        self.history_length = max([f["gshare"]["history_length"] if self.gshare else 1] +
                                  [t["history_length"] for t in f["tage"]["tables"]] * bool(self.tage))

    def tables(self) -> dict:
        """Trainable arrays and their SRAM write ports (L0 is register based)."""
        result = {}
        if self.l1 is not None:
            result["l1_btb"] = self.l1_ports
        if base := self.bim or self.tage_base:
            result["bim"] = base.ports
        if self.gshare is not None and not self.len5:
            result["gshare"] = self.gshare.ports
        if self.tage is not None:
            result["tage"] = self.tage.ports
        return result


class Shared:
    """Core-wide frontend resources: instruction cache, shared predictors and training bandwidth."""

    def __init__(self, config: dict, seed: int, stats: Metrics):
        f = config["frontend"]
        self.icache = ICache(f["icache"], seed, stats)
        self.predictors = PredictorSet(f, seed, "shared") if f["smt_predictors"] == "shared" else None
        self.training_cycle = -1
        self.training_used = 0
        self.seed = seed


class Frontend:
    def __init__(self, config: dict, program: list[Instruction], thread_id: int, stats: Metrics,
                 shared: Shared, seed: int, elf: str | None = None):
        f = self.f = config["frontend"]
        self.config = config
        self.program = program
        self.thread_id = thread_id
        self.stats = stats
        self.shared = shared
        self.predictors = shared.predictors or PredictorSet(f, seed, f"thread{thread_id}")
        self.rtl_compatible = self.predictors.decoupled and f["l1_btb"]["rtl_compatible"]
        self.image = Image(program, elf, require_control_encoding=self.rtl_compatible)
        self.width = f["fetch_width"]
        self.block_bytes = self.width * f["instruction_bytes"]
        self.wrong_path = f["wrong_path"]
        self.fifo_depth = limit(f["memory_fifo"]["depth"])
        self.drain = f["memory_fifo"]["drain_on_flush"]
        self.stage_capacity = limit(f["pipeline"]["stage_capacity"])
        self.iq_capacity = limit(f["issue_queue"]["capacity"])
        self.enqueue_width = limit(f["issue_queue"]["enqueue_width"])
        self.pcgen_ras = f["ras"]["enabled"] and f["ras"]["access_stage"] == "pcgen"
        self.ras = RAS(f["ras"]["depth"], stats.counts) if f["ras"]["enabled"] else None
        self.invalidate = f["ras"]["recovery"]["invalidate_corrupted_entries"]
        width = f["btq"]["allocation_width"]
        self.btq_width = limit(width) if width is not None else (
            limit(config["execution"]["units"]["branch"]["rs_issue_width"]) if f["l1_btb"]["rtl_compatible"] else inf)
        self.btq = BTQ(f["btq"]["capacity"], stats, self.predictors.tage)
        self.live_learner = None
        self.reread_cycle = None
        self.reread_wait = 0
        if self.predictors.tage and self.predictors.tage.fresh:
            from .sc_live import LiveLearner
            self.live_learner = LiveLearner(self.predictors.tage)
        self.rng = Random(f"{seed}:wrong-path:{thread_id}")
        self.units = {name: distribution(unit["latency"], minimum=0)
                      for name, unit in config["execution"]["units"].items()}
        memory = config["memory"]
        self.dram = distribution(memory["dram_latency"])
        self.queue_delay = distribution(memory["queue_delay"], minimum=0)
        self.store_latency = distribution(memory["store_latency"])
        self.enabled_units = {name for name, unit in config["execution"]["units"].items() if unit["count"]}
        self.history = 0
        hw = f["hardware"]
        history_length = max(hw["history_bits"], self.predictors.history_length)
        bound = history_live_bound(config)
        capacity = None
        if self.rtl_compatible and bound is not None:
            minimum = history_length + bound
            capacity = hw["history_capacity"] or 1 << (minimum - 1).bit_length()
            if capacity < minimum:
                raise ValueError(f"frontend.hardware.history_capacity must be at least {minimum}")
        self.ring = HistoryRing(capacity, self.predictors.history_length) if capacity else None
        if not self.ring and self.predictors.tage and self.predictors.tage.visibility in ("minimal", "all", "reselect"):
            raise ValueError("ring-based live training requires bounded queues and history")
        if not self.ring and self.predictors.tage and self.predictors.tage.sc and self.predictors.tage.sc.reindex:
            raise ValueError("SC address reconstruction requires a bounded history ring")
        self.confirmed_ptr = 0
        self.history_mask = mask(self.predictors.history_length)
        self.seq = 0
        self.private_addresses = 0
        self.fifo: deque[Bundle] = deque()  # Completion FIFO reservations, alive or draining
        self.recovery: tuple | None = None
        self.decoupled = self.predictors.decoupled
        self.history_mode = f["history"]["update"]
        self.hdp_queue: deque = deque()     # Outstanding GShare/TAGE lookups, in issue order
        self.rewalk: deque[Bundle] = deque()  # Finalized bundles whose incoming history is regenerated
        self.lookup_waiting: list[Bundle] = []  # Finalized bundles that need a (re)lookup, oldest first
        self.confirmed = 0                  # Architecturally confirmed global history
        self.confirm_heap: list = []        # Committed control instructions, released in program order
        self.restart()

    # ------------------------------------------------------------------ state

    def restart(self) -> None:
        """Start, or restart for an SMT replay iteration, fetch at the first trace instruction."""
        self.pc = self.program[0].pc
        self.trace: int | None = 0
        self.bundles: list[Bundle] = []      # Alive bundles before the issue queue, oldest first
        for bundle in self.fifo:
            bundle.alive = False
        self.predecode: deque[Bundle] = deque()
        self.output: deque[Bundle] = deque()
        self.iq: deque[Fetched] = deque()
        self.redirected = -1
        self.recovered_at: int | None = None
        self.awaiting_issue: int | None = None
        if self.decoupled:
            self.hdp_queue.clear()
            self.rewalk.clear()
            self.lookup_waiting = []
            if self.ring is not None:
                self.ring.next = self.confirmed_ptr
            self.history = self.confirmed  # A replay restarts after the previous iteration fully committed.
        # Entries released this cycle become allocatable next cycle (registered RTL pointers/valid bits).
        self.released = {"fifo": (-1, 0), "iq": (-1, 0)}

    def release(self, name: str, cycle: int, count: int = 1) -> None:
        when, freed = self.released[name]
        self.released[name] = (cycle, (freed if when == cycle else 0) + count)

    def busy(self, name: str, cycle: int, occupied: int) -> int:
        when, freed = self.released[name]
        return occupied + (freed if when == cycle else 0)

    @property
    def halted(self) -> bool:
        return self.trace is not None and self.trace >= len(self.program)

    # ------------------------------------------------------------------ backend interface

    def peek(self) -> Fetched | None:
        return self.iq[0] if self.iq and not self.prediction_pending() else None

    def prediction_pending(self) -> bool:
        """The IQ head belongs to a bundle whose GShare/TAGE direction is not final: dispatch waits."""
        return bool(self.iq) and self.iq[0].source is not None and self.iq[0].source.final_pending

    def pop(self, cycle: int) -> Fetched:
        item = self.iq.popleft()
        self.release("iq", cycle)
        if item.index is not None and self.awaiting_issue is not None:
            self.stats.samples["recovery_to_first_correct_issue"].add(cycle - self.awaiting_issue)
            self.stats.histograms["recovery_to_first_correct_issue"][cycle - self.awaiting_issue] += 1
            self.awaiting_issue = None
        return item

    def wrong_path_instruction(self, item: Fetched) -> tuple[Instruction, Timing]:
        if item.wrong is None:
            item.wrong = self.synthesize(item)
        return item.wrong

    def synthesize(self, item: Fetched) -> tuple[Instruction, Timing]:
        """Instruction and timing for a wrong-path instruction (documented approximation).

        Operands come from the static encoding. Memory operations reuse the last correct-path address
        observed at the same PC, otherwise a private non-aliasing address. Execution and memory
        latencies are drawn from the configured distributions. Wrong-path control never mispredicts,
        because its actual outcome is unknown; it is squashed with the older mispredicted branch.
        """
        insn = item.static.instruction
        if UNIT_FOR[insn.kind] not in self.enabled_units:
            insn = Instruction("alu", pc=insn.pc, encoding=insn.encoding)
        address = None
        if insn.kind in ("load", "store"):
            address = self.image.addresses.get(insn.pc)
            if address is None:
                self.private_addresses += 1
                address = (1 << 62) + 64 * self.private_addresses
        insn = replace(insn, address=address, size=insn.size or (8 if address is not None else 0))
        level, cycles = "", 0
        if insn.kind == "load":
            level, cycles = memory_latency(self.config["memory"], self.rng, self.dram, self.queue_delay)
        elif insn.kind == "store":
            cycles = self.store_latency.sample(self.rng) + self.queue_delay.sample(self.rng)
        return insn, Timing(self.units[UNIT_FOR[insn.kind]].sample(self.rng), level, cycles, False, 0)

    def schedule_recovery(self, branch, cycle: int, history: int | None = None) -> None:
        """Backend misprediction detection: flush and redirect after the RTL redirect delay.

        ``history`` is the recovery history generated by the basic-block backend, sent with the redirect.
        """
        if self.recovery is None or branch.uid < self.recovery[0].uid:
            self.recovery = (branch, cycle + self.f["redirect_delay"], cycle, history)

    def apply_recovery(self, cycle: int) -> None:
        if self.recovery is None or self.recovery[1] > cycle:
            return
        branch, _, detected, history = self.recovery
        self.recovery = None
        item = branch.fetch
        insn = self.program[branch.index]
        actual = insn.next_pc if insn.next_pc is not None else item.static.fallthrough
        taken = actual_direction(item.static, insn)
        for bundle in self.bundles:
            self.kill(bundle, cycle)
        self.bundles.clear()
        self.predecode.clear()
        self.output.clear()
        self.stats.counts["iq_flushed_instructions"] += len(self.iq)
        if self.decoupled:
            for queued in self.iq:
                queued.source.alive = False
            self.hdp_queue.clear()
            self.rewalk.clear()
            self.lookup_waiting = []
        self.iq.clear()
        # Speculative history: the branch's own checkpoint plus its actual outcome.
        if self.decoupled:
            recovered = append(item.history, self.corrected_bits(item, taken), self.predictors.history_length)
            # The basic-block backend sends the history it rebuilt from its own block checkpoints.
            assert history is None or history == recovered, "block recovery history differs from the branch checkpoint"
            self.history = recovered if history is None else history
        else:
            self.history = item.history
            if item.static.cfi == "branch":
                self.history = ((self.history << 1) | taken) & self.history_mask
        if self.ring is not None and item.history_ptr is not None:
            self.ring_check("recovery", item.history_ptr, item.history)
            self.ring.next = item.history_ptr + self.corrected_bits(item, taken)[0]
            self.ring_check("restored", self.ring.next, self.history)
        if self.ras is not None:
            self.ras.restore(item.ras, self.invalidate)
            if self.pcgen_ras:
                self.ras.apply(item.action, item.static.fallthrough)
        self.pc = actual
        self.trace = branch.index + 1
        self.redirected = cycle
        self.recovered_at = self.awaiting_issue = cycle
        self.stats.counts["fe_redirects:backend"] += 1
        self.stats.samples["branch_resolution_to_recovery"].add(cycle - detected)
        self.stats.histograms["fe_redirect_latency:backend"][cycle - detected] += 1

    def kill(self, bundle: Bundle, cycle: int) -> None:
        bundle.alive = False
        self.stats.counts["fe_bundles_killed"] += 1
        if not self.drain and not bundle.arrived and bundle in self.fifo:
            # Cancel mode frees the reservation; memory still returns, and discards, the response.
            self.fifo.remove(bundle)
            self.release("fifo", cycle)

    # ------------------------------------------------------------------ prediction stages

    def slots(self, pc: int) -> list[Static]:
        end = pc - pc % self.block_bytes + self.block_bytes
        result = []
        while pc < end:
            item = self.image.at(pc_add(pc, 0))
            result.append(item)
            pc += item.size
        return result

    def oracle(self, bundle: Bundle) -> list:
        preds, index = [], bundle.trace
        for item in bundle.slots:
            if index is None or index >= len(self.program):
                preds.append(None)
                continue
            actual = self.program[index].next_pc
            taken = actual is not None and actual != item.fallthrough
            preds.append(Pred(item.cfi or "jal", True, actual, "ideal") if taken else None)
            index = None if taken else index + 1
        return preds

    def l0_stage(self, bundle: Bundle) -> list:
        p = self.predictors
        if p.ideal:
            return self.oracle(bundle)
        preds = []
        if p.l0 is None:
            bundle.hits["l0"] = [None] * len(bundle.slots)
            return bundle.hits["l0"]
        hits, _ = p.l0.predict_bundle((item.pc for item in bundle.slots), self.stats.counts, fetch_pc=bundle.pc)
        bundle.hits["l0"] = hits
        for item, hit in zip(bundle.slots, hits):
            if hit is None:
                preds.append(None)
                continue
            kind, target, taken = hit[:3]
            if p.len5:
                # RTL bpu: BTB hit qualified by the gshare counter in the PC cycle.
                taken, meta = p.gshare.predict(item.pc, 0)
                bundle.meta.setdefault(item.pc, {})["gshare"] = meta
            preds.append(Pred(kind, taken, target, "l0"))
        return preds

    def l1_stage(self, bundle: Bundle, cycle: int) -> list:
        p = self.predictors
        preds = [replace(pred) if pred is not None else None for pred in bundle.preds]
        hits, extended_misses = bundle.l1_read or p.l1.predict_bundle(
            (item.pc for item in bundle.slots), self.stats.counts, cycle, fetch_pc=bundle.pc)
        bundle.l1_read = None
        bundle.hits["l1"] = hits
        bundle.extended_misses = extended_misses
        for i, (item, hit) in enumerate(zip(bundle.slots, hits)):
            pred = preds[i]
            if hit is not None:
                bundle.meta.setdefault(item.pc, {})["l1_btb"] = hit
                kind, target, taken = hit[:3]
                # A valid early RAS target is never replaced by a later BTB response.
                keep = pred is not None and pred.source == "ras" and kind in ("ret", "coroutine")
                pred = preds[i] = Pred(kind, taken, pred.target if keep else target, "ras" if keep else "l1")
            elif item.pc in extended_misses and pred is not None and pred.source == "l0" and pred.taken:
                self.stats.counts["ebtb_l0_fallback_candidates"] += 1
            if p.bim is not None and pred is not None and pred.kind == "branch":
                pred.taken, meta = p.bim.predict(item.pc)
                bundle.meta.setdefault(item.pc, {})["bim"] = meta
        if self.f["compact_transport"]:
            # Select before the early taken mask. Full hit vectors remain for
            # diagnostics and direction snapshots, never as a second alternate.
            for lane, (primary, fallback) in enumerate(zip(hits, bundle.hits.get("l0", [None] * len(hits)))):
                hit = primary if primary and primary.cfi in ("jalr", "jump") else fallback
                if indirect_btb_target(hit) is not None:
                    bundle.alternate = (lane, "l1" if hit is primary else "l0", hit.target)
                    break
        return preds

    def choose_exit(self, bundle: Bundle, preds: list, *, final: bool = True) -> tuple[int | None, int]:
        for i, pred in enumerate(preds):
            if pred is not None and pred.taken and pred.target is not None:
                return i, pred.target
            if final and bundle.terminal == i:
                return None, bundle.slots[i].fallthrough
        last = bundle.slots[-1]
        return None, last.fallthrough

    def walk(self, bundle: Bundle) -> tuple[list, int | None]:
        """Trace positions and misprediction flags of the instructions the bundle delivers."""
        index, result = bundle.trace, []
        end = self.delivered(bundle)
        for i, item in enumerate(bundle.slots[:end]):
            if index is not None and index >= len(self.program):
                break  # End of the trace: no correct-path instruction exists past this point.
            if index is None:
                result.append((None, False))
                continue
            insn = self.program[index]
            assert insn.pc == item.pc, f"trace PC {insn.pc:#x} differs from fetched PC {item.pc:#x}"
            predicted = bundle.next_pc if i == bundle.exit else item.fallthrough
            wrong_path = insn.next_pc is not None and predicted != insn.next_pc
            wrong = wrong_path
            if item.cfi is not None and insn.next_pc is not None and (self.rtl_compatible or item.cfi == "branch"):
                direction = actual_direction(item, insn)
                predicted_taken = i == bundle.exit
                wrong = predicted_taken != direction or (predicted_taken and predicted != insn.next_pc)
            result.append((index, wrong))
            index = None if wrong_path else index + 1
        return result, index

    def early_ras(self, bundle: Bundle) -> None:
        """Early RAS access: read and update with call/return types from L0/L1 metadata."""
        if bundle.ras_checkpoints is None:
            bundle.ras_checkpoints = []
        else:
            self.ras.restore(bundle.ras_checkpoints[0], self.invalidate)
            bundle.ras_checkpoints = []
        actions, reads = [], []
        end = self.delivered(bundle)
        for i, item in enumerate(bundle.slots):
            bundle.ras_checkpoints.append(self.ras.checkpoint())
            pred = bundle.preds[i] if i < end else None
            action = {"call": "push", "ret": "pop", "coroutine": "pop_push"}.get(pred.kind if pred else "", "none")
            reads.append(self.ras.top() if action in ("pop", "pop_push") else None)
            actions.append(action)
            if action != "none":
                self.ras.apply(action, item.fallthrough)
        bundle.ras_actions, bundle.ras_reads = actions, reads

    def steer(self, bundle: Bundle, preds: list, stage: str, cycle: int) -> None:
        """Adopt a stage prediction; redirect when the followed exit or target changes."""
        old = (bundle.exit, bundle.next_pc)
        bundle.preds = preds
        bundle.stage_preds[stage] = preds
        if self.pcgen_ras:
            for i, pred in enumerate(preds):
                read = bundle.ras_reads[i] if bundle.ras_reads else None
                if pred is not None and pred.kind in ("ret", "coroutine"):
                    if read is None:
                        read = self.ras.top()  # First classification as a return at this stage.
                    if read[0] is not None:
                        pred.target, pred.source = read[0], "ras"
        bundle.exit, bundle.next_pc = self.choose_exit(bundle, preds, final=False)
        if stage == "l1" and bundle.exit is not None:
            lane = bundle.exit
            hit = bundle.hits["l1"][lane]
            pred = preds[lane]
            if pred.source == "l1" and hit is not None and hit.extended:
                self.stats.counts["ebtb_early_selected"] += 1
                self.stats.counts["ebtb_early_selected_alias"] += hit.source_alias
            elif pred.source == "l0" and bundle.slots[lane].pc in bundle.extended_misses:
                self.stats.counts["ebtb_l0_fallbacks"] += 1
        if bundle.created == cycle:
            if self.pcgen_ras:
                self.early_ras(bundle)
            self.pc = bundle.next_pc
            self.trace = self.walk(bundle)[1]
        elif bundle.next_pc != old[1] or (not self.rtl_compatible and bundle.exit != old[0]):
            self.redirect(bundle, stage, cycle)
        elif self.f["compact_transport"] and bundle.exit != old[0]:
            self.rebind_trace(bundle)

    def rebind_trace(self, bundle: Bundle) -> None:
        """An equal successor can still change the number of consumed trace PCs."""
        index = self.walk(bundle)[1]
        for younger in self.bundles:
            if younger.seq > bundle.seq:
                assert not younger.done
                younger.trace = index
                index = self.walk(younger)[1]
        self.trace = index

    def redirect(self, bundle: Bundle, source: str, cycle: int) -> None:
        for other in self.bundles:
            if other.seq > bundle.seq:
                self.kill(other, cycle)
        self.bundles = [b for b in self.bundles if b.alive]
        self.predecode = deque(b for b in self.predecode if b.alive)
        self.output = deque(b for b in self.output if b.alive)
        if self.pcgen_ras and not bundle.done:
            self.early_ras(bundle)  # Undo younger speculative RAS operations; re-apply this bundle's.
        self.pc = bundle.next_pc
        self.trace = self.walk(bundle)[1]
        self.redirected = cycle
        self.stats.counts["fe_redirects:" + source] += 1
        self.stats.samples["fe_redirect_latency:" + source].add(cycle - bundle.created)
        self.stats.histograms["fe_redirect_latency:" + source][cycle - bundle.created] += 1

    def action(self, item: Static) -> str:
        if not self.predictors.len5:
            return item.action
        # LEN5 early-jump unit: only `jal x1` pushes and only the canonical `jalr x0, 0(x1)` pops.
        if item.cfi == "jal" and item.instruction.raw_rd == 1:
            return "push"
        return "pop" if item.instruction.encoding == 0x00008067 else "none"

    def rank_conditionals(self, bundle: Bundle) -> int | None:
        """Rank the local choices before cutting the prefix. Lane order breaks ties."""
        tage = self.predictors.tage
        policy = tage.spec["exit_policy"]
        candidates = []
        active = False
        for lane, item in enumerate(bundle.slots):
            if item.instruction.fetch_fault or item.cfi in ("jal", "jalr"):
                break
            if item.cfi != "branch" or item.pc not in bundle.lookup:
                continue
            active = True
            local, info = bundle.lookup[item.pc]
            if not local:
                continue
            meta = info["tage"]
            source = meta["source"]
            rank = 0
            if policy == "longest" and source is not None:
                rank = tage.tables[source]["history_length"]
            elif policy == "confidence":
                rank = meta["confidence"]
            candidates.append((lane, rank))
        counts = self.stats.counts
        counts["vb_decisions"] += active
        counts["vb_multiple_taken"] += len(candidates) > 1
        if not candidates:
            return None
        winner = max(candidates, key=lambda candidate: candidate[1])[0]
        counts["vb_speculative_overrides"] += sum(i < winner for i, _ in candidates)
        return winner

    def final_stage(self, bundle: Bundle) -> tuple[list, list, list]:
        """Predecode with the final direction, target and RAS information.

        Returns the slot predictions, the RAS actions and the per-slot RAS checkpoints.
        """
        p = self.predictors
        lookup = bundle.lookup or {}
        preds, actions, checkpoints = [], [], []
        index = bundle.trace
        bundle.terminal = None
        winner = None
        if lookup and p.tage and p.tage.single and not p.tage.exit:
            winner = self.rank_conditionals(bundle)
        for i, item in enumerate(bundle.slots):
            prior = bundle.preds[i] if i < len(bundle.preds) else None
            actual = self.program[index].next_pc if index is not None and index < len(self.program) else None
            if p.ideal:
                pred = self.oracle(bundle)[i]
            elif item.cfi == "branch":
                if p.len5:
                    pred = prior if prior is not None and prior.kind == "branch" else None
                elif p.tage and p.tage.positive and item.pc not in lookup:
                    # Even during scrub, a conditional needs a positive proposal.
                    pred = Pred("branch", False, item.target, "final")
                elif p.decoupled and item.pc not in lookup:
                    # Early direction: the BTB/BIM prediction, or the BIM entry read with L1 for a branch
                    # that predecode found but neither BTB knew.
                    l0 = bundle.hits.get("l0")
                    fallback = l0[i] if l0 is not None else None
                    taken = (prior.taken if prior is not None and prior.kind == "branch" else
                             fallback.taken if fallback is not None and fallback.cfi == "branch" else
                             p.bim.predict(item.pc)[0] if p.bim is not None else False)
                    pred = Pred("branch", taken, item.target, "final")
                else:
                    taken = lookup[item.pc][0] if item.pc in lookup else None
                    if taken is None and p.bim is not None:
                        taken = p.bim.predict(item.pc)[0]
                    if taken is None:
                        taken = prior is not None and prior.kind == "branch" and prior.taken
                    # Leave lookup metadata local for allocation and U. Only the effective
                    # direction drives the prefix, speculative history and recovery.
                    if winner is not None and i < winner:
                        taken = False
                    pred = Pred("branch", taken, item.target, "final")
            elif item.cfi == "jal":
                pred = Pred("jal", True, item.target, "final") if item.target % 4 == 0 else None
            elif item.cfi == "jalr":
                pred = self.indirect(bundle, i, item, prior, actual)
            else:
                pred = None  # Predecode removes predictions on non-control slots (aliasing).
            exit_candidate = item.instruction.fetch_fault or item.cfi in ("jal", "jalr") or (pred is not None and pred.taken)
            bad_direct = item.cfi in ("branch", "jal") and item.target is not None and item.target % 4
            if self.rtl_compatible and bad_direct:
                pred = None
            action = self.action(item) if item.cfi and not (self.rtl_compatible and bad_direct) else "none"
            if self.ras is not None and not self.pcgen_ras:
                self.ras.apply(action, item.fallthrough)
                checkpoints.append(self.ras.checkpoint())
            else:
                checkpoints.append(None)
            preds.append(pred)
            actions.append(action)
            if index is not None:
                index = index + 1 if actual in (None, item.fallthrough) else None
            if item.instruction.fetch_fault or (self.rtl_compatible and exit_candidate):
                bundle.terminal = i
                break
            if pred is not None and pred.taken and pred.target is not None:
                break
        preds.extend([None] * (len(bundle.slots) - len(preds)))
        return preds, actions, checkpoints

    def indirect(self, bundle: Bundle, i: int, item: Static, prior: Pred | None, actual: int | None) -> Pred | None:
        """Return target priority: valid RAS top > L1 BTB > L0 BTB > unresolved (fall through).

        Only BTB data that has already arrived for this bundle is used. The LEN5 preset corrects only
        canonical returns from its RAS and otherwise keeps the PC-cycle BTB prediction.
        """
        p, stats = self.predictors, self.stats.counts
        returning = self.action(item) in ("pop", "pop_push")
        on_path = actual is not None
        if p.len5:
            l1_target = None
            l0_target = prior.target if prior is not None and prior.taken else None
        else:
            l1 = bundle.hits.get("l1", [None] * len(bundle.slots))[i]
            l0 = bundle.hits.get("l0", [None] * len(bundle.slots))[i]
            if self.f["compact_transport"]:
                candidate = bundle.alternate
                l1_target = l0_target = None
                if candidate and candidate[0] == i:
                    if candidate[1] == "l1":
                        l1_target = candidate[2]
                    else:
                        l0_target = candidate[2]
                elif bundle.exit == i and prior and prior.taken:
                    if prior.source == "l1" and indirect_btb_target(l1) is not None:
                        l1_target = bundle.next_pc
                    elif prior.source == "l0" and indirect_btb_target(l0) is not None:
                        l0_target = bundle.next_pc
            else:
                l1_target = indirect_btb_target(l1)
                l0_target = indirect_btb_target(l0)
        btb = l1_target if l1_target is not None else l0_target
        if returning:
            stats["ras_returns_recognized"] += 1
            stats["ras_returns_on_path"] += on_path
        if returning and self.ras is not None:
            if self.f["ras"]["perfect"] and on_path:
                self.stats.histograms["return_target_source"]["perfect"] += 1
                return Pred("jalr", True, actual, "ras")
            top = bundle.ras_reads[i] if self.pcgen_ras and bundle.ras_reads and bundle.ras_reads[i] else self.ras.top()
            ras_target = None
            if top[0] is not None:
                word = item.instruction.encoding
                immediate = sign(word >> 20, 12) if word is not None and word & 3 == 3 else 0
                ras_target = ((top[0] + immediate) & mask(64)) & ~1
                if ras_target % 4:
                    ras_target = None
            if ras_target is not None:
                if on_path:
                    stats["ras_valid_predictions"] += 1
                    stats["ras_correct_predictions"] += ras_target == actual
                    self.stats.histograms["return_target_source"]["ras"] += 1
                    if btb is not None and btb != ras_target:
                        if ras_target == actual:
                            stats["ras_override_correct"] += 1
                        elif btb == actual:
                            stats["ras_override_harmful"] += 1
                return Pred("jalr", True, ras_target, "ras")
            if on_path:
                stats["ras_fallback_reason:" + (top[1] if top[0] is None else "misaligned")] += 1
        source = "l1" if l1_target is not None else "l0" if l0_target is not None else ""
        if returning and on_path and self.ras is not None:
            self.stats.histograms["return_target_source"][source or "none"] += 1
            if source:
                stats[f"ras_fallback_{source}"] += 1
                stats[f"ras_fallback_{source}_correct"] += btb == actual
                stats["ebtb_ras_fallbacks"] += source == "l1" and l1.extended
            else:
                stats["ras_no_prediction"] += 1
        if p.len5:
            return prior
        return Pred("jalr", True, btb, source) if source else None  # None: fetch continues sequentially.

    # ------------------------------------------------------------------ cycle

    def step(self, cycle: int) -> int:
        tage = self.predictors.tage
        if tage and getattr(tage.sc, "metadata_training", False):
            tage.sc.launched = None
        if self.ring is not None:
            self.ring.begin(cycle)
        self.apply_recovery(cycle)
        if self.decoupled and not self.rtl_compatible:
            # Responses and new lookups see the history register written by predecode in earlier cycles.
            self.hdp_respond(cycle)
            self.hdp_issue(cycle)
        delivered = self.to_issue_queue(cycle)
        self.advance_predecode(cycle)
        synchronous_l1 = self.f["l1_btb"]["rtl_compatible"]
        if synchronous_l1:
            self.timers(cycle)
        self.advance_fifo(cycle)
        if not synchronous_l1:
            self.timers(cycle)
        self.fetch(cycle)
        return delivered

    def to_issue_queue(self, cycle: int) -> int:
        if not self.output:
            return 0
        bundle = self.output[0]
        if bundle.entered + self.f["pipeline"]["output_latency"] > cycle:
            return 0
        count = len(bundle.fetched)
        # RTL issue_queue accepts a bundle only when every valid instruction has a free entry.
        if self.busy("iq", cycle, len(self.iq)) + count > self.iq_capacity or count > self.enqueue_width:
            self.stats.counts["fe_stall:issue_queue_full"] += 1
            self.stats.occupancy_failure("issue_queue", stall=True)
            return 0
        self.output.popleft()
        self.bundles.remove(bundle)
        tage = self.predictors.tage
        if tage and getattr(tage.sc, "at_iq", False):
            tage.sc.enqueue(bundle.fetched, self.stats.counts)
        self.iq.extend(bundle.fetched)
        bundle.iq_cycle = cycle
        if self.decoupled and bundle.hdp_cycle is not None:
            self.stats.samples["hdp_latency_from_issue_queue"].add(bundle.hdp_cycle - cycle)
        correct = sum(item.index is not None for item in bundle.fetched)
        counts = self.stats.counts
        counts["fe_instructions_fetched"] += count
        counts["fe_correct_path_fetched"] += correct
        counts["fe_wrong_path_fetched"] += count - correct
        if correct and self.recovered_at is not None:
            self.stats.samples["recovery_to_first_correct_fetch"].add(cycle - self.recovered_at)
            self.stats.histograms["recovery_to_first_correct_fetch"][cycle - self.recovered_at] += 1
            self.recovered_at = None
        return count

    def advance_predecode(self, cycle: int) -> None:
        """Answer spill cell -> early-jump unit/mixer -> output spill cell, one bundle per cycle."""
        regenerated = self.regenerate() if self.rewalk else False
        if not self.predecode:
            return
        bundle = self.predecode[0]
        if not bundle.done:
            if regenerated or self.rewalk:
                self.stats.counts["fe_stall:history_regeneration"] += 1  # The history generator is busy.
                return
            if cycle < bundle.final_time or (self.rtl_compatible and len(self.output) >= self.stage_capacity):
                return
            p = self.predictors
            if p.direction is not None and not self.decoupled:
                if bundle.lookup is None:
                    self.start_lookup(bundle, cycle)
                    return
                if bundle.lookup_history != self.history:
                    if self.f["history"]["stale_policy"] == "relookup":
                        # The lookup missed older bundles' outcomes: re-read with the repaired history.
                        self.stats.counts["fe_history_repairs"] += 1
                        self.start_lookup(bundle, cycle)
                        return
                    self.stats.counts["fe_stale_history_predictions"] += 1
            self.finalize(bundle, cycle)
            if not bundle.alive:
                return
        if len(self.output) < self.stage_capacity:
            self.predecode.popleft()
            bundle.entered = cycle
            self.output.append(bundle)
            if self.predecode and self.predecode[0].sc_ahead is not None:
                # Bind the incoming pointer only after the older correction.
                younger = self.predecode[0]
                if self.ring is not None:
                    younger.history_ptr = self.ring.next
                    self.ring_check("lookup", younger.history_ptr, self.history)
                if younger.sc_ahead != bundle.bits:
                    self.stats.counts["sc_overlap_replays"] += 1
                    self.start_lookup(younger, cycle)
                else:
                    assert younger.lookup_history == self.history
                    self.stats.counts["sc_overlap_kept"] += 1
                younger.sc_ahead = None

    def start_lookup(self, bundle: Bundle, cycle: int) -> None:
        p = self.predictors
        if not p.direction.ports.read(cycle):
            self.stats.counts["fe_direction_read_conflicts"] += 1
            bundle.lookup = None
            bundle.final_time = max(bundle.final_time, cycle + 1)
            return
        if p.tage and p.tage.sc and p.tage.sc.pipeline:
            # A provisional-history replay may cross the SRAM scrub boundary.
            bundle.entered = cycle
        bundle.lookup = self.direction_lookup(bundle, self.history)
        bundle.lookup_history = self.history
        bundle.final_time = max(bundle.final_time, cycle + self.response_delay(bundle))

    def response_delay(self, bundle):
        p = self.predictors
        if p.tage and p.tage.sc and p.tage.sc.early_bypass and not p.tage.sc.wait_for_correction(bundle.lookup):
            self.stats.counts["sc_stage_bypasses"] += 1
            return p.direction_latency-1
        return p.direction_latency

    def provisional_bits(self, older, pipeline):
        """Forward raw history only. The correction stage owns RAS, cut and successor."""
        if pipeline == "stale":
            return NONE
        count = 0
        for item in self.conditional_slots(older):
            count += 1
            if older.lookup and item.pc in older.lookup:
                m = older.lookup[item.pc][1]["tage"]
                if m["sc_raw_exit"] == (item.pc >> 2) & 7:
                    return count, 1
        return count, 0

    @staticmethod
    def conditional_slots(bundle):
        for item in bundle.slots:
            if item.instruction.fetch_fault or item.cfi in ("jal", "jalr"):
                break
            if item.cfi == "branch":
                yield item

    def exit_lookup(self, slots, rows, start, bundle):
        """Resolve the provider and alternate against the same uncut vector of BIM predictions."""
        p, counts = self.predictors, self.stats.counts
        by_slot = {item.pc // p.tage.granule % p.tage.columns: item for item in slots}
        bim = {slot: (False, None) if p.tage.positive else p.tage_base.predict(item.pc)
               for slot, item in by_slot.items()}
        if p.tage.agree:
            # Train and forward the original counter in agreement space. Decode
            # its vote only at predecode, when the branch sign is available.
            for slot, item in by_slot.items():
                vote, saved = bim[slot]
                bim[slot] = vote ^ forward_branch(item), saved
        if p.l1 and p.l1.bias_filter:
            for item, hit in zip(bundle.slots, bundle.hits.get("l1", ())):
                slot = item.pc // p.tage.granule % p.tage.columns
                if hit and hit.always_taken and slot in bim:
                    counts["exit_bias_overrides"] += not bim[slot][0]
                    bim[slot] = True, bim[slot][1]
        meta = p.tage.predict_exit(rows, bim, counts)
        if p.tage.visibility == "reselect":
            meta["eligible"] = sum(1 << s for s in by_slot)
            meta["forward"] = sum(1 << s for s, item in by_slot.items() if p.tage.agree and forward_branch(item))
        counts["tage_lookups"] += 1
        counts[f"tage_lookups:{start}"] += 1
        counts["tage_provider_hits"] += meta["provider"] is not None
        counts[f"tage_hits:{start}"] += meta["provider"] is not None
        for bank, (_, tag, entry) in enumerate(rows):
            hit = p.tage.eligible_exit(entry, tag, bim)
            counts[f"tage_hits:t{bank}"] += hit
            counts[f"tage_providers:t{bank}"] += meta["provider"] == bank
            if not p.tage.packed:
                counts[f"tage_conflicts:{start}"] += bool(entry and entry.tag.tag != tag)
        if p.tage.packed:
            counts[f"tage_conflicts:{start}"] += rows.conflicts
            counts["exit_partial_aliases"] += rows.aliases
        lookup = {}
        for slot, item in by_slot.items():
            _, snapshot = bim[slot]
            taken = meta["winner"] == slot
            lane = dict(meta, prediction=taken, slot=slot)
            if snapshot is not None:
                lane["bim"] = snapshot
            lookup[item.pc] = taken, {"tage": lane}
        return lookup

    def direction_lookup(self, bundle: Bundle, history: int) -> dict:
        """Read GShare or TAGE for the bundle's conditional branches with ``history``."""
        p = self.predictors
        steered = None
        if p.tage and getattr(p.tage.sc, "qualifier", None) == "route" and bundle.exit is not None:
            steered = bundle.slots[bundle.exit].pc
        lookup = {}
        if p.tage and p.tage.phase_mask:
            if self.ring is None or self.ring.capacity%256:
                raise ValueError("allocation phase needs an eight-bit history address")
            # A replay already has the resolved pointer. Only the first
            # provisional lookup advances over the still-pending response.
            ahead = bundle.sc_ahead if bundle.history_ptr is None else None
            p.tage.begin_bundle(self.ring.next + (ahead[0] if ahead else 0))
        elif p.tage is not None:
            p.tage.begin_bundle()
        cycle = bundle.entered if self.rtl_compatible else None
        base_valid = cycle is None or cycle > p.scrub_rows
        rows = p.tage.read_rows(bundle.pc, history, cycle) if p.tage and p.tage.single else None
        start = self.start_class(bundle.pc)
        if p.tage and p.tage.rtl_compatible:
            # A physical row is addressed even when this response has no branch.
            for bank, spec in enumerate(p.tage.tables):
                if cycle is None or cycle > spec["entries"]:
                    row = rows[bank][0] if rows else p.tage.location(bank, bundle.pc, history)[0]
                    self.stats.histograms[f"rows:t{bank}:{start}"][row] += 1
        if rows and base_valid:
            slots = list(self.conditional_slots(bundle))
            if slots:
                # Count occupied mismatching tags once per physical bank read for all three designs.
                self.stats.counts["record_bank_reads"] += len(rows)
                self.stats.counts["record_tag_conflicts"] += rows.conflicts if p.tage.packed else sum(
                    (entry.tag if p.tage.two else entry.tag.tag) != tag
                    for _, tag, entry in rows if entry)
            if p.tage.exit:
                lookup = self.exit_lookup(slots, rows, start, bundle) if slots else {}
                if p.tage.sc:
                    if getattr(p.tage.sc, "late_permit", False):
                        return lookup
                    if getattr(p.tage.sc, "backward", False):
                        for item in slots:
                            lookup[item.pc][1]["tage"]["sc_backward"] = not forward_branch(item)
                    if getattr(p.tage.sc, "target_filter", None):
                        for item in slots:
                            lookup[item.pc][1]["tage"]["sc_target_ok"] = p.tage.sc.target_ok(
                                bundle.pc, item.pc, item.target)
                    return p.tage.sc.choose(bundle.pc, history, [s.pc for s in slots], lookup,
                                            True, self.stats.counts, p.tage.experiment.get("u")=="policy",bundle.sc_local,
                                            steered=steered)
                return lookup
        if p.tage and p.tage.exit:
            return {}
        for item in bundle.slots:
            if item.cfi != "branch":
                continue
            if p.tage is not None:
                base_table = p.bim or p.tage_base
                base, snapshot = base_table.predict(item.pc)
                taken, meta = p.tage.predict(item.pc, history, base, cycle=cycle, fetch_pc=bundle.pc,
                                             rows=rows, bim_counter=snapshot[1])
                if base_valid:
                    counts = self.stats.counts
                    if p.tage.rtl_compatible:
                        counts[f"tage_lookups:{start}"] += 1
                        counts[f"tage_hits:{start}"] += meta["provider"] is not None
                        for bank, (_, tag) in enumerate(meta["locations"]):
                            saved = meta["saved"][bank]
                            if saved and saved[0] != tag:
                                counts[f"tage_conflicts:{start}"] += 1
                                if p.tage.single and saved[0].tag == tag.tag:
                                    counts[f"vb_slot_conflicts:{start}"] += 1
                    counts["tage_lookups"] += 1
                    counts["tage_provider_hits"] += meta["provider"] is not None
                    for bank, saved in enumerate(meta["saved"]):
                        counts[f"tage_hits:t{bank}"] += bool(saved and saved[0] == meta["locations"][bank][1])
                        counts[f"tage_providers:t{bank}"] += meta["provider"] == bank
                if p.tage.rtl_compatible:
                    meta["bim"] = snapshot
                if base_valid:
                    lookup[item.pc] = (taken, {"tage": meta})
            elif base_valid:
                taken, meta = p.gshare.predict(item.pc, history)
                lookup[item.pc] = (taken, {"gshare": meta})
        if p.tage and p.tage.sc and base_valid:
            return p.tage.sc.choose(bundle.pc, history, [s.pc for s in self.conditional_slots(bundle)],
                                    lookup, False, self.stats.counts, p.tage.experiment.get("u")=="policy",bundle.sc_local,
                                    steered=steered)
        return lookup

    def finalize(self, bundle: Bundle, cycle: int) -> None:
        if self.decoupled and not self.rtl_compatible:
            # A response is usable only if it was computed with this bundle's incoming history.
            bundle.lookup = bundle.hdp if bundle.hdp is not None and bundle.hdp_hist == self.history else None
        old = (bundle.exit, bundle.next_pc)
        old_actions = bundle.ras_actions
        tage = self.predictors.tage
        if bundle.lookup and tage and getattr(tage.sc, "late_permit", False):
            # The registered old TAGE response remains unchanged under stall.
            # Sample a broadcast permission bit only on acceptance into the mixer.
            tage.sc.choose(bundle.pc, bundle.lookup_history, list(bundle.lookup), bundle.lookup,
                           True, self.stats.counts)
        preds, actions, checkpoints = self.final_stage(bundle)
        bundle.stage_preds["final"] = bundle.preds = preds
        bundle.exit, bundle.next_pc = self.choose_exit(bundle, preds)
        bundle.done = True
        if self.pcgen_ras:
            end = self.delivered(bundle)
            actions = actions + ["none"] * (len(bundle.slots) - len(actions))
            if [a for a in actions[:end]] != [a for a in (old_actions or ["none"] * len(bundle.slots))[:end]] or \
                    (bundle.exit, bundle.next_pc) != old:
                # Early RAS updates used L0/L1 call/return metadata that predecode contradicts.
                self.ras.restore(bundle.ras_checkpoints[0], self.invalidate)
                checkpoints = []
                for i, item in enumerate(bundle.slots):
                    checkpoints.append(self.ras.checkpoint())
                    if i < end and actions[i] != "none":
                        self.ras.apply(actions[i], item.fallthrough)
                if (bundle.exit, bundle.next_pc) == old:
                    self.stats.counts["fe_ras_repairs"] += 1
                    self.redirect(bundle, "ras_repair", cycle)
            else:
                checkpoints = bundle.ras_checkpoints
        if bundle.next_pc != old[1] or (not self.rtl_compatible and bundle.exit != old[0]):
            self.redirect(bundle, "final", cycle)
        elif self.f["compact_transport"] and (bundle.exit != old[0] or bundle.terminal is not None):
            self.rebind_trace(bundle)
        self.record(bundle, actions, checkpoints, cycle)
        if self.rtl_compatible:
            active = ((1 << self.delivered(bundle)) - 1) << ((bundle.pc % self.block_bytes) // 4)
            top = self.ras.top()[0] if self.ras is not None else None
            self.stats.event(cycle, "fe_deliver", bundle=bundle.seq, pc=bundle.pc, successor=bundle.next_pc,
                             mask=active, taken=bundle.exit is not None, history=self.history, ras_top=top)

    def record(self, bundle: Bundle, actions: list, checkpoints: list, cycle: int) -> None:
        """Final outcome of the bundle: speculative history, statistics and issue-queue records."""
        if self.decoupled:
            self.record_decoupled(bundle, actions, checkpoints, cycle)
            return
        history = before = self.history
        any_branch = taken_branch = False
        walk, _ = self.walk(bundle)
        for i, (index, wrong) in enumerate(walk):
            item = bundle.slots[i]
            pred = bundle.preds[i]
            taken = i == bundle.exit
            meta = dict(bundle.meta.get(item.pc, ()))
            if bundle.lookup and item.pc in bundle.lookup:
                meta.update(bundle.lookup[item.pc][1])
            if index is not None or self.wrong_path != "bubble":
                bundle.fetched.append(Fetched(
                    item, index, wrong, bundle.seq, taken, pred.target if pred is not None else None, history,
                    checkpoints[i] if i < len(checkpoints) else None, actions[i] if i < len(actions) else "none",
                    meta, cycle, slot=i, source=bundle))
            if item.cfi == "branch":
                any_branch, taken_branch = True, taken_branch or taken
                if self.f["history"]["update"] == "per_branch":
                    history = ((history << 1) | taken) & self.history_mask
        if self.f["history"]["update"] == "per_bundle" and any_branch:
            history = ((before << 1) | taken_branch) & self.history_mask
        self.history = history
        self.stats.counts["fe_bundles_finalized"] += 1
        self.stats.samples["fe_history_bits_per_bundle"].add(
            any_branch if self.f["history"]["update"] == "per_bundle"
            else sum(bundle.slots[i].cfi == "branch" for i in range(len(walk))))

    # ------------------------------------------------------------------ decoupled LEN5 prediction

    def delivered(self, bundle: Bundle) -> int:
        terminal = bundle.terminal if bundle.terminal is not None else bundle.exit
        return len(bundle.slots) if terminal is None else terminal + 1

    def has_branches(self, bundle: Bundle) -> bool:
        return any(item.cfi == "branch" for item in bundle.slots[:self.delivered(bundle)])

    def corrected_bits(self, item: Fetched, taken: bool) -> tuple:
        """Contribution of a resolved instruction: a mispredicted conditional branch appends its outcome."""
        return (1, int(taken)) if item.static.cfi == "branch" and item.mispredict else item.hbits

    def record_decoupled(self, bundle: Bundle, actions: list, checkpoints: list, cycle: int) -> None:
        """Predecode generates the bundle's history exactly once, from actual branch locations."""
        assert bundle.hist_in is None, "speculative history generated twice for one bundle"
        bundle.final_checkpoints, bundle.final_actions = checkpoints, actions
        bundle.hist_in = self.history
        for i, (index, wrong) in enumerate(self.walk(bundle)[0]):
            if index is None and self.wrong_path == "bubble":
                continue
            item, pred = bundle.slots[i], bundle.preds[i]
            bundle.fetched.append(Fetched(
                item, index, wrong, bundle.seq, i == bundle.exit, pred.target if pred is not None else None, 0,
                checkpoints[i] if i < len(checkpoints) else None, actions[i] if i < len(actions) else "none",
                dict(bundle.meta.get(item.pc, ())), cycle, slot=i, source=bundle))
        self.refresh(bundle)
        self.history = append(bundle.hist_in, bundle.bits, self.predictors.history_length)
        if self.ring is not None:
            pointer = self.ring.next
            contributions = attribute([item.cfi for item in bundle.slots[:self.delivered(bundle)]],
                                      [i == bundle.exit for i in range(self.delivered(bundle))], self.history_mode)
            for fetched in bundle.fetched:
                fetched.history_ptr = pointer + sum(count for count, _ in contributions[:fetched.slot])
            self.ring.append(bundle.bits)
        counts = self.stats.counts
        counts["fe_bundles_finalized"] += 1
        self.stats.samples["fe_history_bits_per_bundle"].add(bundle.bits[0])
        bundle.final_pending = not self.rtl_compatible and bundle.lookup is None and self.has_branches(bundle)
        if bundle.lookup is not None:
            counts["hdp_used_at_predecode"] += 1
        elif bundle.final_pending and bundle.inflight != (bundle.gen, bundle.hist_in):
            self.lookup_waiting.append(bundle)

    def refresh(self, bundle: Bundle) -> None:
        """Recompute the attributed history, flags and metadata of the bundle's delivered instructions."""
        length = self.predictors.history_length
        end = self.delivered(bundle)
        contributions = attribute([item.cfi for item in bundle.slots[:end]],
                                  [i == bundle.exit for i in range(end)], self.history_mode)
        before, running = [], bundle.hist_in
        for contribution in contributions:
            before.append(running)
            running = append(running, contribution, length)
        bundle.bits = total(contributions, length)
        walk = dict(enumerate(self.walk(bundle)[0]))
        lookup = bundle.lookup or {}
        for item in bundle.fetched:
            i = item.slot
            if i >= end:
                continue
            if i in walk:
                assert walk[i][0] == item.index, "a prediction correction cannot move older instructions"
                item.mispredict = walk[i][1]
            pred = bundle.preds[i]
            item.taken, item.target = i == bundle.exit, pred.target if pred is not None else None
            if item.static.pc in lookup:
                item.meta.update(lookup[item.static.pc][1])
            item.history, item.hbits = before[i], contributions[i]

    def hdp_issue(self, cycle: int) -> None:
        """Start at most one GShare/TAGE lookup per read port: replays first, then the next bundle in order.

        The next bundle's incoming history is known once every older bundle passed predecode, possibly
        before its own instructions return from memory, so the lookup overlaps the instruction fetch.
        """
        p = self.predictors
        self.lookup_waiting = [b for b in self.lookup_waiting if b.alive and b.final_pending and b.inflight is None]
        if self.lookup_waiting:
            bundle = min(self.lookup_waiting, key=lambda b: b.seq)
            history = bundle.hist_in
        elif self.rewalk:
            return  # Incoming history of the next bundle is not final yet.
        else:
            bundle = next((b for b in self.bundles if not b.done), None)
            history = self.history
            if (bundle is None or bundle.inflight == (bundle.gen, history)
                    or (bundle.hdp is not None and bundle.hdp_hist == history)):
                return
        if not p.direction.ports.read(cycle):
            self.stats.counts["fe_direction_read_conflicts"] += 1
            return
        bundle.inflight = (bundle.gen, history)
        due = cycle + max(1, p.direction_latency)  # Registered SRAM read: never in the same cycle.
        self.hdp_queue.append((due, bundle, bundle.gen, history, self.direction_lookup(bundle, history)))
        self.stats.counts["hdp_lookups"] += 1
        self.stats.counts["hdp_replays"] += bundle.done

    def hdp_respond(self, cycle: int) -> None:
        while self.hdp_queue and self.hdp_queue[0][0] <= cycle:
            _, bundle, gen, history, lookup = self.hdp_queue.popleft()
            if not bundle.alive or gen != bundle.gen:
                self.stats.counts["hdp_stale_responses"] += 1  # Never touches a reused or flushed entry.
                continue
            bundle.inflight = None
            bundle.hdp, bundle.hdp_hist, bundle.hdp_cycle = lookup, history, cycle
            self.stats.samples["hdp_latency_from_request"].add(cycle - bundle.created)
            if bundle.iq_cycle is not None:
                self.stats.samples["hdp_latency_from_issue_queue"].add(cycle - bundle.iq_cycle)
            if not bundle.done or not bundle.final_pending:
                continue  # Predecode uses it if the history still matches.
            if history != bundle.hist_in:
                self.stats.counts["hdp_stale_responses"] += 1
                bundle.hdp = None
                self.lookup_waiting.append(bundle)
                continue
            self.apply_hdp(bundle, cycle)

    def apply_hdp(self, bundle: Bundle, cycle: int) -> None:
        """Compare a late GShare/TAGE response with the early directions the bundle was finalized with."""
        bundle.final_pending = False
        bundle.lookup = bundle.hdp
        end = self.delivered(bundle)
        old_next, old_bits = bundle.next_pc, bundle.bits
        preds = list(bundle.preds[:end])
        for i, item in enumerate(bundle.slots[:end]):
            if item.cfi == "branch" and item.pc in bundle.hdp:
                preds[i] = Pred("branch", bundle.hdp[item.pc][0], item.target, "hdp")
        exit = next((i for i, pred in enumerate(preds) if pred is not None and pred.taken and pred.target is not None), None)
        last = bundle.slots[end - 1]
        next_pc = preds[exit].target if exit is not None else last.fallthrough
        new_end = end if exit is None else exit + 1
        # Masked slots after the new exit are dropped; a fall-through past them refetches them.
        bundle.slots, bundle.preds = bundle.slots[:new_end], preds[:new_end]
        bundle.stage_preds["final"] = bundle.preds
        bundle.exit, bundle.next_pc = exit, next_pc
        self.refresh(bundle)
        length = self.predictors.history_length
        counts = self.stats.counts
        if (new_end, next_pc) != (end, old_next):
            counts["hdp_redirects"] += 1
            self.purge_iq(bundle, new_end)
            bundle.fetched = [item for item in bundle.fetched if item.slot < new_end]
            k = new_end - 1
            checkpoints = bundle.final_checkpoints or []
            if self.ras is not None and k < len(checkpoints) and checkpoints[k] is not None:
                # Undo the RAS operations of dropped slots and younger bundles.
                self.ras.restore(checkpoints[k], self.invalidate)
                if self.pcgen_ras and bundle.final_actions[k] != "none":
                    self.ras.apply(bundle.final_actions[k], bundle.slots[k].fallthrough)
            self.history = append(bundle.hist_in, bundle.bits, length)
            self.rewalk.clear()
            self.redirect(bundle, "hdp", cycle)
        elif bundle.bits != old_bits:
            # Same fetch path, different history: keep the fetched instructions and regenerate younger
            # histories in order; their GShare/TAGE predictions are replayed.
            counts["hdp_history_only_corrections"] += 1
            younger = []
            for item in self.iq:
                if item.source.seq > bundle.seq and (not younger or younger[-1] is not item.source):
                    younger.append(item.source)
            younger += [b for b in self.bundles if b.seq > bundle.seq]
            for other in younger:
                other.gen += 1
                other.inflight = other.hdp = None
                if other.done:
                    other.final_pending = True
                    self.rewalk.append(other)
            self.history = append(bundle.hist_in, bundle.bits, length)
        else:
            counts["hdp_agreements"] += 1

    def regenerate(self) -> bool:
        """History generator replay of one finalized bundle per cycle after a history-only correction."""
        while self.rewalk:
            bundle = self.rewalk.popleft()
            if not bundle.alive:
                continue
            bundle.hist_in, bundle.lookup = self.history, None
            self.refresh(bundle)
            self.history = append(bundle.hist_in, bundle.bits, self.predictors.history_length)
            bundle.final_pending = self.has_branches(bundle)
            if bundle.final_pending:
                self.lookup_waiting.append(bundle)
            self.stats.counts["fe_history_regenerations"] += 1
            return True
        return False

    def purge_iq(self, bundle: Bundle, end: int) -> None:
        """Remove the bundle's slots from ``end`` on and every younger bundle from the issue queue."""
        kept = deque()
        for item in self.iq:
            if item.source.seq > bundle.seq or (item.source is bundle and item.slot >= end):
                if item.source is not bundle:
                    item.source.alive = False
                self.stats.counts["hdp_flushed_iq_instructions"] += 1
            else:
                kept.append(item)
        self.iq = kept

    def confirm(self, item: Fetched, taken: bool) -> None:
        """Append one committed control instruction to the confirmed history, in program order."""
        assert item.history == self.confirmed, "confirmed history must be contiguous in program order"
        bits = self.corrected_bits(item, taken)
        self.confirmed = append(self.confirmed, bits, self.predictors.history_length)
        self.confirmed_ptr += bits[0]
        if self.ring is not None:
            self.ring_check("confirmed", self.confirmed_ptr, self.confirmed)

    def commit_control(self, uid: int, item: Fetched, taken: bool) -> None:
        heappush(self.confirm_heap, (uid, id(item), item, taken))

    def release_confirmed(self, oldest_uncommitted: float) -> None:
        """Out-of-order commit: release committed control instructions once every older one committed."""
        while self.confirm_heap and self.confirm_heap[0][0] < oldest_uncommitted:
            _, _, item, taken = heappop(self.confirm_heap)
            self.confirm(item, taken)

    def confirm_span(self, hist_in: int, bits: tuple) -> None:
        """Basic-block publication: the block's incoming history must equal the confirmed history."""
        assert hist_in == self.confirmed, "a published block must continue the confirmed history"
        if self.live_learner:
            self.live_learner.publish(bits)
        self.confirmed = append(hist_in, bits, self.predictors.history_length)
        self.confirmed_ptr += bits[0]
        if self.ring is not None:
            self.ring_check("confirmed", self.confirmed_ptr, self.confirmed)

    def record_prediction(self, fetched: Fetched | None) -> None:
        if self.live_learner:
            if self.live_learner.gaps:
                self.live_learner.commit(sum(e.safe for e in self.btq.entries),
                                         fetched.static.cfi == "branch" if fetched else None)
            else:
                self.live_learner.commit()
        if fetched is None or fetched.index is None or fetched.index < self.config["simulation"]["warmup_instructions"]:
            return
        self.prediction_statistics(fetched.source, fetched.slot, fetched.static, fetched.index)
        if fetched.mispredict and not (fetched.static.cfi == "branch" and
                                         self.program[fetched.index].taken is None and
                                         fetched.static.target == fetched.static.fallthrough):
            kind = ("conditional" if fetched.static.cfi == "branch" else
                    "return" if self.action(fetched.static) in ("pop", "pop_push") else "target")
            self.stats.counts["bp_measured_mispredictions"] += 1
            self.stats.counts[f"bp_measured_mispredictions:{kind}"] += 1
            if kind == "conditional":
                outcome = "taken" if actual_direction(fetched.static, self.program[fetched.index]) else "nt"
                self.stats.counts[f"bp_cond_misses_{outcome}"] += 1
            if kind == "target" and fetched.static.cfi == "jalr":
                self.stats.counts["bp_measured_mispredictions:indirect"] += 1

    def score_exit(self, bundle, item, taken):
        """Retirement-only diagnostic. Never consult the actual outcome of a younger branch."""
        slots = list(self.conditional_slots(bundle))
        if not slots or not bundle.lookup or item.pc not in bundle.lookup:
            return
        winner = bundle.slots[bundle.exit] if bundle.exit is not None else None
        predicted = winner.pc if winner and winner.cfi == "branch" else None
        if not taken and predicted != item.pc and item.pc != slots[-1].pc:
            return
        counts = self.stats.counts
        correct = (predicted == item.pc) if taken else predicted is None
        counts["bp_exit_decisions"] += 1
        counts["bp_exit_correct"] += correct
        if self.predictors.tage.positive:
            return
        agree = self.predictors.tage.agree
        bim = next((s.pc for s in slots if (bundle.lookup[s.pc][1]["tage"]["bim"][1] >= 2)
                    ^ (agree and forward_branch(s))), None)
        if bim == predicted:
            return
        # If the predicted exit was NT, a later BIM candidate or no-exit is still unresolved.
        if not taken and item.pc != slots[-1].pc and (bim is None or bim > item.pc):
            counts["bp_bim_unresolved"] += 1
            return
        bim_correct = (bim == item.pc) if taken else bim is None
        counts["bp_bim_compared"] += 1
        counts["bp_bim_helpful"] += correct and not bim_correct
        counts["bp_bim_harmful"] += bim_correct and not correct

    def prediction_statistics(self, bundle: Bundle, i: int, item: Static, index: int) -> None:
        """Accuracy and displacement for the CFIs in the measured retirement population."""
        actual = self.program[index].next_pc
        if actual is None:
            return
        counts = self.stats.counts
        taken = actual_direction(item, self.program[index])
        kind = ("cond" if item.cfi == "branch" else "return" if self.action(item) in ("pop", "pop_push")
                else "indirect" if item.cfi == "jalr" else "direct")
        if item.cfi == "branch" and self.program[index].taken is None and item.target == item.fallthrough:
            counts["bp_ambiguous_branch_direction"] += 1
            return
        counts[f"bp_{kind}_instructions"] += 1
        target = training_target(item, self.program[index])
        if target is not None:
            widths = self.stats.histograms["target_displacement:" + {
                "cond": "branch", "direct": "jal", "indirect": "jalr", "return": "ret"}[kind]]
            delta = displacement(item.pc, target)
            width = displacement_width(delta)
            widths[(-width if delta < 0 else width) if target % 4 == 0 else "misaligned"] += 1
        else:
            counts["target_displacement_unknown"] += 1
        hit = bundle.hits["l1"][i] if "l1" in bundle.hits else None
        selected = bundle.stage_preds["final"][i]
        if selected is not None and selected.taken:
            source = selected.source
            if source == "l1" and hit is not None and hit.extended and item.cfi == "jalr":
                source = "ebtb"
            counts[f"bp_selected:{source}"] += 1
            counts[f"bp_selected_correct:{source}"] += taken and selected.target == actual
            if source == "ebtb":
                counts["ebtb_correct_predictions" if selected.target == actual else "ebtb_incorrect_predictions"] += 1
        else:
            counts["bp_selected:fallthrough"] += 1
        if hit is not None and hit.extended and hit.taken:
            counts["ebtb_available_correct" if hit.target == actual else "ebtb_available_incorrect"] += 1
            if hit.source_alias:
                counts["ebtb_alias_target_checks"] += 1
                counts["ebtb_alias_wrong_targets"] += hit.target != actual
                l1_exit, _ = self.choose_exit(bundle, bundle.stage_preds["l1"])
                final = bundle.stage_preds["final"][i]
                if l1_exit == i:
                    counts["ebtb_alias_steered"] += 1
                if final is not None and final.source == "l1" and final.target == hit.target:
                    counts["ebtb_alias_final_predictions"] += 1
                    if hit.target != actual:
                        counts["ebtb_alias_final_wrong"] += 1
                        l0 = bundle.hits.get("l0", [None] * len(bundle.slots))[i]
                        fallback = indirect_btb_target(l0) if item.cfi == "jalr" else None
                        if fallback is None:
                            fallback = (item.fallthrough) & mask(64)
                        counts["ebtb_alias_wrong_vs_full_fallback"] += fallback == actual
        if kind == "cond" and item.pc in (bundle.lookup or {}):
            counts["bp_dir_predictions"] += 1  # GShare/TAGE direction accuracy, independent of BTB hits.
            local, info = bundle.lookup[item.pc]
            counts["bp_dir_correct"] += local == taken
            tage = self.predictors.tage
            if tage and tage.sc and "sc_vote" in info["tage"]:
                # Instruction-scoped bp_ counters survive a warm-up cycle
                # which publishes both warm and measured instructions.
                tage.sc.record(info["tage"], item.pc >> 2 & 7, taken, counts, prefix="bp_")
            if tage and tage.single:
                self.score_exit(bundle, item, taken)
            if tage and tage.single and not tage.positive:
                # A raw per-slot BIM direction and a bundle's first BIM exit answer different questions.
                bim = (info["tage"]["bim"][1] >= 2) ^ (tage.agree and forward_branch(item))
                effective = bundle.exit == i
                counts["bp_slot_bim_misses"] += bim != taken
                counts["bp_slot_bim_helpful"] += effective == taken and bim != taken
                counts["bp_slot_bim_harmful"] += effective != taken and bim == taken
            if tage and tage.single and not tage.exit:
                meta = info["tage"]
                counts["bp_vb_weak_disagreements"] += meta["weak_disagreement"]
                counts["bp_vb_alternate"] += meta["used_alt"]
                counts["bp_vb_alternate_correct"] += meta["used_alt"] and local == taken
                counts["bp_vb_local_wrong"] += local != taken
                counts["bp_vb_effective_wrong"] += (bundle.exit == i) != taken
                for field in ("provider", "source"):
                    bank = meta[field]
                    counts[f"bp_vb_{field}:" + ("bim" if bank is None else f"t{bank}")] += 1
                if local and selected is not None and not selected.taken:
                    counts["bp_vb_harmful" if taken else "bp_vb_beneficial"] += 1
        start = self.start_class(bundle.pc)
        counts[f"bp_cfis:{start}"] += 1
        if taken:
            counts[f"bp_exits:{start}"] += 1
            counts[f"bp_correct:{start}"] += i == bundle.exit and selected.target == actual
        counts[f"bp_ebtb_misses:{start}"] += item.pc in bundle.extended_misses
        for stage in ("l0", "l1"):
            if stage in bundle.hits:
                counts[f"bp_{stage}_{'hits' if bundle.hits[stage][i] is not None else 'misses'}"] += 1
                counts[f"bp_{stage}_hits:{start}"] += bundle.hits[stage][i] is not None
        previous = None
        for stage in STAGES:
            if stage not in bundle.stage_preds:
                continue
            pred = bundle.stage_preds[stage][i]
            predicted_taken = pred is not None and pred.taken and pred.target is not None
            correct = predicted_taken == taken and (not taken or pred.target == actual)
            counts[f"bp_{stage}_predictions"] += 1
            counts[f"bp_{stage}_correct"] += correct
            if kind == "cond":
                counts[f"bp_{stage}_conditional"] += 1
                counts[f"bp_{stage}_direction_correct"] += predicted_taken == taken
            elif taken:
                counts[f"bp_{stage}_target_predictions"] += 1
                counts[f"bp_{stage}_target_correct"] += correct
            if previous is not None and previous != correct:
                counts[f"bp_override_{'useful' if correct else 'harmful'}:{stage}"] += 1
            previous = correct

    def timers(self, cycle: int) -> None:
        for bundle in list(self.bundles):
            if not bundle.alive or bundle.done:
                continue
            for timer in sorted(bundle.timers):
                due, stage = timer
                if due > cycle:
                    continue
                bundle.timers.remove(timer)
                if stage == "l1_read":
                    self.start_l1(bundle, cycle)
                    continue
                if stage == "l1" and bundle.l1_read is None and not self.predictors.l1_ports.read(cycle):
                    bundle.timers.append((cycle + 1, stage))
                    self.stats.counts["fe_l1_read_conflicts"] += 1
                    continue
                preds = self.l1_stage(bundle, cycle) if stage == "l1" else self.l0_stage(bundle)
                self.steer(bundle, preds, stage, cycle)
                if not bundle.alive:
                    return

    def advance_fifo(self, cycle: int) -> None:
        self.shared.icache.deliver(self.thread_id, cycle, self.stats)
        while self.fifo and self.fifo[0].arrived:
            bundle = self.fifo[0]
            if not bundle.alive:
                self.fifo.popleft()  # Obsolete response discarded at the head (drain mode).
                self.release("fifo", cycle)
                self.stats.counts["fetch_fifo_discarded_responses"] += 1
                continue
            if self.f["l1_btb"]["rtl_compatible"] and self.predictors.l1 is not None and "l1" not in bundle.hits:
                return
            p = self.predictors
            pipeline = p.tage.sc.pipeline if self.rtl_compatible and p.tage and p.tage.sc else None
            if len(self.predecode) >= (1 if self.rtl_compatible and not pipeline else self.stage_capacity):
                return
            ahead = None
            if pipeline and self.predecode:
                older = self.predecode[0]
                if older.final_time > cycle+1 or older.lookup is None or older.done:
                    return
                ahead = self.provisional_bits(older, pipeline)
            if self.rtl_compatible and p.direction is not None and not p.direction.ports.read(cycle):
                self.stats.counts["fe_direction_read_conflicts"] += 1
                return
            self.fifo.popleft()
            self.release("fifo", cycle)
            bundle.entered = cycle
            self.predecode.append(bundle)
            self.stats.event(cycle, "fe_raw_accept", bundle=bundle.seq, pc=bundle.pc)
            bundle.final_time = cycle + self.f["pipeline"]["predecode_latency"]
            if self.rtl_compatible and p.direction is not None:
                bundle.lookup_history = self.history
                if ahead is not None:
                    bundle.sc_ahead = ahead
                    bundle.lookup_history = append(self.history, ahead, p.history_length)
                    self.stats.counts["sc_overlap_reads"] += 1
                elif self.ring is not None:
                    bundle.history_ptr = self.ring.next
                    self.ring_check("lookup", bundle.history_ptr, self.history)
                bundle.lookup = self.direction_lookup(bundle, bundle.lookup_history)
                bundle.final_time = cycle + max(1, self.response_delay(bundle))
                self.stats.event(cycle, "fe_direction_launch", bundle=bundle.seq, pc=bundle.pc, history=bundle.lookup_history)
            if p.l1 is not None:
                bundle.final_time = max(bundle.final_time, bundle.created + self.f["l1_btb"]["latency"])
            if p.direction is not None and p.direction_start == "response" and not self.decoupled:
                self.start_lookup(bundle, cycle)
            return  # One bundle per cycle enters the answer spill cell.

    def start_l1(self, bundle: Bundle, cycle: int) -> None:
        """Capture synchronous L1 and EBTB outputs at the request edge."""
        if not self.predictors.l1_ports.read(cycle):
            bundle.timers.append((cycle + 1, "l1_read"))
            self.stats.counts["fe_l1_read_conflicts"] += 1
            return
        bundle.l1_read = self.predictors.l1.predict_bundle(
            (item.pc for item in bundle.slots), self.stats.counts, cycle, fetch_pc=bundle.pc)
        bundle.timers.append((cycle + self.f["l1_btb"]["latency"], "l1"))

    def start_class(self, pc: int) -> str:
        return "interior" if pc % self.block_bytes else "aligned"

    def fetch(self, cycle: int) -> None:
        counts = self.stats.counts
        if self.redirected == cycle:
            counts["fe_stall:redirect"] += 1
            return
        if self.halted:
            counts["fe_stall:end_of_trace"] += 1
            return
        if self.trace is None and self.wrong_path == "bubble":
            counts["fe_stall:wrong_path_bubble"] += 1
            return
        if self.busy("fifo", cycle, len(self.fifo)) >= self.fifo_depth:
            counts["fe_stall:fetch_fifo_full"] += 1
            self.stats.occupancy_failure("fetch_fifo", stall=True)
            return
        if reason := self.shared.icache.can_request(cycle):
            counts["fe_stall:" + reason] += 1
            return
        self.seq += 1
        bundle = Bundle(self.seq, self.pc, cycle, self.slots(self.pc), self.trace)
        p = self.predictors
        if p.tage and p.tage.sc and p.tage.sc.local:
            bundle.sc_local = p.tage.sc.local_read(bundle.pc)
            counts["sc_local_reads"] += 1
        if self.rtl_compatible:
            start = self.start_class(bundle.pc)
            counts[f"fe_requests:{start}"] += 1
            for level, btb in (("l0", p.l0), ("l1", p.l1)):
                if btb is not None:
                    self.stats.histograms[f"sets:{level}:{start}"][btb.key(bundle.pc)[0]] += 1
        if p.ideal or (p.l0 is not None and self.f["l0_btb"]["latency"] == 0):
            self.steer(bundle, self.l0_stage(bundle), "l0", cycle)
        else:
            if p.l0 is not None:
                bundle.timers.append((cycle + self.f["l0_btb"]["latency"], "l0"))
            self.steer(bundle, [None] * len(bundle.slots), "fallthrough", cycle)
            del bundle.stage_preds["fallthrough"]
        if p.l1 is not None:
            if self.f["l1_btb"]["rtl_compatible"]:
                self.start_l1(bundle, cycle)
            else:
                bundle.timers.append((cycle + self.f["l1_btb"]["latency"], "l1"))
        if p.direction is not None and p.direction_start == "pc" and not self.decoupled:
            self.start_lookup(bundle, cycle)
        self.bundles.append(bundle)
        self.fifo.append(bundle)
        self.shared.icache.request(bundle, self.thread_id, cycle, self.stats)
        self.stats.event(cycle, "fe_request", bundle=bundle.seq, pc=bundle.pc)
        counts["fe_bundles_fetched"] += 1
        counts["fe_wrong_path_bundles"] += bundle.trace is None

    # ------------------------------------------------------------------ training

    def reread_head(self, tage, entry, cycle):
        """Optional two-cycle operation. Keep the safe head until its read returns."""
        c = self.stats.counts
        if self.reread_cycle is not None:
            assert self.reread_cycle == cycle-1
            self.reread_cycle = None
            return False
        policy = tage.experiment["reread"]
        m = entry.fetched.meta["tage"]
        state = entry.tage_training
        vote = m.get("sc_vote")
        actual = self.training_taken(entry)
        if policy not in ("idle","wait") and not entry.fetched.mispredict:
            return False
        tag = policy in ("tag","both") and state and (state.provider or state.candidate)
        sc = policy != "tag" and vote and vote.addresses and (vote.weak or vote.proposed!=actual)
        if not tag and not sc:
            return False
        # Reserve a real port after prediction, with no prediction preemption.
        # Conservatively use only cycles where the entire direction bus is idle.
        if (self.predecode and not self.predecode[0].done) or not tage.ports.read(cycle):
            c["sc_reread_conflicts"] += 1
            if policy=="wait" and self.reread_wait < 2:
                self.reread_wait += 1
                c["sc_reread_waits"] += 1
                return True
            self.reread_wait = 0
            return False
        self.reread_wait = 0
        self.reread_cycle = cycle
        c["sc_reread_hold"] += 1
        if tag:
            # Capture in the occupied head. Consumption is next cycle only.
            # The ordinary invalidation/ABA guards remain authoritative.
            for loc in (state.provider,state.candidate):
                if loc is None:
                    continue
                current = tage._resident(loc)
                c["sc_reread_tags"] += 1
                tage.busy.add(loc[0])  # prevent age between read and consume
                if loc == state.provider:
                    if not current or current.tag != state.provider_tag:
                        state.replaced = True
                    else:
                        state.counter, state.useful = current.counter, current.useful
                else:
                    state.candidate_useful = current.useful if current else 0
        if sc:
            values = tuple(table[k] for table,k in zip(tage.sc.values,vote.addresses))
            c["sc_reread_weights"] += len(values)
            c["sc_reread_changed"] += values != vote.weights
            m["sc_vote"] = replace(vote,weights=values)
        return True

    def train(self, cycle: int, *, registered: bool = False) -> None:
        """Train from the BTQ head, in order, only after irrevocable commitment of the head."""
        shared, stats = self.shared, self.stats
        if shared.training_cycle != cycle:
            shared.training_cycle, shared.training_used = cycle, 0
        if self.btq.entries and not self.btq.entries[0].safe and self.btq.confirmed_waiting:
            stats.counts["btq_head_of_line_blocking_cycles"] += 1
        tage = self.predictors.tage
        if tage and getattr(tage.sc, "subbanks", 0):
            tage.sc.retire(stats.counts)
        if tage and getattr(tage.sc, "metadata_training", False):
            tage.sc.tick(stats.counts)
        aging = tage.age(cycle, stats.counts) if tage and not tage.spec.get("defer_aging") else set()
        budget = limit(self.f["btq"]["training_width"])
        tables = self.predictors.tables()
        written: dict[str, int] = {}
        while self.btq.entries and shared.training_used < budget:
            entry = self.btq.entries[0]
            if not entry.safe or entry.confirmed is None or entry.resolution is None:
                return
            if registered and entry.confirmed == cycle:
                return
            if entry.fault or entry.index is None:
                self.btq.pop()
                continue
            fetched = entry.fetched
            needed = {"l0_btb"} if self.predictors.l0 is not None else set()
            if "l1_btb" in tables:
                needed.add("l1_btb")
            if fetched.static.cfi == "branch" or self.predictors.len5:
                needed.update(tables.keys() - {"l1_btb"})
                if self.predictors.len5:
                    needed.add("gshare")
                if self.rtl_compatible:
                    if "gshare" not in fetched.meta:
                        needed.discard("gshare")
                    if not self.live_learner and "tage" not in fetched.meta and self.predictors.tage is not None:
                        needed.difference_update(("bim", "tage"))
                    elif "tage" in needed:
                        # Base and tagged arrays share the RTL direction client.
                        needed.discard("bim")
            for name in ("l0_btb", "l1_btb", "bim", "gshare", "tage"):
                if name not in needed or name in entry.completed:
                    continue
                if name in ("gshare", "tage") and cycle <= self.predictors.scrub_rows:
                    stats.counts["btq_direction_scrub_wait_cycles"] += 1
                    continue
                if name == "tage" and self.predictors.tage.rtl_compatible:
                    banks = (set(range(len(tage.tables))) if self.live_learner else
                             tage.training_banks(fetched.meta["tage"], self.training_taken(entry)))
                    if banks & aging or any(cycle <= tage.tables[bank]["entries"] for bank in banks):
                        stats.counts["btq_tage_maintenance_wait_cycles"] += 1
                        stats.counts["btq_tage_age_wait_cycles"] += bool(banks & aging)
                        continue
                    if tage.experiment.get("reread") and self.reread_head(tage,entry,cycle):
                        continue
                coalesced = self.f["btq"]["coalesce"] and written.get(name) == fetched.bundle
                if name in tables and not coalesced and not tables[name].write(cycle):
                    stats.counts["btq_sram_conflicts"] += 1
                    stats.counts["btq_sram_conflicts:" + name] += 1
                    continue
                written[name] = fetched.bundle
                self.btq.servicing = entry
                try:
                    self.train_client(entry, cycle, name)
                finally:
                    self.btq.servicing = None
                entry.completed.add(name)
                stats.event(cycle, "btq_client_complete", uid=entry.uid, client=name)
            if not needed <= entry.completed:
                return
            shared.training_used += 1
            self.apply_training(self.btq.pop(), cycle)

    def stage_training(self, entry, cycle: int) -> None:
        p = self.predictors
        if not entry.faulted and (p.l0 is not None or p.l1 is not None
                                  or p.direction is not None and entry.fetch.meta):
            self.btq.stage(entry.uid, self.thread_id, entry.index, entry.fetch, cycle)

    def admit_training(self) -> None:
        self.btq.admit(self.btq_width)

    def ring_check(self, event: str, pointer: int, expected: int) -> None:
        window = self.ring.window(pointer, read_old=event == "train")
        self.stats.counts[f"bp_ring_checks:{event}"] += 1
        if window != expected:
            reason = "overwritten" if window is None else "mismatch"
            self.stats.counts[f"bp_ring_{reason}:{event}"] += 1

    def resolve_training(self, entry, cycle: int) -> None:
        insn = entry.instruction
        fetched = entry.fetch
        taken = actual_direction(fetched.static, insn)
        if (self.ring is not None and fetched.history_ptr is not None and fetched.hbits[0]
                and fetched.index is not None and not entry.faulted):
            self.ring.begin(cycle)
            self.ring.repair(fetched.history_ptr, taken)
        self.btq.resolve(entry.uid, cycle, taken, training_target(fetched.static, insn), entry.faulted)

    def training_taken(self, entry) -> bool:
        return entry.resolution[0]

    def train_client(self, entry, cycle: int, client: str) -> None:
        assert entry.safe and entry.confirmed is not None and not entry.fault and entry.index is not None
        fetched = entry.fetched
        item = fetched.static
        taken, target = entry.resolution
        action = self.action(item)
        kind = {"push": "call", "pop": "ret", "pop_push": "coroutine"}.get(action, item.cfi)
        p, counts = self.predictors, self.stats.counts
        # BTBs learn actual return targets too: they are the fallback when the RAS entry is invalid.
        if client == "tage" and self.live_learner:
            self.stats.event(cycle, "btq_client_write", uid=entry.uid, client=client, pc=item.pc)
            self.live_learner.train(self, entry)
            return
        if client in ("gshare", "tage") and self.ring is not None and fetched.source.history_ptr is not None:
            self.ring_check("train", fetched.source.history_ptr, fetched.source.lookup_history)
        if client not in ("l0_btb", "l1_btb") or target is not None:
            self.stats.event(cycle, "btq_client_write", uid=entry.uid, client=client, pc=item.pc)
        request = fetched.source.pc if fetched.source is not None else item.pc
        if client == "l0_btb" and target is not None:
            if p.len5 and fetched.mispredict and not taken:
                p.l0.delete(request if p.l0.pc_mode == "fetch_start" else item.pc)  # RTL btb del_entry on a not-taken misprediction
            else:
                p.l0.train(item.pc, kind, taken, target, counts, "l0_btb", cfi=item.cfi, fetch_pc=request)
        if client == "l1_btb" and target is not None:
            p.l1.train(item.pc, kind, taken, target, counts, "l1_btb", cycle,
                       fetched.meta.get("l1_btb"), cfi=item.cfi, fetch_pc=request)
        if client in ("bim", "gshare", "tage"):
            base = p.bim or p.tage_base
            direction = fetched.meta.get("tage")
            state = entry.tage_training
            if (client == "tage" and direction and p.tage.live
                    and (taken or direction.get("sc_stop", direction["prediction"])
                         or direction["slot"] == direction["last_slot"])):
                source = fetched.source
                history = source.lookup_history
                if p.tage.visibility in ("minimal", "all", "reselect") and source.history_ptr is not None:
                    # Only the bounded ring drives training. Full history is a differential check.
                    history = self.ring.window(source.history_ptr, read_old=True)
                    assert history == source.lookup_history, "incoming history lost before authorized service"
                bim = {}
                if p.tage.visibility == "reselect":
                    for slot in range(p.tage.columns):
                        if direction["eligible"] & (1 << slot):
                            vote, saved = base.predict((request & ~31) + 4 * slot)
                            bim[slot] = vote ^ bool(direction["forward"] & (1 << slot)), saved
                    counts["live_bim_row_reads"] += 1
                direction, state = p.tage.live_training(direction, request, history, bim, counts)
            if base is not None and (client == "bim" or client == "tage" and self.rtl_compatible):
                if client == "tage" and p.tage.live_base:
                    if direction:
                        vote = taken ^ (p.tage.agree and forward_branch(item))
                        base.train((base.index(item.pc), 0), vote)
                        counts["live_bim_updates"] += 1
                elif p.tage_base_bypass is None:
                    base.train((base.index(item.pc), 0), taken)
                elif (meta := fetched.meta.get("tage")) is not None:
                    index, saved = meta["bim"]
                    vote = taken ^ (p.tage.agree and forward_branch(item))
                    train_counter(base.table, p.tage_base_bypass, index, saved, vote, counts, "bim")
            if client == "gshare":
                meta = fetched.meta.get("gshare")
                if meta is None:
                    assert not self.rtl_compatible
                    index = p.gshare.index(item.pc, p.gshare.committed_history if p.gshare.committed else fetched.history)
                    meta = index, p.gshare.table.get(index)
                p.gshare.train(item.pc, meta, taken, counts)
            if client == "tage" and "tage" in fetched.meta:
                p.tage.train(direction, taken, counts, self.stats.histograms, state)
                if p.tage.sc and "sc_vote" in fetched.meta["tage"]:
                    sc = p.tage.sc
                    if getattr(sc, "minimal", False):
                        if sc.quiet and any(b.lookup is not None and not b.done for b in self.predecode):
                            # A withheld RF write keeps the unlatched response stable.
                            counts["sc_quiet_skip"] += 1
                            return
                        if sc.rows:
                            history = self.ring.window(fetched.source.history_ptr, read_old=True) if sc.reindex else 0
                            if history is None and getattr(sc, "metadata_training", False):
                                counts["sc_meta_expired"] += 1
                                return
                            assert history is not None
                            assert not sc.reindex or history == fetched.source.lookup_history, "SC history mismatch"
                            sc.confirm(request, history, fetched.meta["tage"], taken, counts, cycle)
                        return
                    if getattr(sc, "selector", False):
                        m = fetched.meta["tage"]
                        slot = item.pc >> 2 & 7
                        if sc.reindex:
                            history = self.ring.window(fetched.source.history_ptr, read_old=True)
                            assert history is not None, "SC selector history overwritten"
                            assert history == fetched.source.lookup_history, "SC selector history mismatch"
                            sc.train_packet(m["sc_packet"], request, history, taken, counts, cycle)
                            if taken or slot in (m["sc_last"],m["sc_exit"]):  # Diagnostics only.
                                counts["sc_service_decisions"] += 1
                                counts["sc_service_cut"] += not taken and slot!=m["sc_last"]
                        else:
                            sc.train_choice(m, slot, taken, counts, cycle, p.tage)
                        return
                    if sc.local:
                        sc.local_update(request, taken, counts)
                    vote = fetched.meta["tage"]["sc_vote"]
                    if sc.reindex:
                        history = self.ring.window(fetched.source.history_ptr, read_old=True)
                        assert history is not None, "SC training history overwritten"
                        rebuilt = sc.recover(vote, p.tage, request, history, item.pc >> 2 & 7)
                        assert rebuilt.addresses == vote.addresses, "SC key mismatch at safe service"
                        counts["sc_reindexed"] += 1
                        vote = rebuilt
                    sc.train(vote, taken, counts, cycle, tage=p.tage, slot=item.pc >> 2 & 7)

    def apply_training(self, entry, cycle: int) -> None:
        if self.live_learner:
            self.live_learner.retire(entry)
        fetched = entry.fetched
        counts = self.stats.counts
        counts["btb_training_unknown_target"] += entry.resolution[1] is None
        counts["btq_trained"] += 1
        self.stats.samples["btq_prediction_to_training"].add(cycle - fetched.predicted)
        self.stats.samples["btq_confirmation_to_training"].add(cycle - entry.confirmed)
        self.stats.samples["btq_residence"].add(cycle - entry.allocated)

    # ------------------------------------------------------------------ statistics

    def observe(self, cycles: int = 1) -> None:
        stats = self.stats
        stats.samples["fetch_fifo_occupancy"].add(len(self.fifo), cycles)
        stats.samples["issue_queue_occupancy"].add(len(self.iq), cycles)
        stats.occupy("fetch_fifo", len(self.fifo), self.fifo_depth, cycles)
        stats.occupy("icache_outstanding", len(self.shared.icache.outstanding.get(self.thread_id, ())),
                     limit(self.f["icache"]["max_outstanding"]), cycles)
        stats.occupy("issue_queue", len(self.iq), self.iq_capacity, cycles)
        stats.occupy("predecode_stage", len(self.predecode), self.stage_capacity, cycles)
        stats.occupy("output_stage", len(self.output), self.stage_capacity, cycles)
        stats.occupy("btq", len(self.btq.entries), self.btq.capacity, cycles)
        stats.occupy("btq_confirmed", self.btq.confirmed_waiting, self.btq.capacity, cycles)
        if self.ras is not None:
            stats.occupy("ras_logical_depth", self.ras.logical, None, cycles)
            stats.occupy("ras_valid_entries", self.ras.physically_valid(),
                         None if self.ras.unbounded else self.ras.depth, cycles)
        p = self.predictors
        if p.l1 is not None and p.l1.extended_capacity:
            stats.occupy("ebtb", len(p.l1.extended), p.l1.extended_capacity, cycles)
            stats.occupy("ebtb_referenced", p.l1.extended_referenced, p.l1.extended_capacity, cycles)
            stats.occupy("ebtb_orphaned", len(p.l1.extended) - p.l1.extended_referenced,
                         p.l1.extended_capacity, cycles)
        if self.decoupled:
            stats.occupy("hdp_inflight", len(self.hdp_queue), None, cycles)
            stats.occupy("history_regeneration", len(self.rewalk), None, cycles)
        if p.tage is not None:
            buffer = p.tage.bypass if p.tage.policy is None else p.tage.recent
            if buffer is not None:
                stats.occupy("tage_bypass", len(buffer), buffer.capacity, cycles)
        elif p.gshare is not None and not p.len5:
            stats.occupy("gshare_bypass", len(p.gshare.bypass), p.gshare.bypass.capacity, cycles)

    def finish(self) -> None:
        p = self.predictors
        if p.tage is not None:
            self.stats.histograms["tage_useful"] = Counter({str(k): v for k, v in p.tage.useful_histogram().items()})
            for i, (spec, valid) in enumerate(zip(p.tage.tables, p.tage.valid)):
                if p.tage.rtl_compatible and p.tage.groups[i] == 1:
                    for useful, name in ((False, "valid"), (True, "useful")):
                        tags = {(row, entry.tag) for row, entry in p.tage.entries(i)
                                if not useful or entry.useful}
                        self.stats.counts[f"tage_distinct_{name}_tags:t{i}"] = len(tags)
                self.stats.counts[f"tage_valid_entries:t{i}"] = valid
                if spec["entries"] != "unlimited":
                    self.stats.counts[f"tage_rows:t{i}"] = spec["entries"]
                    self.stats.counts[f"tage_capacity:t{i}"] = spec["entries"] * p.tage.bank_records[i]
