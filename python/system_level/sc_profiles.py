"""Opt-in SC variants, resolved through the normal LEN5 profile parser."""
from . import native_study as native
from .config import configure, variant_config
from .predictor_hardware import hardware_estimate
from .profiles import merge

# Reference: four signed direction-conditioned GEHL tables, tagged hits only.
REF = dict(history=[0,4,10,16], rows=64, bits=5, prior=8, gate=6, train=69, partition="sign",scope="tag")
COMMON = dict(history=[0,4,12,28], rows=32, bits=4, prior=3, gate=4, train=26)
SKEW = dict(COMMON,history=[4,12,24,36],rows=64,index="skew")
DUEL = dict(history=native.HISTORY,rows=native.DEPTH,banks=list(range(6)),index="bank",
            bits=3,unit="duel",prior=3,gate=5,train=16,integrate="tag")
CORRECTORS = {
    "duel": DUEL,
    "reliable": dict(DUEL, mode="error"),
    "swap": dict(DUEL, unit="base"),
    "unbiased": dict(DUEL, prior=1,gate=1,train=10),
    "dispute": dict(DUEL,bits=2,gate=3,prior=2,train=8),
    "induel": dict(unit="duel",bits=3,history=native.HISTORY,rows=native.DEPTH,index="skew",
                   prior=3,gate=5,train=16),
    "tailduel": dict(DUEL,history=[8,16,32,64],rows=[256,256,128,128],banks=[2,3,4,5]),
    "taglane": dict(DUEL,unit="lanes",bits=2,gate=3,prior=2,train=8),
    "altlane": dict(history=native.HISTORY,rows=native.DEPTH,index="skew",bits=2,gate=3,prior=2,train=8),
    "tagpair": dict(DUEL,unit="lanes",history=[32,64],rows=[128,128],banks=[4,5],
                    bits=2,prior=1,gate=1,train=6),
    "taglow": dict(DUEL,unit="lanes",history=[2,4,8,16],rows=[128,128,256,256],banks=[0,1,2,3],
                   bits=2,prior=2,gate=3,train=8),
    "taghigh": dict(DUEL,unit="lanes",history=[8,16,32,64],rows=[256,256,128,128],banks=[2,3,4,5],
                    bits=2,prior=2,gate=3,train=8),
    "taglight": dict(DUEL,unit="lanes",history=[2,4,32,64],rows=[128]*4,banks=[0,1,4,5],
                     bits=2,prior=2,gate=3,train=8),
    "tagmid": dict(DUEL,unit="lanes",history=[8,16],rows=[256,256],banks=[2,3],
                   bits=2,prior=1,gate=1,train=6),
    "tagwide": dict(DUEL,unit="lanes",bits=3,gate=4,prior=3,train=16),
    "skewwide": dict(history=native.HISTORY,rows=native.DEPTH,index="skew",bits=3,gate=4,prior=3,train=16),
    "shallow": dict(history=native.HISTORY,rows=64,index="skew",bits=3,gate=4,prior=3,train=16),
    "flat": dict(history=native.HISTORY,rows=128,index="skew",bits=3,gate=4,prior=3,train=16),
    # Return W2 correction capacity to tags at fixed 50,688 direction bits.
    "trim": dict(history=native.HISTORY,rows=[32,64,128,256,128,128],index="skew",bits=2,gate=3,prior=2,train=8),
    "trimtail": dict(history=native.HISTORY,rows=[32,32,64,64,128,128],index="skew",bits=2,gate=3,prior=2,train=8),
    "dense": dict(history=native.HISTORY,rows=256,index="skew",bits=3,gate=4,prior=3,train=16),
    "unfold": dict(history=[4,8,12,20,32,56],rows=native.DEPTH,index="skew",bits=3,gate=4,prior=3,train=16),
    "costpair": dict(index="skew",history=[32,64],rows=128,bits=2,prior=1,gate=1,train=6),
    "tinypair": dict(DUEL,history=[8,16,32,64],banks=[2,3,4,5],rows=[8,16,16,32]),
    "tinyfour": dict(DUEL,history=[8,16,32,64],banks=[2,3,4,5],rows=[8,16,16,64],bits=2,gate=2,prior=1,train=6),
    "ref": REF,
    "any": dict(REF,scope="all"),
    "gehl": COMMON,
    "adapt": dict(COMMON,adaptive=True),
    "weak": dict(COMMON,max_conf=2),
    "resid": dict(COMMON,mode="error",partition="sign"),
    "long": SKEW,
    "medium": dict(SKEW,max_conf=2),
    "contest": dict(REF,scope="disagree",max_conf=2),
    "contest24": dict(REF,scope="disagree",max_conf=2,gate=24),
    "margin": dict(REF,gate=14),
    "trust": dict(REF,gate=32),
    "limit": dict(REF,max_conf=2),
    "protect": dict(REF,protect="biased"),
    "multi": dict(REF,protect="multi"),
    "consensus": dict(REF,protect="consensus"),
    "advance": dict(REF,scope="advance"),
    "suppress": dict(REF,scope="winner"),
    "start": dict(REF,index="start"),
    "widefold": dict(REF,history=[4,12,24,36],index="skew"),
    "local": dict(REF,history=[0,4,10,16],local=dict(rows=32,tables=[1,2,3])),
    "blend": dict(REF,history=[4,12,8,16],local=dict(rows=32,tables=[2,3])),
    "blend2": dict(REF,history=[6,16,8,16],local=dict(rows=64,tables=[2,3]),index="skew",gate=10),
    "addlocal": dict(REF,history=[0,4,10,16,8,16],local=dict(rows=32,tables=[4,5]),gate=12),
    "litesc": dict(SKEW,history=[4,16,6,12],local=dict(rows=32,tables=[2,3]),max_conf=1,gate=8),
    "indep": dict(REF,history=[0,4,10,16],index="skew"),
    "big": dict(REF,rows=128),
    "bigger": dict(REF,rows=256),
    "bimword": dict(rows=256,bits=2,history=[0],index="bim",integrate="bim",mode="error",prior=1,gate=1,train=6),
    "bimdir": dict(rows=256,bits=2,history=[0],index="bim",integrate="bim",prior=1,gate=1,train=6),
    "bimbias": dict(rows=256,bits=4,history=[0],index="bim",integrate="bim",prior=2,gate=3,train=16),
    "bimtiny": dict(rows=32,bits=2,history=[0],index="bim",integrate="bim",prior=1,gate=1,train=6),
    "target": dict(SKEW,max_conf=1),
    "safe": dict(SKEW,max_conf=1,gate=8),
    "open": dict(SKEW,max_conf=1,gate=0),
    "hit": dict(SKEW,max_conf=1,scope="tag"),
    "nobias": dict(SKEW,history=[12,24,32,48],max_conf=1),
    "slow": dict(SKEW,train=8,max_conf=1),
    "deep": dict(SKEW,bits=6,train=60,max_conf=1),
    "xor": dict(SKEW,index="fold",max_conf=1),
    "compact": dict(SKEW,rows=32,bits=3,max_conf=1),
    "few": dict(SKEW,history=[12,28],rows=32,bits=4,max_conf=1),
    "cap3": dict(SKEW,history=[12,28],rows=32,bits=3,gate=3,prior=2,train=11,max_conf=1),
    "cap4": dict(SKEW,history=[8,16,32],rows=32,bits=3,gate=4,prior=2,train=16,max_conf=2),
    "mini": dict(REF,history=[4,12],rows=32,bits=2,gate=2,prior=1,train=6,max_conf=2),
    "disagree": dict(SKEW,scope="disagree",max_conf=1),
    "smallref": dict(REF,rows=16,bits=4,prior=3,gate=4,train=26),
    "cautious": dict(COMMON,max_conf=1),
    "simple": dict(COMMON,history=[0,4],rows=32,bits=4,max_conf=1),
    "error": dict(SKEW,mode="error",max_conf=1),
    "precise": dict(SKEW,mode="error",max_conf=1,partition="sign"),
    "coarse": dict(SKEW,history=[0,8,16,32],max_conf=1),
    "wide": dict(SKEW,rows=128,max_conf=1),
    "high": dict(SKEW,rows=256,max_conf=1),
    "micro": dict(SKEW,rows=8,history=[12,36],bits=3,prior=2,gate=3,train=10,max_conf=2),
    "nano": dict(SKEW,rows=8,history=[12,36],bits=2,prior=1,gate=2,train=5,max_conf=2),
    "duo": dict(SKEW,rows=16,history=[12,36],bits=3,prior=2,gate=3,train=10,max_conf=2),
    "quarter": dict(SKEW,rows=16,history=[4,12,32],bits=3,partition="sign",prior=2,gate=4,train=16,max_conf=2),
    "equal": dict(SKEW,rows=32,history=[4,12,32],bits=3,partition="sign",prior=2,gate=4,train=16,max_conf=2),
    "stripe3": dict(SKEW,lanes=2,rows=32,bits=3,partition="sign",prior=2,gate=4,train=16,max_conf=2),
    "stripe4": dict(SKEW,lanes=2,rows=64,history=[4,12,32],bits=3,partition="sign",prior=2,gate=4,train=16,max_conf=2),
    "stripe8": dict(SKEW,lanes=4,rows=64,history=[4,12,32],bits=3,partition="sign",prior=2,gate=4,train=16,max_conf=2),
    "halve": dict(SKEW,lanes=4,rows=128,max_conf=1,gate=8),
    "stripetag": dict(DUEL,unit="lanes",lanes=2,bits=2,gate=3,prior=2,train=8),
    "stripeseparate": dict(history=native.HISTORY,rows=native.DEPTH,index="skew",lanes=2,bits=2,gate=3,prior=2,train=8),
    "signduo": dict(SKEW,history=[8,24],rows=16,bits=3,partition="sign",prior=2,gate=4,train=10,max_conf=2),
    "stripesmall": dict(SKEW,history=[8,24],rows=16,lanes=4,bits=2,prior=1,gate=2,train=5,max_conf=2),
    "micro6": dict(SKEW,history=native.HISTORY,rows=[16,16,32,32,64,64],lanes=2,bits=2,prior=2,gate=3,train=8),
    "segments": dict(SKEW,history=[8]*4,offsets=[0,8,16,24],max_conf=1,gate=8),
    "slices": dict(SKEW,history=[5,10,12,12],offsets=[0,2,9,20],max_conf=1,gate=8),
    "comb": dict(REF,history=[4,8,10,12],offsets=[0,2,8,17],index="skew"),
    "votes": dict(mode="votes",gate=2,prior=1),
    "project": dict(mode="untagged",gate=1,prior=1,max_conf=1),
    "partial": dict(mode="partial",gate=0,prior=1,max_conf=1),
    "appeal": dict(mode="alternate",gate=0,max_conf=2,scope="tag"),
    "duelalt": dict(mode="alternate",gate=0,max_conf=2,unit="duel"),
    "stat": dict(mode="votes",gate=4,prior=2,max_conf=1,scope="tag"),
    "mixed": dict(COMMON, integrate="votes"),
    "base": dict(COMMON,scope="base"),
    "closed": dict(COMMON,suffix="closed"),
}
SWITCHES = {
    "strict":dict(training=dict(visibility="strict")),
    "gaps":dict(experiment=dict(gaps=True)),
    "context":dict(training=dict(visibility="context")),
    "fast":dict(l1=dict(training="fast_nt")),
    "guard":dict(l1=dict(training="guard")),
    "asym":dict(l0=dict(training="fast_nt"),l1=dict(training="guard")),
    "fast0":dict(l0=dict(training="fast_nt")),
    "xs0":dict(l0=dict(training="xs")),
    "xs1":dict(l1=dict(training="xs")),
    "strong0":dict(l0=dict(training="dominant")),
    "immediate0":dict(l0=dict(training="invalidate")),
    "plru0":dict(l0=dict(replacement="plru")),
    "plru1":dict(l1=dict(replacement="plru")),
    "hash1":dict(l1=dict(replacement="hash")),
    "score1":dict(l1=dict(training="guard",replacement="score")),
    "late":dict(corrector=dict(extra_cycle=1)),
    "qualified":dict(corrector=dict(extra_cycle=1,early_bypass=True)),
    "pipe":dict(corrector=dict(extra_cycle=1,pipeline="raw")),
    "piped":dict(corrector=dict(extra_cycle=1,pipeline="raw",early_bypass=True)),
    "stale":dict(corrector=dict(extra_cycle=1,pipeline="stale")),
    "held":dict(corrector=dict(mode="votes",gate=255,prior=1,extra_cycle=1)),
    "ring":dict(corrector=dict(reindex=True)),
    "rf":dict(corrector=dict(storage="rf")),
    "openmargin":dict(corrector=dict(gate=0)),
    "reached":dict(corrector=dict(learn="eligible")),
    "errors":dict(corrector=dict(learn="error")),
    "mistake":dict(corrector=dict(learn="wrong")),
    "autogate":dict(corrector=dict(adaptive=True)),
    "trust0":dict(corrector=dict(trust=0)),
    "trust3":dict(corrector=dict(trust=3)),
    "trust1":dict(corrector=dict(trust=1)),
    "source":dict(corrector=dict(trust=0,calibration="bank")),
    "choice":dict(corrector=dict(trust=0,calibration="choice")),
    "sense":dict(corrector=dict(trust=0,calibration="direction")),
    "response":dict(corrector=dict(trust=0,calibration="response")),
    "u1":dict(corrector=dict(protect_u=1)),
    "u2":dict(corrector=dict(protect_u=2)),
    "deepfifo":dict(corrector=dict(forward=8)),
    "nofifo":dict(corrector=dict(forward=0)),
    "highmargin":dict(corrector=dict(gate=16)),
    "half":dict(corrector=dict(prior=4)),
    "gate8":dict(corrector=dict(gate=8)),
    "gate5":dict(corrector=dict(gate=5)),
    "gate7":dict(corrector=dict(gate=7)),
    "train4":dict(corrector=dict(train=4)),
    "train12":dict(corrector=dict(train=12)),
    "train24":dict(corrector=dict(train=24)),
    "muted":dict(corrector=dict(gate=255)),
    "ntonly":dict(corrector=dict(scope="advance")),
    "tonly":dict(corrector=dict(scope="winner")),
    "baseonly":dict(corrector=dict(scope="base")),
    "agreement":dict(corrector=dict(protect="consensus")),
    "weak2":dict(corrector=dict(max_conf=2)),
    "disputed":dict(corrector=dict(scope="disagree")),
    "solo":dict(corrector=dict(solitary=True)),
    "clash":dict(corrector=dict(require_disagreement=True)),
    "ntguard":dict(corrector=dict(guard_early=True)),
    "difference":dict(corrector=dict(mode="error")),
    "tag":dict(corrector=dict(scope="tag")),
    "h16":dict(corrector=dict(scope="short")),
    "h8to16":dict(corrector=dict(scope="middle")),
    "h32":dict(corrector=dict(scope="notlast")),
    "standalone":dict(corrector=dict(integrate="none")),
    "parallel":dict(corrector=dict(integrate="votes")),
    "fixedlane":dict(corrector=dict(stripe=False)),
    "justweak":dict(corrector=dict(max_conf=1)),
    "onevote":dict(corrector=dict(lanes=1)),
    "paired":dict(corrector=dict(lanes=2)),
    "halfwidth":dict(corrector=dict(lanes=4)),
    "plainwide":dict(corrector=dict(bits=3)),
    "w2":dict(corrector=dict(bits=2)),
    "train8":dict(corrector=dict(train=8)),
    "scatter":dict(corrector=dict(index="scatter")),
    "w4":dict(corrector=dict(bits=4)),
    "w5":dict(corrector=dict(bits=5)),
    "train32":dict(corrector=dict(train=32)),
    "signed":dict(corrector=dict(partition="sign")),
    "align":dict(corrector=dict(normalize=3)),
    "align7":dict(corrector=dict(normalize=7)),
    "pure":dict(corrector=dict(residual_free=True)),
}


