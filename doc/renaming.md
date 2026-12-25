# LEN5 register renaming and in-order retirement

This page describes the default ordered configuration. See [basic-block retirement](block_commit.md) for the optional group policy and precise replay.

The backend issues an in-order prefix to the existing reservation stations.
Execution and the [configured result channels](cdb.md) can finish instructions
out of order. Architectural retirement consumes at most one instruction each cycle,
in program order. The ROB owns a tag until the corresponding architectural
effect or squash, including time spent in the commit pipeline.

## Configuration

| Parameter | Default | Meaning |
| --- | ---: | --- |
| `PHYS_REGS` | 128 | Unified integer and FP names. The minimum is 64, leaving one spare after all 63 writable registers have mappings. Non-power-of-two sizes are supported. |
| `CHECKPOINT_DEPTH` | 8 | Positive number of outstanding RAS actions when the RAS is enabled. |
| `ROB_DEPTH` | 32 | Power of two strictly greater than `ISSUE_WIDTH`. |
| `ISSUE_WIDTH` | 1 | Power-of-two issue prefix width, denoted by W below. |
| `COMMIT_SPILL_SKIP` | 1 | Bypass the optional ROB-to-CU spill cell. Each CDB input register remains present. |

Set these through the usual make overrides. Physical execution unit counts
(`ALU_NUM_UNITS`, `MULT_NUM_UNITS`, `DIV_NUM_UNITS`, `FPU_NUM_UNITS`) remain
independent of W and of the per-category dispatch widths. For example,

```sh
make verilator-build ISSUE_WIDTH=4 ALU_NUM_UNITS=2 ALU_ISSUE_WIDTH=4 PHYS_REGS=72 CHECKPOINT_DEPTH=1
```

## Issue and operands

* `backend.sv` connects `rename_map`, `physical_reg_status` and
  `physical_reg_file` outside commit. Each speculative and confirmed map
  entry holds a valid bit and a physical index. Reset invalidates both maps
  and frees every physical register, including p0. Decode suppresses writes
  to x0, so it stays unmapped. The FP namespace makes f0 writable.
* The unbanked file has 3W combinational XLEN read ports and W synchronous
  write ports. Each active CDB drives one write port. PRF data
  has no reset. For an unmapped source, `operand_forwarding` supplies a ready
  zero even if the unused physical index selects stale data or a producer
  matching the live or registered CDB.
* `issue_stage` combines queue legality, execution acceptance and the ROB,
  checkpoint and physical-name grants. Its accepted prefix drives the ROB,
  checkpoints and rename allocation together. Each lane ranks its destination
  among older destination requests. Only accepted writers consume names. A lane
  lacking a required resource holds the entire suffix, including younger
  instructions with no destination. A nonwriter at the head can still issue
  with no free names.
* For W = 1 the allocator uses one priority encoder. For wider issue, two
  independent `prio_enc_multi` instances select W/2 names each from opposite
  ends of the FREE entries. Both sides remove one name per rank and share
  the same rank validity. Interleaving low and high results with a crossing
  check handles odd numbers of free entries. A meeting name goes to the low
  side. The longest mask chain uses W/2 selections. No free bitmap is stored.
* `rename_map` reads the speculative map before the edge. The issue queue
  identifies the youngest older writer of each source in the bundle.
  `issue_dependencies` substitutes that granted writer's pending ROB tag,
  including for store data. This takes priority over an unmapped source's
  zero when the first write and a dependent read issue together.
  The youngest accepted write to each architectural register wins the
  speculative map update.
* A ready operand is captured as a value. A pending operand waits on its own
  producer's ROB tag. `operand_forwarding` checks both the live broadcast and
  the previous cycle's authorized writeback when dispatching. Existing
  reservation stations continue to snoop the live CDB. LUI uses the existing
  ALU to add its immediate to zero so its result follows the same write path.

For example, consider `addi x5,x5,1`, `addi x5,x5,2`, then `sd x5,0(x6)`.
The first add reads the old x5. The second waits on the first add and the store
waits on the second. Both adds own distinct physical names. If only the first
add issues, the next cycle's speculative map already selects its name. A
younger overwrite cannot change an older captured operand or producer tag.

## Completion and retirement

