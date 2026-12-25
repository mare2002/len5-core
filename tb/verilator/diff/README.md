# LEN5 / Spike differential verification

This optional C++ checker runs the real LEN5 Verilator model against Spike,
tracks accepted instructions through the pipeline, and optionally writes an annotated FST.
Normal simulation and the existing execution trace remain available without linking
Spike. The FS/fcsr support described below is implemented in the processor RTL
and therefore also applies to ordinary simulation.

The supported instruction scope is **RV64IMFD, WFI and CSR operations on mstatus, fcsr,
frm, fflags, mtvec, mscratch, mepc, mcause and mtval**, in machine mode with the legacy or TC_SRAM memory backend. This is
limited to ordinary instruction execution: traps/interrupts, other CSRs,
fences, atomics, compressed instructions, MMIO reads and self-modifying code
terminate with an explicit unsupported result. See the limitations below.

The checker reads the configured serial/exit addresses and SRAM bounds from RTL
metadata. TC_SRAM writes are observed at their rising-edge acceptance; legacy
writes retain falling-edge observation. Use byte-addressed `.hex` firmware for
checked runs. Spike's sparse reference does not assign values to untouched SRAM
bytes, so architectural reads of uninitialized SRAM remain outside the checked
scope. See [memory backend integration](../../../tb/memory/tc_sram/MEMORY_BACKEND_INTEGRATION.md)
for backend selection, measurements, and the executed verification matrix.

## Build and run

Requirements: C++17 compiler, Python 3, FuseSoC/Edalize, zlib development headers,
Verilator **5.040**, and a RISC-V cross compiler for your programs. Waveform
merging uses the C++ FST API bundled with Verilator and needs no conversion program.

Spike is pinned to v1.1.0, commit
`530af85d83781a3dae31a4ace84a573ec255fefa`. Its sources are imported locally into
`sw/vendor/riscv-isa-sim` and ignored by Git, with the same `.vendor.hjson` / `.lock.hjson` convention
as `riscv-opcodes`; the vendoring lock identifies the imported revision. Installed
Spike executables alone are insufficient: the adapter links matching static
libraries with `--enable-commitlog`. Normal builds never download source. Verilator
5.046 removed the XML interface used to derive field layouts, so the optional
build currently requires 5.040 explicitly.

From the repository root:

```sh
# On a fresh checkout, import the pinned Spike sources once.
make vendor-update-spike

# Build the RTL checker; automatically build local Spike libraries if needed.
# Set these paths if the corresponding tools are not on PATH.
make verilator-build-debug VERILATOR=/path/to/verilator-5.040/bin/verilator \
    FUSESOC=/path/to/fusesoc JOBS=4

# Build your existing application, using the normal software build flow.
make app PROJECT=load_store

# Run it with checking and no waveforms.
make verilator-sim-debug DUMP_WAVES=false \
    FIRMWARE=build/main.hex MAX_CYCLES=20000

# Enable annotated waveforms for the same run.
make verilator-sim-debug DUMP_WAVES=true \
    FIRMWARE=build/main.hex MAX_CYCLES=20000
make verilator-waves-debug

# Debug counterparts of the existing benchmark entry points.
make run-debug BENCHMARK=crc32 DUMP_WAVES=false
make run-benchmarks-debug DUMP_WAVES=true -j4

# Remove all other build outputs, retaining the compiled Spike libraries.
make clean-keep-spike
```

The original `verilator-build`, `verilator-sim`, `verilator-opt`, `run` and
`run-benchmarks` targets run ordinary simulation. Their `-debug` counterparts
ensure the checker and Spike libraries and run differential verification.
`verilator-waves-debug` opens the annotated waveform. `VERIFICATION` is no longer
used to select the model. `make check` keeps its original program/RTL checks.
Both `verilator-sim` variants default to `DUMP_WAVES=true` and `DUMP_TRACE=true`;
optimized and benchmark runs default to both disabled. Explicit settings override
these defaults. Normal models live in `BUILD_DIR/normal`; debug models live in
`DEBUG_BUILD_DIR`, which defaults to `BUILD_DIR/debug`. The other defaults are
`SPIKE_SRC=sw/vendor/riscv-isa-sim` and `SPIKE_BUILD=BUILD_DIR/spike-build`.
These variables select other locations; an external
Spike Git checkout must have the pinned HEAD, while a copied vendor directory
needs its adjacent lock file. On the tested workstation the tool paths are
`../tool/verilator/5.040/bin/verilator` and
`/home/markospremic/miniconda3/envs/core-len5/bin/fusesoc`; source `private/init.sh`
in a shell with Conda initialized to add the local tools to PATH.

