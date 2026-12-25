"""Minimum-storage read-side correction of signed Exit TAGE.

No historical scores, cell addresses or permission bits enter the BTQ.
The original per-lane prediction is recoverable from the parent winner.
"""
from dataclasses import dataclass

from .selection_rules import F, clip, strength
from .statistical import Corrector, Vote, fold
from .minsc_codes import ExceptionCode


@dataclass(frozen=True, slots=True)
class Evidence:
    slot: int
    p: int
    a: int
    bim: int
    bank: int | None
    owner: tuple | None = None

    @classmethod
    def read(cls,m,*,owner_fields=False):
        i=m["provider"]
        owner=None
        if i is not None and owner_fields:
            tag,c,u=m["saved"][i]
            owner=(i,tag.slot,c,u)
        return cls(m["slot"], F if m["winner"] is None else m["winner"],
                   F if m["alternate_exit"] is None else m["alternate_exit"],m["bim"][1],i,owner)

    @property
    def primary(self):
        return self.p==self.slot

    def dispute(self,source):
        if self.slot>self.p:
            return False
        if source=="alt":
            return self.bank is not None and self.p!=self.a and min(self.p,self.a)==self.slot
        if source=="bim":
            return (self.bim>=2)!=self.primary
        if source=="stop":
            return self.primary
        return True


