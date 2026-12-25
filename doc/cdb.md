# Configuring the LEN5 common data buses

`NUM_CDB` defaults to 1. Choose 1 through 8 channels, up to
`ISSUE_WIDTH`. Each channel has a dedicated commit input register and
an independent PRF write port. Increasing the channel count leaves issue
width, station depths, execution resources, predictor and retirement policy
unchanged. Set those parameters separately.

## Build examples

Run these Bash commands from the repository root. Replace `checkbuild` with
`verilator-build` or `verilator-build-debug` to build a simulator.

```bash
core=(ISSUE_WIDTH=4 LEN5_MULTIPLE_ISSUES=4 ALU_ISSUE_WIDTH=4 ALU_NUM_UNITS=4)
make checkbuild "${core[@]}" NUM_CDB=1 BB_COMMIT_EN=0
make checkbuild "${core[@]}" NUM_CDB=2 BB_COMMIT_EN=1 BB_MERGE_MODE=0
four=("${core[@]}" NUM_CDB=4 BB_COMMIT_EN=1 BB_MERGE_MODE=0)
make checkbuild "${four[@]}"

# Raise DIV's priority on channel 0.
make checkbuild "${four[@]}" CDB_ROW0='DIV,ALU[0],MUL'

# Move DIV to the last rank on channel 3.
make checkbuild "${four[@]}" CDB_ROW0='ALU,MUL' CDB_ROW3='FPU,ALU[3],DIV'

# Move MUL to channel 3 and leave DIV on channel 0.
make checkbuild "${four[@]}" CDB_ROW0='ALU,DIV' CDB_ROW3='FPU,ALU[3],MUL'

# Connect just two ALU outputs. Keep all four ALUs.
make checkbuild "${four[@]}" CDB_ROW1=LOAD CDB_ROW2='BR,ALU[1],STORE' CDB_ROW3=FPU

# Two physical ALUs and four independent station outputs.
make checkbuild ISSUE_WIDTH=4 LEN5_MULTIPLE_ISSUES=4 BP_DIR_PRED=2 \
  ALU_ISSUE_WIDTH=4 ALU_NUM_UNITS=2 NUM_CDB=4 BB_COMMIT_EN=0 \
  ALU_RESULT_POLICY=RS_SHARED ALU_RR_ARBITER=1 \
  CDB_ROW0='ALU,DIV' CDB_ROW1='LOAD,ALU[1]' \
  CDB_ROW2='BR,STORE,ALU[2]' CDB_ROW3='FPU,MUL,ALU[3]'
```

`BB_COMMIT_EN=0` selects ordered retirement. With `BB_COMMIT_EN=1`,
`BB_MERGE_MODE` selects unmerged (0), backward (1) or forward (2)
[block retirement](block_commit.md).

## Physical ports and priorities

A row is a comma-separated list in descending priority, without spaces.
Bare names select local output 0. For example, `MUL` and `MUL[0]` specify
the same wire. `NONE` leaves a row empty or pads its tail. Omitted rows
retain the default for that configuration. When moving a port, change
both affected rows in the same command.

The table gives the effective rows for the W4 tests with four ALUs,
one multiplier, one divider and one FPU. An entry's column is the CDB
and its zero-based position in the cell is its rank. Rows 0 through 3
bind to commit inputs 0 through 3 respectively.

| Test variant | CDB 0 | CDB 1 | CDB 2 | CDB 3 | ALU channel mask |
| --- | --- | --- | --- | --- | --- |
| `1` | STORE,LOAD,BR,ALU,MUL,DIV,FPU | | | | 0001 |
| `2` | ALU,MUL,DIV,BR | LOAD,ALU[1],STORE,FPU | | | 0011 |
| `4` | ALU,MUL,DIV | LOAD,ALU[1] | BR,ALU[2],STORE | FPU,ALU[3] | 1111 |
| `priority` | DIV,ALU,MUL | LOAD,ALU[1] | BR,ALU[2],STORE | FPU,ALU[3] | 1111 |
| `route` | ALU,MUL | LOAD,ALU[1] | BR,ALU[2],STORE | FPU,ALU[3],DIV | 1111 |
| `mul-first` | MUL,ALU,DIV | LOAD,ALU[1] | BR,ALU[2],STORE | FPU,ALU[3] | 1111 |
| `mul-route` | ALU,DIV | LOAD,ALU[1] | BR,ALU[2],STORE | FPU,ALU[3],MUL | 1111 |
| `0101` | ALU,MUL,DIV | LOAD | BR,ALU[1],STORE | FPU | 0101 |
| `1010` | MUL,DIV | LOAD,ALU | BR,STORE | FPU,ALU[1] | 1010 |
| `swap` | ALU[1],MUL,DIV | LOAD | BR,ALU,STORE | FPU | 0101 |

