"""Offline provider and weight-collision analysis for the gates2 archives.

Each observation is a confirmed conditional from a completed cycle run. The
outcomes used to grade choices are never inputs to the simulated predictor.
"""
from argparse import ArgumentParser
from collections import Counter, defaultdict
import json
from pathlib import Path

from .sc_attribution import lane_paths, load, matched


def pressure(trace, events, counts):
    """Classify the preceding training attempt on each joined coefficient.

    Count even a clipped attempt. A later write to another column of the same
    wide word cannot change this coefficient. Ignore every event outside the
    measured interval, including unobserved warm-up initialization.
    """
    prior = {}
    # A prediction reads old data. Lookup (0) sorts before service (1).
    for _, service, _, r in sorted(events):
        opposite = cross = conflict = 0
        for bank, length in enumerate(trace["lengths"]):
            key = bank, r["locations"][bank][0], r["slot"]
            if service:
                prior[key] = r
                continue
            old = prior.get(key)
            if old is None:
                continue
            other_start = r["start"] != old["start"]
            other_history = (r["history"] ^ old["history"]) & ((1 << length) - 1)
            different = other_start or bool(other_history)
            opposed = old["actual"] != r["actual"]
            cross += other_start
            conflict += different
            opposite += opposed
            label = "cross" if other_start else "fold" if different else "same"
            group = counts[f"pressure{bank}"]
            group[label] += 1
            group[label + "_opposed"] += opposed
            group[label + "_hurt"] += r["miss"]
        if not service:
            for feature in (f"opposed{opposite}", f"different{conflict}", f"cross{cross}"):
                counts[feature]["hurt" if r["miss"] else "saved"] += 1


def strata(r, packed):
    bank, slot, prior = r["provider"], r["slot"], r["sc_raw"]
    alt = slot == r["alt"] if packed else r["alt"]
    owner = next((h for h in r["hits"] if h[0] == bank and (packed or h[1] == slot)), None)
    # Prefixes indicate the bank group, suffixes specify independent splits.
    src = "D" if bank in (4, 5) else "M" if bank in (2, 3) else "B"
    disagree = "A" if prior == alt else "D"
    alias = "x" if owner and owner[-1] else "v"
    strength = "W" if r["sc_c"] == 1 else "S"
    base = "B" if prior == (r["bim"] >= 2) else "O"
    sign = "P" if prior else "N"
    lanes = "m" if len(r["eligible"]) > 1 else "s"
    return src, disagree, (
        "all", src, src + alias, src + strength, src + disagree, src + base,
        src + sign, src + lanes, src + strength + disagree, src + strength + sign,
        f"g{abs(r['sc_score'])}", hex(r["pc"]), f"bank{bank}", f"strength{r['sc_c']}",
        "bim" + base, f"used{r['used_alt']}", "alt" + disagree, "C" + strength + disagree,
        "multi" + lanes, f"start{(r['start'] >> 2) & 7}", f"H{bank}" + disagree,
    )


def scopes(parent, candidate, *, threshold):
    counts = defaultdict(Counter)
    events = []
    examples = {}
    updates = 0
    for old, r in matched(parent, candidate):
        changed = old["miss"] != r["miss"]
        accepted = r["sc_accept"]
        error = r["sc_raw"] != r["actual"]
        if "update" in r and (r["sc_proposed"] != r["actual"] or abs(r["sc_score"]) < threshold):
            events.append((r["update"], 1, r["index"], r))
            updates += 1
        if accepted:
            events.append((r["lookup"], 0, r["index"], r))
        if r["sc_proposed"] == r["sc_raw"]:
            continue
        src, disagreement, groups = strata(r, candidate["packed"])
        for name in groups:
            if accepted:
                result = "saved" if error else "hurt"
                counts[name][result] += 1
                if changed:
                    counts[name]["paired_" + result] += 1
            else:
                counts[name]["blocked_save" if error else "blocked_harm"] += 1
        pick = ("save" if error else "hurt") + "_" + src + "_" + disagreement
        if (accepted and changed and pick not in examples and "begin" in r
                and (r["actual"] or r["slot"] == r["eligible"][-1])):
            examples[pick] = [r, candidate["writes"][r["begin"]:r["end"]]]
    assert updates == candidate["job"]["counts"]["sc_updates"]
    if not candidate["packed"]:
        pressure(candidate, events, counts)
    return dict(stats=counts, examples=examples)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    folder = parser.parse_args().directory
    paths, results = {}, {}
    for work in ("cubic", "sglib-combined"):
        for parent, candidate, threshold in (
            ("full", "full__taglane__ring", 8),
            ("dual_tail", "dual_tail__safe__h16__ring", 26),
        ):
            label = f"{work}.{candidate}"
            left = load(folder / "anchors" / f"{work}.{parent}.gz")
            right = load(folder / "gates2" / f"{label}.gz")
            paths[label] = lane_paths(left, right)
            results[label] = scopes(left, right, threshold=threshold)
    for key, summary in (("paths", paths), ("scopes", results)):
        path = folder / f"gates2.{key}.json"
        tmp = path.with_suffix(".json.part")
        tmp.write_text(json.dumps(summary, indent=1))
        tmp.replace(path)


if __name__ == "__main__":
    main()
