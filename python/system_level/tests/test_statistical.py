"""Independent arithmetic and integration checks for LEN5's statistical correction study."""
from collections import Counter
from random import Random
from unittest import TestCase

from system_level.sc_profiles import design
from system_level.statistical import Corrector, validate
from system_level.tests.test_exit_signed import deliver
from system_level.tests.test_exit_packed import put
from system_level.tests.test_independent import I, machine
from system_level.tests.test_version_b import START


def fixture(profile, jump=None):
    cfg, resolved = design(profile)
    code = []
    for slot in range(8):
        pc = START + 4 * slot
        if slot == jump:
            code.append(I("jump", pc=pc, static_target=START+64, next_pc=START+64, taken=True))
        elif slot in (1, 3, 5, 6):
            code.append(I("branch", pc=pc, static_target=START+64, next_pc=pc+4, taken=False))
        else:
            code.append(I("alu", pc=pc, next_pc=pc+4))
    fe = machine(code, resolved["arch"], config=cfg).frontend
    base = fe.predictors.tage_base
    for slot in (1, 3, 5, 6):
        base.table.set(base.index(START+4*slot), 2 if slot == 1 else 1)
    return fe


class Arithmetic(TestCase):
    def test_center_gate_and_threshold(self):
        sc = Corrector(dict(rows=2, bits=3, history=[0, 4], prior=0, gate=4, train=4))
        for primary in (False, True):
            vote = sc.evaluate((0, 0), 0, primary, 1, False, False)
            self.assertEqual((vote.score, vote.proposed, vote.accepted), (0, primary, False))
        sc.values[0][0] = 2
        vote = sc.evaluate((0, 0), 0, False, 1, False, False)
        self.assertEqual((vote.score, vote.weak, vote.accepted), (4, False, False))
        sc.values[0][0] = 3
        self.assertTrue(sc.evaluate((0, 0), 0, False, 1, False, False).accepted)

    def test_randomized_counter_oracle(self):
        rng = Random(198)
        for mode in ("error", "direction"):
            for partition in ("sign", "none"):
                sc = Corrector(dict(rows=[8, 4], bits=3, history=[0, 6], prior=3, gate=2, train=80,
                                    mode=mode, partition=partition))
                cells = {}
                stats = Counter()
                for cycle in range(3000):
                    a = (rng.randrange(8), rng.randrange(4))
                    s = rng.randrange(8)
                    raw = bool(rng.getrandbits(1))
                    actual = bool(rng.getrandbits(1))
                    conf = rng.randrange(1, 5)
                    col = s + (8 if partition == "sign" and raw else 0)
                    terms = [cells.get((i, r, col), -i) for i, r in enumerate(a)]
                    y = sum(2*x+1 for x in terms)
                    if raw and mode == "error":
                        y = -y
                    y += (3 if raw else -3) * (2*conf-1)
                    expected = y < -2 if raw else y > 2
                    v = sc.evaluate(a, s, raw, conf, True, False)
                    self.assertEqual((v.score, v.accepted), (y, expected))
                    sc.train(v, actual, stats, cycle)
                    update = raw != actual if mode == "error" else actual
                    for i, r in enumerate(a):
                        new = min(3, max(-4, terms[i] + (1 if update else -1)))
                        cells[i, r, col] = new
                        self.assertEqual(sc.values[i][r*sc.width+col], new)
                self.assertEqual(stats["sc_stale"], 0)

    def test_read_old_fifo_and_single_write(self):
        for storage in ("snapshot", "rf"):
            sc = Corrector(dict(rows=4, bits=3, history=[0], train=200, storage=storage, forward=1))
            counts = Counter()
            a = sc.evaluate((0,), 3, False, 1, False, False)
            sc.train(a, True, counts, 1)
            with self.assertRaises(AssertionError):
                sc.train(a, True, counts, 1)
            sc.train(a, True, counts, 2)
            self.assertEqual((a.weights, sc.values[0][3]), ((0,), 2))
            sc.train(sc.evaluate((1,), 3, True, 1, False, False), True, counts, 3)
            sc.train(a, False, counts, 4)
            self.assertEqual(sc.values[0][3], -1 if storage=="snapshot" else 1)
            self.assertEqual(counts["sc_stale"], storage=="snapshot")
            for cycle in range(5, 30):
                sc.train(sc.evaluate((0,), 3, True, 1, False, False), cycle < 14, counts, cycle)
                if cycle == 13:
                    self.assertEqual(sc.values[0][3], 3)
            self.assertEqual(sc.values[0][3], -4)



