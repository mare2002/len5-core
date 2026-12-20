"""Offline branch pairing for sc_diagnosis.watch outputs, never predictor inputs."""
import argparse
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path


def load(path):
    with gzip.open(path, "rt") as f:
        trace = json.load(f)
    job = path.parents[2] / path.parent.name / path.with_suffix(".json").name
    data = json.loads(job.read_text())
    obs = trace["observations"]
    assert len(obs) == data["counts"]["bp_cond_instructions"]
    assert sum(r["miss"] for r in obs) == data["misses"]
    assert len({r["index"] for r in obs}) == len(obs)
    trace["job"] = data
    return trace


def context(r, bank, bits, packed):
    return bank, r["start"], r["history"] & ((1 << bits[bank]) - 1), -1 if packed else r["slot"]


def credible(entry, r, packed):
    """A displaced payload once held a correct direction on the confirmed lane."""
    _, pos, c, _ = entry
    if not packed:
        return pos == r["slot"] and (c >= 4) == r["actual"]
    return (pos in r["eligible"] or c < 0 and pos == 7) and r["slot"] <= pos and (
        c >= 0 and pos == r["slot"]) == r["actual"]


def annotate(trace):
    """Replay only physical generations, in the exact order of captured reads and writes."""
    rows, writes = trace["observations"], trace["writes"]
    bits, packed = trace["lengths"], trace["packed"]
    live, displaced = {}, {}
    cursor = 0
    # Requests may relookup. Each record logs the number of writes visible at that lookup.
    for r in sorted((r for r in rows if "write_count" in r), key=lambda row: row["write_count"]):
        while cursor < r["write_count"]:
            _, index, loc, before, after, install, pc, hist = writes[cursor]
            loc = tuple(loc)
            bank = loc[0]
            if install:
                if loc in live:
                    old = live[loc]
                    displaced[old["key"]] = (before, index, old["reused"], old["install"])
                key = (bank, pc, hist & ((1 << bits[bank]) - 1), -1 if packed else loc[2])
                live[loc] = dict(key=key, install=index, reused=False, flips=0, last=cursor)
                displaced.pop(key, None)
            elif after is None:
                live.pop(loc, None)
            elif loc in live:
                if packed and before and (before[1] != after[1] or (before[2] < 0) != (after[2] < 0)):
                    live[loc]["flips"] += 1
                live[loc]["last"] = cursor
            cursor += 1

        tags = r["labels"] = []
        hits = r["voters"] = [h for h in r["hits"] if packed or h[1] == r["slot"]]
        p = r["provider"]
        if p is None:
            tags.append("BIM")
        for bank, slot, c, u, alias in hits:
            loc = (bank, *r["locations"][bank])
            cell = live[loc]
            key = context(r, bank, bits, packed)
            assert alias == (cell["key"] != key)
            cell["reused"] = True
            if bank == 3 and alias:
                tags.append("T3_alias")
                tags.append("T3_same_start" if cell["key"][1] == r["start"] else "T3_other_start")
            if bank != p:
                continue
            r.update(owner=cell["key"], install=cell["install"], last_write=cell["last"], C=c, U=u,
                     claim=slot, strength=(c + 1 if c >= 0 else -c) if packed else max(c-3, 4-c))
            if alias:
                tags.append("alias")
            if r["strength"] == 1:
                tags.append("weak")
            if cell["flips"] >= 2:
                tags.append("repeat_retarget")
            if not packed and any(
                    (other := live.get((bank, loc[1], i))) and other["key"][1:3] != key[1:3]
                    for i in range(8) if i != r["slot"]):
                tags.append("coexist")
        for bank in range(len(bits)):
            loss = displaced.get(context(r, bank, bits, packed))
            if loss is None or not credible(loss[0], r, packed):
                continue
            tags.append("evicted_correct_vote")
            if not loss[2]:
                tags.append("evicted_before_hit")
            r["evicted"] = (bank, *loss)
            break

    previous = {}
    for i, r in enumerate(rows):
        labels = r.setdefault("labels", [])
        if "write_count" not in r or not r["snapshot"]:
            labels.append("no_snapshot")
            continue
        p = r["provider"]
        s = r["slot"]
        truncated = r["miss"] and not r["actual"] and s != r["eligible"][-1]
        if truncated:
            labels.append("cut")
            # Offline witness only. Do not join independent recovery requests in training.
            for k in range(i+1, len(rows)):
                n = rows[k]
                if (n["pc"] - r["pc"] != 4 * (n["index"] - r["index"])
                        or n["pc"] >> 5 != r["pc"] >> 5 or n["slot"] not in r["eligible"]):
                    break
                if n["actual"]:
                    assert n["request"] != r["request"]
                    labels.append("hidden_T")
                    r["hidden"] = n["index"]
                    break
        if r["training"] == "drop":
            labels.append("dropped")
        if r["relookups"]:
            labels.append("relookup")
        if p is not None:
            old = previous.get((context(r, p, bits, packed), s))
            if old:
                r["prior"] = old["index"]
                if old["training"] == "drop":
                    labels.append("prior_drop")
                if old.get("update", -1) >= r["lookup"]:
                    labels.append("pending")
                if "exit_retargets" in old.get("events", ()):
                    labels.append("prior_retarget")
                if "alias" not in labels and old["actual"] != r["actual"]:
                    labels.append("history_conflict")
                    if old["history"] == r["history"]:
                        labels.append("same64")
        if packed and r.get("allocation") is None:
            labels.append("deepest" if p == len(bits)-1 else "no_way")
        for bank in range(len(bits)):
            previous[context(r, bank, bits, packed), s] = r

    return rows


