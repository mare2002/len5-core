"""Prediction-snapshot training for LEN5's packed direction corrector.

One physical SRAM read at launch. Each authorized write enables a lane sign
and one shared magnitude. Selection and original TAGE credit stay unchanged.
"""
from dataclasses import dataclass
from itertools import islice
from weakref import WeakSet

from .minsc import Minimal, Evidence
from .selection_rules import strength

# Additional immutable bits per lane needed by alternative learning rules.
FLAGS = {"score": 0, "error": 0, "margin": 0, "raw": 0, "disagree": 0,
         "pred": 2, "accepted": 0, "blocked": 1, "first": 1, "help": 0,
         "repair": 0, "prefix": 0, "feedback": 0, "challenge": 0,
         "adapt": 0, "contest": 0}
DELIVERY = ("accepted","help","feedback")
SNOOP = ("refresh", "kill")


def check(spec):
    m = spec["metadata"]
    numbers = {"depth","delay","pool","precision","trail","ranks"}
    switches = {"carry","proof","at_iq","folded","byte"}
    if (not isinstance(m, dict) or set(m) - numbers - switches - {"mode","rule","wiring"} or
            any(type(m[k]) is not int for k in numbers & m.keys()) or
            any(type(m[k]) is not bool for k in switches & m.keys()) or
            m.get("mode") not in ("global","bank","merge","refresh","kill","age","live") or
            not 0<=m.get("depth",-1)<=16 or not isinstance(m.get("rule","score"),str) or
            m.get("rule","score") not in FLAGS or m.get("delay",0) not in (0,1)):
        raise ValueError("invalid recent-write policy")
    if m.get("folded") and m["mode"]!="refresh":
        raise ValueError("partial key reconstruction requires refresh")
    if m.get("byte") and (spec.get("group")!=4 or m.get("wiring") or m.get("pool")
            or m.get("proof") or m.get("trail") or not (m["mode"]=="age" or
            (m["mode"]=="refresh" and m["depth"]==0))):
        raise ValueError("byte writes require certified complete parity groups")
    if m.get("wiring","parity") not in ("parity","split","rotate","stripe") or (
            m.get("wiring") and (spec.get("group")!=4 or m.get("trail"))):
        raise ValueError("custom magnitude routing requires two groups and full lane keys")
    if m.get("proof") and (
            m["mode"]!="age" or m.get("carry") or m.get("rule","score")!="score"):
        raise ValueError("partial score bounds require an age check and masked writes")
    if m.get("ranks",0) not in (0,1,2,3) or m.get("ranks") and not m.get("pool"):
        raise ValueError("a ranked receipt requires a packet store")
    if m.get("at_iq") and not m.get("pool"):
        raise ValueError("IQ allocation requires a packet store")
    if m.get("trail",0) not in (0,2,4,8,16) or m.get("trail") and m["mode"] != "age":
        raise ValueError("the conflict filter requires an age guard")
    if m.get("carry") and (not m["depth"] or m["mode"] not in ("global","age")):
        raise ValueError("complete operand packets require a nonempty shared FIFO")
    if (m.get("pool",0) not in (0,4,8,16,32) or m.get("precision",3) not in (1,2,3)
            or (m.get("pool") and (not m.get("delay") or m.get("precision",3)!=3
                                    or m["mode"] not in ("global","age")))
            or (m.get("precision",3) < 3 and m["mode"] not in ("global","bank","merge"))):
        raise ValueError("packed metadata pool requires one service stage and a packet FIFO")
    if (spec.get("shared_low") != 2 or spec.get("policy") != "score" or
            spec.get("approve") or spec.get("subbanks") or spec.get("quiet") or
            spec.get("guard") != "all" or spec.get("index","skew") != "skew" or
            spec.get("history") != [2,4,8,16,32,64] or not spec.get("balanced") or
            not isinstance(spec.get("rows"),list) or len(spec["rows"])!=6 or
            any(type(n) is not int or n<2 or n>256 or n&(n-1) for n in spec["rows"]) or
            (m["mode"] == "live" and m["depth"])):
        raise ValueError("metadata requires six balanced packed W3 banks")