def options(name):
    raw,choices=native.options()
    parent,*changes=name.split("__")
    profile=dict(choices[parent],name=name)
    for change in changes:
        option=dict(corrector=CORRECTORS[change]) if change in CORRECTORS else SWITCHES[change]
        profile=merge(profile,dict(predictor={k:v for k,v in option.items() if k not in ("l0","l1","sets","bim")},
                                   **{k:v for k,v in option.items() if k in ("l0","l1","sets","bim")}))
    raw["branch_prediction"]["profiles"]=[profile]
    return raw,parent


def design(name,seed=42):
    raw,parent=options(name)
    raw["simulation"]["warmup_instructions"]=0
    cfg=configure(raw)
    arch,=cfg["architectures"]["enabled"]
    assert arch.startswith("basic_block_ooo_commit@")
    d=variant_config(cfg,arch)
    d["frontend"].pop("variants")
    tags=(d["frontend"]["tage"]["experiment"] or {}).get("tags")
    geometry=native.verify(d,"small_tags" if tags else parent)
    if tags and not parent.startswith("small"):
        assert geometry==[native.DEPTH,native.HISTORY,tags]
        assert d["frontend"]["bim"]["entries"]==2048
    for config in (cfg,d):
        config["simulation"]["seed"]=seed
        config["analysis"]["seeds"]=[seed]
    hw=hardware_estimate(d)
    layout=hw["layouts"]["selected"]
    bits=sum(m["array_bits"] for k,m in layout["memories"].items() if m["group"]=="direction"
             and (m["sram"] or k.endswith("_live") or k in ("bim","bim_hysteresis","sc_adapter","sc_trust")))
    group="C" if tags or parent.startswith("small") else "A" if parent=="full" else "B"
    return cfg,dict(config=d,arch=arch,geometry=geometry,btq=hw["btq"],layout=layout,bits=bits,
                    total=layout["total_bits"],family=group)