def check(spec,t):
    if (t["record_mode"]!="exit_packed" or not t["sequence"] or not t["exit_tage_merge"]
            or t["sequence"]["agree"] or t.get("experiment") or (t["training"] or {}).get("footprint")!="pair"
            or t["training"].get("visibility","snapshot")!="snapshot"):
        raise ValueError("minimal correction uses the signed pair-guarded parent")
    if set(spec)-{"minimal","history","rows","bits","action","guard","threshold","prior","train","policy",
                  "lanes","ways","tag","adders","index","shadow","extra_cycle","pipeline","early_bypass",
                  "support","insert","quiet","column","periods","repeat","taps","differential",
                  "deep","bound","balanced","parity","approve","approval_bits","selective","route","backward",
                  "late_permit","minimum_run","only_branch","aligned_start","credit","probation","target_filter",
                  "precision","shared_low","group","prior_allow","approval_key","support_gate",
                  "solo_owner","stable_bim","subbanks","ram_at","permute","learn_pivot","qualify","metadata"}:
        raise ValueError("unknown minimal correction field")
    if "metadata" in spec:
        from .metasc import check as check_metadata
        check_metadata(spec)
    kind=spec["minimal"]
    if "subbanks" in spec or "ram_at" in spec:
        if (kind!="lane" or spec.get("lanes")!=8 or spec.get("policy")!="score"
                or spec.get("subbanks") not in (1,2,4,8) or spec.get("quiet")
                or spec.get("column","slot")!="slot" or "shared_low" in spec
                or spec.get("approve",4)!=4 or "approval_key" in spec
                or spec.get("ram_at",0) not in (0,32,64,128,256)):
            raise ValueError("split reread requires independent per-slot scores")
        rows=spec["rows"]
        selected=[n for n in (rows if isinstance(rows,list) else [rows]) if n>=spec.get("ram_at",0)]
        if not selected or min(selected)<spec["subbanks"]:
            raise ValueError("no qualifying SRAM or too many subbanks")
    if kind not in ("fixed","permit","lane","sparse","split","record","vector"):
        raise ValueError("unknown minimal learner")
    if spec.get("action","alt") not in ("alt","bim","stop","flip","sum","second","echo"):
        raise ValueError("unknown correction action")
    if spec.get("guard","weak") not in ("all","weak","new","shallow","fresh","zero","deep",
                 "adv","veto","medium","strongb","stable","open","short","single","negative","positive",
                 "two","agree","solo","solont","solot","solid","long","covered","base","bound","last",
                 "flat","uniform","startbank","fall","relax","rescind","loose","lone","terminal","interior",
                 "run","rail","repeat","folded","shortflat","weakflat","wideflat","relaxed","outer","duet",
                 "h2","endrun","step","easy","rise","ripple","vouch"):
        raise ValueError("unknown correction guard")
    for name in ("shadow","early_bypass","quiet","differential","deep","bound","balanced","parity","selective",
                 "route","backward","late_permit","only_branch","aligned_start","solo_owner","stable_bim"):
        if type(spec.get(name,False)) is not bool:
            raise ValueError(name)
    if spec.get("minimum_run",0) not in (0,2,4,8,16,32,64):
        raise ValueError("run check must fit the parent history")
    if spec.get("target_filter") not in (None,"external","local","restart","other","far"):
        raise ValueError("unknown branch displacement predicate")
    if spec.get("extra_cycle",0) not in (0,1) or spec.get("pipeline") not in (None,"raw"):
        raise ValueError("only a single additional response stage is supported")
    if (spec.get("early_bypass") or spec.get("pipeline")) and not spec.get("extra_cycle"):
        raise ValueError("bypass or overlap requires the paid stage")
    if spec.get("quiet") and (kind=="fixed" or spec.get("extra_cycle")):
        raise ValueError("collision suppression is for the single response RF")
    if spec.get("late_permit") and (kind!="permit" or spec.get("history")!=[0] or spec.get("rows")!=1 or
                                  spec.get("action","alt")!="alt" or any(spec.get(k) for k in
                                  ("extra_cycle","quiet","route","backward","shadow","target_filter"))):
        raise ValueError("late permission uses a broadcast row of live P/A counters only")
    if spec.get("selective") and (kind!="permit" or spec.get("action","alt")!="alt" or
            spec.get("guard","weak") not in ("weak","new","fresh","loose","duet","startbank","flat","run",
                                         "weakflat","folded","shortflat","fall","interior","terminal","shallow",
                                         "h2","endrun","step","easy","rise","ripple","vouch") or
            spec.get("route") or spec.get("backward")):
        raise ValueError("service predicate must use only the retained longest owner's raw fields")
    if "approval_bits" in spec and "approve" not in spec:
        raise ValueError("missing approval width")
    if "qualify" in spec and (not spec.get("approve") or spec["qualify"] not in ("early","adaptive")
                            or kind!="lane" or spec.get("approval_bits",2)!=2):
        raise ValueError("use a two-bit decision table to gate lane scores")
    if "prior_allow" in spec and (kind!="permit" or spec["prior_allow"] is not True):
        raise ValueError("only a pivot learner can initialize permission")
    if "learn_pivot" in spec and (kind!="permit" or spec.get("action","alt")!="alt"
            or spec["learn_pivot"] not in ("advance","unused","weak","blocked","popular","pass")
            or spec.get("selective")):
        raise ValueError("pivot service filter requires a P/A control")
    if "approval_key" in spec and (spec.get("approve")!=4 or spec["approval_key"] not in ("risk","q","u")):
        raise ValueError("use four approval bins and an available owner field")
    if "support_gate" in spec and (not spec.get("deep") or spec["support_gate"] not in
            ("edge","owner","strict","unanimous","positive","strong")):
        raise ValueError("support gate requires deep protection")
    if "approve" in spec and (kind not in ("sparse","vector","lane") or spec["approve"] not in (1,2,4,8,16)
            or spec.get("approval_bits",2) not in (1,2,3,4) or spec.get("policy")=="residue"):
        raise ValueError("live approval uses 1 to 16 directional counters")
    if spec.get("action")=="echo":
        periods=spec.get("periods",[2,3,4,5,6,7,8])
        if (kind!="fixed" or not periods or not all(type(p)==int and 1<=p<=16 for p in periods)
                or spec.get("repeat",2) not in (2,3,4)):
            raise ValueError("echo requires a bounded fixed period check")
    if kind=="fixed":
        if any(k in spec for k in ("history","rows","bits","lanes","ways")):
            raise ValueError("fixed rule cannot retain coefficients")
        return
    hist=spec.get("history")
    if not isinstance(hist,list) or not 1<=len(hist)<=6 or any(type(h)!=int or not 0<=h<=64 for h in hist):
        raise ValueError("expected one to six finite history lengths")
    rows=spec.get("rows",0)
    rows=rows if isinstance(rows,list) else [rows]*len(hist)
    if len(hist)!=len(rows) or any(type(n)!=int or not 1<=n<=256 or n&(n-1) for n in rows):
        raise ValueError("row counts must be powers of two up to 256 for the existing service key")
    if (spec.get("bits") not in (1,2,3,4,5) or spec.get("lanes",1) not in (1,2,4,8)
            or spec.get("ways",1) not in (1,2) or spec.get("adders",8) not in (1,2,8)
            or spec.get("tag",0) not in range(9)):
        raise ValueError("invalid SC word or scoring width")
    if kind not in ("sparse","record","split") and ("tag" in spec or "ways" in spec):
        raise ValueError("tag and ways require explicit sparse records")
    if kind=="sparse" and "lanes" in spec:
        raise ValueError("sparse lanes have explicit identity")
    if set(spec)&{"credit","probation"} and (kind!="sparse" or spec.get("credit") not in (1,2) or
            not 0<=spec.get("probation",1)<1<<spec["credit"] or spec.get("policy","direction")!="direction"):
        raise ValueError("sparse credit uses one or two extra bits and direction learning")
    if kind in ("split","record"):
        if any(k in spec for k in ("lanes","ways","column","policy","deep","bound","balanced")):
            raise ValueError("exception code has its own slots and admission")
        ExceptionCode(spec)
    if kind=="vector":
        taps=spec.get("taps")
        if (len(hist)!=1 or not isinstance(taps,list) or not 1<=len(taps)<=16 or
                any(type(n)!=int or n<0 or n>64 for n in taps) or len(set(taps))!=len(taps)):
            raise ValueError("correlation row requires 1 to 16 distinct lag taps")
    elif set(spec)&{"taps","differential","parity"}:
        raise ValueError("lag features require a correlation row")
    if spec.get("bound") and (kind not in ("vector","lane","sparse") or not spec.get("early_bypass")):
        raise ValueError("use the high-bit bound on a staged score")
    if spec.get("column")=="stagger" and (kind!="lane" or spec.get("lanes") not in (2,4)):
        raise ValueError("use two or four RF columns for staggered sharing")
    if "precision" in spec and (kind!="lane" or len(spec["precision"])!=len(hist) or
            any(type(b)!=int or b not in (1,2,3) for b in spec["precision"]) or
            max(spec["precision"])!=spec["bits"]):
        raise ValueError("specify each lane bank's precision and the widest bank's width")
    if set(spec)&{"shared_low","group"} and (kind!="lane" or spec.get("lanes")!=8 or
            spec.get("shared_low") not in (1,2) or spec.get("group") not in (2,4,8) or
            spec.get("bits")!=3 or "precision" in spec or "column" in spec):
        raise ValueError("shared magnitude requires eight W3 sign lanes in groups of two, four or eight")
    if spec.get("permute") and (kind!="lane" or spec["permute"] not in ("pc","history","both")
                                or "subbanks" in spec or "shared_low" in spec
                                or spec.get("column","slot") not in ("slot","stagger")):
        raise ValueError("column permutation requires independent or staggered RF lanes")
    if spec.get("column","slot") not in ("slot","bank","dispute","distance","direction","block","fold","stagger"):
        raise ValueError("unknown column selection")
    if spec.get("index","skew") not in ("skew","start","fold","bim","scatter"):
        raise ValueError("unknown address function")
    if spec.get("policy","direction") not in ("direction","residue","mistake","always","taboo","repair",
                                           "brake","wrong","positive","score","freeze"):
        raise ValueError("unknown training trigger")
    for name in ("threshold","prior","train","support","insert"):
        if name in spec and (type(spec[name])!=int or spec[name]<0):
            raise ValueError(name)


