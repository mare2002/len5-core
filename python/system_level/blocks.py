"""Basic-block maps, adjacent merging, and bandwidth-limited selective recovery."""

from collections import Counter
from dataclasses import dataclass, field
from heapq import heappop, heappush

from .config import UNLIMITED, head, limit, upto
from .history import NONE, append, combine
from .instruction import Instruction, Register
from .memory import Memory, overlaps
from .metrics import Metrics
from .state import Entry

Physical = tuple[str, int]


class Registers:
    def __init__(self, config: dict, *, unbounded: bool = False):
        # A bank grows on demand for the ideal baseline or when its capacity is unlimited.
        self.growable = {"x": unbounded or config["integer_physical"] == UNLIMITED,
                         "f": unbounded or config["fp_physical"] == UNLIMITED}
        self.unbounded = all(self.growable.values())
        self.capacity = {bank: (31 if bank == "x" else 32) if self.growable[bank] else
                         config["integer_physical" if bank == "x" else "fp_physical"] for bank in "xf"}
        self.free = {"x": list(range(31, self.capacity["x"])),
                     "f": list(range(32, self.capacity["f"]))}
        self.architectural = {**{("x", i): ("x", i - 1) for i in range(1, 32)},
                              **{("f", i): ("f", i) for i in range(32)}}
        self.refs: Counter[Physical] = Counter(self.architectural.values())
        self.values = dict.fromkeys(self.refs, 0)
        self.freed = 0

    def occupancy(self, bank: str) -> int:
        return self.capacity[bank] - len(self.free[bank])

    @property
    def resources(self):
        return (("x", "integer_prf"), ("f", "fp_prf"))

    def available(self, bank):
        return self.growable[bank] or bool(self.free[bank])

    def allocate(self, bank: str) -> Physical:
        if self.free[bank]:
            index = heappop(self.free[bank])
        else:
            assert self.growable[bank]
            index = self.capacity[bank]
            self.capacity[bank] += 1
        physical = bank, index
        assert physical not in self.refs
        self.refs[physical] = 1
        self.values[physical] = 0
        return physical

    def release(self, physical: Physical) -> None:
        assert self.refs[physical] > 0
        self.refs[physical] -= 1
        if not self.refs[physical]:
            del self.refs[physical], self.values[physical]
            heappush(self.free[physical[0]], physical[1])
            self.freed += 1

    def write(self, physical: Physical, uid: int) -> None:
        # Older broadcasts still wake their own readers but cannot overwrite a newer version.
        self.values[physical] = max(self.values[physical], uid)

    def publish(self, mapping: dict[Register, Physical]) -> None:
        for reg, physical in mapping.items():
            self.release(self.architectural[reg])
            self.architectural[reg] = physical


@dataclass
class Span:
    start: int
    count: int = 0
    retired: int = 0
    store_count: int = 0
    sealed: bool = False
    branch: Entry | None = None
    mapping: dict[Register, Physical] = field(default_factory=dict)
    ownership: dict[str, int] = field(default_factory=lambda: {"x": 0, "f": 0})
    stores: list[Entry] = field(default_factory=list)
    discarded_destinations: list[Physical] = field(default_factory=list)
    controls: list[Entry] = field(default_factory=list)   # Training-queue ownership by stable uid
    fault: Entry | None = None
    serializing: bool = False
    # Incoming speculative history and this block's attributed contribution.
    hist_in: int | None = None
    hbits: tuple = NONE

    @property
    def complete(self) -> bool:
        return self.sealed and self.retired == self.count

    def map_register(self, reg: Register, physical: Physical) -> None:
        bank, index = physical
        if reg in self.mapping:
            self.ownership[bank] &= ~(1 << self.mapping[reg][1])
        self.mapping[reg] = physical
        self.ownership[bank] = self.ownership.get(bank, 0) | (1 << index)


