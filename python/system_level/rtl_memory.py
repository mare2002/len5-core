"""Single-thread LEN5 load and store buffers with separate SRAM ports."""

from heapq import heappop, heappush

from .config import UNLIMITED, limit
from .instruction import Instruction
from .memory import Memory, overlaps
from .metrics import Metrics
from .state import Entry

# LEN5's default MMAP_MASK excludes I/O from forwarding.
MMAP_MASK = 0xFFFFFFFFE0000000


class RTLMemory(Memory):
    def __init__(self, config: dict, stats: Metrics):
        super().__init__(config, stats)
        self.waiting: dict[int, Entry] = {}
        self.store_responses: list[tuple[int, int, Entry]] = []
        self.addresses: set[int] = set()
        self.store_adder = None
        self.store_head = 0
        self.begin_cycle()

    def begin_cycle(self) -> None:
        # Slots released on this edge are unavailable to the current issue prefix.
        self.load_slots = {e.rs_index for e in self.loads.values()}
        self.load_slots.update(e.rs_index for e in self.outstanding.values())
        self.load_adder_busy = False
        self.store_count = self.store_occupancy
        self.store_tail = self.store_head + self.store_count
        if self.store_adder is not None:
            self.addresses.add(self.store_adder)
        self.addresses.intersection_update(self.stores)
        self.store_adder = None
        for store in self.stores.values():
            if not store.valid or store.uid in self.addresses:
                continue
            # The address adder can run before rs2 arrives. Decoding drops x0 sources.
            insn = store.instruction
            base = insn.sources[0] if insn.sources else None
            if insn.encoding is not None and insn.encoding & 3 == 3:
                base = ("x", (insn.encoding >> 15) & 31)
            if base not in store.waiting.values():
                self.store_adder = store.uid
                break

    def dispatch_stall(self, kind: str, thread_id: int = 0) -> str:
        if kind == "load" and len(self.load_slots) >= limit(self.config["load_buffer_capacity"]):
            return "load_buffer_full"
        if kind == "store" and self.store_count >= limit(self.config["store_buffer_capacity"]):
            return "store_buffer_full"
        return ""

    def allocate(self, entry: Entry) -> None:
        if entry.kind == "load":
            entry.rs_index = next(i for i in range(len(self.load_slots) + 1) if i not in self.load_slots)
            self.load_slots.add(entry.rs_index)
        elif entry.kind == "store":
            depth = self.config["store_buffer_capacity"]
            entry.rs_index = self.store_tail if depth == UNLIMITED else self.store_tail % depth
            self.store_tail += 1
            self.store_count += 1
        super().allocate(entry)

    def store_ready(self, entry: Entry) -> bool:
        return entry.uid == self.store_adder or entry.uid in self.addresses

    def load_blocked(self, entry: Entry) -> str:
        return "load_address" if self.load_adder_busy else ""

    def start_load(self, entry: Entry) -> None:
        self.load_adder_busy = True

    def request_load(self, entry: Entry, cycle: int) -> None:
        self.waiting[entry.uid] = entry

    @staticmethod
    def must_split(store: Entry, load: Instruction) -> bool:
        src = store.instruction
        if not overlaps(src, load):
            return False
        return (src.address is None or load.address is None or not src.size or not load.size
                or bool((src.address | load.address) & MMAP_MASK) or src.address > load.address
                or src.address + src.size < load.address + load.size)

    def dependency(self, entry: Entry, cycle: int) -> tuple[Entry | None, str]:
        match = None
        for store in self.stores.values():
            if store.uid >= entry.uid:
                break
            if not store.valid:
                continue
            if store.uid not in self.addresses:
                return None, "store_address"
            if overlaps(store.instruction, entry.instruction):
                match = store
        if match is not None:
            if not entry.conflict_seen:
                self.stats.counts["store_load_conflicts"] += 1
                entry.conflict_seen = True
            if not match.prepared or match.prepared >= cycle or self.must_split(match, entry.instruction):
                return None, "store_conflict"
        elif len(self.outstanding) >= limit(self.config["max_outstanding_loads"]):
            return None, "outstanding_loads_full"
        elif entry.timing.cache != "l1" and self.misses >= limit(self.config["mshr_capacity"]):
            return None, "mshr_full"
        return match, ""

    def issue_load(self, cycle: int, ready: list[Entry]) -> None:
        # The default load arbiter selects the lowest ready physical slot.
        for entry in sorted(self.waiting.values(), key=lambda e: e.rs_index):
            if entry.issued + entry.timing.execution >= cycle:
                continue
            match, blocked = self.dependency(entry, cycle)
            if blocked:
                self.stats.counts["issue_blocked:" + blocked] += 1
                continue
            if match is not None:
                ready.append(entry)
                self.stats.counts["store_load_forwards"] += 1
                self.stats.event(cycle, "load_forward", uid=entry.uid, store=match.uid, index=entry.index)
            else:
                super().start_load(entry)
                super().request_load(entry, cycle)
                self.stats.event(cycle, "load_request", uid=entry.uid, index=entry.index)
            del self.waiting[entry.uid]
            return

    def drain(self, cycle: int) -> int:
        entry = next((s for s in self.stores.values() if s.valid and not s.launched), None)
        if entry is None or not entry.authorized or entry.authorized >= cycle:
            return 0
        entry.launched = True
        heappush(self.store_responses, (cycle + entry.timing.memory, entry.uid, entry))
        self.stats.event(cycle, "store_drain", index=entry.index, uid=entry.uid)
        return 1

    def complete(self, cycle: int) -> list[Entry]:
        ready = []
        self.issue_load(cycle, ready)
        # STORE_S_DRAINED holds a response until the next head removal edge.
        head = next((s for s in self.stores.values() if s.valid), None)
        if head is not None and head.serviced:
            del self.stores[head.uid]
            self.store_head += 1
        for queue in (self.responses, self.store_responses):
            if not queue or queue[0][0] > cycle:
                continue
            due, _, entry = heappop(queue)
            self.stats.samples["memory_response_queue_wait"].add(cycle - due)
            if entry.kind == "load":
                self.release_outstanding(entry)
                if entry.valid:
                    ready.append(entry)
                else:
                    self.stats.counts["killed_load_responses"] += 1
            else:
                entry.serviced = True
                self.stats.counts["stores_serviced"] += 1
                self.stats.samples["store_latency"].add(cycle - entry.authorized)
                self.stats.event(cycle, "store_complete", index=entry.index, uid=entry.uid)
        return ready

    def squash(self, entry: Entry, defer_store: bool = False) -> None:
        if entry.kind == "load":
            # Keep a sent load's slot reserved until its tagged response arrives.
            self.waiting.pop(entry.uid, None)
            self.loads.pop(entry.uid, None)
        else:
            super().squash(entry, defer_store)

    @property
    def load_occupancy(self) -> int:
        return len(self.loads.keys() | self.outstanding.keys())

    @property
    def store_occupancy(self) -> int:
        return sum(store.valid for store in self.stores.values())

    def observe(self, cycles: int = 1) -> None:
        self.stats.samples["load_buffer_occupancy"].add(self.load_occupancy, cycles)
        self.stats.samples["store_buffer_occupancy"].add(self.store_occupancy, cycles)
        self.stats.samples["outstanding_loads"].add(len(self.outstanding), cycles)
        self.stats.samples["mshr_occupancy"].add(self.misses, cycles)
