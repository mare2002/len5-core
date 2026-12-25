# LEN5 basic-block retirement

LEN5 issues in order and executes out of order. With block retirement enabled,
a successful result can release its ROB slot before retirement. Only the
oldest eligible group can change architectural state. The same commit unit
can retire one instruction at a time using [ordered retirement](renaming.md).

## Configuration

| Make parameter | Default | Meaning |
| --- | ---: | --- |
| `BB_COMMIT_EN` | 0 | Enable the block table, sparse ROB allocation, selective recovery and ordered replay |
| `BB_MERGE_MODE` | 0 | 0 OFF, 1 BACKWARD, 2 FORWARD. The effective value is always 0 in an ordered build |
| `BB_DEPTH` | 8 | Number of simultaneously resident groups, also the maximum number of originals in one group |
| `BB_MAX_INSTR` | 8 | Maximum instructions per original block |
| `BB_MAX_STORES` | 1 | Store limit per original, also bounded by store-buffer depth |
| `BU_EX_RR_ARBITER` | 0 | 0 fixed priority, 1 round robin at branch execution |
| `BU_CDB_RR_ARBITER` | 0 | Independent local selection at branch result handoff |
| `PHYS_REGS` | 128 | Shared integer and FP name space, 3W read and W provisioned write ports |
| `ROB_DEPTH` | 32 | Physical instruction slots in all modes |
| `CHECKPOINT_DEPTH` | 8 | Independent RAS checkpoint slots for ordered retirement and replay |
| `LEN5_CSR_HPMCOUNTERS_EN` | 0 | Optional jump, branch, load and store counters. Cycle and instruction counters remain active. |

The Make and FuseSoC parameters flow through the testbench configuration
into `len5_config_pkg::build_config`. The bound on outstanding control flow
also accounts for multiple original blocks per table slot. A W4 build with
two physical ALUs and four ALU dispatch positions can be selected with

```sh
make verilator-build LEN5_MULTIPLE_ISSUES=4 ISSUE_WIDTH=4 ALU_ISSUE_WIDTH=4 ALU_NUM_UNITS=2 BB_COMMIT_EN=1 BB_MERGE_MODE=0
```

### Hardware shared by both policies

All paths below are relative to `tb_bare.i_len5_datapath.u_backend`.
The comparison uses W4, one CDB and one instance per row except for the two
ALU datapaths. Queue depths are independent of W. Elaboration reports record
the full names, including expanded generate indices.

| Path | Resource |
| --- | --- |
| `u_rename_map`, `u_physical_reg_status`, `u_physical_reg_file` | One of each outside commit |
| `u_commit_stage.u_rob`, `u_commit_stage.u_commit_cu` | One ROB and one retirement controller |
| `u_commit_stage.gen_blocks.u_blocks` | Block build only, age queue and group metadata |
| `u_cdb` | Shared global arbiter and result mux |
| `u_exec_stage.u_alu_unit.u_arith_rs`, `gen_alu[0..1].u_alu` under the same unit | Eight slots, two ALUs |
| `u_exec_stage.gen_mult_unit.u_mult_unit.gen_parallel_mult_unit` | Four-slot `u_mult_rs`, `gen_mult[0].u_mult` |
| `u_exec_stage.gen_div_unit.u_div_unit` | Four-slot `u_div_rs`, `gen_div[0].u_div` |
| `u_exec_stage.gen_fp_unit.u_fpu_unit` | Eight-slot `u_fpu_rs`, `gen_fpu_wrapper[0].u_fpu_wrapper.u_fpu` |
| `u_exec_stage.u_branch_unit.u_branch_rs` | Four branch slots |
| `u_exec_stage.u_load_store_unit` | Eight-slot `u_load_buffer`, sixteen-slot `u_store_buffer` |

## Issue, dependencies and completion

`block_table.sv` previews boundaries across the issue bundle. Only the
accepted prefix updates state. A conditional branch, JAL or JALR closes its
own block. The instruction limit closes it on the last instruction. A store
that would exceed the limit starts the next block. A decoded fault closes
the block. A serializing IQ head or a drained open block with no new grants
can close it early. An empty bundle never creates a group. The age queue
holds slot numbers in program order, so slot reuse cannot reorder a group.