@dataclass
class Group:
    age: int
    spans: list[Span]
    complete_since: int | None = None
    recovering: bool = False
    slot: int = -1
    thread_id: int = 0

    @property
    def complete(self) -> bool:
        return all(span.complete for span in self.spans)

    @property
    def ownership(self) -> dict[str, int]:
        bits = {"x": 0, "f": 0}
        for span in self.spans:
            for bank, owned in span.ownership.items():
                bits[bank] = bits.get(bank, 0) | owned
        return bits


@dataclass
class Recovery:
    cycle: int
    pending: int = 0


@dataclass
class Reclaim:
    group: Group
    spans: list[Span] = field(default_factory=list)
    release_slot: bool = False
    recoveries: list[Recovery] = field(default_factory=list)


class Blocks:
    def __init__(self, config: dict, memory: Memory, stats: Metrics,
                 pool: list[Group | None] | None = None, thread_id: int = 0, *, unbounded: bool = False):
        self.config = config
        self.stats = stats
        self.pool = pool
        self.unbounded = unbounded
        self.slots_unbounded = unbounded or config["max_active_blocks"] == UNLIMITED
        self.thread_id = thread_id
        self.memory = memory
        self.prf = Registers(config["registers"], unbounded=unbounded)
        self.groups: list[Group] = []
        self.reclaim: dict[int, Reclaim] = {}
        self.owners: dict[int, Span] = {}
        self.reserved = 0
        self.age = 0
        self.btq = None
        self.frontend = None   # Decoupled frontend whose confirmed history the blocks maintain

    @property
    def open_span(self) -> Span | None:
        if self.groups and not self.groups[-1].spans[-1].sealed:
            return self.groups[-1].spans[-1]
        return None

    def seal(self) -> None:
        if (span := self.open_span) is not None:
            span.sealed = True

    def can_allocate(self, instruction: Instruction) -> str:
        span = self.open_span
        kind, dest = instruction.kind, instruction.destination
        if span is not None and (
            (kind == "store" and span.store_count >= self.config["max_stores_per_new_block"])
            # A load that waits for a store's memory response cannot complete in the same block.
            or (kind == "load" and any(overlaps(store.instruction, instruction) for store in span.stores))
        ):
            span.sealed = True
            span = None
        if span is None and not self.slots_unbounded and (None not in self.pool if self.pool is not None
                             else self.reserved >= self.config["max_active_blocks"]):
            return "block_capacity"
        if (dest is not None and (span is None or dest not in span.mapping)
                and not self.prf.available(dest[0])):
            # Closing a partially filled block lets its results replace the architectural map.
            if span is not None:
                span.sealed = True
                self.stats.counts["register_pressure_block_splits"] += 1
            if isinstance(self.prf, UnifiedRegisters):
                return "unified_prf"
            return "integer_prf" if dest[0] == "x" else "fp_prf"
        return ""

    def insert(self, entry: Entry, cycle: int) -> None:
        span = self.open_span
        if span is None:
            span = Span(entry.index)
            group = Group(self.age, [span], thread_id=self.thread_id)
            if self.pool is not None:
                if self.slots_unbounded and None not in self.pool:
                    self.pool.append(None)
                group.slot = self.pool.index(None)
                self.pool[group.slot] = group
            self.groups.append(group)
            self.reserved += 1
            self.age += 1
            self.stats.counts["blocks_created"] += 1
        if self.frontend is not None and entry.fetch is not None:
            if not span.count:
                span.hist_in = entry.fetch.history
            span.hbits = combine(span.hbits, entry.fetch.hbits, self.frontend.predictors.history_length)
        span.count += 1
        self.owners[entry.uid] = span
        dest = entry.instruction.destination
        if dest is not None:
            if dest not in span.mapping:
                span.map_register(dest, self.prf.allocate(dest[0]))
                self.stats.counts["physical_allocations"] += 1
            else:
                self.stats.counts["physical_destination_reuses"] += 1
            entry.physical = span.mapping[dest]
            self.prf.refs[entry.physical] += 1
        if entry.kind == "store":
            span.stores.append(entry)
            span.store_count += 1
        limit = self.config["max_instructions"]
        if entry.instruction.control:
            span.branch = entry
            span.controls.append(entry)
        if entry.instruction.control or (limit is not None and span.count == limit):
            span.sealed = True
        group = self.groups[-1]
        slot = {"block_slot": group.slot} if self.pool is not None else {}
        self.stats.event(cycle, "block_dispatch", index=entry.index, block=group.age,
                         physical=entry.physical[1] if entry.physical is not None else -1, **slot)

    def release_group(self, group: Group) -> None:
        self.reserved -= 1
        if self.pool is not None:
            assert self.pool[group.slot] is group
            self.pool[group.slot] = None

    def reset_registers(self) -> None:
        freed = self.prf.freed
        self.prf = Registers(self.config["registers"], unbounded=self.unbounded)
        self.prf.freed = freed

    def discard_speculation(self) -> None:
        self.groups.clear()
        self.reclaim.clear()
        self.owners.clear()
        self.reserved = 0
        self.prf.refs = Counter(self.prf.architectural.values())
        self.prf.values = {p: self.prf.values[p] for p in self.prf.refs}
        for bank, size in self.prf.capacity.items():
            self.prf.free[bank] = [index for index in range(size) if (bank, index) not in self.prf.refs]

    def write(self, entry: Entry) -> None:
        if entry.physical is not None:
            self.prf.write(entry.physical, entry.uid)

    def mapping(self, reg: Register) -> Physical:
        for group in reversed(self.groups):
            for span in reversed(group.spans):
                if reg in span.mapping:
                    return span.mapping[reg]
        return self.prf.architectural[reg]

    def read(self, reg: Register) -> int:
        return self.prf.values[self.mapping(reg)]

    def retire(self, entry: Entry) -> None:
        span = self.owners.pop(entry.uid)
        span.retired += 1
        self.release_destination(entry)

    def release_destination(self, entry: Entry) -> None:
        if entry.physical is not None:
            self.prf.release(entry.physical)

    def squash(self, entry: Entry) -> None:
        span = self.owners.pop(entry.uid)
        if entry.physical is not None:
            span.discarded_destinations.append(entry.physical)

    def resolve(self, entry: Entry) -> None:
        span = self.owners[entry.uid]
        assert span.branch is entry
        span.branch = None

    def recovery_history(self, branch: Entry, taken: bool) -> int:
        """Recovery history from the mispredicted branch's block, sent to the frontend with the redirect.

        The branch ends its block and carries the block's only contribution, so the block checkpoint
        plus the branch's corrected contribution is the history after it. Older blocks are untouched.
        """
        span = self.owners[branch.uid]
        assert span.branch is branch and span.hbits == branch.fetch.hbits
        span.hbits = (1, int(taken)) if branch.fetch.static.cfi == "branch" else NONE
        self.stats.counts["block_history_recoveries"] += 1
        return append(span.hist_in, span.hbits, self.frontend.predictors.history_length)

    def compact(self, group: Group) -> None:
        older = group.spans[0]
        kept = [older]
        for younger in group.spans[1:]:
            if older.branch is not None:
                kept.append(younger)
                older = younger
                continue
            assert younger.complete
            if self.frontend is not None and older.hist_in is not None:
                # Combine contributions in program order from the older block's checkpoint; copying the
                # younger block's outgoing history would be valid only for a consistent incoming history.
                length = self.frontend.predictors.history_length
                assert younger.hist_in is None or younger.hist_in == append(older.hist_in, older.hbits, length)
                older.hbits = combine(older.hbits, younger.hbits, length)
            for reg, physical in younger.mapping.items():
                if reg in older.mapping:
                    self.prf.release(older.mapping[reg])
                older.map_register(reg, physical)
            older.serializing |= younger.serializing
            older.count += younger.count
            older.retired += younger.retired
            older.stores.extend(younger.stores)
            older.controls.extend(younger.controls)
        group.spans = kept

    def publish(self, cycle: int, frontend=None, width=None) -> int:
        committed = 0
        self.published_groups = 0
        while self.groups and (width is None or self.published_groups < width):
            group = self.groups[0]
            # A store retires locally after preparation, so its group can complete before memory service.
            if not group.complete or group.recovering:
                break
            for span in group.spans:
                for store in span.stores:
                    self.memory.authorize(store, cycle)
                self.prf.publish(span.mapping)
                if self.frontend is not None and span.hist_in is not None:
                    self.frontend.confirm_span(span.hist_in, span.hbits)
                committed += span.count
                if self.btq is not None:
                    # Publication is the irrevocable commitment that makes training safe.
                    for control in span.controls:
                        self.btq.commit(control.uid, cycle)
                        if frontend is not None:
                            frontend.record_prediction(control.fetch)
            self.groups.pop(0)
            self.release_group(group)
            self.published_groups += 1
            self.stats.counts["block_groups_published"] += 1
            self.stats.event(cycle, "block_publish", block=group.age)
        return committed

    def candidates(self, conflicts: set[tuple[int, int]]) -> list[int]:
        candidates = []
        for index in range(1, len(self.groups)):
            older, younger = self.groups[index - 1:index + 1]
            if older.recovering or younger.recovering or not younger.complete:
                continue
            if self.config["merging"]["require_older_complete"] and not older.complete:
                continue
            if any(overlaps(a.instruction, b.instruction) for o in older.spans for a in o.stores if not a.serviced
                   for y in younger.spans for b in y.stores if not b.serviced):
                conflicts.add((older.age, younger.age))
                continue
            candidates.append(index)
        return candidates

    def merge(self, cycle: int, width: int | None = None) -> int:
        for group in self.groups:
            if group.complete and group.complete_since is None:
                group.complete_since = cycle
                if self.btq is not None:
                    # Speculative confirmation: younger groups may confirm before older ones.
                    for span in group.spans:
                        for control in span.controls:
                            self.btq.confirm(control.uid, cycle)
            if len(group.spans) > 1 and group.spans[0].branch is None:
                self.compact(group)
        conflicts: set[tuple[int, int]] = set()
        candidates = self.candidates(conflicts)
        self.stats.samples["merge_candidates"].add(len(candidates))
        merged = 0
        if width is None:
            width = len(self.groups) - 1 if self.unbounded else limit(self.config["merging"]["width"])
        for _ in upto(width):
            if not candidates:
                break
            index = candidates[0]
            younger = self.groups.pop(index)
            older = self.groups[index - 1]
            before = self.prf.freed
            older.spans.extend(younger.spans)
            self.compact(older)
            self.release_group(younger)
            merged += 1
            assert younger.complete_since is not None
            self.stats.samples["merge_wait"].add(cycle - younger.complete_since)
            self.stats.samples["registers_freed_per_merge"].add(self.prf.freed - before)
            self.stats.event(cycle, "merge", older=older.age, younger=younger.age,
                             older_complete=int(older.complete))
            candidates = self.candidates(conflicts)
        self.stats.counts["merge_store_conflict_pair_cycles"] += len(conflicts)
        self.stats.counts["merges_delayed_by_bandwidth"] += len(candidates)
        self.stats.counts["merges"] += merged
        return merged

    def invalidate(self, branch: Entry, cycle: int) -> None:
        span = self.owners[branch.uid]
        index = next(i for i, group in enumerate(self.groups) if any(s is span for s in group.spans))
        group = self.groups[index]
        split = next(i for i, s in enumerate(group.spans) if s is span) + 1
        younger = self.groups[index + 1:]
        recovery = Recovery(cycle)
        for other in younger:
            self.schedule_reclaim(other, other.spans, True, recovery)
            other.spans = []
        del self.groups[index + 1:]
        if split < len(group.spans):
            self.schedule_reclaim(group, group.spans[split:], False, recovery)
            del group.spans[split:]
            self.stats.counts["merged_groups_restored"] += 1
        self.stats.samples["younger_blocks_invalidated"].add(len(younger))
        self.stats.samples["blocks_preserved"].add(index + 1)
        if not recovery.pending:
            self.stats.samples["block_reclamation_cycles"].add(0)

    def schedule_reclaim(self, group: Group, spans: list[Span], release: bool, recovery: Recovery) -> None:
        for span in spans:
            for store in span.stores:
                assert not store.authorized
                store.valid = False
        group.recovering = True
        task = self.reclaim.setdefault(group.age, Reclaim(group))
        task.spans.extend(spans)
        task.release_slot |= release
        task.recoveries.append(recovery)
        recovery.pending += 1

    def flush(self, cycle: int, width: int | None = None) -> int:
        if width is None:
            width = limit(self.config["flushing"]["width"])
        reclaimed = head(sorted(self.reclaim, reverse=True), width)
        for age in reclaimed:
            task = self.reclaim.pop(age)
            before = self.prf.freed
            for span in task.spans:
                for physical in span.mapping.values():
                    self.prf.release(physical)
                for physical in span.discarded_destinations:
                    self.prf.release(physical)
                for store in span.stores:
                    assert not store.valid and not store.authorized
                    del self.memory.store_buffers[self.thread_id][store.uid]
            if task.release_slot:
                self.release_group(task.group)
                self.stats.counts["flushed_block_slots"] += 1
            task.group.recovering = False
            for recovery in task.recoveries:
                recovery.pending -= 1
                if not recovery.pending:
                    self.stats.samples["block_reclamation_cycles"].add(cycle - recovery.cycle)
            self.stats.samples["registers_freed_per_flushed_block"].add(self.prf.freed - before)
            self.stats.event(cycle, "flush", block=age, slot_released=int(task.release_slot))
        self.stats.counts["flush_operations"] += len(reclaimed)
        return len(reclaimed)

    def reclaim_blocks_dispatch(self, stall: str, destination: Register | None) -> bool:
        if stall == "block_capacity":
            return any(task.release_slot for task in self.reclaim.values())
        spans = [span for task in self.reclaim.values() for span in task.spans]
        if stall == "store_buffer_full":
            return any(span.stores for span in spans)
        assert destination is not None
        refs = Counter(p for span in spans for p in (*span.mapping.values(), *span.discarded_destinations)
                       if p[0] in ("p", destination[0]))
        return any(count == self.prf.refs[p] for p, count in refs.items())

    def observe(self, cycles: int = 1) -> None:
        self.stats.samples["block_occupancy"].add(self.reserved, cycles)
        self.stats.samples["flush_backlog"].add(len(self.reclaim), cycles)
        for bank, name in self.prf.resources:
            self.stats.samples[name + "_occupancy"].add(self.prf.occupancy(bank), cycles)


