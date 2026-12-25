"""Off-chip diagnostics. No observer result is an input to predictor arbitration."""
from collections import Counter, deque
from weakref import WeakKeyDictionary


def increment(value, taken):
    return min(3, value+1) if taken else max(-4, value-1)


class Observer:
    """Replay committed masks into a separate serial image. Bound trace detail.

    The wrong-operand count compares with actual prior writes of this run,
    even if that sequence diverged from a live control earlier.
    """
    def __init__(self, sim, sc):
        self.sim, self.sc = sim,sc
        self.pending = WeakKeyDictionary()
        self.number = 0
        self.recent = deque(maxlen=128)
        self.values = {}
        self.hist = {k:Counter() for k in ("delay","packets","distinct","related","occupancy")}
        self.examples = []
        self.oldest = 0
        self.max_span = 0
        self.groups = sc.shared.n
        self.routing = sc.spec["metadata"].get("wiring")
        self.trace = None
        self.warm_errors = Counter()
        self.lanes = [[tuple(j for j in range(8) if self.group(i,j)==self.group(i,s))
                       for s in range(8)] for i in range(6)]

    def group(self, i, s):
        if self.routing=="rotate":
            return (s >> (i%3)) & 1
        return (s//{"stripe":2,"split":4}.get(self.routing,1))%self.groups

    def capture(self, snap, rows, weights):
        self.pending[snap] = self.sim.cycle,self.number,rows,weights

    def service(self, snap, rows, values, valid, bias, taken, cycle, stats):
        issued,start,indices,before = self.pending.pop(snap)
        assert rows == indices
        s = snap.slot
        actual = tuple(self.values.get((i,k,s),-(i%2)) for i,k in enumerate(rows))
        if valid and snap.signs is not None:
            for i,k in enumerate(rows):
                for b in range(4):
                    w = self.values.get((i,k,2*b+(s&1)),-(i%2))
                    assert bool(snap.signs[i] & (1<<b)) == (w<0)
        stale = sum(x!=y for x,y in zip(before,actual))
        if None in values:
            assert all(x is None or x==y for x,y in zip(values,actual))
            # Diagnostic only. Use the counterfactual pre-forwarding copy
            # to classify whether the discarded cell actually differed.
            values = tuple(x if x is not None else y for x,y in zip(values,before))
        errors = sum(x!=y for x,y in zip(values,actual))
        expected = sum(2*w+1 for w in actual)+bias
        score = sum(2*w+1 for w in values)+bias
        gate = lambda z: (z>0)!=taken or abs(z)<self.sc.limit
        wrong_gate = gate(expected)!=gate(score)
        measured = bool(self.sim.warm or not self.sim.options.get("warmup_instructions"))
        if not measured:
            self.warm_errors.update(stale=stale,incorrect=errors*valid,
                                    suppressed=int(not valid),gate=int(valid and wrong_gate))
        if self.trace is not None:
            assert self.sc.reference and not self.sc.delay
            self.trace.append((cycle,issued,start,self.number,s,rows,before,actual,bias,
                               int(taken),int(measured)))
        if valid and self.sc.recent.mode in ("refresh","kill","age","live"):
            assert not errors, (self.sc.recent.mode,s,before,actual,values)
        stats["sc_meta_stale"] += stale
        stats["sc_meta_incorrect"] += errors if valid else 0
        if valid:
            stats["sc_meta_bad_sign"] += sum((a<0)!=(b<0) for a,b in zip(actual,values))
            stats["sc_meta_bad_strength"] += sum(abs(2*a+1)!=abs(2*b+1) for a,b in zip(actual,values))
            if self.sc.rule == "score":
                stats["sc_meta_step_changed"] += int(errors>0 and gate(score))
                stats["sc_meta_gate_error"] += wrong_gate
        stats["sc_meta_missed"] += int(valid and errors>0)
        stats["sc_meta_snapshot_reused"] += valid and before!=values
        stats["sc_meta_delayed"] += self.number!=start
        stats["sc_meta_stale_skip"] += not valid and errors>0
        stats["sc_meta_clean_skip"] += not valid and not errors
        if valid and self.sc.rule=="score":
            for i,(a,b) in enumerate(zip(actual,values)):
                desired = increment(a,taken) if gate(expected) else a
                observed = increment(b,taken) if gate(score) else b
                # A saturated candidate sends no mask. The actual cell survives.
                if observed == b:
                    observed = a
                stats["sc_meta_lost"] += desired != observed
                stats["sc_meta_masked"] += a!=b and desired==observed
                stats[f"sc_meta_bank{i}_incorrect"] += a!=b
        if not measured:
            return
        elapsed = self.number-start
        self.hist["delay"][cycle-issued] += 1
        self.hist["packets"][elapsed] += 1
        self.max_span = max(elapsed,self.max_span)
        self.oldest = max(cycle-issued,self.oldest)
        buf = self.sc.recent
        occupied = len(buf.log) + sum(map(len,buf.fifos))
        self.hist["occupancy"][occupied] += 1
        distinct = set()
        related = 0
        if elapsed > self.recent.maxlen:
            stats["sc_meta_history_censored"] += 1
        else:
            for number,keys,lane,updates in reversed(self.recent):
                if number<=start:
                    break
                for i,w in enumerate(updates):
                    if w is None:
                        continue
                    distinct.add((i,keys[i],self.group(i,lane)))
                    if keys[i] == rows[i] and self.group(i,lane) == self.group(i,s):
                        stats[f"sc_meta_bank{i}_related"] += 1
                        stats["sc_meta_same_lane" if s==lane else "sc_meta_sibling"] += 1
                        related += 1
            self.hist["related"][related] += 1
            self.hist["distinct"][len(distinct)] += 1
        if (errors or wrong_gate or not valid) and len(self.examples)<8:
            self.examples.append(dict(cycle=cycle,launch=issued,slot=s,initial=before,expected=actual,
                                      used=values,keys=rows,valid=valid,bias=bias,taken=taken,
                                      expected_score=expected,score=score,packets=elapsed,
                                      preceding=[v for v in self.recent if v[0]>start][-8:]))

    def write(self, rows, s, writes, stats):
        if all(w is None for w in writes):
            return
        self.number += 1
        self.recent.append((self.number,rows,s,writes))
        stats["sc_meta_packets"] += 1
        for i,w in enumerate(writes):
            if w is None:
                continue
            key = rows[i]
            magnitude = w if w >= 0 else -1-w
            for j in self.lanes[i][s]:
                old = self.values.get((i,key,j),-(i%2))
                self.values[i,key,j] = w if j==s else (-1-magnitude if old<0 else magnitude)

    def report(self):
        detail = dict(hist=self.hist,oldest=self.oldest,max_span=self.max_span,examples=self.examples,
                      unretired_service=int(self.sc.inflight is not None),warmup=self.warm_errors)
        if self.trace is not None:
            detail["events"] = self.trace
        if not self.sc.reference:
            detail["all_array_reads"] = [bank.reads for bank in self.sc.tables]
            detail["all_array_writes"] = [bank.writes for bank in self.sc.tables]
        return detail
