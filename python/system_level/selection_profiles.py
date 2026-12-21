"""Small, named changes applied by the SC profile compiler only in selection studies."""
from .sc_profiles import CORRECTORS, SWITCHES
from .selection_rules import CONTEXT_ROWS

BASE = dict(bits=3, rows=64, history=[0,4,16], storage="rf", index="start")
CORRECTORS.update(
    pick=dict(BASE,selector={}),
    pcpa=dict(BASE,history=[0],selector=dict(mode="tournament")),
    histpa=dict(BASE,selector=dict(mode="tournament")),
    pc4=dict(BASE,history=[0],selector={}),
    sharedpa=dict(BASE,history=[0],rows=2,selector=dict(mode="tournament",context="strength")),
    fused=dict(BASE,history=[4,16],rows=32,selector=dict(context="pattern")),
    joined=dict(bits=3,history=[32,64],rows=128,banks=[4,5],index="bank",integrate="tag",selector={}),
    freshkey=dict(bits=3,history=[32,64],rows=128,index="skew",selector={}),
    first1=dict(history=[0,4,16,32],rows=128,bits=3,index="skew",first_lanes=1,lanes=1,stripe=False,prior=3,gate=4,train=16),
    first2=dict(history=[0,4,16,32],rows=128,bits=3,index="skew",first_lanes=2,lanes=2,stripe=False,prior=3,gate=4,train=16),
    all8=dict(history=[0,4,16,32],rows=128,bits=3,index="skew",prior=3,gate=4,train=16))
for k,opts in {
        "sram":dict(storage="snapshot"), "longer":dict(history=[4,16,32,64]), "deepkey":dict(history=[16,32,64]),
        "pcfold":dict(index="skew"), "shortkey":dict(history=[0,4]), "lastkey":dict(history=[64]),
        "w3":dict(bits=3), **{"n"+str(n):dict(rows=n) for n in (4,8,16,32,64,128,256)}}.items():
    SWITCHES[k]=dict(corrector=opts)
for k,opts in {
        **{"ctx"+c:dict(context=c) for c in CONTEXT_ROWS},
        **{"sel"+m:dict(mode=m) for m in ("pa","pf","pab","pabf","relative","cascade","veto","fixed","tournament")},
        **{"prior"+m:dict(prior=m) for m in ("p","symmetric","u","pu","coarse","veto",
                                           "owner","both","strong","scope","weak")},
        **{"learn"+m:dict(rule=m) for m in ("pair","margin","top","veto")},
        **{"keep"+m:dict(bypass=m) for m in ("strong","positive","weak","unanimous","new","protected")},
        **{"lead"+str(n):dict(gate=n) for n in (1,2,3,4,5,6,8)},
        **{"teach"+str(n):dict(train=n) for n in (0,1,3,4,6)},
        "supply":dict(confidence="supplier"),"fragile":dict(confidence="weakest"),
        "onlyfull":dict(complete=True),"best":dict(credit="best"),"one":dict(credit="first"),
        "halfprior":dict(scale=1),"gap":dict(margin="gap"),"confmargin":dict(margin="confidence"),
        "shorter":dict(alternate="raw"),"decisive":dict(alternate="decisive"),"expose":dict(alternate="suffix"),
        "shadow":dict(shadow=True),"autoteach":dict(adaptive=True)}.items():
    SWITCHES[k]=dict(corrector=dict(selector=opts))
for k in ("tag","base","minority","contest"):
    SWITCHES["keep"+k]=dict(corrector=dict(selector=dict(bypass=k)))
for k in ("first","next","both","unoffered","consensus","fill"):
    SWITCHES["gen"+k]=dict(corrector=dict(selector=dict(generate=k)))
SWITCHES["stablealt"]=dict(corrector=dict(selector=dict(alternate="stable")))
for k in ("bank","primary","pattern","order"):
    SWITCHES["cal"+k]=dict(corrector=dict(selector=dict(calibrate=k)))
