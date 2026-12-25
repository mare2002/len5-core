"""Serial, pipeline and visibility tests for the delayed shared-magnitude SC."""
from collections import Counter
from copy import deepcopy
from itertools import product
from random import Random
from unittest import TestCase

from system_level import minsc_profiles
from system_level.metasc import MetadataSC, Recent, MaskedBank, widths
from system_level.metasc_observe import Observer, increment
from system_level.sc_profiles import design
from system_level.sc_report import ledger
from system_level.tests.test_minsc import BASES, program, machine, START, deliver, bundle

LIVE = [b+"__mbound6__mcpeak__mshare24__"+g for b,g in
        zip(BASES,("msunanimous","mthreshold2"))]
ROWS = (0,)*6


def spec(suffix):
    return design(LIVE[0]+"__z"+suffix)[1]["config"]["frontend"]["tage"]["corrector"]


def write(values, i, row, slot, value, groups=2):
    """Independent oracle. Replace the affected signed values, no packed operations."""
    q = value if value >= 0 else -value-1
    for s in range(slot%groups,8,groups):
        old = values.get((i,row,s),-(i%2))
        values[i,row,s] = value if slot==s else (q if old>=0 else -q-1)


class Forwarding(TestCase):
    def test_snapshot_evicted_hit_and_saturation(self):
        stats = Counter()
        for mode,expected in (("global",1),("refresh",2),("kill",None),("age",None)):
            buf = Recent(mode,2,2)
            snap = buf.capture(ROWS,1,[2]*6)
            buf.publish(ROWS,1,(3,)*6,stats)
            self.assertEqual(buf.resolve(ROWS,snap,stats),((3,)*6,True))
            for row in (1,2):
                buf.publish((row,)*6,3,(-1,)*6,stats)
            v,ok = buf.resolve(ROWS,snap,stats)
            self.assertEqual(increment(v[0],False) if ok else None,expected)
        self.assertEqual(increment(increment(3,True),False),2)
        self.assertEqual(increment(-1,True),0)
        self.assertEqual(increment(-4,False),-4)

    def test_youngest_component_and_eviction(self):
        for mode in ("global","bank","merge","refresh"):
            stats = Counter()
            buf = Recent(mode,4,2)
            snap = buf.capture(ROWS,1,[2]*6)
            buf.publish(ROWS,1,(-1,)*6,stats)
            buf.publish(ROWS,3,(2,)*6,stats)
            buf.publish(ROWS,6,(-2,)*6,stats)
            buf.publish(ROWS,7,(1,None)*3,stats)
            self.assertEqual(buf.resolve(ROWS,snap,stats),((-2,-3)*3,True))
            if mode!="merge":
                self.assertEqual(stats["sc_meta_multiple"],6)
            else:
                self.assertEqual(stats["sc_meta_coalesced"],9)

    def test_exhaustive_two_lanes_with_repeated_alias(self):
        # Choose the launch point before, amid or after writes. Older buffer
        # hits must not rewind a newer snapshot. Empty writes consume no slot.
        alphabet = [(0,1,0),(0,1,-1),(0,3,2),(1,1,3),(0,1,None)]
        c = Counter()
        for depth in (0,1,2):
            for word in product(alphabet,repeat=4):
                buf = Recent("refresh",depth,2)
                expected = {}
                clients = []
                for row,s,v in word:
                    clients.append(buf.capture(ROWS,1,[expected.get((0,0,1),0)]*6))
                    buf.publish((row,)*6,s,(v,)*6,c)
                    if v is not None:
                        write(expected,0,row,s,v)
                for snap in clients:
                    self.assertEqual(buf.resolve(ROWS,snap,c),((expected.get((0,0,1),0),)*6,True))

    def test_delayed_random_masks(self):
        stats = Counter()
        for mode,trail in [("global",0),("bank",0),("merge",0),("refresh",0),("kill",0),
                           ("age",0),("age",2),("age",8)]:
            for depth in (0,1,2,3,4,8,16):
                rng = Random(20161)
                buf = Recent(mode,depth,2,trail)
                state,active = {},[]
                for tick in range(700):
                    rows = tuple(rng.randrange(3) for _ in range(6))
                    slot = rng.randrange(8)
                    def read(k,s):
                        return tuple(state.get((i,r,s),-(i%2)) for i,r in enumerate(k))
                    active.append((rows,buf.capture(rows,slot,read(rows,slot))))
                    if len(active)>rng.randrange(1,28):
                        keys,snap = active.pop(0)
                        v,ok = buf.resolve(keys,snap,stats)
                        if ok and mode in ("refresh","kill","age"):
                            self.assertEqual(v,read(keys,snap.slot),(tick,mode,depth))
                    updates = tuple(rng.choice([None,-4,-2,-1,0,1,2,3]) for i in rows)
                    buf.publish(rows,slot,updates,stats)
                    for i,v in enumerate(updates):
                        if v is not None:
                            write(state,i,rows[i],slot,v)
                    self.assertLessEqual(len(buf.log),depth)
                    self.assertLessEqual(len(buf.conflicts),trail)
                    self.assertTrue(all(len(f)<=depth for f in buf.fifos))

    def test_tagged_trail(self):
        for row,allowed in ((0,False),(16,False),(5,True)):
            recent = Recent("age",1,2,2)
            snap = recent.capture(ROWS,5,[2]*6)
            recent.publish((row,)*6,1,(1,)*6,Counter())
            recent.publish(ROWS,0,(2,)*6,Counter())
            self.assertEqual(recent.resolve(ROWS,snap,Counter())[1],allowed)
            recent.publish(ROWS,5,(-1,)*6,Counter())
            self.assertEqual(recent.resolve(ROWS,snap,Counter()),((-1,)*6,True))
            recent.publish(ROWS,0,(2,)*6,Counter())
            self.assertFalse(recent.resolve(ROWS,snap,Counter())[1])
        with self.assertRaises(ValueError):
            MetadataSC(spec("global2__ztrail4"))

    def test_silent_bank_keeps_latest_saturated_operand(self):
        for guard,carry in (("global2",False),("global2",True),("age2",True)):
            sc = MetadataSC(spec(guard+("__zcarry" if carry else "")))
            stats = Counter()
            snap = sc.recent.capture(ROWS,6,[2]*6)
            # Bank zero reaches saturation. The next two qualifying services
            # hit that row but only write the other five banks.
            for i in range(3):
                values = (2 if i==0 else 3,)+(-1,)*5
                sc.commit(((0,)+(i,)*5,6,values,-3,True,0,False),stats)
            values,ok = sc.recent.resolve(ROWS,snap,stats)
            self.assertEqual(sc.tables[0].writes,1)
            self.assertEqual(values[0],3 if carry else 2)
            self.assertEqual(ok,guard=="global2")
            self.assertEqual(stats["sc_meta_carried"],2 if carry else 0)

    def test_proof_partial_gate(self):
        sc = MetadataSC(spec("age2__zproof"))
        rng = Random(26593)
        stats = Counter()
        for _ in range(150):
            known = tuple(rng.randrange(-4,4) for _ in range(4))
            bias = rng.choice((-21,-9,-3,3,9,21))
            taken = rng.choice((True,False))
            before = stats["sc_updates"]
            sc.commit((ROWS,1,known+(None,None),bias,taken,0,bias>0),stats)
            must = True
            for v,w in product(range(-4,4),repeat=2):
                total = 2*(sum(known)+v+w)+6+bias
                must &= (total>0)!=taken or abs(total)<16
            self.assertEqual(stats["sc_updates"]-before,int(must))
        self.assertGreater(stats["sc_updates"],0)
        self.assertTrue(all(bank.writes==0 for bank in sc.tables[-2:]))

    def test_no_service_port(self):
        bank = MaskedBank(1,2,0)
        bank.open = True
        old = bank.predict(0)
        bank.open = False
        bank.write(0,3,-4)
        self.assertEqual(old,0)
        with self.assertRaises(AssertionError):
            bank.predict(0)
        bank.open = True
        self.assertEqual(bank.predict(0),8+(3<<10))
        self.assertEqual((bank.reads,bank.writes),(2,1))
        with self.assertRaises(AssertionError):
            MetadataSC(spec("global2")).read(0,ROWS,None,service=True)

    def test_counterexamples_to_cold_disagreement(self):
        for rule in ("disagree","help","accepted","feedback","challenge","adapt","contest"):
            sc = MetadataSC(spec("age4__z"+rule))
            stats = Counter()
            sc.commit((ROWS,3,(0,-1)*3,-3,True,0,False),stats)
            self.assertEqual(stats["sc_updates"],int(rule not in ("disagree","help","accepted")))
            # A harmful correction when the raw prediction was right.
            sc.commit((ROWS,3,(1,)*6,-3,False,1,False),stats)
            self.assertTrue(all(bank._sign[3][0]==0 for bank in sc.tables))

    def test_interleaved_magnitude_masks(self):
        for mode in ("refresh","merge","bank","global"):
            buf = Recent(mode,1,2,wiring="rotate")
            # 1=001, 5=101. They collide under slot bits 0 and 1 only.
            snap = buf.capture(ROWS,1,[-1]*6)
            buf.publish(ROWS,5,(3,)*6,Counter())
            got,_ = buf.resolve(ROWS,snap,Counter())
            self.assertEqual(got,(-4,-4,-1,-4,-4,-1))
        with self.assertRaises(ValueError):
            MetadataSC(spec("age2__ztrail2__zrotate"))

    def test_folded_address_dependencies(self):
        from system_level.metasc import FoldKey
        rng = Random(74510)
        for suffix in ("refresh0__zfolded","refresh2__zfolded__zshort","refresh0__zfolded__zcut4"):
            sc = MetadataSC(spec(suffix))
            cases = [(1<<i,0) for i in range(2,64)]+[(0,1<<i) for i in range(64)]
            cases.extend((rng.getrandbits(64),rng.getrandbits(64)) for _ in range(500))
            for pc,h in cases:
                expected = tuple(sc.address(pc,h))
                key = FoldKey(pc & 0x3fffffe0,h & 65535,expected[4:])
                self.assertEqual(key.expand(sc.address),expected)

    def test_posted_write_and_new_fetch(self):
        sc = MetadataSC(spec("refresh2__zpipe"))
        counts = Counter()
        raw = dict(slot=3,provider=None,winner=6,alternate_exit=1,bim=(0,1),sc_stop=False)
        snap = sc.recent.capture(ROWS,3,[0,-1]*3)
        raw["sc_snapshot"] = snap
        raw["sc_vote"] = object()  # diagnostics deliberately inaccessible
        sc.confirm(0,0,raw,True,counts,3)
        self.assertEqual(counts["sc_writes"],0)
        sc.launched = ROWS
        sc.tick(counts)
        self.assertEqual(counts["sc_writes"],6)
        self.assertEqual(counts["sc_meta_rw_collision"],6)
        self.assertEqual(sc.recent.resolve(ROWS,snap,counts),((1,0)*3,True))
        sc.tick(counts)
        self.assertEqual(counts["sc_writes"],6)
        self.assertTrue(all(b.reads==0 for b in sc.tables))

    def test_byte_enable_preserves_neighbors(self):
        for suffix in ("refresh0","age1","age4__zcarry","age8"):
            rng = Random(4135)
            sc = MetadataSC(spec(suffix+"__zbyte"))
            state,queue,c = {},[],Counter()
            for tick in range(1200):
                s = rng.randrange(8)
                weights = [state.get((i,0,s),-(i%2)) for i in range(6)]
                snap = sc.recent.capture(ROWS,s,weights)
                snap.signs = [sum(int(state.get((i,0,j),-(i%2))<0)<<(j>>1)
                                  for j in range(s%2,8,2)) for i in range(6)]
                queue.append(dict(slot=s,winner=None,provider=None,alternate_exit=None,
                                  bim=(0,1),sc_snapshot=snap))
                if len(queue)<rng.randrange(12):
                    continue
                m = queue.pop(0)
                s = m["slot"]
                taken = rng.random()<.5
                old = [state.get((i,0,s),-(i%2)) for i in range(6)]
                z = 2*sum(old)+6-3
                before = c["sc_meta_suppressed"]
                sc.confirm(0,0,m,taken,c,tick)
                if c["sc_meta_suppressed"]==before and ((z>0)!=taken or abs(z)<16):
                    for i,w in enumerate(old):
                        write(state,i,0,s,increment(w,taken))
                for i,bank in enumerate(sc.tables):
                    for j in range(8):
                        v = state.get((i,0,j),-(i%2))
                        self.assertEqual((bank._sign[j][0],bank._q[j%2][0]),
                                         (int(v<0),v if v>=0 else -1-v))
            self.assertGreater(c["sc_writes"],100)
        for bad in ("global2","age4__zproof","age4__zsplit","refresh2"):
            with self.assertRaises(ValueError):
                MetadataSC(spec(bad+"__zbyte"))

    def test_serial_transition_random(self):
        rng = Random(7791)
        for groups in (1,2,4):
            config = dict(spec("refresh2"),group=8//groups)
            sc = MetadataSC(config)
            state,queue,c = {},[],Counter()
            keys = (0,)*6
            for tick in range(1600):
                slot = rng.randrange(8)
                values = [state.get((i,0,slot),-(i%2)) for i in range(6)]
                snap = sc.recent.capture(keys,slot,values)
                queue.append(dict(slot=slot,winner=rng.choice([None,slot]),provider=None,
                                  alternate_exit=None,bim=(0,rng.randrange(4)),sc_snapshot=snap))
                if len(queue) < rng.randrange(35):
                    continue
                m = queue.pop(0)
                actual = rng.random()<.5
                s = m["slot"]
                old = [state.get((i,0,s),-(i%2)) for i in range(6)]
                q = int(m["bim"][1] in (0,3))
                z = 2*sum(old)+6+(3 if m["winner"]==s else -3)*(2*q+1)
                if (z>0)!=actual or abs(z)<16:
                    for i,v in enumerate(old):
                        write(state,i,0,s,increment(v,actual),groups)
                sc.confirm(0,0,m,actual,c,tick)
                for i,bank in enumerate(sc.tables):
                    # Test-only inspection of physical columns between operations.
                    for j in range(8):
                        a = state.get((i,0,j),-(i%2))
                        self.assertEqual((bank._sign[j][0],bank._q[j%groups][0]),
                                         (int(a<0),a if a>=0 else -1-a))


class Integration(TestCase):
    def test_authorization_and_wrap_under_pressure(self):
        for parent in LIVE:
            cfg,desc = design(parent+"__zage4__zproof__zpipe")
            sim = machine(program(),desc["arch"],config=cfg)
            fe = sim.frontend
            # Synthetic pressure on the resolved instance. All measured runs retain BTQ16.
            fe.btq.capacity = 5
            sc = fe.predictors.tage.sc
            sc.observer = Observer(sim,sc)
            old_service,old_confirm = fe.train_client,sc.confirm
            serviced = set()
            current = None
            def service(entry,cycle,client):
                nonlocal current
                current = entry
                old_service(entry,cycle,client)
                current = None
            def confirm(start,h,m,taken,stats,cycle):
                self.assertTrue(current.safe and current.confirmed is not None)
                self.assertIsNotNone(current.index)
                self.assertFalse(current.fault)
                self.assertEqual(current.resolution[0],taken)
                self.assertNotIn(current.uid,serviced)
                serviced.add(current.uid)
                old_confirm(start,h,m,taken,stats,cycle)
            fe.train_client,sc.confirm = service,confirm
            sim.run()
            counts = sim.stats.counts
            self.assertGreater(len(serviced),fe.ring.capacity)
            self.assertGreater(counts["btq_dropped"],0)
            self.assertGreater(counts["fe_redirects:backend"],0)
            self.assertEqual(counts["sc_meta_services"],len(serviced))
            self.assertEqual(counts["sc_meta_expired"]+counts["sc_meta_incorrect"],0)
            self.assertEqual(sum(b.writes for b in sc.tables),counts["sc_writes"])

    def test_redirect_kills_pending_training(self):
        fe = bundle(LIVE[0]+"__zrefresh0")
        b = deliver(fe,START)
        sc = fe.predictors.tage.sc
        q = fe.btq
        for uid,item in enumerate(b.fetched,1):
            if item.static.cfi=="branch":
                self.assertTrue(q.allocate(uid,0,None,item,cycle=6))
                q.resolve(uid,7,False,None,False)
        self.assertGreater(len(q.entries),0)
        q.flush_younger(0)
        self.assertFalse(q.entries)
        self.assertFalse(q.by_uid)
        self.assertTrue(all(bank.writes==0 for bank in sc.tables))

    def test_repair_with_a_hidden_suffix(self):
        for parent in LIVE:
            fe = bundle(parent+"__zrefresh0")
            sc = fe.predictors.tage.sc
            for i,(bank,row) in enumerate(zip(sc.tables,sc.address(START,0))):
                bank.write(row,3,1 if i<2 else 0)
            b = deliver(fe,START)
            m = b.lookup[START+12][1]["tage"]
            self.assertEqual((m["winner"],m["sc_vote"].score,b.exit),(6,7,3))
            # No information beyond a false T3. Unavailable suffix must
            # never be inspected, even if the simulator has already decoded it.
            b.lookup[START+24][1]["tage"] = object()
            sc.confirm(START,0,m,False,Counter(),9)
            for i,(bank,row) in enumerate(zip(sc.tables,sc.address(START,0))):
                self.assertEqual(bank._sign[3][row],int(i>=2))
                self.assertEqual(bank._sign[6][row],i&1)
                self.assertEqual(bank._q[0][row],0)

    def test_storage(self):
        for parent,live in zip(BASES,LIVE):
            base = ledger(design(parent)[1])
            for suffix in ("global0","global2","refresh0","bank8","merge4","kill2","age2__zpipe"):
                desc = design(live+"__z"+suffix)[1]
                hw = ledger(desc)
                lane,packet,forward,launch,pipe = widths(desc["config"]["frontend"]["tage"]["corrector"])
                self.assertEqual(hw["sram_bits"]-base["sram_bits"],11712)
                self.assertEqual(hw["implementation_bits"]-base["implementation_bits"],
                                 11712+72+76+741+lane*32+packet*7+forward+launch+pipe)
                self.assertEqual(hw["direction_rf_bits"],0)
            with self.assertRaises(ValueError):
                MetadataSC(dict(spec("global2"),metadata=dict(mode="global",depth=17)))

    def test_no_future_evidence(self):
        fe = bundle(LIVE[0]+"__zrefresh0")
        b = deliver(fe,START)
        m = b.lookup[START+12][1]["tage"]
        sc = fe.predictors.tage.sc
        m["sc_vote"] = object()
        m["sc_last"] = m["sc_exit"] = object()
        sc.confirm(START,0,m,False,Counter(),310)
        self.assertTrue(all(k.writes<=1 for k in sc.tables))
        for bank in sc.tables:
            self.assertEqual(sum(bank._sign[6]),len(bank._sign[6])*bank._sign[6][0])

    def test_every_cycle(self):
        instructions = program()
        def events(profile, watch=True):
            cfg,d = design(profile)
            sim = machine(instructions,d["arch"],config=cfg)
            fe = sim.frontend
            tage = fe.predictors.tage
            sc = tage.sc
            if watch and isinstance(sc,MetadataSC):
                sc.observer = Observer(sim,sc)
            log = []
            step,lookup,train,write = sim.step,fe.direction_lookup,fe.train_client,tage._tagged_write
            def read(b,h):
                r = lookup(b,h)
                log.append(("P",sim.cycle,b.pc,h,tuple((pc,v) for pc,(v,_) in r.items())))
                return r
            def service(entry,cycle,client):
                log.append(("T",cycle,entry.index,entry.resolution,client))
                train(entry,cycle,client)
            def update(w,stats,**kw):
                log.append(("W",sim.cycle,repr(w),kw))
                return write(w,stats,**kw)
            def clock():
                p = step()
                log.append((sim.cycle,sim.committed,fe.history,fe.ring.next,tage.allocation_mask,
                    tuple(sim.stats.counts[k] for k in ("btq_dropped","fe_redirects:final",
                        "fe_redirects:backend","tage_training_writes","bp_cond_misses_taken","bp_cond_misses_nt"))))
                return p
            sim.step,fe.direction_lookup,fe.train_client,tage._tagged_write = clock,read,service,update
            sim.run()
            self.assertEqual(sim.committed,len(instructions))
            if isinstance(sc,MetadataSC) and not sc.reference:
                self.assertGreater(sum(b.writes for b in sc.tables),0)
                self.assertEqual(sum(b.reads for b in sc.tables),sim.stats.counts["sc_physical_reads"])
            return log,repr(tage.storage),[fe.predictors.tage_base.table.get(i) for i in range(2048)]
        for parent,live in zip(BASES,LIVE):
            frozen = events(parent)
            shadow = parent+"__mcenter__mcpeak__mshare24__mshadow__zrefresh0"
            self.assertEqual(frozen,events(shadow))
            reference = events(live)
            for suffix in ("__zrefresh0","__zrefresh2","__zrefresh0__zfolded",
                           "__zrefresh0__zfolded__zbyte"):
                self.assertEqual(reference,events(live+suffix))
            self.assertEqual(events(live+"__zrefresh0__zpipe"),events(live+"__zlive0__zpipe"))

    def test_ring_reuse_and_aba(self):
        from system_level.metasc import RequestPool, Snapshot
        pool = RequestPool(4)
        x,y = Snapshot([],None,3),Snapshot([],None,5)
        pointer = pool.push((0,)*6)
        pool.attach(x,pointer)
        pool.attach(y,pointer)
        for i in range(3):
            pool.push((i+1,)*6)
        self.assertEqual(pool.request(y),(0,)*6)
        pool.push((0,)*6)
        self.assertIsNone(pool.request(x))
        self.assertIsNone(pool.request(y))
        for i in range(8):
            pool.push((i,)*6)
        self.assertIsNone(pool.request(x))

    def test_narrow_shelf_and_gates(self):
        for mode in ("age4__zpool4","global2__zpool16","global2__zbits1","merge2__zbits2",
                     "age1__zproof","age2__ztrail4__zproof","global2__zrepair","refresh0__zprefix",
                     "age4__zpool8__zranks1","age2__ztrail4__zpool8__zranks2","age4__zcarry__zpool16__zranks3",
                     "age4__zpool8__ziq","age2__zpool8__zranks2__ziq",
                     "refresh0__zrotate","age3__zsplit","age6__zstripe","age4__zrotate__zpool8",
                     "global2__zfirst","global2__zpred","global2__zblocked","global2__zaccepted"):
            cfg,d = design(LIVE[1]+"__z"+mode)
            sim = machine(program()[:450],d["arch"],config=cfg)
            sc = sim.frontend.predictors.tage.sc
            sc.observer = Observer(sim,sc)
            sim.run()
            c = sim.stats.counts
            self.assertEqual(c["sc_live_reads"],0)
            self.assertGreater(c["sc_meta_operands"],0)
            if "pool" in mode:
                self.assertGreater(c["sc_meta_group_writes"],0)
                self.assertEqual(ledger(d)["tagged_bits"],44032)
                self.assertEqual(c["sc_meta_group_reads"]+c["sc_meta_pool_expired"],c["sc_meta_services"])