The first three variants use defaults. Default construction removes disabled
stations, maps ALU output `k` to channel `k` while an ALU exists, and
leaves any remaining ranks empty. With eight ALUs and eight channels the
last four rows each contain only `ALU[k]`. LOAD and STORE are separate
buffer outputs. BR includes link-producing jumps. These three stations have
only local output 0. Nonwriting completions and exceptions use their
producer's ordinary wire. Serialized CSR results retain their retirement
path.

For direct RTL configuration, edit a copy of the default user configuration
before calling `build_config` in `len5_config_pkg`. For example, the two
row overrides for moving DIV are

```systemverilog
user_cfg.CDB_ROWS[0]      = '0;
user_cfg.CDB_ROWS[0][1:0] = {PORT_MUL, PORT_ALU};
user_cfg.CDB_ROWS[3]      = '0;
user_cfg.CDB_ROWS[3][2:0] = {PORT_DIV, cdb_pair(PORT_ALU, 3), PORT_FPU};
```

Rank zero occupies the low byte. Each byte stores `1 + station + 8*local`
with station IDs 0 through 6 for STORE, LOAD, BR, ALU, MUL, DIV and FPU.
Zero is padding. The all-ones row is `CDB_AUTO`. The build adapter splits
each row into two 32-bit integer parameters for FuseSoC. The configuration
probe reports the resolved `CDB_ROWk`, local mask `CDB_OUTPUTSs`, destination
mask `CDB_MASKs` and destination popcount `CDB_MAX_TRANSFERSs` for station s.
The two masks can have different popcounts when multiple local outputs
share a row.

There are eight ranks per channel and local indices 0 through 7. Arithmetic
indices may have holes. Every enabled station needs a connection. Duplicate
pairs, paths to disabled stations, invalid indices, gaps before a populated
rank and insufficient write ports are configuration errors. There is no
independent commit-port permutation.

## Arithmetic station output selection

Set `ALU_RESULT_POLICY`, `MULT_RESULT_POLICY`, `DIV_RESULT_POLICY` and
`FPU_RESULT_POLICY` independently. Make accepts the names or numbers below.
The RTL configuration uses `RESULT_AUTO` for the automatic setting.
Let `n` be the number of local outputs named for this station in the CDB
rows, sorted by local index.

| Policy | How an entry reaches a local output |
| --- | --- |
| `EU_STATIC` (0) | Unit `u` feeds position `u % n`. Each output needs a unit. |
| `RS_STATIC` (1) | RS entry `i` feeds position `i % n`, regardless of the unit that executed it. |
| `RS_SHARED` (2) | One multi-grant selector assigns distinct completed entries to unlocked outputs in ascending local index order. |
| `AUTO` (3, default) | Keep `EU_STATIC` when `n` fits the unit count. Otherwise use `RS_SHARED`. |

Both RS policies require at least `n` station entries. For a comparison
that changes only physical unit count, set the rows and RS policy explicitly.
The example above can execute two additions per cycle. After two cycles
of execution it can drain four buffered results together if all four
channels grant them. A stalled offer stays on its output until accepted
or canceled. New offers are independent of current CDB readiness.

The existing station control (for example, `ALU_RR_ARBITER`) selects fixed
priority (0) or round-robin (1) for local arbitration. In shared mode a
round includes held transfers. Pending entries get first choice before
new arrivals, including when different outputs stall on alternating cycles.
CDB rank remains fixed by the row.

## Result path and event ordering