class UnifiedRegisters(Registers):
    """One bounded free list per hardware thread, shared by both namespaces."""

    resources = (("p", "unified_prf"),)

    def __init__(self, config):
        size = config["unified_physical"]
        self.growable = {"p": False}
        self.unbounded = False
        self.capacity = {"p": size}
        self.free = {"p": list(range(63, size))}
        self.architectural = {**{("x", i): ("p", i - 1) for i in range(1, 32)},
                              **{("f", i): ("p", 31 + i) for i in range(32)}}
        self.refs = Counter(self.architectural.values())
        self.values = dict.fromkeys(self.refs, 0)
        self.pending = {}
        self.freed = 0

    def available(self, bank):
        return bool(self.free["p"])

    def allocate(self, bank):
        return super().allocate("p")

    def release(self, physical):
        super().release(physical)
        if physical not in self.refs:
            self.pending.pop(physical, None)

    def check(self):
        free = self.free["p"]
        assert len(free) == len(set(free))
        assert not any(("p", i) in self.refs for i in free)
        assert len(self.refs) + len(free) == self.capacity["p"]
        assert self.pending.keys() <= self.refs.keys()


class UnifiedBlocks(Blocks):
    """Sparse block maps inherit from older maps, without copying their ownership."""

    def __init__(self, config, memory, stats, pool=None, thread_id=0):
        super().__init__(config, memory, stats, pool, thread_id)
        self.prf = UnifiedRegisters(config["registers"])
        self.writeback = []
        self.replay_fault = None
        self.confirmed_ras = None

    def reset_registers(self):
        assert not self.writeback and not self.prf.pending
        freed = self.prf.freed
        self.prf = UnifiedRegisters(self.config["registers"])
        self.prf.freed = freed

    def insert(self, entry, cycle):
        super().insert(entry, cycle)
        if entry.physical is not None:
            # Revoke the previous producer even if its result has already
            # crossed the CDB. Its readers still wait on its dynamic identity.
            prior = self.prf.pending.get(entry.physical)
            if prior is not None:
                prior.write_enabled = False
            entry.write_enabled = True
            self.prf.pending[entry.physical] = entry
        # A CSR stays a dispatch barrier after release of its ROB entry.
        self.owners[entry.uid].serializing = entry.instruction.serializing
        if self.replay_fault is not None or entry.instruction.serializing:
            self.seal()

    def capture(self, entry, cycle):
        span = self.owners[entry.uid]
        if entry.faulted:
            if span.fault is None or entry.uid < span.fault.uid:
                span.fault = entry
            entry.write_enabled = False
            span.sealed = True
        self.writeback.append(entry)
        self.stats.event(cycle, "prf_capture", uid=entry.uid, slot=entry.slot,
                         write=int(entry.write_enabled))

    def read(self, reg):
        physical = self.mapping(reg)
        for entry in self.writeback:
            if entry.write_enabled and entry.physical == physical:
                return entry.uid
        return self.prf.values[physical]

    def drain_writeback(self, cycle):
        captured, self.writeback = self.writeback, []
        for entry in captured:
            if not entry.valid:
                continue
            dest = entry.physical
            if dest is not None and self.prf.pending.get(dest) is entry:
                del self.prf.pending[dest]
                if entry.write_enabled:
                    self.prf.values[dest] = entry.uid
                    self.stats.event(cycle, "prf_write", uid=entry.uid, physical=dest[1])
            elif dest is not None:
                self.stats.counts["prf_suppressed_writes"] += 1
            if entry.faulted:
                self.owners.pop(entry.uid)
                self.release_destination(entry)
            else:
                self.retire(entry)
                self.stats.event(cycle, "local_retire", index=entry.index, uid=entry.uid)
        return len(captured)

    def candidates(self, conflicts):
        if self.replay_fault is not None:
            return []
        result = []
        for index in super().candidates(conflicts):
            older, younger = (g.spans[0] for g in self.groups[index - 1:index + 1])
            if older.branch or older.fault or younger.fault:
                continue
            # A younger mapping must not replace a live older producer.
            if any(older.mapping.get(reg) in self.prf.pending for reg in younger.mapping):
                continue
            result.append(index)
        return result

    def merge(self, cycle, width=None):
        return super().merge(cycle, min(1, width) if width is not None else 1)

    def flush(self, cycle, width=None):
        return super().flush(cycle, min(1, width) if width is not None else 1)

    def publish(self, cycle, frontend=None, width=None):
        if frontend and frontend.ras:
            for group in self.groups[:width]:
                if not group.complete or group.recovering:
                    break
                for control in group.spans[0].controls:
                    self.confirmed_ras = control.fetch.ras
        return super().publish(cycle, frontend, width)

    def discard_speculation(self):
        if self.pool is not None:
            for i, group in enumerate(self.pool):
                if group and group.thread_id == self.thread_id:
                    self.pool[i] = None
        self.writeback.clear()
        self.prf.pending.clear()
        super().discard_speculation()
