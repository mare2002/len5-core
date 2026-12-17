"""Emit the directed input for the ordinary simulator CLI. No external binaries required."""

import argparse
from pathlib import Path
from random import Random

import yaml


def records(rounds):
    # The feeder JALR alternates aligned and slot-five entries. All conditional
    # exits target that feeder. Outcomes are synthetic, not a firmware execution.
    rng = Random(42)
    for n in range(rounds):
        for slot in range(5 if n % 2 else 0, 8):
            pc = 0x1000 + 4 * slot
            offset = 0x1040 - pc
            if slot in (1, 4, 6):
                yield pc, 0x00209063 | ((offset & 0x1e) << 7) | ((offset >> 5) << 25)
                if rng.randrange(10) < {1: 4, 4: 5, 6: 7}[slot]:
                    break
            elif slot == 7:
                yield pc, (offset << 20) | 0x6f
            else:
                yield pc, 0x13
        yield 0x1040, 0x38067
    yield 0x1000, 0x13


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="cross all nine policies with all four PC presets")
    parser.add_argument("--events", action="store_true", help="retain commit indices for trace comparisons")
    parser.add_argument("--sglib-dir", type=Path, help="existing sglib-combined Spike artifact directory")
    args = parser.parse_args()
    folder = Path(__file__).resolve().parents[1]
    out = folder.parents[1] / "build" / "simulation"
    out.mkdir(parents=True, exist_ok=True)
    trace = out / "vb-interior.log"
    trace.write_text("".join(f"core 0: 3 {pc:#x} ({word:#010x})\n" for pc, word in records(800)))
    config = yaml.safe_load((folder / "config/independent.yaml").read_text())
    config["workload"] = dict(type="spike", trace=str(trace), instructions=None)
    config["simulation"]["record_events"] = args.events
    prefix = "len5_ooo_commit@fe_tage_"
    runs = [prefix + "g1__single_both"]
    for direction in ("raw", "weak_alt", "weak_u0"):
        for policy in ("first", "longest", "confidence"):
            name = prefix + f"single_table_{direction}_{policy}__single_both"
            runs.append(name)
            if args.full or (direction, policy) == ("weak_alt", "first"):
                runs.extend(name + "__" + level + "_fetch_start" for level in ("l0_l1", "tage", "all"))
    config["architectures"]["enabled"] = runs
    (out / "vb.yaml").write_text(yaml.safe_dump(config, sort_keys=False))
    if args.sglib_dir:
        artifact = args.sglib_dir.resolve()
        config["workload"] = dict(type="spike", trace=str(artifact / "spike-trace.log"),
                                  elf=str(artifact / "spike/main.elf"), trace_start_pc=0x10228,
                                  trace_stop_at_self_jump=True, instructions=10500)
        (out / "vb-sglib.yaml").write_text(yaml.safe_dump(config, sort_keys=False))


if __name__ == "__main__":
    main()