1. Arithmetic results stay in their RS entries until accepted or canceled.
   Only `EU_STATIC` reuses dead operand bits to remember the unit's group.
   `RS_SHARED` holds the index of each stalled offer. The data stays in
   the original entry.
2. In cycle N, `exec_stage` presents the physical ports at constant indices
   `7*local + station`. In `cdb`, generated wires connect only listed
   request, payload and acceptance pairs. Empty ranks have zero inputs.
   Unused ports receive zero acceptance. Each channel grants the first
   requesting rank. A downstream stall locks its rank and ROB tag until
   service or withdrawal. Local round-robin state advances on acceptance.
   Strict rank priority can starve a lower rank under continuous higher
   priority traffic. Phase 2 gave STORE priority and served other sources
   in masked rounds. The one-channel default keeps that initial order but
   applies strict priority on every new grant.
3. A live, accepted, nonfaulting result can wake operands immediately.
   `cdb_operand` matches the exact producer tag across accepted buses in
   stations, allocation FIFOs and the LSU. Issue also checks registered
   results. Each consumer operand selects independently. At the edge,
   `commit_stage` captures each payload and its ROB destination,
   permission and translated owner. The singleton branch sideband is
   captured with its configured channel. The production sink can consume
   every register each cycle.
4. In N+1 global recovery suppresses all speculative effects. A registered
   block redirect kills younger owners before writeback and accounting.
   The branch and older work survive. Every live completion counts, even
   if its value has been superseded. Only the pending producer may update
   its physical name. New same-name issue takes precedence over that write.
   The prior producer can still feed its original consumers. Channel k
   drives PRF port k. Unused ports are disabled. A serialized CSR uses
   port 0 when ordinary work has drained.
5. For each block the table subtracts the number of live completions,
   ORs FP flags and records any fault. It incorporates accepted issue
   and folds those updated entries on a legal merge. Capture translates
   absorbed owners to the survivor. Wrong-path work cannot publish.
   Block faults restart ordered replay at the group's entry PC. Ordered
   faults preserve the earliest address by circular distance from the
   ROB head. The successful block tag is reusable in N+2. Ordered and
   replay tags remain allocated until retirement or squash. Each cycle
   can retire one ordered instruction or publish one block group.

## Regression and measurement

Use a RISC-V cross toolchain, FuseSoC, Verilator with XML support,
`fst2vcd` and the [Spike checker](../tb/verilator/diff/README.md).

```bash
make check-cdb-units
make check-cdb JOBS=4
make compare-cdb JOBS=4
python3 -B scripts/sim/check-cdb-core.py --benchmarks --variants 1 2 4 --modes conventional
python3 -B scripts/sim/check-cdb-core.py --report
```

`check-cdb` includes unit tests, hierarchy and connectivity checks,
full-core Spike bursts at W1, W2, W4 and W8,
directed programs, randomized dependencies, trap traces, the Phase 2
waveform scoreboard and BTQ overflow. The standalone fabric scoreboard
also drives downstream stalls. The real core test follows each ALU from
its physical completion to the fixed channel, commit register and PRF.
The Python [system-level model](../python/system_level/README.md) has an
optional static policy for architectural exploration. The cycle checks
use RTL and the independent test scoreboards.

`compare-cdb` uses the seven stock Embench images compiled with the
repository's Spike comparison flag and unmerged block commit. The second
benchmark command measures ordered retirement. Use `--reuse` for existing
binaries or `--report` to check saved runs with the same variant and mode
arguments. Each `build/phase3/<variant>/<mode>-1/` contains the run logs,
`cdb-directed.json` or `cdb-benchmarks.json`, and for directed runs
`cdb-events.json`. Counters run from reset release through the first exit
MMIO transaction. If firmware keeps issuing stores after exit, the testbench
stops new fetch requests after the shutdown grace period so authorized
stores can drain. Histograms count cycles with exactly n transfers. Per
source, a request cycle is either a win, an arbitration denial or downstream
backpressure. Wait is the maximum consecutive denied or blocked cycles for
one tag. Channel writes exclude CSR retirement. Idle loss counts cycles with
both an arbitration loss and an unused channel. Commit wait counts cycles
with pending work and no retirement or publication. It includes execution
latency. Memory port 1 counts load requests and port 2 counts stores.
