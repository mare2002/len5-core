"""Frozen-parent microarchitecture tests. No external applications or toolchain."""
from collections import Counter
from random import Random
from unittest import TestCase

from system_level import minsc_profiles, selection_profiles
from system_level.frontend import Bundle
from system_level.minsc import Evidence, Minimal
from system_level.sc_profiles import design
from system_level.sc_report import ledger
from system_level.tests.test_frontend import bne, execute, jal
from system_level.tests.test_independent import I, machine
from system_level.tests.test_statistical import fixture, put, START, deliver
from system_level.tests.test_version_b import train

BASES = ("dual__ways14","dual__ways24")


def bundle(profile,claim=-1):
    cfg,resolved=design(profile)
    program=[I("branch",pc=pc,static_target=START+64,next_pc=pc+4,taken=False)
             if s in (1,3,6) else I("alu",pc=pc,next_pc=pc+4)
             for s in range(8) for pc in [START+4*s]]
    fe=machine(program,resolved["arch"],config=cfg).frontend
    t,b=fe.predictors.tage,fe.predictors.tage_base
    for slot in (1,3,5,6):
        b.table.set(b.index(START+4*slot),3 if slot==6 else 0)
    put(t,5,3,claim,0)
    put(t,3,6,1,1)
    return fe


def program():
    gen=Random(2101)
    return execute({START+4*i:bne(1,2,-4*i) for i in range(1,7)} | {START+28:jal(0,-28)},
                   START, (gen.random()<.08 for i in range(3000)),2304)


