"""Isolate single-exit target training on confirmed fetch prefixes without a cycle model."""

from collections import Counter
from csv import DictWriter
import sys

from .config import EXIT_BTB_SCORES, configure, variant_config
from .exit_sequence_study import SPEC, WINDOWS, cached
from .frontend import PredictorSet, actual_direction, training_target
from .image import static
from .predictor_hardware import hardware_estimate
import yaml


def windows(program):
    """Architectural requests. No speculative splits, no suffix after the observed exit."""
    events = []
    for i, insn in enumerate(program):
        if not i or ended:
            start = insn.pc
        item = static(insn)
        taken = actual_direction(item, insn)
        if item.cfi:
            kind = {"push": "call", "pop": "ret", "pop_push": "coroutine"}.get(item.action, item.cfi)
            events.append((item.pc, kind, taken, training_target(item, insn), item.cfi))
        ended = taken or item.fallthrough % 32 == 0
        if ended:
            yield start, tuple(events)
            events.clear()


def synthetic():
    for name, pattern in {
        "loop": [1] * 9 + [None], "alternate": [1, None],
        "rare_early": [6, 6, 1, 6], "rare_late": [1, 1, 6, 1],
        "phase": [1] * 16 + [None] * 16, "nested": [1] * 9 + [6],
        "jump": [1, 1, 1, 6], "conflict": [1] * 12,
    }.items():
        requests = []
        for i, exit_slot in enumerate(pattern * 8):
            start = 0x1000 + ((i % 12) << 12 if name == "conflict" else 0)
            slots = (1, 6) if exit_slot == 6 else (1,)
            events = []
            for slot in slots:
                kind = "jal" if name == "jump" and slot == 6 else "branch"
                events.append((start + slot * 4, kind, slot == exit_slot, start, kind))
            requests.append((start, events))
        yield name, requests


def replay(btb, requests):
    stats = Counter()
    score = dict(n=0, correct=0, miss_t=0, false_t=0, wrong_exit=0)
    cycle = 0
    for start, events in requests:
        pcs = range(start, (start | 31) + 1, 4)
        hits, _ = btb.predict_bundle(pcs, stats, cycle, fetch_pc=start)
        predicted = next(((pc, hit.target, hit.cfi) for pc, hit in zip(pcs, hits) if hit and hit.taken), None)
        actual = None
        for pc, kind, taken, target, cfi in events:
            if taken:
                actual = pc, target, cfi
            if target is not None:
                btb.train(pc, kind, taken, target, stats, "btb", cycle, cfi=cfi, fetch_pc=start)
                cycle += 1
        cycle += 1
        score["n"] += 1
        if actual == predicted:
            score["correct"] += 1
        elif actual is None:
            score["false_t"] += 1
        elif predicted is None:
            score["miss_t"] += 1
        else:
            score["wrong_exit"] += 1
    names = ("payload_writes", "invalidations", "allocations", "exit_replacements", "replacements", "retained")
    return dict(score, **{key: stats["btb_" + key] for key in names}, ebtb_writes=stats["ebtb_writes"])


def design(level, training, replacement):
    raw = yaml.safe_load(SPEC.read_text())
    bp = raw["branch_prediction"]
    bp["profiles"] = [next(p for p in bp["profiles"] if p["name"] == "prefix")]
    bp["defaults"][level].update(training=training, replacement=replacement)
    cfg = configure(raw)
    arch, = cfg["architectures"]["enabled"]
    return variant_config(cfg, arch)


def main():
    cfg = design("l0", "counter", "fifo")
    cases = dict(synthetic())
    for name, (offset, n) in WINDOWS["screen"].items():
        program = cached(name, cfg, offset, n)[0]
        cases[name] = tuple(windows(program))
    writer = None
    policies = [(policy, "fifo") for policy in ("counter", *EXIT_BTB_SCORES)]
    policies += [(p, r) for p in ("counter", "useful", "invalidate", "useful_weak", "xs") for r in ("plru", "hash")]
    for level in ("l0", "l1"):
        for training, replacement in policies:
            cfg = design(level, training, replacement)
            bits = hardware_estimate(cfg)["layouts"]["selected"]["total_bits"]
            for name, requests in cases.items():
                table = getattr(PredictorSet(cfg["frontend"], 42, "btb"), level)
                row = dict(level=level, training=training, replacement=replacement, bits=bits, case=name,
                           **replay(table, requests))
                if writer is None:
                    writer = DictWriter(sys.stdout, fieldnames=row)
                    writer.writeheader()
                writer.writerow(row)


if __name__ == "__main__":
    main()