The speculative and confirmed maps start invalid. Unmapped sources including
x0 read zero. Every physical name including p0 is allocatable. f0 is a real
destination. `rename_map.sv` saves a complete exit map for each slot. Each
checkpoint holds 63 physical indices and a six-bit `p0_arch`. A zero index
means unmapped unless the register matches `p0_arch`. An owner of x0 means
no mapping to p0. The two live RATs retain their individual valid bits.
The redirect port reconstructs all valid bits directly from the selected
row. A new block inherits the preceding exit state, including
an immediately preceding jump link. The current original block's local write
mask controls reuse. Its first write to a logical destination allocates a
free name. Later writes in that original reuse the name and install the
youngest accepted producer. Each lane sees the operands before its own write.
Intra-bundle consumers capture the preceding matching producer's ROB tag.
Both issue bypass and the station wakeup network use the same qualified
operand valid. An exception or replay request can carry a fault address on
the CDB. Commit captures that record, while consumers keep waiting until
the fault is discarded or the group restarts.

`physical_reg_status.sv` retains the Phase 1 FREE, PENDING, READY and
CONFIRMED states. A same-block write can replace a PENDING producer or move a
READY name back to PENDING. The matching pending tag authorizes writeback.
A superseded producer still forwards to its original consumers, reports flags
and faults and completes exactly once. A new producer installed on the same
edge as an older writeback keeps the name pending. A displaced confirmed
name first becomes allocatable on the following cycle.

| Cycle | Event |
| --- | --- |
| N | A granted result forwards by ROB tag to the stations and issue operands. Commit looks up validity, physical destination, write permission and the translated group owner. |
| N rising edge | Each winning channel’s input register captures data, tag, permission, physical name, flags, exception and branch information. A global flush clears its valid bit. |
| N+1 | The registered result bypasses to new consumers, updates the PRF if authorized, accounts for completion and resolves a block branch. Another result may arrive. |
| N+1 rising edge | The successful block-mode ROB slot becomes free. A fault tag stays reserved until squash. Ordered slots remain allocated until retirement. |
| N+2 | A newly complete closed head can publish. A released tag is eligible again. |

The block allocator uses the existing multi-grant encoder over current free
ROB slots. The oldest requesting lane takes the lowest free index. The PRF
allocator remains separate. Ordered and replay allocation use the same
modular tail counter, incremented by accepted prefix length. The transfer
cursor and head advance on actual transfer and retirement respectively.

The first four independent ALU writes in `tb/expipe/block_publication.S`
give this W4 trace with two ALUs. Cycle zero is the first accepted bundle.
The next instruction is a serializing CSR write.

| Cycle | Issue tags | CDB tag | Registered completion and ROB release | Instructions published |
| ---: | --- | ---: | ---: | ---: |
| 0 | 0, 1, 2, 3 | – | – | 0 |
| 1 | – | – | – | 0 |
| 2 | – | 3 | – | 0 |
| 3 | – | 2 | 3 | 0 |
| 4 | – | 1 | 2 | 0 |
| 5 | – | 0 | 1 | 0 |
| 6 | – | – | 0 | 0 |
| 7 | – | – | – | 4 |

The waveform scoreboard reconstructs the group list, live producers,
owned mappings and ordered counters. It checks the retirement stream through
the terminating store and excludes the shutdown loop from required coverage.
Its cycle records are in `build/block-commit/<mode>/events.jsonl` and
`build/block-commit/<mode>/publication/events.jsonl`.

In the separate `phase2_blocks.S` trace at latency one, the first two
publications retire eight instructions at tick 58 and three at tick 60.
These are adjacent clock edges in all three block configurations.

## Publication and merging

Closure fixes membership in an original. Completion means all accepted
operations have reported. Path confirmation at an adjacent boundary means
the older entry has no unresolved final branch and the younger entry is on
its surviving successor path. Publication requires the oldest entry to be
closed, complete and fault-free. Earlier instructions can still squash an
entire group before it publishes.

At the head, all earlier mappings have been confirmed. Each first write
takes a fresh name while the displaced confirmed name stays live. Thus a
valid exit mapping belongs to the publishing group exactly when the confirmed
mapping is invalid or has a different physical index. This comparison gives
the publication mask even after merging. Each speculative physical register
retains its own block ID through writeback for selective reclamation.

One publication updates every modified confirmed mapping, confirms the
corresponding names, frees displaced names, ORs FP flags, increments
`minstret` and any enabled class counters, and authorizes the group's prepared stores
in their existing store-buffer order. Each store already occupies its own
slot. Publication requires no additional queue credit or memory-port grant.
The next ready entry can publish on the next edge. Training and later store
drain do not delay this transaction.

| Policy | Eligibility after path and capacity checks | Surviving identity |
| --- | --- | --- |
| OFF | No pair selection | Neither entry changes |
| BACKWARD | B closed and complete. A can have outstanding work. | A |
| FORWARD | A complete. B can remain open, issuing or executing. | B |

