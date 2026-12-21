"""Opt-in packed exit selection. Predictions use old data, BTQ service issues one vector."""
from dataclasses import dataclass, replace
from weakref import WeakSet

from .selection_inputs import features, F
from .selection_rules import CONTEXT_ROWS, clip, context_index, decide, delta, fields, labels, strength, validate
from .statistical import Corrector, Vote


def check(sc, t):
    spec = sc["selector"]
    if not isinstance(spec,dict) or set(spec) - {
        "mode","rule","credit","context","prior","scale","gate","train","margin","complete",
        "confidence","alternate","adaptive","bypass","shadow","generate","calibrate","shield","penalize_cut",
        "filter","lead","coordinate","qualify","columns","guard_from","early_weak","residue",
        "reject_negative","skip_all_wrong","issued_loss","early_scores","live_pivot","pack_stage"}:
        raise ValueError("unknown exit selector option")
    validate(spec)
    if "pack_stage" in spec and (spec["pack_stage"] is not True or not sc.get("reindex")
            or t["record_mode"]!="exit_packed" or not t["exit_tage_merge"] or not t.get("sequence")
            or t.get("exit_tage_chooser") or (t["training"] or {}).get("visibility","snapshot")!="snapshot"
            or not spec.get("early_scores") or spec.get("filter")!="weak"
            or set(spec)-{"pack_stage","filter","lead","early_weak","early_scores"}):
        raise ValueError("40-bit stage reuses issued signed merge P/A and requires the weak T1 gate")
    if spec.get("reject_negative","none") not in ("none","all","deep") or (
            "skip_all_wrong" in spec and (spec["skip_all_wrong"] is not True
            or spec.get("mode","pabf")!="pabf" or spec.get("rule","independent")!="independent")):
        raise ValueError("absolute qualification and complete loser filter")
    pair_code=spec.get("mode") in ("relative","tournament") and spec.get("rule")=="dispute"
    if "live_pivot" in spec and ((spec["live_pivot"] is not True and spec["live_pivot"] not in ("prefix","chosen")) or not pair_code or
            (t["training"] or {}).get("visibility")!="context" or spec.get("complete") or "generate" in spec):
        raise ValueError("live pivot requires first-disagreement credit and ordered request boundaries")
    absolute=spec.get("mode","pabf")=="pabf" and spec.get("rule","independent")=="independent"
    if "early_scores" in spec and (not sc.get("early_bypass") or sc.get("pipeline")!="raw"
            or sc.get("bits")!=3 or len(sc.get("history",()))!=3 or spec.get("lead",0)<1
            or not absolute or spec["early_scores"] not in ("high","full")
            or spec.get("prior","none")!="none" or spec.get("coordinate","source")!="source"
            or spec.get("context","none")!="none" or "residue" in spec or not spec.get("early_weak")):
        raise ValueError("early lead requires three parallel W3 source rows and a weak gate")
    if "issued_loss" in spec and (spec["issued_loss"] is not True or not absolute or "calibrate" in spec
            or spec.get("adaptive") or spec.get("shadow") or "qualify" in spec):
        raise ValueError("issued-loss training needs a fixed qualification gate on absolute scores")
    if "residue" in spec and (spec["residue"] not in ("row","field","late") or not sc.get("reindex") or not absolute
            or sc.get("history")!=[0,4,16] or sc.get("index")!="start"
            or max(bank["history_length"] for bank in t["tables"])<64):
        raise ValueError("older-history residues require reindexed H0/4/16 W vectors and H64")
    if sc.get("reindex") and (sc.get("storage")!="rf" or spec.get("context","none")!="none"
            or not (absolute or pair_code)
            or spec.get("coordinate","source")!="source" or "calibrate" in spec or spec.get("adaptive")
            or spec.get("credit","all")!="all" or spec.get("complete") or "banks" in sc):
        raise ValueError("compact credit requires live T1 or first-dispute fields and no extra table key")
    if (set(sc)-{"selector","history","rows","bits","index","storage","extra_cycle","pipeline","early_bypass","reindex",
                 "integrate","banks"} or sc.get("bits") not in (2,3,4)
            or spec.get("alternate","effective") not in ("effective","raw","decisive","suffix","stable")
            or spec.get("generate","none") not in ("none","first","next","both","unoffered","consensus","fill")
            or spec.get("coordinate","source") not in ("source","rank")
            or spec.get("coordinate")=="rank" and spec.get("mode","pabf")!="pabf"
            or spec.get("qualify","owner") not in ("owner","pivot","effective")
            or "qualify" in spec and "filter" not in spec
            or "early_weak" in spec and (spec["early_weak"] is not True or
                spec.get("filter") not in ("weak","unproven","new") or "qualify" in spec)
            or "columns" in spec and (spec.get("mode")!="veto" or spec["columns"] not in (4,8)
                                       or spec.get("context","none")!="none" or sc.get("integrate")=="tag")
            or spec.get("calibrate","none") not in ("none","bank","primary","pattern","order","up")
            or spec.get("adaptive") and spec.get("train",2)>7
            or spec.get("confidence","owner") not in ("owner","supplier","weakest")
            or spec.get("shield") and spec.get("confidence","owner")!="owner"
            or spec.get("filter","none") not in ("none","weak","new","advance","retire","nohigh","unproven",
                                                   "reserve","endorsed","either","cover","coverall",
                                                   "consent","positive","toward","qzero","uzero")
            or type(spec.get("lead",0)) is not int or not 0<=spec.get("lead",0)<=31
            or "guard_from" in spec and (type(spec["guard_from"]) is not int or
                                           not 0<=spec["guard_from"]<len(t["tables"]))
            or any(type(spec.get(k,False)) is not bool for k in ("adaptive","shadow","shield","penalize_cut"))
            or spec.get("scale",2)>4 or max(spec.get("gate",0),spec.get("train",2))>31
            or spec.get("bypass","none") not in ("none","strong","unanimous","weak","new","protected","positive","tag","base","minority","contest")
            or sc.get("integrate","none") not in ("none","tag")
            or (t["experiment"] or {}).get("u")=="policy" or (t["experiment"] or {}).get("reread")
            or (t["training"] or {}).get("visibility")=="reselect"):
        raise ValueError("unsupported selection datapath")
    if spec.get("filter") in ("cover","coverall") and (t["record_mode"]!="exit_packed"
            or spec.get("alternate","effective")!="effective" or "generate" in spec
            or "qualify" in spec or spec.get("confidence","owner")!="owner" or len(t["tables"])!=6):
        raise ValueError("covered dispute requires signed raw claims, effective removal and six banks")
    if t["record_mode"]=="exit_packed":
        if (not t["exit_tage_merge"] or not t["sequence"] or t["sequence"]["agree"]
                or t["exit_tage_policy"]!="longest" or t["exit_tage_chooser"]
                or spec.get("alternate")=="decisive"):
            raise ValueError("use a longest-history signed merge and raw BIM")
    elif t["weak_tagged_alt"] or spec.get("alternate") in ("suffix","stable"):
        raise ValueError("full selector needs the native weak fallback")
    if (t["training"] or {}).get("visibility") in ("strict","context") and sc.get("index")=="bank":
        raise ValueError("live selector needs independent indices")