# Shared changes are named separately so that U and SC can be crossed independently.
for policy in ("raw","exact","common","first","bounds","policy","sustain"):
    SWITCHES["u"+policy]=dict(experiment=dict(u=policy))
for support in ("tail","consensus","quorum","deep"):
    SWITCHES["back"+support]=dict(corrector=dict(support=support))
for discount in ("dissent","lowu","bound","loose","terminal"):
    SWITCHES["cut"+discount]=dict(corrector=dict(discount=discount))
for function in ("independent","upper","rotate"):
    SWITCHES["h"+function]=dict(experiment=dict(hash=function))
SWITCHES["skip"]=dict(experiment=dict(clears=False))
for policy in ("bounds","suffix","alt","first","firstbound","isolate","noinstall"):
    SWITCHES["live"+policy]=dict(experiment=dict(live=policy))

for name, rows, entries in (
        ("m3",   [8,8,16,16,16,32], 256),
        ("m3sc", [4,4,8,16,16,32], 256),
        ("m4",   [4,4,16,16,32,64], 512),
        ("m4sc", [4,8,8,16,16,64], 512),
        ("raw4", [16,16,32,32,32,64], 512),
        ("tail3",[4,4,8,8,8,64], 256),
        ("tail4",[4,4,8,8,16,128], 64),
        ("equal3",[16]*6, 256),
        ("equal4",[16,16,32,32,32,32], 256),
        ("balanced4",[8,16,32,32,32,32], 256),
        ("balanced3",[8,8,16,16,32,16], 256),
        ("bridge",[32,32,64,64,128,128], 1024),
        ("midway",[64,64,128,128,128,128], 1024)):
    SWITCHES[name]=dict(sets=rows,bim=dict(entries=entries))
