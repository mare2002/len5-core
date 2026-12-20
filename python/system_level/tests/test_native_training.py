"""Native geometry, signed exception behavior, live operands and identity."""
from collections import Counter
from random import Random
from unittest import TestCase

from system_level.config import configure, load_config
from system_level.exit_sequence_study import SPEC
from system_level.native_study import design, verify, options
from system_level.predictors import SlotTag
from system_level.tage_training import TaggedWrite
from system_level.tests.test_exit_packed import put, decide, value
from system_level.tests.test_exit_signed import lookup
from system_level.tests.test_version_b import START, train
from system_level.training_study import frontend, replay


def table(name):
    return frontend(design(name, 0)[1]["config"]).predictors.tage


def update(t, m, slot, actual, counts, bim=None):
    lane = dict(m, slot=slot, prediction=m["winner"] == slot, bim=(slot, 2))
    fresh, state = t.live_training(lane, START, 0, bim, counts)
    train(t, fresh, actual, counts, state)
    t.age(3, counts)


class NativeTraining(TestCase):
    def test_profile(self):
        for file,name in (("exit-native.yaml","dual_tail"), ("exit-native-1w.yaml","dual_fast"),
                          ("exit-secondary.yaml","small_long")):
            cfg = load_config(SPEC.with_name(file))
            self.assertEqual(cfg["architectures"]["enabled"], [design(name,0)[1]["arch"]])

    def test_isolated_bim(self):
        for name, capacity, total in (("dual",2,61794),("base8",8,61880),("base_rf",0,61605)):
            d = design(name,0)[1]
            fe = frontend(d["config"])
            self.assertEqual(d["total"], total)
            self.assertEqual(getattr(fe.predictors.tage_base_bypass,"capacity",0), capacity)
            self.assertIsNotNone(fe.predictors.tage.recent)
            counts = replay(d["config"],"Y",8)
            self.assertEqual(counts["live_bim_updates"],64 if not capacity else 0)

    def test_age_pressure(self):
        t = table("dual_age")
        counts = Counter()
        put(t,5,3,-2,3)
        t.age(256,counts)
        self.assertEqual(value(t),(3,-2,2))
        self.assertEqual(t.next_age[:4],[2176,2176,2304,2304])
        self.assertEqual(t.next_age[4:],[384,384])

    def test_reduced_snapshot_and_live_bypass(self):
        from system_level.frontend import predictor_storage_bits
        for name, n in (("dual",310),("buf4",620),("minimal",0),("split",0)):
            d = design(name, 0)[1]
            bits = predictor_storage_bits(d["config"]["frontend"])
            self.assertEqual(bits["tage_bypass"], n)
            self.assertEqual(n,sum(v["array_bits"] for k,v in d["layout"]["memories"].items()
                                   if k.startswith("t") and k.endswith("_forward")))

    def test_geometry(self):
        for name, bits, total in (("full",118784,157954), ("vb",21504,60104), ("prefix",21504,70440),
                                  ("edge",21504,63390), ("dual",21504,61794), ("two",38912,81140),
                                  ("short",25600,67598), ("minimal",21504,59446), ("split",21504,62376)):
            d = design(name, 0)[1]
            self.assertEqual((d["bits"], d["total"]), (bits, total))
            d["config"]["frontend"]["tage"]["tables"][2]["entries"] = 64
            with self.assertRaises(AssertionError):
                verify(d["config"],name)

    def test_refuse_unavailable_operands(self):
        for name, change in (("all",dict(train_alternate=True)), ("minimal",dict(chooser=True)),
                             ("edge",dict(training=dict(exception="free"))),
                             ("split",dict(training=dict(visibility="split",footprint="pair")))):
            raw, opts = options()
            opts[name]["predictor"].update(change)
            raw["branch_prediction"]["profiles"] = [opts[name]]
            with self.assertRaises(ValueError):
                configure(raw)

    def test_case_e_compatible_suffix(self):
        for name in ("free","suffix","adaptive"):
            for base in ((1,6),(1,)):
                t, counts = table(name), Counter()
                put(t,0,5,-3,2)
                m = lookup(t,(1,3,5,6),base)
                decide(t,m,6,True,counts)
                self.assertEqual(value(t,0),(5,-4,3))
                expected = name != "suffix" or 6 not in base
                self.assertEqual(counts["tage_allocations"],expected)
                if expected:
                    self.assertEqual(value(t,m["allocation"]),(6,0,0))

    def test_incomplete_does_not_claim_fall_through(self):
        for name in ("protect","fork","dual","edge"):
            t, counts = table(name), Counter()
            put(t,0,3,0)
            m = lookup(t,(1,3,5,6),())
            decide(t,m,3,False,counts)
            self.assertEqual(value(t,0),(3,0 if name=="protect" else -1,0))
            self.assertEqual(counts["tage_allocations"],int(name!="edge"))
            if name!="edge":
                self.assertEqual(value(t,m["allocation"]),(3,-1,0))

    def test_stale_owner_and_aba(self):
        for name in ("register","minimal","all","split","dual_live"):
            t, counts = table(name), Counter()
            put(t,5,5,-3,2)
            m = lookup(t,(1,3,5,6),())
            self.assertIsNone(t.prepare_training(m,counts))
            put(t,5,3,2,0,pc=START+512)
            put(t,5,5,-3,2)
            update(t,m,1,True,counts)
            self.assertEqual(value(t),(5,-3,2))
            self.assertEqual(counts["tage_training_suppressed_provider_updates"],1)
            self.assertIsNone(t.recent)

    def test_latest_victim(self):
        for name in ("register","minimal","split"):
            t, counts = table(name), Counter()
            m = lookup(t,(1,3),())
            first = m["allocation"]
            put(t,first,1,-2,3,pc=START+512)
            update(t,m,1,True,counts)
            self.assertEqual(value(t,first),(1,-2,3))
            self.assertEqual(sum(t.valid),1 if name=="split" else 2)

    def test_recomputed_provider(self):
        t, counts = table("reselect"), Counter()
        put(t,0,1,1)
        m = lookup(t,(1,3),())
        put(t,5,3,3)
        update(t,m,1,True,counts,{1:(False,None),3:(False,None)})
        self.assertEqual(counts["live_changed_provider"],1)
        self.assertEqual(value(t),(3,2,0))
        self.assertEqual(value(t,0),(1,1,0))

    def test_live_old_read_and_delayed_saturation(self):
        rng = Random(512)
        for name in ("register","minimal","all","split"):
            t, counts = table(name), Counter()
            for _ in range(120):
                c, u = rng.randrange(-4,4), rng.randrange(4)
                put(t,5,3,c,u)
                # Two old-data copies, then a masked U clear on the same row.
                first, second = [lookup(t,(1,3),() if c>=0 else (1,)) for _ in range(2)]
                t._tagged_write(TaggedWrite(5,0,0,useful_mask=1),counts)
                t.age(2,counts)
                for incoming in (first,second):
                    self.assertEqual(incoming["saved"][5],(SlotTag(START//4>>7,3),c,u))
                    update(t,incoming,3,c>=0,counts)
                expected = min(3,c+2) if c>=0 else max(-4,c-2)
                self.assertEqual(value(t),(3,expected,min(3,(u & 2)+2)))

    def test_replay_equivalence(self):
        for case in ("Y","AF","AH","AE","AD"):
            result = []
            for name in ("ideal","register","minimal"):
                counts = replay(design(name,0)[1]["config"],case,delay=8)
                result.append(counts)
                self.assertFalse(counts["tage_training_incorrect_provider_writes"])
            self.assertEqual(result[0],result[1])
            self.assertEqual(result[1],result[2])

    def test_differing_histories_learn_exceptions(self):
        hits = []
        for name in ("edge","dual"):
            log = []
            counts = replay(design(name,0)[1]["config"],"AF",log=log)
            hits.append(counts["miss"])
            self.assertTrue(all(r["addresses"][0] == log[0]["addresses"][0] for r in log))
            self.assertNotEqual(log[0]["addresses"][1],log[1]["addresses"][1])
        self.assertEqual(hits,[64,3])