| Time | Event |
| --- | --- |
| Cycle N | Each channel can independently broadcast one result. The ROB looks up the live, unfinished tag and returns its physical name and destination permission. |
| Closing edge of N | `commit_stage` captures validity, tag, value, flags, exception metadata, name and write permission. A bubble clears validity. Recovery cancels the transfer. |
| Cycle N+1 | The registered result supplies completion independently of write permission. A matching PENDING owner enables the PRF write. The oldest unsubmitted entry can transfer with this registered metadata even before the array update. The input can simultaneously accept another result. |
| Closing edge of N+1 | The ROB records completion and exceptions even if commit stalled. An authorized write updates data and status together. The next issue lookup can read the value from the PRF. |
| Retirement | The CU's successful effect confirms the new mapping, releases the previous confirmed mapping if valid and invalidates the ROB head. A trap discards the instruction. |

Each physical register FSM has a pending bit and a shared payload. While
pending, the payload holds the complete producer tag. Otherwise its low
two bits encode FREE (00), READY (01) or CONFIRMED (11). The payload has
at least two bits even for a two-slot ROB. A name is used if the pending
bit or payload bit zero is set. Reset puts every name in FREE.
Allocation moves FREE to PENDING, where only a matching producer can write.
Writeback moves PENDING to READY. Retirement moves READY to CONFIRMED.
The first write to a register displaces nothing. Later writes free its
previous confirmed name on retirement. A serialized CSR writes and retires
on the same edge, moving directly from PENDING to CONFIRMED. Released names
become available in the following cycle.

### ROB storage

`issue_stage` derives the retirement class from the queued instruction type
and execution controls. Each accepted lane sends the full PC, the five-bit
destination and the class to `rob.sv`. The issue queue keeps its existing
format. The PC array in `commit_stage` uses the ROB allocation enables and
the transfer cursor in ordered mode. In block mode the same array holds
replay PCs. The default 32-slot ROB with 128 physical registers uses these fields.

| Field | Bits per slot |
| --- | ---: |
| Full instruction PC | 64 |
| Architectural destination, FP namespace and write permission | 5 + 1 + 1 |
| Physical destination | 7 |
| Retirement class | 4 |
| Valid and complete | 1 + 1 |
| Exception or redirect indicator and shared payload | 1 + 5 |
| **Total** | **90** |

The array uses 2,880 bits, down from 3,776 with a full instruction and
separate flags and cause in each slot. The physical index width scales with
`$clog2(PHYS_REGS)`. These counts exclude pointers, commit pipeline
registers and the single 32-bit serialized instruction register described
below. Including that register gives a net saving of 864 bits before
counting the narrower commit pipeline. The logger and Spike use a
simulation-only copy of the instruction words indexed by ROB tag.

The registered completion supplies the same six bits to the array and to the
oldest-entry bypass. A clear indicator selects FP flags. A set indicator
selects a cause. `commit_decoder` preserves the branch or jump class for
`E_MISPREDICTION` and selects trap handling for other causes. This distinction
matters when the flags equal `0x18`, the numeric value of a misprediction.
Only the indicator is needed to block younger stores in the spill cell.

The tail advances by the accepted count. Only completed instructions can
transfer to the commit pipeline. A valid transfer therefore needs no further
ready bit in its payload. The retirement tag comes from the ROB head, which
retains ownership through stalls until the architectural effect or squash.

The transfer cursor can lead retirement by one instruction in the commit
register and at most two more in the optional spill cell. With four or more
ROB slots it cannot lap a live head. Only a two-entry ROB with the spill
enabled needs a wrap flag. When both entries have transferred, this flag
blocks another transfer and store authorization until retirement or flush.
The optional spill and `commit_cu` can stall independently of the CDB
register. Branches and stores still complete over the CDB.

### Serialized instructions

Only the lane-zero special grant arrives complete at allocation.
`commit_stage` saves its instruction word and source operand on acceptance.
`issue_cu` then stalls younger issue while older entries drain. An older
redirect squashes the special entry. Its saved word has no independent
validity and the next accepted special instruction overwrites it.

For an illegal instruction, the trap writes the retained PC to `mepc` and
flushes the ROB. The next cycle writes `mcause`. The following cycle writes
the zero-extended saved instruction to `mtval`. The first flush must leave
this word intact. All illegal encodings and runtime legality failures are
detected at issue. Execution faults that need an address use the separate
fault register described below. All supported traps are synchronous and
redirect to `mtvec.BASE` even in vectored mode. This keeps the target
independent of any old flags in the flushed array. MRET uses `mepc`.

