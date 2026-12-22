"""Revalidate complete cached measurements without launching a LEN5 simulation."""

import argparse
import csv
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import resource
from time import monotonic

from .selection_study import study
from .sc_study import atomic, digest, native, read
from .sc_report import ledger, score, write_rows
from .selection_audit import check_machine, normalized, MACHINE
from .image import static
from .frontend import actual_direction


PARENTS = {
    "full": (None, 118784, 157954),
    "dual__ways14": ([1, 1, 1, 1, 4, 4], 35328, 75902),
    "dual__ways24": ([2, 2, 2, 2, 4, 4], 48128, 88780),
    "dual_four": (4, 73728, 114524),
}
ARCHIVE = native.BUILD / "tage-sc-selection-v1" / "20261220T132652Z"
SEEDS = (42, 17, 93)


def file_hash(path):
    h = sha256()
    with path.open("rb") as stream:
        while data := stream.read(1 << 20):
            h.update(data)
    return h.hexdigest()


def evidence(name, stage, window):
    """Decode once per input. Spike instruction contents are seed independent."""
    cfg = study.design("full")[0]
    offset, warm, n = window
    cfg["simulation"]["warmup_instructions"] = warm
    if stage == "whole":
        assert native.SEED == 42 and native.manifest(name)["workload"]["type"] != "random"
        program, times, _, signature = native.whole(name, cfg)
    else:
        program, times, _, signature = study.reserved(name, cfg, offset, warm, n, 42)
    assert len(program) == warm + n
    reached = []
    for index in range(warm, len(program)):
        ins = program[index]
        if ins.kind == "branch" and ins.next_pc is not None:
            item = static(ins)
            if ins.taken is not None or item.target != item.fallthrough:
                reached.append((index, ins.pc, actual_direction(item, ins)))
    signatures = {"42": signature}
    if stage == "whole":
        # The archive hashes the instruction repr stream followed by the timing list.
        program_key = sha256()
        for ins in program:
            program_key.update(repr(ins).encode())
        for seed in SEEDS:
            if seed != 42:
                del times
                times = native.sample_timing(program, cfg, seed)
            key = program_key.copy()
            key.update(repr(times).encode())
            signatures[str(seed)] = dict(signature, work=key.hexdigest())
        assert signatures["42"] == signature
        assert len({s["work"] for s in signatures.values()}) == len(SEEDS)
    return dict(signatures=signatures, conditionals=len(reached),
                stream=sha256(str(reached).encode()).hexdigest())


def inputs(dest):
    """Cache one atomic receipt per input. Rehash underlying files on every audit."""
    names = sorted(p.parent.name for p in native.SOURCE.glob("*/config.yaml"))
    assert len(names) == 13
    result = {}
    modules = ("native_study.py", "workload.py", "image.py", "instruction.py", "spike.py",
               "frontend.py", "sc_study.py")
    code = {k: file_hash(Path(__file__).with_name(k)) for k in modules}
    for name in names + list(study.EXTRA):
        stage = "whole" if name in names else "reserved_middle"
        window = list(study.window(stage, name))
        cache = dest / "inputs" / (name + ".json")
        receipt = dict(name=name, stage=stage, window=window, files=study.inputs(name), code=code)
        before = read(cache) if cache.exists() else {}
        if before.get("receipt") != receipt:
            before = dict(receipt=receipt, **evidence(name, stage, window))
            atomic(cache, before)
            print("decoded", name, before["conditionals"], flush=True)
        result[name] = before
    assert sum(result[w]["conditionals"] for w in names) == 62958
    assert sum(result[w]["receipt"]["window"][1] for w in names) == 486434
    assert sum(result[w]["receipt"]["window"][2] for w in names) == 475123
    return result

def csv_rows(path):
    with path.open(newline="") as stream:
        yield from csv.DictReader(stream)


def parent_of(profile):
    return next((p for p in PARENTS if profile == p or profile.startswith(p + "__")), None)


def candidates(archive):
    """Selection plus older complete runs, favoring the selection summary on overlap."""
    seen = set()
    for table, stage in (("whole", "whole"), ("windows", "reserved_middle"),
                         ("audit/profiles", "whole")):
        for row in csv_rows(archive / (table + ".csv")):
            if row.get("stage", stage) != stage or row.get("work", "all") != "all":
                continue
            key = stage, int(row["seed"]), row["profile"]
            if not parent_of(key[2]) or key in seen:
                continue
            if table == "audit/profiles":
                row["label"] = "archived/" + row["label"]
            seen.add(key)
            yield key, row


