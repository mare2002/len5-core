# Full-core recovery audit reproducer

This is a separate, observational integration experiment. It instantiates the
existing `tb_bare` with the **complete production datapath and memory emulator**.
It does not replace the standalone EJU/RAS oracle or feed internal state into it.
The SystemVerilog monitor reads pipeline signals and RAS arrays solely to explain
actual execution. There are no forced signals, synthetic confirmations, injected
exceptions, or RTL recovery changes.

From the repository root:

```sh
source private/init.sh
python3 tb/frontend/early_jump_unit/recovery/run.py --width 2
python3 tb/frontend/early_jump_unit/recovery/run.py --width 4
```

If Conda activation is unavailable in a noninteractive shell, first source your
Conda `etc/profile.d/conda.sh`. Required tools are the existing FuseSoC, Verilator,
C++ compiler and `riscv64-unknown-elf-{gcc,objcopy,objdump,nm}`.

Each command creates an isolated directory under build/early-jump/recovery/
and copies the RTL and testbench dependencies. The runner overrides the fetch
width and the fixture's boot PC and instruction-memory base. It records the
overrides and verifies that production RTL stayed unchanged during the run.
Each Verilator build uses one C++ compilation job.

The firmware contains real RV64 instructions, no compressed encodings:

- `exception_call.S`: committed older call; long DIVU; dependent misaligned LD;
  younger JAL x1; trap-handler RET exposing the stale predicted link.
- `exception_return.S`: committed older call; changed x1; long DIVU; dependent
  faulting LD; younger mispredicted canonical RET exposing a squashed confirmed pop.
- `empty_return.S`: no calls, canonical RET with empty RAS; actual BU recovery,
  correct target issue and architectural register-write enable at the destination.

WFI parks the wrong-path issue stream; it does not produce the exception. Gaps are
filled with valid NOPs so incidental prefetch does not introduce unrelated illegal
instruction exceptions. The trap RET is an intentional prediction witness, not
an MRET implementation or an operating-system exception handler.

`exercise.py --root <capture-directory>` reuses a compiled full-core binary for new
firmware experiments, creating a new `experiments/cases-*` directory each time.
It saves exact assembly, ELF, disassembly, memory image, `cycles.csv`, `waves.fst`,
logs and `result.json`. The report records execution, retirement, and exception ordering, ROB residency, and the surviving return link. `latest-experiment.txt` points to the latest run.
The simulator records 300 cycles including ten reset cycles per firmware.

CSV `pre` records sample immediately before the consuming rising edge. A state
update at cycle c appears in the next pre-edge row c+1. `post_previous` rows are
falling-edge observations at the start of the next numbered driver cycle. The RAS fields carry visible speculative and confirmed tops. The p_valid and
c_valid fields qualify p0 and c0, respectively.
All numeric CSV fields are hexadecimal. Qualify PC/data fields with their valid
signals; inactive branch-target/misprediction wires are not execution events.

Exit zero means all three instruction-level witnesses passed. The exception
witnesses require the younger CFI to execute and remain speculative until the
older load faults. The checked state is the visible speculative top and the
ordered confirmed top. The push witness also requires the handler's RET to
predict and resolve to the older surviving link. The monitor checks for
unexpected register-write PCs after the older fault in both witnesses.
`--firmware-root` reuses an existing fixture directory containing the three
firmware ELF and HEX pairs and their disassemblies.

The original mismatch traces are recorded in the [architecture
audit](../ARCHITECTURE_AUDIT.md#e-full-core-execution-follow-up)
for limitations, secondary observations, EQ07 and N=2/N=4 results.
