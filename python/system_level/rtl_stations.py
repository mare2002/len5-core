"""LEN5 separate reservation stations and fixed CDB channels, without allocation FIFOs."""

from collections import Counter, defaultdict
from heapq import heappop, heappush

from .config import UNIT_FOR
from .state import Entry


class RTLStations:
    def __init__(self, sim):
        self.sim = sim
        self.rr = {name for name, unit in sim.enabled.items()
                   if name not in ("branch", "lsu") and unit.get("rtl_rr", True)}
        self.slots = {name: {} for name in sim.enabled if name != "lsu"}
        self.admitted = Counter()
        self.draining = []
        self.rounds = {}
        self.held_ex = {}
        self.held_result = {}

    def begin_cycle(self):
        # The free encoders see registered state, before this edge's transfers.
        self.free = {name: set(range(self.sim.rs_limits[name][0])) - slots.keys()
                     for name, slots in self.slots.items()}
        self.admitted.clear()
        while self.draining and self.draining[0][0] <= self.sim.cycle:
            _, name, index = heappop(self.draining)
            del self.slots[name][index]

    def dispatch_stall(self, name: str) -> str:
        if self.admitted[name] >= self.sim.rs_limits[name][1]:
            return "rs_width:" + name
        if name != "lsu" and not self.free[name]:
            return "rs_full:" + name
        return ""

    def insert(self, entry: Entry):
        name = UNIT_FOR[entry.kind]
        self.admitted[name] += 1
        if name != "lsu":  # The load and store queues own their own indices.
            entry.rs_index = max(self.free[name])
            self.free[name].remove(entry.rs_index)
            self.slots[name][entry.rs_index] = entry

    def occupancy(self, name: str) -> int:
        return len(self.slots[name]) if name != "lsu" else self.sim.rs_occupancy[name]

    def release(self, entry: Entry):
        name = UNIT_FOR[entry.kind]
        if name == "lsu" or self.slots[name].get(entry.rs_index) is not entry:
            return
        due = entry.issued + entry.timing.execution
        if not entry.valid and entry.issued and due > self.sim.cycle:
            # A killed operation still owns its return index until its response.
            heappush(self.draining, (due, name, entry.rs_index))
        else:
            del self.slots[name][entry.rs_index]

    def _rank(self, name, key, requests):
        if len(requests) == 1:
            return
        if name in self.rr:
            pending = self.rounds.get(key, ())
            requests.sort(key=lambda e: (e.uid not in pending, e.rs_index))
        else:
            requests.sort(key=lambda e: e.rs_index, reverse=name != "lsu")

    def _advance(self, key, requests, accepted):
        # rr_arbiter_multi snapshots a fresh round only on a new acceptance.
        valid = {e.uid for e in requests}
        pending = self.rounds.get(key, set())
        self.rounds[key] = (valid if accepted - pending else pending & valid) - accepted

    def ready_entries(self):
        requests = defaultdict(list)
        for entry in self.sim.rs.values():
            # A store can capture data from the CDB on its address-completion edge.
            if not entry.waiting and (entry.ready_since <= self.sim.cycle or entry.kind == "store"):
                name = UNIT_FOR[entry.kind]
                requests[entry.kind if name == "lsu" else name].append(entry)
        for name, ready in requests.items():
            if name in ("load", "store"):
                # RTLMemory selects one store address. Several waiting stores
                # may receive their data together after address generation.
                lane = int(name == "store")
                if self.sim.lanes["lsu"][lane][0] <= self.sim.cycle:
                    if name == "load":
                        ready.sort(key=lambda e: e.rs_index)
                    for entry in ready:
                        yield entry, lane
                        if name == "load" and entry.issued:
                            break
                continue

            self._rank(name, name, ready)
            lanes = self.sim.lanes[name]
            if len(lanes) == 1:
                held = self.held_ex.pop(name, None)
                if held is not None:
                    ready.sort(key=lambda e: e.uid != held)
                if lanes[0][0] > self.sim.cycle:
                    self.held_ex[name] = ready[0].uid
            available = (i for i, lane in enumerate(lanes) if lane[0] <= self.sim.cycle)
            accepted = set()
            for entry, lane in zip(ready, available):
                yield entry, lane
                if entry.issued:
                    accepted.add(entry.uid)
            if len(accepted) < len(ready):
                self.sim.stats.counts["issue_blocked:execution_unit:" + name] += len(ready) - len(accepted)
            if name in self.rr:
                self._advance(name, ready, accepted)

    def accept(self, entry: Entry, lane: int):
        name = UNIT_FOR[entry.kind]
        if name not in self.sim.shared_outputs:
            ports = self.sim.cdb_ports[entry.kind]
            index = entry.rs_index if name in self.sim.indexed_stations else lane
            entry.cdb_port = ports[index % len(ports)]

    def select_broadcasts(self):
        # A denied local offer stays on its wire. The global arbiters never
        # backpressure the registered commit inputs, so rank decides each row.
        groups = defaultdict(list)
        for _, entry in self.sim.cdb.values():
            name = UNIT_FOR[entry.kind]
            port = None if name in self.sim.shared_outputs else entry.cdb_port
            groups[name, port].append(entry)

        offers = {}
        for key, requests in groups.items():
            name, port = key
            ports = (port,) if port is not None else self.sim.cdb_ports[name]
            self._rank(name, key, requests)
            fresh = []
            for entry in requests:
                if self.held_result.get(entry.cdb_port) == entry.uid:
                    offers[entry.cdb_port] = entry
                else:
                    fresh.append(entry)
            for output, entry in zip((p for p in ports if p not in offers), fresh):
                entry.cdb_port = output
                offers[output] = entry

        winners = {}
        for port, entry in offers.items():
            if port.channel not in winners or port.rank < winners[port.channel].cdb_port.rank:
                winners[port.channel] = entry
        accepted = {e.uid for e in winners.values()}
        self.held_result = {p: e.uid for p, e in offers.items() if e.uid not in accepted}
        for key, requests in groups.items():
            if key[0] in self.rr:
                self._advance(key, requests, {e.uid for e in requests if e.uid in accepted})
        return [self.sim.cdb[entry.uid] for _, entry in sorted(winners.items())]