class Integration(TestCase):
    def test_parallel_changes_first_legal_and_jump(self):
        from system_level.frontend import Bundle
        for name in ("full__gehl", "dual__gehl", "dual_tail__gehl"):
            for start, jump in ((0, None), (3, None), (0, 4)):
                fe = fixture(name, jump)
                sc = fe.predictors.tage.sc
                pc = START+4*start
                for i, a in enumerate(sc.addresses(pc, 0)):
                    for slot, value in ((1, -8), (3, -8), (5, 7), (6, 7)):
                        sc.values[i][sc.width*a+slot] = value
                b = Bundle(1, pc, 300, fe.slots(pc), start, entered=300)
                b.lookup = fe.direction_lookup(b, 0)
                fe.finalize(b, 302)
                self.assertEqual(b.slots[b.exit].pc, START+4*(jump or 5))
                self.assertEqual(b.next_pc, START+64)
                self.assertFalse(any(k < pc for k in b.lookup))
                if start == 0:
                    self.assertTrue(b.lookup[START+4][1]["tage"]["prediction"])
                    self.assertFalse(b.lookup[START+4][0])
                if jump is None:
                    self.assertTrue(b.lookup[START+20][0] and b.lookup[START+24][0])
                else:
                    self.assertFalse(any("sc_vote" in info["tage"] for k, (_, info) in b.lookup.items() if k>START+16))

    def test_raw_cutoff_and_suppression(self):
        fe = fixture("dual_tail__gehl")
        t, stats = fe.predictors.tage, Counter()
        put(t, 5, 1, 1, 2)
        for i, a in enumerate(t.sc.addresses(START, 0)):
            t.sc.values[i][8*a+1] = -8
            t.sc.values[i][8*a+3] = 7
        b = deliver(fe, START)
        self.assertEqual(b.exit, 3)
        m = b.lookup[START+12][1]["tage"]
        self.assertEqual((m["winner"], m["sc_exit"]), (1, 3))
        t.sc.record(m, 3, True, stats)
        self.assertEqual(stats["sc_prefix_rescue"], 1)
        self.assertEqual(t._exit_correction(m, True), 0)
        # If the raw claim ended later the observed false T3 says nothing about it.
        m = dict(m, sc_raw_exit=5, winner=5)
        self.assertIsNone(t._exit_correction(m, False))
        t.sc.record(m, 3, False, stats)
        self.assertEqual(stats["sc_inconclusive"], 1)
        self.assertEqual(stats["sc_exit_damage"], 0)

    def test_disabled_controls_and_layout(self):
        for p, bits, total in (("full", 118784, 157954), ("dual", 21504, 61794), ("dual_tail", 26112, 66518)):
            s = design(p)[1]
            self.assertEqual((s["bits"], s["total"]), (bits, total))
            fe = fixture(p)
            self.assertIsNone(fe.predictors.tage.sc)
            self.assertEqual(deliver(fe, START).exit, 1)
            m = design(p+"__bimword")[1]
            self.assertEqual(m["bits"] - bits, 4096)
            self.assertEqual(m["layout"]["memories"]["bim"]["word_bits"], 32)
            self.assertNotIn("sc0_weights", m["layout"]["memories"])
            plain = design(p+"__bimword__standalone")[1]
            self.assertEqual(plain["total"], m["total"])
            self.assertIn("sc0_weights", plain["layout"]["memories"])

    def test_bad_configuration(self):
        with self.assertRaises(ValueError):
            design("dual__appeal__upolicy")
        f = design("dual__gehl")[1]["config"]["frontend"]
        for malformed in (dict(history=[65]), dict(bits=1), dict(max_conf=0), dict(rows=31),
                          dict(rows=[8]), dict(integrate="bim"), dict(scope="false"), dict(unknown=True)):
            with self.assertRaises(ValueError):
                validate(dict(f, tage=dict(f["tage"], corrector=dict(f["tage"]["corrector"], **malformed))))