The oldest eligible adjacent pair wins. A currently publishing head is
excluded. A redirect, global flush or replay takes priority over merging.
The table checks the original-block bound. When the maximum group could
exceed store-buffer capacity, a store count checks the combined occupancy
and reserves room for the unfinished original in B. Only the youngest
original can be open, so its open bit and local store count are shared.
Only FORWARD needs a separate position within the youngest original.
The instruction count covers one original with merging OFF and up to
`BB_DEPTH * BB_MAX_INSTR` instructions with merging enabled. Either policy
absorbs a completed group. The surviving pending count therefore always
fits one original. A merge combines the counts and flags **after**
this cycle's completions and accepted lanes. It preserves A's position and
entry PC, B's exit checkpoint and formation position, and the union of
logical ownership. An unresolved boundary between A and B prevents their
merge. No undo checkpoint is needed at a removed boundary.

The absorbed ID is translated in live ROB slots, station entries, allocation
FIFOs, load and store buffers, pending training records, physical ownership
and the arriving CDB record. In-flight execution responses name the same
station slot across a merge. Older physical names displaced inside the group
stay allocated through publication or squash. This conservative lifetime
allows the last producer to wake consumers safely. Publication transfers
only the final owned names and reclaims the rest.

### Shared storage and recovery

Ordered retirement and replay use the ROB destination field for the
architectural index. Block mode uses the same bits for the block ID, which
still selects the kill mask and follows merges. The PC array has
`max(ROB_DEPTH, BB_DEPTH)` rows. Block mode addresses it by block slot on
first issue and retains the oldest PC on a merge. Ordered retirement
addresses it by ROB tag. The RAS payload array likewise has
`max(CHECKPOINT_DEPTH, BB_DEPTH)` rows, with independent ordered tags
and validity. Each merge retains the younger exit RAS. The serial or
replay transition drains or invalidates the previous users before changing
the interpretation of either array.

Each exit stores the history pointer after its last conditional branch and
the ID of its last control transfer, inherited across ordinary instructions.
Publication advances both confirmed frontiers directly. A redirect can read
a different surviving exit on that same cycle. Neither operation depends on
performance counter collection or BTQ admission.

At fetch width eight, dispatch width four, eight blocks, 32 ROB entries,
128 physical names, GShare and HPM disabled, the table uses 302 bits with
merging OFF, 374 with BACKWARD and 370 with FORWARD. This includes age and
formation state. The shared PC and RAS arrays are accounted for separately.
The eight full exit maps use 3,576 bits. Each physical status entry uses
nine bits including its three-bit block owner. These are logical storage
widths before synthesis.

## Recovery and ordering

* A registered misprediction redirects immediately, restores the branch's
  exit map, history and RAS, and cancels the younger suffix. The first younger
  slot is reclaimed on this edge, then one marked slot per cycle. New issue
  uses only slots outside the live and cleanup masks. A later older redirect
  takes priority and extends cleanup. The branch itself retains its link.
* Branch allocation is always by priority over empty entries. Execution and
  result selections are independent. A stalled selection remains locked
  until acceptance or cancellation. Ordered execution preserves branch age
  with per-entry older masks. Block execution can select younger ready
  branches. Each CDB arbiter selects the first live request in its configured
  priority list and releases canceled grants. The BTQ accepts available issue requests oldest first, drops excess
  requests, confirms surviving entries at publication and trains in FIFO order.
* A fault in the oldest group restores the preceding confirmed map and
  predictor state, clears speculative work and restarts at the oldest
  original PC. Replay limits allocation to the group's remaining instruction
  count. It uses the same ordered ROB, checkpoints, fresh names, commit CU
  and precise exception CSR sequence. A trap redirect returns to block
  mode for the handler. If no fault recurs, the final ordered retirement
  exhausts the credit with an empty ROB, then block issue resumes. Merging
  and sparse allocation are disabled throughout replay.
* CSR writes, MRET and ordering instructions close older work and use the
  ordinary ordered grant. A zero-source CSRRS/CSRRC, including immediate
  forms, reads via the CSR port and ALU. The read interlock checks older
  relevant effects including earlier lanes. An instret read adds the number
  of unpublished instructions preceding the lane. An FP status read waits
  for producers or accrued flags that could affect it. FENCE waits for
  posted stores. The existing bare-metal decoder treats WFI as an ordering
  hint. The checkout does not connect external interrupt delivery or
  implement the atomic extension.