def widths(spec):
    """One branch payload, one fetch payload, forwarding, launch and service flops."""
    m = spec["metadata"]
    mode, d = m["mode"], m["depth"]
    row = sum((n-1).bit_length() for n in spec["rows"])
    extra = FLAGS[m.get("rule","score")]
    groups = 8 // spec["group"]
    packet = 0
    lane = 0
    if mode != "live":
        bits = m.get("precision",3)
        lane = 6*bits
        packet = 6*(8+(bits-1)*groups)
    if m.get("pool"):
        # A pointer and an overwrite poison. One shared pointer before split.
        lane = m["pool"].bit_length()
        packet = (22*m.get("ranks",0) or packet) if m.get("at_iq") else lane
    common = 0
    if mode in SNOOP:
        common = row
        if m.get("folded"):
            common = 16 + sum((n-1).bit_length() for n in spec["rows"][4:])
        # Dirty is lane-specific. One poisoned bank invalidates the whole score.
        extra += int(mode == "kill")
    trail = m.get("trail",0)
    if mode == "age":
        common = (d+trail+1).bit_length()
    # A shift FIFO uses per-bank write-valid bits. No head/tail registers.
    forward = d*(row+3+6*(1+3))
    if m.get("carry"):
        forward -= d*5  # One packet valid replaces six bank enables.
    # Low four bits per bank, magnitude group, no enables. The request's
    # qualified age is the length of the valid suffix of the conflict filter.
    forward += trail*(24+(groups-1).bit_length())
    if mode == "bank":
        forward = d*(row+6*(1+3+3))
    if mode == "merge":
        # FIFO of distinct (row, group), replace on first insert only.
        # Nonzero sign mask implies valid. Q always follows the latest write.
        forward = d*(row+6*((groups-1).bit_length()+2+2*spec["group"]))
    # Same-edge training broadcast across the old-data Q boundary.
    launch = 6*(1+3+3) if mode in SNOOP else 0
    # V, addresses, slot, target, raw, parent strength, W vector and policy flags
    service = m.get("delay",0)*(1+row+3+1+1+2+18+extra+int(m.get("rule") in DELIVERY+("contest",)))
    if m.get("pool"):
        # Pool Q holds all words instead of a second six-W3 copy.
        service -= 18
        service += (m["pool"]-1).bit_length()
    if m.get("proof") and m.get("delay"):
        service += 6
    if m.get("byte"):
        # Three additional signs per bank after a request splits. An
        # entire parity group replaces a W3, only one slot bit is needed.
        lane += 18
        forward += d*(18-2)
        service += m.get("delay",0)*18
    return lane+common+extra, packet+common+8*extra, forward, launch, service


class MaskedBank:
    """Physically separate write enables. There is no array getter or word RMW."""
    def __init__(self, rows, groups, negative):
        self._sign = [[negative]*rows for _ in range(8)]
        self._q = [[0]*rows for _ in range(groups)]
        self.reads = self.writes = 0
        self.open = False

    def predict(self, row):
        if not self.open:
            raise AssertionError("SC SRAM read outside launch")
        self.reads += 1
        return (sum(v[row] << i for i,v in enumerate(self._sign)) |
                sum(v[row] << (8+2*i) for i,v in enumerate(self._q)))

    def write(self, row, slot, w, group=None):
        self._sign[slot][row] = int(w < 0)
        self._q[slot % len(self._q) if group is None else group][row] = strength(w)
        self.writes += 1

    def write_byte(self, row, parity, signs, magnitude):
        """One enabled byte. Bits 6 and 7 are padding. No read of the word."""
        for j in range(4):
            self._sign[2*j+parity][row] = (signs>>j)&1
        self._q[parity][row] = magnitude
        self.writes += 1


@dataclass(eq=False, slots=True, weakref_slot=True)
class Snapshot:
    values: list
    rows: "tuple | FoldKey | None"
    slot: int
    flags: int = 0
    dirty: bool = False
    age: int = 0
    pointer: int | None = None
    held: tuple | None = None
    signs: list | None = None  # includes the sign already encoded by W3


