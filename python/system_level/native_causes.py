"""Bounded, read-only attribution for one-record versus per-slot TAGE.

The shadow records immutable facts at each lookup and BTQ service. All joins,
alternative votes and owner checks are diagnostics only.
"""
import argparse
from collections import Counter, defaultdict
import json

import yaml

from .config import UniqueLoader, configure
from .exit_sequence_diagnostics import observe
from .exit_sequence_study import BUILD, MeasuredBlocks, SEED, SPEC, cached
from .frontend import forward_branch
from .profiles import merge
from .training_study import VALIDATE

OUT = BUILD / "native-causes"
WORKLOADS = ("sglib-combined", "cubic", "aha-mont64", "slre", "ud")
WARM = 1024
PROFILES = ("full", "edge_tier", "edge_tier_native", "original_index", "edge")
CROSSES = ("small_512_h1", "small_2048_h1", "small_2048_h4",
           "large_512_h1", "large_512_h4", "large_2048_h4")
PROBES = {"edge_longest": dict(policy="longest"), "edge_no_merge": dict(merge=False),
          "edge_no_deepen": dict(sequence=dict(deepen=False)),
          "edge_no_transition": dict(sequence=dict(transition=False))}


def selected(name):
    return PROFILES + (CROSSES + tuple(PROBES) if name == "sglib-combined" else ("edge_longest",))


def setup(profiles):
    raw = yaml.load(SPEC.read_text(), Loader=UniqueLoader)
    opts = {p["name"]: p for p in raw["branch_prediction"]["profiles"]}
    opts["original_index"] = merge(opts["edge_tier_native"], dict(
        name="original_index", predictor=dict(sequence=dict(fold=False))))
    opts["edge"] = merge(opts["original_index"], dict(name="edge", predictor=dict(sequence=dict(agree=False))))
    for name, predictor in PROBES.items():
        opts[name] = merge(opts["edge"], dict(name=name, predictor=predictor))
    for name in CROSSES:
        depth, bim, stride = name.split("_")
        opts[name] = merge(opts["edge_tier" if depth == "small" else "edge_tier_native"], dict(
            name=name, predictor=dict(hysteresis=int(stride[1:])), bim=dict(entries=int(bim))))
    raw["branch_prediction"]["profiles"] = [opts[k] for k in profiles]
    raw["simulation"]["warmup_instructions"] = WARM
    return configure(raw)


def probe(sim):
    finish = observe(sim, WARM)
    fe = sim.frontend
    t = fe.predictors.tage
    assert t.records == (1 if t.exit else 8) and t.pc_mode == "fetch_start"
    lookup, write, train = fe.direction_lookup, t._tagged_write, fe.train_client
    reads, service = {}, {}
    writes = []
    last = {}
    lengths = [b["history_length"] for b in t.tables]

    def cell(loc):
        entry = t._resident(loc)
        if entry is None:
            return None
        slot = entry.tag.slot if t.exit else loc[-1]
        tag = entry.tag.tag if t.exit else entry.tag
        return [tag, slot, entry.counter, entry.useful]

    def direction(b, history):
        result = lookup(b, history)
        for item in fe.conditional_slots(b):
            if item.pc not in result:
                continue
            m = result[item.pc][1]["tage"]
            slot = item.pc >> 2 & 7
            rows = []
            for bank in range(len(lengths)):
                index, tag = t.location(bank, b.pc, history)
                loc = bank, index, 0 if t.exit else slot
                rows.append((index, tag, cell(loc), last.get(loc)))
            reads[b.seq, slot] = dict(
                rows=rows, write_count=len(writes), allocation=m["allocation"],
                bim=m["bim"][1], base=(m["bim"][1] >= 2) ^ (t.agree and forward_branch(item)),
                used_alt=m["used_alt"])
        return result

    def tagged_write(w, stats, *, physical=True, install=False):
        loc = w.location
        before = cell(loc)
        write(w, stats, physical=physical, install=install)
        after = cell(loc)
        if w.tag is None and before == after:
            return
        entry = fe.btq.servicing
        source = entry.fetched.source if entry else None
        if entry:
            assert entry.safe and entry.index is not None
        writes.append(dict(cycle=sim.cycle, index=entry.index if entry else None,
                           location=loc, before=before, after=after, install=install,
                           start=source.pc if source else None, history=source.lookup_history if source else None,
                           previous=last.get(loc)))
        last[loc] = len(writes) - 1

    def train_client(entry, cycle, client):
        if client != "tage":
            return train(entry, cycle, client)
        first = len(writes)
        train(entry, cycle, client)
        service[entry.index] = dict(
            predicted=entry.fetched.predicted, confirmed=entry.confirmed, update=cycle,
            writes=list(range(first, len(writes))))

    fe.direction_lookup, t._tagged_write, fe.train_client = direction, tagged_write, train_client

    def collect():
        data = finish()
        for r in data["observations"]:
            r.update(reads.get((r["request"], r["slot"]), {}))
            r.update(service.get(r["index"], {}))
        return dict(**data, lengths=lengths, writes=writes)

    return collect


def run(name, cfg, arch, data):
    program, times, elf, signature = data
    sim = MeasuredBlocks(arch, cfg, program, times, seed=SEED, elf=elf)
    collect = probe(sim)
    result = sim.run()
    d = collect()
    rows = d["observations"]
    c = sim.stats.counts
    assert result["committed"] + WARM == sim.cursor == len(program)
    assert len(rows) == c["bp_cond_instructions"]
    assert sum(r["miss"] for r in rows) == c["bp_measured_mispredictions:conditional"]
    assert len({r["index"] for r in rows}) == len(rows)
    return dict(name=name, arch=arch, cycles=result["cycles"], n=result["committed"],
                overhang=sim.overhang, signature=signature, counts=dict(c), **d)