### Loads, stores and held responses

The original LSU still compares the load's older-store range, addresses and
byte coverage. A known-disjoint older store need not have its data. An
unresolved address blocks the load. The youngest matching store supplies
fully covered bytes. Unforwardable overlap within the same unpublished group
would create a cycle, so it requests ordered replay. I/O loads also request
ordered replay. The original ordered LSU still executes loads out of order
and excludes I/O from forwarding. The supplied adapters have no
read-to-clear devices. Such a device would also need authorization at the
ordered ROB head. Other loads can issue while a prior result waits for
the CDB. Killed outstanding reads retain a discard slot through response.
Execution stations likewise isolate accepted work until it drains or the
unit acknowledges cancellation. Thus a recycled ROB index alone cannot
authenticate an old response.

A prepared store completes over the CDB before publication. The SQ retains
its address, data, age, byte enables and eventual response. Publication
marks matching entries authorized. They survive subsequent recovery and
their group numbers can be reused. Memory requests remain ordered and may
overlap to the port's actual credit limit. The address adder checks
alignment. Only a platform-guaranteed no-error region can post a store.
The bare testbench supplies SRAM bounds, serial and exit addresses and the
legacy memory contract. A terminating exit write, an unknown address or a
potential late fault requests ordered replay before visibility. In that
path the memory response determines the precise exception. Platforms with
no prevalidated range use this conservative path. A late error on a posted
store violates the platform contract and triggers an assertion.

The scalar CVFPU divide/square-root output uses the already captured result
and flags during HOLD. A stalled divide can otherwise lose its rounding
sticky bit after the arithmetic unit goes idle. The matching vendor patch
is under `rtl/vendor/patches/cvfpu/`.

## Reproduction

Use the project's RISC-V compiler, FuseSoC environment, GTKWave's
`fst2vcd`, and Verilator 5.040 for the XML and Spike targets.
The Spike setup is described in [the checker guide](../tb/verilator/diff/README.md).

```sh
make check-block-commit
make check-block-diff
make compare-blocks
```

The first target includes unit tests, hierarchy checks, a real-processor
waveform scoreboard, precise fault firmware and a two-entry BTQ pressure
case. The second compares supported retired instructions with Spike using
the simulation-only ordered ledger in `bb_trace.svh`. It checks a merged
publication instruction by instruction, including obsolete results. The
trap firmware separately checks mepc, mcause, mtval, replayed writes and
stores. The scoreboard compares the ordered and block traces through the
terminating store. It also checks that the first replay instruction uses
the entry PC of the oldest original. A delayed misaligned store in
`block_publication.S` must fault after a merge in each enabled direction.
The handler checks both older increments, the absence of the younger
increment and the exact trap state before returning.

The comparison target measures the original checkout
and all four current configurations. Results go to `build/phase2-perf/`,
with one `summary.json` per mode and memory latency. Independent-load tests
check the actual accepted request intervals.

The hardware comparison uses elaboration and the optimized Verilator
model. It does not estimate post-layout timing or area.

## Policy choice and measured behavior

The checkout defaults to ordered retirement. For a block build, the
recommended default is **OFF**. Both merge directions reduce table stalls
and increase the number of instructions per publication. Neither improved
aggregate execution time on these six programs. OFF also avoids boundary
selection, ownership translation on merge and the larger peak set of
retained physical names.

The comparison uses the Phase 1 baseline at `d63e486`, W4 with four fetch
lanes, two ALUs, one multiplier, one divider, one FPU, GShare, 128 physical
names and a 32-entry ROB. All block cases use eight table entries, eight
instructions and one store per original. Each row below sums the six
Spike-compatible images from reset to the exit request. The same 293,266
instructions retire in each interval. The two timing columns give
cycles and IPC for each SRAM latency.

| Mode | Latency 1 | Latency 2 | Merges at latency 1 | Instructions per publication at latency 1 |
| --- | ---: | ---: | ---: | ---: |
| Phase 1 | 424,400 / 0.691 | 422,764 / 0.694 | 0 | – |
| Ordered | 424,400 / 0.691 | 422,764 / 0.694 | 0 | – |
| OFF | 320,557 / 0.915 | 320,390 / 0.915 | 0 | 4.41 |
| BACKWARD | 321,435 / 0.912 | 321,242 / 0.913 | 5,617 | 4.82 |
| FORWARD | 321,422 / 0.912 | 321,221 / 0.913 | 14,581 | 5.62 |

The stock firmware separately times the benchmark kernels. Each cell
below gives cycles and IPC at latency one. The kernel boundaries exclude
startup and the variable-length printing of timing counters.

