"""Finite branch-predictor storage: BTBs, counters, GShare, TAGE, SRAM ports and write bypass.

Every structure stores a bounded number of entries indexed by hashed or partial address and history
bits, so aliasing, replacement and capacity effects appear. An ``unlimited`` size keeps the same
learning rules but indexes an exact dictionary, which removes only capacity and aliasing effects.
"""

from collections import Counter, OrderedDict
from dataclasses import dataclass, field, replace
from math import inf
from random import Random
from typing import NamedTuple
from weakref import WeakSet

from .config import EXIT_BTB_SCORES, UNLIMITED, limit
from .predictor_hardware import exit_ways
from .tage_training import RecentTaggedWrites, TaggedWrite, TrainingMetadata


def mask(bits: int) -> int:
    return (1 << bits) - 1


def fold(history: int, length: int, bits: int) -> int:
    """XOR-fold the youngest ``length`` history bits into ``bits`` bits (TAGE folded history)."""
    if bits <= 0:
        return 0
    history &= mask(length)
    folded = 0
    while history:
        folded ^= history & mask(bits)
        history >>= bits
    return folded


def index_bits(entries: int | float) -> int:
    return 0 if entries == inf else max(0, (int(entries) - 1).bit_length())


class Ports:
    """Per-cycle SRAM port budget; a single-ported array shares the read budget with writes."""

    def __init__(self, spec: dict):
        self.reads = limit(spec["read_ports"])
        self.writes = limit(spec["write_ports"])
        self.single = spec["single_port"]
        self.cycle = -1
        self.used_reads = self.used_writes = 0

    def _roll(self, cycle: int) -> None:
        if cycle != self.cycle:
            self.cycle, self.used_reads, self.used_writes = cycle, 0, 0

    def read(self, cycle: int) -> bool:
        self._roll(cycle)
        used = self.used_reads + self.used_writes if self.single else self.used_reads
        if used >= self.reads:
            return False
        self.used_reads += 1
        return True

    def write(self, cycle: int) -> bool:
        self._roll(cycle)
        used, budget = ((self.used_reads + self.used_writes, self.reads) if self.single
                        else (self.used_writes, self.writes))
        if used >= budget:
            return False
        self.used_writes += 1
        return True


class Bypass:
    """Recently written values, consulted before stale prediction-time metadata during training."""

    def __init__(self, entries: int | str, *, refresh_on_hit: bool = True):
        self.refresh_on_hit = refresh_on_hit
        self.capacity = limit(entries)
        self.values: OrderedDict = OrderedDict()

    def get(self, key):
        return self.values.get(key) if self.capacity else None

    def put(self, key, value) -> None:
        if not self.capacity:
            return
        if self.refresh_on_hit:
            self.values.pop(key, None)
        self.values[key] = value
        if len(self.values) > self.capacity:
            self.values.popitem(last=False)

    def __len__(self) -> int:
        return len(self.values)


class Assoc:
    """Set-associative tagged storage with LRU, tree-PLRU, FIFO, score, hash or random replacement."""

    def __init__(self, sets: int | str, ways: int | str, policy: str, rng: Random):
        self.unbounded = UNLIMITED in (sets, ways)
        self.sets = limit(sets)
        self.ways = 1 if self.unbounded else ways
        self.policy = policy
        self.rng = rng
        self.lines: dict[int, list] = {}
        self.state: dict[int, list | int] = {}

    def _line(self, index: int) -> list:
        line = self.lines.get(index)
        if line is None:
            line = self.lines[index] = [None] * self.ways
            self.state[index] = list(range(self.ways)) if self.policy == "lru" else 0
        return line

    def _touch(self, index: int, way: int) -> None:
        if self.policy == "lru":
            order = self.state[index]
            order.remove(way)
            order.append(way)
        elif self.policy == "plru" and self.ways > 1:
            # Tree bits point away from the most recently used half.
            bits, node, low, high = self.state[index], 1, 0, self.ways
            while high - low > 1 and node < self.ways:
                mid = (low + high) // 2
                right = way >= mid
                bits = bits | (1 << node) if not right else bits & ~(1 << node)
                node, low, high = (2 * node + right, mid if right else low, high if right else mid)
            self.state[index] = bits

    def _victim(self, index: int, line: list, tag: int, tag_bits: int) -> int:
        free = next((way for way, item in enumerate(line) if item is None), None)
        if free is not None:
            return free
        if self.policy == "lru":
            return self.state[index][0]
        if self.policy in ("fifo", "score"):
            way = self.state[index]
            if self.policy == "score":
                # Single-exit scores live beside the tags. Rotate ties from the FIFO pointer.
                scores = [next(iter(row.values())).counter for _, row in line]
                way = min(range(self.ways), key=lambda i: (scores[i], (i - way) % self.ways))
            self.state[index] = (way + 1) % self.ways
            return way
        if self.policy == "random":
            return self.rng.randrange(self.ways)
        if self.policy == "hash":
            # Fold the incoming and all resident tags at the live directory.
            tags = tag
            for resident, _ in line:
                tags = tags << tag_bits | resident
            return fold(tags, tag_bits * (self.ways + 1), index_bits(self.ways))
        bits, node, low, high = self.state[index], 1, 0, self.ways
        while high - low > 1 and node < self.ways:
            mid = (low + high) // 2
            right = bool(bits & (1 << node))
            node, low, high = (2 * node + right, mid if right else low, high if right else mid)
        return low

    @staticmethod
    def matching_way(line: list, tag: int) -> int | None:
        return next((way for way, item in enumerate(line) if item is not None and item[0] == tag), None)

    def remove(self, index: int, tag: int) -> None:
        line = self.lines.get(index, [])
        way = self.matching_way(line, tag)
        if way is not None:
            line[way] = None


def displacement(pc: int, target: int) -> int:
    """Signed RV64 byte difference, including wrap through address zero."""
    delta = (target - pc) & mask(64)
    return delta - (1 << 64) if delta >= 1 << 63 else delta


def displacement_width(delta: int) -> int:
    """Minimum signed byte width, including the sign bit."""
    return (delta if delta >= 0 else ~delta).bit_length() + 1


@dataclass(frozen=True, slots=True)
class BTBEntry:
    kind: str
    target: int          # Signed short displacement, or unused when extended.
    counter: int
    extended: bool = False
    cfi: str | None = None
    shared: bool = False
    always_taken: bool = False
    diagnostic_key: int | None = None  # Source shadow for partial-tag alias counts only.


class BTBHit(NamedTuple):
    kind: str
    target: int
    taken: bool
    way: int
    counter: int
    extended: bool
    cfi: str
    source_alias: bool = False
    always_taken: bool = False


class ExtendedTarget(NamedTuple):
    owner: tuple[int, ...]
    payload: int
    source_bundle: int  # Diagnostic full identity, never used for reduced-owner matching.
    set_index: int
    way: int
    slot: int


