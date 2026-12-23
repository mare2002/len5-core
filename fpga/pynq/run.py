# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
"""Run a packaged selection on an already programmed LEN5 overlay."""
import argparse
from pathlib import Path

from len5 import LEN5


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hardware", type=Path, default=Path(__file__).with_name("hardware.json"))
    parser.add_argument("--benchmarks", type=Path, help="defaults to benchmarks/ alongside hardware.json")
    parser.add_argument("--output", type=Path, help="defaults to results/ alongside hardware.json")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--suite", choices=("all", "embench", "coremark"), default="all")
    selection.add_argument("--benchmark")
    selection.add_argument("--case")
    args = parser.parse_args()
    fpga = LEN5(args.hardware)
    fpga.load_benchmarks(args.benchmarks)
    fpga.attach()
    if args.case:
        results = fpga.run_case(args.case)
    elif args.benchmark:
        results = fpga.run_benchmark(args.benchmark)
    else:
        results = fpga.run_suite(args.suite)
    results.save(args.output or args.hardware.parent / "results")
    if results.summary()["status"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
