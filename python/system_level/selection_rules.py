"""Combinational exit chooser and signed weight increments at one authorized cutoff.

Indices 0..3 are P, A, B and F. An *outcome* is a physical conditional slot,
F (no conditional taken), or None (source unavailable). No target is invented.
"""
from dataclasses import dataclass


F = 8


@dataclass(frozen=True, slots=True)
class Context:
    exits: tuple
    counters: tuple
    useful: tuple
    banks: tuple
    bim: int | None
    mask: int
    prefix: int = -1
    bound: int | None = None


@dataclass(frozen=True, slots=True)
class Decision:
    choice: int
    scores: tuple
    gap: int
    tie: bool


def clip(x, bits):
    half = 1 << (bits - 1)
    return max(-half, min(half - 1, x))


def strength(c):
    return None if c is None else c if c >= 0 else -1 - c


def labels(exits, slot, taken, last):
    """Grade complete conditional outcomes, never a raw finite negative claim."""
    if not (0 <= slot <= last <= 7):
        raise ValueError("bad selector evidence bounds")
    if taken or slot == last:
        actual = slot if taken else F
        return tuple(None if s is None else s == actual for s in exits)
    return tuple(False if s is not None and s <= slot else None for s in exits)


CONTEXT_ROWS = dict.fromkeys((
    "strength", "signhash", "up", "ua", "u", "bank", "new", "pattern", "order",
    "distance", "density", "prefix", "primary", "alternate",
), 16)
CONTEXT_ROWS.update(none=0, mixed=32, signed=64, enriched=64)