Make invokes FuseSoC directly to build and run the ordinary `sim` target and the
checked `sim-diff` target in `len5.core`. Make file-target rules create directories,
lock files, selection records and build stamps. Unchanged builds reuse the stamp;
source and configuration changes invoke FuseSoC/Edalize again. A target-specific
shell holds the process lock during compilation. Spike retains
its separate content and compiler fingerprint cache, including backdated source
changes. Build locks serialize concurrent builds in each directory. Outputs stay under `build/`, outside the source
tree; deleting that build directory requires a new compile, never a new download.
`make clean-keep-spike` removes its other contents, including hidden build stamps,
RTL executables, firmware, logs and waveforms. It retains the entire `SPIKE_BUILD`
directory, including archives, object files and the cache/configuration metadata.
The next verification run rebuilds the RTL model and reuses the Spike libraries.
`make clean` and `make clean-sim` retain their full-clean behavior.

FuseSoC and compiler diagnostics are printed directly; use shell redirection to
save a build log. Spike builds show `Building Spike reference libraries...` and
`Spike reference library build complete.` only when compilation is required.
Spike compiler diagnostics stay in `SPIKE_BUILD/bootstrap.log`.
Build failures propagate to Make. Set `VERBOSE=true` to enable
FuseSoC's verbose output. `DUMP_WAVES` controls waveform files and
`LOG_LEVEL` controls simulation logging independently.

Vendoring is an explicit maintenance operation, separate from building:

```sh
make vendor-update-spike
# Equivalent: python3 rtl/vendor/x-heep/util/vendor.py -U sw/vendor/riscv-isa-sim.vendor.hjson
```

This operation accesses upstream. The descriptor remains pinned to v1.1.0;
changing that revision also requires updating and testing the C++ adapter.

The bootstrap builds libraries only. If `dtc` is absent, it deliberately disables
the unused device-tree generator with `DTC=false`; this does **not** produce a
working Spike CLI/DTB environment. It also supplies `-include cstdint` for old
Spike headers with recent GCC. Ordinary `make verilator-build` has none of these
dependencies.

Python compiles only Spike; the remaining Python helper generates metadata.
RTL elaboration, C++ compilation, linking and simulation are owned by FuseSoC:

* `bootstrap_spike.py`: validate local pinned sources, configure only when needed,
  and cache the four Spike reference libraries. It does not clone or download.
* `makefile`: own directories, locks and build stamps, and invoke FuseSoC directly
  when sources or the selected configuration change.
* `scripts/sim/config-args.sh`: render explicitly selected overrides as FuseSoC or
  Verilator parameters, without selecting hardware defaults or running builds.
* `scripts/sim/prepare-diff.sh`: FuseSoC pre-build hook that supplies Spike include
  paths/libraries and generates the checker metadata before Edalize builds the model.
* `layout.py`: generate `diff_layout.hh` from Verilator XML, including packed-field
  offsets, widths, enum encodings and configuration constants for read-only VPI.
* `util/clean-build.py`: remove build outputs while preserving the configured
  Spike cache, including custom nested cache paths. Directory symlinks are
  removed without deleting their external targets.

Additional checker settings can be passed through the existing Make target:

```sh
make verilator-sim-debug DUMP_WAVES=true MAX_CYCLES=20000 \
    FIRMWARE=/absolute/path/program.hex \
    DEBUG_ARGS="--diff-recovery=10000 --diff-progress=10000 --diff-output=logs/diff"
```