class BTB:
    """Tagged rows with per-slot targets and a direct-mapped, owner-checked overflow bank."""

    def __init__(self, spec: dict, *, sets: int | str, ways: int | str, granule: int, block_bytes: int,
                 rng: Random, extended: int | str = 0, counter_bits: int = 2, level_one: bool = False,
                 pc_mode: str = "bundle"):
        self.pc_mode = pc_mode
        self.level = "l1" if level_one else "l0"
        self.store = Assoc(sets, ways, spec["replacement"], rng)
        self.granule = granule
        self.block_bytes = block_bytes
        self.layout = spec.get("layout", "per_slot")
        self.training = spec.get("training", "counter")
        self.split = spec.get("split_target", False)
        self.per_bundle = spec["organization"] == "per_bundle"
        self.tag_bits = spec["tag_bits"]
        self.offset_bits = spec["offset_bits"]
        self.extended_capacity = limit(extended)
        self.extended_bits = spec.get("extended_offset_bits", "full")
        self.extended_owner = spec.get("extended_owner", "full")
        self.extended: dict[int, ExtendedTarget] = {}
        self.extended_referenced = 0
        self.counter_max = mask(counter_bits)
        self.counter_mid = 1 << (counter_bits - 1)
        self.bias_filter = False
        self.snapshot_counters = level_one and spec.get("rtl_compatible", False)
        self.recent = [None, None]
        self.insert = 0
        self.cycle = -1
        self.old_rows: dict = {}
        self.old_plru: dict = {}
        self.old_extended: dict = {}
        self.reads: Counter = Counter()
        self.writes: Counter = Counter()

    def address(self, pc: int) -> int:
        return pc // (self.block_bytes if self.per_bundle and self.pc_mode == "bundle" else self.granule)

    def key(self, pc: int) -> tuple[int, int]:
        address = self.address(pc)
        if self.store.unbounded:
            return address, 0
        sets = int(self.store.sets)
        return address % sets, (address // sets) & mask(self.tag_bits)

    def slot(self, pc: int) -> int:
        return pc % self.block_bytes // self.granule if self.per_bundle else 0

    def extended_index(self, index: int) -> int:
        return index if self.extended_capacity == inf else index % int(self.extended_capacity)

    def owner(self, pc: int, index: int, tag: int, way: int, slot: int) -> tuple[int, ...]:
        if self.extended_owner == "full":
            return self.address(pc), way, slot
        residual = index // int(self.extended_capacity)
        if self.extended_owner == "l1":
            return tag, residual, way, slot
        return (residual, way) if self.layout == "single" else (residual, way, slot)

    def extent_is_referenced(self, ext_index: int) -> bool:
        """Count a resident word when its published physical column is still live."""
        resident = self.extended.get(ext_index)
        if resident is None:
            return False
        line = self.store.lines[resident.set_index][resident.way]
        return line is not None and bool(
            (entry := line[1].get(resident.slot)) and entry.extended)

    def _begin_cycle(self, cycle: int | None) -> None:
        if cycle != self.cycle:
            self.cycle = cycle
            self.old_rows.clear()
            self.old_plru.clear()
            self.old_extended.clear()
            self.reads.clear()
            self.writes.clear()

    def predict_bundle(self, pcs, stats: Counter, cycle: int | None = None, *, fetch_pc=None) -> tuple[list, set]:
        """Read the arrays before same-cycle writes, independent of caller order."""
        self._begin_cycle(cycle)
        seen = set()
        read_ways = set()
        hits, rejected = [], set()
        # One directory lookup per request. The payload still addresses physical slots.
        source = None
        for pc in pcs:
            if fetch_pc is None and self.pc_mode == "fetch_start":
                fetch_pc = pc
            # Without an explicit request the legacy API also accepts a batch
            # of unrelated PC probes. Keep those addresses independent.
            request = fetch_pc if self.per_bundle and fetch_pc is not None else pc
            if pc < request:
                hits.append(None)
                continue
            if source != request:
                source = request
                index, tag = self.key(source)
                line = self.old_rows.get(index, self.store.lines.get(index, []))
                way = self.store.matching_way(line, tag)
            slot = self.slot(pc)
            entry = line[way][1].get(slot) if way is not None else None
            hits.append(None)
            if way is not None and (index, way) not in read_ways and self.snapshot_counters:
                read_ways.add((index, way))
                stats[f"l1_way_reads:{way}"] += 1
            if self.extended_capacity:
                ext_index = self.extended_index(index)
                if ext_index not in seen:
                    seen.add(ext_index)
                    stats["ebtb_lookup_requests"] += 1
                    if cycle is not None:
                        self.reads[ext_index] += 1
                        stats["ebtb_collisions"] += self.writes[ext_index]
            if entry is None:
                continue
            if index not in self.old_rows:
                if cycle is not None and self.snapshot_counters and self.store.policy == "plru":
                    self.old_plru.setdefault(index, self.store.state[index])
                self.store._touch(index, way)
            if entry.diagnostic_key is not None and entry.diagnostic_key != self.address(source):
                start = "interior" if request % self.block_bytes else "aligned"
                stats[f"{self.level}_partial_aliases:{start}"] += 1
            source_alias = False
            if entry.shared:
                # The extension is a separately masked column in this same way.
                extension = line[way][1].get("extension")
                if extension is None or extension[0] != slot:
                    stats["extension_owner_misses"] += 1
                    continue
                stats["extension_hits"] += 1
                words = (extension[1] << 11) | entry.target
                target = (pc + (((words ^ (1 << 20)) - (1 << 20)) << 2)) & mask(64)
            elif entry.extended:
                stats["ebtb_candidates"] += 1
                resident = self.old_extended.get(ext_index, self.extended.get(ext_index))
                if resident is None or resident.owner != self.owner(source, index, tag, way, slot):
                    stats["ebtb_owner_misses"] += 1
                    stats["ebtb_owner_mismatches"] += resident is not None
                    if resident is not None:
                        physical_match = (resident.set_index, resident.way, resident.slot) == (index, way, slot)
                        stats["ebtb_physical_conflicts"] += not physical_match
                        stats["ebtb_source_rejections"] += physical_match
                    rejected.add(pc)
                    continue
                stats["ebtb_owner_hits"] += 1
                source_alias = resident.source_bundle != self.address(source)
                stats["ebtb_source_alias_hits"] += source_alias
                target = resident.payload if self.extended_bits == "full" else (pc + resident.payload) & mask(64)
                if self.split:
                    target = (resident.payload << 13) | (entry.target << 2)
            else:
                target = (pc + entry.target) & mask(64)
            taken = self.training != "counter" or entry.kind != "branch" or entry.counter >= self.counter_mid
            hits[-1] = BTBHit(entry.kind, target, taken,
                              way, entry.counter, entry.extended, entry.cfi or entry.kind, source_alias,
                              entry.always_taken)
        return hits, rejected

    def predict(self, pc: int, cycle: int | None = None, *, fetch_pc=None) -> BTBHit | None:
        return self.predict_bundle((pc,), Counter(), cycle, fetch_pc=fetch_pc)[0][0]

    def train(self, pc: int, kind: str, taken: bool, target: int, stats: Counter, name: str,
              cycle: int | None = None, saved: BTBHit | None = None, cfi: str | None = None,
              *, fetch_pc=None) -> None:
        self._begin_cycle(cycle)
        source = fetch_pc if self.pc_mode == "fetch_start" and fetch_pc is not None else pc
        index, tag = self.key(source)
        slot = self.slot(pc)
        line = self.store.lines.get(index, [])
        way = self.store.matching_way(line, tag)
        existing = way is not None
        single = self.layout == "single"
        shared = self.layout == "shared"
        if shared and kind != "branch":
            kind = cfi = "jump"
        if single:
            # Slot and type live with the directory for training admission.
            occupant = line[way][1].get(slot) if existing else None
            matching = occupant is not None and (occupant.cfi or occupant.kind) == (cfi or kind)
            if not taken and (not matching or (self.training == "taken" and not self.bias_filter)):
                stats[name + "_ignored_not_taken"] += 1
                return
        delta = displacement(pc, target)
        needed = displacement_width(delta)
        far = needed > self.offset_bits
        medium = shared and kind == "jump" and far and needed <= 23
        far = far and not medium
        aligned = target % 4 == 0
        extended_fits = self.extended_bits == "full" or needed <= self.extended_bits
        usable = aligned and (not far or (self.extended_capacity and extended_fits))
        if shared and kind == "branch" and far:
            # Only the four short conditional states exist in the shared encoding.
            usable = False
        if far and aligned and self.extended_capacity:
            stats["ebtb_far_training"] += 1
            stats["ebtb_range_rejections"] += not extended_fits
        if not usable:
            stats[name + "_unstorable_targets"] += 1
            stats[name + "_misaligned_targets"] += not aligned
            if not existing or (single and occupant is None):
                return

        if cycle is not None:
            self.old_rows.setdefault(index, list(line))
            # The synchronous training port wins a same-set PLRU collision in either call order.
            if index in self.old_plru:
                self.store.state[index] = self.old_plru.pop(index)
        line = self.store._line(index)
        if not existing:
            way = self.store._victim(index, line, tag, self.tag_bits)
        row = line[way][1].copy() if existing else {}
        coord = (index, way, slot)
        prior = row.get(slot)
        if self.training != "counter":
            initial, maximum = EXIT_BTB_SCORES[self.training]
            score = initial
            if not usable:
                self.delete(source)
                stats[name + "_invalidations"] += 1
                return
            if row:
                old_slot, old = next(iter(row.items()))
                # A later exit need not penalize the earlier branch a second time after its NT.
                if self.training in ("dominant", "guard", "fast_nt") and slot > old_slot:
                    stats[name + "_retained"] += 1
                    return
                changed = self.level == "l0" and old.target != delta
                if not taken or not matching or (self.training == "xs" and changed):
                    penalty = 1
                    if (self.training == "early" and slot < old_slot) or (self.training == "fast_nt" and not taken):
                        penalty = 2
                    if self.training == "jump" and kind != "branch":
                        penalty = maximum
                    if self.training == "taken" and not taken:
                        penalty = 0  # Update the separately enabled bias flag only.
                    left = old.counter - penalty
                    if left > 0:
                        # Directory only. Never read the L1 payload or republish a displaced EBTB word.
                        row[old_slot] = replace(old, counter=left, always_taken=old.always_taken and taken)
                        line[way] = tag, row
                        stats[name + "_retained"] += 1
                        return
                    if not taken or self.training == "xs":
                        self.delete(source)
                        stats[name + "_invalidations"] += 1
                        return
                elif changed:
                    # L0 offsets are registers. L1 always refreshes the payload without a second read.
                    score = old.counter - 1 if old.counter > 1 else initial
                    stats[name + "_changed_targets"] += 1
                else:
                    score = min(maximum, old.counter + 1)
        stats[name + "_payload_writes"] += 1
        if self.snapshot_counters:
            stats[f"l1_way_writes:{way}"] += 1
        if self.snapshot_counters and not single:
            invalidated = [cell is not None and not existing and cell[0][:2] == coord[:2]
                           for cell in self.recent]
            matched = next((i for i, cell in enumerate(self.recent)
                            if cell is not None and not invalidated[i] and cell[0] == coord), None)
            base = self.recent[matched][1] if matched is not None else None
            if base is None and existing and saved is not None and saved.way == way and saved.kind == "branch":
                base = saved.counter
        else:
            base = prior.counter if prior is not None and prior.kind == "branch" else None
        counter = (self.counter_mid if taken else self.counter_mid - 1) if base is None else (
            min(self.counter_max, max(0, base + (1 if taken else -1))))
        start = "interior" if (fetch_pc if fetch_pc is not None else pc) % self.block_bytes else "aligned"
        if not existing and line[way] is not None:
            stats[f"{self.level}_row_conflicts:{start}"] += 1
        if single:
            stats[f"{self.level}_exit_conflicts:{start}"] += bool(row and not matching)
            stats[name + "_exit_replacements"] += bool(row and not matching)
            row.clear()
        if usable:
            payload = delta
            if medium:
                old = row.get("extension")
                stats["extension_displacements"] += old is not None and old[0] != slot
                stats["extension_writes"] += 1
                row["extension"] = (slot, (delta >> 13) & mask(10))
                payload = (delta >> 2) & mask(11)
            elif far:
                payload = (target >> 2) & mask(11) if self.split else 0
            if self.training != "counter":
                counter = score
            elif kind != "branch" and self.layout != "per_slot":
                counter = self.counter_mid
            row[slot] = BTBEntry(kind, payload, counter,
                                 far, cfi, medium,
                                 self.bias_filter and kind == "branch" and taken and
                                 (not matching or prior.always_taken), self.address(source))
        else:
            row.pop(slot, None)

        ext_index = self.extended_index(index) if self.extended_capacity else None
        was_referenced = ext_index is not None and self.extent_is_referenced(ext_index)
        if usable and far:
            old = self.extended.get(ext_index)
            owner = self.owner(source, index, tag, way, slot)
            if cycle is not None:
                self.old_extended.setdefault(ext_index, old)
                self.writes[ext_index] += 1
                stats["ebtb_collisions"] += self.reads[ext_index]
            stats["ebtb_writes"] += 1
            stats["ebtb_allocations"] += old is None
            stats["ebtb_replacements"] += old is not None and old.owner != owner
            stats["ebtb_overwrites"] += old is not None
            self.extended[ext_index] = ExtendedTarget(
                owner, ((target & mask(64)) >> (13 if self.split else 0)) if self.extended_bits == "full" else delta,
                self.address(source), index, way, slot)
        if not existing:
            stats[name + "_replacements"] += line[way] is not None
            stats[name + "_allocations"] += 1
        line[way] = (tag, row)
        if ext_index is not None:
            self.extended_referenced += self.extent_is_referenced(ext_index) - was_referenced
        self.store._touch(index, way)
        if self.snapshot_counters and not single:
            for i, invalidate in enumerate(invalidated):
                if invalidate:
                    self.recent[i] = None
            slot = self.insert if matched is None else matched
            self.recent[slot] = (coord, counter) if usable and kind == "branch" else None
            if matched is None:
                self.insert ^= 1

    def delete(self, pc: int) -> None:
        index, tag = self.key(pc)
        if not self.extended_capacity:
            self.store.remove(index, tag)
            return
        ext_index = self.extended_index(index)
        before = self.extent_is_referenced(ext_index)
        self.store.remove(index, tag)
        self.extended_referenced += self.extent_is_referenced(ext_index) - before


class Counters:
    """Saturating counters; finite arrays alias by index, unlimited tables use exact keys."""

    def __init__(self, entries: int | str, bits: int, initial: int | None = None):
        self.unbounded = entries == UNLIMITED
        self.entries = limit(entries)
        self.max = mask(bits)
        self.mid = 1 << (bits - 1)
        self.initial = self.mid - 1 if initial is None else initial
        self.values: dict = {}

    def get(self, index) -> int:
        return self.values.get(index, self.initial)

    def set(self, index, value: int) -> None:
        self.values[index] = max(0, min(self.max, value))

    def update(self, value: int, taken: bool) -> int:
        return min(self.max, value + 1) if taken else max(0, value - 1)


class SharedBIM(Counters):
    """One prediction plane and one H plane, indexed by four adjacent rows per lane."""

    def __init__(self, entries, lanes):
        super().__init__(entries, 2)
        self.hysteresis = {}
        self.row_mask = 3 * lanes

    def group(self, index):
        return index & ~self.row_mask

    def get(self, index):
        high = self.values.get(index, self.initial >> 1)
        return high * 2 + self.hysteresis.get(self.group(index), self.initial & 1)

    def set(self, index, value):
        value = min(3, max(0, value))
        self.values[index] = value >> 1
        self.hysteresis[self.group(index)] = value & 1

    def forward(self, bypass, index, saved, stats):
        # The same one-write grant updates both planes. Keep both bypass copies coherent.
        for key, previous in bypass.values.items():
            if key != index and self.group(key) == self.group(index):
                stats["bim_sibling_forwards"] += 1
                return (saved & 2) | (previous & 1)
        return saved


class Bimodal:
    """PC-indexed direction counters read with the L1 BTB."""

    def __init__(self, spec: dict, granule: int):
        self.table = Counters(spec["entries"], spec["counter_bits"])
        self.ports = Ports(spec)
        self.granule = granule

    def index(self, pc: int):
        address = pc // self.granule
        return address if self.table.unbounded else address % int(self.table.entries)

    def predict(self, pc: int) -> tuple[bool, tuple]:
        index = self.index(pc)
        value = self.table.get(index)
        return value >= self.table.mid, (index, value)

    def train(self, meta: tuple, taken: bool) -> None:
        index, _ = meta
        self.table.set(index, self.table.update(self.table.get(index), taken))


def train_counter(table: Counters, bypass: Bypass, key, saved: int, taken: bool, stats: Counter, name: str) -> None:
    """Read-modify-write without a training read port: use bypass, else the saved prediction value."""
    current = table.get(key)
    fresh = bypass.get(key)
    if fresh is not None:
        stats[name + "_bypass_hits"] += 1
        base = fresh
    else:
        base = saved
        if saved != current:
            stats[name + "_lost_updates"] += 1
    if saved != current:
        stats[name + "_stale_metadata"] += 1
    if isinstance(table, SharedBIM):
        base = table.forward(bypass, key, base, stats)
    value = table.update(base, taken)
    if isinstance(table, SharedBIM):
        for index, previous in bypass.values.items():
            if table.group(index) == table.group(key):
                bypass.values[index] = (previous & 2) | (value & 1)
    table.set(key, value)
    bypass.put(key, value)


class GShare:
    """Global-history XOR PC counters; history is speculative or committed (LEN5 RTL)."""

    def __init__(self, spec: dict, granule: int, block_bytes: int, fetch_width: int, *, rtl=False):
        self.spec = spec
        self.table = Counters(spec["entries"], spec["counter_bits"])
        self.ports = Ports(spec)
        self.bypass = Bypass(spec["bypass_entries"], refresh_on_hit=not rtl)
        if rtl:
            self.table.initial = self.table.mid
        self.granule = granule
        self.block_bytes = block_bytes
        self.fetch_width = fetch_width
        self.length = spec["history_length"]
        self.committed = spec["history"] == "committed"
        self.committed_history = 0
        self.bits = index_bits(self.table.entries)

    def index(self, pc: int, history: int):
        history &= mask(self.length)
        if self.table.unbounded:
            return pc, history
        if self.spec["organization"] == "per_bundle":
            rows = max(1, int(self.table.entries) // self.fetch_width)
            row_bits = index_bits(rows)
            hashed = fold(history, self.length, row_bits) if self.spec["history_compression"] == "xor_fold" else history
            row = ((pc // self.block_bytes) ^ hashed) % rows
            return row * self.fetch_width + (pc % self.block_bytes) // self.granule % self.fetch_width
        hashed = fold(history, self.length, self.bits) if self.spec["history_compression"] == "xor_fold" else history
        return ((pc // self.granule) ^ hashed) % int(self.table.entries)

    def predict(self, pc: int, history: int) -> tuple[bool, tuple]:
        if self.committed:
            history = self.committed_history
        index = self.index(pc, history)
        value = self.table.get(index)
        return value >= self.table.mid, (index, value)

    def train(self, pc: int, meta: tuple, taken: bool, stats: Counter) -> None:
        index, saved = meta
        if self.spec["train_index"] == "recompute":
            # LEN5 RTL: the write index uses the history at training time (R08 Policy A).
            index = self.index(pc, self.committed_history if self.committed else 0)
            saved = self.table.get(index)
        train_counter(self.table, self.bypass, index, saved, taken, stats, "gshare")
        if self.committed:
            self.committed_history = ((self.committed_history << 1) | taken) & mask(max(1, self.length))


class SlotTag(NamedTuple):
    # In version B the physical slot travels with the tag, including in bypass.
    tag: int
    slot: int


@dataclass(slots=True)
class TageEntry:
    tag: int | SlotTag
    counter: int
    useful: int


RECORD_MASKS = (0b001, 0b010, 0b100, 0b011, 0b101, 0b110)


def encode_slot(bank: int, slot: int) -> tuple[int, int]:
    """The record parity supplies the bit omitted from the two-bit slot code."""
    m = RECORD_MASKS[bank]
    bit = m & -m
    return (slot & m).bit_count() & 1, (slot & (bit - 1)) | ((slot >> 1) & -bit)


def decode_slot(bank: int, record: int, code: int) -> int:
    m = RECORD_MASKS[bank]
    bit = m & -m
    partial = (code & (bit - 1)) | ((code & -bit) << 1)
    return partial | ((record ^ ((partial & m).bit_count() & 1)) * bit)


@dataclass
class TagGroup:
    tag: int
    useful: int
    # Presence is valid. Two-record rows hold (compressed slot code, counter).
    counters: dict[int, int | tuple[int, int]]

    def record(self, bank, index):
        if index not in self.counters:
            return None
        code, counter = self.counters[index]
        return TageEntry(SlotTag(self.tag, decode_slot(bank, index, code)), counter, self.useful)


@dataclass(eq=False)
class ExitGuard:
    """Shared by the conditional snapshots of a single fetch until they drain."""
    indices: tuple
    stale: int = 0
    watched: tuple = ()
    dirty: int = 0
    reasons: dict = field(default_factory=dict)  # Diagnostics only.
    original_tags: tuple = ()  # Diagnostic oracle for compressed victim snapshots.


class ExitRows(list):
    """One selected payload per bank after parallel way comparison."""

    def __init__(self):
        super().__init__()
        self.ways = []
        self.distinct = 0
        self.conflicts = self.aliases = 0
        self.origins = []  # Diagnostics only


class TAGE:
    """BOOM-inspired TAGE with folded history, provider/alternate selection and usefulness aging."""

    def __init__(self, spec: dict, granule: int, rng: Random, columns: int = 1, *, pc_mode="bundle"):
        self.pc_mode = pc_mode
        self.single = spec.get("single_table", False)
        self.two = spec.get("record_mode") == "two"
        self.positive = spec.get("positive")
        self.sequence = spec.get("sequence")
        self.rules = spec.get("training") or {}
        self.visibility = self.rules.get("visibility", "snapshot")
        self.live = self.visibility != "snapshot"
        self.fresh = self.visibility in ("strict", "context")
        self.live_base = self.fresh or self.visibility in ("all", "reselect") or self.rules.get("base") == "register"
        self.experiment = spec.get("experiment") or {}
        self.phase_mask = self.experiment.get("skip_mask") in ("chron","phase")
        self.sc = None
        if spec.get("corrector"):
            if "metadata" in spec["corrector"]:
                from .metasc import MetadataSC
                self.sc = MetadataSC(spec["corrector"])
            elif "minimal" in spec["corrector"]:
                from .minsc import Minimal
                self.sc = Minimal(spec["corrector"])
            elif "selector" in spec["corrector"]:
                from .selection import ExitSelector
                self.sc = ExitSelector(spec["corrector"])
            else:
                from .statistical import Corrector
                self.sc = Corrector(spec["corrector"])
        self.suffix_preference = 0
        self.fold_pc = (self.positive or self.sequence or {}).get("fold", False)
        self.agree = bool(self.sequence and self.sequence["agree"])
        self.transition = bool(self.sequence and self.sequence["transition"])
        self.slot_proposals = bool(self.positive and self.positive["family"] == "slots")
        self.slot_tagged = spec.get("record_mode") == "slot_packed"
        self.exit = spec.get("record_mode") in ("exit_packed", "exit")
        self.packed = self.slot_tagged or spec.get("record_mode") == "exit_packed"
        self.chooser = 0
        self.nt_mode = spec.get("exit_tage_nt_mode", "taken_only")
        self.spec = spec
        self.rtl_compatible = spec.get("rtl_compatible", False)
        self.allocation_mask = 0xff  # RTL reset value of the bundle allocation LFSR.
        self.last_age_cycle = None
        self.tables = spec["tables"]
        self.storage: list[dict] = [{} for _ in self.tables]
        sizes = spec.get("tag_group_size", 1)
        self.groups = sizes if isinstance(sizes, list) else [sizes] * len(self.tables)
        self.age_periods = [128 if self.rules.get("age") == "fast" or
                            (self.rules.get("age") == "tail" and t["history_length"] >= 32)
                            else 2048 for t in self.tables]
        self.next_age = [t["entries"] + period if isinstance(t["entries"], int) else inf
                         for t, period in zip(self.tables, self.age_periods)]
        self.age_steps = [0] * len(self.tables)
        self.pressure = [0] * len(self.tables) if self.experiment.get("pressure") else None
        self.busy = set()
        # Simulation-only witness for checking joined SC/TAGE write masks.
        self.join_rows = {} if self.sc and self.sc.join else None
        self.victim_rule = self.experiment.get("victim")
        self.next_way = [dict() for _ in self.tables] if self.victim_rule == "pointer" else None
        self.valid = [0] * len(self.tables)
        self.ports = Ports(spec)
        self.policy = spec.get("training_policy")
        self.columns = columns if self.policy else 1
        self.records = 1 if self.single else self.columns
        if self.packed:
            self.records = spec["exit_tage_ways"]
            self.bank_records = exit_ways(spec)
            self.empty_rows = [(None,) * n for n in self.bank_records]
            self.guards = WeakSet()
            self.origins = {}  # Diagnostic alias shadow, never consulted by training.
        if self.two:
            self.records = 2
            self.groups = [2] * len(self.tables)
        if not self.packed:
            self.bank_records = [self.records] * len(self.tables)
        self.bypass = Bypass(spec["bypass_entries"]) if self.policy is None else None
        self.recent = None
        self.training_queues = []
        if not self.live and self.policy in ("tage_buffer", "btq_hybrid"):
            depth = spec.get("training_buffer_depth") or 2
            self.recent = RecentTaggedWrites(len(self.tables), depth, refresh_on_hit=self.policy == "btq_hybrid")
        self.allocation_rng = Random(0)
        self.allocation_rng.setstate(rng.getstate())
        self.granule = granule
        self.rng = rng
        self.counter_mid = 1 << (spec["counter_bits"] - 1)
        self.useful_max = mask(spec["useful_bits"])
        self.counter_bits = [bank.get("counter_bits", spec["counter_bits"]) for bank in self.tables]
        self.useful_bits = [bank.get("useful_bits", spec["useful_bits"]) for bank in self.tables]
        self.use_alt = 8  # Four-bit USE_ALT_ON_NA counter, initially at its midpoint.
        self.updates = 0
        self.resets = 0

    def location(self, table: int, pc: int, history: int, fetch_pc=None) -> tuple:
        spec = self.tables[table]
        length = spec["history_length"]
        start = self.pc_mode == "fetch_start"
        address = (fetch_pc if start and fetch_pc is not None else pc) // self.granule
        if spec["entries"] == UNLIMITED:
            return (address, history & mask(length)), 0
        bits = index_bits(spec["entries"])
        if self.rtl_compatible:
            bundle = address if start else address // self.columns
            tag_bits = spec["tag_bits"]
            row_key = bundle ^ (bundle >> bits) if self.fold_pc else bundle
            if (perm := self.experiment.get("index")):
                if perm == "spread" or (perm == "deep" and table >= 3):
                    row_key ^= bundle >> (bits+1)
                elif perm == "stride":
                    row_key ^= (bundle>>3) ^ (bundle>>(bits+2))
                elif perm == "swizzle":
                    row_key = ((bundle << 3) ^ (bundle >> max(0,bits-3)) ^ (bundle >> (bits+1)))
            if table == 3 and (mode := self.experiment.get("hash", "original")) != "original":
                lo, hi = history & 255, history >> 8 & 255
                row = (row_key ^ lo ^ hi) & mask(bits)
                if mode == "upper":
                    folded = hi
                elif mode == "independent":
                    # Multiply by x modulo x^8+x^4+x^3+x+1. With lo^hi
                    # as row, no two different 16-bit histories map alike.
                    folded = lo ^ ((hi<<1)&255) ^ (27 if hi&128 else 0)
                else:
                    folded = lo ^ (hi>>1) ^ ((hi&1)<<7)
                return row, ((bundle>>bits)^folded) & mask(tag_bits)
            return ((row_key ^ fold(history, length, bits)) & mask(bits),
                    ((bundle >> bits) ^ fold(history, length, tag_bits)) & mask(tag_bits))
        index = (address ^ (address >> bits) ^ fold(history, length, bits)) % spec["entries"]
        tag_bits = spec["tag_bits"]
        tag = (address ^ fold(history, length, tag_bits) ^ (fold(history, length, tag_bits - 1) << 1)) & mask(tag_bits)
        return index, tag

    def begin_bundle(self, position=None) -> None:
        if self.phase_mask:
            # Eight wires from the speculative history ring. A flush restores
            # this phase automatically, even when it changes lookup count.
            pos = position & 255
            self.allocation_mask = pos ^ (pos >> 3) ^ ((pos << 5) & 255) ^ (pos >> 6)
        elif self.rtl_compatible and not self.fresh:
            self.allocation_mask = (self.allocation_mask >> 1) ^ (0xfa if self.allocation_mask & 1 else 0)

    def midpoint(self, bank: int | None) -> int:
        if self.slot_tagged:
            return 0
        return self.counter_mid if bank is None else 1 << (self.counter_bits[bank] - 1)

    def taken(self, counter: int, bank: int | None = None) -> bool:
        return counter >= self.midpoint(bank)

    def _victim(self, ways, bank=None, row=None, tag=None, pc=None):
        empty = next((i for i, entry in enumerate(ways) if entry is None), None)
        if empty is not None:
            return empty
        if len(ways)>1 and self.victim_rule:
            # Rotate equal-U candidates. No update on speculative demand.
            if self.next_way is not None:
                start = self.next_way[bank].get(row,0)
            elif self.victim_rule == "pc":
                start = (pc>>2) ^ (pc>>5) ^ (pc>>9)
            elif self.victim_rule == "tag":
                start = tag ^ (tag>>3)
            else:
                start = self.allocation_mask >> bank
            start %= len(ways)
            available = [(start+k)%len(ways) for k in range(len(ways))
                         if not ways[(start+k)%len(ways)].useful]
            if not available:
                return start
            if self.victim_rule == "slot":
                # Partition pressure with existing slot metadata. Prefer
                # transient entries from overrepresented physical exits.
                return max(available, key=lambda i: sum(e.tag.slot==ways[i].tag.slot for e in ways))
            if self.victim_rule == "rank":
                return min(available,key=lambda i: self._exit_confidence(ways[i].counter))
            return available[0]
        if self.spec.get("exit_tage_victim") == "weak":
            return min((i for i, entry in enumerate(ways) if not entry.useful),
                       key=lambda i: self._exit_confidence(ways[i].counter), default=0)
        return next((i for i, entry in enumerate(ways) if not entry.useful), 0)

    def read_rows(self, fetch_pc, history, cycle):
        """Capture one row snapshot per bank for the whole response."""
        rows = ExitRows() if self.packed else []
        for bank, spec in enumerate(self.tables):
            row, tag = self.location(bank, fetch_pc, history)
            if self.packed:
                if self.transition:
                    # Reuse the tag-history fold. A different residue proves the
                    # history has a transition. A matching residue is ambiguous.
                    length, width = spec["history_length"], spec["tag_bits"]
                    residue = fold(history, length, width)
                    if residue not in (0, fold(mask(length), length, width)):
                        rows.distinct |= 1 << bank
                # One row read. A matching tag, even an ineligible exit, precludes allocation.
                readable = cycle is None or cycle > spec["entries"]
                empty = self.empty_rows[bank]
                ways = self.storage[bank].get(row, empty) if readable else empty
                if self.slot_tagged:
                    rows.append((row, tag, tuple(replace(e) if e else None for e in ways)))
                    rows.conflicts += bool(any(ways) and all(not e or e.tag.tag != tag for e in ways))
                    continue
                matches = [i for i, e in enumerate(ways) if e and e.tag.tag == tag]
                assert len(matches) <= 1, "duplicate Exit TAGE tag"
                word = fetch_pc // self.granule
                origin = (word if self.pc_mode == "fetch_start" else word // self.columns,
                          history & mask(spec["history_length"]))
                if matches:
                    way = matches[0]
                    rows.aliases += self.origins.get((bank, row, way), origin) != origin
                else:
                    rows.conflicts += any(ways)
                    way = self._victim(ways,bank,row,tag,fetch_pc)
                rows.origins.append(origin)
                rows.ways.append(way)
                rows.append((row, tag, replace(ways[way]) if ways[way] else None))
                continue
            entry = self.storage[bank].get((row, 0)) if cycle is None or cycle > spec["entries"] else None
            if self.two and entry:
                entry = replace(entry, counters=entry.counters.copy())
            elif entry:
                entry = replace(entry)
            rows.append((row, tag, entry))
        if self.packed:
            rows.guard = ExitGuard(tuple(row for row, _, _ in rows))
            if not self.slot_tagged:
                rows.guard.watched = tuple((way, bool(e and e.tag.tag == tag))
                                           for way, (_, tag, e) in zip(rows.ways, rows))
            if not self.fresh:
                self.guards.add(rows.guard)
        return rows

    def eligible_exit(self, entry, tag, bim):
        if not entry or entry.tag.tag != tag:
            return False
        # Sequence code 15 means a proven fall-through, even if slot 7 is not a branch.
        if entry.counter < 0 and (self.nt_mode == "bundle_nt" or self.sequence and entry.tag.slot == 7):
            return bool(bim)
        return entry.tag.slot in bim

    def _exit_confidence(self, counter):
        """Distance from the direction boundary, with 0 and -1 equally weak."""
        if self.nt_mode == "taken_only":
            return counter
        return counter + 1 if counter >= 0 else -counter

    def _effective_exit(self, saved, bim):
        """Apply one tagged prediction to the active, pre-cut BIM vector."""
        identity, counter, _ = saved
        if counter >= 0:
            return identity.slot
        if self.nt_mode == "bundle_nt":
            return None
        for slot, (taken, _) in bim.items():
            suppressed = slot <= identity.slot if self.nt_mode == "prefix_nt" else slot == identity.slot
            if taken and not suppressed:
                return slot
        return None

    @staticmethod
    def _merge_exit(hits, saved, bim):
        """Highest priority first. A veto applies only to lower priorities."""
        end = -1
        for bank in reversed(hits):
            identity, c, _ = saved[bank]
            if c < 0:
                end = max(end, identity.slot)
            elif identity.slot > end:
                return identity.slot
        return next((s for s, (taken, _) in bim.items() if taken and s > end), None)

    def _positive_order(self, hits, saved):
        """Lowest priority first. Slot providers are selected before cross-slot arbitration."""
        if self.slot_proposals:
            providers = {saved[i][0].slot: i for i in hits}  # increasing history
            hits = list(providers.values())

        if self.positive["confirm"]:
            # If every proposal is weak, retain a training owner on abstention.
            trusted = [i for i in hits if saved[i][1] > 1 or saved[i][2]]
            if trusted:
                hits = trusted

        def priority(i):
            identity, confidence, useful = saved[i]
            assert 1 <= confidence <= 7
            if self.positive["selection"] == "earliest":
                return -identity.slot, i
            if self.positive["selection"] == "rescue" and (confidence >= 2 or useful):
                return self.columns - identity.slot, i
            return 0, i  # longest history among unproven proposals

        return sorted(hits, key=priority)

    def _exit_bank(self, eligible, rows, stats, allocation_mask):
        admit = self.experiment.get("admit")
        if (first := self.experiment.get("admission_depth")) is not None:
            # Sample replacements in full long-history rows. LFSR bits
            # 6 and 7 are disjoint from the six bank-priority bits.
            eligible = [i for i in eligible if i<first or rows[i][2] is None
                        or allocation_mask & (1 << (i+2))]
        if self.experiment.get("skip_mask"):
            allocation_mask = self._skip_mask(rows[4][0],rows[4][1],allocation_mask)
        if admit == "fixed":
            # Deterministic skip mask from already available lookup tags.
            allocation_mask = sum((tag & 1) << i for i,(_,tag,_) in enumerate(rows))
        if admit in ("empty","weak","avoid"):
            preferred = [i for i in eligible if rows[i][2] is None or (
                admit!="empty" and self._exit_confidence(rows[i][2].counter)==1)]
            if preferred or admit=="avoid":
                eligible = preferred
        if admit == "skip3" and len(eligible)>1:
            eligible = [i for i in eligible if i!=3]
        allocation = self._masked_bank(eligible, allocation_mask)
        if self.rules.get("allocate") == "short" and eligible:
            allocation = eligible[0]
        if self.transition and allocation is not None and not rows.distinct & (1 << allocation):
            # A shorter constant suffix cannot distinguish positions in a run.
            # Save just one victim, exactly like the ordinary allocation path.
            better = next((i for i in eligible if i > allocation and rows.distinct & (1 << i)), None)
            if better is not None:
                allocation = better
                stats["sequence_transition_redirects"] += 1
        return allocation

    def predict_exit(self, rows, bim, stats):
        """One prediction per request. BIM maps active conditional slots to saved counter reads."""
        hits, saved, locations = [], [], []
        for bank, (row, tag, entry) in enumerate(rows):
            saved.append((entry.tag, entry.counter, entry.useful) if entry else None)
            locations.append(((row, rows.ways[bank] if self.packed else 0), tag))
            if entry and entry.tag.tag == tag:
                if self.eligible_exit(entry, tag, bim):
                    hits.append(bank)
                else:
                    stats["exit_ineligible_slots"] += 1
        if self.packed and hits:
            def rank(bank, policy):
                identity, c, _ = saved[bank]
                magnitude = self._exit_confidence(c)
                tier = (int(c >= 3) + int(c >= 6) if self.nt_mode == "taken_only"
                        else min(magnitude, 3))
                score = {"longest": 0, "tier": tier, "confidence": magnitude}[policy]
                return score, self.tables[bank]["history_length"], -identity.slot, -bank

            if self.positive:
                longest = hits[-1]
                hits = self._positive_order(hits, saved)
                stats["positive_order_changes"] += saved[hits[-1]][0].slot != saved[longest][0].slot
            else:
                hits.sort(key=lambda i: rank(i, self.spec["exit_tage_policy"]))
            confidence = saved[hits[-1]][1]
            stats[f"exit_confidence_{self._exit_confidence(confidence)}"] += 1
            stats["exit_negative_hits"] += confidence < 0
            if len(hits) > 1:
                stats["exit_multi_hits"] += 1
                longest = self._effective_exit(saved[max(hits)], bim)
                for policy in ("tier", "confidence"):
                    best = max(hits, key=lambda i: rank(i, policy))
                    stats["exit_disagree_" + policy] += self._effective_exit(saved[best], bim) != longest
        provider = hits[-1] if hits else None
        base = None if self.positive else next((slot for slot, (taken, _) in bim.items() if taken), None)
        winner = self._effective_exit(saved[provider], bim) if hits else base
        alt = self._effective_exit(saved[hits[-2]], bim) if len(hits) > 1 else base
        # A different slot has no provider in the slot-local model. It can
        # compete for a shorter bank even if a long-history exit was wrong.
        eligible = self._candidates(None if self.slot_proposals else provider, saved)
        extra = {}
        if self.packed:
            eligible = [i for i in eligible if not saved[i] or saved[i][0].tag != locations[i][1]]
            extra = dict(guard=rows.guard, origins=rows.origins)
        allocation = self._exit_bank(eligible, rows, stats, self.allocation_mask)
        if self.live:
            extra["mask"] = self.allocation_mask
        if self.positive and self.positive["base"] and 0 in eligible:
            allocation = 0
        use_alt = False
        if hits:
            raw = winner
            if self.positive and self.positive["confirm"] and saved[provider][1:] == (1, 0):
                winner = None
                stats["positive_abstentions"] += 1
            if self.spec.get("exit_tage_merge"):
                winner = self._merge_exit(hits, saved, bim)
                stats["exit_merge_changes"] += winner != raw
                if self.sequence:
                    # Evaluate the competing path without the primary prefix.
                    alt = self._merge_exit(hits[:-1], saved, bim)
                    raw = winner
            if self.spec.get("exit_tage_chooser"):
                _, c, u = saved[provider]
                weak = self._exit_confidence(c) == 1 and u == 0
                extra["chooser_disagree"] = weak and raw != alt
                use_alt = weak and self.chooser >= 0
                if use_alt:
                    winner = alt
            if self.spec.get("exit_tage_train_alternate") and len(hits) > 1:
                if self.experiment.get("second")=="supply":
                    # Only a tagged supplier after an open prefix contributes.
                    if saved[provider][1]<0 and winner is not None:
                        supply = next((i for i in reversed(hits[:-1])
                                       if saved[i][1]>=0 and saved[i][0].slot==winner),None)
                        if supply is not None:
                            extra["alternate_bank"] = supply
                else:
                    extra["alternate_bank"] = hits[-2]
        if self.spec.get("exit_tage_compact_snapshot"):
            # A row installation invalidates the allocation/clear guard. Only
            # a match bit per bank is needed to exclude existing contexts.
            rows.guard.original_tags = tuple(e[0] if e else None for e in saved)
            if self.sc:
                # Combinational, consumed before packing the selected lane.
                extra["sc_hits"] = tuple((saved[i][0].slot, saved[i][1]) for i in hits)
                if getattr(self.sc, "selector", False) or getattr(self.sc, "nominate", None):
                    extra["selection_hits"] = tuple((i,saved[i][0].slot,*saved[i][1:]) for i in hits)
                if self.sc.project:
                    extra["sc_project"] = tuple((e[0].slot,e[1]) for i,e in enumerate(saved)
                        if e and (self.sc.mode=="untagged" or not ((e[0].tag^locations[i][1])&3)))
            if self.experiment.get("u") in ("raw", "bounds", "common"):
                peer = saved[hits[-2]] if len(hits)>1 else None
                extra["peer"] = (peer[0].slot, peer[1]>=0) if peer else None
            extra["matched"] = sum(1 << i for i, e in enumerate(saved)
                                   if e and e[0].tag == locations[i][1])
            keep = (provider, extra.get("alternate_bank"))
            extra["victim_u"] = saved[allocation][2] if allocation is not None and saved[allocation] else 0
            saved = [e if i in keep else None for i, e in enumerate(saved)]
            locations = [(where, tag if i == allocation else None) for i, (where, tag) in enumerate(locations)]
        return dict(locations=locations, saved=saved, provider=provider, used_alt=use_alt,
                    allocation=allocation, **extra,
                    winner=winner, alternate_exit=alt, last_slot=max(bim), bim_exit=base)

    def predict(self, pc: int, history: int, base: bool, *, cycle: int | None = None,
                fetch_pc=None, rows=None, bim_counter=None) -> tuple[bool, dict]:
        column = pc // self.granule % self.columns
        if self.single:
            if rows is None:
                rows = self.read_rows(fetch_pc if fetch_pc is not None else pc, history, cycle)
            locations = []
            for i, (row, tag, word) in enumerate(rows):
                wanted = SlotTag(tag, column)
                if self.slot_tagged:
                    hits = [way for way, entry in enumerate(word) if entry and entry.tag == wanted]
                    assert len(hits) <= 1
                    record = hits[0] if hits else self._victim(word)
                else:
                    record = encode_slot(i, column)[0] if self.two else 0
                locations.append(((row, record), wanted))
        else:
            locations = [self.location(i, pc, history, fetch_pc) for i in range(len(self.tables))]
            if self.policy:
                locations = [((row, column), tag) for row, tag in locations]
        hits = []
        saved = []
        readable = [not self.rtl_compatible or cycle is None or cycle > spec["entries"]
                    for spec in self.tables]
        group_tags, group_u = {}, {}
        for i, (index, tag) in enumerate(locations):
            if self.two:
                group = rows[i][2]
                group_tags[i] = group.tag if group else None
                group_u[i] = group.useful if group else 0
                entry = group.record(i, index[1]) if group else None
            elif self.single:
                entry = rows[i][2][index[1]] if self.slot_tagged else rows[i][2]
            elif self.groups[i] > 1:
                row, slot = index
                group = self.storage[i].get((row, slot // self.groups[i])) if readable[i] else None
                group_tags[i] = group.tag if group else None
                group_u[i] = group.useful if group else 0
                entry = (TageEntry(group.tag, group.counters[slot], group.useful)
                         if group and slot in group.counters else None)
            else:
                entry = self.storage[i].get(index) if readable[i] else None
            saved.append((entry.tag, entry.counter, entry.useful) if entry else None)
            if entry is not None and entry.tag == tag:
                hits.append(i)
        provider = hits[-1] if hits else None
        alt = hits[-2] if len(hits) > 1 else None
        alt_taken = self.taken(saved[alt][1], alt) if alt is not None else base
        if provider is None:
            prediction, used_alt = base, False
        else:
            counter, useful = saved[provider][1], saved[provider][2]
            provider_taken = self.taken(counter, provider)
            mid = self.midpoint(provider)
            weak = counter in (mid - 1, mid)
            if self.single:
                policy = self.spec["direction_policy"]
                used_alt = weak and (policy == "weak_alt" or (policy == "weak_u0" and useful == 0))
            elif self.rtl_compatible:
                used_alt = weak and (alt is None or self.spec.get("weak_tagged_alt", True))
            else:
                used_alt = self.spec["use_alt_on_weak"] and weak and useful == 0 and self.use_alt >= 8
            prediction = alt_taken if used_alt else provider_taken
        meta = {"locations": locations, "saved": saved, "provider": provider, "alt": alt,
                "alt_taken": alt_taken, "base": base, "used_alt": used_alt, "prediction": prediction}
        if self.single:
            source = alt if used_alt else provider
            if source is None:
                confidence = 3 if bim_counter in (0, 3) else 0
            else:
                value = saved[source][1]
                confidence = max(value - 4, 3 - value)
            if self.slot_tagged:
                meta["guard"] = rows.guard
            meta.update(source=source, confidence=confidence,
                        weak_disagreement=provider is not None and weak and provider_taken != alt_taken)
        if self.policy:
            eligible = [bank for bank in self._candidates(provider, saved) if readable[bank]]
            if group_tags:
                meta["group_tags"] = group_tags
                meta["group_u"] = group_u
                # An invalid slot may share a useful tag, but cannot evict one.
                blocked = set()
                for bank, tag in group_tags.items():
                    if provider is not None and bank <= provider:
                        continue
                    wanted = locations[bank][1]
                    same_tag = tag == (wanted.tag if self.two else wanted)
                    if group_u[bank] and (not same_tag or (self.two and saved[bank] is not None)):
                        blocked.add(bank)
                meta["blocked"] = len(blocked)
                eligible = [b for b in eligible if b not in blocked]
            if self.rtl_compatible:
                allocation_mask = self.allocation_mask
                if self.experiment.get("skip_mask"):
                    allocation_mask = self._skip_mask(locations[4][0][0],locations[4][1],allocation_mask)
                meta["allocation"] = self._masked_bank(eligible,allocation_mask)
            else:
                meta["allocation"] = self._choose_candidate(eligible, self.allocation_rng)
        return prediction, meta

    def _skip_mask(self,row,tag,draw):
        # Substitute only allocation priority. H32's existing tag and row
        # are available together before selecting a candidate victim.
        mode = self.experiment["skip_mask"]
        if mode=="short":
            return 0
        stable = row ^ tag ^ (tag>>3)
        if mode=="chron":
            return draw
        if mode=="phase":
            return stable ^ draw
        if mode=="folded":
            return stable
        if mode=="tail":
            return (draw & 15) | (stable & 48)
        return (draw & 48) | (stable & 15)

    def _masked_bank(self, eligible, allocation_mask=None):
        bits = self.allocation_mask if allocation_mask is None else allocation_mask
        masked = [bank for bank in eligible if bits & (1 << bank)]
        return next(iter(masked or eligible), None)

    def _candidates(self, provider, saved: list) -> list[int]:
        start = 0 if provider is None else provider + 1
        return [i for i in range(start, len(self.tables)) if saved[i] is None or saved[i][2] == 0]

    @staticmethod
    def _choose_candidate(candidates: list[int], rng: Random) -> int | None:
        # Prefer the shortest free table; occasionally skip one to spread allocations.
        if not candidates:
            return None
        return candidates[1] if len(candidates) > 1 and rng.random() < .5 else candidates[0]

    def _entry(self, table: int, index, saved: tuple, stats: Counter) -> TageEntry:
        """Training-time state for one entry, from bypass or saved metadata (no extra read port)."""
        current = self.storage[table].get(index)
        fresh = self.bypass.get((table, index))
        if fresh is not None:
            stats["tage_bypass_hits"] += 1
            values = fresh
        else:
            values = saved
            if current is not None and saved != (current.tag, current.counter, current.useful):
                stats["tage_lost_updates"] += 1
        if current is not None and saved != (current.tag, current.counter, current.useful):
            stats["tage_stale_metadata"] += 1
        return TageEntry(*values)

    def _write(self, table: int, index, entry: TageEntry) -> None:
        self.valid[table] += index not in self.storage[table]
        self.storage[table][index] = entry
        self.bypass.put((table, index), (entry.tag, entry.counter, entry.useful))

    def _provider_update(self, entry: TageEntry, alternate: bool, taken: bool,
                         prediction: bool | None = None, bank: int | None = None) -> tuple[TageEntry, int]:
        mid = self.midpoint(bank)
        useful_max = self.useful_max if bank is None else mask(self.useful_bits[bank])
        provider_taken = self.taken(entry.counter, bank)
        if prediction is not None:
            provider_taken = prediction
        differs = provider_taken != alternate
        weak = entry.counter in (mid - 1, mid)
        alt_step = (1 if alternate == taken else -1) if weak and entry.useful == 0 and differs else 0
        useful = entry.useful
        if differs:
            useful = min(useful_max, useful + 1) if provider_taken == taken else max(0, useful - 1)
        if self.slot_tagged:
            counter = min(3, entry.counter + 1) if taken else max(-4, entry.counter - 1)
        else:
            counter = min(2 * mid - 1, entry.counter + 1) if taken else max(0, entry.counter - 1)
        return TageEntry(entry.tag, counter, useful), alt_step

    def _partial_credit(self, meta):
        if self.rules.get("incremental") and meta["provider"] is not None:
            return meta["slot"] < meta["saved"][meta["provider"]][0].slot
        return False

    def train(self, meta: dict, taken: bool, stats: Counter, histograms: dict,
              training: TrainingMetadata | None = None) -> None:
        if self.exit and not (taken or meta.get("sc_stop", meta["prediction"]) or meta["slot"] == meta.get("last_slot")):
            # Optional per-branch ablation. Never reinforce an unobserved exit itself.
            if not self._partial_credit(meta):
                return
            stats["exit_partial_updates"] += 1
        provider = meta["provider"]
        histograms["tage_provider"]["base" if provider is None else f"t{provider}"] += 1
        stats["tage_alt_used"] += meta["used_alt"]
        if self.policy:
            self._train_policy(meta, training, taken, stats)
        else:
            self._train_legacy(meta, taken, stats)
        self.updates += 1
        if not self.rtl_compatible and self.updates % limit(self.spec["useful_reset_period"]) == 0:
            self._age_usefulness(stats)

    def _train_legacy(self, meta: dict, taken: bool, stats: Counter) -> None:
        provider = meta["provider"]
        locations, saved = meta["locations"], meta["saved"]
        if provider is not None:
            index, _ = locations[provider]
            entry = self._entry(provider, index, saved[provider], stats)
            entry, step = self._provider_update(entry, meta["alt_taken"], taken)
            self.use_alt = max(0, min(15, self.use_alt + step))
            self._write(provider, index, entry)
        if meta["prediction"] != taken:
            start = 0 if provider is None else provider + 1
            choice = self._choose_candidate(self._candidates(provider, saved), self.rng)
            if choice is not None:
                index, tag = locations[choice]
                stats[f"tage_allocations:t{choice}"] += 1
                stats["tage_allocations"] += 1
                if index in self.storage[choice]:
                    stats["tage_replacements"] += 1
                counter = self.counter_mid if taken else self.counter_mid - 1
                self._write(choice, index, TageEntry(tag, counter, 0))
            elif start < len(self.tables):
                stats["tage_allocation_failures"] += 1
                for i in range(start, len(self.tables)):
                    index, _ = locations[i]
                    current = self.storage[i].get(index)
                    if current is not None and current.useful:
                        current.useful -= 1

    def aging_banks(self, cycle: int) -> set[int]:
        return {bank for bank, spec in enumerate(self.tables)
                if self.rtl_compatible and cycle > spec["entries"]
                and (cycle - spec["entries"]) % 2048 == 0}

    def _exit_correction(self, meta, taken):
        """Weak initial C for a proven mistake at this BTQ slot, or None if unproven."""
        if "reselected" in meta or "sc_stop" in meta:
            # A later recomputed exit is unknown after a false taken cut.
            winner = meta["winner"]
            if (taken and winner == meta["slot"]) or (not taken and (winner is None or winner > meta["slot"])):
                return None
        elif meta["prediction"] == taken:
            return None
        if taken:
            if self.positive and meta["provider"] is not None:
                # An abstaining provider can be reinforced without a duplicate allocation.
                if meta["saved"][meta["provider"]][0].slot == meta["slot"]:
                    return None
            return 1 if self.nt_mode == "taken_only" else 0
        if self.nt_mode == "taken_only":
            return None
        # A committed deciding slot proves its earlier conditional prefix fell through.
        # Only the predecode last-slot marker proves the entire request was observed.
        whole = self.nt_mode == "bundle_nt" or self.sequence and not self.sequence["partial"]
        if whole and meta["slot"] != meta.get("last_slot"):
            return None
        return -1

    def _outcome_slot(self, meta, counter):
        # 8 taken exits, 7 partial prefixes, one complete all-NT outcome.
        if self.sequence and counter < 0 and meta["slot"] == meta["last_slot"]:
            return 7
        return meta["slot"]

    def training_banks(self, meta: dict, taken: bool) -> set[int]:
        provider = meta["provider"]
        if self.live or self.rules.get("exception") in ("suffix", "free", "adaptive"):
            # One safe BTQ head, deferred maintenance. Victim may only be known at service.
            return set(range(len(self.tables)))
        if self.exit and not taken and not meta.get("sc_stop", meta["prediction"]) and (
                meta["slot"] != meta.get("last_slot") or (self.nt_mode == "taken_only" and not self.positive)):
            return {provider} if self._partial_credit(meta) else set()
        banks = {provider} if provider is not None else set()
        if "alternate_bank" in meta:
            banks.add(meta["alternate_bank"])
        allocate = meta["prediction"] != taken
        if self.exit:
            allocate = self._exit_correction(meta, taken) is not None
            if self.experiment.get("feedback") and "sc_stop" in meta:
                allocate |= meta["sc_stop"] != taken
        if allocate:
            if (candidate := meta["allocation"]) is not None:
                banks.add(candidate)
            elif provider is not None:
                banks.update(range(0 if self.slot_proposals else provider + 1, len(self.tables)))
        return banks

    def age(self, cycle: int, stats: Counter) -> set[int]:
        deferred = self.spec.get("defer_aging")
        aging = ({i for i, due in enumerate(self.next_age) if cycle >= due}
                 if deferred else self.aging_banks(cycle))
        if aging and self.last_age_cycle != cycle:
            self.last_age_cycle = cycle
            for bank in sorted(aging):
                if deferred and bank in self.busy:
                    stats["tage_age_deferred"] += 1
                    continue
                rows = self.tables[bank]["entries"]
                step = self.age_steps[bank] if deferred else (cycle - rows) // 2048 - 1
                plane, row = divmod(step, rows)
                self.next_age[bank] = cycle + self.age_periods[bank]
                if self.pressure is not None:
                    self.pressure[bank] = 0
                self.age_steps[bank] += 1
                clear = 1 << (plane % self.useful_bits[bank])
                for column in range(0, self.bank_records[bank], self.groups[bank]):
                    self._tagged_write(TaggedWrite(bank, row, column, useful_mask=clear), stats, physical=False)
                stats["tage_training_aging_writes"] += 1
                stats["tage_training_writes"] += 1
                stats["tage_training_usefulness_only_writes"] += 1
        self.busy.clear()
        if self.join_rows is not None:
            self.join_rows.clear()
        return aging

    def _age_usefulness(self, stats: Counter) -> None:
        # Preserve the simulator's instantaneous periodic sweep and alternating bit planes.
        bit = (self.useful_max + 1) >> 1 if self.resets % 2 == 0 else 1
        for bank, table in enumerate(self.storage):
            if self.policy:
                for row, column in table:
                    self._tagged_write(TaggedWrite(bank, row, column, useful_mask=bit), stats)
                    stats["tage_training_aging_writes"] += 1
            else:
                for entry in table.values():
                    entry.useful &= ~bit
        self.resets += 1
        stats["tage_useful_resets"] += 1

    def _snapshot(self, meta: dict) -> TrainingMetadata:
        provider, candidate = meta["provider"], meta["allocation"]
        locations, saved = meta["locations"], meta["saved"]
        return TrainingMetadata(
            (provider, *locations[provider][0]) if provider is not None else None,
            saved[provider][0] if provider is not None else None,
            saved[provider][1] if provider is not None else 0,
            saved[provider][2] if provider is not None else 0,
            (candidate, *locations[candidate][0]) if candidate is not None else None,
            saved[candidate][2] if candidate is not None and saved[candidate] is not None
            else meta.get("victim_u", meta.get("group_u", {}).get(candidate, 0)),
        )

    def _resident(self, location: tuple | None) -> TageEntry | None:
        if location is None:
            return None
        bank, row, column = location
        if self.packed:
            return self.storage[bank].get(row, self.empty_rows[bank])[column]
        if self.groups[bank] > 1:
            group = self.storage[bank].get((row, column // self.groups[bank]))
            if self.two and group:
                return group.record(bank, column)
            if group and column in group.counters:
                return TageEntry(group.tag, group.counters[column], group.useful)
            return None
        return self.storage[bank].get((row, column))

    def _diagnose(self, state: TrainingMetadata, allocation: bool = True) -> set[str]:
        """Read the backing model for statistics only. These values never drive training."""
        hazards = set()
        if state.provider is not None and not state.replaced:
            resident = self._resident(state.provider)
            if resident is None or resident.tag != state.provider_tag:
                hazards.add("tag")
            else:
                if resident.counter != state.counter:
                    hazards.add("counter")
                if resident.useful != state.useful:
                    hazards.add("useful")
        if allocation and state.candidate is not None:
            resident = self._resident(state.candidate)
            if bool(resident and resident.useful) != bool(state.candidate_useful):
                hazards.add("allocation")
        return hazards

    def _forward_recent(self, state: TrainingMetadata, stats: Counter, allocation: bool = True) -> None:
        before = self._diagnose(state, allocation)
        for location in (state.provider, state.candidate if allocation else None):
            if location is None:
                continue
            bank, row, slot = location
            write = self.recent.lookup(location, stats)
            if write:
                state.forward(write)
                if self.exit and location == state.provider and write.invalidates_exit:
                    state.replaced = True
            elif self.groups[bank] > 1 and (sibling := self._recent_group(bank, row, slot)):
                stats["tage_sibling_forwards"] += 1
                # The sibling forwards tag/U only, never its prediction counter.
                tag = sibling.tag
                if self.two and state.provider == location:
                    # A sibling proves row identity and U, never the other slot's code.
                    tag = SlotTag(tag.tag, state.provider_tag.slot)
                state.forward(replace(sibling, column=slot, tag=tag, counter=None))
        stats["tage_training_resolved_by_buffer"] += len(before - self._diagnose(state, allocation))

    def live_training(self, meta, pc, history, bim, stats):
        """Re-read at authorized service. The saved guard follows identity, never C/U."""
        provider = meta["provider"]
        if self.visibility == "split":
            # V/tag/slot in SRAM. Both identities still come from the original lookup.
            state = self._snapshot(meta)
            for loc in (state.provider, state.candidate):
                if loc is None or meta["guard"].stale & (1 << loc[0]):
                    continue
                e = self._resident(loc)
                stats["live_cu_reads"] += 1
                if loc == state.provider:
                    state.counter, state.useful = e.counter, e.useful
                else:
                    state.candidate_useful = e.useful if e else 0
            return meta, state
        rows = self.read_rows(pc, history, None)
        stats["live_tag_reads"] += len(rows)
        if self.visibility == "reselect":
            # Same predictor priority, current proposals. Eligibility was captured before cutting.
            fresh = self.predict_exit(rows, bim, Counter())
            stats["live_changed_provider"] += provider != fresh["provider"]
            stats["live_changed_choice"] += meta["winner"] != fresh["winner"]
            stats["live_changed_alternate"] += meta["alternate_exit"] != fresh["alternate_exit"]
            fresh.update(reselected=True, prediction=meta["prediction"], slot=meta["slot"], bim=meta["bim"])
            provider = fresh["provider"]
        else:
            fresh = dict(meta, guard=rows.guard, origins=rows.origins, matched=0)
        # Match and U are current. Even an ineligible matching tag forbids a duplicate.
        eligible, locations, saved = [], [], []
        for i, (row, tag, e) in enumerate(rows):
            locations.append(((row, rows.ways[i]), tag))
            saved.append((e.tag, e.counter, e.useful) if e else None)
            if e and e.tag.tag == tag:
                fresh["matched"] |= 1 << i
            elif (provider is None or i > provider) and (not e or not e.useful):
                eligible.append(i)
        rows.guard.original_tags = tuple(e[0] if e else None for e in saved)
        candidate = self._exit_bank(eligible, rows, stats, meta["mask"])
        stats["live_changed_victim"] += candidate != meta["allocation"]
        fresh.update(locations=locations, allocation=candidate, saved=saved, victim_u=0)
        killed = False
        if provider is not None and self.visibility != "reselect":
            killed = bool(meta["guard"].stale & (1 << provider))
            if killed:
                # A sticky kill disambiguates even A -> B -> A with identical bits.
                saved[provider] = meta["saved"][provider]
                locations[provider] = meta["locations"][provider]
                rows.guard.stale |= 1 << provider
                rows.guard.reasons[provider] = "identity"
            else:
                old = meta["saved"][provider]
                now = saved[provider]
                assert now and old[0] == now[0] and (old[1] < 0) == (now[1] < 0)
                stats["live_changed_cu"] += now[1:] != old[1:]
        state = self._snapshot(fresh)
        state.replaced = killed
        return fresh, state

    def prepare_training(self, meta: dict, stats: Counter) -> TrainingMetadata | None:
        if self.live:
            return None
        state = self._snapshot(meta)
        stale = self._diagnose(state)
        stats["tage_training_stale_at_insertion"] += bool(stale)
        if self.policy == "btq_hybrid":
            self._forward_recent(state, stats)
        state.insertion_hazards = stale & self._diagnose(state)
        return state

    def forward_training(self, state: TrainingMetadata, write: TaggedWrite, stats: Counter) -> bool:
        if write.location not in (state.provider, state.candidate):
            return False
        before = self._diagnose(state)
        provider, candidate = state.forward(write)
        stats["tage_training_provider_forwarding_hits"] += provider
        stats["tage_training_allocation_forwarding_hits"] += candidate
        corrected = before - self._diagnose(state)
        stats["tage_training_resolved_by_broadcast"] += len(corrected)
        if state.insertion_hazards:
            state.insertion_hazards.difference_update(corrected)
            stats["tage_training_stale_corrected_after_insertion"] += not state.insertion_hazards
        return provider or candidate

    def _broadcast(self, write: TaggedWrite, stats: Counter) -> None:
        updated = 0
        incoming = [write, 0]
        for queue in self.training_queues:
            for entry in queue.entries:
                if entry is not queue.servicing and (state := entry.tage_training) is not None:
                    updated += self.forward_training(state, write, stats)
            if queue.pending:
                queue.feedback.append(incoming)
        incoming[1] = updated
        stats["tage_training_broadcasts"] += 1
        stats["tage_training_broadcast_entries_updated"] += updated
        stats["tage_training_broadcast_max_entries"] = max(stats["tage_training_broadcast_max_entries"], updated)

    def _recent_group(self, bank, row, slot):
        size = self.groups[bank]
        return next((w for w in self.recent.banks[bank].values()
                     if w.row == row and w.column // size == slot // size), None)

    def _group_write(self, write, stats, install):
        bank, row, slot = write.location
        size = self.groups[bank]
        key = row, slot // size
        table = self.storage[bank]
        group = table.get(key)
        # The write mask is chosen from the saved snapshot and finite bypass.
        # Inspect old SRAM contents only to apply that mask and count damage.
        if install:
            if group:
                self.valid[bank] -= len(group.counters)
                stats["tage_group_replacements"] += 1
                stats["tage_siblings_lost"] += len(group.counters) - (slot in group.counters)
            tag = write.tag.tag if self.two else write.tag
            group = table[key] = TagGroup(tag, 0, {})
        if group is None:
            return
        if write.counter is not None:
            self.valid[bank] += slot not in group.counters
            if self.two:
                stats["tage_stale_group_writes"] += write.tag.tag != group.tag
                record, code = encode_slot(bank, write.tag.slot)
                assert record == slot
                group.counters[slot] = (code, write.counter)
            else:
                stats["tage_stale_group_writes"] += write.tag != group.tag
                group.counters[slot] = write.counter
        group.useful = write.merge_useful(group.useful)
        # Maintain coherent U in the two existing entries even on partial writes.
        entries = self.recent.banks[bank]
        for coord, prev in list(entries.items()):
            if (prev.row, prev.column // size) != key:
                continue
            if install and prev.column != slot:
                del entries[coord]
            else:
                entries[coord] = replace(prev, useful=write.merge_useful(prev.useful))
        if write.tag is not None:
            self.recent.update(replace(write, useful_mask=mask(self.useful_bits[bank])), stats)

    def _stale_row(self, bank, row, way, cause):
        # The precise guard follows a matched way. Allocation misses still snoop
        # every install in the row, including a duplicate in a different way.
        if self.live and cause in ("bypass", "maintenance"):
            return
        precise = self.spec.get("exit_tage_precise_guard")
        for guard in self.guards:
            if guard.indices[bank] != row:
                continue
            sibling = False
            if guard.watched:
                selected, match = guard.watched[bank]
                sibling = selected != way
                if precise and sibling and match:
                    continue
            if precise and cause == "bypass" and not guard.dirty & (1 << bank):
                continue
            guard.stale |= 1 << bank
            guard.reasons.setdefault(bank, "sibling_" + cause if sibling else cause)

    def _tagged_write(self, write: TaggedWrite, stats: Counter, *, physical=True, install=False) -> None:
        bank, row, column = write.location
        table = self.storage[bank]
        key = row, column
        if self.packed:
            assert not physical or bank not in self.busy, "two Exit TAGE writes in one cycle"
            recent = self.recent.banks[bank] if self.recent is not None else None
            if install or write.invalidates_exit or write.tag is None:
                cause = "install" if install else "invalidate" if write.invalidates_exit else "maintenance"
                self._stale_row(bank, row, column, cause)
            if recent is not None and write.tag is not None and key not in recent and len(recent) == self.recent.depth:
                self._stale_row(bank, *next(iter(recent)), "bypass")
            if not self.live and self.spec.get("exit_tage_precise_guard"):
                for guard in self.guards:
                    if guard.indices[bank] == row and guard.watched[bank][0] == column:
                        guard.dirty |= 1 << bank

        if physical and self.spec.get("defer_aging"):
            if self.join_rows is not None:
                assert bank not in self.join_rows or self.join_rows[bank] == row
                self.join_rows[bank] = row
            self.busy.add(bank)
        if self.packed:
            # Apply a way mask or a U-plane mask. No old payload is returned to the trainer.
            if install and self.next_way is not None and self.bank_records[bank]>1:
                self.next_way[bank][row]=(column+1)%self.bank_records[bank]
                stats["exit_victim_rotations"] += 1
            ways = table.setdefault(row, list(self.empty_rows[bank]))
            old = ways[column]
            if write.tag is None:
                if old:
                    old.useful = write.merge_useful(old.useful)
            else:
                ways[column] = None if write.invalidates_exit else TageEntry(write.tag, write.counter, write.useful)
                self.valid[bank] += int(ways[column] is not None) - int(old is not None)
                tags = [way.tag if self.slot_tagged else way.tag.tag for way in ways if way]
                assert len(tags) == len(set(tags)), "duplicate Exit TAGE installation"
        elif self.groups[bank] > 1:
            self._group_write(write, stats, install)
        elif self.exit and write.invalidates_exit:
            self.valid[bank] -= key in table
            table.pop(key, None)
        elif write.tag is not None:
            self.valid[bank] += key not in table
            table[key] = TageEntry(write.tag, write.counter, write.useful)
        elif key in table:
            # Model a masked SRAM write without returning unmodified bits to the trainer.
            table[key].useful = write.merge_useful(table[key].useful)
        stats["tage_training_column_writes"] += 1
        stats["tage_training_writes"] += physical
        stats["tage_training_usefulness_only_writes"] += physical and write.tag is None
        if self.recent is not None and self.groups[bank] == 1:
            self.recent.update(write, stats)
        if self.policy != "tage_buffer":
            self._broadcast(write, stats)

    def _exit_feedback(self, meta, state, taken):
        """Grade the saved provider and alternate only over the provider's scope."""
        slot = meta["slot"]
        alt = meta["alternate_exit"]
        if state.counter >= 0:
            predicted = state.provider_tag.slot
            if taken:
                return predicted == slot, int(predicted == slot) - int(alt == slot)
            if predicted > slot:
                return None, 0
            if self.sequence and self.sequence["credit"]:
                # The alternate got the observed prefix right. Its suffix is still unknown.
                return False, -int(alt is None or alt > slot)
            # A later alternate remains unresolved after an early NT redirect.
            return False, -int(slot == meta.get("last_slot") and alt is None)

        end = state.provider_tag.slot
        if self.nt_mode == "bundle_nt" or self.sequence and end == 7:
            if taken:
                return False, -int(alt == slot)
            if slot != meta.get("last_slot"):
                return None, 0
            return True, int(alt is not None)
        if self.nt_mode == "slot_nt":
            if slot < end:
                return None, 0  # An earlier BIM exit prevented observation of this slot.
            if slot == end and taken:
                return False, -int(alt == slot)
            return True, int(alt == end)
        if slot <= end and taken:
            return False, -int(alt == slot)
        if slot < end:
            return None, 0
        return True, int(alt is not None and alt <= end)

    def _choose_feedback(self, meta, taken, stats):
        if not meta.get("chooser_disagree"):
            return
        # Judge the original prediction, even if a newer row now occupies the way.
        _, delta = self._exit_feedback(meta, self._snapshot(meta), taken)
        self.chooser = max(-8, min(7, self.chooser - delta))
        if meta["used_alt"]:
            result = "helpful" if delta < 0 else "harmful" if delta > 0 else "neutral"
            stats["exit_switch_" + result] += 1

    def _train_alternate(self, meta, taken, stats):
        bank = meta["alternate_bank"]
        tag, counter, u = meta["saved"][bank]
        location = (bank, *meta["locations"][bank][0])
        state = TrainingMetadata(location, tag, counter, u, None, 0)
        self._forward_recent(state, stats, allocation=False)
        if state.replaced or (state.counter < 0) != (counter < 0) or meta["guard"].stale & (1 << bank):
            stats["exit_alt_suppressed"] += 1
            return
        correct, _ = self._exit_feedback(meta, state, taken)
        if correct is None:
            stats["exit_alt_unknown"] += 1
            return
        # A matching alternate is excluded from both allocation and failed-allocation clears.
        assert bank != meta["provider"] and bank != meta["allocation"]
        c = self._next_confidence(state.counter, correct)
        self._tagged_write(TaggedWrite(*location, tag, c, state.useful, 0), stats)
        stats["exit_alt_updates"] += 1

    def _next_confidence(self, c, correct):
        if correct:
            maximum = 7 if self.nt_mode == "taken_only" else 3
            return max(-4, c-1) if c < 0 else min(maximum, c+1)
        return None if self._exit_confidence(c) == 1 else c + (1 if c < 0 else -1)

    def _update_exit(self, meta, state, taken, correction, stats):
        partial = not taken and not meta.get("sc_stop", meta["prediction"]) and meta["slot"] != meta.get("last_slot")
        if partial:
            assert self._partial_credit(meta)
            correct, delta = True, 0
        else:
            correct, delta = self._exit_feedback(meta, state, taken)
        if correct is None:
            stats["exit_unknown_provider"] += 1
            if self.experiment.get("u")=="front":
                # At an early SC cutoff only the disputed direction can
                # be conclusive. Preserve C, slot and the original tag.
                from .statistical import usefulness
                delta = usefulness("front",meta,(state.provider_tag.slot,state.counter>=0),taken,0)
                u = min(3, max(0,state.useful+delta))
                if u!=state.useful:
                    self._tagged_write(TaggedWrite(*state.provider,state.provider_tag,state.counter,u,3),stats)
                    stats["tage_training_provider_updates"] += 1
                    stats["exit_cut_credit"] += 1
                    stats[f"u_change:{state.useful}:{u}"] += 1
            return False
        if not partial and (rule := self.experiment.get("u")):
            from .statistical import usefulness
            delta = usefulness(rule, meta, (state.provider_tag.slot, state.counter>=0), taken, delta)
        if self.experiment.get("probation") and delta>0 and self._exit_confidence(state.counter)==1:
            delta = 0
        useful = min(3, max(0, state.useful + delta))
        confidence = self._exit_confidence(state.counter)
        counter = self._next_confidence(state.counter, correct)
        if (credit := self.experiment.get("confidence")) and not partial:
            # Reuse the pair's confirmed direction interval. Test the raw
            # evidence even when a separate U policy changes retention.
            _,advantage = self._exit_feedback(meta,state,taken)
            if credit=="earned" and correct and not state.useful and not advantage and confidence>=2:
                counter=state.counter
            elif credit=="switch" and not correct and advantage<0 and counter is not None:
                counter=self._next_confidence(counter,False)
            elif credit=="shield" and not correct and not advantage and state.useful and confidence>=3:
                counter=state.counter
            elif credit=="split" and not correct and taken and meta["slot"]<state.provider_tag.slot and counter is not None:
                counter=self._next_confidence(counter,False)
            elif credit=="rare" and not correct and confidence==4 and not state.useful:
                counter=self._next_confidence(counter,False)
            elif (credit in ("release","releaseall") and not correct and not taken and state.counter>=0
                  and state.useful==0 and state.provider_tag.slot==meta["slot"] and advantage<0
                  and (credit=="releaseall" or state.provider[0]==len(self.tables)-1)):
                # A repeated early false T can be reinforced by another history
                # with the same partial tag. Let A answer on the next lookup.
                # No proof of a suffix exit is needed to drop the stale claim.
                counter=correction=None
                stats["exit_released"]+=1
        tag = state.provider_tag
        utility = None if partial else self.rules.get("utility")
        if utility == "whole":
            # Score a composite exit only when the suffix is known.
            delta = 0
            if taken or meta["slot"] == meta["last_slot"]:
                actual = meta["slot"] if taken else None
                delta = int(meta["winner"] == actual) - int(meta["alternate_exit"] == actual)
            useful = min(3, max(0, state.useful + delta))
        elif utility == "retain":
            useful = min(3, state.useful + 1) if correct else max(0, state.useful - 1)
        elif utility == "decay" and not correct:
            useful = max(0, state.useful - 1)
        if not correct:
            penalty = self.rules.get("penalty")
            if penalty == "reserve" and state.useful and state.candidate is not None and correction is not None:
                # Spend a useful credit on a longer-history exception before moving C.
                counter, useful = state.counter, state.useful - 1
                stats["exit_reserved"] += 1
            elif counter is not None and penalty == ("late" if taken and meta["slot"] <= tag.slot else "early"):
                counter = self._next_confidence(counter, False)
        exhausted = counter is None
        # The deciding BTQ record proves its whole preceding prefix. No outcome
        # from a later recovery request is carried across this boundary.
        retarget = (self.spec.get("exit_tage_extend_prefix", False) and correct and
                    state.counter < 0 and meta["slot"] > tag.slot and (taken or meta["prediction"]))
        if retarget:
            correction = 0 if taken else -1
            stats["exit_prefix_promotions" if taken else "exit_prefix_extensions"] += 1
        if (self.sequence and self.sequence["deepen"] and correct and state.counter < 0
                and meta["slot"] > tag.slot and state.useful == 0):
            # The same confirmed request extended a compatible prefix. The new
            # suffix starts weak. Preserve useful shorter prefixes as alternates.
            retarget = True
            correction = 0 if taken else -1
            stats["sequence_deepened"] += 1
        expand = self.rules.get("expand", "none")
        if (correct and state.counter < 0 and meta["slot"] > tag.slot and
                (meta.get("promote") or expand in ("both", "carry", "fresh") or expand == ("taken" if taken else "nt")
                 or (expand == "guarded" and confidence < 3 and not useful))):
            retarget = True
            correction = 0 if taken else -1
            if expand == "carry" and confidence >= 3:
                correction = 1 if taken else -2
            if expand == "fresh":
                useful = 0
        if not correct and correction is not None:
            policy = self.spec.get("exit_tage_retarget_policy", "conservative")
            early = self.packed and state.useful == 0 and (
                policy == "aggressive" or (policy == "balanced" and confidence <= 2))
            retarget = exhausted or early
        if retarget and not correct and self.rules.get("exception") == "protect" and meta.get("can_install"):
            # Keep the existing sign weak. Spend the write on a more specific exception.
            stats["exit_protected"] += 1
            retarget = False
            exhausted = False
            counter = -1 if state.counter < 0 else 0
        if retarget:
            if correct:
                stats["compatible_promotion" if taken else "compatible_extension"] += 1
            elif utility == "reset" or self.experiment.get("retarget_u"):
                useful = 0
            if self.packed:
                self._stale_row(*state.provider, "retarget")
                if not correct:
                    stats["exit_retargets_exhaustion" if exhausted else "exit_retargets_early"] += 1
            tag = SlotTag(tag.tag, self._outcome_slot(meta, correction))
            counter = correction
            stats["exit_negative_retargets"] += counter < 0
            stats["exit_retargets"] += 1
        elif exhausted:
            counter = None
            useful = 0
            stats["exit_invalidations"] += 1
        stats[f"u_change:{state.useful}:{useful}"] += 1
        if self.rules.get("silent") and not retarget and (counter, useful) == (state.counter, state.useful):
            stats["exit_silent"] += 1
            return False
        self._tagged_write(TaggedWrite(*state.provider, tag, counter, useful, 3), stats)
        stats["tage_training_provider_updates"] += 1
        return retarget

    def _train_policy(self, meta: dict, state: TrainingMetadata, taken: bool, stats: Counter) -> None:
        stats["tage_training_operations"] += 1
        correction = self._exit_correction(meta, taken) if self.exit else None
        wrong = correction is not None if self.exit else meta["prediction"] != taken
        raw_error = wrong
        if (rule := self.experiment.get("feedback")) and "sc_stop" in meta:
            final_error = meta["sc_stop"]!=taken
            complete = taken or meta["slot"]==meta["last_slot"]
            if rule=="final" or rule=="damage" and final_error or rule=="complete" and complete:
                wrong = final_error
            stats["sc_admit_new"] += wrong and not raw_error
            stats["sc_admit_spared"] += raw_error and not wrong
        exception = self.rules.get("exception")
        extra = (exception in ("free", "adaptive") and taken and state.provider is not None
                 and state.counter < 0 and meta["slot"] > state.provider_tag.slot)
        check_victim = (wrong or extra) and state.candidate is not None
        candidate = wrong and check_victim
        if self.exit:
            deciding = taken or meta.get("sc_stop", meta["prediction"]) or meta["slot"] == meta.get("last_slot")
            if deciding:
                self._choose_feedback(meta, taken, stats)
            if wrong and state.candidate is None:
                stats["exit_no_candidate"] += 1
        if self.policy == "tage_buffer" and not self.live:
            self._forward_recent(state, stats, check_victim)
        stale = meta["guard"].stale if self.packed else 0
        if state.provider and stale & (1 << state.provider[0]):
            state.replaced = True
        if self.packed and state.provider:
            # A same-slot sign change is also a new prediction, even on a bypass hit.
            original = meta["saved"][state.provider[0]][1]
            state.replaced |= (state.counter < 0) != (original < 0)
        hazards = self._diagnose(state, check_victim)
        provider_now = self._resident(state.provider)
        resident = self._resident(state.candidate) if check_victim else None
        stats["tage_training_provider_replacement_hazards"] += (
            state.provider is not None and (provider_now is None or provider_now.tag != state.provider_tag))
        stats["tage_training_allocation_conflicts"] += bool(resident and resident.useful)
        stats["tage_training_stale_direction_operands"] += "counter" in hazards
        stats["tage_training_stale_usefulness_operands"] += "useful" in hazards
        stats["tage_training_stale_unresolved_at_training"] += bool(state.insertion_hazards & hazards)
        stats["tage_training_unresolved_hazards"] += bool(hazards)
        can_install = (state.candidate is not None and not state.candidate_useful
                       and not stale & (1 << state.candidate[0]))
        if state.provider is not None:
            if state.replaced:
                stats["tage_training_suppressed_provider_updates"] += 1
                if self.packed:
                    cause = meta["guard"].reasons.get(state.provider[0], "changed_payload")
                    stats["exit_suppressed:" + cause] += 1
                    if provider_now is None or provider_now.tag != state.provider_tag:
                        effect = "identity"
                    elif (provider_now.counter < 0) != (meta["saved"][state.provider[0]][1] < 0):
                        effect = "sign"
                    elif provider_now.counter != meta["saved"][state.provider[0]][1]:
                        effect = "counter"
                    elif provider_now.useful != meta["saved"][state.provider[0]][2]:
                        effect = "useful"
                    else:
                        effect = "unchanged"
                    stats["exit_suppressed_effect:" + effect] += 1
            elif self.exit:
                if deciding and "alternate_bank" in meta:
                    second = self.experiment.get("second")
                    train_alt = not state.useful
                    if second in ("both","supply"):
                        train_alt = True
                    elif second=="weak":
                        train_alt = raw_error and state.counter in (-1,0)
                    elif second=="conflict":
                        train_alt = meta["winner"]!=meta["alternate_exit"]
                    elif second=="rescue":
                        train_alt = raw_error and (taken or meta["slot"]==meta["last_slot"]) and (
                            meta["alternate_exit"]==(meta["slot"] if taken else None))
                    if train_alt:
                        self._train_alternate(meta, taken, stats)
                stats["tage_training_incorrect_provider_writes"] += "tag" in hazards
                # Slot-local feedback cannot transfer another slot into the
                # provider. Weaken this proposal and learn the taken slot separately.
                replacement = None if self.slot_proposals else correction
                if exception == "protect":
                    meta = dict(meta, can_install=can_install)
                if (exception in ("suffix", "free", "adaptive") and taken and state.counter < 0
                        and meta["slot"] > state.provider_tag.slot):
                    stats["exit_compatible_seen"] += 1
                    if exception == "adaptive" and self.suffix_preference > 0:
                        # Feedback from later positive proposals tracks suffix stability globally.
                        meta = dict(meta, promote=True)
                    elif can_install and (wrong or exception != "suffix"):
                        stats["exit_suffix_correct_path" if not wrong else "exit_suffix_error"] += 1
                        candidate, correction = True, 0
                if exception == "adaptive" and state.counter >= 0 and deciding:
                    outcome, _ = self._exit_feedback(meta, state, taken)
                    if outcome is not None:
                        self.suffix_preference = max(-8, min(7, self.suffix_preference + (1 if outcome else -1)))
                if self._update_exit(meta, state, taken, replacement, stats):
                    if exception != "fork" or not candidate:
                        return
                    fork = self.experiment.get("fork")
                    if fork and state.candidate[0]>=4:
                        # Only a conclusive alternative can spare a long-history
                        # install. Ending at an observed NT is not fall-through.
                        end = meta["slot"] if taken else None
                        complete = taken or meta["slot"]==meta.get("last_slot")
                        if (fork=="deep" or (fork=="except" and complete and meta["alternate_exit"]==end)
                                or (fork=="confirmed" and not complete)
                                or (fork=="rescue" and complete and meta.get("sc_exit",8)==end)):
                            stats["exit_fork_spared"] += 1
                            return
                    stats["exit_forked"] += 1
            else:
                bank = state.provider[0]
                prediction = meta["prediction"] if self.rtl_compatible else None
                if self.experiment.get("u") == "raw":
                    prediction = self.taken(meta["saved"][bank][1], bank)
                entry, step = self._provider_update(TageEntry(state.provider_tag, state.counter, state.useful),
                                                    meta["alt_taken"], taken, prediction, bank)
                if self.experiment.get("u") == "sustain" and entry.useful > state.useful:
                    entry.useful = min(3,entry.useful+1)
                if self.experiment.get("u") == "policy" and "sc_pivot" in meta and not meta["sc_pivot"]:
                    entry.useful = state.useful
                stats[f"u_change:{state.useful}:{entry.useful}"] += 1
                if not self.rtl_compatible:
                    self.use_alt = max(0, min(15, self.use_alt + step))
                # Saturation can make a stale operand produce the same write as a fresh one.
                stats["tage_training_incorrect_provider_writes"] += "tag" in hazards or bool(
                    hazards & {"counter", "useful"} and
                    entry != self._provider_update(provider_now, meta["alt_taken"], taken, prediction, bank)[0])
                if self.slot_tagged and (entry.counter < 0) != (state.counter < 0):
                    self._stale_row(*state.provider, "sign")
                self._tagged_write(TaggedWrite(*state.provider, entry.tag, entry.counter,
                                               entry.useful, mask(self.useful_bits[bank])), stats)
                stats["tage_training_provider_updates"] += 1
        if wrong and not raw_error:
            # Only admission follows the corrected decision. The old owner
            # above is still graded on the unmodified issued claim.
            correction = 0 if taken else -1
        if wrong and meta.get("no_suffix_install"):
            stats["rf_no_suffix_install"] += 1
            return
        if wrong and (limit := self.experiment.get("rescue")):
            # Grade TAGE independently, suppress only the subsequent allocation.
            # For a compressed claim the current branch must decide its request.
            if self.exit:
                fixed = (taken or meta["slot"]==meta.get("last_slot")) and meta["sc_stop"]==taken
            else:
                v = meta["sc_vote"]
                fixed = (v.proposed if v.accepted else v.raw)==taken
            if fixed and (limit=="always" or (limit=="new" and state.provider is None) or
                         (limit=="tail" and state.candidate and state.candidate[0]>=4)):
                stats["sc_saved_install"] += candidate
                stats["sc_saved_failure_path"] += not candidate
                return
        if wrong and self.rules:
            mode = self.rules.get("allocate")
            # Inhibit exception installs and failure clears, never provider learning.
            inhibit = (mode == "taken" and not taken or
                       mode == "unique" and state.provider and
                       (meta["alternate_exit"] == meta["slot"] if taken else
                        meta["slot"] == meta["last_slot"] and meta["alternate_exit"] is None))
            if mode in ("hard", "weak") and not state.provider:
                weak = meta["bim"][1] in (1, 2)
                inhibit = weak == (mode == "hard")
            if inhibit:
                stats["exit_inhibited"] += 1
                return
        if wrong:
            stats["tage_shared_u_blocked"] += meta.get("blocked", 0)
        if candidate:
            stats["tage_training_allocation_attempts"] += 1
            bank, row, slot = state.candidate
            if stale & (1 << bank):
                stats["tage_training_suppressed_allocations"] += 1
                return
            tag = meta["locations"][bank][1]
            grouped = self.groups[bank] > 1
            same_tag = False
            if self.two or self.exit or self.slot_tagged:
                if self.exit:
                    tag = SlotTag(tag, self._outcome_slot(meta, correction))
                previous = meta["saved"][bank]
                recent = self.recent.banks[bank].get((row, slot)) if self.recent is not None else None
                # A buffered Exit invalidation has no resident identity.
                identity = recent.tag if recent and not (self.exit and recent.invalidates_exit) else None
                if "matched" not in meta and recent and identity != (previous[0] if previous else None):
                    stats["tage_training_suppressed_allocations"] += 1
                    return
            if self.two:
                forwarded = self._recent_group(bank, row, slot)
                owner = forwarded.tag.tag if forwarded else meta["group_tags"][bank]
                same_tag = owner == tag.tag
                if forwarded and owner != meta["group_tags"][bank] and not same_tag:
                    stats["tage_training_suppressed_allocations"] += 1
                    return
            elif grouped:
                forwarded = self._recent_group(bank, row, slot)
                same_tag = (forwarded.tag if forwarded else meta["group_tags"][bank]) == tag
                # A forwarded write to this very slot has already allocated it.
                if same_tag and (row, slot) in self.recent.banks[bank]:
                    stats["tage_redundant_allocations"] += 1
                    return
            empty_sibling = same_tag and (not self.two or meta["saved"][bank] is None)
            if state.candidate_useful and not empty_sibling:
                stats["tage_shared_u_blocked"] += grouped
                stats["tage_training_suppressed_allocations"] += 1
            else:
                bank = state.candidate[0]
                stats["tage_training_incorrect_allocation_writes"] += bool(resident and resident.useful)
                stats["tage_training_allocations"] += 1
                if self.pressure is not None:
                    self.pressure[bank] = max(0,self.pressure[bank]-1)
                stats[f"tage_allocations:t{bank}"] += 1
                stats["tage_allocations"] += 1
                stats["tage_replacements"] += resident is not None
                if self.two or self.exit or self.slot_tagged:
                    before = (meta["guard"].original_tags[bank] if "matched" in meta
                              else previous[0] if previous else None)
                    stats["tage_stale_allocations"] += bool(resident and (resident.useful or resident.tag != before))
                elif grouped:
                    old = self.storage[bank].get((row, slot // self.groups[bank]))
                    stats["tage_stale_allocations"] += bool(old and (
                        (old.tag == tag) != same_tag or (not same_tag and old.useful)
                        or (same_tag and slot in old.counters)))
                if self.packed and self.exit:
                    self.origins[state.candidate] = meta["origins"][bank]
                initial = correction if self.exit else self.midpoint(bank) - int(not taken)
                if self.exit and self.rules.get("initial") in ("firm", "firm_t" if initial >= 0 else "firm_nt"):
                    initial = 1 if initial >= 0 else -2
                if self.exit and initial < 0:
                    stats["exit_negative_allocations"] += 1
                start_u = int(bank >= self.experiment.get("initial_u_from",len(self.tables)))
                self._tagged_write(TaggedWrite(*state.candidate, tag, initial,
                                               state.candidate_useful if same_tag else start_u,
                                               0 if same_tag else mask(self.useful_bits[bank])), stats,
                                   install=not same_tag)
        elif wrong and (meta["provider"] is not None or self.packed):
            start = 0 if self.slot_proposals or meta["provider"] is None else meta["provider"] + 1
            if self.pressure is not None:
                # One bounded pressure measure per eligible bank, no extra
                # victim snapshot. Advance the ordinary deferred plane sweep.
                for bank in range(start,len(self.tables)):
                    self.pressure[bank] = min(15,self.pressure[bank]+1)
                    if self.pressure[bank]==15:
                        self.next_age[bank] = 0
                        stats["pressure_age_requested"] += 1
            if self.rules.get("footprint") == "pair" or not self.experiment.get("clears",True):
                stats["exit_skip_failed_clear"] += 1
                return
            if self.packed:
                stats["exit_blocked_allocations"] += start < len(self.tables)
                if meta["provider"] is None:
                    return  # As in the baseline, only a provider failure clears higher banks.
            stats["tage_allocation_failures"] += start < len(self.tables)
            for bank in range(start, len(self.tables)):
                row, column = meta["locations"][bank][0]
                if self.two or self.exit or self.slot_tagged:
                    expected = meta["saved"][bank]
                    if self.packed:
                        if meta.get("matched", 0) & (1 << bank):
                            continue
                        if "matched" not in meta and expected and expected[0].tag == meta["locations"][bank][1]:
                            continue
                        if stale & (1 << bank):
                            stats["tage_suppressed_stale_clears"] += 1
                            continue
                    recent = self.recent.banks[bank].get((row, column)) if self.recent is not None else None
                    changed = recent and (recent.invalidates_exit if "matched" in meta
                                          else not expected or recent.tag != expected[0])
                    if self.two:
                        sibling = self._recent_group(bank, row, column)
                        changed = changed or (sibling and sibling.tag.tag != meta["group_tags"][bank])
                    if changed:
                        stats["tage_suppressed_stale_clears"] += 1
                        continue
                    current = self._resident((bank, row, column))  # Diagnostic only
                    before = (meta["guard"].original_tags[bank] if "matched" in meta
                              else expected[0] if expected else None)
                    stats["tage_stale_clears"] += bool(current and current.tag != before)
                elif self.groups[bank] > 1:
                    previous = meta["group_tags"][bank]
                    recent = self._recent_group(bank, row, column)
                    if recent and recent.tag != previous:
                        stats["tage_suppressed_stale_clears"] += 1
                        continue
                    current = self.storage[bank].get((row, column // self.groups[bank]))
                    stats["tage_stale_clears"] += bool(current and current.tag != previous)
                self._tagged_write(TaggedWrite(bank, row, column, useful_mask=mask(self.useful_bits[bank])), stats)

    def entries(self, bank):
        for key, entry in self.storage[bank].items():
            if self.packed:
                yield from ((key, way) for way in entry if way)
            else:
                yield (key[0] if self.policy else key), entry

    def useful_histogram(self) -> Counter:
        return Counter(entry.useful for bank in range(len(self.tables)) for _, entry in self.entries(bank))
