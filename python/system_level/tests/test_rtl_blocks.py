"""Directed checks for the LEN5 block table's pre-edge selection rules."""

import unittest

from system_level.btq import BTQ
from system_level.config import configure
from system_level.instruction import Instruction
from system_level.metrics import Metrics
from system_level.rtl_blocks import RTLBlocks
from system_level.rtl_memory import RTLMemory
from system_level.state import Entry
from system_level.workload import Timing


class RTLBlockTests(unittest.TestCase):
    def start(self, direction="backward", depth=4, length=8, stores=8):
        config = configure({"basic_block": {"max_active_blocks": depth, "max_instructions": length,
                                             "merging": {"rtl_direction": direction}},
                            "memory": {"store_buffer_capacity": stores}})
        stats = Metrics(True)
        self.blocks = RTLBlocks(config["basic_block"], RTLMemory(config["memory"], stats), stats)
        self.cycle, self.uid, self.accepted = 1, 0, 0
        self.blocks.begin_cycle()
        return self.blocks

    def edge(self):
        self.blocks.end_cycle(self.accepted)
        self.cycle += 1
        self.accepted = 0
        self.blocks.begin_cycle()

    def issue(self, kind, rd=None, **kwargs):
        insn = Instruction(kind, destination=("x", rd) if rd else None, **kwargs)
        self.assertEqual(self.blocks.can_allocate(insn), "")
        self.uid += 1
        self.accepted += 1
        entry = Entry(self.uid, self.uid - 1, self.uid, insn, Timing(1, "", 0, False, 0),
                      self.cycle, {}, {}, self.cycle + 1)
        self.blocks.insert(entry, self.cycle)
        self.blocks.memory.allocate(entry)
        return entry

    def finish(self, *entries):
        for entry in entries:
            if entry.instruction.control:
                self.blocks.resolve(entry)
            self.blocks.capture(entry, self.cycle)
        self.blocks.drain_writeback(self.cycle)

    def test_two_ready_groups_publish_on_separate_edges(self):
        # Matches tb/expipe/block_table_tb.sv's two jumps, younger first.
        for direction in ("none", "backward", "forward"):
            b = self.start(direction, depth=2)
            first, second = self.issue("jump"), self.issue("jump")
            self.edge()
            self.finish(second)
            self.edge()
            self.assertEqual(b.merge(self.cycle), 0)
            self.finish(first)
            self.edge()
            self.assertEqual(b.publish(self.cycle), 1)
            self.assertEqual(b.merge(self.cycle), 0)
            self.assertEqual(b.can_allocate(Instruction("alu")), "block_capacity")
            self.edge()
            self.assertEqual(b.can_allocate(Instruction("alu")), "")
            self.assertEqual(b.publish(self.cycle), 1)

    def test_older_write_survives_until_publication(self):
        b = self.start()
        b.btq = BTQ(2, b.stats)
        slow, boundary = self.issue("div", 1), self.issue("branch")
        fast, end = self.issue("fp", 1), self.issue("jump")
        for entry in (boundary, end):
            b.btq.allocate(entry.uid, 0, entry.index, None, self.cycle)
        self.assertEqual((slow.physical, fast.physical), (("p", 0), ("p", 127)))
        self.edge()
        self.finish(fast, end)
        self.edge()
        self.assertEqual(b.merge(self.cycle), 0)
        self.finish(boundary)
        self.edge()
        self.assertEqual(b.merge(self.cycle), 1)
        self.assertTrue(b.fp_pending())
        self.assertTrue(all(e.confirmed is None for e in b.btq.entries))
        self.assertEqual(b.prf.occupancy("p"), 2)
        self.finish(slow)
        self.assertEqual(b.read(("x", 1)), fast.uid)
        self.edge()
        self.assertEqual(b.publish(self.cycle), 4)
        self.assertTrue(b.fp_pending())
        self.assertTrue(all(e.confirmed == self.cycle and e.safe for e in b.btq.entries))
        self.assertEqual(b.prf.occupancy("p"), 1)
        self.assertEqual(b.read(("x", 1)), fast.uid)
        # The displaced p0 cannot serve the same edge's issue prefix.
        self.assertEqual(self.issue("alu", 2).physical, ("p", 1))
        self.edge()
        self.assertFalse(b.fp_pending())
        self.assertEqual(self.issue("alu", 3).physical, ("p", 0))
        b.prf.check()

    def test_same_original_reuse_suppresses_late_producer(self):
        b = self.start()
        old, new = self.issue("div", 2), self.issue("alu", 2)
        self.assertEqual(old.physical, new.physical)
        self.edge()
        self.finish(new)
        self.edge()
        self.finish(old)
        self.assertEqual(b.stats.counts["prf_suppressed_writes"], 1)
        self.assertEqual(b.read(("x", 2)), new.uid)

    def test_forward_keeps_open_original_and_recovers_whole_group(self):
        b = self.start("forward", length=2)
        miss = self.issue("branch")
        old, end = self.issue("fp", 1), self.issue("jump")
        pending = self.issue("alu", 2)
        self.edge()
        self.finish(old, end)
        self.edge()
        self.assertEqual(b.merge(self.cycle), 1)
        self.assertEqual(b.groups[-1].slot, 2)
        new = self.issue("alu", 1)
        self.assertNotEqual(old.physical, new.physical)
        self.assertIsNone(b.open_span)
        self.assertTrue(b.fp_pending())
        self.edge()
        b.squash(pending)
        b.squash(new)
        b.invalidate(miss, self.cycle)
        self.assertEqual(b.flush(self.cycle), 1)
        self.edge()
        self.assertFalse(b.fp_pending())
        self.assertEqual(b.reserved, 1)
        self.assertEqual(b.prf.occupancy("p"), 0)
        b.prf.check()

    def test_fault_in_forward_receiver_keeps_older_replay_checkpoint(self):
        b = self.start("forward", length=1)
        head, older, fault = self.issue("div"), self.issue("alu", 1), self.issue("fp", 2)
        self.assertTrue(b.fp_pending())
        self.edge()
        self.finish(older)
        fault.faulted = True
        b.capture(fault, self.cycle)
        self.assertIsNone(b.owners[fault.uid].fault)
        self.edge()
        self.assertEqual(b.merge(self.cycle), 1)
        self.finish(head)
        self.edge()
        self.assertEqual(b.publish(self.cycle), 1)
        self.edge()
        self.assertEqual(b.publish(self.cycle), 0)
        self.assertEqual(b.groups[0].spans[0].start, older.index)
        self.assertIs(b.groups[0].spans[-1].fault, fault)
        b.discard_speculation()
        self.assertFalse(b.fp_pending())
        self.assertEqual(b.prf.occupancy("p"), 0)
        b.prf.check()

    def test_original_limit_and_disabled_merging(self):
        for direction in ("none", "backward"):
            b = self.start(direction, depth=2, length=1)
            self.issue("div")
            fast = self.issue("alu")
            self.edge()
            self.finish(fast)
            self.edge()
            self.assertEqual(b.merge(self.cycle), int(direction == "backward"))
            if direction == "backward":
                self.edge()
                fast = self.issue("alu")
                self.edge()
                self.finish(fast)
                self.edge()
                self.assertEqual(b.merge(self.cycle), 0)

    def test_idle_tail_uses_registered_pending_count(self):
        b = self.start()
        entry = self.issue("alu")
        self.edge()
        self.finish(entry)
        self.edge()
        self.assertIsNotNone(b.open_span)
        self.edge()
        self.assertIsNone(b.open_span)

    def test_load_forwarding_and_unforwardable_overlap(self):
        b = self.start("forward")
        self.issue("branch")
        store = self.issue("store", address=32, size=4)
        full = self.issue("load", address=32, size=4)
        self.issue("load", address=32, size=8)
        self.assertEqual(len(b.groups), 3)
        self.edge()
        self.finish(store, full)
        self.edge()
        self.assertEqual(b.merge(self.cycle), 0)

    def test_forward_reserves_space_for_open_tail_stores(self):
        b = self.start("forward", stores=1)
        self.issue("branch")
        store = self.issue("store", address=16, size=4)
        end = self.issue("jump")
        self.issue("alu")
        self.edge()
        self.finish(store, end)
        self.edge()
        self.assertEqual(b.merge(self.cycle), 0)
        self.issue("branch")
        self.edge()
        self.assertEqual(b.merge(self.cycle), 1)