def summarize(rows):
    """Break down a selected side of a paired comparison on the common reached stream."""
    dist = defaultdict(Counter)
    for r in rows:
        fields = dict(pc=hex(r["pc"]), slot=r["slot"], start=(r["start"] >> 2) & 7,
                      active=len(r["eligible"]), provider=r["provider"], C=r.get("C"), U=r.get("U"),
                      strength=r.get("strength"), alternate=r["alt"], training=r["training"],
                      actual="T" if r["actual"] else "N", prior_loss=r["prior_loss"])
        for k, v in fields.items():
            dist[k][str(v)] += 1
        if "sc_accept" in r:
            dist["intervention"]["accepted" if r["sc_accept"] else "pass"] += 1
            dist["intervention"]["proposed"] += r["sc_proposed"] != r["sc_raw"]
            dist["intervention"]["raw_error"] += r["sc_raw"] != r["actual"]
            dist["intervention"]["raw_cut_earlier"] += (r["sc_raw_exit"] is not None
                                                         and r["sc_raw_exit"] < r["slot"])
        dist["labels"].update(r["labels"])
        dist["service_events"].update(r.get("events", ()))
        dist["redirects"].update(r["redirects"])
    return dict(n=len(rows), **dist)


def matched(left, right):
    """Fail on a changed timing seed, region, measured digest or dynamic event."""
    for key in ("signature", "seed", "warmup", "n", "stream"):
        assert left["job"][key] == right["job"][key], key
    for x, y in zip(left["observations"], right["observations"], strict=True):
        assert (x["index"], x["pc"], x["actual"]) == (y["index"], y["pc"], y["actual"])
        yield x, y


def compare(left, right):
    """Unchanged commits, timings and seed are prerequisites. A hit exchange is not a cycle estimate."""
    a, b = left["observations"], right["observations"]
    fixed, lost, net = [], [], Counter()
    changed = Counter()
    for i, (x, y) in enumerate(matched(left, right)):
        if x["miss"] == y["miss"]:
            continue
        recover = x["miss"]
        (fixed if recover else lost).append(i)
        net[hex(y["pc"])] += -1 if recover else 1
        changed["fixed_new_start" if recover else "lost_new_start"] += x["start"] != y["start"]
        changed["fixed_new_hist" if recover else "lost_new_hist"] += x["history"] != y["history"]
    assert len(lost) - len(fixed) == right["job"]["misses"] - left["job"]["misses"]
    return dict(fixed=len(fixed), lost=len(lost), net=net, changed=changed,
                **{k: summarize([side[i] for i in indices])
                   for k, side, indices in (("lost_from", a, lost), ("lost_to", b, lost),
                                            ("fixed_from", a, fixed), ("fixed_to", b, fixed))},
                fixed_indices=[a[i]["index"] for i in fixed], lost_indices=[a[i]["index"] for i in lost])


