"""Read-only immutable request probes. Never retain a simulator snapshot or guard."""
from collections import defaultdict
from dataclasses import astuple, replace

from . import sc_diagnosis
from .selection_inputs import features


def watch(sim):
    fe = sim.frontend
    t = fe.predictors.tage
    lookup, predict, service, redirect = fe.direction_lookup, t.predict_exit, fe.train_client, fe.redirect
    results, events, redirects = {}, {}, defaultdict(list)
    claims = ()

    def packed(rows,bim,stats):
        nonlocal claims
        claims = tuple((i,e.tag.slot,e.counter,e.useful) for i,(_,tag,e) in enumerate(rows)
                       if t.eligible_exit(e,tag,bim))
        return predict(rows,bim,stats)

    def direction(bundle,history):
        out = lookup(bundle,history)
        pcs = [i.pc for i in fe.conditional_slots(bundle)]
        if pcs and out and pcs[0] in out:
            m = out[pcs[0]][1]["tage"]
            x = features(pcs,out,t.exit,claims=claims)
            sel = m.get("selection")
            if sel is not None:
                # Retain the parent quartet, but record the actual C/U inputs
                # used for this score when the probe changes provenance.
                x = replace(x,counters=sel.context.counters,useful=sel.context.useful,banks=sel.context.banks)
            decision = None if sel is None else (sel.context.exits,sel.decision.scores,sel.decision.choice,
                                                   sel.decision.gap,sel.decision.tie,sel.keys)
            payload = {pc:(out[pc][1]["tage"]["prediction"],out[pc][1]["tage"].get("allocation")) for pc in pcs}
            results[bundle.seq] = (astuple(x), decision, payload)
        return out

    def route(b,source,cycle):
        redirects[b.seq].append(source)
        redirect(b,source,cycle)

    def train(entry,cycle,client):
        if client!="tage":
            return service(entry,cycle,client)
        names = ("tage_training_provider_updates","tage_training_allocations","sc_updates",
                 "tage_training_suppressed_allocations","tage_training_suppressed_provider_updates",
                 "exit_retargets","exit_skip_failed_clear","exit_no_candidate")
        counts = sim.stats.counts
        before = tuple(counts[k] for k in names)
        service(entry,cycle,client)
        events[entry.index] = cycle, tuple(k for k,v in zip(names,before) if counts[k]>v)

    def finish(obs,path):
        for r in obs:
            if r["request"] in results:
                x,d,lanes = results[r["request"]]
                r["raw"],r["allocation"] = lanes[r["pc"]]
                if r["deciding"]:
                    r["features"],r["selected"] = x,d
                    r["redirects"]=redirects.get(r["request"],[])
            if r["index"] in events:
                r["service"], r["events"]=events[r["index"]]
        sc_diagnosis.save(obs,path)
    t.predict_exit,fe.direction_lookup,fe.train_client,fe.redirect = packed,direction,train,route
    return finish