@dataclass(frozen=True,slots=True)
class FoldKey:
    # PC is already present. Keep only H16 and the actual two long addresses.
    pc: int
    recent: int
    suffix: tuple

    def expand(self,address):
        return tuple(islice(address(self.pc,self.recent),4)) + self.suffix


class RequestPool:
    """Circular snapshot SRAM. Pointer match permanently poisons old clients.

    A new allocation can never wait for an older reader. A simultaneous
    reuse/read collision drops just that SC service. Dead clients may be
    forgotten, including on a redirect. Group members share a pointer.
    """
    def __init__(self, depth):
        self.ram = [None]*depth
        self.tail = 0
        self.clients = WeakSet()

    def push(self, words):
        pointer = self.tail
        self.tail = (pointer+1)%len(self.ram)
        for old in self.clients:
            if old.pointer == pointer:
                old.dirty = True
        self.ram[pointer] = words
        return pointer

    def attach(self, snap, pointer):
        self.clients.add(snap)
        snap.pointer = pointer

    def request(self, snap):
        return None if snap.dirty or snap.pointer is None else self.ram[snap.pointer]


def overlay(old, value, same_slot):
    """A neighbor in the same group replaces only the magnitude."""
    if same_slot:
        return value
    q = strength(value)
    return ~q if old < 0 else q


class Recent:
    """Oldest first. A write is a six-bank vector with independent enables."""
    def __init__(self, mode, depth, groups, trail=0, wiring="parity"):
        self.mode, self.depth, self.groups = mode, depth, groups
        self.trail = trail
        self.conflicts = []
        self.log = []
        self.fifos = [[] for _ in range(6)]
        self.pending = WeakSet()
        self.reindex = None
        # Different banks can pair confidence fields using different slot
        # wires. Full physical slots always select the independent signs.
        shifts = {"parity":(0,)*6,"split":(2,)*6,"stripe":(1,)*6,"rotate":(0,1,2)*2}
        self.group = [tuple((s>>k)%groups for s in range(8)) for k in shifts[wiring]]

    def capture(self, rows, slot, values, flags=0):
        s = Snapshot(list(values), rows if self.mode in SNOOP else None, slot, flags)
        if self.mode in (*SNOOP, "age"):
            self.pending.add(s)
        return s

    def resolve(self, rows, snap, stats, *, partial=False):
        """Youngest matching sign and youngest matching Q win independently."""
        values = list(snap.values)
        s = snap.slot
        valid = not snap.dirty
        for i,k in enumerate(rows):
            g = self.group[i]
            old = values[i]
            matches = 0
            exact = False
            if self.mode == "merge":
                for addr,group,signs,q in self.fifos[i]:
                    if addr == k and group == g[s]:
                        matches = 1
                        exact = s in signs
                        values[i] = ~q if signs.get(s,old<0) else q
                        break
            else:
                stream = self.fifos[i] if self.mode == "bank" else (
                    (r[i],j,v[i]) for r,j,v in self.log)
                for addr,j,v in stream:
                    if addr == k and v is not None and g[j] == g[s]:
                        matches += 1
                        if snap.signs is not None:
                            q, signs = v
                            snap.signs[i] = signs
                            values[i] = ~q if signs & (1<<(s>>1)) else q
                            exact = True
                            continue
                        exact |= s == j
                        values[i] = overlay(values[i],v,s==j)
            if matches:
                stats["sc_meta_hits"] += 1
                stats["sc_meta_sibling_only"] += not exact
                stats["sc_meta_multiple"] += matches > 1
                stats["sc_meta_useful"] += old != values[i]
            if self.mode == "age" and snap.age > self.depth and not exact:
                n = snap.age-self.depth
                # Only a complete newer write can supersede a potential
                # missing sign. A sibling updates the shared strength alone.
                if n > self.trail or any(g == s % self.groups and tags[i] == k & 15
                                         for g,tags in self.conflicts[-n:]):
                    valid = False
                    if partial:
                        values[i] = None
        return tuple(values),valid

    def publish(self, rows, s, writes, stats):
        if all(v is None for v in writes):
            return
        if self.mode == "age":
            for snap in self.pending:
                snap.age = min(snap.age+1,self.depth+self.trail+1)
        if self.mode in ("bank","merge"):
            if not self.depth:
                return
            for i,(fifo,k,v) in enumerate(zip(self.fifos,rows,writes)):
                if v is None:
                    continue
                if self.mode == "merge":
                    group = self.group[i][s]
                    pos = next((j for j,e in enumerate(fifo) if e[:2] == (k,group)),None)
                    if pos is not None:
                        signs = fifo[pos][2]
                        signs[s] = v<0
                        fifo[pos] = (k,group,signs,strength(v))
                        stats["sc_meta_coalesced"] += 1
                        continue
                    fifo.append((k,group,{s:v<0},strength(v)))
                else:
                    fifo.append((k,s,v))
                if len(fifo)>self.depth:
                    fifo.pop(0)
                    stats["sc_meta_evictions"] += 1
            return
        self.log.append((rows,s,writes))
        if len(self.log)<=self.depth:
            return
        r,j,v = self.log.pop(0)
        if self.trail:
            self.conflicts.append((j%self.groups,tuple(k&15 for k in r)))
            if len(self.conflicts)>self.trail:
                self.conflicts.pop(0)
        stats["sc_meta_evictions"] += bool(self.depth)
        if self.mode not in SNOOP:
            return
        # Fold the *evicted* packet into all corresponding in-flight fields.
        # Newer packets remain in the FIFO and still override the folded value.
        for snap in self.pending:
            keys = snap.rows.expand(self.reindex) if self.reindex else snap.rows
            for i,w in enumerate(v):
                if w is not None and r[i] == keys[i] and self.group[i][j] == self.group[i][snap.slot]:
                    if self.mode == "kill":
                        snap.dirty = True
                    else:
                        snap.values[i] = overlay(snap.values[i],w,j==snap.slot)
                        if snap.signs is not None:
                            snap.signs[i] = replace_sign(snap.signs[i],j,w)