class IntegrationCost(TestCase):
    def test_native_sizing_and_comparable_control(self):
        from system_level.sc_report import ledger, without_sc
        cost = ledger(design("dual__ways24")[1])
        self.assertEqual(cost["tagged_bits"],2*128*32 + 2*256*34 + 2*128*72)
        self.assertEqual(cost["direction_bits"],48128)
        self.assertEqual(cost["direction_word_bits"],2*(32+34+72)+16)
        self.assertEqual(cost["snapshot"],56)
        self.assertEqual(cost["btq_slot"],139)
        self.assertEqual(cost["integrated_bits"],88760)
        self.assertEqual(cost["implementation_bits"],88760+4*3+2*4)
        for name in ("dual_tail__skewwide","dual_two__trim","dual__ways23__trimtail"):
            self.assertEqual(design(name)[1]["bits"],50688)
        for parent,trial in (("full","full__skewwide__upolicy"),("dual","dual__skewwide__sparealways"),
                             ("dual_tail__uexact","dual_tail__skewwide__upolicy")):
            self.assertEqual(without_sc(design(parent)[1]),without_sc(design(trial)[1]))
        self.assertNotEqual(without_sc(design("dual_tail__skewwide__ubounds")[1]),
                            without_sc(design("dual_tail")[1]))

    def test_payload_only_limit_is_not_a_complete_fit(self):
        from system_level.sc_report import ledger
        for name,payload in (("raw4",3968), ("m4__micro6__ring",3936)):
            cost = ledger(design("small_long__"+name)[1])
            self.assertEqual(cost["direction_bits"],payload)
            self.assertGreater(cost["direction_and_history_bits"],4000)
        for name,cap in (("m3",3000),("balanced4",4000),("m3sc__tinypair__ring",3000)):
            cost = ledger(design("small_long__"+name)[1])
            self.assertLessEqual(cost["implementation_direction_history"],cap)
            self.assertGreater(cost["implementation_bits"],cap)

    def test_disputed_slot_shared_row_and_deferral(self):
        from dataclasses import replace
        fe = fixture("dual__duel__ring")
        t, c = fe.predictors.tage, Counter()
        put(t, 3, 6, 0)
        put(t, 2, 3, 1)
        for bank, weights in enumerate(t.sc.values):
            row, _ = t.location(bank, START, 0)
            weights[row] = 2
        b = deliver(fe, START)
        self.assertEqual(b.exit, 3)
        a, pivot, later = [b.lookup[START+4*s][1]["tage"]["sc_vote"] for s in (1, 3, 6)]
        self.assertTrue(pivot.accepted)
        self.assertFalse(a.addresses or later.addresses)
        t.sc.train(a, False, c, 300, tage=t)
        self.assertFalse(c["sc_updates"])
        # Poison the saved address. Only the start, history and weights are needed.
        recovered = t.sc.recover(replace(pivot, addresses=(123,)*6), t, START, 0, 3)
        self.assertEqual(pivot, recovered)
        from system_level.predictors import TaggedWrite
        t._tagged_write(TaggedWrite(3, pivot.addresses[3], 0, useful_mask=1), c)
        t.sc.train(pivot, False, c, 300, tage=t)
        self.assertEqual(c["sc_mask_joins"], 1)
        self.assertEqual(t.busy, set(range(6)))
        t.next_age[3] = 300
        t.age(300, c)
        self.assertEqual(t.next_age[3], 300)
        t.age(301, c)
        self.assertGreater(t.next_age[3], 301)

    def test_two_wrong_candidates_and_no_contest(self):
        for force in (False, True):
            fe = fixture("dual__duel")
            t = fe.predictors.tage
            if force:
                put(t, 3, 6, 0)
                put(t, 2, 5, 1)
            b = deliver(fe, START)
            # Actual T1 ends the request before either candidate. No disagreement in the other case.
            v = b.lookup[START+4][1]["tage"]["sc_vote"]
            c = Counter()
            t.sc.train(v, True, c, 301, tage=t)
            self.assertFalse(c["sc_writes"])

    def test_budget_includes_q_folds_and_history(self):
        for budget, profile in ((3000,"m3"), (3000,"m3sc__nano"), (3000,"m3sc__tinypair"),
                                (4000,"m4"), (4000,"m4sc__nano"), (4000,"m4sc__tinyfour")):
            for suffix in ("", "__strict"):
                if suffix and "tiny" in profile:
                    suffix += "__standalone"
                if suffix and "__" in profile:
                    suffix += "__rf"
                s = design("small_long__"+profile+suffix)[1]
                total = sum(sum(s["layout"]["groups"][g].values()) for g in ("direction","history"))
                self.assertLessEqual(total, budget, profile+suffix)
        for parent in ("full", "dual","dual_tail"):
            for variant, cap in (("cap3",3000), ("cap4",4000)):
                total = design(parent+"__"+variant+"__ring")[1]["total"]
                self.assertLessEqual(total - design(parent)[1]["total"], cap)

    def test_tag_specific_hash_and_native_assertion(self):
        t = fixture("dual__hindependent").predictors.tage
        original = fixture("dual").predictors.tage
        seen = set()
        for history in range(65536):
            loc = t.location(3, START, history)
            self.assertEqual(loc[0], original.location(3, START, history)[0])
            seen.add(loc)
        self.assertEqual(len(seen), 65536)
        with self.assertRaises(AssertionError):
            design("dual__m3")



