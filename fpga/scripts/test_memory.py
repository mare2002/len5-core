# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
"""Run the latency matrix using temporary copies of the selected flow profile."""
import os
from pathlib import Path
import subprocess
import tempfile

from profiles import flow_settings

settings = flow_settings(os.environ["FPGA_CONFIG"])
cases = [(i, d, settings["IMEM_SIZE_BYTES"]) for i in (1, 2) for d in (1, 2)]
with tempfile.TemporaryDirectory(dir=os.environ["FPGA_HW"]) as temp:
    path = Path(temp) / "memory.config"
    for i, d, size in cases + [(1, 1, 262144)]:
        settings.update(IMEM_LATENCY=i, DMEM_LATENCY=d, IMEM_SIZE_BYTES=size)
        path.write_text("".join(f"{k}={v}\n" for k, v in settings.items()))
        subprocess.run(["make", "memory", f"FPGA_CONFIG={path}"], check=True)