def replace_sign(signs, slot, w):
    bit = 1<<(slot>>1)
    return (signs|bit) if w<0 else (signs&~bit)


class MetadataSC(Minimal):
    metadata_training = True

    def __init__(self,spec):
        check(spec)
        super().__init__(spec)
        m = spec["metadata"]
        self.rule = m.get("rule","score")
        self.partial = m.get("proof",False)
        if self.rule=="repair":
            # Reuse the parent's sign reversal for a learned raw-error vote.
            self.policy = "residue"
        self.delay = m.get("delay",0)
        self.recent = Recent(m["mode"],m["depth"],self.shared.n,m.get("trail",0),m.get("wiring","parity"))
        if m.get("folded"):
            self.recent.reindex = self.address
        self.reference = m["mode"] == "live"
        self.pool = RequestPool(m["pool"]) if m.get("pool") else None
        self.ranks = m.get("ranks",0)
        self.at_iq = m.get("at_iq",False)
        self.receipt_bits = m.get("precision",3)
        self.carry = m.get("carry",False)
        self.byte = m.get("byte",False)
        if not self.reference:
            self.tables = [MaskedBank(n,self.shared.n,i&1) for i,n in enumerate(self.rows)]
        self.response = self.inflight = self.launched = None
        self.observer = None

    def choose(self,pc,history,items,lookup,exit_mode,stats,*args,**kwargs):
        rows = tuple(self.address(pc,history))
        tag = rows
        if self.recent.reindex:
            tag = FoldKey(pc & 0x3fffffe0,history & 65535,rows[4:])
            assert tag.expand(self.address) == rows
        if not self.reference:
            assert self.launched is None, "two SC reads in one cycle"
            self.launched = rows
            for bank in self.tables:
                bank.open = True
            try:
                self.response = tuple(bank.predict(k) for bank,k in zip(self.tables,rows))
            finally:
                for bank in self.tables:
                    bank.open = False
        result = super().choose(pc,history,items,lookup,exit_mode,stats,*args,**kwargs)
        if self.pool and items:
            words = self.response
            if self.ranks:
                # Each stored rank is V1, physical lane3 and six W3. Capture
                # from the same old-data words that feed the predictor.
                words = tuple((branch>>2 & 7, result[branch][1]["tage"]["sc_vote"].weights)
                              for branch in items[:self.ranks])
            if not self.at_iq:
                pointer = self.pool.push(words)
                stats["sc_meta_group_writes"] += 1
        old_words = self.response
        self.response = None
        first = True
        for pc in items:
            m = result[pc][1]["tage"]
            vote = m["sc_vote"]
            flags = 0
            if self.rule == "pred":
                flags = int(vote.score>0) + 2*int(abs(vote.score)<self.limit)
            elif self.rule == "blocked":
                flags = int((vote.score>0)!=vote.raw and not vote.accepted)
            elif self.rule == "first":
                flags = int(first and vote.accepted)
                first &= not vote.accepted
            saved = vote.weights
            if self.reference or self.pool:
                saved = ()
            elif self.receipt_bits<3:
                # Drop low magnitude bits in transit. Expand by zero fill.
                mask = ~((1<<(3-self.receipt_bits))-1)
                saved = tuple((v&mask) if v>=0 else ~(~v&mask) for v in saved)
            snap = self.recent.capture(tag,m["slot"],saved,flags)
            if self.byte:
                parity = m["slot"] & 1
                snap.signs = [sum(((word>>(2*j+parity))&1)<<j for j in range(4))
                              for word in old_words]
            if self.at_iq:
                snap.held = words
            elif self.pool:
                self.pool.attach(snap,pointer)
            m["sc_snapshot"] = snap
            if self.observer:
                self.observer.capture(snap,rows,vote.weights)
        return result

    def enqueue(self, items, stats):
        """Only bundles actually entering the IQ reserve a packet SRAM row."""
        pointer = None
        for item in items:
            snap = item.meta.get("tage",{}).get("sc_snapshot")
            if snap is None:
                continue
            if pointer is None:
                assert snap.held is not None
                pointer = self.pool.push(snap.held)
                stats["sc_meta_group_writes"] += 1
            self.pool.attach(snap,pointer)
            snap.held = None

    def read(self,start,keys,e,h=0,*,service=False):
        if self.reference:
            return self.unpack((bank[k] for bank,k in zip(self.tables,keys)),e.slot)
        if service or self.response is None:
            raise AssertionError("no independent SC training port")
        return self.unpack(self.response,e.slot)

    def unpack(self, words, slot):
        return tuple(self.shared.read(word,slot,group=g[slot]) for word,g in zip(words,self.recent.group))

    def tick(self,stats):
        # Called after prediction and before this cycle's safe admission.
        if self.inflight is not None:
            self.commit(self.inflight,stats)
            self.inflight = None

    def confirm(self,start,history,m,taken,stats,cycle):
        assert cycle is None or self.last_cycle != cycle
        self.last_cycle = cycle
        stats["sc_meta_services"] += 1
        snap = m["sc_snapshot"]
        e = Evidence.read(m,owner_fields=True)
        if self.rule in ("repair","prefix") and e.slot>e.p:
            stats["sc_meta_outside_raw"] += 1
            return
        rows = tuple(self.address(start,history))
        if self.pool:
            row_words = self.pool.request(snap)
            if row_words is None:
                stats["sc_meta_pool_expired"] += 1
                stats["sc_meta_suppressed"] += 1
                return
            stats["sc_meta_group_reads"] += 1
            # Synchronous Q and the independent older-write comparisons
            # both feed next cycle's arithmetic. The log cannot change again
            # before that edge. No independent weight-array access.
            if self.ranks:
                match = next((v for s,v in row_words if s==e.slot),None)
                if match is None:
                    stats["sc_meta_rank_drops"] += 1
                    stats["sc_meta_suppressed"] += 1
                    return
                snap.values = list(match)
            else:
                snap.values = self.unpack(row_words,e.slot)
        if self.reference:
            values = self.read(start,rows,e,history,service=True)
            stats["sc_live_reads"] += len(rows)
            valid = True
        else:
            values,valid = self.recent.resolve(rows,snap,stats,partial=self.partial)
        stats["sc_meta_operands"] += 6
        raw = e.primary
        bias = (1 if raw else -1)*self.prior*(2*self.training_strength(e)+1)
        if self.rule=="repair":
            taken = taken!=raw
            bias = -abs(bias)
        direction = bool(m["sc_stop"]) if self.rule in DELIVERY else raw
        if self.observer:
            self.observer.service(snap,rows,values,valid,bias,taken,cycle,stats)
        if not valid and self.partial and any(v is not None for v in values):
            stats["sc_meta_partial"] += 1
        elif not valid:
            stats["sc_meta_suppressed"] += 1
            return
        # Compress immutable policy-specific context before a possible register.
        flag = int(direction!=raw) if self.rule in DELIVERY else snap.flags
        if self.rule=="contest":
            flag = int(e.dispute("alt") or e.dispute("bim"))
        packet = (rows,e.slot,values,bias,taken,flag,raw)
        if self.byte:
            packet += (snap.signs,)
        if self.delay:
            assert self.inflight is None
            self.inflight = packet
        else:
            self.commit(packet,stats)

    def commit(self,packet,stats):
        rows,s,values,bias,taken,flag,raw = packet[:7]
        if self.byte:
            signs = packet[7]
        # For an unproved cell assume the strongest possible correct vote.
        # If even that cannot prevent training, update just the known cells.
        total = sum((7 if taken else -7) if w is None else 2*w+1 for w in values) + bias
        error,weak = (total>0)!=taken,abs(total)<self.limit
        train = error or weak
        if self.rule == "pred":
            train = (bool(flag&1)!=taken) or bool(flag&2)
        elif self.rule == "error":
            train = error
        elif self.rule == "raw":
            train = raw!=taken
        elif self.rule == "margin":
            train = weak
        elif self.rule == "disagree":
            train &= (total>0)!=raw
        elif self.rule == "challenge":
            train &= (total>0)!=raw or raw!=taken
        elif self.rule == "feedback":
            train = (raw!=taken)!=bool(flag) or (bool(flag) and weak)
        elif self.rule == "adapt":
            train = error or abs(total)<(self.limit if raw!=taken else self.limit//2)
        elif self.rule == "contest":
            train &= bool(flag) or raw!=taken or error
        elif self.rule in ("accepted","first"):
            train &= bool(flag)
        elif self.rule == "blocked":
            train &= not flag
        elif self.rule == "help":
            # Reinforce proven rescues and punish damage, ignore abstentions.
            train = bool(flag)
        if not train:
            stats["sc_meta_confident"] += 1
            return
        stats["sc_updates"] += 1
        step = 1 if taken else -1
        writes = tuple(None if v is None or v == (3 if taken else -4) else v+step for v in values)
        for i,w in enumerate(writes):
            if w is None:
                stats["sc_meta_missing_cell" if values[i] is None else "sc_silent"] += 1
                continue
            if self.reference:
                bank = self.tables[i]
                bank[rows[i]] = self.shared.put(bank[rows[i]],s,w,group=self.recent.group[i][s])
            else:
                if self.byte:
                    signs[i] = replace_sign(signs[i],s,w)
                    self.tables[i].write_byte(rows[i],s&1,signs[i],strength(w))
                else:
                    self.tables[i].write(rows[i],s,w,self.recent.group[i][s])
                stats["sc_meta_rw_collision"] += self.launched is not None and self.launched[i]==rows[i]
            stats["sc_writes"] += 1
        if not self.reference:
            published = writes
            if self.carry and any(w is not None for w in writes):
                # A saturated no-op contributes known data but no physical
                # write. Exact only if the service has proved its operands.
                published = tuple(old if w is None else w for old,w in zip(values,writes))
                stats["sc_meta_carried"] += writes.count(None)
            lane = s
            if self.byte and self.recent.mode=="age":
                lane = s&1
                published = tuple(None if w is None else (strength(w),signs[i])
                                  for i,w in enumerate(published))
            self.recent.publish(rows,lane,published,stats)
        if self.observer:
            self.observer.write(rows,s,writes,stats)