for k in ("decisive","verified","front"):
    SWITCHES["u"+k]=dict(experiment=dict(u=k))
for k in ("weak","both","supply","rescue","conflict"):
    SWITCHES["second"+k]=dict(train_alternate=True,training=dict(footprint="full"),experiment=dict(second=k))
for k in ("final","damage","complete"):
    SWITCHES["admit"+k]=dict(experiment=dict(feedback=k))
SWITCHES["allguards"]=dict(training=dict(footprint="full"))
SWITCHES["second"]=dict(train_alternate=True,training=dict(footprint="full"))
SWITCHES["nomergegrow"]=dict(sequence=dict(deepen=False))
SWITCHES["protectowner"]=dict(training=dict(exception="protect"))
SWITCHES["forkfree"]=dict(sequence=dict(deepen=False),training=dict(exception="free"))
SWITCHES["snoop"]=dict(corrector=dict(snoop=True))
SWITCHES["deadstart"]=dict(corrector=dict(disputed_only=True))
SWITCHES["bootstrap"]=dict(corrector=dict(disputed_only=True,train_tie=True))
for k,v in dict(lead6=(1,128),lead2x=(2,64),lead8x=(8,16)).items():
    lanes,depth=v
    CORRECTORS[k+"sc"]=dict(history=[2,4,8,16,32,64],rows=depth,bits=3,index="skew",prior=3,gate=4,train=16,
                              **(dict(first_lanes=lanes,lanes=lanes,stripe=False) if lanes!=8 else {}))
for k,v in dict(jump4=4,jump6=6,jump10=10,jump14=14,jump2=2).items():
    SWITCHES[k]=dict(corrector=dict(gate=v))
for k in (4,8,10,14):
    SWITCHES["hold"+str(k)]=dict(corrector=dict(gate_taken=k))
for k in ("exit","dispute","weak","absent","rare"):
    SWITCHES["at"+k]=dict(corrector=dict(pivot=k))
SWITCHES["byword"]=dict(corrector=dict(index="start"))
for lanes,history in ((1,[0,2,4,8,12,16,32,64]),(2,[4,8,16,64])):
    CORRECTORS["mix"+str(lanes)]=dict(history=history,lanes=lanes,stripe=False,rows=128,
                                       bits=3,index="skew",prior=3,gate=4,train=16)
SWITCHES["walsh"]=dict(corrector=dict(walsh=True))
SWITCHES["ballot2"]=dict(corrector=dict(count_signs=True,bits=2,prior=1,gate=0,train=3))
SWITCHES["sum2"]=dict(corrector=dict(bits=2,prior=2,gate=2,train=8))
SWITCHES["smallbias"]=dict(corrector=dict(rows=[16,32,32,32]))
SWITCHES["h16room"]=dict(corrector=dict(rows=[128,128,128,256,128,128]))
SWITCHES["predeep"]=dict(corrector=dict(qualifier="deep",support="deep"))
SWITCHES["cut1"]=dict(corrector=dict(gate=1))
SWITCHES["latecapacity"]=dict(corrector=dict(rows=[64,128,128,128]))
SWITCHES["slim"]=dict(corrector=dict(rows=[64,32,64]))
SWITCHES["quickweak"]=dict(corrector=dict(selector=dict(early_weak=True)))
SWITCHES["pack40"]=dict(corrector=dict(selector=dict(pack_stage=True)))
for k in ("high","full"):
    SWITCHES["quick"+k]=dict(corrector=dict(selector=dict(early_weak=True,early_scores=k)))
for k in ("all","deep"):
    SWITCHES["nonneg"+k]=dict(corrector=dict(selector=dict(reject_negative=k)))