FuseSoC's `sim-diff` target supplies `--diff` independently of `DUMP_WAVES`.
The original targets select ordinary simulation. `run_dir` directs each checked
simulation's artifacts to its own directory while sharing the compiled model.
`--diff-fault operand|cdb|register|store` corrupts one **checker observation** for
testing; it does not modify RTL state. Status 0 means checked execution reached
the existing testbench's normal exit; 1 means a confirmed discrepancy/timeout;
2 means unsupported configuration, reference behavior or output failure. The
checker API reserves 3 for an unfinished check. FuseSoC reports any nonzero simulator
status as a failed run; the precise checker result remains in `report.json`.
A checker pass is not a separate
interpretation of the program's exit byte.

## Basic-block publication

Use the same Verilator 5.040 and Spike installation for all configurations.
The following command builds W4 models with two ALUs, four ALU issue lanes
and SRAM latency one. It runs the Phase 1 archive, conventional commitment
in the working tree, and block commitment with merging off, backward and
forward. Add `2` after `--latencies 1` for the second memory latency.

```sh
python3 scripts/sim/compare-blocks.py --diff --latencies 1 --jobs 2 \
    --output build/phase2-stock-diff

# Reuse the models for mixed execution, rename, three apps and ten dependency seeds.
python3 scripts/sim/compare-blocks.py --diff --reuse --directed --latencies 1 \
    --output build/phase2-stock-diff

# Check another byte-addressed image with the same block models.
python3 scripts/sim/compare-blocks.py --diff --reuse --latencies 1 \
    --modes off backward forward --image build/main.hex \
    --output build/phase2-stock-diff
```

The checked suite runs eight independent loads and the six Embench images
`nsichneu`, `statemate`, `matmult-int`, `aha-mont64`, `crc32` and `st`.
It uses the project's `SPIKE_CHECK` compile switch described below.
The `--directed` suite adds `multiple_exec_integration`, `phase1_renaming`,
`load_store`, `shift`, `hello_world` and seeds 0 through 9. Together the
two suites exercise 22 images per configuration.
For timing measurements, omit `--diff` and use the same output directory
with `--reuse`. This additionally runs the stock images with timing output.
The script fails if any image fails. Each model records `diff-summary.json`
and `diff/<image>/logs/diff/report.json` separately from ordinary timing runs.
After the ordinary runs, use `--report` in place of `--reuse` to check
firmware hashes and instruction counts and generate `comparison.csv`.
Use `--diff --report` to do the same for the Spike runs. The stock timing
images compare the kernel's instruction count because formatting different
cycle values can change the total instruction count at EXIT.
Use `--reuse` only for unchanged RTL and configuration.
Firmware that deliberately traps, such as `tb/expipe/phase2_blocks.S`,
uses the separate self-checking path without `--diff`.

With `BB_COMMIT_EN=1`, a simulation-only instruction queue in
`rtl/expipe/commit-unit/bb_trace.svh` retains the PC, encoding, destination
and registered result of each accepted instruction. It pairs completion
with exactly one unfinished producer before a ROB tag can be reused.
Redirects discard the killed suffix, merges reassign its surviving ownership,
and a restart discards the speculative attempt before precise replay.

At publication every instruction in the group advances Spike in program order,
including intermediate writes to the same destination. Each record checks
the PC, encoding, write enable, destination bank and index, result and
exception. The next instruction supplies the deferred next-PC check. After
the entire group, one checkpoint compares all confirmed integer and FP
values and supported CSRs. Serial instructions and precise replay use the
individual retirement outputs. Checkpoint and instruction counts can differ.

The checker queues published stores for comparison against actual ordered
external writes. Precise stores have the reverse timing and must already
have an observed external write when they retire. The checker also tracks
response tags and rejects duplicate, missing or faulting writes. The first
EXIT observation fixes performance measurements. During the testbench's
subsequent grace period, WFI can fall through into more code, so all
additional retirements are checked and store responses must drain before
the testbench closes. The Spike commit count can exceed the performance
counter's retirement count.

