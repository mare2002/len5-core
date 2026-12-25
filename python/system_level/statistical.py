"""Optional eight-lane statistical correction. Training consumes safe BTQ evidence only.

One read address per table is common to all physical slots. All partitions of a
row are available before the direction, confidence and first exit are known.
"""
from dataclasses import dataclass, replace


def validate(f):
    t = f["tage"]
    sc, exp = t["corrector"], t["experiment"]
    if (f["fetch_width"] != 8 or f["instruction_bytes"] != 4 or not t["rtl_compatible"]
            or t["record_mode"] not in ("standard", "exit_packed") or t["positive"]
            or t["counter_bits"] != 3 or t["useful_bits"] != 2 or t["training_policy"] != "tage_buffer"
            or f["btq"]["training_width"] != 1 or f["btq"]["coalesce"] or f["tage_pc_mode"] != "fetch_start"
            or t["read_ports"] != 1 or t["write_ports"] != 1 or t["single_port"]):
        raise ValueError("correction research requires eight-wide 1R1W full or signed TAGE with one BTQ service")
    if t["record_mode"] == "exit_packed" and (not t["exit_tage_compact_snapshot"]
                                               or t["exit_tage_nt_mode"] != "prefix_nt"):
        raise ValueError("Exit correction needs a compact signed prefix snapshot")
    visibility = (t["training"] or {}).get("visibility")
    if exp is not None:
        if not isinstance(exp, dict) or set(exp) - {
                "u","hash","clears","live","gaps","index","admit","pressure","tags","retarget_u","probation",
                "reread","fork","victim","rescue","second","feedback","skip_mask","confidence",
                "admission_depth","initial_u_from"}:
            raise ValueError("unknown TAGE experiment")
        for key in ("admission_depth","initial_u_from"):
            if key in exp and (t["record_mode"]!="exit_packed" or type(exp[key]) is not int
                               or exp[key] not in (4,5) or len(t["tables"])!=6):
                raise ValueError("retention requires the two longest signed history banks")
        if "admission_depth" in exp and (visibility not in ("snapshot",None)
                                        or "admit" in exp or (t["training"] or {}).get("footprint")!="pair"):
            raise ValueError("sample occupied victims at the original pair-guarded lookup")
        if "confidence" in exp and (t["record_mode"]!="exit_packed" or
                exp["confidence"] not in ("earned","switch","shield","split","rare","release","releaseall")):
            raise ValueError("unknown signed C policy")
        if "skip_mask" in exp and (exp["skip_mask"] not in ("short","folded","tail","mid","chron","phase")
                                  or len(t["tables"])!=6 or exp.get("admit")=="fixed"):
            raise ValueError("unknown allocation skip mask")
        if exp.get("skip_mask") in ("chron","phase") and (visibility not in (None,"snapshot")
                or exp.get("victim")=="lfsr" or "admission_depth" in exp):
            raise ValueError("ring allocation phase replaces the snapshot LFSR")
        if "second" in exp and (not t["exit_tage_train_alternate"] or not t["exit_tage_merge"]
                or exp["second"] not in ("weak","both","supply","rescue","conflict")):
            raise ValueError("second credit requires a guarded alternate snapshot")
        if "feedback" in exp and (exp["feedback"] not in ("final","damage","complete") or not sc
                or visibility not in (None,"snapshot") or "rescue" in exp
                or t["record_mode"]!="exit_packed" or (t["training"] or {}).get("exception")!="fork"):
            raise ValueError("post-selection allocation requires snapshot fork training")
        if "reread" in exp:
            if (not t["defer_aging"] or exp["reread"] not in ("tag","error","both","idle","wait")
                    or visibility not in (None,"snapshot")
                    or (exp["reread"] in ("tag","both") and t["record_mode"]!="exit_packed")
                    or (exp["reread"]!="tag" and (not isinstance(sc,dict) or sc.get("storage")=="rf"
                        or not sc.get("history") or sc.get("reindex") or sc.get("integrate") in ("bim","tag")))):
                raise ValueError("rereads need a snapshot address and idle 1R1W access")
        if exp.get("fork","normal") not in ("normal","deep","except","confirmed","rescue"):
            raise ValueError("invalid retarget admission")
        if exp.get("fork")=="rescue" and (not sc or visibility in ("reselect","strict","context")):
            raise ValueError("rescue-aware forking needs the issued SC choice")
        if "rescue" in exp and (exp["rescue"] not in ("always","tail","new") or not sc
                               or visibility not in (None,"snapshot")):
            raise ValueError("SC admission requires a corrected prediction and original credit")
        if "victim" in exp and (t["record_mode"]!="exit_packed" or exp["victim"] not in
                ("pointer","lfsr","pc","rank","slot","tag")):
            raise ValueError("unknown compressed row victim rule")
        if exp.get("index","normal") not in ("normal","spread","stride","deep","swizzle"):
            raise ValueError("invalid row hash")
        if exp.get("admit","normal") not in ("normal","empty","weak","fixed","skip3","avoid"):
            raise ValueError("invalid allocation policy")
        if "admit" in exp and t["record_mode"]!="exit_packed":
            raise ValueError("signed admission needs an Exit row")
        for field in ("pressure","retarget_u","probation"):
            if field in exp and type(exp[field]) is not bool:
                raise ValueError("invalid experimental toggle")
        if "tags" in exp:
            widths=exp["tags"]
            if (not isinstance(widths,list) or len(widths)!=6
                    or any(type(v) is not int or not 5<=v<=12 for v in widths)
                    or widths!=[b["tag_bits"] for b in t["tables"]]):
                raise ValueError("tag width experiment must be explicit in all six banks")
        if exp.get("live","normal") not in ("normal","bounds","suffix","alt","first","firstbound","ends","isolate","noinstall"):
            raise ValueError("invalid live experiment")
        if exp.get("live") in ("isolate","noinstall") and visibility!="strict":
            raise ValueError("ambiguous suffix isolation needs strict RF")
        if "gaps" in exp and (visibility not in ("strict","context") or type(exp["gaps"]) is not bool):
            raise ValueError("gap tracking requires a current-state learner")
        if "live" in exp and (visibility not in ("strict","context") or
                              (exp["live"] in ("suffix","first","firstbound","ends") and visibility!="context")):
            raise ValueError("live policies need a fresh learner and suffix requires request context")
        if exp.get("hash","original") not in ("original","independent","upper","rotate"):
            raise ValueError("invalid TAGE hash")
        if exp.get("u","original") not in ("original","raw","exact","common","first","front","bounds","policy","sustain","decisive","verified"):
            raise ValueError("invalid U policy")
        if type(exp.get("clears",True)) is not bool:
            raise ValueError("invalid U clear policy")
        if visibility in ("reselect","strict","context") and "u" in exp:
            raise ValueError("service-time reselection uses its own credit policy")
        if t["record_mode"]=="standard" and exp.get("u","raw") not in ("original","raw","sustain","policy"):
            raise ValueError("full TAGE has per-branch usefulness")
    if sc is None:
        return
    if isinstance(sc,dict) and "minimal" in sc:
        if (t["start"]!="response" or f["history"]["update"]!="per_branch" or
                not f["compact_transport"] or f["pipeline"]["stage_capacity"]!=2 or f["fetch_width"]!=8):
            raise ValueError("minimal correction needs the bounded eight-slot per-branch response")
        from .minsc import check
        return check(sc,t)
    if not isinstance(sc,dict) or not sc or set(sc)-{
            "mode","history","rows","bits","prior","gate","train","partition","scope","storage",
            "suffix","extra_cycle","adaptive","index","forward","integrate","max_conf","protect",
            "unit","banks","reindex","local","learn","trust","early_bypass","lanes","stripe",
            "offsets","normalize","residual_free","pipeline","solitary","require_disagreement","guard_early",
            "calibration","protect_u","support","discount","selector","first_lanes","snoop","disputed_only",
            "train_tie","pivot","gate_taken","walsh","nominate","qualifier","count_signs"}:
        raise ValueError("invalid statistical corrector")
    if "selector" in sc:
        from .selection import check
        check(sc,t)
    if "count_signs" in sc and (sc["count_signs"] is not True or sc.get("bits")!=2
            or sc.get("mode","direction")!="direction" or sc.get("unit","lanes")!="lanes"
            or sc.get("walsh") or sc.get("integrate","none")!="none" or sc.get("disputed_only")
            or sc.get("residual_free") or len(sc.get("history",())) not in (4,6)):
        raise ValueError("use four or six direct W2 direction signs")
    if "qualifier" in sc and (sc["qualifier"] not in ("route","all","except","pair","sign","bound","deep")
            or sc.get("bits") not in (2,3) or sc.get("count_signs")
            or sc.get("bits")==2 and sc["qualifier"]!="sign"
            or sc["qualifier"]=="deep" and sc.get("support")!="deep"
            or sc.get("mode","direction")!="direction" or sc.get("unit","lanes")!="lanes"
            or sc.get("walsh") or sc.get("adaptive") or sc.get("integrate")=="votes"
            or (exp or {}).get("u")=="policy"
            or (visibility in ("strict","context") and sc["qualifier"]!="bound")):
        raise ValueError("early gating needs original W3 votes, or W2 for the sign bound")
    if "nominate" in sc and (sc["nominate"] not in ("pf","paf","pbf","pabf","open")
            or sc.get("mode","direction")!="direction" or sc.get("unit","lanes")!="lanes"
            or visibility in ("strict","context") or (exp or {}).get("u")=="policy"
            or (t["record_mode"]=="exit_packed" and not t["exit_tage_merge"])):
        raise ValueError("nomination masks need the original lookup and uncut predictions")
    if "walsh" in sc and (sc["walsh"] is not True or sc.get("lanes") not in (1,2)
            or sc.get("stripe",True) or "first_lanes" in sc or "selector" in sc
            or not isinstance(sc.get("history"),list) or len(sc["history"])*sc["lanes"]!=8
            or sc.get("mode","direction")!="direction" or sc.get("residual_free")
            or sc.get("disputed_only")):
        raise ValueError("Walsh sharing needs four pairs or eight scalar physical-slot weights")
    if "pivot" in sc and (sc["pivot"] not in ("exit","dispute","weak","absent","rare") or sc.get("first_lanes")!=1):
        raise ValueError("a disputed lane uses one program-order counter")
    if "first_lanes" in sc and (type(sc["first_lanes"]) is not int or sc["first_lanes"] not in (1,2)
            or sc.get("lanes") != sc["first_lanes"] or sc.get("stripe",True)
            or visibility in ("strict","context") or (exp or {}).get("u")=="policy"):
        raise ValueError("program-order correction needs 1 or 2 unstriped lanes and saved addresses")
    if any(type(sc.get(k,False)) is not bool for k in ("snoop","disputed_only","train_tie")):
        raise ValueError("invalid service policy flag")
    if sc.get("train_tie") and not sc.get("disputed_only"):
        raise ValueError("train_tie is an independent-disagreement bootstrap")
    if sc.get("snoop") and (not sc.get("history") or sc.get("reindex") or sc.get("storage")=="rf" or (exp or {}).get("reread")
            or sc.get("residual_free") or sc.get("forward",0)):
        raise ValueError("broadcast training needs original coordinates and operands")
    if sc.get("disputed_only") and (sc.get("mode","direction")!="direction" or sc.get("partition")=="sign"
            or sc.get("residual_free") or visibility in ("strict","context")):
        raise ValueError("disagreement updates need the unpartitioned direction sum")
    if visibility=="reselect" or ((exp or {}).get("u")=="policy" and
            (sc.get("mode")=="alternate" or sc.get("scope") in ("disagree","short","middle","notlast"))):
        raise ValueError("unavailable counterfactual or corrected cutoff")
    for key,valid in (("mode",("direction","error","votes","alternate","untagged","partial")), ("partition",("sign","none")),
                      ("scope",("all","tag","base","disagree","winner","advance","short","middle","notlast")),
                      ("protect",("none","last","multi","biased","consensus")),
                      ("storage",("snapshot","rf")),("suffix",("reveal","closed")),
                      ("unit",("lanes","duel","base")),
                      ("learn",("all","eligible","error","wrong")),
                      ("index",("fold","skew","scatter","start","bim","bank")),("integrate",("none","votes","bim","tag"))):
        if key in sc and sc[key] not in valid:
            raise ValueError("invalid corrector."+key)
    if "gate_taken" in sc and sc.get("adaptive"):
        raise ValueError("a second static threshold cannot be adaptive")
    for key,lo,hi in (("bits",2,8),("prior",0,32),("gate",0,255),("gate_taken",0,255),("train",0,255),
                      ("extra_cycle",0,1),("forward",0,8),("max_conf",1,4),("trust",-3,7)):
        if key in sc and not (type(sc[key]) is int and lo<=sc[key]<=hi):
            raise ValueError("invalid corrector."+key)
    if any(type(sc.get(k,False)) is not bool for k in ("adaptive","solitary","require_disagreement","guard_early")):
        raise ValueError("invalid qualification flag")
    if sc.keys() & {"solitary","require_disagreement","guard_early"} and (sc.get("unit","lanes")!="lanes"
            or (exp or {}).get("u")=="policy" or visibility in ("strict","context")):
        raise ValueError("request gate requires predecoded eligibility and original alternate")
    if "lanes" in sc or "stripe" in sc:
        if (type(sc.get("lanes")) is not int or sc["lanes"] not in (1,2,4,8)
                or type(sc.get("stripe",True)) is not bool or sc.get("unit","lanes")!="lanes"
                or sc.get("mode") in ("alternate","votes")):
            raise ValueError("physical lane sharing requires per-slot SC scores")
    if "early_bypass" in sc and (type(sc["early_bypass"]) is not bool or sc.get("extra_cycle")!=1):
        raise ValueError("early bypass needs a two-cycle correction path")
    if "pipeline" in sc and (sc["pipeline"] not in ("raw","stale") or sc.get("extra_cycle")!=1
            or t["start"]!="response" or f["history"]["update"]!="per_branch" or
            not f["compact_transport"] or f["pipeline"]["stage_capacity"]!=2):
        raise ValueError("overlapped correction requires a two-stage per-branch response")
    if "local" in sc:
        local=sc["local"]
        if (not isinstance(local,dict) or set(local)!={"rows","tables"} or type(local["rows"]) is not int
            or local["rows"] not in (8,16,32,64,128) or not isinstance(local["tables"],list)
            or not local["tables"] or any(type(i) is not int or not 0<=i<len(sc.get("history",[]))
                                         or not 1<=sc["history"][i]<=24 for i in local["tables"])
            or sc.get("reindex") or sc.get("index") in ("bim","bank") or t["start"]!="response"):
            raise ValueError("local tables need independent folds and retained addresses")
    if type(sc.get("reindex",False)) is not bool or (sc.get("reindex") and visibility in ("strict","context")):
        raise ValueError("reindex uses the ordinary prediction history pointer")
    if ((visibility in ("strict","context") or (exp or {}).get("u")=="policy")
            and sc.get("protect","none")!="none"):
        raise ValueError("gate protection unavailable on counterfactual or fresh service")
    if sc.get("unit","lanes")!="lanes" and ((exp or {}).get("u")=="policy"
            or sc.get("mode")=="votes" or sc.get("integrate") in ("votes","bim")
            or t.get("exit_tage_chooser") or (t["sequence"] or {}).get("agree") or sc.get("protect")):
        raise ValueError("disputed-slot learner needs two raw candidates")
    if "trust" in sc and (exp or {}).get("u")=="policy":
        raise ValueError("policy credit cannot reuse primary calibration on a different owner")
    if "calibration" in sc and ("trust" not in sc or sc["calibration"] not in
                                ("bank","choice","direction","response","default")):
        raise ValueError("calibration needs an indexed reliability supervisor")
    if "support" in sc and (sc["support"] not in ("tail","consensus","quorum","deep")
            or sc.get("mode","direction")!="direction" or sc.get("unit","lanes")!="lanes"
            or ((exp or {}).get("u")=="policy" and
                (t["record_mode"]!="standard" or sc["support"]!="deep"))):
        raise ValueError("weight support requires primary per-lane direction votes")
    if "discount" in sc and (sc["discount"] not in ("dissent","lowu","bound","loose","terminal")
            or sc.get("mode","direction")!="direction" or sc.get("unit","lanes")!="lanes"
            or (exp or {}).get("u")=="policy" or visibility in ("strict","context")
            or (t["record_mode"]=="standard" and sc["discount"] not in ("dissent","lowu"))):
        raise ValueError("prior discount requires the original disputed prediction and owner")
    if "protect_u" in sc and (type(sc["protect_u"]) is not int or not 1<=sc["protect_u"]<=3 or
            sc.get("unit","lanes")!="lanes" or visibility in ("strict","context") or (exp or {}).get("u")=="policy"):
        raise ValueError("U protection needs the original tagged owner")
    if sc.get("mode") in ("untagged","partial") and (sc.get("unit","lanes")!="lanes" or
            (exp or {}).get("u")=="policy" or visibility in ("strict","context")):
        raise ValueError("counter projection needs the uncompressed prediction row")
    if sc.get("mode") in ("votes","alternate","untagged","partial"):
        if "history" in sc or "rows" in sc or sc.get("adaptive") or sc.get("integrate") in ("bim","tag"):
            raise ValueError("existing-hit voting has no tables or adaptive gate")
    else:
        hs=sc.get("history")
        if not isinstance(hs,list) or not 1<=len(hs)<=8 or any(type(h) is not int or not 0<=h<=64 for h in hs):
            raise ValueError("corrector.history must name 1..8 lengths in 0..64")
        if sc.keys() & {"offsets","normalize","residual_free"}:
            offsets=sc.get("offsets",[0]*len(hs))
            if (not isinstance(offsets,list) or len(offsets)!=len(hs) or
                    any(type(n) is not int or n<0 or n+h>64 for n,h in zip(offsets,hs)) or
                    type(sc.get("normalize",0)) is not int or not 0<=sc.get("normalize",0)<=7 or
                    type(sc.get("residual_free",False)) is not bool or
                    sc.get("index") in ("bank","bim") or sc.get("local")):
                raise ValueError("SC history segments require independent global addresses")
            if sc.get("residual_free") and (sc.get("mode","direction")!="direction" or
                    sc.get("partition")=="sign" or sc.get("integrate","none")!="none" or
                    sc.get("storage")=="rf" and visibility not in ("strict","context")):
                raise ValueError("independent training needs unpartitioned direction weights")
        rows=sc.get("rows")
        rows=rows if isinstance(rows,list) else [rows]*len(hs)
        if len(rows)!=len(hs) or any(type(r) is not int or r<2 or r & (r-1)
                                    or r>f["bim"]["entries"]//8 for r in rows):
            raise ValueError("SC depths must be powers of two within the existing BIM scrub interval")
        if (t["training"] or {}).get("visibility") in ("strict","context") and sc.get("storage")!="rf":
            raise ValueError("snapshot-free SC requires live RF operands")
        if sc.get("integrate")=="bim" and (sc.get("index")!="bim" or hs!=[0]
                or rows!=[f["bim"]["entries"]//8] or sc.get("storage")=="rf" or
                visibility in ("all","reselect") or (t["training"] or {}).get("base")=="register"):
            raise ValueError("shared BIM word needs identical PC-only SRAM geometry")
        if "banks" in sc or sc.get("index")=="bank" or sc.get("integrate")=="tag":
            banks=sc.get("banks")
            if (sc.get("index")!="bank" or not isinstance(banks,list) or len(banks)!=len(hs)
                    or any(type(i) is not int or not 0<=i<len(t["tables"]) for i in banks)
                    or len(set(banks))!=len(banks)
                    or any((t["tables"][i]["entries"],t["tables"][i]["history_length"])!=(r,h)
                           for i,r,h in zip(banks,rows,hs))):
                raise ValueError("shared TAGE indices require the same histories and depths")
        if sc.get("integrate")=="tag" and (visibility not in (None,"snapshot")
                or sc.get("storage")=="rf" or not t["defer_aging"]):
            raise ValueError("joined tag masks require SRAM snapshot training with deferred age")


def fold(value, width):
    result=0
    while value:
        result ^= value
        value >>= width
    return result & ((1<<width)-1)


@dataclass(frozen=True, slots=True)
class Vote:
    # addresses and selected counters are the SRAM operands. The score and
    # intermediate signs are diagnostic. Training needs only the reduced flags.
    addresses: tuple
    weights: tuple
    raw: bool
    score: int
    gate: int
    confidence: int
    tagged: bool
    proposed: bool
    accepted: bool
    weak: bool
    near: bool
    eligible: bool = True
    disputed: bool = True
    credit: int | None = None
    rank: int | None = None
    operand: object = None


@dataclass(eq=False)
class Operands:
    """Mutable training operands in pending requests. Never alter an issued decision."""
    keys: tuple
    values: list


class Corrector:
    selector = False
    def __init__(self,spec):
        self.mode=spec.get("mode","direction")
        self.sign=spec.get("partition","none")=="sign"
        self.history=spec.get("history",[])
        self.offsets=spec.get("offsets",[0]*len(self.history))
        self.normalize=spec.get("normalize",0)
        self.residual_free=spec.get("residual_free",False)
        rows=spec.get("rows",0)
        self.rows=rows if isinstance(rows,list) else [rows]*len(self.history)
        self.bits=spec.get("bits",5)
        self.unit=spec.get("unit","lanes")
        self.duel=self.unit!="lanes"
        self.lanes=1 if self.duel else spec.get("lanes",8)
        self.first_lanes=spec.get("first_lanes")
        self.pivot=spec.get("pivot")
        self.stripe=self.lanes in (2,4) and spec.get("stripe",True)
        self.width=self.lanes<<self.sign
        self.walsh=spec.get("walsh",False)
        self.qualifier=spec.get("qualifier")
        self.count_signs=spec.get("count_signs",False)
        self.nominate=spec.get("nominate")
        self.banks=spec.get("banks",[])
        self.join=spec.get("integrate")=="tag"
        self.reindex=spec.get("reindex",False)
        self.early_bypass=spec.get("early_bypass",False)
        self.pipeline=spec.get("pipeline")
        self.learn=spec.get("learn","all")
        self.minimum=spec.get("trust")
        self.calibration=spec.get("calibration","default")
        self.protect_u=spec.get("protect_u")
        self.support=spec.get("support")
        self.discount=spec.get("discount")
        self.key_bits={"bank":3,"choice":4,"direction":4}.get(self.calibration,5)
        self.trust=[0]*(1<<self.key_bits) if self.minimum is not None else None
        local=spec.get("local",{})
        self.local=[0]*local.get("rows",0)
        self.local_tables=local.get("tables",[])
        self.local_bits=max((self.history[i] for i in self.local_tables),default=0)
        self.live=spec.get("storage")=="rf"
        self.prior=spec.get("prior",4)
        self.index=spec.get("index","fold")
        self.scope=spec.get("scope","all")
        self.solitary=spec.get("solitary",False)
        self.require_disagreement=spec.get("require_disagreement",False)
        self.guard_early=spec.get("guard_early",False)
        self.protect=spec.get("protect","none")
        self.reveal=spec.get("suffix","reveal")=="reveal"
        self.max_conf=spec.get("max_conf",4)
        self.train_limit=spec.get("train",32)
        self.gate=spec.get("gate",6)
        self.gate_taken=spec.get("gate_taken")
        self.adaptive=spec.get("adaptive",False)
        self.adjust=0
        self.project=self.mode in ("untagged","partial")
        self.integrated=self.project or self.mode=="votes" or spec.get("integrate")=="votes"
        self.disputed_only=spec.get("disputed_only",False)
        self.train_tie=spec.get("train_tie",False)
        self.operands=None
        if spec.get("snoop"):
            from weakref import WeakSet
            self.operands=WeakSet()
        self.depth=0 if self.operands is not None else spec.get("forward",2)
        self.recent=[{} for _ in self.rows]
        # Balanced startup contributes zero for an even number of tables.
        self.values=[[(-1 if i%2 else 0)]*(n*self.width) for i,n in enumerate(self.rows)]
        if self.walsh:
            # The Walsh transform of +++- (repeated for eight) has peak 2 (4).
            # No branch starts with a strong DC offset from all reset weights.
            for i,row in enumerate(self.values):
                row[:]=[-int(i%4==3)]*len(row)
        self.last_write=None

    def local_read(self,pc):
        return self.local[(pc>>5)&(len(self.local)-1)]

    def local_update(self,pc,taken,stats):
        # One RF read and masked update at the ordinary confirmed service.
        idx=(pc>>5)&(len(self.local)-1)
        old=self.local[idx]
        new=((old<<1)|taken)&((1<<self.local_bits)-1)
        stats["sc_local_update_reads"]+=1
        if old!=new:
            self.local[idx]=new
            stats["sc_local_writes"]+=1

    def addresses(self,pc,hist,meta=None,local=None):
        if self.banks:
            return tuple(meta["locations"][bank][0][0] for bank in self.banks)
        if self.normalize:
            # Discard up to k trailing NT bits. An interior start following NT
            # can then share the earlier request's coefficient addresses.
            low=hist | (1<<self.normalize)
            hist >>= (low & -low).bit_length()-1
        result=[]
        for i,(h,n) in enumerate(zip(self.history,self.rows)):
            bits=n.bit_length()-1
            x=(local if i in self.local_tables else hist>>self.offsets[i]) & ((1<<h)-1)
            word=pc>>(2 if self.index=="start" else 5)
            if self.index=="bim":
                result.append((word^fold(x,bits)) & (n-1))
                continue
            if self.index in ("skew","scatter"):
                # Interleave history age across XOR trees to break repeated folds.
                x ^= (x >> 1) & 0x5555555555555555
                x ^= (x >> (bits+1)) & ((1<<bits)-1)
                word ^= word>>(bits+1)
            upper=word>>bits
            if self.index=="scatter":
                # Rotate wires at design time to avoid the same PC collision
                # across equal-depth banks with similar incoming histories.
                turn=3*i%bits
                upper&=n-1
                upper=(upper<<turn)|(upper>>(bits-turn))
            result.append((word^upper^fold(x,bits)) & (n-1))
        return tuple(result)

    def keys(self,addresses,slot,raw):
        """Static lane wiring. Rotate the physical slot so other banks split a colliding pair."""
        partition=self.lanes if self.sign and raw else 0
        if not self.stripe:
            col=partition+(slot & (self.lanes-1))
            return tuple(a*self.width+col for a in addresses)
        return tuple(a*self.width+partition+(((slot*9)>>(i%3)) & (self.lanes-1))
                     for i,a in enumerate(addresses))

    def early(self,weights,raw,threshold):
        """No exact sum or comparator result is available on the bypass path."""
        # Complementing a weight negates its centered vote. Positive is dissent.
        d=tuple(~w for w in weights) if raw else weights
        if self.qualifier in ("bound","deep"):
            # Drop the LSB of each weight and take the largest possible vote
            # in its signed two-bit bin. Constant cut points can be predecoded.
            return 4*sum(w>>1 for w in d)+3*len(d)>threshold
        if self.qualifier=="pair":
            return sum(w>=2 for w in d)>=2
        signs=sum(w>=0 for w in d)
        if self.qualifier=="all":
            return signs==len(d)
        if self.qualifier=="except":
            return signs>=len(d)-1
        # With k opposing signs, even saturating dissent cannot exceed 2^b k - N.
        return (signs<<self.bits)-len(d)>threshold

    def evaluate(self,addresses,slot,raw,confidence,tagged,alternate,votes=0,*,inhibit=False,provider=None,
                 discount=False):
        key=self.keys(addresses,slot,raw)
        weights=tuple(table[k] for table,k in zip(self.values,key))
        # Present the same centered direction to the sum and the support
        # check. Keep the physical operands unmodified for delayed writes.
        inputs=weights
        if self.walsh:
            inputs=tuple(~w if (i & (slot//self.lanes)).bit_count()&1 else w
                         for i,w in enumerate(weights))
        if self.count_signs:
            # Only the high bit of each W2 reaches the vote. The low bit
            # provides hysteresis at service. Constant cut points per q.
            centered=2*sum(w>=0 for w in weights)-len(weights)
        else:
            centered=2*sum(inputs)+len(inputs)
        if self.mode=="error":
            centered *= -1 if raw else 1
        strength=2*confidence-1
        if discount:
            strength=0 if self.discount=="loose" else max(1,strength-2)
        score=centered+self.prior*(strength if raw else -strength)
        if self.integrated:
            score+=votes
        if self.mode=="alternate":
            score=1 if alternate else -1
        proposed=score>0 if score else raw
        qualify=(self.scope=="all" or (self.scope=="tag" and tagged) or (self.scope=="base" and not tagged)
                 or (self.scope=="disagree" and raw!=alternate) or (self.scope=="winner" and raw)
                 or (self.scope=="advance" and not raw)
                 or (self.scope=="short" and tagged and provider in (0,1,2,3))
                 or (self.scope=="middle" and tagged and provider in (2,3))
                 or (self.scope=="notlast" and tagged and provider in (0,1,2,3,4)))
        magnitude=abs(score)
        gate=self.gate_taken if raw and self.gate_taken is not None else self.gate
        if self.qualifier not in (None,"route"):
            inhibit |= not self.early(weights,raw,gate+self.prior*strength)
            if self.qualifier=="deep" and tagged and provider in (4,5):
                # Early version of the same five-of-six late qualification.
                # Two weights supporting the primary preclude an override.
                inhibit |= sum((w>=0)==raw for w in weights)>1
        eligible=qualify and confidence<=self.max_conf and not inhibit
        change=proposed!=raw and eligible
        accepted=change and magnitude>gate
        if self.support and accepted:
            # Keep the early bypass independent of weight outputs. Only the
            # late decision needs the sign reduction or the last two votes.
            if self.support=="tail":
                accepted=any((w>=1 if proposed else w<=-2) for w in inputs[-2:])
            elif self.support=="quorum" or (self.support=="consensus" and raw==alternate) or (
                    self.support=="deep" and tagged and provider in (4,5)):
                accepted=sum((w>=0)!=proposed for w in inputs)<=1
        credit=None
        if self.trust is not None and accepted:
            source=0 if provider is None or not tagged else provider+1
            if self.calibration=="bank":
                credit=source
            elif self.calibration=="choice":
                credit=2*source+(raw!=alternate)
            elif self.calibration=="direction":
                credit=2*source+raw
            else:
                low=raw if self.calibration=="response" else confidence==1
                credit=source*4+2*(raw!=alternate)+low
            accepted=self.trust[credit]>=self.minimum
        operand=None
        if self.operands is not None:
            operand=Operands(key,list(weights))
            self.operands.add(operand)
        return Vote(key,weights,raw,score,gate,confidence,tagged,proposed,accepted,
                    magnitude<self.train_limit,change and gate-4<magnitude<=gate+4,eligible,True,credit,
                    slot if self.first_lanes else None,operand)

    def choose(self,pc,history,items,lookup,exit_mode,stats,policy=False,local=None,steered=None):
        """Parallel lane proposals followed by one first-taken encoder."""
        stats["sc_physical_reads"]+=len(self.rows)
        if not lookup or not items:
            return lookup
        addresses=self.addresses(pc,history,lookup[items[0]][1]["tage"],local)
        first=next((s for s in items if lookup[s][0]),None)
        raw_exit=None if first is None else first>>2 & 7
        redirect=self.qualifier=="route" and first!=(steered if steered in items else None)
        if redirect:
            stats["sc_route_veto"]+=1
        if self.duel:
            return self._duel(items,lookup,exit_mode,addresses,raw_exit,stats)
        candidates=None
        if self.nominate:
            from .selection_inputs import features
            exits=features(items,lookup,exit_mode).exits
            candidates={s for code,s in zip("pabf",exits) if code in self.nominate}
            if self.nominate=="open":
                candidates=set(range(8))
        pivot=None
        if self.pivot:
            # All lanes share the early address. Only the selected branch
            # consumes the vote and can train it. No suffix label is required.
            if self.pivot=="exit":
                pivot=first or items[0]
            else:
                for branch in items:
                    m=lookup[branch][1]["tage"]
                    s=branch>>2 & 7
                    bit=branch==first
                    a=m["alternate_exit"]==s if exit_mode else m["alt_taken"]
                    b=m["bim"][1]>=2
                    i=m["provider"]
                    if self.pivot=="weak":
                        weak=i is None or (m["saved"][i][1] in ((-1,0) if exit_mode else (3,4)))
                        test=weak
                    elif self.pivot=="dispute":
                        test=bit!=a or bit!=b
                    else:
                        test=not (bit or a or b)
                    if test:
                        pivot=branch
                        break
                    if bit:
                        break
                if pivot is None and self.pivot in ("weak","dispute","rare"):
                    pivot=first or items[0]
        winner=other=None
        for ordinal,branch in enumerate(items):
            primary,info=lookup[branch]
            slot=branch>>2 & 7
            m=info["tage"]
            bank=m["provider"]
            tagged=bank is not None
            base=m["bim"][1]
            confidence=1+int(base in (0,3))
            raw=primary
            votes=2*base-3
            if exit_mode:
                alternate=m["alternate_exit"]==slot
                # Snapshot only the raw exit for TAGE. Use pre-compaction hits
                # as combinational inputs when projecting the suffix and voting.
                tag_votes=m.pop("sc_hits",())
                tagged=False
                for s,c in tag_votes:
                    if slot<=s:
                        sign=c>=0 and s==slot
                        confidence=abs(2*c+1)//2+1
                        votes+=(2*confidence-1)*(1 if sign else -1)
                        tagged=True
                        if self.reveal and raw_exit is not None and slot>raw_exit:
                            raw=sign
                if self.reveal and not tagged and raw_exit is not None and slot>raw_exit:
                    raw=base>=2
                if self.project:
                    # Treat resident counters as untagged votes. A weak partial
                    # match cannot become a provider or earn training credit.
                    votes=sum((1 if end==slot and value>=0 else -1)*(2 if value in (-4,3) else 1)
                              for end,value in m.pop("sc_project") if slot<=end)
            else:
                alternate=m["alt_taken"]
                if tagged:
                    c=m["saved"][bank][1]
                    confidence=abs(2*c-7)//2+1
                if self.project:
                    votes=sum((1 if e[1]>=4 else -1)*(2 if e[1] in (0,7) else 1)
                              for i,e in enumerate(m["saved"]) if e and (
                                  self.mode=="untagged" or not ((e[0]^m["locations"][i][1])&3)))
                elif self.integrated:
                    votes+=sum(2*e[1]-7 for i,e in enumerate(m["saved"])
                               if e and e[0]==m["locations"][i][1])
            inhibit=(bank==5 and (self.protect=="last" or (self.protect=="multi" and len(items)>1)
                                  or (self.protect=="biased" and base in (0,3)))) or (
                self.protect=="consensus" and tagged and raw==alternate and (base>=2)==raw)
            inhibit |= redirect or self.solitary and len(items)>1 or self.require_disagreement and raw==alternate
            if candidates is not None:
                # Compare every mask with the same one-hot raw prior. A
                # previously hidden suffix must win an explicit positive vote.
                m.pop("selection_hits",None)
                raw=slot==raw_exit
                inhibit |= slot not in candidates
            inhibit |= self.guard_early and branch != items[-1] and not (raw or alternate)
            if self.protect_u is not None and bank is not None and tagged:
                inhibit |= m["saved"][bank][2]>=self.protect_u
            discount=False
            if self.discount and raw!=alternate and tagged and bank is not None:
                # Only discount the original owner's contribution. A negative
                # bound cannot claim (or give up) a later suffix.
                owner,c,u=m["saved"][bank]
                if not exit_mode or slot<=owner.slot:
                    if self.discount in ("dissent","lowu"):
                        discount=self.discount=="dissent" or u<=1
                    else:
                        discount=c<0 and u<=1 and (self.discount!="terminal" or slot==owner.slot)
            if (branch!=pivot if self.pivot else self.first_lanes and ordinal>=self.first_lanes):
                v=Vote((),(),raw,0,0,confidence,tagged,raw,False,False,False,False,False)
            else:
                lane=0 if self.pivot else ordinal if self.first_lanes else slot
                v=self.evaluate(addresses,lane,raw,confidence,tagged,alternate,votes,inhibit=inhibit,provider=bank,
                                discount=discount)
            result=v.proposed if v.accepted else raw
            if policy:
                # Second reduction on the same wide row, with the owner removed.
                # All sign partitions were read concurrently. No future lookup.
                alt=alternate
                alt_conf=1+int(base in (0,3))
                total=2*base-3
                if exit_mode:
                    has=False
                    later=(self.reveal and m["alternate_exit"] is not None and slot>m["alternate_exit"])
                    if later:
                        alt=base>=2
                    for s,c in tag_votes[:-1]:
                        if slot<=s:
                            has=True
                            alt_conf=abs(2*c+1)//2+1
                            sign=c>=0 and s==slot
                            total+=(2*alt_conf-1)*(1 if sign else -1)
                            if later:
                                alt=sign
                else:
                    has=m["alt"] is not None
                    if has:
                        alt_conf=abs(2*m["saved"][m["alt"]][1]-7)//2+1
                    if self.integrated and tagged:
                        total=votes-(2*m["saved"][bank][1]-7)
                # The raw shorter hit has its own history qualification.
                second=self.evaluate(addresses,slot,alt,alt_conf,has,alt,total,provider=m.get("alt"))
                alt_result=second.proposed if second.accepted else alt
                if alt_result and other is None:
                    other=slot
                m["sc_pivot"]=result==primary and alt_result==alternate
            if result and winner is None:
                winner=slot
            m["sc_vote"]=v
            m["sc_raw_exit"]=raw_exit
            if exit_mode:
                m["sc_stop"]=result
            lookup[branch]=(result,info)
        for branch in items:
            lookup[branch][1]["tage"]["sc_exit"]=winner
            lookup[branch][1]["tage"]["sc_last"]=items[-1]>>2 & 7
            if policy:
                lookup[branch][1]["tage"]["sc_alt"]=other
        stats["sc_reads"]+=len(self.rows)
        stats["sc_lanes"]+=len(items)
        return lookup

    @staticmethod
    def _pivot(p,a):
        if p==a:
            return None
        return min(s for s in (p,a) if s is not None)

    def wait_for_correction(self,lookup):
        """Only eligibility through the raw exit, never the late score or winner."""
        if not self.early_bypass:
            return True
        for pc,(_,info) in lookup.items():
            m=info["tage"]
            if "sc_vote" in m and m["sc_vote"].eligible:
                return True
            if m.get("sc_raw_exit")==pc>>2 & 7:
                break
        return False

    def _duel(self,items,lookup,exit_mode,addresses,p,stats):
        """The first observable disagreement selects between two entire successors."""
        lanes={b>>2 & 7:lookup[b][1]["tage"] for b in items}
        if self.unit=="base":
            a=next((s for s,m in lanes.items() if m["bim"][1]>=2),None)
        elif exit_mode:
            a=lanes[next(iter(lanes))]["alternate_exit"]
        else:
            a=next((s for s,m in lanes.items() if m["alt_taken"]),None)
        pivot=self._pivot(p,a)
        winner=p
        if pivot is not None:
            m=lanes[pivot]
            c=m["bim"][1]
            conf=1+int(c in (0,3))
            bank=m["provider"]
            tagged=bank is not None
            if exit_mode:
                tagged=False
                for end,value in m["sc_hits"]:
                    if pivot<=end:
                        conf=abs(2*value+1)//2+1
                        tagged=True
            elif tagged:
                conf=abs(2*m["saved"][bank][1]-7)//2+1
            v=self.evaluate(addresses,pivot,p==pivot,conf,tagged,a==pivot,provider=bank)
            if v.accepted:
                winner=a
            stats["sc_contests"]+=1
        for branch in items:
            s=branch>>2 & 7
            m=lanes[s]
            m.pop("sc_hits",None)
            # Only the disputed bit trains. A later lane reached after an NT
            # uses the selected suffix and cannot cast a second deciding vote.
            raw=winner==s
            vote=v if s==pivot else Vote((),(),raw,0,0,0,False,raw,False,False,False,False,False)
            m.update(sc_vote=vote,sc_raw_exit=p,sc_exit=winner,sc_last=items[-1]>>2 & 7)
            if exit_mode:
                m["sc_stop"]=raw
            lookup[branch]=(raw,lookup[branch][1])
        stats["sc_reads"]+=len(self.rows)
        stats["sc_lanes"]+=len(items)
        return lookup

    def recover(self,v,tage,start,history,slot):
        """Only prediction-time flags, selected weights and request key cross service."""
        if not v.disputed:
            return v
        rows=(tuple(tage.location(i,start,history)[0] for i in self.banks)
              if self.banks else self.addresses(start,history))
        return replace(v,addresses=self.keys(rows,v.rank if self.first_lanes else slot,v.raw))

    def train(self,v,taken,stats,cycle=None,*,current=False,tage=None,slot=None):
        if self.walsh:
            assert slot in range(8), "resolved physical slot required"
        if not v.disputed:
            return
        if v.credit is not None:
            old=self.trust[v.credit]
            self.trust[v.credit]=max(-8,min(7,old+(1 if v.proposed==taken else -1)))
            stats["sc_trust_events"]+=1
            stats["sc_trust_writes"]+=old!=self.trust[v.credit]
        if self.adaptive and v.near:
            # Only train the margin controller on a nearby disagreement.
            self.adjust+=1 if v.proposed!=taken else -1
            if abs(self.adjust)>=15:
                self.gate=max(0,min(255,self.gate+(1 if self.adjust>0 else -1)))
                self.adjust=0
        prediction,weak=v.proposed,v.weak
        if self.residual_free:
            centered=2*sum(v.weights)+len(v.weights)
            prediction,weak=centered>0,abs(centered)<self.train_limit
        if self.disputed_only:
            independent=2*sum(v.weights)+len(v.weights)
            if (not independent and not self.train_tie) or (independent and (independent>0)==v.raw):
                return
        elif not self.rows or (prediction==taken and not weak):
            return
        if ((self.learn=="eligible" and not v.eligible) or (self.learn=="wrong" and v.proposed==taken)
                or (self.learn=="error" and v.raw==taken and v.proposed==taken)):
            stats["sc_filtered"]+=1
            return
        if cycle is not None:
            assert self.last_write!=cycle, "second SC update in one cycle"
            self.last_write=cycle
        stats["sc_updates"]+=1
        increment=(v.raw!=taken if self.mode=="error" else taken)
        limit=1<<(self.bits-1)
        for i,(table,recent,k,saved) in enumerate(zip(self.values,self.recent,v.addresses,v.weights)):
            if current:
                operand=saved
            elif self.operands is not None:
                operand=v.operand.values[i]
                assert operand==table[k], "lost weight forwarding"
            elif self.live:
                operand=table[k]
                stats["sc_live_reads"]+=1
            else:
                operand=recent.get(k,saved)
                stats["sc_forward"]+=k in recent
                stats["sc_stale"]+=operand!=table[k]  # Diagnostic only.
            step=increment
            if self.walsh and (i & (slot//self.lanes)).bit_count()&1:
                step=not step
            value=max(-limit,min(limit-1,operand+(1 if step else -1)))
            if value==operand:
                stats["sc_silent"]+=1
                continue
            if self.depth and not self.live:
                if k not in recent and len(recent)==self.depth:
                    del recent[next(iter(recent))]
                recent[k]=value
            table[k]=value
            if self.operands is not None:
                for snapshot in self.operands:
                    if snapshot.keys[i]==k:
                        snapshot.values[i]=value
                        stats["sc_broadcasts"]+=1
            if self.join:
                # Same confirmed branch, common row. The weight mask alone
                # leaves tag identities and in-flight guards intact.
                bank=self.banks[i]
                if bank in tage.busy:
                    assert tage.join_rows[bank]==k//self.width, "shared 1W masks require the same row"
                stats["sc_mask_joins"]+=bank in tage.busy
                tage.busy.add(bank)
            stats["sc_writes"]+=1

    def live_train(self,start,history,slot,taken,meta,stats):
        """Train the present function using only the reconstructed evidence."""
        local=None
        if self.local:
            local=self.local_read(start)
            self.local_update(start,taken,stats)
        raw=meta["winner"]==slot
        base=meta["bim"][1]
        votes=2*base-3
        confidence=1+int(base in (0,3))
        if self.reveal and meta["winner"] is not None and slot>meta["winner"]:
            raw=base>=2
        tagged=False
        for s,c in meta["sc_hits"]:
            if slot<=s:
                tagged=True
                confidence=abs(2*c+1)//2+1
                sign=c>=0 and s==slot
                votes+=(2*confidence-1)*(1 if sign else -1)
                if self.reveal and meta["winner"] is not None and slot>meta["winner"]:
                    raw=sign
        alternate=meta["bim_exit" if self.unit=="base" else "alternate_exit"]
        # Read in parallel with live TAGE even when the pivot later vetoes use.
        stats["sc_live_reads"]+=len(self.rows)
        if self.duel:
            if slot!=self._pivot(meta["winner"],alternate):
                return
            raw=meta["winner"]==slot
        v=self.evaluate(self.addresses(start,history,meta,local),slot,raw,confidence,tagged,alternate==slot,votes,
                        provider=meta["provider"])
        stats["sc_live_service"]+=1
        self.train(v,taken,stats,current=True,slot=slot)

    @staticmethod
    def record(m,slot,taken,stats,prefix=""):
        """Measure on published lanes. Compare first exits only over provable evidence."""
        v=m["sc_vote"]
        stats[prefix+"sc_reached"]+=1
        stats[prefix+"sc_eligible"]+=v.eligible
        stats[prefix+"sc_trust_blocked"]+=v.credit is not None and not v.accepted
        stats[prefix+"sc_attempt"]+=v.proposed!=v.raw
        stats[prefix+"sc_accepted"]+=v.accepted
        stats[prefix+"sc_raw_errors"]+=v.raw!=taken
        stats[prefix+"sc_final_errors"]+=(v.proposed if v.accepted else v.raw)!=taken
        kind="tag" if v.tagged else "base"
        stats[prefix+"sc_"+kind+"_reached"]+=1
        if v.accepted:
            result="fixed" if v.raw!=taken else "harmed"
            stats[prefix+"sc_"+result]+=1
            stats[prefix+"sc_"+kind+"_"+result]+=1
            stats[prefix+f"sc_C{v.confidence}_{result}"]+=1
        raw,final=m["sc_raw_exit"],m["sc_exit"]
        if not (taken or final==slot or m["sc_last"]==slot):
            return
        stats[prefix+"sc_decisions"]+=1
        if raw==final:
            return
        stats[prefix+"sc_changed"]+=1
        if raw is not None and final is not None:
            stats[prefix+"sc_slot_change"]+=1
        if not taken and m["sc_last"]!=slot and (raw is None or raw>slot):
            stats[prefix+"sc_inconclusive"]+=1
        else:
            label=slot if taken else None
            event="rescue" if final==label else "damage" if raw==label else "different_wrong"
            stats[prefix+"sc_exit_"+event]+=1
            if event=="rescue" and raw is not None and raw<slot:
                stats[prefix+"sc_prefix_rescue"]+=1

def transport(spec,exit_mode):
    """Per-conditional training field and its request-shared address component."""
    if "minimal" in spec:
        # The existing direction bit carries stop. Raw = winner == serviced slot.
        assert exit_mode
        if "metadata" in spec:
            from .metasc import widths
            return widths(spec)[0],0
        return 0,0
    if "selector" in spec:
        from .selection import transport as selector_transport
        return selector_transport(spec,exit_mode)
    sc=Corrector(spec)
    shared=0 if sc.reindex else sum(n.bit_length()-1 for h,n in zip(sc.history,sc.rows) if h)
    lane=int(exit_mode)+(sc.first_lanes or 0).bit_length()  # ordinal or inactive
    lane+=int(sc.disputed_only)
    if sc.rows:
        lane+=2+int(sc.adaptive)+int(sc.duel)  # proposal sign, weak, near gate, disputed
        lane+=int(sc.sign or sc.mode=="error" or sc.learn=="error")
        lane+=int(sc.learn=="eligible")
        if not sc.live:
            lane+=len(sc.rows)*sc.bits
    if sc.trust is not None:
        lane+=sc.key_bits+1+int(not sc.rows)  # key, valid and proposal if not already transported
    return shared+lane,shared


def structures(spec,reg,ram):
    if "minimal" in spec:
        from .minsc import structures as minimal_structures
        return minimal_structures(spec,reg,ram)
    if "selector" in spec:
        from .selection import structures as selector_structures
        return selector_structures(spec,reg,ram)
    sc=Corrector(spec)
    for i,n in enumerate(sc.rows):
        width=sc.width*sc.bits
        if sc.live:
            reg(f"sc{i}_live","direction",width,n)
            reg(f"sc{i}_output","direction",width)
        else:
            if spec.get("integrate") not in ("bim","tag"):
                ram(f"sc{i}_weights","direction",n,width)
            if sc.depth:
                location=(n*sc.width).bit_length()-1
                reg(f"sc{i}_forward","direction",sc.depth*(location+sc.bits+1)+(sc.depth-1).bit_length())
    if sc.adaptive:
        reg("sc_adapter","direction",13)
        reg("sc_gate_at_read","direction",8)
    if sc.trust is not None:
        reg("sc_trust","direction",4,len(sc.trust))
        # First response uses the colliding key, valid and pre-write permission.
        # During backpressure reuse that register as eight frozen lane permissions.
        reg("sc_old_allow","direction",8)
    if sc.local:
        reg("sc_local_live","direction",sc.local_bits,len(sc.local))
    if spec.get("extra_cycle"):
        # Hold uncut TAGE decisions, reduced scores and valid bits one extra response cycle.
        peak=7*sc.prior+len(sc.rows)*((1<<sc.bits)-1)+45*sc.integrated
        reg("sc_stage","frontend",8*(peak.bit_length()+4)+12)

def claim_grade(claim,slot,taken,last):
    """Compare one raw claim (end inclusive, terminal sign) to confirmed evidence."""
    end,positive=claim
    if taken:
        return slot==end if positive else slot>end
    if end<=slot or last:
        return not positive
    return None


def usefulness(policy,meta,provider,taken,covered):
    """One U decision per proven interval. Unknown proposals never earn an exact win."""
    s, winner, alternate = meta["slot"], meta["winner"], meta["alternate_exit"]
    last=s==meta.get("last_slot")
    if policy in ("decisive","verified"):
        if not provider[1]:
            # A suffix outside this bound cannot diminish verified suppression.
            # Verified counts the raw claim. Decisive requires P to affect the exit.
            return covered if policy=="verified" or winner!=alternate else 0
        if not taken and not last:
            return 0
        return covered
    if policy=="sustain":
        return 2 if covered==1 else covered
    if policy in ("exact","policy"):
        if not (taken or last):
            return 0
        target=s if taken else None
        raw=int(winner==target)-int(alternate==target)
        if policy=="policy" and "sc_exit" in meta:
            corrected=int(meta["sc_exit"]==target)-int(meta["sc_alt"]==target)
            return raw if raw==corrected else 0
        return raw
    if policy in ("first","front"):
        # The first disagreement of two complete policies is known even if the
        # suffix is not. Never count an earlier common miss as a difference.
        if winner==alternate:
            return 0
        pivot=min(x for x in (winner,alternate) if x is not None)
        if pivot>s or policy=="front" and pivot>provider[0]:
            return 0
        return 1 if (winner==pivot)==(taken and pivot==s) else -1
    if policy in ("raw","common","bounds"):
        a=meta["peer"]
        if a is None:
            # BIM is an exact claim, including complete conditional fall-through.
            a=(alternate,True) if alternate is not None else (7,False)
        if policy=="common":
            end=min(provider[0],a[0],s)
            pvote=provider[1] and provider[0]==end
            avote=a[1] and a[0]==end
            actual=taken and end==s
            return int(pvote==actual)-int(avote==actual)
        if policy=="bounds" and not (provider[1] or a[1]):
            # A shorter true bound beats an overextended false one only if its
            # removal actually changes a correct effective decision.
            if winner==alternate or not taken:
                return 0
            exact=int(winner==s)-int(alternate==s)
            return exact if exact==int(provider[0]<s)-int(a[0]<s) else 0
        p=claim_grade(provider,s,taken,last)
        q=claim_grade(a,s,taken,last)
        return 0 if p is None or q is None else int(p)-int(q)
    return covered

