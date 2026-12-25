# Run LEN5 from the PYNQ Jupyter web interface

Use the PYNQ image for your own KR260 or ZCU104. These are separate full overlays.
The board must already be booted into Linux with a working PYNQ Python kernel,
FPGA manager, PL clock control and MMIO permissions. Use one kernel and exclusive
access to the PL. Release any running PL applications or drivers first. Programming
replaces the active PL design until the next download or reboot. It does not
write QSPI, boot an FSBL, reset Linux or require a separate web service.

Use only trusted exports. Checksums detect mismatched files and transfer errors.
They do not authenticate a publisher.

## Upload

In a new directory in Jupyter, upload `pynq.zip` for this board and
`benchmarks.zip` for this memory configuration. Create a Python notebook in the
same directory and run this cell once.

```python
from shutil import unpack_archive
unpack_archive("pynq.zip", ".")
unpack_archive("benchmarks.zip", "pynq")
%cd pynq
```

Now use the cells below, or open the generated `pynq/LEN5.ipynb`. If uploading
individual files, keep `len5.bit`, `len5.hwh`, `hardware.json`, all five Python
files and the notebook together. Place `manifest.json` and `payload.bin` in the
`benchmarks/` subdirectory. Start a fresh kernel when changing hardware packages
so that Jupyter imports the matching Python modules.

## Program once

```python
from len5 import LEN5
fpga = LEN5("hardware.json")
fpga.program()
fpga.info()
```

Use `fpga.attach()` in place of `fpga.program()` for the same overlay already
loaded through PYNQ at that path. The runner checks the carrier name, HWH
aperture, active PL clock and live ID, version, memory layout and latency.
It uses PYNQ's Overlay and aligned 32-bit MMIO. No DMA or interrupt driver is
needed. The hardware session and run counters survive LEN5-local resets.

## Select and run

```python
fpga.load_benchmarks("benchmarks")
fpga.list_benchmarks()
```

```python
results = fpga.run_all()
results.summary()
```

Select only what you need from the uploaded inventory. Each call runs a new
selection, so save a result before overwriting the Python variable.

```python
results.save("results/all")
results.groups
# fpga.run_suite("coremark")
# fpga.run_suite("embench")
# fpga.run_benchmark("matmult-int")
# fpga.run_case("coremark/validation")
```

Alternatively use IPython commands in a notebook in the overlay directory.
Run the first command only for a fresh programming session.

```python
%run program.py
%run run.py --suite all --output results/all
%run run.py --benchmark matmult-int --output results/matrix
```

`run.py` attaches without programming. It accepts `--suite`, `--benchmark` or
`--case`, and optional `--benchmarks` and `--output` directories. It returns a
nonzero status on failed or incomplete runs. Browser output includes each case's
printf text, validation status and target counts. Download `results.json`,
`results.csv` and `summary.json` from the chosen results directory. Save in a
different directory for each session you want to retain.

The ARM Python loop loads and verifies each LEN5 image and its zero-filled
regions, starts LEN5, polls with a host deadline and reads exactly the captured
output length. A timeout causes a local abort. If safe recovery fails, remaining
cases are marked not run. A pass requires readback, fresh completion, status,
exit and the benchmark checks. Smoke cases never qualify as official CoreMark
scores. Timed-region cycles and retired instructions come from LEN5. Loading,
readback, polling and notebook display time are excluded. Check the standard
and diagnostic totals separately when the repeatability check is packaged.

## Change software or recover

For a new workload upload only its `benchmarks.zip`, unpack it into the current
overlay directory and call `fpga.load_benchmarks()` again. You can also keep
several named directories and load one at a time. No board reboot or PL reload
is required between tests.

If the carrier cannot be identified, confirm the physical board and its Linux
image. On a generic Kria image lacking a carrier identifier, set
`os.environ["BOARD"] = "kr260"` in Python after importing `os` and confirming
the carrier. Never override conflicting board information. For a clock, reset
or MMIO failure, check that the image enables the PS HPM0 interface and PL0,
has a compatible boot clock source and permits the PYNQ kernel to access the
fabric. Stop conflicting overlays and check the PYNQ kernel log. A mismatched
package, board or memory map needs the correct export. If a previous session
left LEN5 unresponsive, investigate the diagnostics before explicitly reloading
the matching overlay with `fpga.program()`.