Block checking observes publication and memory effects. The conventional
pipeline's speculative per-operand diagnostics described below require
`BB_COMMIT_EN=0`. For block runs `--diff-fault register` and
`--diff-fault cdb` corrupt a published result, and `--diff-fault store`
misclassifies the first external write.

## Conventional retirement and verification coverage

Spike advances an independent architectural stream. Accepted fetches acquire
sequence numbers that follow them through dispatch, execution and retirement.
The checker queues the ROB tag at each accepted transfer to the commit spill.
Retirement must match both the queued tag and the next Spike record. A squash
releases the remaining tags. The checker samples the actual destination and
write enable from the retirement outputs. The FP selector identifies the bank
only for enabled writes, so an integer x0 write fails and an f0 write is checked.

The monitor captures the actual instruction word from each accepted
`comm_instr_o` lane. A simulation-only array in commit holds these words by
ROB tag for the retirement trace and injected execution faults. The retirement
check compares `retire_instr` against Spike, reads the PC and destination
from the commit datapath and uses `retire_except` to distinguish exceptions
from branch redirects and floating-point flags.

Zero-mask CSRRS, CSRRC, CSRRSI and CSRRCI feed the CSR read port into
the ALU. The checker compares each accepted lane's first ALU operand at
dispatch and execution with Spike's pre-instruction CSR value. CSR operations
that update state use the serial operand path.

After the edge, the checker reads the confirmed mapping for each integer and
FP register. All mappings start invalid and x0 stays unmapped. Reset leaves
physical register data untouched. An invalid mapping returns zero without a
physical register read. A valid mapping selects its physical register,
including P0.

The deferred next-PC check uses the following committed instruction. Tentative
errors become confirmed at commit or an irreversible write. FST annotations
retain both timestamps.

Stores have separate authorization and external-completion lifetimes. Ordered
ROB clearance requires older loads to complete via the registered CDB.
At each external write, the checker independently checks store authorization
and ordering against observed addresses and byte masks. Unknown older addresses
block a write. Overlapping older loads must have captured their values and
overlapping older stores must have written.

The integration suite counts the ALUs, multipliers, dividers and FP units in
the elaborated hierarchy and compares them with each requested configuration.

Run `make check-multiple-exec-integration INTEGRATION_CASES=rename` to exercise
four issue lanes, two ALUs, 72 physical names, one RAS checkpoint and eight-cycle
data memory. This case requires overlapping loads, a pending divide at flush and
a squashed load response arriving on a later cycle. It runs the precise fault
program separately because Spike checking stops at a trap.

For randomized checks, the following command also runs seeds 0 through 9.
Each seed generates 400 instruction groups using a small register pool,
initialized memory, mixed RV64IMFD data dependencies and forward branches.
Assembly and per-program results stay in `build/multiple-exec-integration/`.

```sh
python3 scripts/sim/check-multiple-exec-integration.py --simulate --cases rename --rename-seeds 10
```

The generated artifacts are `logs/diff/report.json`,
`annotated.fst`, `annotated.gtkw`, `fields.json` and an event spool; the original
`logs/waves.fst` is preserved. With waves disabled, only `logs/diff/report.json`
is produced by the checker; comparison journaling and FST merging are skipped.
Stale waveform artifacts are removed when reusing a directory without waves.

Application verification outputs live under `build/sim-common/logs/`. Verified
benchmark outputs live under `build/<suite>_debug/run/<benchmark>/logs/`, separately
for each parallel run; their console logs live under
`build/<suite>_debug/logs/sim/<benchmark>.log`. `SIM_RUN_DIR` overrides the working
directory for a direct simulation. `DEBUG_SUITE_DIR` overrides the debug suite
output root for both firmware and simulation artifacts. Debug benchmarks build
their own firmware under `build/<suite>_debug/run/<benchmark>/` (for Embench,
`build/embench_debug/run/<benchmark>/`) with `-DSPIKE_CHECK` automatically appended
to any supplied `CDEFS`.
`DEBUG_ARGS` supplies additional
checker options, such as `--diff-recovery 20000` or `--diff-fault cdb`.

