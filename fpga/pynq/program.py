# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
"""Download a matching LEN5 PYNQ overlay once."""
import argparse
from pathlib import Path

from len5 import LEN5


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hardware", type=Path, default=Path(__file__).with_name("hardware.json"))
    fpga = LEN5(parser.parse_args().hardware)
    fpga.program()
    print(fpga.info())


if __name__ == "__main__":
    main()
