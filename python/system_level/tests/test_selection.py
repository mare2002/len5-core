"""Production lookup, single decision credit, transport and safe-service checks."""
from collections import Counter
from random import Random
from types import SimpleNamespace
from unittest import TestCase

from system_level import selection_profiles  # register study profiles
from system_level.selection import ExitSelector
from system_level.selection_rules import Context, strength, labels
from system_level.sc_profiles import design
from system_level.tests.test_statistical import fixture, deliver, put, START
from system_level.tests.test_version_b import train
from system_level.tests.test_frontend import bne, execute, jal
from system_level.simulator import Simulator
from system_level.frontend import Bundle
from system_level.workload import sample_timing
from system_level.native_study import replay


def lookup(fe, seq=1):
    bundle = deliver(fe, START, seq)
    return {pc>>2 & 7:m["tage"] for pc,(_,m) in bundle.lookup.items()}


class Selection(TestCase):
    def test_packed_score_stage(self):
        profile="dual_tail__pick__onweak__min4__ring__piped__quickhigh"
        a,b=[fixture(name).predictors.tage.sc for name in (profile,profile+"__pack40")]
        self.assertEqual(design(profile)[1]["total"]-design(profile+"__pack40")[1]["total"],18)
        with self.assertRaises(ValueError):
            design(profile.replace("dual_tail","full")+"__pack40")
        rng=Random(375)
        for _ in range(2000):
            p,alt,base=[rng.choice((1,3,5,6,8)) for _ in range(3)]
            c=rng.choice([None,*range(-4,4)])
            ctx=Context((p,alt if c is not None else None,base,8),(c,None),(0,0),(0,None),1,106)
            m=dict(winner=p if p<8 else None,alternate_exit=alt if alt<8 else None)
            for u,v in zip(a.values,b.values):
                u[0]=v[0]=tuple(rng.randrange(-4,4) for i in range(4))
            x,y=[sc.evaluate_request(0,0,ctx,m,Counter()) for sc in (a,b)]
            self.assertEqual((x.decision,x.trusted),(y.decision,y.trusted))
        lookup(fixture(profile+"__pack40"))

    def test_context_pivot_censors_later_service(self):
        base="dual_tail__context__gaps__liveends__pick__selrelative__branch"
        sc=fixture(base+"__pivotnt").predictors.tage.sc
        first={3:(True,(1,3))}
        m=dict(last_slot=-1,selection_hits=((4,3,-4,3),))
        stats=Counter()
        # P continues. Both A and B take 3. F also continues.
        sc.live_request(0,0,3,False,m,stats,first)
        self.assertEqual(sc.values[0][0],(-1,-1,0))
        sc.live_request(0,0,7,True,dict(m,last_slot=7),stats,{**first,7:(True,(2,3))})
        self.assertEqual(sc.values[0][0],(-1,-1,0))
        self.assertEqual((stats["rf_pivot_nt"],stats["rf_pivot_skip"],stats["sc_updates"]),(1,1,1))
        sc.live_request(0,0,3,True,m,stats,first)
        self.assertEqual(sc.values[0][0],(0,0,0))
        self.assertEqual(design(base+"__pivotnt")[1]["total"],design(base)[1]["total"]+1)
        with self.assertRaises(ValueError):
            design("dual_tail__strict__pick__selrelative__branch__pivotnt")

    def test_live_cut_selection(self):
        base="dual_tail__context__gaps__pick__selrelative__branch__pivot"
        m=dict(last_slot=-1,selection_hits=((4,3,-1,0),))
        for mode in ("prefix","chosen"):
            sc=fixture(base+mode).predictors.tage.sc
            stats=Counter()
            sc.live_request(0,0,3,False,m,stats,{3:(True,(1,3))})
            self.assertEqual(stats["rf_pivot_nt"],int(mode=="prefix"))
            sc.live_request(0,0,3,False,dict(m,selection_hits=()),stats,{3:(True,(1,3))})
            self.assertEqual(stats["rf_pivot_nt"],1)

    def test_deep_quorum_bypass_preserves_vote(self):
        a,b=(fixture("dual_tail__dense__snoop__piped__"+mode).predictors.tage.sc
             for mode in ("prebound__backdeep","predeep"))
        rng=Random(5311)
        bypassed=0
        for _ in range(4000):
            bank=rng.choice([None,1,3,4,5])
            conf=rng.randint(1,4)
            raw=rng.choice([True,False])
            for i,j in zip(a.values,b.values):
                i[0]=j[0]=rng.randrange(-4,4)
            x,y=(sc.evaluate((0,)*6,0,raw,conf,bank is not None,not raw,provider=bank) for sc in (a,b))
            self.assertEqual((x.accepted,x.score),(y.accepted,y.score))
            if x.eligible!=y.eligible:
                self.assertIn(bank,(4,5))
                self.assertFalse(y.eligible or y.accepted)
                bypassed+=1
        self.assertGreater(bypassed,0)

    def test_parallel_lead_is_conservative(self):
        rng=Random(6082)
        for mode in ("high","full"):
            sc=fixture("dual_tail__pick__ring__onweak__min4__piped__quick"+mode).predictors.tage.sc
            for _ in range(4000):
                exits=(rng.choice([1,3,6,8]),rng.choice([None,1,3,5,8]),rng.choice([1,5,8]),8)
                ctx=Context(exits,(0,1),(0,1),(4,1),0,0x6a)
                for t in sc.values:
                    t[0]=tuple(rng.randrange(-4,4) for _ in range(4))
                b=sc.evaluate_request(0,0,ctx,{},Counter())
                if not sc.possible_lead(b.words):
                    self.assertTrue(not b.trusted or not b.decision.choice)
            self.assertTrue(sc.possible_lead([(0,2,0,0),(0,1,0,0),(0,1,0,0)]))
            self.assertFalse(sc.possible_lead([(0,0,0,0)]*3))
        with self.assertRaises(ValueError):
            design("dual_tail__pick__min4__piped__quickhigh__onweak__priorsymmetric")

    def test_false_exit_release_is_bounded(self):
        for bank,owner_u,slot,expected in ((5,0,1,1),(4,0,1,0),(5,1,1,0),(5,0,3,0)):
            fe=fixture("dual_tail__crelease")
            t=fe.predictors.tage
            put(t,bank,slot,3,owner_u)
            put(t,bank-1,5,-4,3)
            m=lookup(fe)[1]
            stats=Counter()
            train(t,m,False,stats)
            self.assertEqual(stats["exit_released"],expected)
            self.assertEqual(t._resident((bank,*m["locations"][bank][0])) is None,bool(expected))
            self.assertEqual(stats["exit_retargets"],0)

    def test_trusted_prefix_requires_coverage(self):
        for slot,bound,first,owner_u,alt_u,expected in (
                (1,3,4,0,2,8),(1,3,3,0,2,1),(1,3,4,1,2,1),(1,3,4,0,1,1),
                (3,1,4,0,3,3),(3,3,4,0,3,8)):
            fe=fixture("dual_tail__pick__selfixed__priordefer__oncover")
            t=fe.predictors.tage
            base=fe.predictors.tage_base
            for s in (1,3):
                base.table.set(base.index(START+s*4),2 if s==slot else 0)
            put(t,5,slot,3,owner_u)
            put(t,first,bound,-4,alt_u)
            m=lookup(fe)[1]
            self.assertEqual(m["winner"],slot)
            self.assertEqual(8 if m["sc_exit"] is None else m["sc_exit"],expected)
        with self.assertRaises(ValueError):
            design("full__pick__oncover")

    def test_alternate_requires_own_strength(self):
        for mode in ("reserve","endorsed","either"):
            sc=fixture("dual__pick__selfixed__priordefer__on"+mode).predictors.tage.sc
            for c,u,a,v in ((-1,0,-3,0),(0,0,2,1),(0,0,1,3),(-1,1,3,3),(-1,0,None,None)):
                ctx=Context((6,3,1,8),(c,a),(u,v),(5,2),0,0x6a)
                b=sc.evaluate_request(0,0,ctx,{},Counter())
                self.assertEqual(b.decision.choice,1)
                expected=a in (-3,2) and (mode!="endorsed" or v>0) or (mode=="either" and a is None)
                self.assertEqual(b.trusted,expected)

    def test_projected_quorum(self):
        sc=fixture("full__mix2__walsh__n64__rf__ring__backdeep").predictors.tage.sc
        for t,w in zip(sc.values,(3,-4,3,-4)):
            t[0]=w
        v=sc.evaluate((0,)*4,2,False,1,True,False,provider=5)
        self.assertTrue(v.accepted)
        self.assertEqual(v.weights,(3,-4,3,-4))
        self.assertFalse(sc.evaluate((0,)*4,0,False,1,True,False,provider=5).accepted)

    def test_relative_winner_negative_and_common_loss(self):
        from system_level.selection import packet,unpack
        from system_level.selection_rules import delta
        # Keep an H32 owner when even the strongest challenger has
        # negative support. Equality at zero must still let it win.
        sc=fixture("dual_tail__pick__onweak__min3__ring__nonnegdeep__nolosers").predictors.tage.sc
        for bank in (3,4,5):
            for leading in (-1,0):
                ctx=Context((6,3,1,8),(0,1),(0,1),(bank,2),0,0x6a)
                for i,t in enumerate(sc.values):
                    t[0]=(-2,leading if not i else 0,-2,-2)
                b=sc.evaluate_request(0,0,ctx,{},Counter())
                self.assertEqual(b.decision.choice,1)
                self.assertEqual(b.trusted,bank<4 or leading==0)
                last=6
                for slot,taken in ((5,True),(3,True),(3,False),(6,False)):
                    y=labels(ctx.exits,slot,taken,last)
                    inc=delta(ctx,b.decision,y,sc.rule)
                    self.assertEqual(unpack(packet(b,slot,last,slot),taken),inc)
                    if slot==5:
                        self.assertEqual(inc,(0,0,0,0))
                    if slot==3 and not taken:
                        self.assertEqual(inc,(0,-1,-1,0))

    def test_sign_majority_and_hysteresis(self):
        from itertools import product
        from system_level.statistical import Corrector
        sc=Corrector(dict(count_signs=True,history=[0,4,16,32],rows=2,bits=2,prior=1,gate=0,train=3))
        for weights in product(range(-2,2),repeat=4):
            for t,w in zip(sc.values,weights):
                t[0]=w
            for raw in (False,True):
                for c in range(1,5):
                    dissent=sum((w>=0)!=raw for w in weights)
                    v=sc.evaluate((0,)*4,0,raw,c,False,False)
                    self.assertEqual(v.accepted,dissent>=2+c)
                    self.assertEqual(v.weak,abs(4-2*dissent+2*c-1)<3)
        for t in sc.values:
            t[0]=-2
        for i in range(2):
            v=sc.evaluate((0,)*4,0,False,1,False,False)
            self.assertFalse(v.accepted)
            sc.train(v,True,Counter(),i)
        self.assertTrue(sc.evaluate((0,)*4,0,False,1,False,False).accepted)
        for bad in ("w3","walsh"):
            with self.assertRaises(ValueError):
                design("full__first2__ballot2__"+bad)

    def test_allocation_phase_recovers(self):
        for root in ("full","dual_tail"):
            for key in ("chron","phase"):
                fe=fixture(root+"__skip"+key)
                t=fe.predictors.tage
                b=Bundle(1,START,300,fe.slots(START),0,entered=300)
                fe.ring.next=253
                b.sc_ahead=(4,1)
                fe.direction_lookup(b,0)
                self.assertEqual(t.allocation_mask,33)
                b.history_ptr=253  # Replaying after the older correction.
                fe.direction_lookup(b,0)
                self.assertNotEqual(t.allocation_mask,33)
                b.sc_ahead=None
                fe.ring.next=1
                b.history_ptr=1
                fe.direction_lookup(b,0)
                self.assertEqual(t.allocation_mask,33)
                self.assertEqual(t._skip_mask(10,15,33),33 if key=="chron" else 37)
        with self.assertRaises(ValueError):
            replay(design("full__skipchron")[1]["config"],"A")

    def test_history_residues_both_directions(self):
        ctx=Context((6,3,1,8),(2,1),(1,0),(5,3),0,0x6a)
        for variant in ("field","row"):
            sc=fixture("dual_tail__pick__ring__mix"+variant).predictors.tage.sc
            history=1<<16|2<<32|3<<48
            keys=sc.addresses(0,history)
            self.assertEqual(keys,(64,128,192) if variant=="field" else (1,2,3))
            sc.train_packet(256+8+2,0,history,True,Counter(),1)
            b=sc.evaluate_request(0,history,ctx,{},Counter())
            self.assertEqual(b.decision.scores,(-3,3,-3,-3))
            for i,t in enumerate(sc.values):
                addr=0 if variant=="field" else i+1
                positive=1^(i+1) if variant=="field" else 1
                self.assertEqual(t[addr][positive],1)
                self.assertEqual(sum(v!=(0,0,0,0) for v in t),1)
            # Same-row later training must invert its own permutation.
            sc.train_packet(256+8+1,0,0,True,Counter(),2)
            after=sc.evaluate_request(0,history,ctx,{},Counter())
            self.assertEqual(after.decision.scores,(-6,2,-4,-4) if variant=="field" else b.decision.scores)
        with self.assertRaises(ValueError):
            design("dual_tail__pick__mixfield")
        sc=fixture("full__pick__ring__mixlate").predictors.tage.sc
        self.assertEqual(sc.addresses(0,1<<63),(0,0,2))

    def test_early_qualification(self):
        rng=Random(4513)
        sc=fixture("full__dense__snoop__piped__presign").predictors.tage.sc
        for _ in range(5000):
            weights=tuple(rng.randrange(-4,4) for t in sc.values)
            for raw in (False,True):
                t=sc.gate+sc.prior*(2*rng.randrange(1,5)-1)
                dissent=sum(2*w+1 for w in weights)*(-1 if raw else 1)
                for sc.qualifier in ("sign","bound"):
                    if not sc.early(weights,raw,t):
                        self.assertLessEqual(dissent,t)
        for gate in ("presign","prebound","preall","preexcept","prepair"):
            fe=fixture("full__dense__snoop__piped__"+gate)
            sc=fe.predictors.tage.sc
            for t in sc.values:
                t[:]=[3]*len(t)
            b=Bundle(1,START,300,fe.slots(START),0,entered=300)
            b.lookup=fe.direction_lookup(b,0)
            self.assertFalse(sc.wait_for_correction(b.lookup))
            for t in sc.values:
                t[:]=[-4]*len(t)
            b.lookup=fe.direction_lookup(b,0)
            self.assertTrue(sc.wait_for_correction(b.lookup))
            self.assertFalse(b.lookup[START+4][0])

    def test_w2_sign_bound(self):
        from itertools import product
        key="dual_tail__all8__n32__sum2__rf__ring__piped"
        sc=fixture(key+"__presign").predictors.tage.sc
        for words in product(range(-2,2),repeat=4):
            for raw in (False,True):
                for q in range(4):
                    limit=2+2*(2*q+1)
                    raw_sum=sum(2*w+1 for w in words)*(-1 if raw else 1)
                    if not sc.early(words,raw,limit):
                        self.assertLessEqual(raw_sum,limit)
        with self.assertRaises(ValueError):
            design(key+"__prebound")

    def test_route_and_weak_eligibility(self):
        fe=fixture("full__dense__snoop__piped__preroute")
        sc=fe.predictors.tage.sc
        b=Bundle(1,START,300,fe.slots(START),0,entered=300)
        self.assertFalse(sc.wait_for_correction(fe.direction_lookup(b,0)))
        b.exit=1
        self.assertTrue(sc.wait_for_correction(fe.direction_lookup(b,0)))
        for c,expected in ((0,True),(1,True),(2,False),(3,False)):
            fe=fixture("dual_tail__pick__onweak__min4__ring__piped__quickweak")
            put(fe.predictors.tage,5,3,c,2)
            b=Bundle(1,START,300,fe.slots(START),0,entered=300)
            self.assertEqual(fe.predictors.tage.sc.wait_for_correction(fe.direction_lookup(b,0)),expected)

    def test_dispute_packet(self):
        from system_level.selection import dispute_packet,unpack_dispute
        from system_level.selection_rules import delta
        from system_level.statistical import transport
        rng=Random(134)
        for mode,width in (("relative",3),("tournament",1)):
            spec=design("dual_tail__pick__sel"+mode+"__branch__ring")[1]["config"]["frontend"]["tage"]["corrector"]
            self.assertEqual(transport(spec,True),(3*width+1,0))
            sc=ExitSelector(spec)
            for _ in range(2000):
                slots=sorted(rng.sample(range(8),rng.randrange(1,9)))
                x=(rng.choice(slots+[8]),rng.choice(slots+[8,None]),rng.choice(slots+[8]),8)
                ctx=Context(x,(0,1),(0,2),(1,2),0,sum(1<<s for s in slots))
                b=sc.evaluate_request(0,0,ctx,{},Counter())
                final=rng.choice([s for s in x if s is not None])
                for s in slots:
                    if s>final:
                        break
                    word=dispute_packet(b,s,slots[-1],final,width)
                    self.assertIn(word,range(1<<(3*width)))
                    for taken in (False,True):
                        want=(0,)*width
                        if taken or s in (slots[-1],final):
                            want=delta(ctx,b.decision,labels(x,s,taken,slots[-1]),sc.rule,observed=(s,taken))
                        self.assertEqual(unpack_dispute(word,taken,width),want)

    def test_issued_loss_and_qualified_training(self):
        from system_level.selection import packet,unpack
        for rule in ("","__issued","__issued__keepcontest"):
            sc=fixture("dual_tail__pick__onweak__min4__ring"+rule).predictors.tage.sc
            for c in (0,2,None):
                ctx=Context((6,3,1,8),(c,2),(0,0),(5,0),1,0x6a)
                for t in sc.values:
                    t[0]=(0,1,0,0)
                b=sc.evaluate_request(0,0,ctx,{},Counter())
                self.assertEqual((b.decision.choice,b.decision.gap,b.trusted),(1,3,False))
                active=bool(rule) and ("contest" not in rule or c==0)
                want=(-1,1,-1,-1) if active else (0,0,0,0)
                self.assertEqual(unpack(packet(b,3,6,6),True),want)
                sc.apply(b,3,True,6,Counter())
                self.assertEqual(sc.values[0][0],tuple(i+j for i,j in zip((0,1,0,0),want)))

    def test_compact_t1_packet(self):
        from system_level.selection import packet,unpack
        from system_level.selection_rules import delta
        from system_level.statistical import transport
        rnd=Random(82359)
        spec=design("dual_tail__pick__onweak__min4__ring")[1]["config"]["frontend"]["tage"]["corrector"]
        self.assertEqual(transport(spec,True),(10,0))
        sc=ExitSelector(spec)
        for _ in range(3500):
            slots=sorted(rnd.sample(range(8),rnd.randrange(1,9)))
            x=(rnd.choice(slots+[8]),rnd.choice(slots+[8,None]),rnd.choice(slots+[8]),8)
            ctx=Context(x,(rnd.randrange(-4,4),1),(0,2),(2,1),1,sum(1<<s for s in slots))
            for t in sc.values:
                t[0]=tuple(rnd.randrange(-4,4) for _ in range(4))
            b=sc.evaluate_request(0,0,ctx,{},Counter())
            final=x[b.decision.choice if b.trusted else 0]
            for s in slots:
                if s>final:
                    break
                word=packet(b,s,slots[-1],final)
                self.assertIn(word,range(512))
                for taken in (False,True):
                    want=(0,0,0,0)
                    if taken or s in (slots[-1],final):
                        want=delta(ctx,b.decision,labels(x,s,taken,slots[-1]),sc.rule,b.threshold,observed=(s,taken))
                    self.assertEqual(unpack(word,taken),want)
        for bad in ("pick__sram","pick__calpattern","pick__selrelative","pick__ctxsigned"):
            with self.assertRaises(ValueError):
                design("full__"+bad+"__ring")

    def test_long_admission_and_initial_u(self):
        for first in (4,5):
            t=fixture("dual_tail__admitfrom"+str(first)).predictors.tage
            rows=t.read_rows(START,0,300)
            self.assertEqual(t._exit_bank([4,5],rows,Counter(),0),4)
            for bank in (4,5):
                rows[bank]=(0,0,object())
            self.assertEqual(t._exit_bank([4,5],rows,Counter(),0),4 if first==5 else None)
            self.assertEqual(t._exit_bank([5],rows,Counter(),128),5)
            fe=fixture("dual_tail__grantfrom"+str(first))
            t=fe.predictors.tage
            put(t,3,6,1,1)
            m=lookup(fe)[3]
            bank=m["allocation"]
            self.assertIn(bank,(4,5))
            train(t,m,True,Counter())
            self.assertEqual(t._resident((bank,*m["locations"][bank][0])).useful,int(bank>=first))

    def test_suffix_failure_cancels_pair_vote(self):
        from system_level.selection_rules import decide,delta
        x=Context((2,2,6,8),(1,1),(0,1),(2,1),1,0x44)
        for rule in ("hybrid","dispute"):
            spec=dict(mode="relative",rule=rule)
            d=decide(x,(0,1,-1),spec)
            self.assertEqual(d.choice,2)
            for end,take,expected in ((2,False,(0,1,1)),(6,False,(0,int(rule=="dispute"),1)),
                                      (2,True,(0,-1,-1))):
                self.assertEqual(delta(x,d,labels(x.exits,end,take,6),spec,observed=(end,take)),expected)

    def test_protect_weak_deep_record(self):
        for bank in (4,5):
            fe=fixture("dual_tail__pick__selfixed__priordefer__keepfrom5")
            put(fe.predictors.tage,bank,6,0,0)
            m=lookup(fe)[1]
            self.assertEqual(m["sc_raw_exit"],6)
            self.assertEqual(m["sc_exit"],6 if bank==5 else 1)

    def test_same_array_different_strength_gate(self):
        from system_level.sc_report import ledger
        for width in ("fit2","w3","fit4"):
            for gate in ("qzero","uzero","new"):
                spec=design("dual_tail__pick__"+width+"__on"+gate)[1]
                self.assertEqual(ledger(spec)["sc_array_bits"],2304)
                sc=ExitSelector(spec["config"]["frontend"]["tage"]["corrector"])
                for t in sc.values:
                    t[:]=[(0,1,0,0)]*len(t)
                for c,u in ((0,0),(-2,0),(-1,1),(None,None)):
                    ctx=Context((6,3,1,8),(c,None),(u,None),(2,None),1,0x6a)
                    ballot=sc.evaluate_request(START,1,ctx,{},Counter())
                    self.assertEqual(ballot.decision.choice,1)
                    self.assertEqual(ballot.trusted,(gate=="uzero" or c in (-1,0)) and
                                     (gate=="qzero" or u==0))

    def test_alternate_consent(self):
        for gate in ("consent","positive","toward"):
            spec=design("dual_tail__pick__selfixed__priordefer__on"+gate)[1]
            sc=ExitSelector(spec["config"]["frontend"]["tage"]["corrector"])
            self.assertEqual(sc.width,0)
            for c in range(-4,4):
                for u in range(4):
                    for a,b in ((1,1),(6,6),(1,6),(8,8),(None,6)):
                        ctx=Context((3,a,b,8),(c,None),(u,None),(4,None),1,0x6a)
                        v=sc.evaluate_request(START,0,ctx,{},Counter())
                        want=u==0 and -2<=c<=1 and a==b and (
                            gate=="consent" or (gate=="positive" and b!=8) or b<3)
                        self.assertEqual(bool(v.decision.choice and v.trusted),want)

    def test_positive_vote_must_be_nominated(self):
        # P takes 6, A takes 3, BIM takes 1. Slot 5 needs generation.
        for scope,slot in (("pf",None),("pbf",None),("paf",3),("pabf",3),("open",3)):
            for first in (3,5):
                fe=fixture("dual_tail__dense__snoop__offer"+scope)
                t=fe.predictors.tage
                put(t,5,6,2,1)
                put(t,3,3,1,1)
                for table in t.sc.values:
                    table[:]=[3 if i%8==first else -4 for i in range(len(table))]
                out=lookup(fe)
                expect=slot if first==3 else (5 if scope=="open" else None)
                for m in out.values():
                    self.assertEqual(m["sc_exit"],expect)
                    self.assertNotIn("selection_hits",m)
                    self.assertEqual(m["sc_raw_exit"],6)

    def test_orthogonal_projection(self):
        # Training one unsaturated row in a shared column must move only
        # the resolved physical lane if all the row addresses agree.
        for count in (1,2):
            for storage in ("snoop","rf__ring"):
                for slot in range(8):
                    sc=fixture(f"dual_tail__mix{count}__walsh__{storage}").predictors.tage.sc
                    addresses=sc.addresses(START,0x6930a6)
                    def lookup():
                        return [sc.evaluate(addresses,s,False,1,False,False) for s in range(8)]
                    old=lookup()
                    self.assertFalse(any(v.accepted for v in old))
                    counters=Counter()
                    sc.train(old[slot],True,counters,300,slot=slot)
                    new=lookup()
                    self.assertEqual(counters["sc_writes"],8//count)
                    self.assertEqual([v.score-u.score for v,u in zip(new,old)],
                                     [(16//count if i==slot else 0) for i in range(8)])
                    sc.train(old[slot],False,counters,301,slot=slot)
                    self.assertEqual([v.score for v in old],[v.score for v in lookup()])
        with self.assertRaises(ValueError):
            design("full__first1__walsh")

    def test_asymmetric_threshold(self):
        from system_level.statistical import Corrector
        sc=Corrector(dict(rows=2,bits=4,history=[0],gate=4,gate_taken=10,prior=0))
        def vote(w,raw):
            sc.values[0][0]=w
            return sc.evaluate((0,),0,raw,1,True,False).accepted
        self.assertTrue(vote(2,False))
        self.assertFalse(vote(-5,True))
        self.assertTrue(vote(-6,True))

    def test_fusion_training_selects_one_column(self):
        from system_level.sc_report import ledger
        for n in (4,8):
            name="dual_tail__fusion"+str(n)
            cfg=design(name)[1]
            self.assertEqual(ledger(cfg)["sc_array_bits"],2304)
            t=fixture(name).predictors.tage
            put(t,5,6,2,1)
            put(t,3,3,2,1)
            m=lookup(tfe:=fixture(name))
            # T1 from B only. W learns to veto it, even if A also missed.
            x=Context((6,3,1,8),(2,2),(1,1),(5,3),0,106)
            b=t.sc.evaluate_request(0,0,x,{},Counter())
            self.assertEqual(b.keys,(1,)*3)
            t.sc.apply(b,5,True,6,Counter())
            for table in t.sc.values:
                self.assertEqual(table[1],(1,))
                self.assertEqual(sum(e[0] for e in table),1)

    def test_signed_learning_separate_from_use(self):
        for policy,c,u,slot,expected in (
                ("earned",1,0,6,1),("switch",2,2,3,0),("shield",2,1,1,2),
                ("split",-3,0,1,-1),("rare",3,0,1,1)):
            fe=fixture("dual_tail__c"+policy)
            t=fe.predictors.tage
            put(t,5,6,c,u)
            put(t,3,6 if policy=="earned" else 3,1,1)
            m=lookup(fe)[slot]
            train(t,m,True,Counter())
            e=t._resident((5,*m["locations"][5][0]))
            self.assertEqual((e.counter,e.useful),(expected,u-int(policy=="switch")),policy)

    def test_pivot_is_not_terminal(self):
        from system_level.selection import disputed_strength
        t=dict(provider=4,alt=None,used_alt=False,bim=(0,1),saved={4:(123,0,3)})
        self.assertEqual(disputed_strength(t,3,"pivot",None),(3,3))
        t.update(used_alt=True,saved={4:(123,4,0)})
        self.assertEqual(disputed_strength(t,3,"effective",None),(0,None))
        hits=[(3,6,0,1),(5,3,-4,3)]
        self.assertEqual(disputed_strength(t,3,"pivot",hits),(3,3))
        self.assertEqual(disputed_strength(t,5,"pivot",hits),(0,1))
        for spec,expect in (("",6),("__pivotq",5)):
            fe=fixture("dual_tail__pick__genunoffered__onweak"+spec)
            tage=fe.predictors.tage
            put(tage,5,3,-4,3)
            put(tage,3,6,0,1)
            base=fe.predictors.tage_base
            for slot in (1,3):
                base.table.set(base.index(START+slot*4),0)
            base.table.set(base.index(START+20),2)
            for words in tage.sc.values:
                words[:]=[(0,0,2,0)]*len(words)
            self.assertEqual(lookup(fe)[1]["sc_exit"],expect)

    def test_snoop_requires_weights(self):
        with self.assertRaises(ValueError):
            design("full__votes__snoop")
        with self.assertRaises(ValueError):
            design("full__dense__snoop__ring")

    def test_cut_credit_keeps_counter(self):
        for end,c in ((6,2),(5,-3)):
            for policy,expected in (("ufirst",1),("ufront",2)):
                fe=fixture("dual_tail__pick__"+policy)
                t=fe.predictors.tage
                put(t,5,end,c,1)
                put(t,3,3,1,2)
                for words in t.sc.values:
                    words[:]=[(0,1,0,0)]*len(words)
                m=lookup(fe)[3]
                self.assertEqual(m["sc_exit"],3)
                stats=Counter()
                train(t,m,False,stats)
                e=t._resident((5,*m["locations"][5][0]))
                self.assertEqual((e.tag.slot,e.counter,e.useful),(end,c,expected))
                self.assertEqual(stats["tage_training_allocations"],0)

    def test_disagreement_reset(self):
        self.assertEqual(selection_profiles.SWITCHES["disputed"],dict(corrector=dict(scope="disagree")))
        for policy,n in (("deadstart",0),("bootstrap",6)):
            t=fixture("full__lead6sc__rf__ring__"+policy).predictors.tage
            v=t.sc.evaluate((0,)*6,0,False,1,False,False)
            self.assertEqual(sum(v.weights)*2+6,0)
            stats=Counter()
            t.sc.train(v,True,stats)
            self.assertEqual(stats["sc_writes"],n)

    def test_skip_priority_only(self):
        for name in ("full","dual_tail"):
            for mode in ("short","folded","tail","mid"):
                fe=fixture(name+"__skip"+mode)
                t=fe.predictors.tage
                self.assertEqual(t._skip_mask(10,15,51)&63,dict(short=0,folded=4,tail=3,mid=52)[mode])
                self.assertEqual(t._masked_bank([0,1,2,3],4),2)
                self.assertIsNone(t._masked_bank([],4))
                self.assertIn(1,lookup(fe))

    def test_rank_voting_is_idempotent_and_reorders(self):
        from system_level.selection import coordinates,generated
        from system_level.selection_inputs import Proposals
        proposal=Proposals((8,None,8,8),(None,None),(None,None),(None,None),0,106,-1,None,8,None,None)
        self.assertEqual(generated(proposal,dict(generate="fill")).exits,(8,3,1,8))
        sc=ExitSelector(dict(selection_profiles.BASE,selector=dict(coordinate="rank")))
        x=Context((6,3,3,8),(1,1),(2,0),(5,3),1,106)
        self.assertEqual(coordinates(x),(1,0,0,3))
        c=Counter()
        b=sc.evaluate_request(0,0,x,{},c)
        sc.apply(b,3,True,6,c)
        self.assertEqual(sc.values[0][0],(1,-1,0,-1))
        a=Context((3,6,6,8),(1,1),(2,0),(5,3),1,106)
        self.assertEqual(sc.evaluate_request(0,0,a,{},c).decision.scores,(3,-3,-3,-3))

    def test_shadow_qualifier(self):
        sc=ExitSelector(dict(selection_profiles.BASE,selector=dict(filter="advance",lead=3)))
        for words in sc.values:
            words[:]=[(0,1,0,0)]*len(words)
        for c in (None,-4,-2,-1,0,1,2,3):
            ctx=Context((6,3,1,8),(c,1),(2,0),(5,2),1,106)
            ballot=sc.evaluate_request(0,0,ctx,{},Counter())
            self.assertEqual(ballot.trusted,c in (-2,-1,0,1))
            self.assertTrue(ballot.enabled)
        sc.values[0][0]=(0,0,0,0)
        ctx=Context((6,3,1,8),(0,1),(0,0),(5,2),1,106)
        self.assertFalse(sc.evaluate_request(0,0,ctx,{},Counter()).trusted)

    def test_first_dispute(self):
        from system_level.selection_rules import decide,delta
        # Prefix through 3 is strong. Suffix 6 is supplied by another hit.
        rule=dict(mode="veto",rule="direction",prior="scope")
        x=Context((6,3,3,8),(-4,0),(2,0),(4,2),1,106,3,3)
        d=decide(x,(-4,),rule)
        self.assertEqual(d.choice,0)
        self.assertEqual(delta(x,d,labels(x.exits,3,False,6),rule,observed=(3,False)),(1,))
        self.assertEqual(delta(x,d,labels(x.exits,1,True,6),rule,observed=(1,True)),(0,))
        self.assertEqual(delta(x,d,labels(x.exits,3,True,6),rule,observed=(3,True)),(-1,))
        y=Context((6,5,5,8),(-4,0),(2,0),(4,2),1,106,3,3)
        self.assertEqual(decide(y,(-4,),rule).choice,1)

    def test_disputed_cutoff(self):
        # Exit 7 versus alternate 3. A wrong T3 conceals the outer loop test.
        for mode,expected in (("",3),("__cut",2),("__branch",2),("__shield",3)):
            sc=ExitSelector(design("dual_tail__pcpa"+mode)[1]["config"]["frontend"]["tage"]["corrector"])
            x=Context((7,3,3,8),(-4,None),(3,None),(4,None),1,136,3,3)
            sc.values[0][:]=[(3,)]*64
            ballot=sc.evaluate_request(0,0,x,{},Counter())
            self.assertEqual(ballot.enabled,mode!="__shield")
            sc.apply(ballot,3,False,7,Counter())
            self.assertEqual(sc.values[0][0],(expected,))
            # An observed T1 preceding both nominations proves neither side
            # of the dispute. No positive award for preferring slot 3.
            sc.apply(ballot,1,True,7,Counter())
            self.assertEqual(sc.values[0][0],(expected,))

    def test_novel_slot_and_direction_pivot(self):
        fe=fixture("dual_tail__pick__genunoffered")
        put(fe.predictors.tage,5,3,2)
        self.assertEqual(lookup(fe)[3]["selection"].context.exits,(3,1,5,8))
        for key,slot in (("exit",3),("dispute",1),("absent",None)):
            fe=fixture("dual_tail__lead6sc__rf__ring__at"+key)
            put(fe.predictors.tage,5,3,2)
            m=lookup(fe)
            self.assertEqual([s for s,l in m.items() if l["sc_vote"].eligible],[] if slot is None else [slot])

    def test_numerical_rescue_and_owner(self):
        fe=fixture("dual_tail__pick__priorsymmetric__uexact")
        t=fe.predictors.tage
        put(t,5,6,2,2)
        put(t,3,3,1,1)
        for words in t.sc.values:
            words[:] = [(0,1,0,0)]*len(words)
        m=lookup(fe)[3]
        a=m["selection"]
        self.assertEqual(a.context.exits,(6,3,1,8))
        self.assertEqual(a.decision.scores,(4,5,0,0))
        self.assertEqual((a.decision.gap,m["sc_exit"]),(1,3))
        c=Counter()
        train(t,m,True,c)
        t.sc.train_choice(m,3,True,c,401)
        for bank,expect in ((5,(1,1)),(3,(1,1))):
            e=t._resident((bank,*m["locations"][bank][0]))
            self.assertEqual((e.counter,e.useful),expect)
        self.assertEqual(c["tage_training_allocations"],0)
        self.assertEqual(t.sc.values[0][a.keys[0]],(-1,2,-1,-1))

    def test_short_cut_only_disproves(self):
        for suffix in (5,6):
            fe=fixture("dual_tail__pick")
            t=fe.predictors.tage
            put(t,5,3,2,2)
            put(t,3,suffix,1,1)
            m=lookup(fe)
            c=Counter()
            t.sc.train_choice(m[1],1,False,c,302)
            self.assertEqual(c["sc_updates"],0)
            t.sc.train_choice(m[3],3,False,c,303)
            self.assertEqual(t.sc.values[0][m[3]["selection"].keys[0]],(-1,0,-1,0))
            self.assertEqual(c["sc_updates"],1)
            self.assertEqual(labels((3,suffix,1,8),3,False,6),(False,None,False,None))

    def test_prefix_supplier_and_fallthrough(self):
        for mode,q in (("",3),("__fragile",0),("__supply",0)):
            fe=fixture("dual_tail__pick"+mode)
            t=fe.predictors.tage
            put(t,5,3,-4,3)
            put(t,3,6,0,1)
            x=lookup(fe)[1]["selection"].context
            self.assertEqual((x.prefix,x.exits,strength(x.counters[0])),(3,(6,6,1,8),q))
        fe=fixture("dual_tail__pick")
        put(fe.predictors.tage,5,7,-4)
        x=lookup(fe)[1]["selection"].context
        self.assertEqual(x.exits,(8,1,1,8))

    def test_jump_and_mask(self):
        fe=fixture("dual_tail__pick",jump=5)
        sc=fe.predictors.tage.sc
        for words in sc.values:
            words[:]=[(0,0,0,3)]*len(words)
        b=Bundle(1,START+12,300,fe.slots(START+12),3,entered=300)
        b.lookup=fe.direction_lookup(b,0)
        fe.finalize(b,302)
        self.assertEqual(b.slots[b.exit].pc,START+20)
        self.assertEqual(b.next_pc,START+64)
        self.assertEqual(b.lookup[START+12][1]["tage"]["selection"].context.mask,8)

    def test_pending_words_match_live_service(self):
        for bits in (2,3,4):
            a=ExitSelector(dict(selection_profiles.BASE,storage="snapshot",selector={},bits=bits,rows=4))
            b=ExitSelector(dict(selection_profiles.BASE,selector={},bits=bits,rows=4))
            r=Random(9901)
            stats=Counter()
            pending=[]
            for cycle in range(800):
                x=Context((6,3,1,8),(2,1),(2,0),(5,3),0,106)
                pc,h=START+4*r.randrange(4),r.randrange(16)
                pair=[sc.evaluate_request(pc,h,x,{},stats) for sc in (a,b)]
                self.assertEqual(pair[0].decision,pair[1].decision)
                pending.append(pair)
                if len(pending)>12:
                    s=r.choice((1,3,6,8))
                    for sc,old in zip((a,b),pending.pop(0)):
                        sc.apply(old,min(s,6),s!=8,6,stats,cycle)
                    self.assertEqual(a.values,b.values)
            self.assertGreater(stats["sc_forward"],0)

    def test_off_and_shadow(self):
        for family in ("full","dual","dual_tail"):
            d=design(family)[1]
            self.assertIsNone(d["config"]["frontend"]["tage"]["corrector"])
            control=design(family+"__pick__shadow")[1]
            for case in ("K","O","Y"):
                for delay in (0,12):
                    base=replay(d["config"],case,delay)
                    shadow=replay(control["config"],case,delay)
                    for name in ("miss","seen","tage_training_operations","tage_training_allocations","tage_training_writes"):
                        self.assertEqual(base[name],shadow[name],(family,case,delay,name))

    def test_packet_live_write_equivalence(self):
        code={START:bne(1,2,16),START+4:bne(1,2,12),START+12:bne(1,2,-12),START+16:jal(0,-16)}
        p=execute(code,START,[False,False,True,False,True,True,True,False]*85,680)
        from itertools import product
        for family,policy in product(("full","dual_tail"),("onweak__min4","selrelative__branch","seltournament__branch")):
            def evaluate(packet):
                cfg,d=design(family+"__pick__"+policy+("__ring" if packet else ""))
                sim=Simulator(d["arch"],cfg,p,sample_timing(p,cfg,42),seed=42)
                fe=sim.frontend
                t=fe.predictors.tage
                if packet:
                    service=fe.train_client
                    def clean(entry,cycle,client):
                        m=entry.fetched.meta.get("tage")
                        if m is not None and client=="tage":
                            m.pop("selection",None)
                        return service(entry,cycle,client)
                    fe.train_client=clean
                result=sim.run()
                c=result["counts"]
                self.assertGreater(c["sc_writes"],0)
                return result["cycles"],t.storage,t.sc.values,c["sc_updates"],c["sc_writes"]
            self.assertEqual(evaluate(False),evaluate(True))

    def test_strict_poison(self):
        def run(profile,poison):
            cfg,d=design(profile)
            code={START:bne(1,2,16),START+4:bne(1,2,12),START+12:bne(1,2,-12),START+16:jal(0,-16)}
            p=execute(code,START,[False,False,True,False,True,True,True,False]*85,680)
            sim=Simulator(d["arch"],cfg,p,sample_timing(p,cfg,42),seed=42)
            fe=sim.frontend
            t=fe.predictors.tage
            service=fe.train_client
            def clean(entry,cycle,client):
                if client!="tage":
                    return service(entry,cycle,client)
                old=entry.fetched
                try:
                    entry.fetched=SimpleNamespace(static=old.static)
                    if fe.live_learner.context:
                        source=entry.fetched.source=SimpleNamespace(slots=old.source.slots)
                        if not fe.live_learner.first:
                            source.pc=old.source.pc
                    return service(entry,cycle,client)
                finally:
                    entry.fetched=old
            if poison:
                fe.train_client=clean
            result=sim.run()
            field="sc_service_decisions" if hasattr(t.sc,"pivot_paid") else "sc_live_service"
            self.assertGreater(result["counts"].get(field,0),0)
            return result["cycles"],t.storage,t.sc.values,fe.predictors.tage_base.table.values,getattr(t.sc,"pivot_paid",None)
        for profile in ("dual_tail__strict__pick__gaps",
                        "dual_tail__context__gaps__pick__selrelative__branch__pivotprefix",
                        "dual_tail__context__gaps__pick__selrelative__branch__pivotchosen",
                        "dual_tail__strict__gaps__dense__rf__piped__prebound",
                        "dual_tail__context__gaps__dense__rf__piped__prebound",
                        "dual_tail__context__gaps__liveends__pick__selrelative__branch__pivotnt",
                        "dual_tail__context__gaps__pick__selrelative__branch__pivotnt"):
            self.assertEqual(run(profile,False),run(profile,True))

    def test_joined_collision_defers_scrub(self):
        fe=fixture("dual_tail__joined")
        t=fe.predictors.tage
        m=lookup(fe)[1]
        c=Counter()
        t.next_age[4]=320
        t.sc.train_choice(m,1,False,c,320,t)
        self.assertIn(4,t.busy)
        t.age(320,c)
        self.assertEqual(c["tage_age_deferred"],1)
        t.age(321,c)
        self.assertEqual(t.age_steps[4],1)

    def test_slot_generation_under_unanimity(self):
        fe=fixture("dual_tail__pick__genunoffered")
        base=fe.predictors.tage_base
        base.table.set(base.index(START+4),0)
        a=lookup(fe)[1]["selection"]
        self.assertEqual(a.context.exits,(8,None,1,8))
        self.assertIsNone(a.context.bim)
        self.assertEqual(a.decision.choice,0)

    def test_reliability_calibration(self):
        fe=fixture("dual_tail__pick__calbank")
        t=fe.predictors.tage
        put(t,5,6,2,0)
        put(t,3,3,1,0)
        for words in t.sc.values:
            words[:] = [(0,1,0,0)]*len(words)
        m=lookup(fe)[3]
        self.assertEqual(m["sc_exit"],6)
        t.sc.train_choice(m,3,True,Counter(),321)
        self.assertEqual(lookup(fe,2)[3]["sc_exit"],3)

    def test_rank_broadcast_keeps_frozen_decisions(self):
        # A second early read sees old data. At service its signed operand
        # must nevertheless include the previous service to that address.
        for profile in ("first1","first2","lead8xsc"):
            a=fixture("dual_tail__"+profile+"__snoop")
            b=fixture("dual_tail__"+profile+"__rf__ring")
            old=[lookup(fe)[1]["sc_vote"] for fe in (a,b)]
            nxt=[lookup(fe,2)[1]["sc_vote"] for fe in (a,b)]
            before=nxt[0].weights,nxt[0].score
            c=Counter()
            for i,fe in enumerate((a,b)):
                sc=fe.predictors.tage.sc
                sc.train(old[i],False,c,301)
                sc.train(nxt[i],False,c,302)
            self.assertEqual((nxt[0].weights,nxt[0].score),before)
            self.assertEqual(a.predictors.tage.sc.values,b.predictors.tage.sc.values)
            self.assertGreater(c["sc_broadcasts"],0)

    def test_alternate_guarded_reinforcement(self):
        fe=fixture("dual_tail__secondsupply")
        t=fe.predictors.tage
        put(t,5,3,-3,2)
        put(t,4,1,1,0)
        put(t,3,6,0,0)
        m=lookup(fe)[6]
        self.assertEqual((m["winner"],m["alternate_bank"]),(6,3))
        c=Counter()
        train(t,m,True,c)
        self.assertEqual(c["exit_alt_updates"],1)
        self.assertEqual(t._resident((3,*m["locations"][3][0])).counter,1)
        self.assertEqual(t._resident((5,*m["locations"][5][0])).counter,-4)
        self.assertEqual(c["tage_training_allocations"],0)

    def test_allocate_independent_of_raw_credit(self):
        for policy,expected in (("",1),("__admitfinal",0),("__admitdamage",1)):
            fe=fixture("dual_tail__pick"+policy)
            t=fe.predictors.tage
            put(t,4,6,2,2)
            put(t,3,3,1,1)
            for words in t.sc.values:
                words[:]=[(0,1,0,0)]*len(words)
            m=lookup(fe)[3]
            c=Counter()
            train(t,m,True,c)
            e=t._resident((4,*m["locations"][4][0]))
            self.assertEqual((e.counter,e.useful),(1,1))
            self.assertEqual(c["tage_training_allocations"],expected)