class Calibration(TestCase):
    def test_low_cost_filter_and_training_qualification(self):
        c = Counter()
        sc = Corrector(dict(mode="alternate", gate=0, trust=3))
        for i in range(35):
            v = sc.evaluate((), 3, True, 1, True, False, provider=3)
            if i<10:
                self.assertEqual(v.accepted, i>=3)
            sc.train(v, i>=10, c, i)
            self.assertEqual(sc.trust[v.credit], min(i+1,7) if i<10 else max(-8,16-i))
        self.assertEqual(c["sc_trust_events"], 35)
        self.assertEqual(sum(x!=0 for x in sc.trust), 1)
        self.assertEqual(c["sc_updates"], 0)
        sc = Corrector(dict(rows=4, history=[3], bits=3, learn="eligible", scope="tag"))
        sc.train(sc.evaluate((0,), 1, True, 1, False, False), False, c, 37)
        self.assertEqual((c["sc_filtered"], c["sc_writes"]), (1, 0))

    def test_local_service_is_ordered_and_pre_read_is_retained(self):
        sc = Corrector(dict(rows=8, history=[0,3], bits=3, local=dict(rows=8,tables=[1])))
        counts = Counter()
        old = sc.local_read(START)
        for taken in (True,False,True,True):
            sc.local_update(START+4, taken, counts)
        self.assertEqual(sc.local_read(START), 3)
        self.assertEqual(sc.local_read(START+32), 0)
        a = sc.addresses(START, 0, local=old)
        b = sc.addresses(START, 0, local=sc.local_read(START))
        self.assertEqual((a[0]^b[0], a[1]^b[1]), (0,3))
        self.assertEqual(counts["sc_local_writes"], 4)

    def test_unchanged_history_service_and_latency(self):
        from system_level.training_study import replay
        for p in ("full","dual","dual_tail"):
            a,b = fixture(p+"__ref"),fixture(p+"__ref__late")
            self.assertEqual((a.predictors.direction_latency,b.predictors.direction_latency),(1,2))
            self.assertEqual(deliver(a, START).exit,deliver(b, START).exit)
            # Zero-weight initial sum cannot change the first legal successor.
            self.assertEqual(deliver(fixture(p),START).exit,1)
            for suffix in ("__ref","__local","__duel","__duelalt__trust3"):
                cfg=design(p+suffix)[1]["config"]
                c=replay(cfg,"J",4)
                self.assertEqual(c["sc_reached"], c["seen"])
                self.assertEqual(c["sc_final_errors"], c["miss"])


