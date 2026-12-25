"""Names used by the opt-in study. Exported YAML contains fully expanded fields."""
from .sc_profiles import CORRECTORS, SWITCHES

CORRECTORS.update(
    mfixed=dict(minimal="fixed"),
    mpermit=dict(minimal="permit",history=[0],rows=1,bits=1),
    mslot=dict(minimal="lane",history=[0],rows=8,lanes=8,bits=2,guard="weak",prior=1,threshold=1),
    mex=dict(minimal="sparse",history=[4,16,32],rows=8,bits=3,guard="weak",prior=1,threshold=1),
    mcode=dict(minimal="split",history=[4,16,32],rows=16,bits=1,guard="weak",prior=0),
    mentry=dict(minimal="record",history=[16],rows=16,bits=1,guard="weak",prior=0),
    mlag=dict(minimal="vector",history=[0],rows=8,bits=3,lanes=8,guard="weak",prior=3,
              taps=[0,1,2,4,8,16,32,64],threshold=4,train=12),
    mcenter=dict(minimal="lane",history=[2,4,8,16,32,64],rows=64,bits=3,lanes=8,guard="all",
                 prior=3,threshold=4,train=16,policy="score",balanced=True),
    mbound6=dict(minimal="lane",history=[2,4,8,16,32,64],rows=64,bits=3,lanes=8,guard="all",
                 prior=3,threshold=4,train=16,policy="score",balanced=True,deep=True,bound=True,
                 extra_cycle=1,pipeline="raw",early_bypass=True),
)
for name,taps in dict(early=[0,1,2,3,4,5,6,7],far=[0,8,12,16,24,32,48,64],short=[0,1,2,4],
                      thin=[0,4,8,16],tiny=[0,1],bias=[0]).items():
    SWITCHES["mt"+name]=dict(corrector=dict(taps=taps))
for name in ("bound","balanced","deep","differential","parity","selective","route","backward","only_branch","aligned_start"):
    SWITCHES["m"+name]=dict(corrector={name:True})
for n in (2,4,8,16,32,64):
    SWITCHES["mr"+str(n)]=dict(corrector=dict(minimum_run=n))
for name in ("external","local","restart","other","far"):
    SWITCHES["mtarget"+name]=dict(corrector=dict(target_filter=name))
for low in (1,2):
    for group in (2,4,8):
        SWITCHES[f"mshare{low}{group}"]=dict(corrector=dict(shared_low=low,group=group))
SWITCHES["mshadow"]=dict(corrector=dict(shadow=True))
SWITCHES["mquiet"]=dict(corrector=dict(quiet=True))
SWITCHES["mlate"]=dict(corrector=dict(late_permit=True))
SWITCHES["myes"]=dict(corrector=dict(prior_allow=True))
SWITCHES["msole"]=dict(corrector=dict(solo_owner=True))
SWITCHES["mfirm"]=dict(corrector=dict(stable_bim=True))
for k in ("risk","q","u"):
    SWITCHES["mkey"+k]=dict(corrector=dict(approval_key=k))
for k in ("adaptive","early"):
    SWITCHES["m"+k]=dict(corrector=dict(qualify=k))
for k in ("pc","history","both"):
    SWITCHES["mx"+k]=dict(corrector=dict(permute=k))
for k in ("advance","unused","weak","blocked","popular","pass"):
    SWITCHES["ml"+k]=dict(corrector=dict(learn_pivot=k))
for k in ("edge","owner","strict","unanimous","positive","strong"):
    SWITCHES["ms"+k]=dict(corrector=dict(support_gate=k))
for name,bits,prior,threshold,train in (("mid",2,2,2,8),("high",2,2,4,12),("low",2,1,4,8),
                                      ("sign",1,1,0,8),("firm",1,1,2,8),("all",1,0,4,8)):
    SWITCHES["mq"+name]=dict(corrector=dict(bits=bits,prior=prior,threshold=threshold,train=train))
SWITCHES["mecho"]=dict(corrector=dict(action="echo"))
SWITCHES["mrep3"]=dict(corrector=dict(repeat=3))
SWITCHES["mrep4"]=dict(corrector=dict(repeat=4))
SWITCHES["mperiod"]=dict(corrector=dict(periods=[4,8,12,16]))
for key in ("bank","dispute","distance","direction","block","fold","stagger"):
    SWITCHES["mc"+key]=dict(corrector=dict(column=key))
SWITCHES["mstage"]=dict(corrector=dict(extra_cycle=1,pipeline="raw",early_bypass=True))
SWITCHES["mwait"]=dict(corrector=dict(extra_cycle=1,pipeline="raw"))
for field,names in {
    "guard":("all new shallow fresh zero deep adv veto medium strongb stable open short single negative positive "
             "two agree solo solont solot solid long covered base bound last flat uniform startbank fall relax "
             "rescind loose lone terminal interior run rail repeat folded shortflat weakflat wideflat relaxed outer duet "
             "h2 endrun step easy rise ripple vouch"),
    "action":"bim stop flip sum second",
    "policy":"direction always residue mistake wrong positive repair brake taboo score freeze",
    "index":"start fold scatter bim",
}.items():
    for value in names.split():
        SWITCHES["m"+field[0]+value]=dict(corrector={field:value})
