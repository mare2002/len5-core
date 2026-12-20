"""Read-only probes for bounded, single-thread sequence comparisons.

Keep primitive facts from the original lookup and write events. In particular, storing
a reference to an Exit row or metadata would prolong its guard across later writes.
"""
from collections import Counter

from .frontend import actual_direction


def observe(sim, warmup):
    """Return a finalizer. Its outputs never enter the simulator's decision path."""
    fe = sim.frontend
    if getattr(fe, "live_learner", None):
        from .sc_live import observe as observe_live
        observe_live(fe)
    t = fe.predictors.tage
    assert not t.two and not t.slot_tagged and all(n == 1 for n in t.groups)
    banks = [Counter(bank=i, history=b["history_length"], capacity=b["entries"] * t.bank_records[i])
             for i, b in enumerate(t.tables)]
    detail = Counter()
    requests, retired, feedback = {}, {}, {}
    # For each physical record, follow its allocation until replacement or invalidation.
    resident, lost = {}, {}
    generations = []
    tick = 0
    read, lookup = t.read_rows, fe.direction_lookup
    write, train = t._tagged_write, fe.train_client
    record, drop = fe.record_prediction, fe.btq.drop
    check = fe.ring_check
    packed_hits = []
    promoted = set()
    update = t._update_exit

    def update_exit(meta, state, taken, correction, stats):
        loc = state.provider
        correct, _ = t._exit_feedback(meta, state, taken)
        if loc in promoted and correct is not None:
            promoted.remove(loc)
            stats["promotion_graded"] += 1
            stats["promotion_wrong"] += not correct
        before = stats["compatible_promotion"]
        changed = update(meta, state, taken, correction, stats)
        if stats["compatible_promotion"] > before:
            promoted.add(loc)
        return changed

    def context(i, pc, history):
        word = pc >> (2 if t.pc_mode == "fetch_start" else 5)
        return i, word, history & ((1 << banks[i]["history"]) - 1)

    def ring_check(event, pointer, expected):
        key = "bp_ring_mismatch:" + event
        before = sim.stats.counts[key]
        check(event, pointer, expected)
        if sim.stats.counts[key] > before and (not warmup or sim.warm):
            detail["ring:" + ("pending:" if fe.recovery is not None else "other:") + event] += 1

    def tagged_write(w, stats, *, physical=True, install=False):
        write(w, stats, physical=physical, install=install)
        if w.tag is None:
            return
        if install or (t.exit and w.invalidates_exit):
            promoted.discard(w.location)
        i, row, way = w.location
        cell = resident.get(w.location)
        loc = None if t.exit and w.invalidates_exit else w.location
        if not warmup or sim.warm:
            bank = banks[i]
            bank["writes"] += 1
            bank["peak"] = max(bank["peak"], t.valid[i])
            if install:
                bank["allocations"] += 1
            if cell and (install or not loc):
                bank["evictions" if install else "invalidations"] += 1
                bank["lifetime_sum"] += sim.cycle - cell["born"]
                bank["lifetimes"] += 1
        slot = w.tag.slot if t.single else way
        positive = loc and (w.counter >= 0 if t.exit else t.taken(w.counter, i))
        if cell and cell["positive"] and (install or not positive or slot != cell["slot"]):
            reason = ("evicted" if install else "invalidated" if not loc else
                      "retargeted" if slot != cell["slot"] else "changed_sign")
            lost[cell["origin"], cell["slot"]] = (sim.cycle, reason)
        if not loc:
            resident.pop(w.location, None)
            return
        if install or cell is None:
            f = fe.btq.servicing.fetched
            origin = context(i, f.source.pc, f.source.lookup_history)
            cell = dict(origin=origin, born=sim.cycle, used=False, bank=i)
            generations.append(cell)
            resident[loc] = cell
        cell.update(positive=bool(positive), slot=slot)
        if positive:
            lost.pop((cell["origin"], slot), None)

    def read_rows(*args, **kwargs):
        rows = read(*args, **kwargs)
        if t.exit:
            packed_hits.clear()
            for i, (row, tag, entry) in enumerate(rows):
                if entry and entry.tag.tag == tag:
                    packed_hits.append((i, row, rows.ways[i], entry.tag.slot, entry.counter, entry.useful))
        return rows

    def direction(bundle, history):
        nonlocal tick
        result = lookup(bundle, history)
        if not warmup or sim.warm:
            detail["tag_reads"] += sum(bundle.entered > b["entries"] for b in t.tables)
            detail["bim_reads"] += int(bool(fe.predictors.tage_base) and bundle.entered > fe.predictors.scrub_rows)
        tick += 1
        slots = [s.pc >> 2 & 7 for s in fe.conditional_slots(bundle)]
        if not slots:
            return result
        contexts = [context(i, bundle.pc, history) for i in range(len(banks))]
        if t.exit:
            hits = [h for h in packed_hits if h[3] in slots or
                    (h[4] < 0 and h[3] == 7 and getattr(t, "sequence", None))]
        else:
            hits = []
            for pc, (_, info) in result.items():
                slot = pc >> 2 & 7
                if slot in slots:
                    m = info["tage"]
                    for i, ((where, tag), saved) in enumerate(zip(m["locations"], m["saved"])):
                        if saved and saved[0] == tag:
                            hits.append((i, *where, slot, saved[1], saved[2]))
        matched = []
        for i, row, col, slot, counter, u in hits:
            cell = resident[i, row, col]
            matched.append((i, slot, counter, u, cell, contexts[i] != cell["origin"]))
        losses = {s: max((lost.get((ctx, s), (-1, "")) for ctx in contexts))[1] for s in slots}
        requests[bundle.seq] = slots, matched, losses, tick, sim.cycle
        return result

    def dropped(index):
        drop(index)
        if index is not None:
            feedback[index] = tick, "drop"

    def train_client(entry, cycle, client):
        if client != "tage":
            return train(entry, cycle, client)
        c = sim.stats.counts
        if not warmup or sim.warm:
            detail["bim_writes"] += int("bim" in entry.fetched.meta.get("tage", {}))
        keys = ("suppressed_allocations", "allocations", "suppressed_provider_updates", "provider_updates")
        before = [c["tage_training_" + k] for k in keys]
        train(entry, cycle, client)
        event = next((k for k, n in zip(keys, before) if c["tage_training_" + k] > n), "no_write")
        feedback[entry.index] = tick, event

    def score(f):
        record(f)
        if f is None or f.index is None or f.static.cfi != "branch":
            return
        ins = sim.program[f.index]
        if ins.next_pc is None or (ins.taken is None and f.static.target == f.static.fallthrough):
            return
        b = f.source
        slots, matched, losses, ordinal, cycle = requests[b.seq]
        slot, actual = ins.pc >> 2 & 7, actual_direction(f.static, ins)
        assert slot in slots and f.index not in retired
        selected = b.slots[b.exit] if b.exit is not None else None
        winner = selected.pc >> 2 & 7 if selected and selected.cfi == "branch" else None
        m = f.meta.get("tage", {})
        provider = m.get("provider")
        positive = any(s == slot and (c >= 0 if t.exit else t.taken(c, i)) for i, s, c, *_ in matched)
        deciding = actual or winner == slot or slot == slots[-1]
        retired[f.index] = dict(index=f.index, pc=ins.pc, slot=slot, actual=actual, miss=f.mispredict,
            request=b.seq, start=b.pc, history=b.lookup_history, lookup=cycle, eligible=slots,
            snapshot=bool(m), winner=winner, provider=provider, positive=positive, deciding=deciding,
            alt=m.get("alternate_exit" if t.exit else "alt_taken"),
            hits=[(i, s, c, u, alias) for i, s, c, u, _, alias in matched],
            prior_loss=losses[slot], ordinal=ordinal)
        if "sc_vote" in m:
            v=m["sc_vote"]
            retired[f.index].update(sc_score=v.score,sc_gate=v.gate,sc_c=v.confidence,sc_raw=v.raw,
                                    sc_raw_exit=m["sc_raw_exit"],sc_proposed=v.proposed,sc_accept=v.accepted)
        if f.index < warmup or not m or t.exit and not deciding:
            return
        for bank in banks:
            bank["probes"] += 1
        for i, s, _, _, cell, alias in matched:
            if t.exit or s == slot:
                banks[i]["hits"] += 1
                banks[i]["aliases"] += int(alias)
                cell["used"] = True
        if provider is None:
            return
        bank = banks[provider]
        bank["providers"] += 1
        if t.exit:
            correct, delta = t._exit_feedback(m, t._snapshot(m), actual)
        else:
            correct = t.taken(m["saved"][provider][1], provider) == actual
            delta = int(correct) - int(m["alt_taken"] == actual)
        if correct is not None:
            bank["graded"] += 1
            bank["correct"] += int(correct)
            bank["helpful"] += int(delta > 0)
            bank["harmful"] += int(delta < 0)

    def finish():
        # Reconstruct order after retirement. Never count a redirected suffix
        # as evidence for a different request. Include warm-up in prior exposure.
        result = []
        seen, starts, previous = set(), set(), {}
        for idx, r in sorted(retired.items()):
            pc = r["pc"]
            key = r["start"], pc
            old = previous.get(key)
            when, event = feedback.get(old, (None, ""))
            prior = event if when is not None and when < r["ordinal"] else "pending"
            if idx >= warmup:
                result.append(r)
                detail["first_pc"] += pc not in seen
                detail["no_snapshot"] += not r["snapshot"]
                detail["no_snapshot_miss"] += not r["snapshot"] and r["miss"]
                if r["snapshot"]:
                    detail["first_usable_cycle"] = min(r["lookup"], detail.get("first_usable_cycle", r["lookup"]))
                if r["deciding"]:
                    detail["requests"] += 1
                    detail["eligible:" + str(len(r["eligible"]))] += 1
                    detail["correct_exit"] += int(r["winner"] == (r["slot"] if r["actual"] else None))
                    detail["taken" if r["actual"] else "all_nt" if r["slot"] == r["eligible"][-1]
                           else "truncated"] += 1
                if r["miss"] and r["actual"]:
                    cause = ("no_snapshot" if not r["snapshot"] else "available" if r["positive"]
                             else "first_pc" if pc not in seen else "new_start" if key not in starts
                             else r["prior_loss"] or ("first_taken" if old is None else "after_" + prior))
                    detail["miss_t:" + cause] += 1
                    r["miss_class"] = cause
                r["training"] = feedback.get(idx, (0, "unobserved"))[1]
            seen.add(pc)
            starts.add(key)
            if r["actual"]:
                previous[key] = idx

        boundary = sim.warm[0] if sim.warm else 0
        for g in generations:
            if g["born"] >= boundary:
                bank = banks[g["bank"]]
                bank["installs_observed"] += 1
                bank["reused"] += int(g["used"])
        for i, bank in enumerate(banks):
            for _, e in t.entries(i):
                detail[f"C{e.counter}"] += 1
                detail[f"U{e.useful}"] += 1
            bank["occupied"] = t.valid[i]
            bank["peak"] = max(bank["peak"], t.valid[i])
            assert bank["hits"] <= bank["probes"]
        return dict(observations=result, banks=banks, detail=detail)

    t._update_exit = update_exit
    t.read_rows, t._tagged_write = read_rows, tagged_write
    fe.direction_lookup, fe.train_client, fe.record_prediction = direction, train_client, score
    fe.btq.drop, fe.ring_check = dropped, ring_check
    return finish