class MinimalSC(TestCase):
    def test_frozen_zero_bit_choices(self):
        gen=Random(905)
        for base,suffix in zip(BASES,("mfirm","mr4")):
            name=base+"__mfixed__mgflat__"+suffix
            _,model=design(name)
            self.assertEqual(model["layout"],design(base)[1]["layout"])
            sc=Minimal(model["config"]["frontend"]["tage"]["corrector"])
            for _ in range(2048):
                s=gen.randrange(8)
                pc=START+4*s
                a=gen.choice([s,s,None])
                bank=gen.randrange(6)
                h=gen.choice([0,15,(1<<64)-1,gen.getrandbits(64)])
                c=gen.choice([-1,-1,-2])
                u=gen.choice([0,0,3])
                bim=gen.randrange(4)
                meta=dict(slot=s,winner=None,provider=bank,alternate_exit=a,bim=(0,bim),
                          sc_hits=(),selection_hits=((bank,7,c,u),),prediction=False)
                out=sc.choose(START,h,[pc],{pc:(False,dict(tage=meta))},True,Counter())
                run="".join(str((h>>j)&1) for j in range(2<<bank))
                condition=bim==3 if suffix=="mfirm" else h%16==15
                accepted=a==s and c==-1 and u==0 and len(set(run))==1 and condition
                self.assertEqual(out[pc][0],accepted)
                self.assertIsNone(meta["winner"])
                self.assertFalse(meta["prediction"])
                self.assertEqual(meta["sc_stop"],accepted)
                self.assertEqual(meta["sc_exit"],s if accepted else None)

    def test_shared_hit_rescue_and_unchanged_credit(self):
        for base in BASES:
            raw=bundle(base)
            fixed=bundle(base+"__mbound6__mcpeak__mshare24")
            sc=fixed.predictors.tage.sc
            for i,(table,k) in enumerate(zip(sc.tables,sc.address(START,0))):
                table[k]=sc.shared.put(table[k],3,1 if i<4 else (0 if i==4 else -1))
            snapshots=[]
            for fe,expected in ((raw,6),(fixed,3)):
                b=deliver(fe,START)
                self.assertEqual(b.exit,expected)
                m=b.lookup[START+12][1]["tage"]
                if fe is fixed:
                    self.assertEqual(m["sc_vote"].score,9)
                t=fe.predictors.tage
                c=Counter()
                train(t,m,True,c)
                snapshots.append((c,repr(t.storage)))
            self.assertEqual(*snapshots)

    def test_early_permission(self):
        for mode in ("","__mearly","__madaptive"):
            for permission in (-2,-1,0,1):
                fe=bundle(BASES[0]+"__mbound6__mapprove4"+mode)
                sc=fe.predictors.tage.sc
                sc.approve[2]=permission
                for i,(table,row) in enumerate(zip(sc.tables,sc.address(START,0))):
                    table[row]=tuple((1 if i<2 else 0) if s==3 else (0 if i%2==0 else -1) for s in range(8))
                b=deliver(fe,START)
                v=b.lookup[START+12][1]["tage"]["sc_vote"]
                self.assertEqual(v.score,7)
                self.assertEqual(v.eligible,mode!="__mearly" or permission>=0)
                self.assertEqual(v.accepted,permission>=(-1 if mode=="__madaptive" else 0))

    def test_pivot_service_filter(self):
        for mode in ("advance","unused","weak","blocked","popular","pass"):
            sc=Minimal(dict(minimal="permit",history=[0],bits=1,rows=1,learn_pivot=mode))
            for p,a,c,u,bim in ((1,6,0,0,3),(6,1,-3,2,2),(8,1,-3,0,0),(8,1,-1,0,3)):
                e=Evidence(1,p,a,bim,5,(5,7,c,u))
                sc.tables[0][0]=(-1,)
                sc.update(START,0,e,p!=1,Counter())
                expected=p!=1 and {"advance":True,"unused":u==0,"weak":c==-1,
                                   "blocked":c==-1 and u==0,"popular":bim==3,"pass":p==8}[mode]
                self.assertEqual(sc.tables[0][0],(0,) if expected else (-1,))

    def test_swizzle(self):
        gen=Random(624)
        for permute in ("pc","history","both"):
            for lanes,partition in [(4,"stagger"),(8,"slot")]:
                name=BASES[0]+"__mbound6__mcbend__mx"+permute
                if lanes==4:
                    name+="__mlanes4__mcstagger"
                sc=Minimal(design(name)[1]["config"]["frontend"]["tage"]["corrector"])
                for trial in range(80):
                    h=gen.getrandbits(64)
                    start=gen.getrandbits(32)&-4
                    keys=tuple(sc.address(start,h))
                    entries=[Evidence(s,8,8,1,None) for s in range(8)]
                    for i in range(6):
                        slots=Counter(sc.column(e,i,start,h) for e in entries)
                        self.assertEqual(slots,Counter({s:8//lanes for s in range(lanes)}))
                    e=gen.choice(entries)
                    prev=sc.read(start,keys,e,h)
                    sc.update(start,h,e,True,Counter())
                    total=sum(2*w+1 for w in prev)-3
                    self.assertEqual(sc.read(start,keys,e,h),prev if total>=16 else tuple(min(w+1,3) for w in prev))

    def test_interleaved_training(self):
        gen=Random(311)
        for k in (1,2,4):
            spec=dict(minimal="lane",lanes=8,policy="score",balanced=True,
                      history=[4,8,16],rows=[2,8,16],prior=3,threshold=4,train=16,approve=4)
            sc=Minimal(dict(spec,subbanks=k,ram_at=8))
            reference=Minimal(spec)
            c=Counter()
            previous=None
            for cycle in range(700):
                pc=START if cycle<4 else START+32*gen.randrange(4)
                h=0 if cycle<4 else gen.randrange(16)
                keys=tuple(sc.address(pc,h))
                busy=None if cycle%3==0 else keys if cycle%5==1 else tuple(sc.address(START,0))
                if busy:
                    sc.port=busy
                slot=3 if cycle<4 else gen.randrange(8)
                p=gen.choice([8,slot,0])
                e=Evidence(slot,p,8,0,5,(5,slot,1,2))
                y=gen.randrange(2)
                self.assertEqual(sc.tables,reference.tables)
                sc.retire(c)
                if previous:
                    reference.update(*previous,Counter())
                self.assertEqual(sc.tables,reference.tables)
                self.assertEqual(sc.approve,reference.approve)
                sc.request(keys,e,y,c)
                conflict=bool(busy and any(x!=z and x%k==z%k for x,z in zip(busy[1:],keys[1:])))
                self.assertEqual(sc.pending is None,conflict)
                previous=None if conflict else (pc,h,e,y)
            self.assertGreater(c["sc_reread_drop"],0)
            self.assertGreater(c["sc_reread_coalesced"],0)
            self.assertGreater(c["sc_reread_forward"],0)

    def test_hybrid_simulator(self):
        for base in BASES:
            cfg,info=design(base+"__mbound6__mctilt__mapprove4__msubbanks2__mram_at128")
            l=ledger(info)
            self.assertEqual(l["sc_array_bits"],20744)
            self.assertEqual(l["direction_rf_bits"],96*24+8)
            sim=machine(program(),info["arch"],config=cfg)
            sim.run()
            c=sim.stats.counts
            self.assertGreater(c["sc_reread_drop"],0)
            self.assertGreater(c["sc_service_reads"],0)
            self.assertLessEqual(c["sc_writes"],c["sc_updates"]*6)

    def test_strong_bim_dispute(self):
        for bim in range(4):
            for other in ((),((1,3,2,2),)):
                sc=Minimal(dict(minimal="fixed",guard="flat",stable_bim=True,solo_owner=True))
                hits=other+((2,7,-1,0),)
                meta=dict(slot=3,winner=None,provider=2,alternate_exit=3,bim=(0,bim),
                          sc_hits=(),selection_hits=hits,prediction=False)
                item=START+12
                lookup={item:(False,dict(tage=meta))}
                sc.choose(START,255,[item],lookup,True,Counter())
                self.assertEqual(lookup[item][0],bim==3 and not other)

    def test_permission_sources(self):
        cases=[Evidence(1,8,1,3,5,(5,3,-3,1)),Evidence(3,3,8,3,2,(2,3,3,2)),Evidence(3,3,8,3,None)]
        for k,v in [("risk",[2,1,3]),("q",[2,3,1]),("u",[1,2,0])]:
            sc=Minimal(dict(minimal="lane",history=[2,8],rows=1,approve=4,approval_key=k))
            self.assertEqual([sc.permission(e) for e in cases],v)
        sc=Minimal(dict(minimal="permit",bits=1,rows=1,history=[0],prior_allow=True))
        e=cases[0]
        self.assertEqual(sc.read(0,[0],e),(0,))
        sc.update(0,0,e,False,Counter())
        self.assertEqual(sc.read(0,[0],e),(-1,))

    def test_packed_low_bits(self):
        gen=Random(888)
        for low in (1,2):
            for g in (2,4,8):
                sc=Minimal(dict(minimal="lane",policy="always",history=[2,8],rows=1,
                                lanes=8,bits=3,balanced=True,shared_low=low,group=g))
                ref=[[0]*8,[-1]*8]
                self.assertEqual(sc.widths,(24-(8-8//g)*low,)*2)
                for i in range(256):
                    s=gen.randrange(8)
                    e=Evidence(s,8,8,0,None)
                    y=gen.randrange(2)
                    sc.update(0,0,e,y,Counter())
                    for b,r in enumerate(ref):
                        r[s]=max(-4,min(3,r[s]+2*y-1))
                        mask=(1<<low)-1
                        shared=(r[s] if r[s]>=0 else -1-r[s])&mask
                        for t,w in enumerate(r):
                            if t%(8//g)==s%(8//g):
                                q=((w if w>=0 else -1-w)&~mask)|shared
                                r[t]=q if w>=0 else -1-q
                        row=sc.tables[b][0]
                        self.assertLess(row,1<<sc.widths[b])
                        self.assertEqual([sc.shared.read(row,t) for t in range(8)],r)

    def test_mixed_precision(self):
        for widths in ((3,2,1),(2,3,2)):
            sc=Minimal(dict(minimal="lane",policy="always",history=[4,8,16],rows=2,
                            lanes=8,bits=3,precision=list(widths)))
            self.assertEqual(sc.widths,tuple(b*8 for b in widths))
            e=Evidence(1,1,8,3,0)
            for answer in (True,False):
                for _ in range(8):
                    sc.update(START,0,e,answer,Counter())
                self.assertEqual(sc.read(START,list(sc.address(START,0)),e),
                                 tuple((1<<(b-1))-1 if answer else -(1<<(b-1)) for b in widths))
        with self.assertRaises(ValueError):
            design(BASES[0]+"__mbound6__mw333322__mbits2")

    def test_target_geometry(self):
        for rule in ("external","local","restart","other","far"):
            sc=Minimal(dict(minimal="fixed",target_filter=rule))
            for target in (None,START+2,START-4,START,START+4,START+32):
                expected={"external":(START-4,START+32),"local":(START,START+4),
                          "restart":(START+4,),"other":(START-4,START,START+32),"far":(START-4,)}
                self.assertEqual(sc.target_ok(START+4,START+12,target),target in expected[rule])
            fe=bundle(BASES[0]+"__mfixed__mtarget"+rule)
            b=deliver(fe,START)
            self.assertFalse(any("sc_target_ok" in info[1]["tage"] for info in b.lookup.values()))

    def test_issue_only_run(self):
        for s in (1,3,6):
            for h in (0,1,7,15,31):
                for start in (START,START+4):
                    for slots in ((s,), (1,6)):
                        sc=Minimal(dict(minimal="fixed",guard="flat",minimum_run=4,
                                        aligned_start=True,only_branch=True))
                        items=[START+4*i for i in slots]
                        data={pc:(False,dict(tage=dict(slot=pc>>2&7,winner=None,provider=0,
                            alternate_exit=slots[0],bim=(0,3),sc_hits=(),selection_hits=((0,7,-1,0),),
                            prediction=False))) for pc in items}
                        sc.choose(start,h,items,data,True,Counter())
                        self.assertEqual(data[items[0]][0],h>=15 and start==START and len(slots)==1)

    def test_stagger(self):
        # No two different slots use the same column twice with four wires.
        for n in (2,4):
            sc=Minimal(dict(minimal="lane",history=[2,4,8,16,32,64],rows=1,bits=3,
                            lanes=n,column="stagger",policy="always"))
            inputs=[Evidence(s,8,8,3,None) for s in range(8)]
            columns=[[sc.column(e,b) for b in range(6)] for e in inputs]
            for b in zip(*columns):
                self.assertEqual(Counter(b),Counter({k:8//n for k in range(n)}))
            for s,a in enumerate(columns):
                for other in columns[:s]:
                    self.assertLessEqual(sum(x==y for x,y in zip(a,other)),1 if n==4 else 3)
            for e in inputs:
                before=[sc.read(0,[0]*6,x) for x in inputs]
                sc.update(0,0,e,True,Counter())
                for t,x in enumerate(inputs):
                    self.assertEqual(sc.read(0,[0]*6,x),tuple(min(3,w+(a==b)) for w,a,b in
                                     zip(before[t],columns[t],columns[e.slot])))

    def test_bit_delta(self):
        for base,parent in zip(BASES,(75902,88780)):
            layout=design(base)[1]["layout"]["memories"]
            for opt,delta in (("",0),("__mfixed__mgsolont",0),("__mpermit",2),("__mex",189),
                              ("__mpermit__mgflat__mquiet",1),("__mfixed__mgflat",0),
                              ("__mpermit__mgflat__mlate",1),
                              ("__mcode",119),("__mentry",85),("__mlag",1728),
                              ("__mex__mways2__mrows64",2730),("__mslot",144),
                              ("__dense__snoop__piped__prebound",41603)):
                hw=design(base+opt)[1]
                self.assertEqual(ledger(hw)["implementation_bits"],parent+delta)
                if opt.startswith("__m"):
                    actual=hw["layout"]["memories"]
                    self.assertEqual({k:actual[k] for k in layout},layout)
                    self.assertEqual(sum(m["array_bits"] for k,m in actual.items() if k not in layout),delta)
        with self.assertRaises(ValueError):
            design("full__mex")
        with self.assertRaises(ValueError):
            design(BASES[0]+"__mfixed__mrows1")

    def test_missing_slot_and_harmful_cut(self):
        for base in BASES:
            fe=bundle(base+"__mex")
            t=fe.predictors.tage
            sc=t.sc
            b=deliver(fe,START)
            self.assertEqual(list(b.lookup),[START+4*s for s in (1,3,6)])
            m=b.lookup[START+12][1]["tage"]
            self.assertEqual((m["winner"],m["alternate_exit"],m["bim_exit"],m["sc_exit"]),(6,6,6,6))
            self.assertEqual(m["sc_vote"].weights,(None,)*3)
            c=Counter()
            sc.confirm(START,0,m,True,c,1)
            next_m=deliver(fe,START,2).lookup[START+12][1]["tage"]
            self.assertEqual((next_m["sc_vote"].score,next_m["sc_exit"]),(2,3))
            # A reverse visit sees NT3 only. No slot 6 update, even if the earlier A was T6.
            sc.confirm(START,0,next_m,False,c,2)
            self.assertEqual(sc.read(START,tuple(sc.address(START,0)),Evidence(6,6,6,3,5)),(None,)*3)
            self.assertEqual((c["sc_writes"],c["sc_installs"]),(6,3))
            # The old prediction remains T3, the new read returns T6.
            self.assertEqual(next_m["sc_exit"],3)
            self.assertEqual(deliver(fe,START,3).exit,6)
            train(t,next_m,False,c)
            self.assertEqual(c["tage_allocations"],0)
            self.assertEqual(t._resident((5,*next_m["locations"][5][0])).counter,-2)

    def test_alternative_and_jump(self):
        for base in BASES:
            fe=fixture(base+"__mfixed__mgsolont",jump=5)
            t=fe.predictors.tage
            put(t,4,7,-1,0)
            b=deliver(fe,START)
            self.assertEqual(b.exit,1)
            m=b.lookup[START+4][1]["tage"]
            self.assertIsNone(m["winner"])
            self.assertFalse(m["prediction"])
            self.assertTrue(m["sc_stop"])
            self.assertEqual(len(b.lookup),2)
            # Reject an exit before a mandatory transfer, preserving the transfer.
            fe=fixture(base+"__mfixed__mastop",jump=5)
            put(fe.predictors.tage,4,1,0,0)
            self.assertEqual(deliver(fe,START).exit,5)
            interior=Bundle(2,START+12,300,fe.slots(START+12),3,entered=300)
            self.assertEqual(list(fe.direction_lookup(interior,0)),[START+12])

    def test_credit_only_on_incremental_success(self):
        sc=Minimal(dict(minimal="sparse",history=[4],rows=1,bits=3,credit=2))
        raw=Evidence(3,6,6,0,3)
        agree=Evidence(3,3,6,0,3)
        conflict=Evidence(1,6,6,0,3)
        counts=Counter()
        def observe(e,d):
            sc.update(START,0,e,d,counts)
            return sc.read(START,[0],raw)[0]
        self.assertEqual(sc.widths,(9,))
        self.assertIsNone(observe(raw,True))
        self.assertIsNone(observe(agree,True))
        self.assertEqual(observe(raw,True),2)
        for _ in range(5):
            self.assertEqual(observe(raw,True),3)
        self.assertEqual(sc.tables[0][0][0][2],3)
        self.assertEqual(observe(raw,False),2)
        self.assertEqual(observe(conflict,True),2)
        self.assertIsNone(observe(conflict,True))
        self.assertIsNone(observe(conflict,True))
        self.assertEqual((counts["sc_protected"],counts["sc_evictions"]),(2,1))
        self.assertEqual(sc.tables[0][0][0][0],1)

    def test_sparse_collision_and_zero(self):
        sc=Minimal(dict(minimal="sparse",bits=3,ways=2,rows=1,history=[4],tag=2))
        c=Counter()
        a,b,d=(Evidence(i,8,8,1,0) for i in (1,3,6))
        for _ in range(9):
            sc.update(START,0,a,True,c)
        sc.update(START,0,b,True,c)
        sc.update(START,0,d,True,c)
        self.assertEqual([sc.read(START,(0,),e)[0] for e in (a,b,d)],[3,None,0])
        self.assertEqual(sc.read(START+32,(0,),a),(None,))
        self.assertEqual(c["sc_evictions"],1)

    def test_only_confirmed_inputs(self):
        rng=Random(1310)
        for kind in ("lane","sparse","permit"):
            spec=dict(minimal=kind,rows=8,history=[0,4,16],bits=3)
            x,y=Minimal(spec),Minimal(spec)
            c,d=Counter(),Counter()
            for cycle in range(1000):
                s=rng.randrange(8)
                pc,h,t=START+32*rng.randrange(4),rng.getrandbits(64),bool(rng.getrandbits(1))
                m=dict(slot=s,winner=rng.choice([None,1,3,6]),alternate_exit=rng.choice([None,2,5]),
                       provider=rng.choice([0,None,5]),bim=(None,rng.randrange(4)))
                x.confirm(pc,h,m,t,c,cycle)
                y.confirm(pc,h,dict(m,sc_vote=object(),sc_exit=77,sc_stop=object(),saved=None,
                                    last_slot=object(),prediction=object(),eligible=object()),t,d,cycle)
                self.assertEqual((c,x.tables),(d,y.tables))
            with self.assertRaises(AssertionError):
                x.confirm(pc,h,m,t,c,cycle)

    def test_transition_and_minimum_permission(self):
        e=Evidence(3,8,3,2,1)
        a=Minimal(dict(minimal="fixed",guard="flat"))
        b=Minimal(dict(minimal="fixed",guard="folded"))
        for k in range(3):
            raw=(k,7,-1,0)
            mask=(1<<(2<<k))-1
            for hist in range(mask+1):
                for rule in (a,b):
                    self.assertEqual(rule.allow(e,raw,(raw,),6,True,hist,3),hist in (0,mask))
        sc=Minimal(dict(minimal="permit",guard="flat",bits=1,history=[0],rows=1))
        count=Counter()
        for outcome,value in ((True,0),(True,0),(False,-1),(False,-1)):
            sc.update(START,0,e,outcome,count)
            self.assertEqual(sc.read(START,(0,),e),(value,))
        self.assertEqual(count["sc_writes"],2)
        # A later slot is no substitute for an unseen first disagreement.
        sc.update(START,0,Evidence(5,8,3,2,1),True,count)
        self.assertEqual(count["sc_updates"],4)

    def test_disagreement_guard(self):
        # At history 3 the weak H2 veto blocks a known backward exit.
        pc=START+4
        def rejected(rule,history,steered=pc,backward=True):
            sc=Minimal(dict(minimal="fixed",guard="h2",**rule))
            m=dict(selection_hits=((0,7,-1,0),),sc_hits=(),winner=None,alternate_exit=1,
                   provider=0,bim=(0,3),prediction=False,slot=1,sc_backward=backward)
            out=sc.choose(START,history,[pc],{pc:(False,dict(tage=m))},True,Counter(),steered=steered)
            return not out[pc][0]
        self.assertTrue(rejected({},2))
        self.assertFalse(rejected({},3))
        self.assertTrue(rejected(dict(route=True),3,None))
        self.assertFalse(rejected(dict(route=True),3))
        self.assertTrue(rejected(dict(backward=True),3,backward=False))
        self.assertFalse(rejected(dict(backward=True),3))

    def test_live_veto_is_read_at_acceptance(self):
        for base in BASES:
            for rule,winner in (("",None),("__mlate",1)):
                fe=fixture(base+"__mpermit"+rule)
                t=fe.predictors.tage
                put(t,0,7,-1,0)
                b=Bundle(1,START,300,fe.slots(START),0,entered=300)
                b.lookup_history=0
                b.lookup=fe.direction_lookup(b,0)
                self.assertFalse(b.lookup[START+4][0])
                # Same-edge training follows the base read. It can only
                # affect a consumer that reads on a subsequent cycle.
                t.sc.update(START,0,Evidence(1,8,1,2,0),True,Counter())
                b.history_ptr=fe.ring.next
                fe.finalize(b,303)
                self.assertEqual(b.exit,winner)
                self.assertEqual(b.lookup[START+4][1]["tage"]["winner"],None)
                self.assertEqual(b.lookup[START+4][1]["tage"]["sc_stop"],winner==1)
        with self.assertRaises(ValueError):
            design(BASES[0]+"__mpermit__mrows4__mlate")

    def test_distributed_physical_position(self):
        rng=Random(2200)
        count=Counter()
        for n in (1,2):
            sc=Minimal(dict(minimal="split",history=[4,16,32],bits=n,rows=8,tag=2,prior=0))
            for k in range(200):
                s=k%8
                pc=START+32*rng.randrange(10)
                h=rng.getrandbits(64)
                t=bool(k&8)
                e=Evidence(s,8 if t else s,8,0,1)
                keys=tuple(sc.address(pc,h))
                for _ in range(n):
                    sc.update(pc,h,e,t,count)
                self.assertEqual(sc.read(pc,keys,e,h),(0 if t else -1,))
                other=Evidence((s+1)%8,8,8,0,1)
                self.assertEqual(sc.read(pc,keys,other,h),(None,))
                # Corrupt just one fragment. The other fragments cannot silently repair it.
                sc.tables[0][keys[0]]^=1
                self.assertEqual(sc.read(pc,keys,e,h),(None,))
                sc.tables[0][keys[0]]^=1
                for _ in range(3):
                    sc.update(pc,h,e,not t,count)
                self.assertEqual(sc.read(pc,keys,e,h),(None,))
        self.assertLessEqual(count["sc_writes"],count["sc_live_reads"])

    def test_signed_lag_projection(self):
        rng=Random(13000)
        sc=Minimal(dict(minimal="vector",history=[0],bits=3,rows=1,taps=[0,1,8,64],
                        lanes=2,policy="always"))
        ref=[[0]*4 for _ in range(2)]
        for i in range(1000):
            h,t=rng.getrandbits(64),bool(rng.getrandbits(1))
            e=Evidence(i%8,8,8,0,None)
            coeff=[1]+[1 if h&(1<<b) else -1 for b in (0,7,63)]
            raw=ref[i%2]
            current=sc.read(START,(0,),e,h)
            self.assertEqual(sum(2*w+1 for w in current),sum(x*(2*w+1) for x,w in zip(coeff,raw)))
            sc.update(START,h,e,t,Counter())
            ref[i%2]=[min(3,max(-4,w+x*(1 if t else -1))) for x,w in zip(coeff,raw)]
            self.assertEqual(sc.tables[0][0],tuple(ref[0]+ref[1]))

    def test_two_corrections_and_sparse_slot_seven(self):
        # Slot 7 is an ordinary SC lane even when the parent has a full-NT sentinel.
        e=Evidence(7,7,8,0,3)
        sc=Minimal(dict(minimal="sparse",history=[4],bits=3,ways=2,rows=1,prior=0,guard="all"))
        sc.update(START,0,e,False,Counter())
        sc.update(START,0,Evidence(3,7,8,0,3),True,Counter())
        items=[START+4*i for i in (1,3,7)]
        m=dict(selection_hits=((3,7,0,0),),sc_hits=(),winner=7,alternate_exit=None,provider=3,bim=(1,1))
        lookup={pc:(pc==START+28,dict(tage=dict(m,slot=(pc>>2)&7,prediction=pc==START+28))) for pc in items}
        count=Counter()
        sc.choose(START,0,items,lookup,True,count)
        self.assertEqual(count["sc_competing"],1)
        self.assertEqual([pc for pc in items if lookup[pc][0]],[START+12])
        self.assertEqual({v[1]["tage"]["sc_exit"] for v in lookup.values()},{3})

    def test_only_owner_changes_permission(self):
        count=Counter()
        s=Minimal(dict(minimal="permit",history=[0],bits=1,rows=1,guard="run",selective=True))
        for c,u,h,expected in ((-3,0,3,-1),(-1,0,2,-1),(-1,1,3,-1),(-1,0,3,0)):
            e=Evidence(3,8,3,3,0,(0,7,c,u))
            s.update(START,h,e,True,count)
            self.assertEqual(s.read(START,(0,),e),(expected,))
        self.assertEqual(count["sc_updates"],1)
        for name in ("mpermit__mgflat__mselective__mquiet",
                     "mcode__mbits2__mtag2","mlag__mapprove4__mdeep",
                     "mslot__mhall__mpscore__mbalanced__mstage__mbound"):
            cfg,model=design(BASES[1]+"__"+name)
            sim=machine(program(),model["arch"],config=cfg)
            self.assertEqual(sim.run()["committed"],2304)
            self.assertEqual(sim.stats.counts["bp_ring_mismatch"],0)
            if "approve" in name:
                self.assertGreater(sim.stats.counts["sc_permission_services"],0)
                self.assertGreater(sim.stats.counts["sc_permission_writes"],0)

    def test_high_bound_keeps_possible_interventions(self):
        gen=Random(18)
        for bits in range(1,5):
            for _ in range(1000):
                ws=[gen.randrange(-(1<<(bits-1)),1<<(bits-1)) for _ in range(6)]
                for raw in (False,True):
                    limit=gen.randrange(25)
                    d=[~w if raw else w for w in ws]
                    if sum(2*w+1 for w in d)>limit:
                        self.assertGreater(sum(4*(w>>1)+3 for w in d),limit)

    def test_service_replay(self):
        import gzip
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from system_level.minsc_study import watch
        from system_level.minsc_replay import expand, trial
        from system_level.exit_sequence_diagnostics import observe
        cfg,model=design(BASES[0]+"__mex__mshadow")
        cfg["simulation"]["warmup_instructions"]=400
        sim=machine(program(),model["arch"],config=cfg)
        finish=observe(sim,400)
        save=watch(sim)
        sim.run()
        obs=finish()["observations"]
        with TemporaryDirectory() as d:
            save(obs,Path(d)/"diagnosis/shadow/trace.gz")
            with gzip.open(Path(d)/"services/shadow/trace.gz","rt") as stream:
                events=expand(obs,json.load(stream)["observations"])
        spec=dict(sim.frontend.predictors.tage.sc.spec)
        del spec["shadow"]
        result=trial(events,spec,warm=True,verify=True)
        self.assertEqual(result["checked"],sum(r["deciding"] for r in obs))
        self.assertGreater(result["sc_writes"],0)

    def test_every_cycle_shadow(self):
        instructions=program()
        for base in BASES:
            def record(name):
                cfg,model=design(name)
                sim=machine(instructions,model["arch"],config=cfg)
                fe=sim.frontend
                tg,bim=fe.predictors.tage,fe.predictors.tage_base
                events=[]
                lookup,write,service=fe.direction_lookup,tg._tagged_write,fe.train_client
                def observe(b,h):
                    out=lookup(b,h)
                    events.append(("P",sim.cycle,b.pc,h,tuple((pc,v) for pc,(v,_) in out.items())))
                    return out
                def update(w,stats,**kw):
                    events.append(("W",sim.cycle,repr(w),kw))
                    return write(w,stats,**kw)
                def train_entry(e,cy,client):
                    events.append(("T",cy,e.index,e.resolution,client))
                    service(e,cy,client)
                fe.direction_lookup,tg._tagged_write,fe.train_client=observe,update,train_entry
                step=sim.step
                def sample():
                    progress=step()
                    events.append((sim.cycle,sim.committed,fe.history,fe.ring.next,tg.allocation_mask,
                        tuple(sim.stats.counts[k] for k in ("btq_dropped","fe_redirects:final",
                            "fe_redirects:backend","tage_training_writes","bp_cond_misses_taken",
                            "bp_cond_misses_nt"))))
                    return progress
                sim.step=sample
                result=sim.run()
                self.assertEqual(result["committed"],len(instructions))
                self.assertGreater(sim.stats.counts["tage_training_writes"],0)
                return events,repr(tg.storage),[bim.table.get(i) for i in range(2048)]
            before=record(base)
            after=record(base+"__mex__mshadow")
            for a,b in zip(before[0],after[0],strict=True):
                self.assertEqual(a,b)
            self.assertEqual(before[1:],after[1:])

    def test_stage_and_service_bandwidth(self):
        for name in ("dual__ways14__mpermit","dual__ways24__mex__mstage","dual__ways14__mslot__mhmid__mwait",
                     "dual__ways24__mpermit__mgflat__mquiet"):
            cfg,model=design(name)
            sim=machine(program(),model["arch"],config=cfg)
            sim.run()
            c=sim.stats.counts
            self.assertGreater(c["sc_live_reads"],0)
            self.assertLessEqual(c["sc_writes"],c["sc_live_reads"])
            self.assertFalse(c["bp_ring_mismatch"])
            if "mex" in name:
                self.assertGreater(c["sc_stage_bypasses"],0)
            if "mquiet" in name:
                self.assertGreater(c["sc_quiet_skip"],0)