@dataclass(eq=False)
class Ballot:
    # Context and scores are immutable probes. Hardware can precompute the two
    # possible sign masks per lane instead of saving the whole description.
    context: object
    decision: object
    keys: tuple
    words: list
    enabled: bool
    threshold: int
    key: int | None = None
    trusted: bool = True
    skip_all_wrong: bool = False  # Configuration constant at the packet encoder.
    issued_loss: bool = False

    def credit(self):
        if self.issued_loss and not self.trusted and self.decision.choice:
            from .selection_rules import Decision
            d=self.decision
            # Preserve the score gap. Only the mistake trigger changes.
            return Decision(0,d.scores,d.gap,d.tie)
        return self.decision


def packet(ballot, slot, last, final):
    """Nine bits per lane for P/A/B/F T1. The actual outcome selects a half at service."""
    if not ballot.enabled:
        return 0
    x,d=ballot.context.exits,ballot.credit()
    if all(s in (None,F) for s in x):
        return 0
    low=d.gap<ballot.threshold
    # On T, train all available fields if the proposed slot was wrong or close.
    code=int(x[1] is not None)<<8
    if (low or x[d.choice]!=slot) and (not ballot.skip_all_wrong or slot in x):
        code |= 8 | sum(int(s==slot)<<i for i,s in enumerate(x[:3]))
    if slot==last:
        if low or x[d.choice]!=F:
            code |= 128 | sum(int(s==F)<<(4+i) for i,s in enumerate(x[:3]))
    elif slot==final and (low or x[d.choice]<=slot):
        # Only a negative mask on partial NT. Unknowns contribute zero.
        code |= sum(int(s is not None and s<=slot)<<(4+i) for i,s in enumerate(x[:3]))
    return code