def context_index(ctx, kind):
    """Return None to bypass both read contribution and update on unavailable inputs."""
    if kind in ("none", None):
        return None
    p, a, b, _ = ctx.exits
    cp, ca = ctx.counters
    up, ua = ctx.useful
    if kind in ("strength", "signhash", "mixed", "signed", "enriched"):
        if cp is None or ca is None:
            return None
        mag = (strength(cp) << 2) | strength(ca)
        if kind == "strength":
            return mag
        if kind == "signed":
            return ((cp & 7) << 3) | (ca & 7)
        if kind == "mixed":
            return (mag << 1) | (cp < 0)
        if kind == "signhash":
            return mag ^ ((cp < 0) << 3) ^ ((ca < 0) << 1)
        if up is None or ua is None:
            return None
        return (mag << 2) | (up & 2) | (ua >> 1)
    if kind in ("up", "ua", "u"):
        hi = up if kind == "u" else strength(cp)
        lo = up if kind == "up" else ua
        return None if hi is None or lo is None else (hi << 2) | lo
    if kind in ("primary", "alternate"):
        c, u = (cp, up) if kind == "primary" else (ca, ua)
        return None if c is None or u is None else ((c & 7) << 1) | (u != 0)
    if kind == "bank":
        i, j = ctx.banks
        return (0 if i is None else 1+i//2)*4 + (0 if j is None else 1+j//2)
    if kind == "new":
        def state(c, u):
            if c is None or u is None:
                return 0
            return 1 if strength(c) == 0 and u == 0 else 2 + (u != 0)
        return state(cp, up)*4 + state(ca, ua)
    if kind == "density":
        return (min(3, ctx.mask.bit_count()) << 2) | (len(set(ctx.exits) - {None}) - 1)
    if kind == "pattern":
        return ((p == F) << 3) | ((p is not None and p == a) << 2) | (
            (p is not None and p == b) << 1) | (a is not None and a == b)
    if kind == "prefix":
        return ((ctx.prefix >= 0) << 3) | ((ctx.prefix == 7) << 2) | (
            (a is not None and a <= ctx.prefix) << 1) | (b is not None and b <= ctx.prefix)
    if kind in ("order", "distance"):
        if p is None:
            return None
        def relative(s):
            if s is None:
                return 0
            if kind == "order":
                return 1 if s < p else 2 if s == p else 3
            return min(3, abs(s-p))
        return relative(a)*4 + relative(b)
    raise ValueError(f"unknown selector context {kind}")


_FIELDS = dict(pabf=4, pa=2, pf=2, pab=3, relative=3, tournament=1, cascade=4, veto=1, fixed=0)


def fields(spec):
    return _FIELDS[spec.get("mode", "pabf")]


def validate(spec):
    for key, allowed in (
        ("mode", _FIELDS), ("context", CONTEXT_ROWS),
        ("rule", ("independent", "pair", "top", "margin", "veto", "dispute", "hybrid", "cut", "direction")),
        ("credit", ("all", "first", "best")),
        ("prior", ("none", "p", "symmetric", "coarse", "u", "pu", "veto",
                   "owner", "both", "strong", "scope", "weak", "defer")),
        ("margin", ("lead", "gap", "confidence")),
    ):
        if key in spec and spec[key] not in allowed:
            raise ValueError(f"invalid selector {key} {spec[key]!r}")
    for key in ("gate", "train", "scale"):
        if key in spec and (type(spec[key]) is not int or spec[key] < 0):
            raise ValueError(f"selector {key} requires an unsigned integer")
    if "complete" in spec and type(spec["complete"]) is not bool:
        raise ValueError("selector complete requires a boolean")
    if spec.get("rule") in ("cut","dispute","hybrid") and spec.get("mode") not in ("relative","tournament"):
        raise ValueError("dispute learning requires a relative field per alternative")
    if spec.get("rule")=="direction" and spec.get("mode")!="veto":
        raise ValueError("a direction update needs a first-dispute sign")


def _prior(ctx, spec):
    prior = spec.get("prior", "none")
    if prior == "none":
        return (0, 0, 0, 0)
    p, a = (strength(c) or 0 for c in ctx.counters)
    u, v = ctx.useful
    if prior == "p":
        return ((0, 1, 2, 4)[p], 0, 0, 0)
    if prior == "u":
        return (u or 0, v or 0, 0, 0)
    if prior == "owner":
        return (u or 0, 0, 0, 0)
    if prior == "strong":
        return (4*int(p==3), 0, 0, 0)
    if prior == "both":
        return ((u or 0)+3*int(p==3), 0, 0, 0)
    if prior == "scope":
        # Price only a dispute inside the primary claim. Its certainty
        # cannot attach to a suffix supplied by the alternate or BIM.
        bonus = (u or 0)+3*int(p==3)
        return tuple(-bonus if ctx.bound is not None and ctx.exits[0] is not None
                     and s is not None and s!=ctx.exits[0] and min(s,ctx.exits[0])<=ctx.bound
                     else 0 for s in ctx.exits)
    if prior == "weak":
        return (0,int(ctx.counters==(-1,None)),0,0)
    if prior == "defer":
        # Let an output-only qualifier make the entire fixed decision.
        return (0,1,0,0)
    if prior == "pu":
        return (p + (u or 0), a + (v or 0), ctx.bim or 0, 0)
    if prior == "veto":
        # Only penalize an exit that contradicts the protected prefix.
        return tuple(-p if s is not None and s <= ctx.prefix else 0 for s in ctx.exits)
    if prior == "coarse":
        p, a = ((0, 1, 1, 2)[q] for q in (p, a))
    scale = spec.get("scale", 2)
    return (scale*p, scale*a, (scale*(ctx.bim or 0)+1)//2, 0)


def _active(ctx, indices):
    return [i for i in indices if (s := ctx.exits[i]) is not None
            and (s == F or (0 <= s < F and ctx.mask & (1 << s)))]


def decide(ctx, sums, spec, threshold=None):
    """Choose one legal outcome. The optional threshold here overrides inference only."""
    mode = spec.get("mode", "pabf")
    if len(sums) != _FIELDS[mode]:
        raise ValueError("wrong number of selector fields")
    x = ctx.exits
    scores = list(_prior(ctx, spec))
    indices = (0, 3) if mode == "pf" else (0, 1) if mode in ("pa", "tournament") else (
        (0, 1, 2) if mode == "pab" else range(4))
    active = _active(ctx, indices)
    if not active:
        return Decision(3, (None, None, None, 0), 0, False)
    if mode == "veto":
        # Keep P on a tie. One bit chooses the earliest dispute versus a
        # deterministic continuation, which need not be the actual suffix.
        first = min(active, key=lambda i: x[i])
        other = next((i for i in active if x[i] != x[first]), None)
        active = [first]
        if other is not None:
            active = sorted((first, other))
            scores[other] += sums[0]
    elif mode == "cascade":
        # Compare defer against 0. Within the defer group only relative
        # scores matter. Do not let a duplicate of P take the defer path.
        others = [i for i in active if i and x[i] != x[0]]
        if others:
            top = max(sums[i] for i in others)
            for i in others:
                scores[i] += sums[0] + sums[i] - top
        active = [i for i in active if not i or i in others]
    elif mode != "fixed":
        offset = int(mode in ("relative", "tournament"))
        for i, w in zip(indices[offset:], sums):
            scores[i] += w
    scores = tuple(v if i in active else None for i, v in enumerate(scores))
    best = max(active, key=scores.__getitem__)
    second = max((scores[i] for i in active if x[i] != x[best]), default=None)
    if second is None:
        return Decision(active[0], scores, 0, False)
    gap = scores[best] - second
    if 0 in active and x[best] != x[0]:
        # A duplicated P is still a single outcome in the lead comparison.
        baseline = max(scores[i] for i in active if x[i] == x[0])
        lead = scores[best] - baseline
        measure = spec.get("margin", "lead")
        gate = spec.get("gate", 0) if threshold is None else threshold
        if measure == "confidence":
            gate += strength(ctx.counters[0]) or 0
        if lead == 0 or (gap if measure == "gap" else lead) < gate:
            best = 0
    elif x[best] == x[0]:
        best = 0
    return Decision(best, scores, gap, gap == 0)


def delta(ctx, decision, labels, spec, threshold=None, *, observed=None):
    """Signed increments for each addressed word, once per confirmed request.

    A positive relative field supports the challenger. A positive veto field
    skips the earliest dispute. All absolute fields support their own outcome.
    """
    mode = spec.get("mode", "pabf")
    rule = spec.get("rule", "independent")
    x = ctx.exits
    scores = decision.scores
    active = [i for i, s in enumerate(scores) if s is not None]
    zero = (0,) * fields(spec)
    if mode == "fixed" or len({x[i] for i in active}) < 2:
        return zero
    if spec.get("complete") and any(s is not None and labels[i] is None for i, s in enumerate(x)):
        return zero
    if spec.get("skip_all_wrong") and all(s is None or v is False for s,v in zip(x,labels)):
        # No provider could have won. A partial NT leaves F unknown.
        return zero
    if mode == "veto" or rule == "veto":
        pivot = min(active, key=lambda i: x[i])
        if rule=="direction":
            slot,taken=observed
            if slot<x[pivot]:
                return zero
            at_pivot=slot==x[pivot] and taken
            train=spec.get("train",2) if threshold is None else threshold
            if (x[decision.choice]==x[pivot])==at_pivot and decision.gap>=train:
                return zero
            return (-1 if at_pivot else 1,)
        # An all-wrong result may mean the real T preceded the pivot.
        # Only an observed pivot, or a known T at it, settles this question.
        if labels[pivot] is None or not any(v is True or (v is None and s is not None)
                                            for v, s in zip(labels, x)):
            return zero
        if mode == "veto":
            return (-1 if labels[pivot] else 1,)
    if mode in ("relative", "tournament") or rule == "pair":
        if rule in ("dispute","hybrid") and 0 in active:
            # Learn the direction at the first different slot. A later
            # nomination wins the NT question even if its exit is still unknown.
            slot,taken = observed
            def advantage(i):
                if i not in active or x[i]==x[0]:
                    return 0
                if rule=="hybrid" and labels[i] is False and labels[0] is False:
                    # A correct veto is insufficient once its suffix also failed.
                    return 0
                pivot = min(x[i],x[0])
                if slot < pivot:
                    return 0
                return 1 if (pivot==x[i])==(slot==pivot and taken) else -1
            return tuple(advantage(i+1) for i in range(len(zero)))
        if rule=="cut" and 0 in active and labels[0] is None:
            return tuple(-int(i+1 in active and labels[i+1] is False) for i in range(len(zero)))
        if 0 not in active or labels[0] is None:
            return zero
        diffs = [int(labels[i]) - int(labels[0]) if i in active and labels[i] is not None else 0
                 for i in (1, 2, 3)]
        if mode in ("relative", "tournament"):
            return tuple(diffs[:len(zero)])
        # Opponents change independently. P receives at most one step.
        steps = [int(labels[0])*2-1 if any(diffs) else 0, *diffs]
    else:
        train = spec.get("train", 2) if threshold is None else threshold
        if rule != "top" and labels[decision.choice] is not False and decision.gap >= train:
            return zero
        right = [i for i in active if labels[i] is True]
        wrong = [i for i in active if labels[i] is False]
        if rule in ("margin", "top"):
            if not (right and wrong):
                return zero
            wrong = [max(wrong, key=scores.__getitem__)]
        elif rule == "veto":
            right = [i for i in right if x[i] == x[pivot]]
            wrong = [i for i in wrong if x[i] == x[pivot]]
        credit = spec.get("credit", "all")
        if right and credit != "all":
            right = [right[0] if credit == "first" else max(right, key=scores.__getitem__)]
        steps = [int(i in right) - int(i in wrong) for i in range(4)]
    if mode == "cascade":
        steps[0] = (-1 if labels[0] else 1) if 0 in active and labels[0] is not None and any(
            i in active and labels[i] is not None and labels[i] != labels[0] for i in (1, 2, 3)) else 0
    if mode == "pf":
        return steps[0], steps[3]
    return tuple(steps[:len(zero)])
