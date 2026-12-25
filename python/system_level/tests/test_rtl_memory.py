import unittest

from system_level.config import DEFAULTS, RTL_BLOCK
from system_level.instruction import Instruction
from system_level.metrics import Metrics
from system_level.rtl_memory import RTLMemory
from system_level.state import Entry
from system_level.workload import Timing
from test_pipeline import cycles, make, x


class RTLMemoryTests(unittest.TestCase):
    def setUp(self):
        self.mem = RTLMemory(DEFAULTS["memory"] | {"load_buffer_capacity": 2, "store_buffer_capacity": 2},
                             Metrics(True))

    def allocate(self, uid, kind, address, size=8, sources=()):
        insn = Instruction(kind, sources, address=address, size=size)
        entry = Entry(uid, uid, uid, insn, Timing(0, "l1", 1, False, 0), 1, {}, {}, 2)
        self.mem.allocate(entry)
        return entry

    def address(self, entry, cycle):
        self.assertFalse(self.mem.load_blocked(entry))
        self.mem.start_load(entry)
        entry.issued = cycle
        self.mem.request_load(entry, cycle)

    def test_address_before_data_and_youngest_covering_store(self):
        m = self.mem
        old = self.allocate(1, "store", 0)
        young = self.allocate(2, "store", 4, 4, (("x", 1), ("x", 2)))
        young.waiting[8] = ("x", 2)
        load = self.allocate(3, "load", 6, 2)
        other = self.allocate(4, "load", 16)
        m.begin_cycle()
        self.assertTrue(m.store_ready(old))
        self.assertFalse(m.store_ready(young))
        old.prepared = 2
        self.address(load, 2)
        self.assertTrue(m.load_blocked(other))
        m.begin_cycle()
        self.assertTrue(m.store_ready(young))
        self.assertEqual(m.complete(3), [])
        self.assertEqual(m.stats.counts["issue_blocked:store_address"], 1)
        self.address(other, 3)
        m.begin_cycle()
        self.assertEqual(m.complete(4), [])
        self.assertIn(other.uid, m.outstanding)
        young.waiting.clear()
        young.prepared = 4
        m.begin_cycle()
        self.assertCountEqual(m.complete(5), [load, other])
        self.assertEqual(m.stats.counts["load_requests"], 1)
        self.assertEqual(m.stats.events[-1]["store"], young.uid)

    def test_partial_match_blocks_older_complete_match(self):
        m = self.mem
        old = self.allocate(1, "store", 0)
        young = self.allocate(2, "store", 4, 4)
        load = self.allocate(3, "load", 0)
        m.begin_cycle()
        old.prepared = 2
        m.begin_cycle()
        young.prepared = 3
        self.address(load, 3)
        m.begin_cycle()
        self.assertTrue(m.must_split(young, load.instruction))
        self.assertEqual(m.complete(4), [])
        self.assertEqual(m.stats.counts["issue_blocked:store_conflict"], 1)
        self.assertFalse(m.outstanding)

    def test_unknown_and_io_addresses_do_not_forward(self):
        for uid, address in enumerate((None, 0x20000000), 1):
            store = self.allocate(uid, "store", address)
            load = Instruction("load", address=address, size=8)
            self.assertTrue(self.mem.must_split(store, load))

    def test_store_address_skips_pending_base_and_reuses_killed_suffix(self):
        m = self.mem
        oldest = self.allocate(1, "store", 0, sources=(("x", 1),))
        oldest.waiting[7] = ("x", 1)
        young = self.allocate(2, "store", 8)
        m.begin_cycle()
        self.assertFalse(m.store_ready(oldest))
        self.assertTrue(m.store_ready(young))
        young.valid = False
        m.squash(young, defer_store=True)
        self.assertEqual(m.store_occupancy, 1)
        self.assertEqual(m.dispatch_stall("store"), "store_buffer_full")
        oldest.waiting.clear()
        m.begin_cycle()
        self.assertTrue(m.store_ready(oldest))
        self.assertEqual(self.allocate(3, "store", 16).rs_index, young.rs_index)

    def test_store_cdb_wakeup_for_address_vs_data(self):
        # Data can join a resolved address on the wakeup edge. A late base needs the adder next cycle.
        for sources, prepared in (((x(1), x(2)), 4), ((x(2), x(1)), 3)):
            program = [Instruction("alu", destination=x(1)), Instruction("store", sources, address=8, size=8),
                       Instruction("load", address=8, size=4)]
            report = make(program, RTL_BLOCK, [Timing(0, "l1", 1, False, 0)] * 3,
                          architectures={"enabled": [RTL_BLOCK]}, simulation={"dispatch_width": 4},
                          execution={"units": {"lsu": {"rs_issue_width": 1}}}).run()
            self.assertEqual(cycles(report, "broadcast", 0), [3])
            self.assertEqual(cycles(report, "store_prepare"), [prepared])
            self.assertEqual(cycles(report, "load_forward"), [prepared + 1])
            self.assertEqual(cycles(report, "broadcast", 2), [prepared + 2])

    def test_killed_read_holds_slot_through_response_edge(self):
        m = self.mem
        load = self.allocate(1, "load", 0)
        self.allocate(2, "store", 0)
        m.begin_cycle()
        self.address(load, 2)
        self.assertEqual(m.complete(2), [])
        self.assertFalse(m.outstanding)
        m.begin_cycle()
        self.assertEqual(m.complete(3), [])
        self.assertIn(load.uid, m.outstanding)
        load.valid = False
        m.squash(load)
        self.assertEqual(m.load_occupancy, 1)
        m.begin_cycle()
        self.assertEqual(m.complete(4), [])
        self.assertEqual(m.load_occupancy, 0)
        self.assertEqual(m.stats.counts["killed_load_responses"], 1)
        other = self.allocate(3, "load", 8)
        self.assertNotEqual(other.rs_index, load.rs_index)
        self.assertEqual(m.dispatch_stall("load"), "load_buffer_full")
        m.begin_cycle()
        self.assertEqual(self.allocate(4, "load", 16).rs_index, load.rs_index)

    def test_independent_ports_with_ordered_store_release(self):
        m = self.mem
        load = self.allocate(1, "load", 8)
        stores = [self.allocate(i, "store", 0) for i in (2, 3)]
        for cycle, store in enumerate(stores, 2):
            m.begin_cycle()
            store.prepared = store.completed = cycle
            store.done = True
        m.begin_cycle()
        for store in stores:
            m.authorize(store, 4)
        self.assertEqual(m.drain(4), 0)
        self.address(load, 4)
        m.begin_cycle()
        self.assertEqual(m.drain(5), 1)
        self.assertEqual(m.complete(5), [])
        self.assertFalse(stores[1].launched)
        m.begin_cycle()
        self.assertEqual(m.drain(6), 1)
        self.assertEqual(m.complete(6), [load])
        self.assertTrue(stores[0].serviced)
        m.begin_cycle()
        m.complete(7)
        self.assertEqual(m.dispatch_stall("store"), "store_buffer_full")
        m.begin_cycle()
        self.assertEqual(self.allocate(4, "store", 16).rs_index, stores[0].rs_index)