CSR instructions use the same saved word for the address, operation and
source index or immediate. The old CSR value uses port zero on retirement, when
there can be no other pending broadcast. A single destination enable and
the integer/FP class select the confirmed map entry. FP operations that
accrue flags use the same retirement state for either destination class.
Stores retain the existing precise write permission rule. The store must be
the oldest entry awaiting transfer and the spill and CU must be clear of older
faults or redirects. Load address arbitration, disambiguation, forwarding,
independent reads and the execution pipelines are unchanged.

## Recovery and tag lifetime

Branch execution redirects fetch and stops younger issue. Older instructions
keep completing and retiring. The backend squash occurs when the redirecting
instruction reaches the retirement head. At that point every older mapping is
confirmed. The speculative map reloads both validity and physical indices
from the confirmed map with a same-edge override for a retiring jump's link.
A trap confirms no destination. Squashing the only write to a previously
unmapped register restores its zero value without touching the PRF.

Each FSM handles a flush locally. PENDING entries discard writeback and
become FREE. READY entries become FREE unless the retiring jump confirms
its link on that edge. CONFIRMED entries survive unless displaced by that
link. This also reclaims intermediate WAW versions that disappeared from
the speculative map. Assertions check that the CONFIRMED states match the
confirmed map exactly. The union of confirmed names and live ROB writers
must equal the set of used names without duplicates. Every speculative
mapping must be in use.

`branch_checkpoints` stores post-action RAS checkpoints by live ROB tag until
retirement or flush. A matching valid tag implies an action. A full table
holds the first unserved action and its suffix. The history ring uses the
resolved pointer for a branch redirect and the confirmed pointer for an
exception. Commit tracks the resolved and confirmed RAS tops and the safe
control-flow frontier.
Exception recovery cannot coincide with branch or jump retirement, so it
reads the registered confirmed pointer and top directly. A retiring jump
still advances the safe frontier on its own restart edge. The training
queue remains optional. Overflow drops excess training requests
without blocking execution or recovery.

The oldest outstanding CDB fault owns one address register, selected by
unsigned circular distance from the retirement head. A misaligned jump sends
the bad target and suppresses its link write. A fetch fault with no matching
broadcast uses its supplied PC. The address survives the first flush through
the trap CSR writes.

Flush cancels both CDB input and registered output, execution work and queued
grants. The divider clears its operation and metadata. With
`LOAD_BUFFER_DRAIN_ON_FLUSH=1`, a killed read retains its load-buffer slot
until its response drains. With draining disabled the memory interface must
cancel flushed requests. This contract prevents a pre-flush operation from
broadcasting a recycled tag. The status owner check alone cannot distinguish
two operations with identical reused indices. An execution unit that cannot
cancel work must drain or distinguish old responses before publishing results.

## Verification and measurement

```sh
make check-renaming
ISSUE_WIDTHS=8 PHYS_REGS=64 bash tb/expipe/check-physical-reg.sh
make check-branch-predictor-foundation
make check-lsu check-div-metadata
python3 scripts/sim/check-multiple-exec-config.py --cases all
make check-multiple-exec-integration INTEGRATION_CASES=rename
python3 scripts/sim/check-multiple-exec-integration.py --simulate --cases rename --rename-seeds 10 --build-timeout 1800
python3 scripts/sim/compare-renaming.py
```

The [Spike checker](../tb/verilator/diff/README.md) verifies retirement order
and reads the confirmed mapping after the edge. It reads physical data only
for valid mappings and reports zero for the rest. The pressure case uses
four lanes, two ALUs, 72 names, one checkpoint and delayed memory.
Its self-checking trap program verifies four load/store faults, a
misaligned indirect jump, an illegal opcode behind a divide and a write to
a read-only CSR separately from Spike. The comparison script builds
isolated copies under `build/`, shares identical firmware between models and
records cycle, memory, CDB, recovery and allocation metrics in `summary.json`.
It runs both ordinary Embench images and the repository's `SPIKE_CHECK`
configuration, which avoids printing cycle-dependent counters. It requires the
starting revision in the local Git object database and the usual Verilator
and firmware toolchains.
