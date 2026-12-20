"""Read-only, paired branch diagnosis for the statistical correction study.

Keep primitives only. Holding simulator metadata beyond its lifetime can extend
a stale guard and thereby alter the experiment this is intended to examine.
"""
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path


def save(obs, trace_path, **extra):
    """Atomically store a targeted diagnostic with the corresponding job."""
    path = Path(trace_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    with gzip.open(tmp, "wt", compresslevel=2) as fp:
        json.dump(dict(observations=obs, **extra), fp, separators=(",", ":"))
    tmp.replace(path)


def watch(sim):
    """Attach after exit_sequence_diagnostics.observe. Serialize measured rows and warm writes."""
    fe = sim.frontend
    t = fe.predictors.tage
    lookup, train, write, redirect = fe.direction_lookup, fe.train_client, t._tagged_write, fe.redirect
    reads, services, redirects = {}, {}, defaultdict(list)
    writes = []
    flags = ("tage_training_provider_updates","tage_training_allocations","sc_updates",
             "tage_training_suppressed_allocations", "tage_training_suppressed_provider_updates",
             "tage_training_resolved_by_buffer", "tage_training_unresolved_hazards",
             "exit_retargets", "exit_skip_failed_clear", "exit_silent", "exit_no_candidate",
             "exit_suppressed:maintenance", "exit_suppressed:bypass", "exit_suppressed:install")

    def cell(loc):
        e = t._resident(loc)
        if e is None:
            return None
        tag, slot = (e.tag.tag, e.tag.slot) if t.single else (e.tag, loc[-1])
        return tag, slot, e.counter, e.useful

    def direction(bundle, history):
        result = lookup(bundle, history)
        for item in fe.conditional_slots(bundle):
            if item.pc not in result:
                continue
            taken, info = result[item.pc]
            m = info.get("tage")
            if not m:
                continue
            key = bundle.seq, item.pc
            # A relookup replaces the previous decision for this request.
            offset = reads[key][-1] + 1 if key in reads else 0
            reads[key] = (len(writes), m.get("allocation"), m.get("bim", (0, None))[1],
                          m.get("used_alt"), [where for where, tag in m["locations"]],
                          m.get("prediction", taken), offset)
        return result

    def tagged_write(w, stats, *, physical=True, install=False):
        before = cell(w.location)
        write(w, stats, physical=physical, install=install)
        after = cell(w.location)
        if w.tag is None and before == after:
            return
        entry = fe.btq.servicing
        b = entry.fetched.source if entry else None
        writes.append((sim.cycle, entry.index if entry else None, w.location, before, after,
                       install, b.pc if b else None, b.lookup_history if b else None))

    def train_client(entry, cycle, client):
        if client != "tage":
            return train(entry, cycle, client)
        counts = sim.stats.counts
        n = len(writes)
        before = [counts.get(k, 0) for k in flags]
        train(entry, cycle, client)
        event = [k for k, v in zip(flags, before) if counts.get(k, 0) > v]
        m = entry.fetched.meta.get("tage") or {}
        guard = m.get("guard")
        killed = getattr(guard, "reasons", {}).get(m.get("provider"))
        services[entry.index] = (entry.confirmed, cycle, n, len(writes), event, killed)

    def reroute(bundle, source, cycle):
        redirects[bundle.seq].append(source)
        redirect(bundle, source, cycle)

    def finish(obs, trace_path):
        result = []
        for old in obs:
            row = dict(old)
            r = reads.get((row["request"], row["pc"]))
            if r is not None:
                (row["write_count"], row["allocation"], row["bim"], row["used_alt"],
                 row["locations"], row["raw"], row["relookups"]) = r
            row["redirects"] = redirects.get(row["request"], [])
            if row["index"] in services:
                (row["confirmed"], row["update"], row["begin"], row["end"],
                 row["events"], row["killed"]) = services[row["index"]]
            result.append(row)
        save(result, trace_path, writes=writes, packed=t.exit, cycles=sim.cycle,
             lengths=[b["history_length"] for b in t.tables], ways=t.bank_records)

    fe.direction_lookup, fe.train_client, t._tagged_write, fe.redirect = direction, train_client, tagged_write, reroute
    return finish