class ServiceTests(TestCase):
    def test_scheduled_reread_returns_fresh_operand(self):
        from types import SimpleNamespace
        from system_level.btq import TrainingEntry
        for model in ("full", "dual", "dual_tail"):
            fe = fixture(model + "__safe__readwait")
            tage = fe.predictors.tage
            m = deliver(fe, START).lookup[START+4][1]["tage"]
            vote = m["sc_vote"]
            address = vote.addresses[0]
            tage.sc.values[0][address] = 5
            f = SimpleNamespace(meta={"tage": m}, mispredict=True)
            head = TrainingEntry(0, 0, 0, f, 305, 307, True, (False, None))
            # Sustained prediction demand can delay service by at most two cycles.
            for cycle in range(310, 313):
                self.assertTrue(tage.ports.read(cycle))
                self.assertEqual(fe.reread_head(tage, head, cycle), cycle < 312)
            self.assertEqual(fe.stats.counts["sc_reread_waits"], 2)
            self.assertEqual(m["sc_vote"], vote)
            self.assertTrue(fe.reread_head(tage, head, 313))
            self.assertFalse(tage.ports.read(313))
            self.assertFalse(fe.reread_head(tage, head, 314))
            self.assertTrue(tage.ports.read(314))
            self.assertEqual(m["sc_vote"].weights[0], 5)
            self.assertEqual(m["sc_vote"].proposed, vote.proposed)
            self.assertEqual(fe.stats.counts["sc_reread_hold"], 1)

    def test_qualification_does_not_use_score_or_suffix(self):
        fe = fixture("dual__hit__qualified")
        t = fe.predictors.tage
        put(t, 4, 1, 3)
        put(t, 3, 5, 0)
        b = deliver(fe, START)
        # There is an eligible weak claim hidden behind an ineligible strong T1.
        self.assertTrue(b.lookup[START+20][1]["tage"]["sc_vote"].eligible)
        self.assertFalse(t.sc.wait_for_correction(b.lookup))
        fe = fixture("dual__hit__qualified")
        t = fe.predictors.tage
        put(t, 4, 1, 0)
        for value in (-8, 7):
            for i, a in enumerate(t.sc.addresses(START, 0)):
                t.sc.values[i][8*a+1] = value
            b = deliver(fe, START)
            self.assertEqual(b.lookup[START+4][0], value > 0)
            self.assertTrue(t.sc.wait_for_correction(b.lookup))

    def test_pressure_cannot_steal_a_write(self):
        t = fixture("dual__pressure").predictors.tage
        stats = Counter()
        t.pressure[4] = 15
        t.next_age[4] = 0
        t.busy.add(4)
        t.age(320, stats)
        self.assertEqual(t.pressure[4],15)
        t.age(321, stats)
        self.assertEqual(t.pressure[4],0)
        self.assertEqual(stats["tage_training_aging_writes"],1)
        self.assertEqual(stats["tage_age_deferred"],1)