SWITCHES["independent"]=dict(hysteresis=1)
SWITCHES["plus4"]=dict(ways=[1,1,1,1,2,1])
SWITCHES["plus5"]=dict(ways=[1,1,1,1,1,2])
SWITCHES["plus3"]=dict(ways=[1,1,1,2,1,1])
SWITCHES["plus2"]=dict(ways=[1,1,2,1,1,1])
SWITCHES["front4"]=dict(ways=[2,2,2,2,1,1])
SWITCHES["center"]=dict(ways=[1,1,2,2,1,1])
SWITCHES["ways3tail"]=dict(ways=[1,1,1,1,3,3])
SWITCHES["ways3"]=dict(ways=[3,3,3,3,3,3])
SWITCHES["ways23"]=dict(ways=[2,2,2,2,3,3])
SWITCHES["ways133"]=dict(ways=[1,1,1,3,3,3])
SWITCHES["ways233"]=dict(ways=[2,2,2,3,3,3])
SWITCHES["ways223"]=dict(ways=[2,2,3,3,3,3])
SWITCHES["ways24"]=dict(ways=[2,2,2,2,4,4])
SWITCHES["ways14"]=dict(ways=[1,1,1,1,4,4])
SWITCHES["ways124"]=dict(ways=[1,1,1,2,4,4])
SWITCHES["ways1224"]=dict(ways=[1,1,2,2,4,4])
SWITCHES["ways234"]=dict(ways=[2,2,2,3,4,4])
SWITCHES["ways134"]=dict(ways=[1,1,1,3,4,4])
SWITCHES["tailmix"]=dict(ways=[1,2,2,3,4,4])
SWITCHES["midmix"]=dict(ways=[1,1,3,3,3,4])
SWITCHES["ways34"]=dict(ways=[3,3,3,3,4,4])
for mode in ("tag","error","both","idle","wait"):
    SWITCHES["read"+mode]=dict(experiment=dict(reread=mode))