for field,values in {
    "credit":(1,2), "probation":(0,1,2,3),
    "bits":(1,2,3,4), "lanes":(1,2,4,8), "threshold":(0,1,2,3,4,5,6,7,8), "prior":(0,1,2,3),
    "approve":(1,2,4,8,16), "approval_bits":(1,2,3,4),
    "ways":(2,), "tag":(1,2,3,4,5,6), "adders":(1,2), "insert":(1,2,3), "support":(2,3),
    "subbanks":(1,2,4,8), "ram_at":(32,64,128,256),
    "rows":(1,2,4,8,16,32,64,128,256), "train":(1,2,3,4,6,8,12,16,24,32),
}.items():
    for value in values:
        SWITCHES["m"+field+str(value)]=dict(corrector={field:value})
for name,h in dict(low=[0,4,16],mid=[8,16,32],top=[16,32,64],high=[32,64],pair=[4,16],
                   pc=[0],all=[2,4,8,16,32,64],wide=[4,8,16,32]).items():
    SWITCHES["mh"+name]=dict(corrector=dict(history=h))
for h in (2,4,8,16,32,64):
    SWITCHES["mh"+str(h)]=dict(corrector=dict(history=[h]))
# Vary one table at a time. These row counts belong to the corrector only.
for i in range(6):
    SWITCHES["mthin"+str(i)]=dict(corrector=dict(precision=[2 if j==i else 3 for j in range(6)]))
    SWITCHES["mplus"+str(i)]=dict(corrector=dict(rows=[256 if j==i else 128 for j in range(6)]))
    SWITCHES["mminus"+str(i)]=dict(corrector=dict(rows=[64 if j==i else 256 for j in range(6)]))
    SWITCHES["mdrop"+str(i)]=dict(corrector=dict(history=[2<<j for j in range(6) if j!=i]))
for k,r in dict(narrow=[64,128,128,256,128,128],tilt=[32,64,128,256,256,128],
                tail=[8,16,16,64,128,256],long=[16,32,32,64,256,256],last=[32,64,128,128,256,256],
                peak=[16,64,128,256,256,256],across=[128,128,128,256,256,256],
                cliff=[8,8,32,128,128,128],spine=[16,32,64,128,128,128],spike=[8,16,32,256,64,128],
                twice=[16,32,64,128,256,256],twins=[8,32,64,128,256,256],third=[32,32,64,256,128,256],
                tip=[8,16,32,128,128,256],cone=[8,16,32,128,256,128],arch=[8,16,32,256,128,128],
                halo=[8,16,64,128,128,256],ledge=[16,32,64,128,256,128],blend=[16,32,64,128,128,256],
                stair=[16,32,64,128,128,64],waist=[32,32,64,256,64,32],bridge=[16,16,64,256,128,128],
                bend=[16,32,64,256,64,64],inner=[16,32,128,128,64,64],
                slimline=[8,16,32,64,32,16],near=[4,8,16,32,16,8]).items():
    SWITCHES["mc"+k]=dict(corrector=dict(rows=r))
for p in ("333322","333223","333232","333222","332222","222333","333211","333311","222233",
          "332322","332223","222323","333332","333323","233332","333333"):
    SWITCHES["mw"+p]=dict(corrector=dict(precision=list(map(int,p))))
SWITCHES["mhalf"]=dict(corrector=dict(prior=2,threshold=3,train=12))

# Metadata transport experiments, independent of the choice of Exit TAGE parent.
for mode in ("global","bank","merge","refresh","kill","age","live"):
    for depth in ((0,) if mode=="live" else range(17)):
        SWITCHES[f"z{mode}{depth}"]=dict(corrector=dict(metadata=dict(mode=mode,depth=depth)))
for rule in ("error","margin","raw","disagree","pred","accepted","blocked","first","help","repair",
             "prefix","feedback","challenge","adapt","contest"):
    SWITCHES["z"+rule]=dict(corrector=dict(metadata=dict(rule=rule)))
SWITCHES["zpipe"]=dict(corrector=dict(metadata=dict(delay=1)))
SWITCHES["zcarry"]=dict(corrector=dict(metadata=dict(carry=True)))
SWITCHES["zproof"]=dict(corrector=dict(metadata=dict(proof=True)))
SWITCHES["ziq"]=dict(corrector=dict(metadata=dict(at_iq=True)))
SWITCHES["zfolded"]=dict(corrector=dict(metadata=dict(folded=True)))
SWITCHES["zbyte"]=dict(corrector=dict(metadata=dict(byte=True)))
for wiring in ("split","stripe","rotate"):
    SWITCHES["z"+wiring]=dict(corrector=dict(metadata=dict(wiring=wiring)))
for key,small in {"head":[8,32,64],"short":[16,32,32],"trim":[8,16,32],"zero":[4,8,16]}.items():
    SWITCHES["z"+key]=dict(corrector=dict(rows=small+[256]*3))
for n in (2,4,8,16):
    SWITCHES[f"ztrail{n}"]=dict(corrector=dict(metadata=dict(trail=n)))

for n in (4,8,16,32):
    SWITCHES[f"zpool{n}"]=dict(corrector=dict(metadata=dict(pool=n,delay=1)))
for n in (1,2):
    SWITCHES[f"zbits{n}"]=dict(corrector=dict(metadata=dict(precision=n)))
for n in (1,2,3):
    SWITCHES[f"zranks{n}"]=dict(corrector=dict(metadata=dict(ranks=n)))
for i in (3,4,5):
    sizes=[16,64,128,256,256,256]
    sizes[i]=128
    SWITCHES["zcut"+str(i)]=dict(corrector=dict(rows=sizes))
