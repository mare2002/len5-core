"""Training feedback payloads for the cycle-level TAGE experiments."""

from collections import OrderedDict
from dataclasses import dataclass, field


COUNTERS = (
    "operations", "writes", "provider_updates", "allocation_attempts", "allocations",
    "suppressed_allocations", "suppressed_provider_updates", "buffer_hits", "buffer_misses",
    "buffer_evictions", "buffer_updates_on_hits", "broadcasts", "provider_forwarding_hits",
    "allocation_forwarding_hits", "broadcast_entries_updated", "broadcast_max_entries",
    "stale_direction_operands", "stale_usefulness_operands", "provider_replacement_hazards",
    "allocation_conflicts", "resolved_by_buffer", "resolved_by_broadcast", "unresolved_hazards",
    "stale_at_insertion", "stale_corrected_after_insertion", "stale_unresolved_at_training",
    "incorrect_provider_writes", "incorrect_allocation_writes", "usefulness_only_writes",
    "aging_writes",
)


@dataclass(frozen=True, slots=True)
class TaggedWrite:
    """No tag means a U-only mask. An Exit tag without a counter clears the way's valid bit."""

    bank: int
    row: object
    column: int
    tag: int | tuple | None = None
    counter: int | None = None
    useful: int = 0
    useful_mask: int = 0

    @property
    def location(self) -> tuple:
        return self.bank, self.row, self.column

    @property
    def invalidates_exit(self) -> bool:
        return self.tag is not None and self.counter is None

    def merge_useful(self, previous: int) -> int:
        return (previous & ~self.useful_mask) | (self.useful & self.useful_mask)


@dataclass(slots=True)
class TrainingMetadata:
    """Mutable operands for an issued branch. Its prediction remains on the fetch record."""

    provider: tuple | None
    provider_tag: int | tuple | None
    counter: int
    useful: int
    candidate: tuple | None
    candidate_useful: int
    replaced: bool = False
    insertion_hazards: set[str] = field(default_factory=set)

    def forward(self, write: TaggedWrite) -> tuple[bool, bool]:
        provider = self.provider == write.location
        candidate = self.candidate == write.location and bool(write.useful_mask)
        if provider:
            self.replaced |= write.tag is not None and write.tag != self.provider_tag
            if not self.replaced:
                if write.counter is not None:
                    self.counter = write.counter
                self.useful = write.merge_useful(self.useful)
        if candidate:
            self.candidate_useful = write.merge_useful(self.candidate_useful)
        return provider, candidate


class RecentTaggedWrites:
    """Per-bank physical locations, with explicit validity for partial writes."""

    def __init__(self, banks: int, depth: int, *, refresh_on_hit: bool):
        self.capacity = banks * depth
        self.depth = depth
        self.banks = [OrderedDict() for _ in range(banks)]
        self.refresh_on_hit = refresh_on_hit

    def lookup(self, location: tuple, stats) -> TaggedWrite | None:
        bank, row, column = location
        write = self.banks[bank].get((row, column))
        stats["tage_training_buffer_hits" if write else "tage_training_buffer_misses"] += 1
        return write

    def update(self, write: TaggedWrite, stats) -> None:
        entries = self.banks[write.bank]
        key = write.row, write.column
        previous = entries.get(key)
        # LEN5 baseline maintenance only affects usefulness already in the bypass.
        if previous is None and write.tag is None and not self.refresh_on_hit:
            return
        if previous is not None:
            stats["tage_training_buffer_updates_on_hits"] += 1
            write = TaggedWrite(write.bank, *key,
                                write.tag if write.tag is not None else previous.tag,
                                write.counter if write.counter is not None or write.invalidates_exit else previous.counter,
                                write.merge_useful(previous.useful),
                                previous.useful_mask | write.useful_mask)
        elif len(entries) >= self.depth:
            entries.popitem(last=False)
            stats["tage_training_buffer_evictions"] += 1
        entries[key] = write
        if self.refresh_on_hit:
            entries.move_to_end(key)

    def __len__(self) -> int:
        return sum(map(len, self.banks))
