# LEN5 benchmark runner for KR260 and ZCU104

Choose the KR260 standalone Vitis application or the [PYNQ notebook flow](pynq/README.md) on KR260 or ZCU104. Both controllers run on the board, load one image at a time into on-chip PL memory and use the same LEN5 registers, segment records and target-side correctness checks. Each board needs its own bitstream. No controller or processor changes are needed between benchmarks.

## Server builds and portable packages

Run commands from the repository root in Bash. Use matching hardware sources and processor settings on both machines. Install the board definition and device files for the selected part on the hardware server.

### Environment

`source scripts/init.sh` activates `core-len5` when Conda is available. Set `LEN5_CONDA_ENV` to another environment name or export `LEN5_CONDA_ENV=""` to keep an existing Python environment. The script uses tools under `../tool` when available. Override the parent with `LEN5_TOOLS_DIR` or set `RISCV_PATH`, `VERILATOR_PATH` and `VERIBLE_PATH` to individual installation roots containing `bin/`.

On the hardware server use FuseSoC, Edalize and licensed Vivado. The default FPGA initializer adds only the Vivado binaries under `$HOME/Xilinx/2026.2`. Set `LEN5_XILINX_ROOT` for a different release directory. For specific installations, choose one of these alternatives.

```bash
# PYNQ hardware build on a Vivado-only machine
source scripts/init_fpga.sh path /opt/Vivado/bin
source scripts/init_fpga.sh settings /opt/Vivado/settings64.sh

# Standalone development with both tools
source scripts/init_fpga.sh path /opt/Vivado/bin /opt/Vitis/bin
source scripts/init_fpga.sh settings /opt/Vivado/settings64.sh /opt/Vitis/settings64.sh
```

A single combined settings file can load both tools. Use `path` for Vivado alone if the vendor settings file also loads Vitis. Keep license locations in the shell environment or the optional ignored `private/fpga_license.sh` hook. The benchmark export on the laptop and the PYNQ notebook on the board both work without `init_fpga.sh`. Run `bash scripts/test_init.sh` to check the setup modes with temporary tool directories.

### Configuration files

Edit the two files below or select copies. Each setting occupies one `KEY=value` line. The FPGA Makefile accepts only `FPGA_BOARD` and the file selectors `FPGA_CONFIG` and `LEN5_CONFIG` as command-line assignments. It rejects individual overrides such as `FREQ_MHZ=100`. With `make -C fpga`, relative selector paths start in `fpga/`. Either selector can be omitted to use its default.

Copy the complete flow file so every setting is defined. Use literal paths in the files. Lines starting with `#` are comments. Duplicate and unrecognized keys fail before a hardware build starts. The root simulation Makefile retains its existing override interface.

| Default file | Settings |
|---|---|
| [fpga.config](fpga.config) | Board, clock, memory capacities and latencies, synthesis retiming, parallelism, tools, import path, benchmark selection, UART and capture |
| [len5.config](len5.config) | LEN5 processor settings used by synthesis and simulation, including FPU register placement, pipeline depth and input spill |

The supplied flow targets ZCU104 at 100 MHz, with 64 KiB IMEM, 256 KiB DMEM, one cycle per memory and synthesis retiming enabled (`RETIMING=1`). `VIVADO_THREADS=auto` keeps Vivado's defaults. Set a limit from 1 through 8 in `fpga.config` if needed. Synthesis and implementation run sequentially. Within a job Vivado can use several CPU cores and spawn helper processes. Start with `VIVADO_THREADS=1` on memory-constrained hosts.

The FPGA profile selects `FPU_PIPE_CONFIG=DISTRIBUTED`, `FPU_PIPE_DEPTH=4` and `FPU_SPILL_SKIP=0`. FPnew's merged FMA places one register stage at the input, two inside and one at the output. The placement choices are `BEFORE` (0, general LEN5 default), `AFTER` (1), `INSIDE` (2) and `DISTRIBUTED` (3). The separate input spill cell is enabled. With multiple FPU units the input cell is always enabled. Omitted processor fields inherit `DEFAULT_LEN5_USER_CFG`. The runner fixes the boot PC. Keep the bare RV64IMFD configuration for the supplied firmware.

`make -C fpga config` writes `config/len5_fpga_config_pkg.sv` for FuseSoC and `config/len5.json` for TC_SRAM replay under the printed hardware directory. Vivado and the FPGA Verilator model use the same generated package. The portable map and the benchmark manifest carry a 32-bit `LEN5_CONFIG_ID` derived from the normalized processor settings. Re-export older packages without this field before using the new PYNQ driver.

For a separate experiment with block retirement and two CDB channels, copy the profiles and select the [channel routing](../doc/cdb.md). The supplied profile inherits ordered retirement and one CDB.