def lane_paths(left, right):
    """Separate parent-to-raw and raw-to-final changes in an SC run, per reached lane.

    A previous harmful majority is a diagnostic on measured, safely serviced
    overrides only. It does not change the trace or suppress subsequent outcomes.
    """
    packed = right["packed"]
    dist = defaultdict(Counter)
    events = []
    for x, r in matched(left, right):
        if "sc_accept" not in r:
            dist["unusable"]["no_vote"] += 1
            continue
        raw_error = r["sc_raw"] != r["actual"]
        assert r["sc_accept"] == (raw_error != r["miss"])
        bank = r["provider"]
        alias = any(h[0] == bank and (packed or h[1] == r["slot"]) and h[4] for h in r["hits"])
        alt = r["alt"] == r["slot"] if packed else r["alt"]
        deep = bank in (4, 5)
        group = "deep" if deep else "other"
        movement = ("deep" if x["provider"] in (4, 5) else "other") + "_to_" + group
        region = ("H8_H16" if bank in (2, 3) else group)
        pc = hex(r["pc"])
        for k in ("all", pc, pc + "_" + movement, movement, region,
                  region + ("_alias" if alias else "_exact"),
                  region + ("_disagree" if alt != r["sc_raw"] else "_agree"),
                  region + ("_low" if abs(r["sc_score"]) <= 12 else "_high")):
            a = dist[k]
            a["reached"] += 1
            a["changed_start"] += x["start"] != r["start"]
            a["changed_history"] += x["history"] != r["history"]
            a["parent_miss"] += x["miss"]
            a["raw_miss"] += raw_error
            a["final_miss"] += r["miss"]
            if x["miss"] != raw_error:
                a["raw_fix" if x["miss"] else "raw_loss"] += 1
            if r["sc_accept"]:
                a["saved" if raw_error else "hurt"] += 1
            if x["miss"] != r["miss"]:
                result = "fix" if x["miss"] else "loss"
                a[result] += 1
                if r["sc_accept"]:
                    a["accepted_" + result] += 1
        if r["sc_accept"]:
            key = bank, alt != r["sc_raw"]
            events.append((r["lookup"], 0, r["index"], key, r["miss"]))
            if "update" in r:
                events.append((r["update"], 1, r["index"], key, r["miss"]))
    prior_balance = Counter()
    for _, service, _, key, error in sorted(events):
        if service:
            prior_balance[key] += 1 if error else -1
        elif prior_balance[key] > 0:
            dist["prior_harmful_majority"]["hurt" if error else "saved"] += 1
    return dist


def history_ambiguity(rows):
    """In-sample optimistic error floor of a static function keyed by start, PC and a history suffix."""
    out = {}
    for n in (0, 2, 4, 8, 16, 32, 64):
        buckets = defaultdict(lambda: [0, 0, 0])
        for r in rows:
            b = buckets[r["start"], r["pc"], r["history"] & ((1 << n)-1)]
            b[int(r["actual"])] += 1
            b[2] += int(r["miss"])
        total = Counter(keys=len(buckets))
        for nt, t, m in buckets.values():
            total["errors"] += min(nt, t)
            total["mixed"] += bool(nt and t)
            if nt+t == 1:
                total["singletons"] += 1
                total["singleton_misses"] += m
        out[n] = total
    return out


def alias_intervention(trace):
    """Probe omitting T3 aliases from a fixed lookup. Pure label oracle, no feedback."""
    packed = trace["packed"]
    counts = Counter()
    starts = Counter()
    prefix = defaultdict(dict)
    for r in trace["observations"]:
        if not r["snapshot"]:
            continue
        slot = r["slot"]
        votes = prefix[r["request"]]
        votes[slot] = r["bim"] >= 2
        if packed and not r["deciding"]:
            continue
        hits = r["voters"]
        if "T3_alias" not in r["labels"]:
            continue
        starts[hex(r["start"])] += 1
        counts["total"] += 1

        def choose(h):
            if not packed:
                # Full TAGE uses BIM for a lone weak primary, no weak tagged alternate.
                return (votes[slot] if not h or len(h) == 1 and h[0][2] in (3,4)
                        else h[-1][2] >= 4)
            end = -1
            for bank, at, c, u, alias in reversed(h):
                if c < 0:
                    end = max(end, at)
                elif at > end:
                    return at
            return next((s for s, yes in votes.items() if s > end and yes), None)

        raw = choose(hits)
        raw_wrong = raw != (slot if r["actual"] else None) if packed else raw != r["actual"]
        assert raw_wrong == r["miss"]
        replacement = choose([h for h in hits if h[0] != 3])
        if not packed:
            still_wrong = replacement != r["actual"]
        elif r["actual"]:
            still_wrong = replacement != slot
        else:
            still_wrong = replacement is not None and replacement <= slot
            if not still_wrong and slot != r["eligible"][-1]:
                counts["opens_suffix"] += 1
        phase = ("saved" if not still_wrong else "still_wrong") if raw_wrong else (
                 "lost" if still_wrong else "still_right")
        counts[phase] += 1
        counts[phase + ("_same_start" if "T3_same_start" in r["labels"] else "_other_start")] += 1
    return dict(counts=counts, top=starts.most_common(12))


def force_alternate(trace):
    """Evaluate raw alternate substitution on the observed interval only."""
    by_gate = defaultdict(Counter)
    packed = trace["packed"]
    for r in trace["observations"]:
        if not r["snapshot"] or r["provider"] is None or packed and not r["deciding"]:
            continue
        alt = r["alt"]
        if alt == (r["winner"] if packed else r["raw"]):
            continue
        if packed:
            open_suffix = (not r["actual"] and r["slot"] != r["eligible"][-1]
                           and (alt is None or alt > r["slot"]))
            ok = alt == r["slot"] if r["actual"] else alt is None
        else:
            open_suffix = False
            ok = alt == r["actual"]
        label = ("unknown" if open_suffix else "fixed" if ok and r["miss"] else
                 "lost" if not ok and not r["miss"] else "both_wrong" if r["miss"] else "both_right")
        by_gate["all"][label] += 1
        if r["strength"] == 1:
            by_gate["weak"][label] += 1
            if r["U"] == 0:
                by_gate["weak_u0"][label] += 1
    return by_gate


