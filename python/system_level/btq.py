"""Per-thread branch training queue allocated at issue (Python dispatch).

Entries are confirmed out of order (instruction commit for a conventional ROB, block completion for
basic-block commit) and become safe at irrevocable architectural commitment. Training leaves only
from the head, in program order, and only once the head is safe. The queue never stalls the backend:
a full queue drops the training opportunity. Recovery state lives on the backend entry, not here.
"""

from collections import Counter, deque
from dataclasses import dataclass, field

from .config import limit
from .metrics import Metrics
from .predictors import TAGE
from .tage_training import TrainingMetadata


@dataclass(slots=True)
class TrainingEntry:
    uid: int                 # Stable dynamic identity (monotonic allocation id)
    thread_id: int
    index: int | None        # Correct-path trace index; None on the wrong path
    fetched: object          # Frontend record: fetch PC, slot, history, predictions and metadata
    allocated: int
    confirmed: int | None = None
    safe: bool = False
    resolution: tuple[bool, int | None] | None = None
    fault: bool = False
    completed: set[str] = field(default_factory=set)
    tage_training: TrainingMetadata | None = None


class BTQ:
    def __init__(self, capacity: int | str, stats: Metrics, tage: TAGE | None = None):
        self.capacity = limit(capacity)
        self.entries: deque[TrainingEntry] = deque()
        self.by_uid: dict[int, TrainingEntry] = {}
        self.confirmed_waiting = 0
        self.pending = []
        self.feedback = []
        self.servicing = None
        self.stats = stats
        self.tage = tage if tage is not None and tage.policy else None
        if self.tage is not None and self.tage.policy != "tage_buffer":
            self.tage.training_queues.append(self)

    def allocate(self, uid: int, thread_id: int, index: int | None, fetched: object, cycle: int,
                 *, prepared: TrainingMetadata | None = None) -> bool:
        if len(self.entries) >= self.capacity:
            self.drop(index)
            self.stats.occupancy_failure("btq")
            return False
        entry = TrainingEntry(uid, thread_id, index, fetched, cycle)
        if self.tage is not None and not self.tage.fresh and (meta := fetched.meta.get("tage")) is not None:
            entry.tage_training = prepared if prepared is not None else self.tage.prepare_training(meta, self.stats.counts)
        self.entries.append(entry)
        self.by_uid[uid] = entry
        self.stats.counts["btq_allocated"] += 1
        return True

    def stage(self, uid, thread_id, index, fetched, cycle):
        prepared, counters = None, None
        if (self.tage is not None and not self.tage.fresh and self.tage.policy != "tage_buffer"
                and (meta := fetched.meta.get("tage")) is not None):
            counters = Counter()
            prepared = self.tage.prepare_training(meta, counters)
        self.pending.append(((uid, thread_id, index, fetched, cycle), prepared, counters))

    def admit(self, width) -> None:
        # Admission sees this cycle's freed head slots. Dispatch never waits on training.
        for rank, (request, prepared, counters) in enumerate(self.pending):
            uid, _, index, _, cycle = request
            if rank >= width:
                self.drop(index)
                self.stats.counts["btq_dropped_allocation_width"] += 1
            elif self.allocate(*request, prepared=prepared):
                self.stats.event(cycle, "btq_allocate", uid=uid)
                if counters is not None:
                    self.stats.counts.update(counters)
                state = self.by_uid[uid].tage_training
                if state is not None:
                    for feedback in self.feedback:
                        write, updated = feedback
                        if self.tage.forward_training(state, write, self.stats.counts):
                            feedback[1] = updated + 1
                            self.stats.counts["tage_training_broadcast_entries_updated"] += 1
                            self.stats.counts["tage_training_broadcast_max_entries"] = max(
                                self.stats.counts["tage_training_broadcast_max_entries"], updated + 1)
        self.pending.clear()
        self.feedback.clear()

    def drop(self, index: int | None) -> None:
        self.stats.counts["btq_dropped"] += 1
        self.stats.counts["btq_dropped_wrong_path" if index is None else "btq_dropped_correct_path"] += 1

    def resolve(self, uid: int, cycle: int, taken: bool, target: int | None, fault: bool) -> None:
        if (entry := self.by_uid.get(uid)) is not None:
            assert entry.resolution is None
            entry.resolution = taken, target
            entry.fault = fault
            self.stats.event(cycle, "btq_resolve", uid=uid, taken=taken, target=target, fault=fault)

    def advance(self, oldest_uncommitted: float, cycle: int) -> None:
        for entry in self.entries:
            if entry.uid >= oldest_uncommitted:
                break
            if entry.confirmed is not None and not entry.safe:
                entry.safe = True
                self.stats.event(cycle, "btq_safe", uid=entry.uid)

    def confirm(self, uid: int, cycle: int) -> None:
        entry = self.by_uid.get(uid)
        if entry is not None and entry.confirmed is None:
            entry.confirmed = cycle
            self.stats.event(cycle, "btq_observe", uid=uid)
            self.confirmed_waiting += 1
            self.stats.samples["btq_issue_to_confirmation"].add(cycle - entry.allocated)

    def commit(self, uid: int, cycle: int) -> None:
        self.confirm(uid, cycle)
        entry = self.by_uid.get(uid)
        if entry is not None and not entry.safe:
            entry.safe = True
            self.stats.event(cycle, "btq_safe", uid=uid)

    def flush_younger(self, uid: int) -> None:
        while self.entries and self.entries[-1].uid > uid:
            entry = self.entries.pop()
            del self.by_uid[entry.uid]
            self.stats.counts["btq_flushed"] += 1
            if entry.confirmed is not None:
                self.confirmed_waiting -= 1
                self.stats.counts["btq_confirmed_flushed"] += 1

    def clear(self) -> None:
        self.pending.clear()
        self.feedback.clear()
        self.entries.clear()
        self.by_uid.clear()
        self.confirmed_waiting = 0

    def pop(self) -> TrainingEntry:
        entry = self.entries.popleft()
        del self.by_uid[entry.uid]
        self.confirmed_waiting -= entry.confirmed is not None
        return entry