`DUMP_TRACE=true` enables the existing committed-instruction text log, independently
of checking and waveforms. Each entry contains the logger timestamp, core ID,
instruction PC and encoding, followed by a line containing the destination-register
value when an integer register is written. The timestamp marks the retirement
edge. The logger also checks the expected ROB index, including at redirects.
For verified applications the file is `build/sim-common/logs/sim-trace.log`;
for verified benchmarks it is `build/<suite>_debug/run/<benchmark>/logs/sim-trace.log`.
Ordinary FuseSoC runs retain the `build/sim-common/sim-trace.log` link.
`verilator-sim` defaults to tracing enabled, while optimized/benchmark runs default
to tracing disabled. An explicit `DUMP_TRACE=true/false` overrides either default.

Verification failures and unsupported exits propagate as failing Make targets.

## FS and fcsr

`mstatus.FS` resets to Off (`00`). Software can enable it with `csrs mstatus,t0`
where `t0=0x6000`, as the existing `__riscv_flen` startup already does. The RTL
stores only Off and Dirty (`11`); writes of Initial/Clean map to Dirty, as allowed
by the [privileged specification](https://docs.riscv.org/reference/isa/v20260120/priv/machine.html).
`mstatus.SD` reflects Dirty. There is no instruction-driven FS state machine.
The checker currently accepts software using Off/Dirty; writing Initial/Clean
returns unsupported because the pinned Spike retains those states.

`fcsr` is writable state with `frm` and `fflags` aliases. Committed FP exception
flags accumulate even for instructions with source f0. Static instruction rounding
modes override `frm`; dynamic rounding uses `frm`. FS=Off rejects FP arithmetic,
moves, loads/stores and FP CSR accesses through the illegal-instruction path.
The CSR source-register decode and the ready indication for decoded exceptions
have also been corrected. These are functional RTL fixes requested with FS support.

The checker compares actual `mstatus` and `fcsr` at complete architectural
checkpoints, alongside integer and floating-point registers and the previously supported CSRs.
It does not mask FS or SD differences and does not force Spike's FS to Dirty.
Both models execute the firmware's initialization sequence. The initial `fcsr`
value is checked without writing it through Spike's FS-sensitive write hook.
Reference lookahead stops at an unsupported instruction while older instructions
continue to be checked. WFI itself is checked as a hint.

F/D checking includes arithmetic, fused operations (all three operands), conversions,
comparisons, classification, moves and loads/stores. Source and destination register
banks are decoded independently; f0 is writable. Results and all 32 floating-point
registers are compared as raw bits, including NaN boxing. Existing fcsr checkpoints
check accrued exception flags and rounding-mode state. The checker reports RTL
mismatches without normalizing them to Spike's results. In particular, the current
RTL's FLW zero extension differs from the NaN boxing required with D enabled.

For Embench, `run-debug` and `run-benchmarks-debug` automatically append
`-DSPIKE_CHECK` to omit `mcycle`/`minstret` measurements and keep their firmware
separate from ordinary benchmarks. No explicit `CDEFS` setting is needed:

```sh
make run-debug BENCHMARK=crc32 DUMP_WAVES=false
```

This option leaves the standard FS/fcsr startup enabled and preserves the benchmark's
result check. It omits software timing output; the RTL testbench still prints its
execution statistics.

## Validation

Validation results are recorded in `VALIDATION.md`. Existing applications and
benchmark runs continue to use the same C++ checker.

See [performance measurements and profiling](PERFORMANCE.md) for the measured
bottlenecks, optimization results, and reproducible benchmark commands.

See [actual results and known failures](VALIDATION.md) for the latest FS/fcsr
validation and historical results. Unsupported trap behavior is not counted
as verified execution.

### Fixed result channels

The [CDB regression](../../../doc/cdb.md) uses the same differential
checker for each topology. The conventional monitor takes the intersection
of each station's valid and ready vectors, then reads every selected
payload and entry index using the XML stride for that local output.
No priority or channel order is inferred from the ROB tag. In block mode
the simulation ledger applies each live registered result to its original
instruction before publication. This preserves intermediate values even
when the physical name has a newer producer.