def parent_design(profile, seed):
    ways, direction, implementation = PARENTS[profile]
    spec = study.design(profile, seed)[1]
    cfg = spec["config"]
    check_machine(cfg)
    f = cfg["frontend"]
    t = f["tage"]
    assert spec["geometry"] == [native.DEPTH, native.HISTORY, native.TAGS]
    assert (f["bim"]["entries"], f["bim"]["counter_bits"]) == (2048, 2)
    assert t["latency"] == 1 and t["single_table"] == (ways is not None)
    assert t["corrector"] is None and t["experiment"] is None
    if ways is not None:
        assert t["record_mode"] == "exit_packed" and t["exit_tage_merge"]
        assert t["exit_tage_nt_mode"] == "prefix_nt" and t["exit_tage_ways"] == ways
        widths = [1 + tag + 3 + 3 + 2 for tag in native.TAGS]
        ways = ways if isinstance(ways, list) else [ways] * 6
    else:
        widths = [1 + tag + 3 + 2 for tag in native.TAGS]
        ways = [8] * 6
    assert 4096 + sum(d * w * b for d, w, b in zip(native.DEPTH, ways, widths)) == direction
    costs = ledger(spec)
    assert costs["bim_bits"] == 4096 and costs["direction_bits"] == direction
    assert costs["implementation_bits"] == implementation
    return spec


def unchanged_parent(cfg, base):
    stripped = deepcopy(cfg)
    stripped["frontend"]["tage"]["corrector"] = None
    return stripped == base["config"]


def checked_files(archive):
    old = {(r["label"], r["profile"], r["work"]): r["result_sha256"]
           for r in csv_rows(archive / "audit/workloads.csv")}
    manifest = {(r["batch"], r["profile"], r["work"]): r
                for r in csv_rows(archive / "manifest.csv")
                if r["stage"] in ("whole", "reserved_middle") and r["mode"] == "cycle"}
    return old, manifest


def audited_calls(folder, plan, stage, seed, profile, spec, data, archived, checks):
    old, manifest = checks
    key = digest(plan)
    source = digest(plan["code"])
    expected = {w for w, entry in data.items() if entry["receipt"]["stage"] == stage}
    assert plan["stage"] == stage and plan["mode"] == "cycle"
    assert plan["seed"] == seed and profile in plan["profiles"]
    assert set(plan["windows"]) == set(plan["inputs"]) == expected
    assert plan["designs"][profile] == digest(spec)
    rows, imported = [], []
    for work in sorted(expected):
        entry = data[work]
        receipt = entry["receipt"]
        assert plan["inputs"][work] == receipt["files"]
        assert plan["windows"][work] == receipt["window"]
        path = folder / f"{work}.{profile}.json"
        sha = file_hash(path)
        job = folder.name, profile, work
        if archived:
            assert old[job] == sha
        else:
            m = manifest[job]
            assert m["complete"] == "1" and m["rejected_window"] == "0"
            assert m["plan"] == key and m["config"] == digest(spec)
            assert m["sources"] == source and m["inputs"] == digest(receipt["files"])
            assert m["result"] == sha
        row = read(path)
        c = row["counts"]
        assert row["fingerprint"] == digest((key, work, profile))
        assert (row["name"], row["profile"], row["seed"]) == (work, profile, seed)
        assert [row["warmup"], row["n"]] == receipt["window"][1:]
        assert [row["bits"], row["total"]] == [spec["bits"], spec["total"]]
        assert row["signature"] == entry["signatures"][str(seed)], (job, "signature")
        assert row["stream"] == entry["stream"], (job, "stream")
        assert row["signature"]["elf"] == receipt["files"]["main.elf"]
        assert c["bp_cond_instructions"] == entry["conditionals"]
        assert row["misses"] == c.get("bp_cond_misses_taken", 0) + c.get("bp_cond_misses_nt", 0)
        assert row["misses"] == c.get("bp_measured_mispredictions:conditional", 0)
        rows.append(row)
        imported.append(dict(seed=seed, stage=stage, work=work, profile=profile, job=str(path.resolve()),
                             design=str((folder / "designs.json").resolve()),
                             label=("archived/" if archived else "") + folder.name,
                             plan_sha256=key, source_bundle=source, input_sha256=digest(receipt["files"]),
                             result_sha256=sha, spec_sha256=digest(spec), config_sha256=digest(spec["config"]),
                             stream=row["stream"], work_sha256=row["signature"]["work"],
                             elf=row["signature"]["elf"], n=row["n"], warmup=row["warmup"],
                             overhang=row["boundary_overhang"], conditionals=entry["conditionals"],
                             cycles=row["cycles"], misses=row["misses"]))
    return score(rows), imported