SWITCHES["nolosers"]=dict(corrector=dict(selector=dict(skip_all_wrong=True)))
SWITCHES["issued"]=dict(corrector=dict(selector=dict(issued_loss=True)))
SWITCHES["pivotnt"]=dict(corrector=dict(selector=dict(live_pivot=True)))
for kind in ("prefix","chosen"):
    SWITCHES["pivot"+kind]=dict(corrector=dict(selector=dict(live_pivot=kind)))
for k in ("row","field","late"):
    SWITCHES["mix"+k]=dict(corrector=dict(selector=dict(residue=k)))
for kind in ("route","all","except","pair","sign","bound"):
    SWITCHES["pre"+kind]=dict(corrector=dict(qualifier=kind))
for scope in ("pf","paf","pbf","pabf","open"):
    SWITCHES["offer"+scope]=dict(corrector=dict(nominate=scope))
SWITCHES["guardC"]=dict(corrector=dict(max_conf=3))
SWITCHES["guardB"]=dict(corrector=dict(scope="tag"))
SWITCHES["guardA"]=dict(corrector=dict(scope="disagree"))
SWITCHES["cut"]=dict(corrector=dict(selector=dict(rule="cut")))
SWITCHES["branch"]=dict(corrector=dict(selector=dict(rule="dispute")))
SWITCHES["hybrid"]=dict(corrector=dict(selector=dict(rule="hybrid")))
SWITCHES["shield"]=dict(corrector=dict(selector=dict(shield=True)))
SWITCHES["calcut"]=dict(corrector=dict(selector=dict(penalize_cut=True)))
SWITCHES["discriminant"]=dict(corrector=dict(selector=dict(mode="veto",rule="direction")))
for n in (4,8):
    CORRECTORS["fusion"+str(n)]=dict(BASE,rows=256//n,
        selector=dict(mode="veto",rule="direction",columns=n))
SWITCHES["calquality"]=dict(corrector=dict(selector=dict(calibrate="up")))
SWITCHES["origlive"]=dict(training=dict(footprint="full",visibility="minimal"))
SWITCHES["liveends"]=dict(experiment=dict(live="ends"))
SWITCHES["byrank"]=dict(corrector=dict(selector=dict(coordinate="rank")))
SWITCHES["pivotq"]=dict(corrector=dict(selector=dict(qualify="pivot")))
SWITCHES["sourceq"]=dict(corrector=dict(selector=dict(qualify="effective")))
SWITCHES["third4"]=dict(ways=[1,1,1,1,3,2])
SWITCHES["third5"]=dict(ways=[1,1,1,1,2,3])
for k in ("short","folded","tail","mid","chron","phase"):
    SWITCHES["skip"+k]=dict(experiment=dict(skip_mask=k))
for k in ("firm","firm_t","firm_nt"):
    SWITCHES[k.replace("_","")]=dict(training=dict(initial=k))
for k in ("earned","switch","shield","split","rare","release","releaseall"):
    SWITCHES["c"+k]=dict(experiment=dict(confidence=k))
SWITCHES["priordefer"]=dict(corrector=dict(selector=dict(prior="defer")))
for first in (4,5):
    SWITCHES["keepfrom"+str(first)]=dict(corrector=dict(selector=dict(guard_from=first)))
    SWITCHES["admitfrom"+str(first)]=dict(experiment=dict(admission_depth=first))
    SWITCHES["grantfrom"+str(first)]=dict(experiment=dict(initial_u_from=first))
for name in ("weak","new","advance","retire","nohigh","unproven","consent","positive","toward","qzero","uzero",
             "reserve","endorsed","either","cover","coverall"):
    SWITCHES["on"+name]=dict(corrector=dict(selector=dict(filter=name)))
for k in (1,2,3,4,5,6):
    SWITCHES["min"+str(k)]=dict(corrector=dict(selector=dict(lead=k)))
# The H4 bank is smallest. The PC-only and H16 banks retain the extra depth.
for bits,depth in ((2,128),(4,64)):
    SWITCHES["fit"+str(bits)]=dict(corrector=dict(bits=bits,rows=[depth,depth//4,depth]))