def divergence(left, right):
    """Trace first different logical write and use. Omit unchanged writes only from comparison."""
    streams = [[(i, w) for i, w in enumerate(t["writes"]) if w[3] != w[4] or w[5]]
               for t in (left, right)]
    for (i, x), (j, y) in zip(*streams):
        if x == y:
            continue
        # One side can retain only the allocation. Choose the missing write's bank.
        delta = y if x[5] and not y[5] else x
        events = []
        for t, position in ((left, i), (right, j)):
            service = next((r for r in t["observations"] if r["index"] == delta[1]), None)
            reads = [r for r in t["observations"]
                     if r.get("provider") == delta[2][0] and r.get("write_count", -1) > position
                     and r["locations"][r["provider"]] == delta[2][1:]]
            bank_writes = [w for w in t["writes"][:position] if w[2][0] == delta[2][0]]
            events.append(dict(service=service, next_read=reads[0] if reads else None,
                               previous=bank_writes[-8:]))
        return dict(left=x, right=y, events=events)
    return None


def interventions(rows, packed):
    """Tally reached lanes separately from conclusive first-exit decisions."""
    result = defaultdict(Counter)
    for r in rows:
        if "sc_accept" not in r:
            continue
        prefix = r["sc_raw_exit"] is not None and r["sc_raw_exit"] < r["slot"]
        alt = r["alt"] == r["slot"] if packed else r["alt"]
        state = "saved" if r["sc_raw"] != r["actual"] else "hurt"
        proposed = r["sc_raw"] != r["sc_proposed"]
        margin = abs(r["sc_score"])
        bucket = next((limit for limit in (6, 12, 20, 32, 64) if margin <= limit), "high")
        for k, value in (("strength", r["sc_c"]), ("prior_T", r["sc_raw"]),
                         ("U", r.get("U")), ("prefix_cut", prefix), ("alias", "alias" in r.get("labels", ())),
                         ("alternate_differs", r["sc_raw"] != alt), ("margin_up_to", bucket),
                         ("provider", r.get("provider")), ("slot", r["slot"])):
            dist = result[f"{k}_{value}"]
            dist["reached"] += 1
            dist["raw_error"] += r["sc_raw"] != r["actual"]
            dist["attempt"] += proposed
            if proposed:
                dist[("accepted_" if r["sc_accept"] else "rejected_") + state] += 1
        if r["sc_accept"]:
            label = "hurt" if r["miss"] else "saved"
            result["lane"][label] += 1
            result["lane"][label + "_strength" + str(r["sc_c"])] += 1
            result["lane"][label + "_pc_" + hex(r["pc"])] += 1
            assert (r["sc_proposed"] != r["actual"]) == r["miss"]
        if not r["deciding"]:
            continue
        raw, chosen, slot = r["sc_raw_exit"], r["winner"], r["slot"]
        if raw == chosen:
            continue
        moved = "create" if raw is None else "remove" if chosen is None else (
                "earlier" if chosen < raw else "later")
        if not r["actual"] and slot != r["eligible"][-1] and (raw is None or raw > slot):
            grade = "unknown"
        elif not r["miss"]:
            grade = "saved"
        elif raw == (slot if r["actual"] else None):
            grade = "hurt"
        else:
            grade = "wrong_to_wrong"
        result["exit"][grade] += 1
        result["exit"][grade + "_" + moved] += 1
    return result


def dossier(t):
    rows, job = t["observations"], t["job"]
    info = dict(profile=job["profile"], cycles=job["cycles"], misses=job["misses"],
                all=summarize(rows), errors=summarize([r for r in rows if r["miss"]]),
                ambiguity=history_ambiguity(rows), interventions=interventions(rows, t["packed"]))
    if job["profile"] in ("full", "dual", "dual_tail", "dual_two", "dual_full", "fork_long"):
        info["alias_oracle"] = alias_intervention(t)
        info["force_alt"] = force_alternate(t)
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parent", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    a, b = load(args.parent), load(args.candidate)
    annotate(a)
    annotate(b)
    data = dict(parent=dossier(a), candidate=dossier(b), paired=compare(a, b))
    if (a["job"]["profile"], b["job"]["profile"]) == ("fork_long", "dual_full"):
        data["divergence"] = divergence(a, b)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.out.with_suffix(".json.part")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(args.out)


if __name__ == "__main__":
    main()