def verify_sources(folder, plan, initial, sources):
    code = plan["code"]
    bundle = digest(code)
    if bundle in sources:
        return
    path = folder.parent / "sources" / bundle
    for k, v in code.items():
        assert Path(k).name == k and k.endswith(".py")
        assert file_hash(path / k) == v
    changes = {k: v for k, v in code.items() if initial.get(k) != v}
    sources[bundle] = dict(path=str(path.resolve()), files=code, changed=changes)


def frontier(rows):
    for row in rows:
        costs = ("implementation_bits", "cycles", "misses")
        peers = [r for r in rows if (r["stage"], r["seed"]) == (row["stage"], row["seed"])]
        cheaper = [r for r in peers if all(r[k] <= row[k] for k in costs)
                   and any(r[k] < row[k] for k in costs)]
        row["frontier"] = int(not cheaper)
        row["parent_frontier"] = int(not any(r["parent"] == row["parent"] for r in cheaper))
        # A same-response combinational reduction should not hide the charged
        # pipeline tradeoff. Keep the unrestricted frontier as well.
        if row["profile"] == row["parent"] or row["extra_latency"]:
            row["staged_parent_frontier"] = int(not any(
                r["parent"] == row["parent"] and (r["profile"] == r["parent"] or r["extra_latency"])
                for r in cheaper))


def verify_observed(root, imported):
    """Compare this campaign's optional instrumented baseline with the old measurements."""
    folder = root / "observed"
    if not (folder / "status.json").exists() or not read(folder / "status.json")["finished"]:
        return []
    plan = read(folder / "plan.json")
    assert plan["mode"] == "cycle" and plan["stage"] == "whole"
    fp = digest(plan)
    records = []
    for job in imported:
        work, profile = job["work"], job["profile"]
        if (job["stage"] != "whole" or job["seed"] != plan["seed"] or
                profile not in plan["profiles"] or work not in plan["windows"]):
            continue
        assert digest(plan["inputs"][work]) == job["input_sha256"]
        assert plan["designs"][profile] == job["spec_sha256"]
        path = folder / f"{work}.{profile}.json"
        fresh, previous = read(path), read(Path(job["job"]))
        assert fresh["fingerprint"] == digest((fp, work, profile))
        for key in ("cpu", "seconds", "rss_kib", "fingerprint"):
            del fresh[key], previous[key]
        assert previous == fresh, (path, "reproduction differs")
        records.append(dict(profile=profile, work=work, seed=job["seed"], old=job["result_sha256"],
                            fresh=file_hash(path), common_payload=digest(fresh)))
    assert len(records) == len(plan["profiles"]) * len(plan["windows"])
    return records


