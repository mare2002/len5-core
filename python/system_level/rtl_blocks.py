"""Single-thread LEN5 block table and physical register ownership."""

from collections import deque
from heapq import heapify

from .blocks import Blocks, UnifiedBlocks, UnifiedRegisters
from .config import limit


class RTLRegisters(UnifiedRegisters):
    def __init__(self, config):
        super().__init__(config)
        # Reset leaves the architectural map invalid until each first write.
        self.architectural.clear()
        self.refs.clear()
        self.values.clear()
        self.free["p"] = list(range(self.capacity["p"]))

    def begin_cycle(self):
        # The low/high encoders both see the free mask before this edge.
        self.grants = deque(sorted(self.free["p"]))
        self.high = False

    def allocate(self, bank):
        index = self.grants.pop() if self.high else self.grants.popleft()
        self.high = not self.high
        self.free["p"].remove(index)
        heapify(self.free["p"])
        physical = ("p", index)
        assert physical not in self.refs
        self.refs[physical] = 1
        self.values[physical] = 0
        return physical

    def publish(self, mapping):
        for reg, physical in mapping.items():
            if reg in self.architectural:
                self.release(self.architectural[reg])
            self.architectural[reg] = physical


class RTLBlocks(UnifiedBlocks):
    """Keep original spans intact so a merge never frees a live producer."""

    def __init__(self, config, memory, stats, pool=None, thread_id=0):
        if pool is not None or thread_id:
            raise ValueError("RTL block commit supports one thread")
        self.depth = config["max_active_blocks"]
        self.direction = config["merging"]["rtl_direction"]
        self.store_depth = limit(memory.config["store_buffer_capacity"])
        self.max_stores = min(config["max_stores_per_new_block"], self.store_depth)
        self.fp_groups = set()
        self.released = []
        super().__init__(config, memory, stats, [None] * self.depth)
        self.reset_registers()

    def reset_registers(self):
        assert not self.writeback and not self.prf.pending
        freed = self.prf.freed
        self.prf = RTLRegisters(self.config["registers"])
        self.prf.freed = freed

    def begin_cycle(self):
        self.prf.begin_cycle()
        tail = self.open_span
        self.drained = tail is not None and tail.retired == tail.count

    def fp_pending(self):
        # Trace records omit accrued FP flags. Conservatively interlock through publication.
        return any(g and g.spans and g.age in self.fp_groups for g in self.pool)

    def discard_speculation(self):
        super().discard_speculation()
        self.released.clear()
        self.fp_groups.clear()

    def release_group(self, group):
        # Publication, merge and reclaim cannot supply slots to this issue prefix.
        self.released.append(group)

    def end_cycle(self, accepted: int):
        if not accepted and self.drained:
            self.seal()
        for group in self.released:
            self.fp_groups.discard(group.age)
            super().release_group(group)
        self.released.clear()

    def starts_block(self, instruction):
        tail = self.open_span
        if tail is None:
            return True
        if instruction.kind == "store":
            return tail.store_count == self.max_stores
        if instruction.kind == "load":
            # shortcut: split unforwardable aliases until the LSU models in-order replay.
            return any(self.memory.must_split(store, instruction)
                       for span in self.groups[-1].spans for store in span.stores)
        return False

    def can_allocate(self, instruction):
        first = self.starts_block(instruction)
        if first and None not in self.pool:
            return "block_capacity"
        dest = instruction.destination
        if dest is not None and (first or dest not in self.open_span.mapping) and not self.prf.grants:
            return "unified_prf"
        return ""

    def insert(self, entry, cycle):
        if self.starts_block(entry.instruction):
            self.seal()
        super().insert(entry, cycle)
        if entry.kind == "fp":
            self.fp_groups.add(self.groups[-1].age)
        if entry.instruction.fetch_fault:
            self.owners[entry.uid].fault = entry
            self.seal()

    def capture(self, entry, cycle):
        if entry.faulted:
            entry.write_enabled = False
        self.writeback.append(entry)
        self.stats.event(cycle, "prf_capture", uid=entry.uid, slot=entry.slot, write=int(entry.write_enabled))

    def drain_writeback(self, cycle):
        # Apply faults after redirect has masked killed siblings on the other channels.
        for entry in self.writeback:
            if entry.valid and entry.faulted:
                span = self.owners[entry.uid]
                if span.fault is None or entry.uid < span.fault.uid:
                    span.fault = entry
        return super().drain_writeback(cycle)

    def publish(self, cycle, frontend=None, width=None):
        if self.groups and self.groups[0].complete and width != 0 and frontend and frontend.ras:
            for span in self.groups[0].spans:
                for entry in span.controls:
                    self.confirmed_ras = entry.fetch.ras
        return Blocks.publish(self, cycle, frontend, 0 if width == 0 else 1)

    def eligible(self, older, younger):
        if self.direction == "backward":
            if older.spans[-1].branch or not younger.complete:
                return False
        elif not older.complete:
            return False
        if len(older.spans) + len(younger.spans) > self.depth:
            return False
        if any(s.fault for s in older.spans) or any(s.fault for s in younger.spans):
            return False
        if self.depth * self.max_stores > self.store_depth:
            tail = younger.spans[-1]
            reserved = 0 if tail.sealed else self.max_stores - tail.store_count
            if reserved + sum(s.store_count for s in older.spans + younger.spans) > self.store_depth:
                return False
        if self.direction == "forward":
            for load in self.memory.loads.values():
                if self.owners.get(load.uid) is younger.spans[-1] and any(
                    self.memory.must_split(store, load.instruction) for s in older.spans for store in s.stores
                ):
                    return False
        return True

    def merge(self, cycle, width=None):
        candidates = []
        if self.direction != "none" and self.replay_fault is None:
            for i, group in enumerate(self.groups):
                if group.complete_since is None and group.complete:
                    group.complete_since = cycle
                if i and self.eligible(self.groups[i - 1], group):
                    candidates.append(i)
        self.stats.samples["merge_candidates"].add(len(candidates))
        if not candidates or width == 0:
            return 0
        i = candidates[0]
        older, younger = self.groups[i - 1:i + 1]
        older_complete = older.complete
        if self.direction == "backward":
            survivor, absorbed = older, self.groups.pop(i)
            survivor.spans.extend(absorbed.spans)
        else:
            survivor, absorbed = younger, self.groups.pop(i - 1)
            survivor.spans[:0] = absorbed.spans
        if absorbed.age in self.fp_groups:
            self.fp_groups.add(survivor.age)
        self.release_group(absorbed)
        self.stats.samples["merge_wait"].add(cycle - absorbed.complete_since)
        self.stats.samples["registers_freed_per_merge"].add(0)
        self.stats.event(cycle, "merge", older=older.age, younger=younger.age,
                         older_complete=int(older_complete), survivor=survivor.age)
        self.stats.counts["merges_delayed_by_bandwidth"] += len(candidates) - 1
        self.stats.counts["merges"] += 1
        return 1

    def flush(self, cycle, width=None):
        if not self.reclaim or width == 0:
            return 0
        # Redirect releases the oldest newly killed row. Cleanup uses the lowest dead slot.
        pending = self.reclaim
        age = min(pending, key=lambda a: (0, a) if pending[a].recoveries[-1].cycle == cycle
                  else (1, pending[a].group.slot))
        self.reclaim = {age: pending.pop(age)}
        count = super().flush(cycle, 1)
        self.reclaim = pending
        return count