def unpack(code,taken):
    selected=(code if taken else code>>4)&15
    if not selected & 8:
        return tuple(-((selected>>i)&1) for i in range(4))
    return tuple(0 if i==1 and not code&256 else
                 1 if (i==3 and not taken) or (i!=3 and selected&(1<<i)) else -1
                 for i in range(4))


def dispute_packet(ballot,slot,last,final,width):
    """Per opponent, encode the sign on T and whether NT holds, repeats or reverses it."""
    if not ballot.enabled:
        return 0
    p,*others=ballot.context.exits
    close=slot in (last,final)
    code=0
    for j,s in enumerate(others[:width]):
        if s is None or s==p or slot<min(s,p):
            continue
        at_pivot=slot==min(s,p)
        positive=(s<p)==at_pivot
        action=(3 if at_pivot else 2) if close else 1
        code|=(action | (positive<<2)) << (3*j)
    return code


def unpack_dispute(code,taken,width):
    def step(field):
        action=field&3
        if not action or not taken and action==1:
            return 0
        pos=bool(field&4) ^ (not taken and action==3)
        return 1 if pos else -1
    return tuple(step(code>>(3*j)) for j in range(width))


class ExitSelector(Corrector):
    selector = True

    def __init__(self, spec):
        super().__init__(spec)
        self.rule = spec["selector"]
        self.live_pivot=self.rule.get("live_pivot",False)
        self.pivot_paid=False
        self.width = fields(self.rule)
        self.columns = self.rule.get("columns",1)
        self.kind = self.rule.get("context","none")
        self.context_rows = CONTEXT_ROWS[self.kind]
        self.limit = self.rule.get("train",2)
        self.rows = self.rows if self.width else []
        sizes = [n*self.columns for n in self.rows] + ([self.context_rows] if self.context_rows and self.width else [])
        self.values = [[(0,)*self.width]*n for n in sizes]
        self.pending = WeakSet()
        self.calibrate = self.rule.get("calibrate","none")
        self.reliability = [0]*CONTEXT_ROWS[self.calibrate]
        self.residue = self.rule.get("residue")

    def addresses(self,pc,hist,meta=None,local=None):
        keys=super().addresses(pc,hist,meta,local)
        if not self.residue:
            return keys
        # In field mode the top two bits are steering wires, not extra rows.
        from .statistical import fold
        if self.residue=="late":
            # Retain the stable PC and short-history biases.
            return (*keys[:-1], keys[-1]^fold(hist>>16,2)%self.rows[-1])
        out=[]
        for i,(k,n) in enumerate(zip(keys,self.rows)):
            code=fold((hist>>(16+16*i))&65535,2)
            out.append(k ^ (code*n if self.residue=="field" else code%n))
        return tuple(out)

    @staticmethod
    def permute(vec,code):
        return tuple(vec[j^code] for j in range(4))

    def allowed(self, ctx):
        policy = self.rule.get("bypass","none")
        c = ctx.counters[0]
        q = strength(c)
        u = ctx.useful[0] or 0
        if policy=="strong":
            return q != 3
        if policy=="positive":
            return c is None or c<0
        if policy=="tag":
            return c is not None
        if policy=="base":
            return c is None
        if policy=="minority":
            return c is not None and ctx.exits[0]!=ctx.exits[1] and ctx.exits[1]==ctx.exits[2]
        if policy=="protected":
            return not (u or q==3)
        if policy=="weak":
            return q is None or q<=1
        if policy=="contest":
            return q in (0,1)
        if policy=="new":
            return q==0 and u==0
        if policy=="unanimous":
            return len(set(ctx.exits[:3])-{None})>1
        return True

    def evaluate_request(self,pc,history,ctx,meta,stats,live=False,lanes=None,original=None):
        keys = self.addresses(pc,history,meta) if self.width else ()
        if self.columns>1:
            # A single early wide read, then a late column mux. A generated
            # nomination cannot cast a vote for the source it displaced.
            first = min(s for s in ctx.exits if s is not None)
            p,a,b,_ = original or ctx.exits
            index = (4*int(p==first)+2*int(a==first)+int(b==first)) & (self.columns-1)
            keys = tuple(k*self.columns+index for k in keys)
        if self.context_rows and self.width:
            keys += (context_index(ctx,self.kind),)
        if self.residue=="field":
            words = [self.permute(t[k%n],k//n) for t,k,n in zip(self.values,keys,self.rows)]
        else:
            words = [t[k] if k is not None else (0,)*self.width for t,k in zip(self.values,keys)]
        sums = tuple(map(sum,zip(*words)))
        if self.rule.get("coordinate")=="rank":
            sums = tuple(sums[i] for i in coordinates(ctx))
        if self.rule.get("pack_stage"):
            # Keep only two partial sums per source. P/A already reside in the
            # overlapping response, F is implicit. Two bits reserve hold/valid.
            partial=[]
            for col in zip(*words):
                high=sum(w>>1 for w in col)
                low=sum(w&1 for w in col)
                assert -8<=high<=7 and 0<=low<=3
                partial.append((high,low))
            b,has_a,mask=ctx.exits[2],ctx.exits[1] is not None,ctx.mask
            held_weak=strength(ctx.counters[0]) in (0,1)
            p=F if meta["winner"] is None else meta["winner"]
            a=F if meta["alternate_exit"] is None else meta["alternate_exit"]
            exits=(p,a if has_a else None,b,F)
            assert exits==ctx.exits and len(partial)==4 and 0<=b<=8 and mask<256
            sums=tuple(2*h+l for h,l in partial)
            ctx=replace(ctx,exits=exits,mask=mask)
        decision = decide(ctx,sums,self.rule)
        enabled = self.allowed(ctx) and not self.rule.get("shadow")
        if self.rule.get("shield") and ctx.prefix>=0 and ctx.bound is not None:
            # Protect the raw owner's own bound only. A weaker contributor
            # cannot borrow the owner's strength for a longer prefix.
            enabled &= not (ctx.counters[0]==-4 and ctx.useful[0] and ctx.exits[decision.choice]<=ctx.bound)
        ballot = Ballot(ctx,decision,keys,words,enabled,self.limit,
                        skip_all_wrong=self.rule.get("skip_all_wrong",False),
                        issued_loss=self.rule.get("issued_loss",False))
        if self.reliability and decision.choice:
            ballot.key = context_index(ctx,self.calibrate)
            ballot.trusted = ballot.key is not None and self.reliability[ballot.key]>0
        # Output-only qualification leaves the shadow learner active.
        if decision.choice:
            q=strength(ctx.counters[0])
            u=ctx.useful[0]
            if self.rule.get("qualify","owner")!="owner":
                pivot=min(ctx.exits[0],ctx.exits[decision.choice])
                q,u=disputed_strength(lanes[pivot],pivot,self.rule["qualify"],meta.get("selection_hits"))
            weak=held_weak if self.rule.get("pack_stage") else q is not None and q<=1
            policy=self.rule.get("filter","none")
            ballot.trusted &= decision.gap>=self.rule.get("lead",0)
            veto=self.rule.get("reject_negative")
            if veto=="all" or (veto=="deep" and ctx.banks[0] in (4,5)):
                ballot.trusted &= decision.scores[decision.choice]>=0
            if "guard_from" in self.rule and ctx.banks[0] is not None:
                ballot.trusted &= ctx.banks[0]<self.rule["guard_from"]
            if policy=="weak":
                ballot.trusted &= weak
            elif policy=="new":
                ballot.trusted &= q==0 and u==0
            elif policy=="qzero":
                ballot.trusted &= q==0
            elif policy=="uzero":
                ballot.trusted &= u==0
            elif policy=="advance":
                ballot.trusted &= weak and ctx.exits[decision.choice]<ctx.exits[0]
            elif policy=="retire":
                ballot.trusted &= weak and ctx.exits[decision.choice]>ctx.exits[0]
            elif policy=="nohigh":
                ballot.trusted &= q!=3
            elif policy=="unproven":
                ballot.trusted &= weak and u==0
            elif policy in ("cover","coverall"):
                # The shorter negative claim must itself cover the disputed
                # position. A later suffix cannot borrow that claim's U or C.
                p,a,b,_=ctx.exits
                hits=meta["selection_hits"]
                allow=(len(hits)>=2 and ctx.counters[0]>=0 and ctx.counters[1]==-4
                       and u==0 and ctx.useful[1]>=2 and hits[-2][1]>=p and p<a)
                if policy=="cover":
                    allow &= ctx.banks==(5,4) and b==p
                ballot.trusted &= allow and ctx.exits[decision.choice]==a
            elif policy in ("reserve","endorsed","either"):
                # Only an actual nomination from A can borrow its strength.
                # The weak negative to BIM fallback is a separate condition.
                strong=strength(ctx.counters[1]) in (2,3)
                allow=q==0 and u==0 and strong
                if policy=="endorsed":
                    allow &= bool(ctx.useful[1])
                if policy=="either":
                    allow |= ctx.counters==(-1,None)
                ballot.trusted &= allow and ctx.exits[decision.choice]==ctx.exits[1]
            elif policy in ("consent","positive","toward"):
                p,a,b,_=ctx.exits
                ballot.trusted &= weak and u==0 and ctx.exits[decision.choice]==a==b
                if policy=="positive":
                    ballot.trusted &= b!=F
                elif policy=="toward":
                    ballot.trusted &= b<p
        if not self.live and self.width:
            self.pending.add(ballot)
        stats["sc_live_reads" if live else "sc_reads"] += sum(k is not None for k in keys)
        return ballot

    def possible_lead(self,words):
        """Only Q outputs and a constant threshold. No exit, provider, mask or winner needed."""
        shift=int(self.rule["early_scores"]=="high")
        low=[sum(w>>shift for w in col)<<shift for col in zip(*words)]
        # The challenger may have all three discarded bits. The original
        # P always competes even if another source shares its outcome.
        return max(low[1:])+shift*len(words) >= low[0]+self.rule["lead"]

    def choose(self,pc,history,items,lookup,exit_mode,stats,policy=False,local=None,steered=None):
        stats["sc_physical_reads"] += len(self.rows)
        if not lookup or not items:
            return lookup
        m0 = lookup[items[0]][1]["tage"]
        x = features(items,lookup,exit_mode,confidence=self.rule.get("confidence","owner"),
                     alternate=self.rule.get("alternate","effective"))
        ctx = generated(x,self.rule)
        lanes = {i>>2 & 7:lookup[i][1]["tage"] for i in items} if "qualify" in self.rule else None
        ballot = self.evaluate_request(pc,history,ctx,m0,stats,lanes=lanes,original=x.exits)
        decision = ballot.decision
        raw = ctx.exits[0]
        proposed = ctx.exits[decision.choice]
        final = proposed if ballot.enabled and ballot.trusted else raw
        last = items[-1]>>2 & 7
        eligible = self.allowed(ctx) and len({s for s,d in zip(ctx.exits,decision.scores) if d is not None})>1
        if self.rule.get("early_weak"):
            eligible &= strength(ctx.counters[0]) in (0,1)
        if "early_scores" in self.rule:
            eligible &= self.possible_lead(ballot.words)
            assert eligible or final==raw
        for branch in items:
            slot = branch>>2 & 7
            m = lookup[branch][1]["tage"]
            m.pop("selection_hits",None)
            m.pop("sc_hits",None)
            corrected = slot==final
            before = slot==raw
            v = Vote((),(),before,decision.gap,self.rule.get("gate",0),strength(ctx.counters[0]) or 0,
                     ctx.counters[0] is not None,slot==proposed,corrected!=before,False,False,eligible)
            m.update(sc_vote=v,selection=ballot,sc_last=last,sc_raw_exit=None if raw==F else raw,
                     sc_exit=None if final==F else final)
            if self.reindex:
                m["sc_packet"]=(packet(ballot,slot,last,final) if self.width==4 else
                                dispute_packet(ballot,slot,last,final,self.width))
            if exit_mode:
                m["sc_stop"] = corrected
            lookup[branch] = corrected,lookup[branch][1]
        return lookup

    def train_choice(self,m,slot,taken,stats,cycle,tage=None):
        if taken or m["sc_exit"]==slot or m["sc_last"]==slot:
            self.apply(m["selection"],slot,taken,m["sc_last"],stats,cycle,tage=tage)

    def train_packet(self,code,pc,history,taken,stats,cycle):
        keys=self.addresses(pc,history)
        stats["sc_reindexed"]+=1
        inc=unpack(code,taken) if self.width==4 else unpack_dispute(code,taken,self.width)
        self.write(inc,keys,stats,cycle)

    def apply(self,ballot,slot,taken,last,stats,cycle=None,current=False,tage=None):
        ctx,d = ballot.context,ballot.credit()
        y = labels(ctx.exits,slot,taken,last)
        stats["sc_service_decisions"] += 1
        stats["sc_service_cut"] += not taken and slot!=last
        if not ballot.enabled or not self.width:
            return
        if ballot.key is not None:
            v = y[d.choice]
            if (v is not None and y[0] is not None and v!=y[0]) or (
                    self.rule.get("penalize_cut") and v is False and y[0] is None):
                index = ballot.key
                old = self.reliability[index]
                self.reliability[index] = clip(old+(1 if v else -1),3)
                stats["sc_reliability_updates"] += 1
                stats["sc_reliability_writes"] += old!=self.reliability[index]
        inc = delta(ctx,d,y,self.rule,ballot.threshold,observed=(slot,taken))
        if self.rule.get("coordinate")=="rank":
            ranked = [0]*4
            for index,step in zip(coordinates(ctx),inc):
                if step:
                    assert ranked[index] in (0,step)
                    ranked[index] = step
            inc = tuple(ranked)
        if self.rule.get("adaptive") and d.choice and y[d.choice] is not None:
            self.limit = min(7,max(0,self.limit+(1 if not y[d.choice] else -1)))
        self.write(inc,ballot.keys,stats,cycle,ballot,current,tage)

    def write(self,inc,keys,stats,cycle,ballot=None,current=False,tage=None):
        if not any(inc):
            return
        if cycle is not None:
            assert self.last_write!=cycle
            self.last_write=cycle
        stats["sc_updates"] += 1
        for i,(table,k) in enumerate(zip(self.values,keys)):
            if k is None:
                continue
            rf = self.live or i>=len(self.rows)
            stats["sc_live_reads"] += rf and not current
            steps=inc
            if self.residue=="field":
                code,k=divmod(k,self.rows[i])
                steps=self.permute(inc,code)
            operand = table[k] if rf else ballot.words[i]
            assert operand==table[k], "intervening write escaped selector forwarding"
            new = tuple(clip(v+j,self.bits) for v,j in zip(operand,steps))
            stats["sc_saturation"] += sum(a==b and j!=0 for a,b,j in zip(operand,new,steps))
            if new == operand:
                stats["sc_silent"] += 1
                continue
            table[k] = new
            stats["sc_writes"] += 1
            if not rf:
                if self.join:
                    bank = self.banks[i]
                    if bank in tage.busy:
                        assert tage.join_rows[bank]==k, "joined updates require a common row"
                        stats["sc_mask_joins"] += 1
                    tage.busy.add(bank)
                # Broadcast the updated vector to matching in-flight operands.
                # One compare per bank and live queue slot, including launch.
                for other in self.pending:
                    if other is not ballot and other.keys[i]==k:
                        other.words[i]=new
                        stats["sc_forward"] += 1

    def live_request(self,start,history,slot,taken,m,stats,votes):
        # Rebuild from the safe service prefix. Synthetic later slots admitted
        # to contradict a TAGE owner are NOT evidence for the selector.
        known = {s:v for s,v in votes.items() if s<=slot}
        if self.live_pivot:
            if len(known)==1:
                self.pivot_paid=False
            elif self.pivot_paid:
                stats["rf_pivot_skip"]+=1
                return
        claims = tuple(h for h in m["selection_hits"] if h[1] in known or h[1]==7 and h[2]<0)
        def merge(hits):
            bound=-1
            for _,s,c,_ in reversed(hits):
                if c<0:
                    bound=max(bound,s)
                elif s>bound:
                    return s
            return next((s for s,v in known.items() if s>bound and v[0]),None)
        p,a = merge(claims),merge(claims[:-1])
        lookup = {s*4:(p==s,dict(tage=dict(bim=v[1],prediction=p==s,alternate_exit=a)))
                  for s,v in known.items()}
        x = features(tuple(lookup),lookup,True,claims=claims,confidence=self.rule.get("confidence","owner"),
                     alternate=self.rule.get("alternate","effective"))
        lanes={s:v[1]["tage"] for s,v in lookup.items()}
        ballot = self.evaluate_request(start,history,generated(x,self.rule),
                                       dict(m,selection_hits=claims),stats,live=True,lanes=lanes,original=x.exits)
        # Last unknown is encoded as 7. An NT at slot 7 proves completion.
        last = slot if m["last_slot"]==slot else 7
        chosen = ballot.decision.choice if ballot.enabled and ballot.trusted else 0
        if self.live_pivot and not taken and slot!=last:
            # A service-time NT settles only the local continuation.
            # Stop after the first contested lane, including a saturated step.
            p,*opponents=ballot.context.exits
            if not any(a is not None and a!=p and min(p,a)==slot for a in opponents[:self.width]):
                return
            # A negative endpoint can veto a rival even with a weak C.
            # The other control requires the live model itself to fail here.
            if self.live_pivot=="prefix" and not (claims and claims[-1][2]<0 and claims[-1][1]==slot):
                return
            if self.live_pivot=="chosen" and ballot.context.exits[chosen]!=slot:
                return
            self.pivot_paid=True
            stats["rf_pivot_nt"]+=1
            self.apply(ballot,slot,False,last,stats,current=True)
            return
        if taken or slot==last or ballot.context.exits[chosen]==slot:
            self.apply(ballot,slot,taken,last,stats,current=True)


def disputed_strength(lane,slot,mode,claims):
    """Confidence at the first differing branch, before any correction."""
    if claims is None:
        bank=lane["alt"] if mode=="effective" and lane["used_alt"] else lane["provider"]
        if bank is not None:
            _,c,u=lane["saved"][bank]
            return strength(c-4),u
    else:
        for _,end,c,u in reversed(claims):
            if end>=slot:
                return strength(c),u
    if mode=="effective":
        return (0 if lane["bim"][1] in (1,2) else 3),None
    return None,None


def coordinates(ctx):
    """Reuse each W for one distinct slot in program order. F has a fixed field."""
    slots=sorted(set(ctx.exits)-{None,F})
    return tuple(3 if s in (None,F) else slots.index(s) for s in ctx.exits)


def generated(x,spec):
    """Use a redundant B field for one new predecoded proposal. Never duplicate a vote."""
    ctx = x.context()
    rule = spec.get("generate","none")
    p,a,b,f = ctx.exits
    if rule=="fill":
        # Up to two masked priority encoders, taking the first two unused
        # conditionals. Retain P and every distinct existing nomination.
        avail=x.mask
        for s in (p,a,b):
            if s is not None:
                avail &= ~(1<<s)
        if avail and b in (p,a,f):
            b = (avail & -avail).bit_length()-1
            ctx = replace(ctx,bim=None)
            avail &= avail-1
        if avail and a in (None,p,f):
            a = (avail & -avail).bit_length()-1
            ctx = replace(ctx,counters=(ctx.counters[0],None),useful=(ctx.useful[0],None),
                          banks=(ctx.banks[0],None))
        return replace(ctx,exits=(p,a,b,f))
    if rule in ("unoffered","consensus"):
        if rule=="consensus" and (p!=F or b!=F or a not in (None,F)):
            return ctx
        available = x.mask
        for slot in (p,a,b):
            if slot is not None:
                available &= ~(1<<slot)
        if not available:
            return ctx
        s = (available & -available).bit_length()-1
        if b in (p,a,f):
            return replace(ctx,exits=(p,a,s,f),bim=None)
        if a in (None,p,f):
            return replace(ctx,exits=(p,s,b,f),counters=(ctx.counters[0],None),
                           useful=(ctx.useful[0],None),banks=(ctx.banks[0],None))
        return ctx
    if rule=="none" or b not in (p,a,f):
        return ctx
    first = (x.mask & -x.mask).bit_length()-1
    if rule in ("next","both") and p!=F and x.suffix not in (p,a,f):
        return replace(ctx,exits=(p,a,x.suffix,f),bim=None)
    if rule in ("first","both") and first not in (p,a,b):
        return replace(ctx,exits=(p,a,first,f),bim=None)
    return ctx


def transport(spec,exit_mode):
    selector = ExitSelector(spec)
    if selector.reindex:
        return min(9,3*selector.width)+int(exit_mode),0
    # Two outcomes (T, NT) precomputed per lane. Zero NT mask on non-cut
    # lanes. Defer threshold adaptation through a pair of win/loss flags.
    shared = sum(n.bit_length()-1 for n in selector.rows) + selector.columns.bit_length()-1
    if selector.width and selector.context_rows:
        shared += selector.context_rows.bit_length()  # context key and valid
    if not selector.live:
        shared += len(selector.rows)*selector.bits*selector.width
    lane = 4*selector.width+int(exit_mode)+4*bool(selector.rule.get("adaptive"))
    if selector.reliability:
        shared += 5  # table key and valid
        lane += 4  # possible signed advantage at T or NT
    return shared+lane,shared


def structures(spec,reg,ram):
    sc=ExitSelector(spec)
    width=sc.bits*sc.width*sc.columns
    if sc.live_pivot:
        reg("sc_pivot_paid","direction",1)
    if sc.residue=="field":
        reg("sc_permutation","direction",2*len(sc.rows))
    for i,n in enumerate(sc.rows):
        if sc.live:
            reg(f"sc{i}_live","direction",width,n)
            reg(f"sc{i}_output","direction",width)
        elif not sc.join:
            ram(f"sc{i}_weights","direction",n,width)
    if sc.context_rows and width:
        reg("sc_context_live","direction",width,sc.context_rows)
    if sc.rule.get("adaptive"):
        reg("sc_adapter","direction",3)
    if sc.reliability:
        reg("sc_reliability_live","direction",3,len(sc.reliability))
    if spec.get("extra_cycle"):
        width=4*(4+2)+4+1+8+1+2 if sc.rule.get("pack_stage") else 4*8+4*4+8+2
        reg("sc_stage","frontend",width)
