"""Audit archived Refined Exit misses with bounded, read-only cycle probes.

Run with PYTHONPATH=python python3 -m system_level.training_coverage.
"""
from collections import Counter
import json

from .exit_sequence_diagnostics import observe
from .exit_sequence_study import cached
from .positive_study import BUILD, HOLDOUT, SCREEN, SEED, StudyBlocks, plan, resolve


ARCHIVE = BUILD / "positive-study"
SHORT = {"ud": 1400, "nsichneu": 2000}


def exposure(branches):
    """Use retired order for prior observations. Availability of prior writes is separate."""
    seen, taken, starts = set(), set(), set()
    misses = Counter()
    for r in branches:
        pc = r["pc"]
        key = r["start"], pc
        if r["actual"]:
            if r["miss"]:
                kind = ("scrub" if not r["snapshot"] else "first_pc" if pc not in seen
                        else "first_t" if pc not in taken else "other_start" if key not in starts
                        else "repeat")
                misses[kind] += 1
                if r["snapshot"]:
                    assert not any(h[1] == r["slot"] and h[2] > 0 for h in r["hits"])
            taken.add(pc)
            starts.add(key)
        seen.add(pc)
    return misses


def probe(sim):
    """Layer generation IDs, timing and a retention diagnostic over the sequence observer."""
    finish = observe(sim, 0)
    fe = sim.frontend
    t = fe.predictors.tage
    assert t.slot_proposals and t.positive["base"] and t.records == 1
    read, lookup = t.read_rows, fe.direction_lookup
    write, train = t._tagged_write, t._train_policy
    requests, cells, deleted, lives, updates = {}, {}, {}, {}, {}
    lookups = 0
    last = None

    def read_rows(pc, history, cycle):
        nonlocal last
        rows = read(pc, history, cycle)
        ids = {i: cells[i, row] for i, (row, tag, e) in enumerate(rows) if e and e.tag.tag == tag}
        base = rows[0][2]
        status = ("empty" if base is None else "hit" if 0 in ids else
                  "protected" if base.useful else "conflict")
        last = rows.conflicts, ids, status, deleted.get(rows[0][0])
        return rows

    def direction(bundle, history):
        nonlocal lookups
        result = lookup(bundle, history)
        lookups += 1
        requests[bundle.seq] = last
        return result

    def tagged_write(w, stats, *, physical=True, install=False):
        write(w, stats, physical=physical, install=install)
        if w.tag is None:
            return
        i, row, way = w.location
        assert way == 0
        loc = i, row
        if install or w.invalidates_exit:
            old = cells.pop(loc, None)
            if old is not None:
                lives[old].update(end=sim.cycle, reason="evicted" if install else "invalidated")
            if install:
                entry = fe.btq.servicing
                assert entry.safe and entry.index not in lives
                cells[loc] = entry.index
                lives[entry.index] = dict(bank=i, born=sim.cycle, start=entry.fetched.source.pc,
                                          slot=w.tag.slot, reads=0)
                if i == 0:
                    deleted.pop(row, None)
            elif i == 0:
                deleted[row] = old

    def training(meta, state, taken, stats):
        entry = fe.btq.servicing
        assert entry.safe and entry.index not in updates
        updates[entry.index] = (lookups, sim.cycle - entry.fetched.predicted)
        train(meta, state, taken, stats)

    t.read_rows, fe.direction_lookup = read_rows, direction
    t._tagged_write, t._train_policy = tagged_write, training

    def result():
        data = finish()
        rows = data.pop("observations")
        totals, delays = Counter(), Counter()
        previous, tested = {}, set()
        for r in rows:
            idx = r["index"]
            if not r["deciding"]:
                continue
            key = r["start"], r["pc"]
            conflicts, ids, base, ghost = requests[r["request"]]
            if r["snapshot"]:
                totals["conflicts"] += conflicts
                if idx in updates:
                    delays[updates[idx][1]] += 1
                for i, slot, c, u, alias in r["hits"]:
                    lives[ids[i]]["reads"] += 1
                    if alias and i == r["provider"]:
                        totals["provider_alias"] += 1
                        totals["alias_error"] += r["miss"]
                if r["miss"] and r["actual"]:
                    totals["miss_base:" + base] += 1
                    totals["miss_service:" + r["training"]] += 1
                    if key in previous:
                        old = previous[key]
                        if not old["snapshot"]:
                            cause = "scrub"
                        elif old["index"] in updates and updates[old["index"]][0] >= r["ordinal"]:
                            cause = "pending"
                        else:
                            cause = old["training"]
                        totals["prior_service:" + cause] += 1
                        totals["prior_loss:" + (r["prior_loss"] or "none")] += 1
                # Offline, one opportunity per erased base entry. Only score
                # originally sequential requests where every needed label is known.
                if ghost is not None and ghost not in tested and r["provider"] is None:
                    g = lives[ghost]
                    if g["start"] == r["start"] and g["slot"] in r["eligible"]:
                        tested.add(ghost)
                        change = ("lost" if not r["actual"] else "fixed" if g["slot"] == r["slot"]
                                  else "still_wrong")
                        totals["retain:" + change] += 1
            if r["actual"]:
                previous[key] = r
        for g in lives.values():
            if "end" in g:
                totals[g["reason"] + "_unused"] += not g["reads"]
        assert len(lives) == sum(b["allocations"] for b in data["banks"])
        assert sum(g["reads"] > 0 for g in lives.values()) == sum(b["reused"] for b in data["banks"])
        return rows, dict(**data, totals=totals, delays=delays, lifetimes=lives)

    return result


def main():
    arch, cfg, _ = resolve(plan(), "refine")
    output = {}
    refs = {r["name"]: r for r in map(json.loads, (ARCHIVE / "rows.jsonl").read_text().splitlines())
            if r["profile"] == "refine"}
    for name in SCREEN + HOLDOUT:
        ref = refs[name]
        archive = json.loads((ARCHIVE / f"{name}.refine.branches.json").read_text())
        n = SHORT.get(name, 3000)
        program, times, elf, signature = cached(name, cfg, ref["signature"]["offset"], n)
        sim = StudyBlocks(arch, cfg, program, times, seed=SEED, elf=elf)
        finish = probe(sim)
        run = sim.run()
        rows, audit = finish()
        counts = sim.stats.counts
        assert run["committed"] == sim.cursor == n
        assert counts["bp_cond_instructions"] == len(rows)
        assert counts["bp_cond_misses_taken"] == sum(exposure(rows).values())
        assert sum(audit["delays"].values()) == counts["tage_training_operations"]
        if n == ref["n"]:
            assert run["cycles"] == ref["cycles"]
            assert counts["tage_training_allocations"] == ref["counts"]["tage_training_allocations"]
        keys = ("index", "pc", "actual", "miss", "start", "history", "winner", "provider", "snapshot")
        for a, b in zip(rows, (r for r in archive if r["index"] < n), strict=True):
            assert all(a[k] == b[k] for k in keys), (name, a["index"])
        output[name] = dict(archived=exposure(archive), fresh=exposure(rows), signature=signature,
                            n=n, cycles=run["cycles"], counts=dict(counts), **audit)
        print(name, n, len(rows), dict(audit["totals"]), flush=True)
    assert sum(sum(r["archived"].values()) for r in output.values()) == 428
    dest = BUILD / "training-coverage.json"
    dest.write_text(json.dumps(output, indent=2) + "\n")
    print(dest)


if __name__ == "__main__":
    main()