| Kernel | Phase 1 | Ordered | OFF | BACKWARD | FORWARD |
| --- | ---: | ---: | ---: | ---: | ---: |
| nsichneu | 3,907 / 0.560 | 3,883 / 0.563 | 3,847 / 0.569 | 3,838 / 0.570 | 3,838 / 0.570 |
| statemate | 1,101 / 0.368 | 1,088 / 0.372 | 664 / 0.610 | 657 / 0.616 | 657 / 0.616 |
| matmult-int | 79,039 / 0.802 | 79,023 / 0.802 | 66,244 / 0.956 | 66,253 / 0.956 | 66,253 / 0.956 |
| aha-mont64 | 6,264 / 0.723 | 6,253 / 0.725 | 5,972 / 0.759 | 5,972 / 0.759 | 5,975 / 0.758 |
| crc32 | 14,368 / 0.927 | 14,356 / 0.928 | 14,010 / 0.951 | 14,010 / 0.951 | 14,010 / 0.951 |
| st | 13,412 / 0.742 | 13,399 / 0.742 | 11,310 / 0.879 | 11,898 / 0.836 | 11,877 / 0.838 |
| All six | 118,091 / 0.794 | 118,002 / 0.794 | 102,047 / 0.919 | 102,628 / 0.913 | 102,610 / 0.914 |

At latency one the stock kernels took 13.6% fewer cycles with OFF than
with Phase 1. BACKWARD and FORWARD took 0.57% and 0.55% more cycles than
OFF respectively. At latency two the dependent lookup loop in `crc32`
is a regression. All block policies took 14,349 kernel cycles against
13,861 in Phase 1. The load at 0x10324 feeds the next table index.
Across all six kernels at latency two, the cycle totals were 116,527 in
Phase 1, 116,446 in ordered mode, 101,204 with OFF, 101,728 with BACKWARD
and 101,707 with FORWARD.

The independent-load probe accepted eight requests on eight consecutive
cycles in all ten configurations. Peak outstanding reads rose from one to
two at latency two. The short probe takes 43 cycles in Phase 1 and 57 in
OFF at latency one, including an ordered restart for the exit write.
The sustained load interval remains one cycle. The SRAM adapter shows
one outstanding write and up to 16 buffered stores. The separately driven
LSU test accepts two writes before either reply and returns their
acknowledgements in reverse order. Its queued configuration also fills
four outstanding load tags.

The generated `comparison.csv` includes per-image counters. A merge
attempt is a cycle with an adjacent pair to consider. A rejected cycle can
have several blocking reasons across different pairs. `reclaimed_slots`
counts redirect cleanup, and each successful merge also releases one slot.
`freed_names` counts used-to-free transitions. `reused_names` counts
intra-block writes that avoided an allocation. Recovery measures cycles
from redirect detection to first correct-path issue.

### Impact of merging on the floating-point workload

The W4 latency-one `st` run with Spike-compatible firmware exposes a cost
of merging. The columns below use the interval from reset through the
observed exit request. Each run retired 27,523 instructions and issued
1,424 memory reads and 2,961 writes.

| Observation | OFF | BACKWARD | FORWARD |
| --- | ---: | ---: | ---: |
| Cycles | 31,583 | 32,517 | 32,512 |
| Cycles with a blocked block-table allocation | 6,050 | 1,473 | 1,463 |
| Cycles with no issue because the head ALU request lacked a grant | 1,630 | 5,757 | 5,757 |
| Cycles issuing at least one instruction | 14,255 | 15,197 | 15,198 |
| Peak physical names in use | 56 | 74 | 78 |
| Mean interval between accepted divides in the four long loops | 20.88 | 23.37 | 23.37 |

The waveforms show fewer table stalls and narrower accepted bundles with
merging. In the two repeated integer-to-FP loops, the ALU instruction at
0x10314 or 0x103e0 often waits at the issue head. The following conversion
and dependent divide then arrive later. Across the four long sequences of
`FDIV.D` requests the sum of first-to-last spans grows from 8,291 cycles
to 9,279. The FPU accepted every valid station request immediately in
all three runs. These intervals describe the workload's dependencies and
scheduling. The hardware initiation interval is unchanged.

## Subsequent phases

The [multi-channel CDB](cdb.md) extends the single-channel configuration
used in the Phase 2 measurements above. Branch and store completion without result data can move
to separate signaling later. Link-producing jumps must retain a data path.
Each result port connects to one CDB. The physical register file remains unbanked.