```bash
source scripts/init.sh
mkdir -p build/fpga
profiles=$(mktemp -d "$PWD/build/fpga/profiles.XXXXXXXX")
cp fpga/fpga.config "$profiles/100mhz.config"
cp fpga/len5.config "$profiles/cpu.config"
cat >> "$profiles/cpu.config" <<'CONFIG'
BB_COMMIT_EN=1
NUM_CDB=2
CDB_ROW0=STORE,MUL,ALU
CDB_ROW1=ALU[1],BR,LOAD,DIV,FPU
CONFIG
make -C fpga FPGA_CONFIG="$profiles/100mhz.config" LEN5_CONFIG="$profiles/cpu.config" config setup
```

`config` generates the maps and prints the build paths. `setup` resolves the FuseSoC sources. Neither starts Vivado. To continue with these settings, export the paths in the same shell.

```bash
export FPGA_CONFIG="$profiles/100mhz.config"
export LEN5_CONFIG="$profiles/cpu.config"
source scripts/init_fpga.sh
make -C fpga impl
```

`impl` runs synthesis and implementation through post-route timing checks. Keep both selectors for subsequent commands on this build. Use `unset FPGA_CONFIG LEN5_CONFIG` to return to the defaults. The 100 MHz target requires a successful routed timing report.

### Build on the server

| Board | Vivado board definition | Part | Controllers |
|---|---|---|---|
| KR260 | `xilinx.com:kr260_som:part0:2.0` | `xck26-sfvc784-2LV-c` | PYNQ or standalone Vitis |
| ZCU104 | `xilinx.com:zcu104:part0:1.1` | `xczu7ev-ffvc1156-2-e` | PYNQ |

Leave `BOARD_REPO=` empty in `fpga.config` to use Vivado's installed definitions and Board Store. For an external [Vivado board repository](https://docs.amd.com/r/en-US/ug895-vivado-system-level-design-entry/Adding-User-Boards-to-a-Repository), set the directory containing the board folders. For example, if the file is `/opt/XilinxBoardStore/boards/Xilinx/zcu104/1.1/board.xml`, use

```ini
BOARD_REPO=/opt/XilinxBoardStore/boards/Xilinx
```

Relative paths start in `fpga/`. Use literal paths without quotes. Run `make -C fpga test-board` to check the selected XML and presets without starting Vivado. For KR260 this test also checks `kr260_carrier/2.0/preset.xml`. FuseSoC passes the repository to Vivado as `board_repo_paths`, so its path cannot contain spaces. Software-only builds need no board files.

The shared [block design](boards/system.tcl) uses one 32-bit HPM0 master and PL0. The [ZCU104 preset](boards/zcu104/board.tcl) retains the board's DDR4-2133P and UART routing. The [KR260 preset](boards/kr260/board.tcl) supplies its carrier UART route. These hardware definitions do not initialize a running Linux PS. Confirm that the PYNQ image on each board supports the PS configuration.

```bash
# KR260. Use BOARD=kr260 in fpga.config.
source scripts/init.sh
source scripts/init_fpga.sh
make -C fpga pynq export-hardware

# Or repackage an existing verified build without calling Vivado.
make -C fpga export-pynq export-hardware

# ZCU104. FPGA_BOARD replaces BOARD from fpga.config.
make -C fpga pynq FPGA_BOARD=zcu104
```

The `pynq` target runs `vivado-fpga` first, then packages its result. Add `FPGA_BOARD=kr260` or `FPGA_BOARD=zcu104` to any target to replace `BOARD` from `fpga.config`. Pass the same value to later targets such as `export-pynq`, since each board has its own build directory. Only the hardware build needs the AMD FPGA tools. The following directories and ZIPs are generated under `build/fpga/<board>/export/<config>/`.