class SharedLaneTests(TestCase):
    def test_wiring_factorization_and_hardware_charge(self):
        for p in ("full", "dual", "dual_tail"):
            parent = design(p)[1]
            for name, limit in (("stripe3", 3000), ("stripe4", 4000)):
                profile = design(p+"__"+name+"__ring")[1]
                self.assertLessEqual(profile["total"]-parent["total"], limit)
                self.assertEqual(profile["bits"]-parent["bits"], 1536 if limit==3000 else 2304)
                sc = Corrector(profile["config"]["frontend"]["tage"]["corrector"])
                rows = sc.addresses(START, 23987495)
                keys = set()
                for slot in range(8):
                    for direction in (False, True):
                        cells = sc.keys(rows, slot, direction)
                        self.assertEqual(tuple(c//sc.width for c in cells), rows)
                        self.assertEqual([c%sc.width for c in cells],
                                         [2*direction + ((slot>>(i%3))&1) for i in range(len(rows))])
                        keys.add(cells)
                self.assertEqual(len(keys), 16)

    def test_repeated_row_recovers_original_slot(self):
        for model in ("dual__stripetag", "full__stripetag", "full__stripe8"):
            fe = fixture(model+"__ring")
            t = fe.predictors.tage
            b = deliver(fe, START)
            for pc, (_, info) in b.lookup.items():
                original = info["tage"]["sc_vote"]
                self.assertEqual(original, t.sc.recover(original,t,START,0,(pc>>2)&7))
        with self.assertRaises(ValueError):
            design("dual__duel__halfwidth")


class FoldAndReplacement(TestCase):
    def test_bank_rotation_splits_pc_alias_without_changing_tage(self):
        a, b = (design("dual_tail__skewwide__ring"+suffix)[1] for suffix in ("","__scatter"))
        self.assertEqual((a["geometry"],a["total"]),(b["geometry"],b["total"]))
        common, rotated = (Corrector(p["config"]["frontend"]["tage"]["corrector"]) for p in (a,b))
        # In the unrotated 7-bit PC fold, toggling bits 0 and 7 cancels.
        for h in (0, 123456, (1<<64)-1):
            same, other = START, START^(129<<5)
            x,y = common.addresses(same,h), common.addresses(other,h)
            r,t = rotated.addresses(same,h), rotated.addresses(other,h)
            self.assertEqual(x[:2],y[:2])
            self.assertEqual(x[0],r[0])
            self.assertNotEqual(r[1],t[1])
            self.assertEqual(r,rotated.addresses(same+4,h))
            self.assertTrue(all(0<=addr<n for addr,n in zip(r,rotated.rows)))

    def test_service_fold_shares_nt_suffix(self):
        from random import Random
        rng = Random(521)
        sc = Corrector(dict(history=[5,10,12,12], offsets=[0,2,9,20], rows=64, normalize=7))
        for _ in range(100):
            h = rng.getrandbits(64) | 1
            reference = sc.addresses(START, h)
            for shift in range(8):
                self.assertEqual(sc.addresses(START+4*shift, (h<<shift)&((1<<64)-1)), reference)
        for malformed in ("dual__ref__pure","dual__duel__align","dual__local__align","dual__safe__rf__pure",
                          "dual__strict__safe__rf__forkrescue"):
            with self.assertRaises(ValueError):
                design(malformed)

    def test_independent_direction_training(self):
        sc = Corrector(dict(history=[8,16], rows=4, train=3, prior=7, residual_free=True))
        v = sc.evaluate((0,0), 3, True, 4, True, False)
        self.assertFalse(v.weak)
        stats = Counter()
        sc.train(v,True,stats)
        self.assertEqual(stats["sc_writes"],2)
        self.assertEqual([a[3] for a in sc.values],[1,0])

    def test_rotating_equal_u_only(self):
        from system_level.sc_report import ledger
        from system_level.predictors import TaggedWrite, SlotTag
        for policy in ("pointer","rank","tag","lfsr","slot","pc"):
            name = "dual_tail__evict"+policy
            t = fixture(name).predictors.tage
            self.assertEqual(ledger(design(name)[1])["replacement_bits"],256 if policy=="pointer" else 0)
            row, tag = t.location(5,START,0)
            for k in range(4):
                way = t.read_rows(START,0,None).ways[5]
                if policy=="pointer" or k<2:
                    self.assertEqual(way, k%2)
                t._tagged_write(TaggedWrite(5,row,way,SlotTag(tag^1<<k,3),0,int(k==3),3),
                                Counter(),install=True)
                t.age(k+1,Counter())
            self.assertEqual(t.read_rows(START,0,None).ways[5],1-way)


class PipelineTests(TestCase):
    def test_replayed_read_uses_current_scrub_validity(self):
        from system_level.frontend import Bundle
        for name in ("full__safe__trust0__ring__pipe","dual_tail__taglane__ring__piped"):
            fe = fixture(name)
            last = fe.predictors.scrub_rows
            b = Bundle(1, START, last, fe.slots(START), 0, entered=last)
            self.assertEqual(fe.direction_lookup(b, 0), {})
            fe.start_lookup(b, last+1)
            self.assertIn(START+4, b.lookup)

    def test_provisional_history_ignores_later_score(self):
        for name in ("dual__gehl__pipe", "full__gehl__pipe"):
            fe = fixture(name)
            sc = fe.predictors.tage.sc
            for i,a in enumerate(sc.addresses(START, 0)):
                sc.values[i][8*a+1] = -8
                sc.values[i][8*a+5] = 7
            b = deliver(fe, START)
            self.assertEqual((b.exit, b.bits), (5, (3,1)))
            self.assertEqual(fe.provisional_bits(b, "raw"), (1,1))
            self.assertEqual(fe.provisional_bits(b, "stale"), (0,0))

    def test_overlap_redirects_redo_and_ring(self):
        rng = Random(581)
        program = []
        for iteration in range(84):
            skip = False
            for slot in range(32):
                if skip:
                    skip = False
                    continue
                pc = START+slot*4
                if slot==31:
                    program.append(I("jump",pc=pc,static_target=START,next_pc=START,taken=True))
                elif slot in (1,4,6,12,14,19,20,29):
                    skip = rng.randrange(8)==0
                    program.append(I("branch",pc=pc,static_target=pc+8,next_pc=pc+(8 if skip else 4),taken=skip))
                else:
                    program.append(I("alu",pc=pc,next_pc=pc+4))
        for name in ("full__taglane__ring__pipe","dual__safe__ring__stale","dual_tail__safe__ring__piped"):
            cfg, spec = design(name)
            sim = machine(program, spec["arch"],config=cfg)
            result = sim.run()
            c = sim.frontend.stats.counts
            self.assertGreater(c["sc_overlap_reads"],0)
            self.assertGreater(c["sc_reindexed"],0)
            self.assertGreaterEqual(c["sc_overlap_reads"],c["sc_overlap_replays"]+c["sc_overlap_kept"])
            if "stale" in name:
                self.assertGreater(c["sc_overlap_replays"],0)
            self.assertFalse(c["bp_ring_mismatch"])
            self.assertEqual(result["committed"],len(program))


class ProjectionTests(TestCase):
    def test_misses_supply_zero_storage_projection_only(self):
        from system_level.predictors import TaggedWrite, SlotTag
        for p in ("full","dual","dual_tail"):
            baseline = design(p)[1]
            for variant, bit, result in (("project",1,False), ("partial",1,True), ("partial",4,False)):
                fe = fixture(p+"__"+variant)
                t = fe.predictors.tage
                for bank in range(6):
                    row, tag = t.location(bank,START,0)
                    if t.exit:
                        write = TaggedWrite(bank,row,0,SlotTag(tag^bit,5),-3,0,3)
                    else:
                        write = TaggedWrite(bank,row,1,tag^bit,1,0,3)
                    t._tagged_write(write,Counter(),install=True)
                t.age(301,Counter())
                decision, info = deliver(fe,START).lookup[START+4]
                self.assertEqual(decision,result)
                self.assertIsNone(info["tage"]["provider"])
                self.assertNotIn("sc_project",info["tage"])
                self.assertEqual(design(p+"__"+variant)[1]["bits"],baseline["bits"])


class AdmissionTests(TestCase):
    def test_do_not_pay_twice_for_a_rescue(self):
        from system_level.training_study import replay
        for parent in ("full","dual"):
            regular = design(parent+"__gehl")[1]
            trial = design(parent+"__gehl__sparealways")[1]
            bits = lambda s: s["btq"]["sc_training_bits"]
            self.assertEqual(bits(trial)-bits(regular), int(parent=="full"))
            c = replay(trial["config"],"G",0)
            self.assertGreater(c["sc_saved_install"],0)
            self.assertLessEqual(c["sc_saved_install"],c["sc_fixed"])
        with self.assertRaises(ValueError):
            design("dual__strict__safe__rf__sparealways")
        with self.assertRaises(ValueError):
            design("dual__sparealways")

    def test_dont_invent_an_early_exit_in_front_of_a_later_lane(self):
        for parent in ("full","dual"):
            fe = fixture(parent+"__gehl__ntguard")
            sc = fe.predictors.tage.sc
            for i,a in enumerate(sc.addresses(START, 0)):
                sc.values[i][8*a+1] = -8
                sc.values[i][8*a+3] = 7
                sc.values[i][8*a+6] = 7
            b = deliver(fe, START)
            self.assertFalse(b.lookup[START+12][1]["tage"]["sc_vote"].eligible)
            self.assertEqual(b.exit,6)


class SupervisorTests(TestCase):
    def test_deep_support_rechecks_shorter_provider_at_its_own_depth(self):
        from system_level.predictors import TaggedWrite
        for alt in (3,4):
            fe = fixture("full__skewwide__backdeep__upolicy")
            t = fe.predictors.tage
            for bank,c in ((alt,2),(5,6)):
                row,tag = t.location(bank,START,0)
                t._tagged_write(TaggedWrite(bank,row,1,tag,c,1,3),Counter(),install=True)
            t.age(1,Counter())
            for i,k in enumerate(t.sc.addresses(START,0)):
                t.sc.values[i][8*k+1] = 3 if i<4 else -1
            m = deliver(fe,START).lookup[START+4][1]["tage"]
            self.assertEqual((m["provider"],m["alt"],m["alt_taken"]),(5,alt,False))
            # Four supporting signs can overturn H16, but cannot overturn H32.
            self.assertEqual(m["sc_pivot"],alt==4)

    def test_dissent_over_one_negative_bound(self):
        # Replay the H8 NT3 -2/1 over T3 counterexample with sum = 10.
        for mode,end,u,expected in (("",3,1,1),("__cutbound",3,1,7),("__cutbound",5,1,7),
                                    ("__cutterminal",5,1,1),("__cutloose",3,0,10),("__cutbound",3,2,1)):
            fe = fixture("dual_tail__skewwide"+mode)
            t = fe.predictors.tage
            put(t,1,3)
            put(t,2,end,-2,u)
            for i,k in enumerate(t.sc.addresses(START,0)):
                t.sc.values[i][8*k+3] = int(i<2)
            b = deliver(fe,START)
            m = b.lookup[START+12][1]["tage"]
            v = m["sc_vote"]
            self.assertEqual((v.raw,m["alternate_exit"],v.confidence,v.score),(False,3,2,expected))
            self.assertEqual(v.accepted,expected>4)
        for name in ("full__skewwide__cutterminal","dual__strict__skewwide__cutlowu__rf"):
            with self.assertRaises(ValueError):
                design(name)

    def test_corroboration_preserves_early_eligibility_and_gradient(self):
        rng = Random(3851)
        for gate in ("quorum","tail","consensus","deep"):
            params = dict(history=[2,4,8,16,32,64],rows=16,bits=3,prior=2,gate=3)
            plain, sc = Corrector(params), Corrector(dict(params,support=gate))
            for _ in range(500):
                bank = rng.randrange(6)
                raw, alt = rng.choices([True,False],k=2)
                weights = rng.choices(range(-4,4),k=6)
                for i,w in enumerate(weights):
                    sc.values[i][0] = plain.values[i][0] = w
                args = ((0,)*6,0,raw,1,True,alt)
                v = sc.evaluate(*args,provider=bank)
                p = plain.evaluate(*args,provider=bank)
                extra = sum(w>=0 for w in weights)
                supported = extra>=5 if p.proposed else extra<=1
                if gate=="tail":
                    supported = max(weights[4:])>=1 if p.proposed else min(weights[4:])<=-2
                if (gate=="deep" and bank<4) or (gate=="consensus" and raw!=alt):
                    supported = True
                self.assertEqual(v.accepted,p.accepted and supported)
                self.assertEqual((v.eligible,v.proposed,v.weak),(p.eligible,p.proposed,p.weak))
        for name in ("dual__duel__backtail","full__votes__backdeep","full__error__backconsensus"):
            with self.assertRaises(ValueError):
                design(name)

    def test_weak_only_hardwired_confidence_does_not_need_a_key_bit(self):
        wide = Corrector(dict(trust=0,max_conf=1,gate=1,history=[0,8],rows=16))
        narrow = Corrector(dict(trust=0,max_conf=1,gate=1,history=[0,8],rows=16,calibration="choice"))
        stats = Counter()
        rng = Random(612)
        for _ in range(2000):
            bank = rng.randrange(7)
            args = ((rng.randrange(16),rng.randrange(16)), rng.randrange(8), rng.randrange(2)==1,
                    rng.randint(1,2), bank!=6, rng.randrange(2)==1)
            truth = rng.randrange(2)==1
            votes = []
            for sc in (wide,narrow):
                v = sc.evaluate(*args,provider=bank if bank<6 else None)
                votes.append(v)
                sc.train(v,truth,stats)
            self.assertEqual(votes[0].accepted,votes[1].accepted)
            self.assertEqual(wide.trust[1::2],narrow.trust)
        self.assertGreater(stats["sc_trust_events"],0)
        self.assertEqual(wide.values,narrow.values)
        a = design("full__safe__trust0__ring")[1]
        b = design("full__safe__choice__ring")[1]
        self.assertEqual(a["bits"]-b["bits"],64)
        self.assertEqual(a["btq"]["sc_training_bits"]-b["btq"]["sc_training_bits"],1)

    def test_preserve_useful_claim(self):
        fe = fixture("dual__gehl__u2")
        t = fe.predictors.tage
        put(t,3,5,0,2)
        for i,a in enumerate(t.sc.addresses(START,0)):
            t.sc.values[i][8*a+1] = 7
        b = deliver(fe,START)
        v = b.lookup[START+4][1]["tage"]["sc_vote"]
        self.assertTrue(v.proposed)
        self.assertFalse(v.eligible)
        self.assertEqual(b.exit,5)

