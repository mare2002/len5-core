"""Physical conditional exits. The value 8 means keep the mandatory successor."""
from dataclasses import dataclass

F = 8


@dataclass(frozen=True, slots=True)
class Proposals:
    exits: tuple
    counters: tuple
    useful: tuple
    banks: tuple
    bim: int
    mask: int
    prefix: int
    raw_alt: int | None
    suffix: int
    decisive: int | None
    end: int | None

    def context(self):
        from .selection_rules import Context
        return Context(self.exits, self.counters, self.useful, self.banks, self.bim, self.mask, self.prefix,self.end)


def features(items, lookup, packed, *, claims=None, confidence="owner", alternate="effective"):
    """Only pre-cut predecode lanes. Claims are ordered shortest to longest."""
    lanes = {pc >> 2 & 7: lookup[pc][1]["tage"] for pc in items}
    p = next((s for s,m in lanes.items() if m["prediction"]), F)
    b = next((s for s,m in lanes.items() if m["bim"][1]>=2), F)
    qb = min(int(m["bim"][1] in (0,3)) for s,m in lanes.items() if s<=b)
    mask = sum(1 << s for s in lanes)
    prefix = -1
    m = next(iter(lanes.values()))
    end = None
    if packed:
        hits = claims if claims is not None else m["selection_hits"]
        def reduce(seq):
            bound = -1
            contributors = []
            for hit in reversed(seq):
                i,s,c,u = hit
                if s <= bound:
                    continue
                contributors.append(hit)
                if c >= 0:
                    return s, bound, contributors
                bound = s
            return next((s for s,lane in lanes.items() if s>bound and lane["bim"][1]>=2), F), bound, contributors
        def source(seq, parts):
            if not seq:
                return None
            if confidence == "supplier":
                return parts[-1] if parts[-1][2]>=0 else None
            if confidence == "weakest":
                if parts[-1][2]<0 and parts[-1][1]<max(lanes):
                    return None  # BIM contributes; never promote it to a tagged confidence
                return min(parts,key=lambda h:abs(2*h[2]+1))
            return seq[-1]
        pred, prefix, parts = reduce(hits)
        assert pred == p
        end = hits[-1][1] if hits else None
        owner = source(hits, parts)
        a = raw = other = None
        if hits:
            raw = reduce(hits[-2:-1])[0]
            seq = hits[-2:-1] if alternate == "raw" else hits[:-1]
            if alternate=="stable":
                seq = tuple(h for h in hits if h[2] not in (-1,0))
            a, _, alt_parts = reduce(seq)
            other = source(seq, alt_parts)
            if alternate == "effective":
                assert a == (F if m["alternate_exit"] is None else m["alternate_exit"])
        # Drop only the first positive nomination while retaining its proven
        # negative prefix. A later BIM lane or eligible lower hit can reappear.
        suffix = F
        if p != F:
            suffix = next((s for i,s,c,u in reversed(hits) if c>=0 and s>p), None)
            if suffix is None:
                suffix = next((s for s,m in lanes.items() if s>p and m["bim"][1]>=2), F)
        if alternate == "suffix" and p != F:
            a, other = suffix, None
        decisive = p if p!=F else next((s for s in (a,b) if s is not None and s!=F), None)
    else:
        # Full's standard weak fallback is re-applied to the next hit. Every
        # candidate direction comes from this same predecode, even past P.
        def claim(m,s,i):
            if i is None:
                return None
            _,c,u = m["saved"][i]
            return i,s,c-4,u
        choices = {}
        for s,lane in lanes.items():
            i = lane["alt"]
            choices[s] = lane["alt_taken"]
            if i is not None and lane["saved"][i][1] in (3,4):
                third = any(x and x[0]==lane["locations"][j][1] for j,x in enumerate(lane["saved"][:i]))
                if not third:
                    choices[s] = lane["base"]
        raw = next((s for s,x in lanes.items() if x["alt_taken"]), F)
        decisive = p if p!=F else next((s for s in lanes if choices[s]), None)
        if decisive is None:
            decisive = next((s for s,x in lanes.items() if x["provider"] is not None),None)
        has = any(x["provider"] is not None for x in lanes.values())
        if alternate == "decisive":
            choices = {s:choices[s] if s==decisive else x["prediction"] for s,x in lanes.items()}
        a = next((s for s in lanes if choices[s]),F) if has else None
        if alternate == "raw" and has:
            a = raw
        owner = claim(lanes[decisive],decisive,lanes[decisive]["provider"]) if decisive is not None else None
        alt_slot = a if a in lanes else decisive
        other = None
        if alt_slot is not None:
            lane = lanes[alt_slot]
            source = "provider" if alternate=="decisive" and alt_slot!=decisive else "alt"
            other = claim(lane,alt_slot,lane[source])
        if not has:
            raw = None
        suffix = next((s for s,x in lanes.items() if s>p and x["prediction"]),F)
        end = decisive
    def pair(k):
        return tuple(h[k] if h else None for h in (owner,other))
    return Proposals((p,a,b,F),pair(2),pair(3),pair(0),qb,mask,prefix,raw,suffix,decisive,end)