for mode in ("deep","except","confirmed","rescue"):
    SWITCHES["fork"+mode]=dict(experiment=dict(fork=mode))
for mode in ("always","tail","new"):
    SWITCHES["spare"+mode]=dict(experiment=dict(rescue=mode))
for mode in ("empty","weak","fixed","skip3","avoid"):
    SWITCHES["admit"+mode]=dict(experiment=dict(admit=mode))
for mode in ("spread","stride","swizzle","deep"):
    SWITCHES["ix"+mode]=dict(experiment=dict(index=mode))
for mode in ("pointer","lfsr","pc","slot","tag","rank"):
    SWITCHES["evict"+mode]=dict(experiment=dict(victim=mode))
SWITCHES.update(probation=dict(experiment=dict(probation=True)),reset=dict(experiment=dict(retarget_u=True)),
                pressure=dict(experiment=dict(pressure=True)),weakest=dict(victim="weak"),
                extra1=dict(experiment=dict(tags=[7,7,8,9,9,9])),
                extra2=dict(experiment=dict(tags=[7,7,8,10,9,9])),
                extratail=dict(experiment=dict(tags=[7,7,8,8,11,11])),
                shorttag=dict(experiment=dict(tags=[5,5,6,6,7,7])))


def export(path, names):
    """Emit opt-in profiles only if they resolve to the tested standalone machines."""
    import yaml
    from pathlib import Path
    from .config import load_config
    path = Path(path)
    if not names or len(names)!=len(set(names)):
        raise ValueError("choose distinct profiles")
    raw = options(names[0])[0]
    raw["branch_prediction"]["profiles"] = [options(p)[0]["branch_prediction"]["profiles"][0] for p in names]
    # Include the memory timing distributions explicitly even when they match simulator defaults.
    resolved = design(names[0])[0]
    for section in ("memory","branch"):
        raw[section] = resolved[section]
    data = ("# Opt-in LEN5 predictor comparison. No default profile changes.\n"
            "# sc_study supplies the cached input and warm/timed boundaries per workload.\n"
            + yaml.safe_dump(raw,sort_keys=False,allow_unicode=True,default_flow_style=None,width=105))
    staged = path.with_suffix(".part.yaml")
    staged.write_text(data)
    config = load_config(staged)
    assert len(config["architectures"]["enabled"])==len(names)
    for name in names:
        s = design(name)[1]
        actual = variant_config(config,s["arch"])
        for key in ("execution","basic_block","memory","branch","smt"):
            assert actual[key]==s["config"][key], (name,key)
        actual["frontend"].pop("variants")
        assert actual["frontend"]==s["config"]["frontend"],name
        assert hardware_estimate(actual)["layouts"]["selected"]==s["layout"],name
    staged.replace(path)


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export",required=True)
    parser.add_argument("profiles",nargs="+")
    args=parser.parse_args()
    export(args.export,args.profiles)

