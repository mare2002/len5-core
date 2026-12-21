"""Bounded training study. Replay calls the production direction and BTQ training clients."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from random import Random

import yaml

from .config import UniqueLoader, configure, variant_config
from .exit_sequence_study import BUILD, SEED, SPEC, WINDOWS, cached, sample
from .frontend import Bundle, Fetched, Frontend, Shared, actual_direction
from .history import append
from .image import Image, static
from .instruction import Instruction
from .metrics import Metrics
from .predictor_hardware import hardware_estimate
from .profiles import merge

OUT = Path(os.environ.get("LEN5_TRAINING_OUT", BUILD / "training"))
# Separate timed regions, plus three small calls. Never simulate a whole call.
VALIDATE = {**WINDOWS["validate"], "edn": (8000, 3000),
            "sglib-combined": (48000, 3000), "slre": (8192, 3000), "cubic": (101000, 3000)}
FINALISTS = ["full", "vb", "prefix", "edge_tier", "adapt_short", "short_guard", "tree",
             "fast0", "fast1", "both", "asym", "erase"]


def profiles():
    raw = yaml.load(SPEC.read_text(), Loader=UniqueLoader)
    options = {p["name"]: p for p in raw["branch_prediction"]["profiles"]}
    options["pure"] = dict(name="pure", predictor=dict(type="tage_exit", positive=dict(selection="longest")))

    def add(name, base="edge_tier", l0=None, l1=None, **predictor):
        change = dict(name=name, predictor=predictor)
        for key, policy in (("l0", l0), ("l1", l1)):
            if policy:
                change[key] = policy
        options[name] = merge(options[base], change)

    add("stay", sequence=dict(deepen=False))
    add("no_credit", sequence=dict(credit=False))
    add("no_merge", merge=False)
    add("no_edge", sequence=dict(transition=False))
    add("no_agree", sequence=dict(agree=False))
    add("alternate", train_alternate=True)
    add("chooser", chooser=True)
    for mode in ("balanced", "aggressive"):
        add(mode, retarget_policy=mode)
    for key, modes in (("expand", "nt taken both carry fresh guarded"),
                       ("utility", "decay reset whole retain"),
                       ("penalty", "early late reserve"),
                       ("allocate", "short hard weak unique taken")):
        for mode in modes.split():
            add(key + "_" + mode, "stay" if key == "expand" else "edge_tier", training={key: mode})
    add("silent", training=dict(silent=True))
    add("two_way", ways=2)
    options["two_way"]["sets"] = [16, 16, 32, 32, 16, 16]
    add("incremental", training=dict(incremental=True))
    add("adapt", "balanced", training=dict(silent=True))
    add("adapt2", "two_way", retarget_policy="balanced", training=dict(silent=True))
    add("adapt_simple", "adapt", merge=False)
    add("adapt_reset", "adapt", training=dict(utility="reset"))
    add("adapt_short", "adapt", training=dict(allocate="short"))
    add("adapt_retain", "adapt", training=dict(utility="retain"))
    add("short_quiet", "allocate_short", training=dict(silent=True))
    add("short_plain", "adapt_short", sequence=dict(transition=False))
    add("short_flat", "adapt_short", policy="longest")
    add("short_nomix", "adapt_short", merge=False)
    add("short_guard", "adapt_short", sequence=dict(deepen=False), training=dict(expand="guarded"))
    add("short_retain", "adapt_short", training=dict(utility="retain"))
    for level in ("l0", "l1"):
        for rule in ("taken", "invalidate", "xs", "useful_weak", "guard", "fast_nt", "plru"):
            target = dict(replacement="plru") if rule == "plru" else dict(training=rule)
            add(level+"_"+rule, "adapt_short", **{level: target})
    fast = dict(training="fast_nt")
    tree = dict(replacement="plru")
    add("tree", "short_guard", l0=tree)
    add("fast0", "short_guard", l0=fast)
    add("fast1", "short_guard", l1=fast)
    add("both", "short_guard", l0=fast, l1=fast)
    add("mixed", "short_guard", l0=tree, l1=fast)
    add("asym", "short_guard", l0=fast, l1=dict(training="guard"))
    add("erase", "short_guard", l1=dict(training="invalidate"))
    add("uncapped", "short_guard", training=dict(silent=False))
    return raw, options


def designs(names, warm=0):
    raw, options = profiles()
    raw["branch_prediction"]["profiles"] = [options[n] for n in names]
    raw["simulation"]["warmup_instructions"] = warm
    cfg = configure(raw)
    result = {}
    for name, arch in zip(names, cfg["architectures"]["enabled"], strict=True):
        resolved = variant_config(cfg, arch)
        f = resolved["frontend"]
        f.pop("variants")
        hw = hardware_estimate(resolved)
        layout = hw["layouts"]["selected"]
        assert (f["fetch_width"], f["tage"]["latency"], f["tage_pc_mode"]) == (8, 1, "fetch_start")
        assert all(f[k + "_btb"]["layout"] == "single" for k in ("l0", "l1"))
        bits = layout["groups"]["direction"]["sram_bits"]
        assert bits <= 4992 or name == "full"
        result[name] = dict(config=resolved, arch=arch, bits=bits, total=layout["total_bits"],
                            btq=hw["btq"], ledger=layout["memories"])
    return cfg, result


def frontend(cfg):
    stats = Metrics(False)
    return Frontend(cfg, [Instruction("alu")], 0, stats, Shared(cfg, SEED, stats), SEED)


def trace_requests(fe, data):
    """Advance the architectural trace only through the first redirect or mandatory boundary."""
    program, _, elf, _ = data
    fe.image = Image(program, elf, require_control_encoding=True)
    i = history = 0
    while i < len(program):
        pc = program[i].pc
        slots = fe.slots(pc)
        observed = yield pc, slots, history
        for s in slots:
            if i >= len(program):
                break
            ins = program[i]
            assert ins.pc == s.pc
            i += 1
            if s.cfi == "branch":
                taken = actual_direction(s, ins)
                history = append(history, (1, int(taken)), 64)
                if observed(s, taken):
                    break
            elif s.cfi or ins.fetch_fault:
                break


def synthetic(case):
    """Controlled incoming contexts. A truncated suffix is never revealed to this request."""
    rng = Random(SEED)
    many = (1, 3, 5, 6)
    patterns = dict(A=[1], B=[None], C=[1]*9+[None], D=[1, None], E=[1]*12+[None]*12,
                    F=[5], G=[5, 5, 1, 5], H=[3, 3, 5, 3], I=[1, 5], J=[5, 6, None, 5],
                    K=[3]*9+[7], L=[1, 3, 5, 6], N=[1, 5], O=[1]*5+[None, 5, 5],
                    P=[1, None], Q=[1, None], R=[1]*15+[5], S=[1, 5], T=[5]*16+[None]*48,
                    U=[None]*15+[1], V=[1]*15+[None], W=[None, 3, None, 1], X=[1], Y=[1, 1, None],
                    AA=[5]*10+[1]*10, AB=[3, None, 3, 5, None, 6])
    loop_history = 0
    for i in range(64):
        pc = 0x1000
        history = 0
        slots = (1,) if case in ("A", "B", "C", "D", "E", "P", "Q", "U", "V", "X", "Y") else many
        if case in ("K", "AD"):
            slots = (3, 7)
        if case == "AC":
            pc += 4 * (33 if i % 2 else 0)
        if case in ("P", "Q"):
            # Equal XOR row, distinct tag in H2. Q repeats every row and tag.
            pc += (4*33 if case == "P" else 1 << 18) * (i % 2)
        if case == "X":
            pc += i * 32
        if case == "S":
            pc += 8 * (i % 2)
        if case == "L":
            history = i % 4
        if case == "N":
            history = (i % 2) * 3
        if case == "R":
            history = (1 << 11) if i % 16 == 15 else 0
        if case == "Z":
            pc += 32 * (i % 9)
            slots = many[:1 + i % 3]
        if case == "AE":
            # Conditional density and taken fraction measured on native dev controls.
            pc += 32 * rng.randrange(16)
            count = rng.choices(range(1, 6), weights=(1635, 773, 209, 50, 2))[0]
            slots = tuple(range(1, count + 1))
            actual = next((s for s in slots if rng.random() < 1897 / 3148), None)
            history = loop_history
            loop_history = append(history, (actual or count, int(actual is not None)), 64)
        elif case == "AF":
            pc = 0x107e0
            slots = (2,)
            history, actual = (0x55, 2) if i % 2 else (0x5d, None)
        elif case in ("AG","AH"):
            # Share H2 row, different tag, or alias both index and tag in every bank.
            pc += (512 if case == "AG" else 1 << 18) * (i % 2)
            slots = (1, 6)
            actual = 1 if i % 2 else 6
        elif case == "AC":
            actual = 3 if i % 2 else 1
        elif case == "AD":
            history = loop_history
            actual = 7 if i % 10 == 9 else 3
            loop_history = append(history, (2 if actual == 7 else 1, 1), 64)
        elif case in ("M", "Z"):
            actual = next((s for s in slots if rng.random() < (0.4 if case == "M" else (i % 9+1)/10)), None)
        else:
            pattern = patterns[case]
            actual = pattern[i % len(pattern)]
        items = []
        for s in range(pc >> 2 & 7, 8):
            kind = "jump" if case == "W" and s == 5 else "branch" if s in slots else "alu"
            items.append(static(Instruction(kind, pc=(pc & ~31)+4*s, static_target=pc-64 if case == "AD" else pc+64)))
        observed = yield pc, items, history
        for item in items:
            if item.cfi == "jal":
                break
            if item.cfi == "branch" and observed(item, (item.pc >> 2 & 7) == actual):
                break


def replay(cfg, data, delay=0, log=None, *, audit=None):
    fe = frontend(cfg)
    t, q, counts = fe.predictors.tage, fe.btq, fe.stats.counts
    assert fe.f["history"]["update"] == "per_branch" and not t.fresh
    if t.phase_mask:
        raise ValueError("allocation phase requires the cycle simulator's speculative ring")
    stream = synthetic(data) if isinstance(data, str) else trace_requests(fe, data)
    uid = seq = 0

    def payload(location):
        e = t._resident(location)
        return [e.tag.slot if t.exit else location[2], e.counter, e.useful] if e else None

    if log is not None:
        original = t._train_policy

        def record(meta, state, taken, stats):
            row = log[active - 1]
            row.update(location=state.provider, before=payload(state.provider),
                       candidate=state.candidate, victim=payload(state.candidate))
            original(meta, state, taken, stats)
            row["after"] = payload(state.provider)
            if stats["tage_allocations"] > before["tage_allocations"]:
                row["allocation"] = (state.candidate[0], payload(state.candidate))

        t._train_policy = record
        active, before = None, None

    def drain(limit):
        nonlocal active, before
        while q.entries and q.entries[0].fetched.bundle <= limit:
            entry = q.pop()
            f = entry.fetched
            if log is not None:
                active = f.bundle
                row = log[active - 1]
                before = counts.copy()
            if audit is not None:
                actions = ("tage_training_provider_updates","tage_training_allocations","sc_updates")
                old = [counts[k] for k in actions]
            fe.train_client(entry, entry.uid + 300, "tage")
            if audit is not None:
                audit[entry.uid-1]["service"] = [counts[k]>v for k,v in zip(actions,old)]
            t.age(entry.uid + 300, counts)
            if log is not None:
                row["replaced"] = counts["tage_replacements"] > before["tage_replacements"]
                row["stale"] = counts["tage_training_suppressed_provider_updates"] > before["tage_training_suppressed_provider_updates"]

    def observe(s, taken):
        nonlocal uid
        uid += 1
        pred, info = lookup[s.pc]
        miss = pred != taken
        counts["miss"] += miss
        counts["miss_t"] += taken and miss
        counts["seen"] += 1
        m = info["tage"]
        slot=s.pc>>2 & 7
        last=m["last_slot"] if t.exit else list(lookup)[-1]>>2 & 7
        counts["deciders"] += taken or pred or slot==last
        counts["truncated"] += pred and not taken and slot!=last
        if "sc_vote" in m:
            t.sc.record(m,slot,taken,counts)
        if audit is not None:
            audit.append(dict(pc=s.pc,actual=taken,start=pc,history=history,provider=m["provider"],
                              raw=m["prediction"],miss=miss,allocation=m["allocation"],request=seq))
        if log is not None:
            row = log[-1]
            row["observed"].append((slot, taken))
            if "sc_vote" in m:
                vote=m["sc_vote"]
                row.setdefault("corrections",[]).append((slot,vote.raw,vote.score,vote.accepted,pred))
            row.update(miss=miss, winner=m.get("sc_exit",m.get("winner")), alt=m.get("alternate_exit",m.get("alt_taken")),
                       provider=m["provider"])
        f = Fetched(s, uid, miss, seq, pred, s.target, history, None, s.action, info, seq, source=b)
        if q.allocate(uid, 0, uid, f, seq):
            q.resolve(uid, seq, taken, s.target, False)
            q.commit(uid, seq)
        return taken or pred

    request = next(stream)
    while request:
        pc, slots, history = request
        seq += 1
        b = Bundle(seq, pc, seq, slots, None, entered=seq+300, lookup_history=history)
        if t.sc and t.sc.local:
            b.sc_local = t.sc.local_read(pc)
        lookup = fe.direction_lookup(b, history)
        if log is not None:
            log.append(dict(i=seq, pc=hex(pc), h=hex(history), observed=[], before=None, after=None,
                            addresses=[t.location(k, pc, history) for k in range(len(t.tables))]))
        try:
            request = stream.send(observe)
        except StopIteration:
            request = None
        drain(seq - delay)
    drain(seq)
    if t.exit:
        assert counts["tage_training_operations"] - counts["exit_partial_updates"] <= counts["deciders"]
    else:
        assert counts["tage_training_operations"] <= counts["seen"]
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("synthetic", "replay", "pressure", "dev", "held", "tiny"))
    parser.add_argument("label")
    parser.add_argument("names", nargs="+")
    args = parser.parse_args()
    names = args.names
    if names == ["finalists"]:
        names = FINALISTS
    if names == ["screen"]:
        names = list(profiles()[1])
        names = names[:names.index("incremental")]
        names = ["prefix", "agree", "edge", *names[names.index("edge_tier"):]]
        names = [n for n in names if not n.endswith("_native")]
    cycle_run = args.stage in ("dev", "held", "tiny")
    if len(set(names)) != len(names) or len(names) > (14 if cycle_run else 40):
        parser.error("expected a bounded list of distinct profiles")
    cfg, specs = designs(names, {"held": 1024, "tiny": 256}.get(args.stage, 0))
    if not cycle_run and any(d["config"]["frontend"]["tage"]["record_mode"] != "exit_packed"
                             for d in specs.values()):
        parser.error("predictor replay requires packed exits")
    out = OUT / args.label
    out.mkdir(parents=True, exist_ok=False)
    (out/"designs.json").write_text(json.dumps(specs, indent=2))
    windows = VALIDATE if args.stage == "held" else WINDOWS["screen"]
    if args.stage == "tiny":
        windows = {"statemate": (0, 360)}
    if args.stage == "pressure":
        windows = {"cubic": (55000, 3000), "sglib-combined": (16000, 3000), "crc32": (2048, 3000)}
    if args.stage == "synthetic":
        windows = dict.fromkeys([chr(x) for x in range(65, 91)] + ["AA", "AB", "AC", "AD"])
    with (out/"rows.jsonl").open("x") as stream:
        for name, window in windows.items():
            data = cached(name, next(iter(specs.values()))["config"], *window) if window else name
            work = None
            for profile, d in specs.items():
                if cycle_run:
                    row, obs = sample(name, profile, d["arch"], cfg, data)
                    trace = [(r["index"], r["pc"], r["actual"]) for r in obs]
                    assert work is None or work == trace
                    work = trace
                    row["digest"] = sha256(repr(trace).encode()).hexdigest()
                    print(name, profile, row["cycles"], row["misses"], flush=True)
                else:
                    row = dict(name=name, profile=profile)
                    if window:
                        for delay in (0, 4):
                            row[str(delay)] = replay(d["config"], data, delay)
                    else:
                        log = []
                        row["counts"] = replay(d["config"], data, 4 if name == "Y" else 0, log)
                        row["steps"] = log
                stream.write(json.dumps(row) + "\n")
                stream.flush()


if __name__ == "__main__":
    main()