def verify(root, archive):
    start = monotonic()
    dest = root / "audit"
    # Compare to the sources at launch. A standalone reproduction in a fresh
    # root uses the frozen prior revision and records current divergence too.
    freeze = read(archive / "finalists.json")
    stamp = dest / "initial_source.json"
    initial = read(stamp) if stamp.exists() else freeze["python"]
    assert all(initial[k] == v for k, v in freeze["python"].items())
    current_files = {k: file_hash(Path(__file__).with_name(k)) for k in freeze["python"]}
    data = inputs(dest)
    checks = checked_files(archive)
    bases = {(seed, profile): parent_design(profile, seed) for seed in SEEDS for profile in PARENTS}
    machines = [native.manifest(w) for w in data if w not in study.EXTRA]
    for spec in bases.values():
        for key in MACHINE:
            assert all(spec["config"][key] == original[key] for original in machines), key
    atomic(dest / "parents.json", {f"{seed}/{p}": s for (seed, p), s in bases.items()})
    imported, skipped, totals, sources, differences = [], [], [], {}, {}
    for (stage, seed, profile), row in candidates(archive):
        parent = parent_of(profile)
        base = bases[seed, parent]
        label = row["label"]
        archived = label.startswith("archived/")
        folder = study.ROOT / label[9:] if archived else archive / label
        spec = read(folder / "designs.json")[profile]
        cfg = normalized(spec["config"])
        if not unchanged_parent(cfg, base):
            skipped.append(dict(stage=stage, seed=seed, profile=profile, label=label,
                                reason="changes frozen parent"))
            continue
        plan = read(folder / "plan.json")
        status = read(folder / "status.json")
        assert status["finished"] and not status["remaining"] and not status["failures"]
        current = study.design(profile, seed)[1]
        assert digest(cfg) == digest(current["config"]), (profile, seed)
        verify_sources(folder, plan, initial, sources)
        counts, jobs = audited_calls(folder, plan, stage, seed, profile, spec, data, archived, checks)
        costs, now = ledger(spec), ledger(current)
        for key in ("n", "cycles", "misses", "conditionals", "direction_bits", "implementation_bits"):
            assert int(row[key]) == (counts | costs)[key], (profile, stage, key)
        if costs["implementation_bits"] != now["implementation_bits"]:
            skipped.append(dict(stage=stage, seed=seed, profile=profile, label=label,
                                reason=f'ledger drift {costs["implementation_bits"]} to {now["implementation_bits"]}'))
            continue
        cost = now["implementation_bits"] - PARENTS[parent][2]
        if parent.startswith("dual__ways") and profile == parent + "__dense__snoop__piped__prebound":
            assert cost == 41603
        meta = dict(parent=parent, parent_spec_sha256=digest(base), parent_config_sha256=digest(base["config"]),
                    implementation_bits=now["implementation_bits"], delta_bits=cost,
                    same_spec=int(digest(spec) == digest(current)),
                    same_source=int(not sources[digest(plan["code"])]["changed"]))
        imported.extend(j | meta for j in jobs)
        totals.append(dict(seed=seed, stage=stage, profile=profile, label=label,
                           finalist=int(profile in freeze["finalists"]), **meta, **counts,
                           direction_bits=now["direction_bits"], array_bits=now["sc_array_bits"],
                           extra_latency=now["extra_latency"]))
        differences[f"{seed}/{profile}"] = dict(parent=parent, config_sha256=digest(cfg),
                                                 corrector=cfg["frontend"]["tage"]["corrector"])
    frontier(totals)
    assert all(any(r["stage"] == "whole" and r["profile"] == p and r["seed"] == seed
                   for r in totals) for seed, p in bases)
    reproduced = verify_observed(root, imported)
    if reproduced:
        write_rows(dest / "observed.csv", reproduced)
    write_rows(dest / "profiles.csv", totals)
    write_rows(dest / "frontier.csv", [r for r in totals
                                     if r["parent_frontier"] or r.get("staged_parent_frontier")])
    write_rows(dest / "excluded.csv", skipped)
    atomic(dest / "corrections.json", differences)
    usage = resource.getrusage(resource.RUSAGE_SELF)
    summary = dict(profiles=len(totals), jobs=len(imported), excluded=len(skipped),
                   audited_path=str(archive.resolve()), archived_sources=sources,
                   initial_modules=initial, launch_stamp=stamp.exists(), audit_modules=current_files,
                   archive_finalist_hash=digest(freeze), archive_finalist_sources=digest(freeze["python"]),
                   inputs=data, verified_fresh=len(reproduced), wall_seconds=monotonic() - start,
                   cpu_seconds=usage.ru_stime + usage.ru_utime, rss_kib=usage.ru_maxrss)
    atomic(dest / "manifest.json", summary)
    write_rows(dest / "imports.csv", imported)
    print(f"{len(imported)} verified jobs, {len(totals)} suites, {len(skipped)} exclusions, "
          f"{usage.ru_maxrss} KiB peak RSS", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    args = parser.parse_args()
    if not __debug__:
        parser.error("assertions must be enabled")
    for old in (args.archive, study.ROOT):
        if args.root.resolve().is_relative_to(old.resolve()):
            parser.error("write audit artifacts outside either archive")
    verify(args.root, args.archive)