* `pynq.zip` contains `pynq/` with matching `len5.bit` and `len5.hwh`, a portable `hardware.json`, generated driver and CLI scripts, `LEN5.ipynb` and instructions. The exporter checks the bitstream inside the XSA, selects the top-level HWH, and checks the part, PS port, clock, address range, RAM capacities and latencies. The generated driver binds the JSON and checks the hardware file digests before programming. See the [PYNQ HWH requirements](https://pynq.readthedocs.io/en/latest/overlay_design_methodology/overlay_design.html).
* `hardware.zip` contains `hardware/` with the bitstream, XSA, HWH and a portable receipt including repository-relative hardware source hashes. It is for transferring a build to another checkout and creating a local Vitis platform or re-exporting the PYNQ package. The internal `hw/<config>/hardware.json` is a separate local receipt containing absolute paths. Transfer the export directory or ZIP. Use trusted archives only.

### PYNQ from the browser

On the laptop use the LEN5 toolchain and Python. There is no dependency on an AMD installation for the following step. Select the same processor and board settings as the server. If available, set `HARDWARE=/absolute/path/to/pynq/hardware.json` in the laptop's `fpga.config` to compile the exact HWH clock into the firmware. Leave `HARDWARE=` empty to use the local platform frequency or the nominal clock. The driver checks the live clock and requires agreement within 0.1%.

```bash
source scripts/init.sh
make -C fpga export-benchmarks
```

The target prints the location of `benchmarks.zip` under the selected software build. The archive contains `benchmarks/manifest.json` and `benchmarks/payload.bin`. It is reusable between compatible memory maps, clocks and LEN5 configurations. The [software selections](#software-only-choices) also apply to `export-benchmarks`. Unsupported cases are listed and the export returns an error after preserving the runnable cases.

Upload `pynq.zip` and `benchmarks.zip` using the existing Jupyter file browser. Create a Python notebook beside them and run these cells, or open the generated notebook after unpacking.

```python
from shutil import unpack_archive
unpack_archive("pynq.zip", ".")
unpack_archive("benchmarks.zip", "pynq")
%cd pynq
```

```python
%run program.py
```

```python
%run run.py --suite all
```

Program once per PL session. Only repeat the last cell for another run. For a new software package unpack it in the overlay directory and rerun the selection. Python on the board owns all loading, polling, validation and reporting. [Notebook API, prerequisites and recovery](pynq/README.md) cover attaching to an existing overlay and downloading results. The PYNQ path assumes a compatible running Linux image. Never use the standalone JTAG `program` recipe on a running PYNQ system.

### Server to standalone laptop (KR260)

Transfer `hardware.zip`, unpack it and use a matching source tree and hardware settings. In the laptop's `fpga.config`, set `HARDWARE=/absolute/path/to/hardware` to the unpacked directory containing `hardware.json`. Set `UART` to the board's serial device. The laptop needs Vitis, its embedded toolchains and XSDB for this path.

```bash
source scripts/init.sh
source scripts/init_fpga.sh path "$HOME/Xilinx/2026.2/Vivado/bin" "$HOME/Xilinx/2026.2/Vitis/bin"
make -C fpga import-hardware
make -C fpga platform
make -C fpga program
make -C fpga run
```

Import checks the hardware hashes, local source files and regenerated map before installing the files in the selected configuration. An imported XSA requires a matching local BSP. No project directory, server workspace, PYNQ, or Vivado invocation is needed on this path. Follow the exclusive JTAG setup below. The `platform`, `program`, `arm`, `launch` and `run` targets remain KR260-only.

## Standalone KR260 from a clean checkout

One Cortex-A53 #0 application holds the test inventory and RISC-V images in PS DDR. It loads, verifies, starts, polls, validates and reports each case. LEN5 executes from PL RAM only. The host can leave after the single ARM download. The host UART reader is optional.

**Verification status** — The previous 50 MHz configuration passed all five native memory tests and a 24-case Verilator smoke session. Vivado 2026.2 validated the KR260 block design. A separate pre-implementation XSA enabled a Vitis standalone BSP and a full A53 application link. This development export has no bitstream. The programming flow requires the routed XSA and its matching bitstream. Check timing again for the distributed FPGA pipeline. See [KR260 configuration and bring-up](boards/kr260/README.md) for tool checks, hardware results, boot sequence and limitations.

Use the repository tool environment with FuseSoC, Edalize, Verilator, host GCC/G++, Python 3.8 or newer, Tcl and the RV64 bare-metal GCC toolchain with newlib-nano and LP64D support. For the complete standalone flow add licensed Vivado with K26 support, Vitis embedded tools and XSDB from the same release. Development here used 2026.2, Verilator 5.040 and RISC-V GCC 15.2.0. Substitute your installation paths if different. Run these commands from the repository root.

```bash
source scripts/init.sh
source scripts/init_fpga.sh path "$HOME/Xilinx/2026.2/Vivado/bin" "$HOME/Xilinx/2026.2/Vitis/bin"
make -C fpga help
make -C fpga setup
make -C fpga bitstream xsa
make -C fpga platform
```

Use an exclusively reserved board with the J4 FTDI cable, factory QSPI boot straps, debug enabled, no competing debugger, boot media or OS. Identify the UART1 serial device and close any existing reader. The **one-time** `program` step resets the system with a volatile JTAG boot override, configures the PL once and starts PMU firmware and the matching FSBL to initialize the PS. This overwrites volatile state. It leaves QSPI intact. A power-on reset restores the strapped boot mode. Read the [exact initialization and recovery steps](boards/kr260/README.md#one-time-initialization-and-one-application-launch) first.

```bash
make -C fpga program
make -C fpga run
```

`run` builds the ARM application, opens capture at 115200 8N1, waits for the port to be ready and invokes `launch.tcl` once. `CAPTURE=0` leaves serial collection to another reader. After checking the live PL, XSDB resets **only A53 #0** for application startup, downloads one ARM ELF and continues that core. There are no XSDB commands between tests. `fpga -state` queries configuration. The command that writes the bitstream is confined to `program.tcl`. There is no board filesystem, network or shell requirement.

### Software-only choices

Edit the software settings in `fpga.config` before running `make -C fpga bundle` (RISC-V images only), `make -C fpga arm` (standalone application) or `make -C fpga run` (one build and launch). The default `SUITE=all`, `BENCHMARK=all`, `CASE=all`, `SMOKE=0` and `REPEAT=0` runs all 21 standard cases. Start each example below from those defaults.

| Selection | Change in `fpga.config` |
|---|---|
| Full run with three additional diagnostics | `REPEAT=1` |
| Both CoreMark cases | `SUITE=coremark` |
| All Embench programs | `SUITE=embench` |
| One Embench benchmark | `BENCHMARK=matmult-int` |
| One CoreMark case | `CASE=coremark/validation` |
| CoreMark functional CRC check | `SUITE=coremark` and `SMOKE=1` on separate lines |

`launch` builds and launches the application without capture. `capture` starts a standalone reader for an already prepared manifest. Set `TIMEOUT` in seconds for host capture, default 600. An offline replay command appears below.

Builds live under `build/fpga/<board>/`. The configuration name is `<MHz>MHz-i<IMEM bytes>l<latency>-d<DMEM bytes>l<latency>[-retimed]-cpu<12 hex digits>`. The optional `-retimed` marks `RETIMING=1`. The suffix identifies the selected LEN5 settings so different FPU configurations keep separate checkpoints. Changing thread count or software choices reuses the hardware directory.

* `hw/<config>/` holds the map, Edalize project, reports, bitstream, XSA, Vitis platform and simulation models.
* `sw/<config>/<suite>-<benchmark>-<case>-s<smoke>-r<repeat>/` holds ELF files, linker maps, logs, manifest, payload, ARM application and captures. Case slashes become hyphens.
* `clean` removes this board's generated tree including captures. Save evidence first.

## Hardware boundaries and implementation

`len5_fpga.core` describes the whole hardware build. Its `kr260` and `zcu104` targets select the RTL, part, board definition and the Tcl files that Edalize sources while creating the Vivado project: the address map, the board preset, the shared [block design](boards/system.tcl) and the [run settings](boards/runs.tcl). FuseSoC then runs synthesis and implementation in one build, and its hooks export the bitstream and XSA and write `hardware.json`, the record required by the export, `program` and `run` targets. Both boards use `fpga/rtl/sram_1r1w.sv` for predictor storage. `len5_fpga.sv` uses the selected LEN5 configuration to instantiate `len5_top` and fixes the boot PC to the testbench link address. There is no fork, internal probe, AXI processor wrapper or DDR execution path. The Verilog module reference in `boards/kr260/` adapts this top to IP Integrator.

* In **LOAD**, PS M_AXI_HPM0_FPD goes through SmartConnect to the 32-bit AXI4-Lite endpoint. A 32-bit access selects the appropriate word in a wide row. Strobes control individual byte lanes. Reads multiplex the selected bank and subword after synchronous RAM access. LEN5 stays in local reset.
* In **RUN**, the loader loses RAM access. The native instruction address selects a full bundle of eight 32-bit instructions per cycle at the default width. Load and store requests use 64-bit DMEM through separate read and write ports. The same memory arrays serve both owners. The only connection from the loader to the native arrays is the ownership selection at their inputs. Control reads use the AXI endpoint independently.
* All paths use PL0. Each UltraRAM lane uses the same clock for read and write. BRAM captures characters. No bitstream memory initialization is required. All PS traffic uses programmed I/O. There are no external PL pins or clock crossings in the wrapper. `proc_sys_reset` synchronizes deassertion of the external reset. A registered enable releases the local asynchronous reset synchronously after START.

The [K26 resources](https://docs.amd.com/r/en-US/ds987-k26-som/Programmable-Logic) include 64 URAM288 and 144 RAMB36. IMEM uses four 64-bit-wide parallel lanes, 2,048 rows each. DMEM uses eight 4,096-row banks with registered read-bank selection. The default request is **12 URAM288 plus one RAMB36** for program, data and output. This estimate excludes predictor SRAM, register files, queues, logic and PS interface IP. Look for those in the total and hierarchical reports. A deeper IMEM adds depth banks every 128 KiB at this width. Each extra 32 KiB of DMEM adds one bank. The bank mux, load byte shifter and return path must meet the selected clock. Only Vivado can confirm the final mapping and timing.

`IMEM_SIZE_BYTES` accepts powers of two from 32768 through 262144. `DMEM_SIZE_BYTES` accepts powers of two from 32768 through 1048576. Keep the current 256 KiB DMEM for these linker reservations. The default 64 KiB IMEM leaves room for compiler variation while using the same number of width lanes as a 32 KiB configuration.

Use `vivado-fpga` for the complete FuseSoC build and `vivado-fpga-nobuild`, `elaborate` or `synth` for partial stages. `xsa`, `impl`, `bitstream` and `reports` are aliases for `vivado-fpga`, since the [checks](boards/reports.tcl) run before the bitstream is written. FuseSoC clears the project on every invocation, so each stage starts from scratch. Never run two hardware targets for the same configuration at once. The 50 MHz target has a nominal 20 ns constraint. Check `reports/` for synthesis and routed utilization, RAM primitive settings, timing, setup/hold paths, clock/CDC checks, routing, constraints, DRC and power. `metrics.tsv` records routed slack, period and primitive counts. Resolve warnings, unconstrained paths and CDC issues before using the design. Keep the same hardware settings for all subsequent targets for a build. A changed hardware configuration, map, clock, constraint, memory organization or RTL needs a new implementation, XSA, platform and initial programming. Benchmark inputs, inventory, validation, repetitions and reports are software-only. Hardware setup does not read the bundle. `arm` and `run` check source, bitstream, XSA and platform identity and fail if missing or stale.

## Address map

The source is [runner_pkg.sv](rtl/runner_pkg.sv). `scripts/config.py` checks the LEN5 bases and MMIO addresses against `tb_config_pkg`, then writes the C and Tcl maps under the configuration directory. The hardware build checks the BD mapping, the platform build checks the XSA and BSP and both XSDB and the ARM program check live registers. All offsets are bytes and all words are little-endian.

| Region | PS address | LEN5 address | Default bytes | Access |
|---|---|---|---:|---|
| Registers | 0xa4000000 | — | 72 | PS, see below |
| Captured text | 0xa4010000 | 0x20000000 | 4096 | PS read when held, LEN5 append via fixed address |
| IMEM | 0xa4100000 | 0x00010000 | 65536 | PS read/write when held, LEN5 fetch |
| DMEM | 0xa4200000 | 0x00050000 | 262144 | PS read/write when held, LEN5 load/store |
| Exit | via status | 0x20000100 | 1 | LEN5 store low byte |
| ARM program, stack, heap and bundle | 0x01000000 | — | 67108864 | Reserved PS DDR link range |

For each RAM, PS address = PS region base + LEN5 address − LEN5 region base. The PS window extends through 0xa43fffff. Use aligned 32-bit accesses. Invalid addresses, unaligned words, disallowed operations and illegal register strobes return SLVERR. RAM writes allow any WSTRB. The application checks identity-mapped Device-nGnRnE translations of both 2 MiB blocks, uses Xil_In32/Xil_Out32 and orders transfers with DSB SY and readback. The payload remains normal PS DDR data. No CPU cache maintenance substitutes for device ordering.

### Runner registers

All offsets below are hexadecimal from 0xa4000000. Registers are read-only unless indicated.

| Offset | Register | Meaning |
|---|---|---|
| 00, 04 | ID, version | 0x4c454e35, 1 |
| 08, 0c, 10 | IMEM, DMEM, log | capacities in bytes |
| 14 | Boot PC | fixed 0x00010180 |
| 18, 1c | Frequency, latency | nominal MHz, then IMEM cycles in low 16 bits and DMEM cycles in high 16 |
| 20 | Command, write-only | full-word CLEAR = 1, START = 2, ABORT = 4 |
| 24 | Status | bits 0–5 are READY, RUNNING, DONE, ERROR, OVERFLOW and ABORTED |
| 28, 2c | Exit, count | low 8 bits of exit store, valid output byte count |
| 30 | Fault | low 32 bits of latest faulting address, including possible speculative fetch/load |
| 34 | Session, read/write | ARM increments once per application launch while held |
| 38 | Runs | number of accepted STARTs since PL reset, modulo 2³² |
| 3c, 40 | Native bases | IMEM and DMEM |
| 44 | Implementation | 0x112 identifies UltraRAM IMEM and DMEM and BRAM output |

1. After configuration or reset, READY holds LEN5. A compatible ARM application can ABORT an active core and wait for READY. It validates the case before writing. CLEAR while held resets previous output length, exit, errors and load flags. Session and run count survive LEN5-local resets.
2. Write the PT_LOAD data and zero tails. Verify every loaded byte in a separate read pass. START requires CLEAR and at least one enabled write into each memory. The ARM is responsible for complete verification. AW and W can arrive separately. A read accepted concurrently with a LOAD write must retire before START. A write half accepted without ownership cannot become a valid RAM write by straddling exit.
3. START releases the core on a clock edge. During RUN the PS can read status or issue ABORT. IMEM, DMEM and log accesses return SLVERR. After an accepted AR, RVALID appears by the third edge counting the handshake edge. Once both write halves are accepted, BVALID appears by the fourth edge including acceptance, even for a simultaneous stalled status read in RUN. Outstanding responses stay stable until ready. These are endpoint bounds, excluding interconnect delays and time waiting for missing beats or an occupied channel.
4. Stores take effect on acceptance. A terminal store, bad authorized store or ABORT stops new grants. The next edge retires the final store acknowledgement, resets the core and publishes sticky READY and DONE. A speculative fetch or load error returns the native exception and only updates the diagnostic address. Check status and exit before interpreting it. Further output at capacity is dropped, the count saturates, and ERROR and OVERFLOW become sticky. The ARM copies exactly count bytes, so stale BRAM tails never enter the report.
5. The PS generic timer bounds polling independently of LEN5. The runner checks the session and expected run count even when DONE precedes the first poll. On timeout it issues ABORT, gives the hardware 100 ms to acknowledge, and records the result before clearing for the next test. Failed recovery or session loss prevents further starts. Remaining cases receive NOT_RUN and the final report records failure. A missing response from a physically unavailable PS bus cannot be recovered by a software polling deadline. Check clock/reset and JTAG readiness before launch.

### Native port timing

The supplied profile enables `LDBUFF_PIPE_DEP_EN`. A disjoint load waits one extra cycle after its dependencies clear before competing for the port. Forwarded loads can complete in parallel. An unaccepted read can lose arbitration to a higher-priority load. Only the accepted tag owns a response. With the option off, the core holds a stalled request until acceptance or cancellation. Both modes retain block replay and drain accepted reads on selective cancellation.

The reference is the SRAM execution contract in `tb/memory/`. A request is accepted on `req && gnt`. Fetch uses the bundle-aligned row, with an exception code per lane. DMEM load and store masks are unshifted 01, 03, 0f or ff. The address supplies the byte offset. The adapter shifts store data and masks into the selected lanes and extracts low-order load bytes for the core. It returns the original tags. A simultaneous store to the same 64-bit word has priority and the load waits for grant, avoiding primitive-specific collision semantics.

| Selected read latency | Edge N | Edge N+1 | Edge N+2 |
|---|---|---|---|
| 1 | accept A, synchronous RAM produces A after this edge | sample A, accept B | sample B |
| 2 | accept A | register A and metadata, accept B | sample A, register B |

Each ready port can accept another independent request every clock. The table assumes a ready consumer. For latency 2 the additional register captures the bank mux output. Stores acknowledge one cycle after acceptance for either setting. Response backpressure freezes the corresponding pipe, including RAM read enable, selection, exceptions and tags. A flush from the fetch cancellation interface invalidates its pipe. The default configuration drains outstanding responses on redirects, including loads, so a load-buffer redirect alone must not discard a response. The adapter honors load cancellation when the core configuration selects it. Local reset invalidates outstanding responses before the next owner runs. Arbitration before acceptance and CPU load-to-use timing are separate from the measured memory latency.

## Benchmark inventory, loading and checks

`firmware/package.py` inventories the vendored suites and emits `manifest.json`, `payload.bin`, `bundle.c` and `images/<benchmark>/{main.elf,main.map,build.log}`. The C tables and deduplicated file bytes link as constants in the ARM ELF. The executable check requires little-endian static RV64IMFD/Zicsr, LP64D, permitted load segments, a file-backed entry at the reset vector and valid vector, BSS, heap and stack layout. It preserves the ELF physical load address, uses the segment file offset for payload and installs data at the native execution address. This performs relocation of initialized data before start, without a LEN5 copy from IMEM. Gaps and BSS do not inflate the payload.

The ARM validates each descriptor, bank, offset, zero tail, stack/heap reservation, entry and payload CRC before any program writes. It rejects overlapping and out-of-bounds records. Each case carries a SHA-256 image identifier. Partial words use read-modify-write. All zero tails, including BSS and the 128 KiB heap and 64 KiB stack reservations, are initialized every time. ROM/RAM link bases come from the map and the repository's `len5-sim.ld` and startup code are reused. The linker is allowed to size each image before the packer compares it with the selected memory capacities. Missing sources, unavailable checks, build failures and oversized images stay visible as UNSUPPORTED records. See the manifest for per-image sizes, shortfalls, flags, timeouts and case inputs. Runnable cases remain enabled.

### CoreMark

One ELF supplies both [standard 2,000-byte seed sets](https://github.com/eembc/coremark#run-rules) using separate runtime records. A single context exercises list, matrix and state. The table gives hexadecimal inputs and expected CRCs.

| Case | Seeds | Seed CRC | List | Matrix | State |
|---|---|---|---|---|---|
| performance | 0, 0, 66 | e9f5 | e714 | 1fd7 | 8e3a |
| validation | 3415, 3415, 66 | 18f2 | e3c1 | 0747 | 8d84 |

Standard runs pass iterations = 0 for upstream automatic calibration. CoreMark checks the CRCs and the minimum ten-second interval. The port also checks the data types and algorithm mask and reports the result from `portable_fini`. The ARM checks the four CRCs again, target result, duration and exit. A functional `SMOKE=1` run forces one iteration. CoreMark prints its expected short-duration warning in that mode. A smoke PASS only confirms the functional checks. It is never a valid score. Selecting `BENCHMARK=coremark` runs both modes.

### Embench

Each vendored program defines one built-in input and verification path. The runner calls its initialization, warmup, benchmark and original `verify_benchmark`. The repository's warmup is 1 and its workload multiplier `CPU_MHZ` is 1. This is the supplied input scale, independent of physical PL frequency. The supplied local scale yields 11 timed repetitions for huffbench and one for each other program. The manifest is built from the source directories plus the expected inventory so missing programs cannot disappear.

| Program | IMEM bytes | DMEM bytes including reservations |
|---|---:|---:|
| aha-mont64 | 9212 | 198144 |
| crc32 | 8572 | 200176 |
| cubic | 28676 | 206032 |
| edn | 10200 | 202944 |
| huffbench | 10680 | 207344 |
| matmult-int | 9064 | 217328 |
| minver | 9812 | 198432 |
| nbody | 9752 | 198800 |
| nettle-aes | 11728 | 209408 |
| nettle-sha256 | 14364 | 198528 |
| nsichneu | 29912 | 198240 |
| picojpeg | 21404 | 201712 |
| qrduino | 19280 | 207952 |
| sglib-combined | 11896 | 207696 |
| slre | 12620 | 198528 |
| st | 9776 | 199808 |
| statemate | 12180 | 198368 |
| ud | 9296 | 201808 |
| wikisort | 14904 | 204640 |

The sizes above are from the default local build. Both CoreMark cases use 27,308 bytes of IMEM and 201,728 bytes of DMEM each. The maximum program is nsichneu and the maximum data footprint is matmult-int. The standard bundle contains 342,368 payload bytes. Only one case occupies PL RAM at a time.

The root benchmark flow skips minver. The unmodified load sequence initially produced NaNs on LEN5 while the same image passed Spike. For this program alone, GCC reserves t6 and [minver.inc](firmware/minver.inc) expands FLW to LW plus FMV.W.X to preserve single-precision bits with RV64D NaN boxing. This changes the measured instruction stream. It leaves the algorithm, inputs and tolerance intact. It does not diagnose or repair the processor.

### Performance boundaries and output

The target uses existing 64-bit `mcycle` and `minstret` CSRs. CoreMark's start/stop hooks and the interval surrounding Embench's `benchmark()` exclude loading, verification, initialization, warmup, console output and collection. The two CSRs are sampled sequentially. The manifest and BEGIN record include nominal MHz and the frequency in Hz derived from the XSA clock once a platform exists. Simulation uses the configured nominal frequency. Divide cycles by that Hz value for seconds. The records carry timed-region cycles and instructions. Whole-program timing is unavailable on the board. Simulator totals include host emulation and must not be used for scoring.

The port writes volatile stores to the existing serial and exit addresses. It appends a final `LEN5 <cycles> <instructions> <iterations> <valid>` line. Both the target's explicit validity and a successful exit are required. The largest smoke capture measured 663 bytes. The 4 KiB buffer has substantial space for score lines and diagnostics. Standard-duration output has yet to be measured.

## UART and verification

Each session starts with `@LEN5 BEGIN`. An `@LEN5 OUTPUT` header gives the ID, index and exact raw byte count. One framing newline follows the bytes. Each `@LEN5 CASE` gives ID, mode, image, readback result, session, run number, validation method, flags, fault address, duration in cycles, instructions, repetitions, exit and status. Unavailable values are marked NA. The ARM prints BENCHMARK and SUITE summaries, a TOTAL for the selected standard inventory, a separate DIAGNOSTIC summary and a FINAL for the entire selection. With `REPEAT=1` the additional sequence is one-iteration CoreMark performance, matmult-int, then the identical CoreMark image. Check that the session is constant and the start count increases once per verified run. Diagnostic results never contribute to the standard totals.

A successful 21+3 session should end with these records.

```text
@LEN5 TOTAL name=standard planned=21 passed=21 failed=0 timeout=0 unsupported=0 not_run=0 status=PASS
@LEN5 DIAGNOSTIC name=repeat planned=3 passed=3 failed=0 timeout=0 unsupported=0 not_run=0 status=PASS
@LEN5 FINAL name=all planned=24 passed=24 failed=0 timeout=0 unsupported=0 not_run=0 status=PASS
```

`arm/uart.py` checks framing, IDs and order, manifest hashes, counters, validation, timestamps in cycles and reconciled totals. It saves `raw.log`, `cases.json` and `summary.json` to the selected software directory under `runs/`. It returns nonzero for FAIL, TIMEOUT, UNSUPPORTED, NOT_RUN, missing/duplicate records, invalid PASS claims or a truncated log. If capture times out, the board can still be running. Check the UART before relaunching.

### Local checks

For full-system simulation, use the same flow file on all three simulation targets. The example creates a smoke profile from the default all-suite selection. Use the software path printed by `config` for the optional offline UART replay.

```bash
make -C fpga test
smoke=$(mktemp "$PWD/build/fpga/smoke.XXXXXXXX")
sed -e 's/^SMOKE=.*/SMOKE=1/' -e 's/^REPEAT=.*/REPEAT=1/' fpga/fpga.config > "$smoke"
make -C fpga FPGA_CONFIG="$smoke" config test-system reference compare
make -j1 check-fetch-mem-if-drain JOBS=1 BUILD_DIR="$PWD/build/fpga/kr260/regression"

sw=/path/printed/by/config/to/all-all-all-s1-r1
python3 -B fpga/arm/uart.py --manifest "$sw/manifest.json" --input "$sw/system.log" --output "$sw/replay"
```

* `test-software` exercises the inventory, malformed and oversized ELF images, compact segments, error injection, large-to-small replacement, timeout recovery, invalid validation and UART replay including a pseudo-terminal. `test-board` runs the board metadata, link and XSDB checks described in the board guide.
* `test-memory` drives the real AXI endpoint and native pins in Verilator with all four pairs of latency 1 and 2, plus a deeper IMEM. It writes and checks the entire loader aperture for each RAM, tests partial writes, channel ordering, backpressure, collisions, resets, handoff, faults and overflow, and compares native traces with and without hostile PS traffic. All five configurations passed locally. Each accepted 96 simultaneous fetch/load/store triples in 96 clocks and returned each read at its selected latency under ready conditions.
* `test-system` connects the portable ARM runner compiled for the host to the AXI pins of the full Verilated design. The same C loop drives all runs, with simulated PS time and no A53 instruction emulation. `reference` replays the same packed images in the repository testbench with TC_SRAM. `compare` checks identities, successful exits and all serial bytes including CSR counts. Use the same configuration, selection and `SMOKE=1` on all three targets. A separate reference tree can be selected with `FPGA_REF`.
* `test-pynq` exercises the portable exports and imports with synthetic archives, a simulated PYNQ overlay and MMIO. For an additional UART replay comparison set `PYNQ_REPLAY` in `fpga.config` to the absolute path of a previous 24-case smoke software directory with simulation results. No board or AMD tools are required. The two PYNQ board flows still require physical board validation, including Linux PS setup and the generated overlay on each board.
* The host builds default to one job, allow up to two and run the matrix sequentially. Set `JOBS` for host compilation and `VIVADO_THREADS` for Vivado in `fpga.config`. Reuse the generated project and model directories for incremental runs.

### Simulation with the DISTRIBUTED FPGA profile

With the 50 MHz settings, one-cycle memories and the FPU input spill bypassed, the full Verilated design passed both one-iteration CoreMark smoke cases, all 19 Embench programs and three diagnostic repeats in one session. All 24 image identities, exits and printf bytes, including the cycle and instruction counts, matched TC_SRAM. The PYNQ driver also passed a replay of that session with simulated MMIO.

With the 100 MHz settings and the input spill enabled, Embench `minver` passed in simulation with 1,891 timed cycles and 972 retired instructions. Neither configuration has been routed or tested on a board with this pipeline placement. The configured frequency alone gives no evidence of timing closure.

### Measured local results with the previous BEFORE pipeline

At nominal 50 MHz, latency 1/1, the host-compiled runner and full Verilated RTL passed 21 selected cases and three diagnostic runs in one session. This included **one-iteration CoreMark smoke cases** and the complete repository Embench workloads. All 24 image identities, exit checks and printf bytes, including CSR measurements, matched successful TC_SRAM executions. Session 1 remained constant as the start counter advanced from 1 through 24. The repeat sequence reproduced the same bytes, cycles and retired counts as the earlier instances. The simulation took 25,736,204 PL clocks including loading, readback and polling. The standard CoreMark images were cross-built but their calibrated runs have not been executed.

| Timed region | Cycles | Retired instructions | Output bytes |
|---|---:|---:|---:|
| CoreMark performance smoke | 459924 | 343473 | 663 |
| CoreMark validation smoke | 463291 | 343262 | 662 |
| matmult-int | 71170 | 63354 | 72 |
| minver with the documented workaround | 1830 | 972 | 66 |

The existing `check-fetch-mem-if-drain` passed. The separate `check-fetch-mem-if` cancellation suite passed 5 of 7 groups. All 100 seeds passed the C++ regression over 1,000,000 cycles with 93,423,213 checks and zero mismatches. Two checks in the existing framework failed. At cycle 7 the Python public-journal replay compared a non-taken lane's raw target with the bundle fall-through target. The mutation audit's literal `lost-error-response` pattern differs in whitespace from the current source. These tests live outside the FPGA target.

## Future work

A later FPGA-only passive monitor could count boundary handshakes, external memory stalls and visible flushes. Internal frontend/backend stalls, issue and execution-unit activity, ROB and reservation-station occupancy, load/store queue pressure, CDB contention and branch mispredictions require validated tool-supported observation of the relevant signals. Mark any inaccessible event unavailable. A memory-port stall cannot identify its internal cause. Count a full queue cycle separately from a request actually blocked by fullness. Define utilization as the sum of active slots divided by the sum of available slots over a specified interval of LEN5 clocks. ARM runtime selection could choose among implemented events. Adding a physical observation point would require a hardware rebuild and timing review. This iteration includes no such monitor.