class SharedMagnitude:
    """Packed sign-magnitude storage for centered W3. No per-lane low-bit copy."""
    def __init__(self,low,group):
        self.low=low
        self.n=8//group
        self.private=3-low
        self.width=8*self.private+self.n*low
        self.mask=(1<<low)-1

    def read(self,row,s,*,group=None):
        sign=(row>>(s*self.private))&1
        g = s%self.n if group is None else group
        q=((row>>(8*self.private+g*self.low))&self.mask)
        if self.low==1:
            q|=(row>>(s*self.private))&2
        return ~q if sign else q

    def put(self,row,s,v,*,group=None):
        q=strength(v)
        g = s%self.n if group is None else group
        i,j=s*self.private,8*self.private+g*self.low
        private=((q>>self.low)<<1)|int(v<0)
        zap=(((1<<self.private)-1)<<i)|(self.mask<<j)
        return (row&~zap)|(private<<i)|((q&self.mask)<<j)


def structures(spec,reg,ram):
    model=Minimal(spec)
    policy=spec.get("metadata")
    if policy:
        from .metasc import widths
        if policy.get("pool"):
            ram("sc_packet_store","btq",policy["pool"],22*policy.get("ranks",0) or sum(model.widths))
        for name,width in zip(("sc_forward","sc_collision","sc_service"),widths(spec)[2:]):
            if width:
                reg(name,"direction",width)
    if model.subbanks:
        # Address per bank + V, slot3, raw, in-prefix, label, q2 and deep.
        reg("sc_service","direction",10+sum((n-1).bit_length() for n in model.rows))
    for bank,(n,width) in enumerate(zip(model.rows,model.widths)):
        if policy and policy["mode"]!="live":
            ram(f"sc{bank}_weights","direction",n,width)
            continue
        if model.sram(bank):
            ram(f"sc{bank}_weights","direction",n//model.subbanks,width,model.subbanks)
            # One shadow word for a stalled prediction and same-lane training
            # forwarding on a 1R1W collision. SRAM Q is costed per subbank.
            reg(f"sc{bank}_hold","direction",width+(model.subbanks-1).bit_length()
                +model.precision[bank]+1)
            continue
        # Each RF has separate prediction and service trees. Hold its OLD row
        # until the parent can accept the result, including a simultaneous write.
        reg(f"sc{bank}_live","direction",width,n)
        if not (model.quiet or model.late_permit):
            reg(f"sc{bank}_output","direction",width)
    if model.approve:
        reg("sc_permission_live","direction",model.approval_bits,len(model.approve))
        if not model.quiet:
            # Late index uses the original owner. Hold all values across a stall.
            reg("sc_permission_old","direction",model.approval_bits*len(model.approve))
    if spec.get("extra_cycle"):
        upper=7*model.prior+(sum((1<<b)-1 for b in model.precision) if model.kind=="lane" else
                            max(1,len(model.rows),len(model.taps))*((1<<model.bits)-1))
        reg("sc_stage","frontend",8*(max(1,upper.bit_length())+3)+4)


class Minimal(Corrector):
    minimal=True
    join=local=project=False
    nominate="open"  # combinational access to uncut eligible hits

    def __init__(self,spec):
        self.spec=spec
        self.kind=spec["minimal"]
        self.pipeline=spec.get("pipeline")
        self.qualifier="route" if spec.get("route") else None
        self.backward=spec.get("backward",False)
        self.target_filter=spec.get("target_filter")
        self.early_bypass=spec.get("early_bypass",False)
        self.shadow=spec.get("shadow",False)
        self.quiet=spec.get("quiet",False)
        self.late_permit=spec.get("late_permit",False)
        self.partition=spec.get("column","slot")
        self.permute=spec.get("permute")
        self.action=spec.get("action","alt")
        self.guard=spec.get("guard","weak")
        self.minimum_run=spec.get("minimum_run",0)
        self.only_branch=spec.get("only_branch",False)
        self.aligned_start=spec.get("aligned_start",False)
        self.solo_owner=spec.get("solo_owner",False)
        self.stable_bim=spec.get("stable_bim",False)
        self.history=spec.get("history",[])
        self.taps=spec.get("taps",[])
        self.selective=spec.get("selective",False)
        self.learn_pivot=spec.get("learn_pivot")
        self.reindex=any(self.history) or any(self.taps) or (self.selective and self.guard in
                ("flat","run","weakflat","folded","shortflat","h2","endrun","step","easy","rise","ripple","vouch"))
        self.code=ExceptionCode(spec) if self.kind in ("split","record") else None
        self.bound=spec.get("bound",False)
        self.deep=spec.get("deep",False)
        self.support_gate=spec.get("support_gate")
        self.approve=[0]*spec.get("approve",0)
        self.qualify=spec.get("qualify")
        self.approval_bits=spec.get("approval_bits",2)
        self.index=spec.get("index","skew")
        self.rows=spec.get("rows",[])
        self.subbanks=spec.get("subbanks",0)
        self.ram_at=spec.get("ram_at",0)
        self.port=None
        self.pending=None
        if isinstance(self.rows,int):
            self.rows=[self.rows]*len(self.history)
        self.bits=spec.get("bits",3)
        self.precision=spec.get("precision",[self.bits]*len(self.history))
        self.lanes=spec.get("lanes",1)
        self.ways=spec.get("ways",1)
        self.tag=spec.get("tag",0)
        self.adders=spec.get("adders",8)
        self.prior=spec.get("prior",1)
        self.threshold=spec.get("threshold",0)
        self.limit=spec.get("train",8)
        self.policy=spec.get("policy","direction")
        self.sparse=self.kind=="sparse"
        self.shared=SharedMagnitude(spec["shared_low"],spec["group"]) if "shared_low" in spec else None
        self.credit=spec.get("credit",0)
        self.probation=spec.get("probation",int(self.credit>0))
        self.width=(4+self.tag+self.bits+self.credit)*self.ways if self.sparse else self.bits*self.lanes*max(1,len(self.taps))
        self.widths=self.code.widths if self.code else (self.width,)*len(self.rows)
        if self.kind=="lane":
            self.widths=tuple(self.lanes*b for b in self.precision)
        if self.shared:
            self.widths=(self.shared.width,)*len(self.history)
        initial=-1 if self.kind=="permit" or self.policy=="residue" else 0
        if self.policy=="taboo" or spec.get("prior_allow"):
            initial=0
        self.blank=(None,)*self.ways if self.sparse else (initial,)*self.lanes*max(1,len(self.taps))
        self.tables=[[self.blank]*n for n in self.rows]
        if self.code:
            self.tables=[[0]*n for n in self.rows[:-1]]+[[None]*self.rows[-1]]
        elif spec.get("balanced") and not self.sparse:
            self.tables=[[tuple(-((i+(j if self.taps else 0))&1) for j in range(len(self.blank)))]*n
                         for i,n in enumerate(self.rows)]
        if self.shared:
            # Every magnitude starts at zero. Signs match the independent baseline.
            self.tables=[[sum(int(v<0)<<(s*self.shared.private) for s,v in enumerate(bank[0]))]*len(bank)
                         for bank in self.tables]
        self.last_cycle=None  # port assertion only

    def address(self,start,history):
        for i,(h,n) in enumerate(zip(self.history,self.rows)):
            if n==1:
                yield 0
                continue
            b=n.bit_length()-1
            x=history & ((1<<h)-1)
            word=start>>(2 if self.index=="start" else 5)
            if self.index in ("skew","scatter"):
                x ^= (x>>1)&0x5555555555555555
                x ^= (x>>(b+1))&(n-1)
                word ^= word>>(b+1)
            upper=word>>b
            if self.index=="scatter":
                r=3*i%b
                upper &= n-1
                upper=(upper<<r)|(upper>>(b-r))
            if self.index=="bim":
                upper=0
            yield (word^upper^fold(x,b))&(n-1)

    def sram(self,i):
        return self.subbanks and self.rows[i]>=self.ram_at

    def retire(self,stats):
        """Commit last cycle's reread after today's old-data prediction.

        No write can intervene after launch. Indexing the array here models
        the service Q plus forwarding from the previous write on collision.
        """
        keys,self.port=self.port,None
        self.busy_keys=keys
        self.written=None
        if self.pending is None:
            return
        rows,slot,raw,scope,taken,q,deep=self.pending
        self.pending=None
        values=tuple(bank[k][slot] for bank,k in zip(self.tables,rows))
        stats["sc_live_reads"]+=sum(not self.sram(i) for i in range(len(rows)))
        total=sum(2*w+1 for w in values)
        if not self.learn_score(total,raw,q,taken,scope,(deep<<1)|raw,stats):
            return
        stats["sc_updates"]+=1
        writes=[]
        for i,(bank,k,v) in enumerate(zip(self.tables,rows,values)):
            w=clip(v+(1 if taken else -1),self.precision[i])
            if w==v:
                stats["sc_silent"]+=1
                continue
            bank[k]=bank[k][:slot]+(w,)+bank[k][slot+1:]
            stats["sc_writes"]+=1
            if self.sram(i):
                writes.append((i,k))
        self.written=(slot,writes)

    def request(self,rows,e,taken,stats):
        assert self.pending is None
        active=[i for i in range(len(rows)) if self.sram(i)]
        if self.busy_keys:
            different=[i for i in active if self.busy_keys[i]!=rows[i]]
            if any((self.busy_keys[i]^rows[i])&(self.subbanks-1)==0 for i in different):
                stats["sc_reread_drop"]+=1
                return
            stats["sc_reread_coalesced"]+=len(active)-len(different)
            active=different
        stats["sc_service_reads"]+=len(active)
        if self.written and self.written[0]==e.slot:
            stats["sc_reread_forward"]+=sum(rows[i]==k for i,k in self.written[1])
        q=self.training_strength(e)
        self.pending=(rows,e.slot,e.primary,e.slot<=e.p,taken,q,e.bank in (4,5))

    def column(self,e,bank=0,start=0,h=0):
        k=e.slot
        skew=0
        if self.permute:
            # All lanes undergo the same permutation within a bank.
            if self.permute!="history":
                skew=(start>>5)^(start>>8)
            if self.permute!="pc":
                skew^=(h&((1<<self.history[bank])-1))>>(self.rows[bank].bit_length()-1)
            skew&=self.lanes-1
        if self.partition=="stagger":
            # Each bank has a fixed wiring permutation. For four columns
            # quotient by a different nonzero three-bit XOR per bank.
            d=bank+1
            if self.lanes==2:
                return ((k&d).bit_count()&1)^skew
            top=1<<(d.bit_length()-1)
            v=k^d if k&top else k
            return ((v&(top-1))|((v>>1)&-top))^skew
        if self.partition=="bank":
            k=0 if e.bank is None else e.bank+1
        elif self.partition=="direction":
            k=e.primary
        elif self.partition=="dispute":
            k=(e.p!=e.a)*2+e.primary
        elif self.partition=="distance":
            k=abs(e.p-e.a)
        elif self.partition=="block":
            k=(e.bank is not None and e.bank>=4)*2+e.primary
        elif self.partition=="fold":
            k^=e.bank or 0
        return (k&(self.lanes-1))^skew

    def echo(self,history):
        # Compare repeated short patterns on the original history bus. No
        # local history, tag lookup, next-PC oracle or state in the service path.
        for period in self.spec.get("periods",(2,3,4,5,6,7,8)):
            mask=(1<<(period*(self.spec.get("repeat",2)-1)))-1
            if not (history^(history>>period)) & mask:
                return bool(history>>(period-1)&1)
        return None

    def target_ok(self,start,pc,target):
        # Decoded direct immediate only. A target into this same block can
        # repeat the identical request before the first correction is serviced.
        if target is None or target&3:
            return False
        if self.target_filter in ("external","local"):
            return (target>>5==pc>>5)==(self.target_filter=="local")
        if self.target_filter in ("restart","other"):
            return (start==target)==(self.target_filter=="restart")
        return 16<=((pc-target)&((1<<64)-1))<=4096

    def identity(self,start,e):
        return e.slot, (start>>5)&((1<<self.tag)-1)

    def permission(self,e):
        # The second bit separates H32/64 from shorter histories. With 16
        # cells, retain the full owner bank number and no-provider code.
        bank=0 if e.bank is None else e.bank+1
        key=self.spec.get("approval_key")
        if key=="risk":
            return int(bank==0 or bank>=5)*2+e.primary
        if key=="q":
            return strength(e.owner[2]) if e.owner else int(e.bim in (0,3))
        if key=="u":
            return e.owner[3] if e.owner else 0
        if len(self.approve)==4:
            bank=int(bank>=5)
        return ((bank<<1)|e.primary)&(len(self.approve)-1)

    def signs(self,h):
        # Zero is a bias tap. Other taps are numbered from 1 (most recent).
        if self.spec.get("differential"):
            h^=h<<1
        if self.spec.get("parity"):
            return tuple(not t or (h&((1<<t)-1)).bit_count()&1 for t in self.taps)
        return tuple(not t or (h>>(t-1))&1 for t in self.taps)

    def read(self,start,keys,e,h=0,*,service=False):
        if self.code:
            return self.code.vote(self.tables,keys,start,h,e.slot)
        if self.shared:
            return tuple(self.shared.read(bank[k],e.slot) for bank,k in zip(self.tables,keys))
        if self.sparse:
            key=self.identity(start,e)
            return tuple(next((r[-1] for r in bank[j] if r and r[:2]==key and
                               (service or not self.probation or r[2]>=self.probation)),None)
                         for bank,j in zip(self.tables,keys))
        if self.partition=="stagger" or self.permute:
            return tuple(bank[j][self.column(e,i,start,h)] for i,(bank,j) in enumerate(zip(self.tables,keys)))
        col=self.column(e)
        if self.taps:
            row=self.tables[0][keys[0]]
            return tuple(row[col*len(self.taps)+j] if on else ~row[col*len(self.taps)+j]
                         for j,on in enumerate(self.signs(h)))
        return tuple(bank[j][col] for bank,j in zip(self.tables,keys))

    def allow(self,e,cover,hits,last,solid,history,bim_exit):
        """Combinational prediction features. Never passed into live training."""
        if self.guard=="all":
            return True
        if self.guard=="base":
            return not cover
        if not cover:
            return self.guard=="open" and e.bim in (1,2)
        k,s,c,u=cover
        q=strength(c)
        weak=q==0
        independent=e.a!=e.p and e.slot==min(e.a,e.p)
        agrees=(e.bim>=2)!=e.primary
        solo=weak and u==0 and len(hits)==1
        # A weak short-history negative can veto a good lower exit. In
        # particular, uniform short histories give little context diversity.
        if self.guard in ("flat","uniform","run","rail","repeat","folded","shortflat","weakflat","wideflat","relaxed"):
            mask=(1<<(2<<k))-1
            sub=history&mask
            uniform=sub in (0,mask)
            if self.guard=="folded":
                # Same combiner already used for transition-aware allocation.
                b=7+k//2
                uniform=fold(sub,b) in (0,fold(mask,b))
            if self.guard=="repeat":
                unit=min(2<<k,8)
                uniform=(history^(history>>unit))&((1<<unit)-1)==0
            if self.guard=="run":
                uniform=sub==mask
            if self.guard=="rail":
                uniform=sub==0
            if self.guard=="shortflat":
                uniform &= k<=2
            if self.guard=="relaxed":
                uniform |= k<=2 and e.p==F and e.a==bim_exit
            return (uniform and (weak or self.guard=="wideflat" and q==1)
                    and (u==0 or self.guard=="weakflat") and (self.guard=="uniform" or c<0))
        negative=c==-1 and u==0 and k<4
        if self.guard in ("h2","endrun","step","easy","rise","ripple","vouch"):
            run=(1<<(2<<k))-1
            if self.guard=="easy":
                return c==-1 and k==0 and history&3==3
            if self.guard=="step":
                return negative and history&3==3
            if self.guard=="ripple":
                return c==-1 and history&run==run
            if not (c==-1 and u==0 and history&run==run):
                return False
            return {"h2":k==0, "endrun":s==7, "rise":k<=2, "vouch":e.bim>=2}[self.guard]
        return {
            "covered":True, "weak":weak, "open":weak, "medium":q<=1, "new":weak and u==0,
            "shallow":weak and k<4, "fresh":weak and k<4 and u==0, "zero":u==0,
            "deep":weak and k>=4, "short":k<4, "long":k>=4,
            "adv":weak and not e.primary, "veto":weak and e.primary,
            "strongb":weak and e.bim in (0,3), "stable":weak and e.bim in (0,3) and u==0 and agrees,
            "agree":weak and independent and agrees, "two":weak and len(hits)>=2,
            "single":weak and len(hits)==1, "negative":weak and c<0, "positive":weak and c>=0,
            "solo":solo, "solont":solo and c<0, "solot":solo and c>=0, "solid":solo and solid,
            "startbank":weak and u==0 and k==0, "fall":negative and e.p==F,
            "relax":negative and e.p==F and e.a==bim_exit,
            "rescind":negative and e.p==F and bim_exit is not None and bim_exit<F, "loose":negative,
            "lone":negative and len(hits)==1, "terminal":negative and s==7,
            "interior":negative and e.slot<s,
            "outer":negative and e.slot<s and e.a==bim_exit,
            "duet":negative and e.p==F and e.bim>=2,
            "bound":weak and s==e.slot, "last":weak and e.slot==last,
        }[self.guard]

    def choose(self,pc,history,items,lookup,exit_mode,stats,policy=False,local=None,steered=None):
        assert exit_mode and not policy
        stats["sc_physical_reads"]+=len(self.rows)
        if self.subbanks:
            assert self.port is None, "only one prediction read"
            self.port=tuple(self.address(pc,history))
        if not items or not lookup:
            return lookup
        keys=tuple(self.address(pc,history))
        last=items[-1]>>2 & 7
        # Optional issue-only qualification. No retained filter result.
        mask=(1<<self.minimum_run)-1
        gate=(history&mask)==mask and (not self.only_branch or len(items)==1)
        gate &= not self.aligned_start or pc&31==0
        chosen=None
        select_alt=False
        used=changes=0
        solid=True
        bim_exit=F
        for branch in items:
            value=lookup[branch][1]["tage"]["bim"][1]
            solid &= value in (0,3)
            if value>=2:
                bim_exit=branch>>2 & 7
                break
        for rank,branch in enumerate(items):
            raw,info=lookup[branch]
            m=info["tage"]
            hits=m.pop("selection_hits")
            m.pop("sc_hits")
            e=Evidence.read(m,owner_fields=self.spec.get("approval_key") in ("q","u"))
            assert raw==e.primary==m["prediction"]
            slot=e.slot
            cover=next((r for r in reversed(hits) if r[1]>=slot),None)
            base=e.bim>=2
            q=strength(cover[2]) if cover else int(e.bim in (0,3))
            # A veto removes one conditional. Reopen later claims, including
            # the remaining BIM lanes, unless the action selected A.
            fallback=(cover[1]==slot and cover[2]>=0) if cover else base
            origin=raw if slot<=e.p else fallback
            eligible=gate and self.allow(e,cover,hits,last,solid,history,bim_exit)
            if self.solo_owner:
                eligible &= len(hits)==1
            if self.stable_bim:
                eligible &= e.bim==3
            if self.qualifier=="route":
                eligible &= steered==branch
            if self.backward:
                eligible &= m.pop("sc_backward")
            if self.target_filter:
                eligible &= m.pop("sc_target_ok")
            values=self.read(pc,keys,e,history)
            present=[v for v in values if v is not None]
            score=0
            threshold=self.threshold
            if self.qualify:
                trust=self.approve[self.permission(e)]
                if self.qualify=="early":
                    stats["sc_early_veto"]+=eligible and trust<0
                    eligible &= trust>=0
                else:
                    threshold=max(0,threshold-2*trust)
                    stats["sc_adjust_"+str(threshold)]+=eligible
            if self.kind in ("fixed","permit"):
                eligible &= e.dispute(self.action)
                if self.kind=="permit":
                    score=sum(2*w+1 for w in present)
                    fire=score>self.threshold
                elif self.action=="sum":
                    score=2*e.bim-3
                    for _,s,c,_ in hits:
                        if s>=slot:
                            score+=(2*strength(c)+1)*(1 if c>=0 and slot==s else -1)
                    fire=(score>0)!=raw and abs(score)>self.threshold
                elif self.action=="second":
                    others=[s==slot and c>=0 for _,s,c,_ in hits if s>=slot]
                    fire=len(others)>1 and others[-2]!=raw
                elif self.action=="echo":
                    # Reaching rank k implies k NT outcomes in this request.
                    prediction=self.echo(history<<rank)
                    fire=prediction is not None and prediction!=raw
                else:
                    fire=True
                if eligible and fire and self.action=="alt":
                    select_alt=True
                proposal=(slot==e.a) if select_alt else (not raw if fire and eligible else origin)
            else:
                eligible &= len(present)>=self.spec.get("support",1)
                score=sum(2*w+1 for w in present)
                if self.policy=="residue":
                    score=score if not origin else -score
                score+=(1 if origin else -1)*self.prior*(2*q+1)
                if self.bound or self.deep:
                    opposed=tuple(~w if origin and self.policy!="residue" else w for w in present)
                    if self.bound:
                        # The more positive endpoint of each pair is an upper bound.
                        maximum=sum(4*(w>>1)+3 for w in opposed)
                        eligible &= maximum>threshold+self.prior*(2*q+1)
                    if self.deep:
                        exposed=e.bank is None or e.bank in (4,5)
                        protect=bool(cover) and e.bank in (4,5)
                        if self.support_gate in ("edge","strict"):
                            protect=exposed
                        if self.support_gate=="positive":
                            protect|=origin
                        if self.support_gate=="strong":
                            protect|=q>=1
                        if self.support_gate=="owner":
                            eligible &= not exposed
                        if protect:
                            loose=len(opposed)>=5 and self.support_gate not in ("strict","unanimous")
                            eligible &= sum(w<0 for w in opposed)<=int(loose)
                if eligible:
                    used+=1
                    eligible=used<=self.adders
                proposal=score>0 if eligible and abs(score)>threshold else origin
            if self.approve and not self.qualify and proposal!=origin and self.approve[self.permission(e)]<0:
                proposal=origin
                stats["sc_permission_reject"]+=1
            changes+=int(proposal!=origin)
            result=raw if self.shadow else proposal
            if chosen is None and result:
                chosen=slot
            m["sc_raw_exit"]=m["winner"]
            m["sc_last"]=last
            m["sc_stop"]=result
            # Votes only feed coverage diagnostics and the timing model.
            m["sc_vote"]=Vote(keys,values,raw,score,threshold,q+1,bool(cover),proposal,
                              result!=raw,False,False,eligible)
            lookup[branch]=(result,info)
        for branch in items:
            lookup[branch][1]["tage"]["sc_exit"]=chosen
        stats["sc_reads"]+=len(self.rows)
        stats["sc_lanes"]+=len(items)
        stats["sc_competing"]+=changes>1
        stats["sc_adder_blocked"]+=max(0,used-self.adders)
        return lookup

    def confirm(self,start,history,m,taken,stats,cycle):
        """Only the explicitly recoverable BTQ fields cross this boundary."""
        if cycle is not None:
            assert self.last_cycle!=cycle, "only one safe learner service per cycle"
            self.last_cycle=cycle
        needs_owner=self.selective or self.learn_pivot or bool(self.approve) or self.policy in ("score","freeze")
        e=Evidence.read(m,owner_fields=needs_owner)
        if self.subbanks:
            self.request(tuple(self.address(start,history)),e,taken,stats)
        else:
            self.update(start,history,e,taken,stats)

    @staticmethod
    def training_strength(e):
        # Uncovered suffixes use the original BIM operand as an approximation.
        return strength(e.owner[2]) if e.owner and e.slot<=e.owner[1] else int(e.bim in (0,3))

    def learn_score(self,total,raw,q,taken,scope,index,stats):
        estimate=total+(1 if raw else -1)*self.prior*(2*q+1)
        if self.approve and scope and abs(estimate)>self.threshold and (estimate>0)!=raw:
            old=self.approve[index]
            self.approve[index]=clip(old+(1 if raw!=taken else -1),self.approval_bits)
            stats["sc_permission_services"]+=1
            stats["sc_permission_writes"]+=old!=self.approve[index]
        if self.policy=="score" and (estimate>0)==taken and abs(estimate)>=self.limit:
            return False
        return not (self.policy=="freeze" and not raw and not taken and estimate<=0)

    def update(self,start,history,e,taken,stats):
        if self.kind=="permit" and not e.dispute(self.action):
            return
        if self.learn_pivot:
            # The intervention promotes an earlier T. Filter the historical
            # disagreements on that side, independently of issue eligibility.
            assert e.owner and e.slot<=e.owner[1]
            _,_,c,u=e.owner
            if e.primary or not {"advance":True,"unused":u==0,"weak":c==-1,
                                 "blocked":c==-1 and u==0,"popular":e.bim==3,
                                 "pass":e.p==F}[self.learn_pivot]:
                stats["sc_pivot_filtered"]+=1
                return
        if self.selective:
            # Removing the longest hit can only change a direction under its
            # own bound. Its immutable counter and U survive service.
            assert e.owner and e.slot<=e.owner[1]
            if not self.allow(e,e.owner,(),None,False,history,None):
                return
        if (self.policy=="residue" or self.credit) and e.slot>e.p:
            return
        keys=tuple(self.address(start,history))
        if self.code:
            self.code.service(self.tables,keys,start,history,e,taken,stats)
            return
        values=self.read(start,keys,e,history,service=True)
        stats["sc_live_reads"]+=len(keys)
        wrong=e.primary!=taken
        target=wrong if self.kind=="permit" or self.policy=="residue" else taken
        total=sum(2*w+1 for w in values if w is not None)
        if self.approve or self.policy in ("score","freeze"):
            i=self.permission(e) if self.approve else 0
            if not self.learn_score(total,e.primary,self.training_strength(e),taken,e.slot<=e.p,i,stats):
                return
        if self.policy=="mistake" and not wrong:
            return
        if self.policy=="wrong" and (total>0)==target:
            return
        if self.policy=="positive" and not taken:
            return
        if self.policy=="taboo" and wrong:
            return
        if self.policy=="direction" and not self.credit and (total>0)==target and abs(total)>=self.limit:
            return
        stats["sc_updates"]+=1
        step=1 if target else -1
        if self.taps:
            row=list(self.tables[0][keys[0]])
            start=self.column(e)*len(self.taps)
            for j,on in enumerate(self.signs(history),start):
                row[j]=clip(row[j]+(step if on else -step),self.bits)
            ExceptionCode.write(self.tables[0],keys[0],tuple(row),stats)
            return
        for b,(bank,k,v) in enumerate(zip(self.tables,keys,values)):
            if self.shared:
                value=clip(v+step,3)
                if self.policy=="brake" and not target:
                    value=-4
                ExceptionCode.write(bank,k,self.shared.put(bank[k],e.slot,value),stats)
                continue
            row=list(bank[k])
            if self.sparse:
                ident=self.identity(start,e)
                u=0
                if v is None:
                    if not wrong and self.policy!="always":
                        continue
                    i=min(range(self.ways),key=lambda i:row[i][2] if self.credit and row[i]
                          else strength(row[i][-1]) if row[i] else -1)
                    if row[i]:
                        stats["sc_collisions"]+=1
                        if self.credit and row[i][2]:
                            row[i]=(*row[i][:2],row[i][2]-1,row[i][-1])
                            stats["sc_protected"]+=1
                            bank[k]=tuple(row)
                            stats["sc_writes"]+=1
                            continue
                        if not self.credit and strength(row[i][-1]) and self.policy!="repair":
                            old=row[i][-1]
                            row[i]=(*row[i][:2],old+(1 if old<0 else -1))
                            stats["sc_aged"]+=1
                            bank[k]=tuple(row)
                            stats["sc_writes"]+=1
                            continue
                        stats["sc_evictions"]+=1
                    v=0 if target else -1
                    stats["sc_installs"]+=1
                    value=clip(v+step*self.spec.get("insert",0),self.bits)
                else:
                    i=next(j for j,r in enumerate(row) if r and r[:2]==ident)
                    value=clip(v+step,self.bits)
                    if self.credit:
                        u=row[i][2]
                        if (v>=0)!=e.primary:
                            u=min((1<<self.credit)-1,u+1) if wrong else max(0,u-1)
                        if (value>=0)!=(v>=0):
                            u=0
                        stats["sc_credit_change"]+=u!=row[i][2]
                row[i]=(*ident,u,value) if self.credit else (*ident,value)
            else:
                i=self.column(e,b,start,history)
                value=clip(v+step,self.precision[b])
                if self.policy=="brake" and not target:
                    value=-(1<<(self.precision[b]-1))
                row[i]=value
            if tuple(row)==bank[k]:
                stats["sc_silent"]+=1
            else:
                bank[k]=tuple(row)
                stats["sc_writes"]+=1