def checkpoint(names):
    OUT.mkdir(exist_ok=True)
    for name in names:
        profiles = selected(name)
        cfg = setup(profiles)
        new = None
        expected = None
        for profile, arch in zip(profiles, cfg["architectures"]["enabled"], strict=True):
            path = OUT / f"{name}.{profile}.json"
            if path.exists():
                d = json.loads(path.read_text())
                assert d["arch"] == arch
            else:
                if new is None:
                    new = cached(name, cfg, *VALIDATE[name])
                d = run(name, cfg, arch, new)
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(d))
                tmp.replace(path)
            work = d["signature"], [(r["index"], r["pc"], r["actual"]) for r in d["observations"]]
            assert expected is None or expected == work
            expected = work
            print(name, profile, d["cycles"], d["counts"]["bp_measured_mispredictions:conditional"], flush=True)


def attribution(d, full):
    """Overlapping witnesses. No attempt to assign a fixed cycle cost to a miss."""
    observations, lengths = d["observations"], d["lengths"]
    live, displaced, previous = {}, {}, {}
    writes = d["writes"]
    totals = Counter()
    offset = 0

    def key(event, bank):
        return bank, event["start"], event["history"] & ((1 << lengths[bank]) - 1)

    for i, r in enumerate(observations):
        labels = r["labels"] = []
        if not r["snapshot"]:
            labels.append("no_snapshot")
            continue
        # Replay physical generations up to this exact lookup, including warm-up.
        assert offset <= r["write_count"]
        for w in writes[offset:r["write_count"]]:
            loc = tuple(w["location"])
            if w["install"]:
                if loc in live:
                    displaced[live[loc]] = w
                live[loc] = key(w, loc[0])
                displaced.pop(live[loc], None)
            elif w["after"] is None:
                live.pop(loc, None)
        offset = r["write_count"]
        p, s = r["provider"], r["slot"]
        if p is None:
            labels.append("fallback")
        else:
            row = r["rows"][p][0]
            owner = live[p, row, s if full else 0]
            if full and any(other != owner for col in range(8)
                            if (other := live.get((p, row, col))) is not None):
                labels.append("coexist")
            if owner != key(r, p):
                labels.append("alias")
            else:
                old = previous.get((key(r, p), s))
                if old and old["actual"] != r["actual"]:
                    labels.append("B")
                    if old["history"] == r["history"]:
                        labels.append("same64")
                    elif old.get("update", 0) >= r["lookup"]:
                        labels.append("pending")
                    r["previous_outcome"] = old["index"]
        if not full:
            for bank in range(len(lengths)):
                lost = displaced.get(key(r, bank))
                if lost is None:
                    continue
                _, slot, c, _ = lost["before"]
                if (slot in r["eligible"] or (slot == 7 and c < 0)) and s <= slot:
                    vote = c >= 0 and s == slot
                    if vote == r["actual"]:
                        labels.append("A")
                        r["eviction"] = lost["index"]
                        break
        if r["miss"] and not r["actual"] and s != r["eligible"][-1]:
            labels.append("C")
            # Offline join only. Never relabel the earlier prediction or its update.
            for later in observations[i+1:]:
                if (later["pc"] - r["pc"] != (later["index"] - r["index"]) * 4 or
                        later["pc"] >> 5 != r["pc"] >> 5 or later["slot"] not in r["eligible"]):
                    break
                assert later["request"] != r["request"]
                if later["actual"]:
                    labels.append("hidden_T")
                    r["suffix"] = later["index"]
                    break
        for bank in range(len(lengths)):
            previous[key(r, bank), s] = r
        totals.update(labels)
        totals["raw_wrong"] += r["base"] != r["actual"]
        totals["fixed"] += r["base"] != r["actual"] and not r["miss"]
        totals["spoiled"] += r["base"] == r["actual"] and r["miss"]
        if r["miss"]:
            totals.update("miss_" + label for label in labels)
    if all(r["snapshot"] for r in observations):
        assert totals["raw_wrong"] - totals["fixed"] + totals["spoiled"] == sum(
            r["miss"] for r in observations)
    return totals


def compare(a, b):
    counts, pc, changed = Counter(), defaultdict(Counter), []
    for x, y in zip(a, b, strict=True):
        assert (x["index"], x["pc"], x["actual"]) == (y["index"], y["pc"], y["actual"])
        if x["miss"] == y["miss"]:
            continue
        changed.append(x["index"])
        move = "fixed" if x["miss"] else "lost"
        counts[move] += 1
        counts[move + "_other_start"] += x["start"] != y["start"]
        counts[move + "_third_" + str((x["index"] - WARM) // 1000)] += 1
        pc[hex(x["pc"])][move] += 1
        counts.update(move + "_left_" + label for label in x["labels"])
        counts.update(move + "_right_" + label for label in y["labels"])
    return dict(counts=counts, pc=pc, indices=changed)


def analyze(name):
    annotated, totals, pairs = {}, {}, {}
    for profile in selected(name):
        d = json.loads((OUT / f"{name}.{profile}.json").read_text())
        totals[profile] = attribution(d, profile == "full")
        annotated[profile] = d["observations"]
        for other in annotated:
            if other != profile:
                pairs[other + "-" + profile] = compare(annotated[other], annotated[profile])
    indices = {p: {r["index"]: r["labels"] for r in rows} for p, rows in annotated.items()}
    (OUT / f"{name}.summary.json").write_text(json.dumps(dict(totals=totals, pairs=pairs, indices=indices)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", choices=WORKLOADS, nargs="+")
    args = parser.parse_args()
    checkpoint(args.names)
    for name in args.names:
        analyze(name)


if __name__ == "__main__":
    main()
