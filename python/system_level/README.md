# LEN5 system-level OoO simulator

This configurable microarchitectural performance model compares retirement policies on the same instruction stream and execution resources. It models timing, dependencies, bandwidth and storage. Register data are opaque result tokens. Instruction semantics, numerical results and RTL cycle equivalence are outside the model.

## Install and run

Use Python 3.11 or later. From the repository root, install the dependencies and run the simulator.

```sh
python3 -m venv python/system_level/.venv
python/system_level/.venv/bin/python -m pip install -r python/system_level/requirements.txt
make sim-run
make sim-test
```

The Python Makefile uses that virtual environment when present. Set `PYTHON` to use another interpreter. The default YAML enables Normal OoO, LEN5 OoO commit and basic-block OoO commit and generates a random workload. Add `ideal_commit` and `ideal_commit_ooo` to `architectures.enabled` to include the ideal baselines in a run, benchmark suite or sweep.

| Root Make target | Behavior |
| --- | --- |
| `make sim-run` | Run the workload from YAML and plot the comparison |
| `make sim-run-benchmarks` | Build and run the enabled benchmarks in `SUITE` and generate a suite dashboard and overview figures |
| `make sim-plots` | Regenerate plots from saved JSON, with optional `INPUT` to choose one report |
| `make sim-sweep` | Run all sweep presets, or choose one with `PRESET` or `SWEEP` |
| `make sim-list-benchmarks` | List source benchmarks in the selected suite |
| `make sim-test` | Run the simulator tests |
| `make sim-help` | Show target options |
| `make sim-clean-results` | Remove the selected build directory's `simulation/` tree |

```sh
make sim-run CONFIG=python/system_level/config/custom.yaml RUN_NAME=custom
make sim-run BUILD_DIR=build/experiment INSTRUCTIONS=10000 SEEDS="41 42 43"
make sim-run-benchmarks SUITE=embench BENCHMARKS="crc32 matmult-int" SEEDS=30
make sim-plots INPUT=build/simulation/single/custom/statistics.json
```

Paths passed to Make are relative to the checkout root unless absolute. `BUILD_DIR` defaults to the root `build/`. `RUN_NAME` sets the directory name and a repeat receives a numeric suffix. `OUTPUT` selects a new directory inside `BUILD_DIR/simulation/`. `SEEDS=30` runs 30 consecutive paired seeds starting at `simulation.seed`. A space-separated list gives explicit seeds. Without an override, a single run uses `simulation.seed` and sweeps and benchmarks use `analysis.seeds`. `NO_PLOTS=1` saves results for later plotting. The existing CLI remains available with `PYTHONPATH=python python -m system_level` and supports explicit values with `--seeds`.

| Files | Role |
| --- | --- |
| `config.py`, `config.yaml` | Defaults, YAML validation and execution resource configuration |
| `instruction.py`, `workload.py`, `spike.py` | Instruction metadata, synthetic dependencies, Spike decoding and paired timing samples |
| `simulator.py`, `rob.py`, `state.py` | Cycle scheduling, forwarding and retirement policies |
| `memory.py`, `blocks.py` | Memory service, physical registers, adjacent merges and selective recovery |
| `analysis.py`, `metrics.py`, `storage.py` | Paired experiments, measurements, occupancy and bit estimates |
| `benchmarks.py`, `results.py`, `plots.py` | Firmware and Spike orchestration, result layout and figures |
| `frontend.py`, `image.py` | Frontend pipeline, I-cache, completion FIFO, issue queue and static instruction image |
| `predictors.py`, `ras.py`, `btq.py` | BTBs, bimodal, GShare, TAGE, SRAM ports and bypass; RAS; branch training queue |
| `frontend_plots.py` | Frontend, prediction, RAS, training and occupancy figures |

### Select a frontend

Use `frontends: [ideal]`, `frontends: [branch_prediction]` or both. Choose backends
separately in `architectures.enabled`. Omitting both new sections preserves older
YAML and the simulator's default abstract branch model. The historical comparison
sections below retain their legacy IDs so their recorded commands still work.

```yaml
architectures: {enabled: [normal_ooo]}
frontends: [branch_prediction]
frontend: {fetch_width: 8}
branch_prediction:
  profiles:
    - {name: tagged, predictor: {type: tage_len5}}
    - {name: global, predictor: {type: gshare_len5}}
    - {name: exit, predictor: {type: tage_exit}}
```

Each enabled profile describes one complete predictor. The planner takes a fresh
copy of `branch_prediction.defaults`, merges each profile recursively, then applies
the result to its native predictor preset. Lists replace entire values. Use
`enabled: false` to omit an entry. Names must be unique. Ideal skips this expansion
and adds just one ideal frontend per backend, workload and seed. The existing SMT
calibration and isolated runs remain separate. A selected BPU needs at least one
enabled profile or a nonempty sweep.

- Use `l0` and `l1` independently with `storage: per_slot` or `single_exit`,
  `pc_mode: bundle` or `fetch_start`, and native BTB keys such as `entries`
  for L0, `sets` for L1, `ways` and `tag_bits`. L1 also supports `shared` and
  `rtl`. Native `bim`, `ras`, `btq` and `history` settings use their existing keys.
- `predictor.type` selects `gshare`, `tage`, `len5`, `l0_l1` (cached counters),
  `gshare_len5` (bundled GShare), `tage_len5` (bundled G1, optional
  `tag_group_size`), `tage_single_table`, `tage_two_record`, `tage_exit` or
  `tage_exit_legacy`. Use native predictor parameters under `predictor`, such
  as Version B's `direction_policy` and `exit_policy`. `predictor.pc_mode` sets
  the tagged key. Top-level profile `sets` specifies all tagged depths together.
  Native variant names can also be used as predictor types. `legacy_gshare_len5`
  and `legacy_tage_len5` preserve the older plain overlays. `perfect_direction`
  selects the legacy predictor oracle. The top-level ideal option also makes
  fetch resources ideal.
- Only `branch_prediction.sweep` multiplies alternatives. Each dotted axis takes a
  nonempty list. The last varies fastest. To vary depths, use a list of complete
  vectors. The product starts from defaults alone and follows the explicit profiles.
  Generated duplicates are skipped after resolution. Defaults never add a job.
  The planner prints axis sizes, skipped duplicates, labels and final job count.
  `--max-runs` rejects an oversized expanded plan. The profile, retarget policy
  and settings fingerprint identify results. Plot labels omit the fingerprint.

For original-depth signed Exit TAGE, see the opt-in
[selective-way](config/exit-native.yaml) and [one-way](config/exit-native-1w.yaml)
profiles. [The separate secondary profile](config/exit-secondary.yaml) changes
capacity. Use `python -m system_level.native_study --help` for the cached-trace
runner, with `PYTHONPATH=python` from the repository root.

With `predictor.sequence.partial` enabled, `predictor.training.exception` accepts
`mistake` (ordinary), `protect`, `fork`, `suffix`, `free` or `adaptive`. Fork can
install a more specific exception in another bank when retargeting. The optional
`footprint: pair` suppresses failure clears outside the saved provider and victim.
`visibility` selects `snapshot`, `ideal`, `register`, `minimal`, `all`, `reselect`
or `split`. Live models use current tagged state only at authorized BTQ service.
`base: fifo8` or `base: register` isolates BIM training. `age: tail` or `age: fast`
accelerates rotating U maintenance on the two longest or all banks. Select
`initial: firm`, `firm_t` or `firm_nt` for stronger initial C. The earlier training
rules and defaults remain available. With a live single-exit BTB score,
`replacement: score` selects a minimum-score victim with rotating tie-breaking.

Run these previews from the repository root. They require no benchmark traces.

```sh
export PYTHONPATH=python
py=python/system_level/.venv/bin/python
cfg=python/system_level/config
"$py" -m system_level --dry-run --config "$cfg/profile-mixed.yaml" --frontends ideal branch_prediction
"$py" -m system_level --dry-run --config "$cfg/exit-retarget.yaml"
"$py" -m system_level --dry-run --config "$cfg/exit-layouts.yaml"
make -C python sim-run CONFIG=python/system_level/config/exit-layouts.yaml DRY_RUN=1 FRONTENDS="ideal branch_prediction"
```

The mixed example has three profiles. Selecting ideal alone, prediction alone or
both yields 1, 3 or 4 jobs per workload, backend and seed. The retarget example
previews three training policies. The layouts example previews four L0/L1 pairs,
five with ideal. Adding `predictor.ways: [1, 2, 4]` and
`predictor.policy: [longest, tier, confidence]` to that sweep gives 36 profiles.
The six-element depths remain fixed. CLI overrides `--exit-tage-ways`, `--exit-tage-victim`,
`--exit-tage-policy`, `--exit-tage-nt-mode` and `--exit-tage-retarget-policy` apply to packed Exit
profiles. An override cannot also be a sweep axis. Use `--backends` for backend
IDs. See [the limited study](#packed-exit-tage) for the bounded runner.

### Configuration

The [base YAML](config.yaml) lists the original simulation settings. Partial YAML files inherit these defaults. `simulation.dispatch_width` controls how many instructions enter the backend per cycle and corresponds to LEN5's RTL `ISSUE_WIDTH`. A `null` `commit_width` inherits `dispatch_width`. A `null` `cdb_width` inherits `dispatch_width` for the abstract policies and the number of rows for static routing. [RTL dispatch routing](../../rtl/expipe/exec-units/exec_stage.sv)

Each execution-unit class has its own reservation station (RS) with a configurable `rs_size` and `rs_issue_width`. Its `count` and `initiation_interval` determine when execution lanes can accept work. Each station selects its oldest ready instructions independently, so several stations can start instructions in one cycle even with `dispatch_width: 1`. Latency controls how long execution takes after a start. The optional `execution.shared_rs` mapping, such as `{size: 24, issue_width: 4}`, selects a single station with its own issue width. Set the unit count and corresponding synthetic mix weights to zero to disable a unit. [RTL reservation-station scheduling](../../rtl/expipe/exec-units/arith_rs.sv)

Remove the former `simulation.issue_width` key from existing YAML files. Use `simulation.dispatch_width` for admission sweeps and `execution.units.<unit>.rs_issue_width` for execution-issue sweeps.

Cycle and distance distributions accept `{type: fixed, value: 3}`, `{type: uniform, min: 5, max: 12}`, or `{type: weighted, values: [4, 12], weights: [9, 1]}`. The initiation interval is independent of the sampled latency. Synthetic instruction mix weights are relative. Dependency generation selects older latest writers using distance, chain and load-dependence settings. Register locality controls selection from a hot subset. Explicit synthetic dependency graphs can cross register banks. Branch outcomes, addresses and timing samples are seeded. A replay keeps the original sample.

### Static CDB routing

Choose `simulation.cdb_policy: static` to model fixed result connections. The default
`oldest_completed` and optional `len5_priority` policies retain their abstract shared bandwidth.
This partial YAML uses the [RTL row syntax](../../scripts/sim/config-args.sh).

```yaml
simulation:
  mode: event_driven
  dispatch_width: 4
  cdb_policy: static
  cdb_rows: ["ALU,MUL,DIV", "LOAD,ALU[1]", "BR,ALU[2],STORE", "FPU,ALU[3]"]
  result_policy: {alu: auto, mul: auto, div: auto, fp: auto}
  record_events: true
execution:
  units:
    alu: {count: 4}
```

Each string gives a channel's priority from highest to lowest. Bare station names select
output 0, `BR` covers branches and jumps, and `NONE` pads a row or reserves an idle channel.
List each enabled station and bind each physical output only once. Specify 1 to 8 rows
with up to 8 positions each. The row count must fit `dispatch_width` and match any explicit
`cdb_width`. Static routing requires event-driven execution and finite unit counts.

Choose `simulation.result_policy` per arithmetic station. Local outputs are sorted by index.

- `eu_static` binds lane `i` to position `i % n` among `n` outputs at execution start.
  For example, `["ALU,MUL,DIV", "LOAD", "BR,ALU[1],STORE", "FPU"]` binds ALUs 0 and 2
  to CDB 0, and ALUs 1 and 3 to CDB 2. Each output needs at least one unit.
- `rs_static` uses the same rule with the first free RS index allocated at dispatch.
  Each output needs at least one RS entry. The model frees the slot at issue and retains
  the output assignment with the instruction.
- `rs_shared` assigns completed results to free local outputs in ascending order.
  As with `rs_static`, each output needs at least one RS entry.
- `auto` (default) chooses `rs_shared` when outputs outnumber units and `eu_static` otherwise.

Each row selects one result per cycle.
A loser waits on that row even if another row is idle. Changing row 0 to `"DIV,ALU,MUL"`
changes priority alone. Moving `DIV` to the end of row 3 changes its connection.

The model breaks ties within one output by completion time then allocation order. It keeps
the simulator's existing pipeline timing, local forwarding and completion queues. It assumes
all commit input ports are ready and omits RTL-specific local RR state and register timing.
`cdb_deferred_requests` counts waiting completed operations each cycle, including those
sharing a local output. `cdb_broadcasts:<channel>` counts grants that survive recovery.
Issue events record the lane or wrapper. Broadcast events record the channel, rank and local
output. Run the directed checks from the repository root with

```sh
PYTHONPATH=python python/system_level/.venv/bin/python -B -m unittest discover -s python/system_level/tests -p test_static_cdb.py
```

### Two-thread SMT

Set `smt.mode` to `disabled` for the original single-thread run, `enabled` for two threads, or `both` to report each enabled architecture in both modes. `threads: 2` specifies the supported SMT organization. `initial_priority` accepts thread 0 or 1. The dispatch policy is `majority_feedback` with `tie_policy: retain_priority`. Build and trace generation use the same Spike workflow in every mode.

```sh
make sim-run SMT=both
make sim-run-benchmarks SMT=both SUITE=embench SEEDS=10
make sim-sweep SMT=both SWEEP='simulation.rob_size=[16,32,64]'
```

Each thread has its own ROB, architectural register state, register dependencies, applicable commit state, store buffer, and branch recovery. Basic-block mode also gives each thread its own physical register pools, logical block order, and checkpoints. The single shared pool of `basic_block.max_active_blocks` slots is allocated on demand, and each occupied slot has an owner. `rob_size`, physical-register capacities, and store-buffer capacity are per thread. Reservation stations, execution units, the CDB, the load buffer, outstanding request limits, and memory service bandwidth are shared. Both program instances address independent address spaces, with independent store ordering and no cross-thread memory dependencies, coherence, or synchronization.

In each cycle the priority thread dispatches until it stalls or fills the available slots. The other thread can use the remaining slots. Priority switches only when the first thread used more slots than the second. Execution selects oldest ready operations across both threads using global allocation age. CDB tags identify the producer's thread and ROB identity. A branch recovery clears only the affected thread. LEN5 lookahead in both single-thread and SMT runs waits when the ROB head is an unresolved branch or jump. This prevents a stale memory-clear flag from allowing a younger instruction to update architectural state before recovery.

Conventional commit grants alternate round-robin among threads with an eligible candidate. Basic-block local retirement shares the same global budget. Ideal Commit retires safe entries independently in each thread without a shared commit limit. Whole-block publication accounts for instructions that already passed local retirement. Merges operate on adjacent blocks in the same thread's logical order, independent of the shared slot numbers. Merge and flush engines alternate priority between requesting threads and each has one core-wide width. Loads share responses with stores, while each store buffer preserves its own order and competes round-robin for drain slots.

With no workload assignments, both SMT threads receive the configured program. `smt.workloads.thread_0` and `thread_1` can instead name benchmarks in the selected suite. Both names may be the same. Either assignment can also be a mapping of overrides from `workload`, with an optional `name` for reports. For example, `{name: short, type: random, instructions: 100}` creates a synthetic workload and `{name: app, type: spike, trace: traces/app.log}` reads a Spike trace. Trace paths are relative to the YAML file. An omitted assignment inherits the top-level workload.

```yaml
smt:
  mode: both
  workloads:
    thread_0: aha-mont64
    thread_1: cubic
  measurement:
    reference_thread: auto
```

Set `reference_thread` to `auto`, 0, or 1. Auto runs each program in isolation on Normal OoO with the built-in default execution, branch, memory, and simulator settings and timing seed 42. For synthetic workloads, calibration uses the program from the first paired seed. The program taking more cycles is the reference. Ties select thread 0, including identical programs. The choice and calibration cycle counts are reused across architectures, seeds, and hardware sweep points for that pair. An explicit thread selection bypasses calibration.

The reference completes one iteration. The other thread repeats after its own instructions commit, stores drain, and recovery finishes. Replay resets only that thread's position and architectural register state. The other thread and shared hardware keep running, and producer IDs remain unique across iterations. The simulation ends after all phases of the reference's completion cycle. Commits from the repeated thread's current iteration count toward IPC, and an unfinished iteration is reported as partial. `simulation.max_cycles` is an error guard. Legacy fixed-cycle configurations must remove their policy and window settings. SMT-disabled runs still execute the top-level workload once.

For SMT benchmark runs, `PAIR_MODE=same` generates identical pairs and is the default. `PAIR_MODE=all` includes those pairs and each mixed combination once. Use `PAIR_MODE=ordered` for the full N×N matrix including both thread assignments and the diagonal. All three modes take the selected `BENCHMARKS`, or the entire suite when omitted. The CLI accepts the same values through `--pair-mode`.

Supply `BENCHMARK_PAIRS` to replace the automatic selection, or set `smt.benchmark_pairs` in YAML for a saved list. A list passed on the command line also overrides the YAML list. With neither an explicit pair list, a mode override, nor a benchmark selection, two named thread workloads specify one pair. Benchmark labels use `A + B`, and mixed pairs show two isolated references alongside the SMT result.

```sh
make sim-run-benchmarks SMT=both PAIR_MODE=same BENCHMARKS='crc32 cubic'
make sim-run-benchmarks SMT=both PAIR_MODE=all BENCHMARKS='crc32 cubic'
make sim-run-benchmarks SMT=both PAIR_MODE=ordered BENCHMARKS='crc32 cubic' JOBS=4
make sim-run-benchmarks SMT=both BENCHMARK_PAIRS='crc32:cubic'
```

The runner builds each trace once. Workers cache parsed programs and initial timing samples within each invocation. Timings are keyed by seed, benchmark, thread, iteration, and dynamic instruction index, so an isolated run sees the same samples as the thread's first SMT iteration. An unassigned workload retains its original initial seed stream.

Aggregate and per-thread IPC use the same elapsed core cycles. Reports include the reference and repeated workloads, calibration cycles, completed iterations, and committed instructions in the unfinished iteration. Each isolated baseline runs once. Weighted speedup sums each thread's SMT IPC divided by its isolated IPC. `sequential_cycles` records the isolated time for one iteration of each program. Weighted speedup uses all measured commits, including additional repeated work.

Reports put `smt_mode` beside the existing architecture name. SMT reports also include per-thread counters and occupancy samples under `threads` indexed by `thread_id`, and tag thread-local events when event recording is enabled. Suite heatmaps use one color scale per metric across architectures. Sweep curves distinguish SMT with separate markers. Shared resource utilization comes from the one shared structure. SMT-only figures draw only the applicable series.

### Parallel experiments

Set `simulation.parallel.workers: auto` in YAML or pass `JOBS=auto` from Make. Auto uses up to four workers, capped by available CPUs and the number of independent runs. Set `JOBS=1` for sequential execution, or pass an integer such as `JOBS=2`, `JOBS=4`, or `JOBS=8`. The Python CLI accepts `--jobs`. These settings apply to single workloads, benchmark suites, and sweeps.

```sh
make sim-run-benchmarks SMT=both JOBS=4 BENCHMARK_PAIRS='aha-mont64:cubic cubic:cubic'
make sim-sweep SMT=both JOBS=4 SWEEP='simulation.rob_size=[16,32,64]'
```

The process pool runs isolated calibration and baselines first, then joint SMT simulations. Each joint run keeps both hardware threads in one process. The parent aggregates the results in plan order and writes plots and CSV/JSON under `BUILD_DIR/simulation/`. Per-run JSON uses pair, sweep point, architecture, mode, seed, and isolated thread when applicable. The parent reports the worker count, actual calibrations, isolated simulations and joint simulations. Set `VERBOSITY=quiet|normal|verbose` on Make or `--verbosity` on the CLI. Normal prints periodic counts and the final report paths. During benchmark simulation a failed work item is recorded with its identity, independent simulations continue, and the command returns an error after publishing the partial report. A trace preparation or infrastructure failure can prevent a batch from starting or finishing. `make sim-plots` uses the saved reports directly.

### Spike traces

The simulator accepts the output of the existing `make spike-trace` target. Put its build output inside the simulator directory. The target invokes Spike with `-l --log-commits` and builds the application with `-DSPIKE_CHECK`.

```sh
make spike-trace PROJECT=hello_world BUILD_DIR="$PWD/build/simulation/trace_artifacts/manual"
riscv64-unknown-elf-nm build/simulation/trace_artifacts/manual/spike/main.elf | awk '$3 == "main" {print "0x" $1}'
```

Spike's reset ROM and LEN5 runtime initialization can still execute CSRs. Set `trace_start_pc` to the linked entry of the CSR-free region, for example the `main` address reported above. `trace_skip` can also skip a given number of dynamic records before searching for the start PC. Save this example as `python/system_level/spike.yaml`, adjusting the PC for your binary.

```yaml
workload:
  type: spike
  trace: ../../build/simulation/trace_artifacts/manual/sim-common/spike-trace.log
  trace_start_pc: 0x10228
  trace_stop_at_self_jump: true
  instructions: null
```

```sh
make sim-run CONFIG=python/system_level/spike.yaml SEEDS="42 43 44"
```

Trace paths are relative to the configuration file. The parser pairs each hart's disassembly and commit lines, uses the encoding for register dependencies, and reads addresses from the commit records. It also accepts disassembly-only or commit-only logs. It supports the modeled RV64 integer, M, common F/D and compressed forms. FP environment CSR accesses (`fflags`, `frm`, `fcsr`, used by soft-float routines) are modeled as in LEN5: a CSR instruction executes, and younger instructions do not dispatch until it commits as the oldest instruction (`dispatch_stall:csr_serialize`). It rejects other CSR, trap, fence, atomic and unsupported ISA operations in the selected region, reporting the PC and encoding. Consecutive PCs give branch direction and dynamic targets when available. `trace_stop_at_self_jump` optionally excludes the first standard-width `j .` and the remaining exit loop, as the repository's trace comparison does. Set a positive instruction limit to compare a prefix. A trace region starts with its live-in registers available.

## Benchmark runs

Use **Spike 1.1.0** to reproduce the validated setup. LEN5 pins commit `530af85d83781a3dae31a4ace84a573ec255fefa`. The build tested on all 18 enabled Embench benchmarks used that revision with `--enable-commitlog`. [LEN5 vendor lock](../../sw/vendor/riscv-isa-sim.lock.hjson)

The runner accepts other Spike builds if they support `--log-commits`, produce the commit-log format accepted by the parser, and support `--debug-cmd` for bounded trace capture.

Put Spike with commit logging enabled, its device-tree compiler if needed, and the LEN5 RISC-V cross-toolchain on `PATH`. `SPIKE`, `RISCV_EXE_PREFIX`, and `SPIKE_TIMEOUT` can override tool settings. `make sim-run PROJECT=hello_world` builds that application with `app-spike`. `make sim-run-benchmarks` defaults to Embench and builds with `benchmark-spike`. Both use LEN5's `SPIKE_CHECK` firmware and Spike memory map. Generated ELFs, logs and traces go to `BUILD_DIR/simulation/trace_artifacts/`. Benchmark runs require a space-free build path, as do LEN5's firmware Make targets.

`SUITE` selects the source suite. `BENCHMARKS` selects a space-separated list and takes precedence over `BENCHMARK`, which selects one benchmark. With neither set, the runner uses the stock LEN5 Embench selection, which excludes `minver`. The bundled CoreMark sources require a timer port before the existing firmware build can compile them.

The default configuration samples up to 3,000 instructions from the linked `main` of each benchmark. Spike first checks firmware completion, then a bounded debug run collects commit records for the sample. This keeps repeated full-trace logging out of short experiments. Set `workload.instructions: null` for a full trace. `workload.region: benchmark` (Embench, single-thread only) measures the timed `benchmark()` call the way `main` does with `mcycle`/`minstret`. It simulates `main` up to that call's return, so `initialise_benchmark()` and the `warm_caches` pass train predictors, caches and pipeline state. `simulation.warmup_instructions` is set per benchmark to the instructions before `benchmark()` is entered, and the trace ends after its return (`workload.trace_stop_after_call`), so verification is excluded. `workload.instructions` then applies only to random workloads. `workload.exclude_benchmarks` lists benchmarks to skip when the whole suite runs; benchmarks named in `BENCHMARKS` always run. The default `region: main` keeps the behavior above. A bounded benchmark sample with an automatically selected start PC uses the longest contiguous CSR-free region within the requested prefix if that prefix contains CSRs. The report gives the actual region, original limit and detected CSR positions. An explicit start PC or a full trace uses the strict parser on the selected region. Each benchmark reuses the same trace and timing samples across all enabled architectures for every paired seed.

## Timing and memory

### Unified integer reservation station

Append `_unified_rs` to any architecture name in `architectures.enabled` to compare the two reservation-station organizations under the same commit policy:

```yaml
architectures:
  enabled: [normal_ooo, normal_ooo_unified_rs, len5_ooo_commit, len5_ooo_commit_unified_rs]
execution:
  unified_issue_width: null  # Defaults to one issue per wrapper per cycle.
```

The other three variants are `basic_block_ooo_commit_unified_rs`, `ideal_commit_unified_rs`, and `ideal_commit_ooo_unified_rs`. The unified integer station has the sum of the three configured ALU, MUL, and DIV `rs_size` values, shared by both SMT threads. A unit with count zero contributes its configured capacity but has no execution lane. The station creates `max(ALU_count, MUL_count, DIV_count)` wrappers. For counts 3, 2, and 1, wrapper 0 has all three unit types, wrapper 1 has ALU and MUL, and wrapper 2 has ALU. The optional `unified_issue_width` caps total integer starts across wrappers. The ALU, MUL, and DIV `rs_issue_width` settings govern their separate stations. With a unified variant and `shared_rs` configured, that pool applies to the remaining unit classes. Dispatch and CDB widths retain their existing meanings.

Instructions enter the shared station without a wrapper assignment. In dispatch-age order, each ready instruction takes the available compatible wrapper with the fewest unit types, breaking ties by wrapper index. Each grant masks that wrapper for the rest of the cycle. A wrapper can start an ALU while its divider is still executing a previous instruction. The unified integer lanes honor their configured initiation intervals in both modes. Other statistical execution units retain the existing simplified lane model.

Each wrapper arbitrates one local result per cycle, choosing the oldest instruction among completed results still waiting for that port. If MUL and ALU in one wrapper finish in cycle 5, the older result can forward in 5 and wake a unified-station dependent for cycle 6. The other result can forward in 6 and wake its dependent for cycle 7. The CDB arbitrates independently with the existing policy. It may wake a consumer first and still handles ROB writeback. FP, branch, and memory stations receive integer results over the CDB.

At issue, each lane reserves a finite result slot until both the local port and CDB have served the result. The depth per functional unit is `ceil((max_execution_latency + 1) / initiation_interval) + 1` based on its configured latency distribution. The extra slot absorbs a queued completion. A full bank backpressures that lane and a squash releases only the affected thread's younger reservations. The simulator records unified RS occupancy and full-stall cycles, per-wrapper issue counts and utilization, local grants and delays, completion queue occupancy, and result-buffer stalls. These appear with existing execution-unit and CDB statistics in the CSV, JSON, and benchmark dashboard. Paired IPC ratios compare each unified variant with its separate counterpart.

The unified integer station is a proposed organization. LEN5's integer RTL instantiates separate arithmetic stations, each with local forwarding among its own lanes. A unified implementation would need shared age selection, compatible-wrapper grant masking, and result/tag fanout across the full station. The storage estimate includes the reserved result slots, tags, and control fields. It excludes combinational arbitration, wiring, and the synthesis cost of the extra ports.

### Unified RS with branch forwarding

Append `_unified_rs_branch_forwarding` to any of the five base commit architecture names. For example, enable `len5_ooo_commit_unified_rs` and `len5_ooo_commit_unified_rs_branch_forwarding` to compare the same commit policy and wrappers with and without the branch input. The same options apply to SMT and single-thread runs.

Each wrapper uses its existing local result grant to drive both the unified integer station and the Branch RS. An ALU, MUL, or DIV result granted in cycle N can supply branch or jump operands in that cycle, including operands of an entry dispatched in N. The branch can issue in N+1 when all its operands and its execution lane are ready. If older results delay the wrapper grant, a CDB broadcast may supply the operand first. The wrapper still sends at most one result per cycle. Branch results and integer-to-FP or integer-to-memory dependencies continue through the CDB, and resolution, writeback, retirement, and recovery use their existing pipeline phases.

The benchmark dashboard and reports compare each branch-forwarding variant with its corresponding unified-RS variant. Branch RS operand counts record dependencies satisfied by either path. Wakeup counts attribute each ready instruction to the path that supplied its final operand. The wakeup lead measures cycles from a direct wakeup to that producer's later CDB broadcast, for producers that broadcast during measurement. It measures the operand timing advantage before branch scheduling, which can still wait for an available lane. These statistics include speculative work. The storage estimate is shared with the unified variant because the added result fanout and operand selection are combinational. The existing LEN5 Branch RS takes incoming operands from the CDB. [Branch RS RTL](../../rtl/expipe/exec-units/branch_rs.sv)

### Pipeline and memory timing

Event-driven mode runs deterministic cycle phases and schedules execution completions and memory responses on heaps. The conventional ROBs complete the previous commit-stage batch and accept new completed entries before CDB arbitration. The basic-block ROB locally retires previous CDB results and reclaims or merges blocks. The pipeline then services stores, arbitrates the CDB, processes due execution and memory events, selects ready RS entries, and dispatches. The oldest eligible RS entry wins subject to resource availability. The CDB holds completed requests when it runs out of lanes. Optional LEN5 priority serves stores first and walks batches of remaining source classes. Event logs can be enabled with `simulation.record_events`.

The ALU, multiplier, divider, and FP stations forward a nonfaulting execution result to same-thread dependents in their own station, including entries dispatched in the completion cycle. With one cycle of execution latency and selection in cycle 2, the result forwards locally in cycle 3 and the dependent can issue in cycle 4. The producer still broadcasts in cycle 4 or later for ROB writeback and consumers in other stations, which can issue from cycle 5 onward. The optional pooled RS shares capacity while retaining separate forwarding domains. Wakeup events from local forwarding have `source: local`. [Integer RS](../../rtl/expipe/exec-units/arith_rs.sv) · [FP RS](../../rtl/expipe/exec-units/arith_rs_fpu.sv)

Both execution modes support zero execution latency. Use `{type: fixed, value: 0}`, `{type: uniform, min: 0, max: 3}`, or `{type: weighted, values: [0, 1], weights: [0.8, 0.2]}` under `execution.units.<unit>.latency`. An instruction selected in cycle 2 with latency 0 finishes in cycle 2. A locally forwarded consumer can issue in cycle 3. The earliest broadcast is cycle 3, so a CDB-dependent consumer can issue in cycle 4 or later. Initiation intervals and separate memory service times still apply.

Statistical mode keeps the same seeded execution/memory samples, finite RS and memory queues, dispatch and per-RS widths, CDB, retirement and recovery rules. For units outside the unified integer wrappers, it models the configured number of starts each cycle and omits per-instance initiation-interval reservations. Quiescent single-thread runs can skip to the next timed event. Use event-driven mode when the other units' initiation intervals or lane utilization matter.

Loads independently sample the configured conditional L1, L2 and LLC miss rates. Latencies add for levels visited, including DRAM on an LLC miss, plus a sampled queue delay. They reserve a load-buffer entry at dispatch and an outstanding slot and, on an L1 miss, an MSHR at issue. The shared response bandwidth can add queueing beyond the sampled delay. The load buffer releases after its result broadcasts. A younger overlapping load waits for an older store's memory response. Unknown addresses conservatively alias. There is no store-to-load forwarding. Stores prepare their address/data, broadcast readiness, receive architectural authorization, and launch in program order through a bounded store queue. Responses preserve store visibility order. Simulation includes draining the final authorized stores.

## LEN5 RTL basic-block backend

Use `basic_block_rtl` with a single thread, event-driven simulation and separate
reservation stations. [rtl-block.yaml](config/rtl-block.yaml) selects the four-wide
LEN5 configuration, eight block slots, 128 physical registers and the TAGE G1
frontend. Run a small paired comparison from the checkout root with

```sh
make sim-run-benchmarks CONFIG=python/system_level/config/rtl-block.yaml \
  BACKENDS="basic_block_unified_prf@fe_tage_g1 basic_block_rtl@fe_tage_g1" \
  BENCHMARKS="crc32 statemate ud slre" SEEDS=1 JOBS=4 NO_PLOTS=1
```

Omit `BACKENDS` to run only the new backend. The benchmark runner uses
`SPIKE_CHECK` firmware and measures the warmed `benchmark()` call. The same
seed gives both backends the same execution samples. Division keeps the default
uniform 6–14 cycle distribution. The RTL backend models a separate address
generation cycle before the configured memory latency.

- Set `basic_block.merging.rtl_direction` to `backward` (default), `forward`
  or `none`. Backward merging absorbs a completed younger group after the older
  exit resolves. Forward merging absorbs a completed older group into its
  successor, which may still be open. Groups retain at most `max_active_blocks`
  originals. One pair can merge, one head can publish and one dead slot can be
  reclaimed per cycle. A publishing head cannot participate in a merge.
- A CDB grant wakes dependents immediately. The registered response updates
  the block and releases the ROB slot on the next cycle. Publication and
  ROB slot reuse can first see that update one cycle later. A registered
  redirect cancels younger results. Training waits for publication.
- `rs_issue_width` limits admissions to each station. The model keeps slots
  until result transfer, holds denied offers and arbitrates each CDB row by
  priority. Explicit static rows override the LEN5 default wiring.
  Set `execution.units.alu.rtl_rr: false` for fixed local ALU priority.

The model targets the configuration without allocation FIFOs. It tracks
addresses and producer identities. A covering store can forward to a load.
Unforwardable aliases conservatively split blocks. MMIO side effects and
partial-overlap replay are outside this timing model. FP flag reads wait for
older FP groups to publish. Storage reports reuse the unified PRF estimate.

## Independent frontend and unified PRF experiments (legacy IDs)

Use [config/independent.yaml](config/independent.yaml) for the proposed experiments. Each
`backend@frontend` creates an independent simulation. The bare backend names, old frontend
variants and default YAML retain their original policies. The new backend also works with
the old frontend variants. Select one or several IDs in `architectures.enabled` or on the CLI.

| Frontend ID | L0 | L1 | Direction |
|---|---|---|---|
| `fe_rtl` | per slot | current packed 14-bit column | GShare |
| `fe_per_slot` | per slot | distinct jumps, 16-bit column | reference |
| `fe_single_l0` | single | per slot | reference |
| `fe_single_l1` | per slot | single | reference |
| `fe_single_both` | single | single | reference |
| `fe_shared_offset` | per slot | shared extension | reference |
| `fe_tage_g1`, `fe_tage_g2`, `fe_tage_g4`, `fe_tage_g8` | per slot | per slot | TAGE, 1/2/4/8 slots per tag |
| `fe_tage_mixed` | per slot | per slot | TAGE, [4,4,4,4,2,2] |
| `fe_combined` | single | shared extension | TAGE, groups of 4 |
| `fe_tage_g2_budget`, `fe_tage_g4_budget`, `fe_tage_g8_budget` | per slot | per slot | larger grouped tagged banks |

Reference means `gshare_len5` unless the parent selects `tage_len5`. The table presets
inherit geometry. The example uses the RTL predictor sizes from
`rtl/packages/len5_config_pkg.sv` at `31649e1171932d9a76ac9d5477f80a901e805fc3`.
Experimental defaults include perfect instruction memory, 8-wide fetch, 4-wide
dispatch/CDB/commit, 32 ROB entries, seed 42, 16 blocks, 32 instructions and one
store per newly formed block, and 128 unified registers per thread. Production
`ISSUE_WIDTH` is 1. Change widths independently. Use F = 1, 2, 4 or 8 and set
BIM/GShare entries to F times the desired rows. Select only group sizes dividing F.

### Timing and table state

The new profiles model the compact steering evidence from `fetch_stage.sv`,
`fetch_target_encoder.sv` and `fetch_prediction_unit.sv`. L0 selects immediately.
The synchronous L1 and EBTB read the old state together. A hit reads its own way.
Selection starts at the physical entry slot before truncating the predicted prefix.
Predecode can use the followed indirect or one earliest eligible cached alternate.
A usable RAS prediction wins. Direct targets come from instruction immediates.
The model retains hit vectors for reporting and direction snapshots. Additional
indirect targets in those vectors are inaccessible to final selection. The existing
78-bit F=8 target packet is common to the experiments. No transport saving is claimed.

Direction lookup starts at raw response acceptance. A changed prefix with the same
successor rebinds younger trace positions without an extra redirect. For example,
a JAL from 0 to 16 in a four-slot block consumes one trace record instead of four.
Legacy variants can lose the trace position here. Direction errors still count
when PCs match. The new profiles also select the current weak-tagged alternate
policy (weak provider retained if a tagged alternate exists) and defer bank aging
on a training write. Older profiles keep their earlier defaults. CDB-time branch
resolution, sampled memory service, trace availability and opaque result tokens
remain simulator abstractions. Spike does not supply arbitrary wrong-path outcomes.
Identical seeds do not guarantee identical access sequences.

* `frontend.l0_btb.layout` and `l1_btb.layout` select persistent contents. A single
  exit learns the last usable taken CFI. A matching conditional updates on either
  outcome. Unrelated not-taken branches leave the resident alone. An unusable
  update clears the affected slot. L1 single keeps slot, kind and counter beside
  the directory to qualify training without another SRAM read. Its payload count
  includes those register bits once. Replacing a row clears all columns.
* Short offsets store [12:2] of signed modular instruction-PC displacements.
  Shared L1 uses 14 bits per slot and a separately masked 10-bit high part,
  owner slot and valid bit in each way. Its jump states merge JAL/JALR. It uses
  short, then signed [22:2], then EBTB. Only the owner can reconstruct the
  middle range (−4,194,304 through +4,194,300 bytes). Stale owners miss.
  `extension_displacements` counts changes of extension owner and
  `extension_owner_misses` counts stale lookup attempts.
* The separate direct-mapped EBTB uses the residual set bits and actual way,
  plus the slot for per-slot L1. At 128 sets, two ways, 64 words and F=8 the
  owner costs 5 bits per slot-based word or 2 for single. Full targets add 62.
  Set `frontend.l1_btb.split_target: true` to put absolute [12:2] in the L1
  payload and [63:13] in the EBTB. The packed RTL column needs its low field
  for kind/counter and rejects split mode. Zero entries disables the EBTB.
* `frontend.tage.tag_group_size` accepts a scalar or one integer per table.
  The new profiles require two U bits per resident tag. Slot j belongs to
  group floor(j/G) in its hashed row. Only the valid mask and 3-bit counters
  are private. A matching tag admits an invalid sibling even at U=3. A new
  tag requires an empty group or U=0, invalidates siblings and starts at U=0.
  Qualifying disagreements update U in training order. On a failed allocation
  above a provider the reference clears higher-bank U. Each aging write clears
  one plane of one row per bank once per 2,048 cycles after scrub, postponed
  while the write port is busy.
* Two recent writes per bank forward group tag/U and only the matching slot's
  counter. Saved resident tags plus group presence and allocation U are charged
  through the pipeline and BTQ. Another tag in the window suppresses a stale
  provider write or clear. Beyond eviction an old write can affect a new owner.
  `tage_stale_group_writes`, `tage_stale_allocations` and `tage_stale_clears`
  compare the chosen masks against an observational oracle. They never repair
  the prediction or add read bandwidth. This is a bounded approximation.

### Basic-block unified PRF

`basic_block_unified_prf` uses one free list per thread for x1–x31 and f0–f31.
Configure `basic_block.registers.unified_physical` (minimum 64), `max_active_blocks`,
`max_instructions` and `max_stores_per_new_block`. A branch closes its own
block. Dispatch splits before a store overflow, conflicting load or resource
deadlock. A sparse local map inherits without ownership. First write allocates,
subsequent writes revoke the previous writer and reuse the destination. Readers
latch the matching dynamic producer's result, including superseded producers.
CDB acceptance checks the live ROB identity and releases that slot. The writeback
stage checks pending ownership again next cycle. A CSR blocks younger dispatch until publication.

Per core, at most one eligible adjacent pair merges and one invalidated block
is reclaimed each cycle. A merge requires a validated older exit, a completed
younger block, no outstanding conflicting destination write, safe stores and
no known fault. It retains the older starting checkpoint. Recovery cuts the
younger suffix immediately. Reclamation can stall later allocation independently
of redirect latency. `commit_width` limits groups published per cycle, including
across SMT threads. Store authorization and safe BTQ release wait for publication.
The older basic-block backend remains selectable with its own retirement model.

An injected fault at the oldest block restarts at its first instruction from
the confirmed maps, history and RAS. Replay conservatively serializes conventional
renaming through one speculative map and an in-order ROB. Each older instruction
commits once. For [store, faulting load], only the replayed store is authorized,
and it drains before the precise exception. The simulator stops with a precise
exception rather than executing a trap handler. The exception tests inject faults,
since a successful trace does not contain faulting speculative instructions.

### Reproduce and compare

Run from the checkout root. The CLI accepts any of the names in the table.
The example is a focused 19-run matrix, including fixed geometry, three
approximate budget matches, backend controls and a combined design.

```sh
cfg=python/system_level/config/independent.yaml
make sim-test
PYTHONPATH=python python3 -m unittest discover -s python/system_level/tests -p test_independent.py -v
make sim-run CONFIG="$cfg" JOBS=4 RUN_NAME=independent
PYTHONPATH=python python3 -m system_level simulate --config "$cfg" --jobs 4 \
  --architectures len5_ooo_commit@fe_tage_g1 len5_ooo_commit@fe_tage_g4_budget \
  basic_block_unified_prf@fe_combined --name budget-example
make sim-plots INPUT=build/simulation/single/independent/statistics.json
# Full workload campaign requires the firmware toolchain and Spike.
make sim-run-benchmarks CONFIG="$cfg" SUITE=embench JOBS=4 SEEDS=3 RUN_NAME=independent-suite
```

Use the actual printed directory if an existing name acquired a numeric suffix.
The raw JSON contains per-seed counters, samples, occupancy and storage. See
`configs/point-0/<backend>@<frontend>.yaml` for resolved parameters,
`comparison.csv` for aggregated metrics, `dashboard.html` for the offline comparison
and `plots/independent/` for IPC and MPKI versus modeled total storage.

For the bounded trace checks below, point `root` at the matching prebuilt artifacts.

```sh
python3 - <<'PYTHON'
from pathlib import Path
import yaml
root = Path("build/simulation/trace_artifacts/benchmarks-embench-12").resolve()
for name, count in [("wikisort", 3000), ("sglib-combined", 10500)]:
    c = yaml.safe_load(Path("python/system_level/config/independent.yaml").read_text())
    c["workload"] = dict(type="spike", instructions=count, trace_start_pc=66088,
                         trace_stop_at_self_jump=True, trace=str(root/name/"spike-trace.log"),
                         elf=str(root/name/"spike/main.elf"))
    Path(f"build/simulation/{name}-window.yaml").write_text(yaml.safe_dump(c))
PYTHON
for name in wikisort sglib-combined; do
  make sim-run CONFIG=build/simulation/$name-window.yaml JOBS=4 RUN_NAME=$name-window
done
```

### Storage and bounded qualification

Use `predictor_hardware.layouts.selected.memories` for the chosen implementation.
The older `current` and `optimized` layouts remain historical comparisons.
Each memory reports logical word width, instances, depth, array bits and held
outputs. Directories, replacement, bypass, pipeline and control registers are
separate items. The EBTB word splits into owner and target. A single-exit L1
sums `l1_exit` and `l1_data`. Its `logical_payload_bits` is an inclusive subtotal.
Shared L1 uses 14F + 11 + log2(F) logical bits per way per set. The optional
equal-column padding is reported separately. Assumed macro rounding and area
estimates are separate from the logical bit comparisons. The integrated
`storage.total_bits` includes the backend, with the branch station counted
once by the generic station model. Block control, checkpoints and PRF
writeback are modeled layouts. Python object references, diagnostic shadow
state and dynamic token values do not add hardware bits.

For F=8, L0 data costs 960 bits per-slot or 144 single. L1 data costs 32,768
per-slot, 4,864 single, 32,256 shared, or 28,672 for the existing packed RTL.
The shared-offset proposal is therefore **larger** than the packed RTL L1.
Tagged bank bits are rows × ((F/G) × (tag width + 2) + F × (1 + counter width)).
Add the 4,096-bit BIM once. The grouped update model charges one saved
tag and presence bit per grouped bank plus two allocation U bits per
conditional snapshot. These affect the BTQ union width only when it grows
past the jump payload. With the six default banks the extra snapshot is 56 bits.

The following are single-seed checks with LEN5 OoO commit, 3,001 available
sglib-combined instructions starting at 0x10228, no warm-up. All rows use
the same trace, hardware resources and measurement boundary except for the
named table changes. The last three rows change bank depths in adjacent
pairs. Their total-bit differences from G1 are −151, −3,324 and −2,863.
Deeper tables also change scrub time.

| Frontend | U bits | Direction array bits | Total bits | Cycles | IPC | Branch MPKI |
|---|---:|---:|---:|---:|---:|---:|
| fe_per_slot | — | 4,096 | 95,527 | 8,795 | 0.3412 | 152.95 |
| fe_single_l0 | — | 4,096 | 94,711 | 8,794 | 0.3413 | 152.95 |
| fe_single_l1 | — | 4,096 | 67,167 | 8,797 | 0.3411 | 152.95 |
| fe_single_both | — | 4,096 | 66,351 | 8,793 | 0.3413 | 152.95 |
| fe_shared_offset | — | 4,096 | 95,011 | 8,795 | 0.3412 | 152.95 |
| fe_tage_g1 | 16,384 | 118,784 | 211,941 | 4,608 | 0.6513 | 50.98 |
| fe_tage_g2 | 8,192 | 77,824 | 174,917 | 4,608 | 0.6513 | 50.98 |
| fe_tage_g4 | 4,096 | 57,344 | 154,317 | 4,627 | 0.6486 | 51.65 |
| fe_tage_g8 | 2,048 | 47,104 | 144,017 | 4,608 | 0.6513 | 51.32 |
| fe_tage_mixed | 5,120 | 62,976 | 159,993 | 4,627 | 0.6486 | 51.65 |
| fe_combined | 4,096 | 57,344 | 152,985 | 4,624 | 0.6490 | 51.32 |
| fe_tage_g2_budget (128/512/128) | 12,288 | 114,688 | 211,790 | 4,734 | 0.6339 | 53.65 |
| fe_tage_g4_budget (256/256/512) | 8,192 | 111,616 | 208,617 | 4,620 | 0.6496 | 51.65 |
| fe_tage_g8_budget (256/512/512) | 5,120 | 112,128 | 209,078 | 4,658 | 0.6443 | 51.65 |

* On this window G4 replaced 17 groups, lost 10 valid siblings and
  recorded three blocked candidates. G4-budget and G8-budget each recorded
  one stale allocation. No stale provider writes or clears were observed
  here. The directed test deliberately exceeds the forwarding window.
* Holding `fe_per_slot` fixed, normal OoO took 8,907 cycles. Both block
  backends took 7,790 cycles (0.3852 IPC, 150.62 MPKI). The unified backend
  used 108,169 modeled bits versus 119,603 for the existing block model.
  With `fe_combined` the unified backend took 3,925 cycles (0.7646 IPC,
  54.32 conditional and total MPKI). L0/L1 coverage was 50.8%/96.8%
  and stage accuracy 82.0%/85.1%. There were 319 L1 corrections, 191
  predecode corrections, 163 backend flushes and 50 dropped BTQ admissions
  out of 1,006. Mean occupancy was 69.30 PRF registers, 5.68 ROB entries
  and 3.44 blocks. There were 30 ROB-full and five block-capacity stalls,
  464 merges, zero physical block reclaims and no exception replay.
  The default frontend holds wrong-path work out of dispatch. Use directed
  recovery tests to exercise physical reclamation.
* On the 3,000-instruction wikisort prefix the LEN5 per-slot and shared
  profiles both took 2,708 cycles. All 371 EBTB writes moved to the
  shared extension, with no displacement of another owner. The directed
  80-transfer `far_loop(40)` on the unified backend instead produced
  78 physical conflicts and 80 EBTB writes, including with shared offsets.
  For the 3,000-instruction synthetic mix, LEN5 per-slot took 6,984 cycles
  and unified PRF per-slot took 6,219. These short checks do not establish
  sustained performance or clock frequency.

IPC divides measured commits by cycles. MPKI uses 1,000 times mispredictions
of measured dynamic CFIs divided by all measured commits. BTB coverage is
available hits per measured CFI with a known outcome. Stage accuracy includes
fallback, counting direction and taken-target agreement. TAGE speculative
hit/provider rates use valid conditional lookups, including replayed lookups.
Distinct valid/useful tag counts at G1 are final unique (row, tag) pairs per
physical row. Conflict and redirect counts are activity, including speculative
work. BTQ drop rate divides dropped by allocated plus dropped. Pressure uses
cycle samples and dispatch stalls. Replay work counts replay dispatches.
Block retirement utilization counts published groups per available commit slot.

Starting regression passed 256 tests. The extended suite passed 278.
The focused RTL benches `bp_l0_tb`, `bp_l1_tb`, `bp_tage_tb`,
`bp_tage_aging_tb` and `fetch_compact_targets_tb` passed separately.
With legacy weak selection and aging held fixed, the seeded G1 control
matched the starting revision's events, tagged contents and training counters
on 2,234 instructions (3,931 cycles, 485 training operations, 242 allocations).
This checks a specific stream. It does not prove cycle equivalence for every
input. Rebuilding firmware was unavailable without `riscv64-unknown-elf-gcc`.
The comparison used saved ELF and Spike trace pairs.

### Version B and fetch-start keys

These are optional simulator experiments. The existing unsuffixed designs still use
their original keys. Version B keeps all six tagged banks and the full per-slot BIM.
Select `fe_tage_single_table_<direction>_<exit>`. The alias `fe_tage_single_table`
always resolves to `fe_tage_single_table_weak_alt_first`. To choose the policies
separately in YAML, use `fe_tage_single_table_configured`. For example, these two
runs use the same policy with different keys.

```yaml
architectures:
  enabled:
    - len5_ooo_commit@fe_tage_single_table_configured
    - len5_ooo_commit@fe_tage_single_table_configured__all_fetch_start
frontend:
  fetch_width: 8
  tage: {direction_policy: weak_alt, exit_policy: first}
```

The example uses the simulator's default table depths. Use `config/independent.yaml`
for the 128/128/256/256/128/128-row geometry below. Individual fields under
`frontend` are `l0_pc_mode`, `l1_pc_mode` and `tage_pc_mode`. Each defaults to
`bundle` and also accepts `fetch_start`. Explicit suffixes set all three modes
and take precedence over the parent. Named runs normalize to a policy, optional
layout and optional PC suffix before scheduling. Equivalent aliases share one run.

| Suffix | L0 | L1 | Tagged banks |
|---|---|---|---|
| none, default settings | bundle | bundle | bundle |
| `__l0_l1_fetch_start` | start | start | bundle |
| `__tage_fetch_start` | bundle | bundle | start |
| `__all_fetch_start` | start | start | start |

Use `__l0_fetch_start`, `__l1_fetch_start`, `__l0_tage_fetch_start` or
`__l1_tage_fetch_start` for the other combinations. `fe_l0_l1_fetch_start`,
`fe_tage_fetch_start` and `fe_all_fetch_start` abbreviate `fe_tage_g1` with
the corresponding suffix. For G1 or version B, put `__single_both`,
`__single_l0`, `__single_l1`, `__shared_offset` or `__combined` before the
PC suffix to select those BTB layouts. Here `__combined` selects single L0
and shared-offset L1 only. The existing `fe_combined` retains its grouped TAGE.

**Keys and retention.** For F aligned 32-bit slots the RTL-compatible tables
use `fetch_pc >> (2 + log2(F))` or `fetch_pc >> 2`. The original `Bundle.pc`
survives via `Fetched.source` through BTQ drain. The branch PC still selects
the physical slot and displacement base. For example, `0x1000` and `0x1014`
share bundle key `0x80` at F=8 but select start keys `0x400` and `0x405`.
A branch at `0x1018` uses slot 6 in both. The saved lookup coordinates use
one incoming history and the selected request key. BIM and GShare indexing
stay unchanged. The older exploratory hash retains its original per-instruction
input in baseline mode.

With fixed index and tag widths, using the three low bits drops the top three
previously distinguished PC bits. For the measured configuration, L0 changes
from bits [16:5] to [13:2] and L1 from [29:5] to [26:2]. Fully aligned starts
can select just 16 of 128 L1 sets. TAGE applies its existing folded-history XOR
after choosing the input, so row concentration also depends on history.
Physical EBTB ownership uses the selected L1 set and actual way, plus the
physical slot for per-slot L1. The full-source experiment also retains the
start bits in the owner when L1 uses start keys.

**Direction and prefix.** Each version B table reads one record per request.
Its combined tag and slot identify a single provider candidate. Different banks
can serve different slots. A wrong slot competes for replacement like a tag miss.
The two recent writes per bank forward by row and compare the combined identity
for provider writes. Allocation uses the forwarded resident U. As in G1,
failed-allocation pressure and periodic maintenance clear U by physical location.
No extra live read or generation table is assumed. Beyond the bypass window,
stale writes remain possible and the existing diagnostic counters report them.

* `raw` uses the longest matching provider. `weak_alt` takes the next shorter
  matching bank's raw prediction or BIM when the provider is 3 or 4. `weak_u0`
  additionally requires U=0. Without a provider all three use BIM.
* `first` chooses the earliest locally taken conditional. `longest` ranks
  by the history length actually used (BIM zero). `confidence` ranks unsigned
  counter values in ascending order by scores [3,2,1,0,0,1,2,3] for TAGE
  and [3,0,0,3] for BIM. Ties favor the earlier physical slot. This heuristic
  does not use U. Jumps and faults bound the search.
* Earlier conditionals remain in the prefix with effective NT. History, recovery
  and committed MPKI follow that prefix. Allocation and usefulness comparisons
  retain the original local direction. Only reached branches can score or train.
  The model assumes unchanged lookup latency for the key mux, bank-to-slot
  comparisons, priority selection and optional rank comparison.

**Logical bits.** At F=8 the record contains valid, tag, 3 slot bits, a 3-bit
counter and 2 U bits. Slot width is zero at F=1. Row widths 16/16/17/17/18/18
give 17,408 tagged bits including 2,048 U bits. BIM adds 4,096 bits for
21,504 array bits (2.625 KiB) in every policy. The selected direction ledger
also includes 118 registered output bits and 653 other register bits, versus
688 and 653 for G1. The bypass reuses its column ID for the stored slot.
The 78-bit steering packet stays unchanged.

The original start PC remains available through the bundle spills. After
decode we charge one extra start slot per lane in the two decoded spills,
each IQ record and each BTQ record whenever any active table uses start keys.
At F=8, IQ=16, BTQ=16 this costs 3 × (16 + 16 + 16) = 144 bits once across
levels. Longest and confidence reserve one local-direction bit per lane in
the six fetch/decode spill bundles and per IQ entry (64 bits here). The BTQ
conditional payload grows by one bit within the existing jump union width.
Scores, source histograms, full alias shadows and simulator object references
add no hardware storage. These are logical counts, with no timing or area claim.

#### Reproduction

From the repository root, the fixture emits a directed Spike-format trace
and a YAML file derived from `config/independent.yaml`. The optional
`--sglib-dir` uses the same prebuilt binary and region as the preceding
qualification. Omit that option and the second run when those files are absent.

```sh
make sim-test
py=python/system_level/.venv/bin/python
$py python/system_level/tests/version_b_trace.py --events \
  --sglib-dir build/simulation/trace_artifacts/benchmarks-embench-12/sglib-combined
make sim-run CONFIG=build/simulation/vb.yaml RUN_NAME=tage-b-interior JOBS=4 NO_PLOTS=1
make sim-run CONFIG=build/simulation/vb-sglib.yaml RUN_NAME=tage-b-sglib JOBS=4 NO_PLOTS=1
for name in tage-b-interior tage-b-sglib; do
  make sim-plots INPUT=build/simulation/single/$name/statistics.json PLOT_PRESET=essential
done
# One mixed-key example
PYTHONPATH=python $py -m system_level simulate --config build/simulation/vb.yaml \
  --architectures len5_ooo_commit@fe_tage_single_table_raw_longest__single_l0__l1_tage_fetch_start \
  --name vb-mixed --no-plots
# Optional 9 × 4 plus G1, regenerating the build-local YAML
$py python/system_level/tests/version_b_trace.py --full
make sim-run CONFIG=build/simulation/vb.yaml RUN_NAME=vb-full JOBS=4
```

Each standard matrix schedules 13 runs, reusing the bundle-key weak_alt_first
result. The runner writes per-ID resolved YAML in `configs/point-0`, per-seed
CSV, JSON and the storage scatter plot in `plots/independent`. Repeated run
names gain a numeric suffix. With `--events`, check dynamic identities in
each output directory, allowing for work-pointer retirement order.

```python
from pathlib import Path
import json
for name, length in (("tage-b-interior", 3585), ("tage-b-sglib", 3001)):
    runs = list(Path("build/simulation/single", name, "individual_runs").rglob("*.json"))
    assert len(runs) == 13
    for path in runs:
        r = json.loads(path.read_text())
        assert r["committed"] == length
        assert sorted(e["index"] for e in r["events"] if e["event"] == "commit") == list(range(length))
```

#### Bounded results

Both matrices used seed 42, `len5_ooo_commit`, single-exit L0 (8 fully
associative entries), single-exit L1 (128 sets × 2 ways), EBTB 64, a perfect
I-cache and the widths above. D is the synthetic trace with 3,585 instructions.
S is the available `sglib-combined` Spike window with 3,001 instructions,
ending at the stop marker. No warm-up was excluded. All 26 runs passed the
commit-index check. These single-seed results describe the two windows only.

Each performance cell gives **cycles / IPC / committed conditional MPKI**.
Redirects count L1 / predecode / backend events. Total logical model bits
include the backend and the extra metadata column. The last three rows use
weak_alt_first with the indicated start keys. All preceding rows use bundle keys.

| Design | D | D redirects | S | S redirects | Bits | Extra |
|---|---|---|---|---|---:|---:|
| g1 | 14763 / 0.2428 / 151.74 | 0 / 954 / 1344 | 4634 / 0.6476 / 51.65 | 146 / 250 / 155 | 182765 | 0 |
| raw_first | 14723 / 0.2435 / 150.91 | 0 / 949 / 1341 | 4729 / 0.6346 / 53.32 | 147 / 303 / 160 | 84915 | 0 |
| raw_longest | 14409 / 0.2488 / 140.59 | 0 / 968 / 1304 | 4637 / 0.6472 / 51.65 | 137 / 281 / 155 | 84979 | 64 |
| raw_confidence | 14300 / 0.2507 / 136.4 | 0 / 988 / 1289 | 4680 / 0.6412 / 53.32 | 134 / 295 / 160 | 84979 | 64 |
| weak_alt_first | 14427 / 0.2485 / 139.19 | 0 / 1015 / 1299 | 4542 / 0.6607 / 49.98 | 141 / 275 / 150 | 84915 | 0 |
| weak_alt_longest | 14556 / 0.2463 / 142.82 | 0 / 1019 / 1312 | 4561 / 0.658 / 50.32 | 143 / 275 / 151 | 84979 | 64 |
| weak_alt_confidence | 14160 / 0.2532 / 130.26 | 0 / 1034 / 1267 | 4584 / 0.6547 / 50.98 | 139 / 241 / 153 | 84979 | 64 |
| weak_u0_first | 14473 / 0.2477 / 140.86 | 0 / 1016 / 1305 | 4542 / 0.6607 / 49.98 | 141 / 275 / 150 | 84915 | 0 |
| weak_u0_longest | 14384 / 0.2492 / 137.8 | 0 / 1015 / 1294 | 4561 / 0.658 / 50.32 | 143 / 275 / 151 | 84979 | 64 |
| weak_u0_confidence | 14165 / 0.2531 / 131.1 | 0 / 1017 / 1270 | 4584 / 0.6547 / 50.98 | 139 / 241 / 153 | 84979 | 64 |
| start l0_l1 | 13736 / 0.261 / 133.61 | 0 / 571 / 1279 | 4468 / 0.6717 / 48.32 | 272 / 235 / 145 | 85059 | 144 |
| start tage | 14251 / 0.2516 / 132.5 | 0 / 1049 / 1275 | 4487 / 0.6688 / 48.65 | 159 / 262 / 146 | 85059 | 144 |
| start all | 13665 / 0.2623 / 130.26 | 0 / 640 / 1267 | 4329 / 0.6932 / 45.65 | 261 / 198 / 137 | 85059 | 144 |

For the directed trace, weak_alt_confidence had the highest bundle-key IPC.
On S the two weak policies tied for the highest IPC with first. Enabling
all start keys with weak_alt_first reduced S by 213 cycles, despite more L1
corrections. Aligned L1 set use fell from 30 to 16 while interior L1 coverage
rose from 44.3% to 58.4%. The direct-mapped EBTB had no measured ownership
miss in either matrix. The split-target collision test exercises that path.

<details>
<summary>Local direction and exit decisions</summary>

Multiple counts decisions with at least two local T candidates over finalized
bundles with at least one eligible conditional and a usable lookup. Forced
counts earlier T-to-NT overrides. Both include speculative work. Slot conflicts
count same-tag, different-slot bank comparisons at conditional lookup.
All other columns score only measured reached conditionals with direction
metadata. Good/bad is the subset of forced decisions that helped/hurt.
Weak counts weak provider disagreements with the raw alternate. Alt is correct
over selected alternates. Errors are local/effective direction errors, excluding
initialization fallback. A branch that actually takes ends outcome attribution.

| Run | Design | Multiple | Forced | Good/bad | Weak | Alt | Errors | Slot conflicts |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| D | raw_first | 1494/4439 | 0 | 0/0 | 255 | — | 529/529 | 18780 |
| D | raw_longest | 1714/4220 | 1273 | 25/17 | 216 | — | 500/492 | 17740 |
| D | raw_confidence | 1264/4081 | 766 | 80/43 | 206 | — | 514/477 | 17017 |
| D | weak_alt_first | 1413/4219 | 0 | 0/0 | 214 | 237/415 | 487/487 | 16422 |
| D | weak_alt_longest | 1301/4191 | 1061 | 15/10 | 236 | 248/460 | 505/500 | 18048 |
| D | weak_alt_confidence | 1331/4012 | 827 | 58/47 | 205 | 217/379 | 466/455 | 16623 |
| D | weak_u0_first | 1376/4207 | 0 | 0/0 | 217 | 240/421 | 493/493 | 16955 |
| D | weak_u0_longest | 1291/4136 | 1053 | 13/12 | 210 | 242/421 | 483/482 | 17583 |
| D | weak_u0_confidence | 1315/4031 | 827 | 56/47 | 216 | 215/370 | 467/458 | 16636 |
| D | start l0_l1 | 1277/4321 | 0 | 0/0 | 209 | 258/426 | 468/468 | 17878 |
| D | start tage | 1701/4217 | 0 | 0/0 | 212 | 262/411 | 463/463 | 8755 |
| D | start all | 1284/4244 | 0 | 0/0 | 214 | 268/431 | 456/456 | 7680 |
| S | raw_first | 146/1323 | 0 | 0/0 | 54 | — | 158/158 | 1820 |
| S | raw_longest | 132/1322 | 18 | 4/3 | 58 | — | 154/153 | 1710 |
| S | raw_confidence | 124/1332 | 29 | 5/7 | 58 | — | 156/158 | 1867 |
| S | weak_alt_first | 106/1333 | 0 | 0/0 | 72 | 88/146 | 148/148 | 1673 |
| S | weak_alt_longest | 106/1341 | 5 | 1/0 | 71 | 83/141 | 150/149 | 1712 |
| S | weak_alt_confidence | 104/1361 | 24 | 5/10 | 90 | 92/147 | 146/151 | 1678 |
| S | weak_u0_first | 106/1333 | 0 | 0/0 | 72 | 88/146 | 148/148 | 1673 |
| S | weak_u0_longest | 106/1341 | 5 | 1/0 | 71 | 83/141 | 150/149 | 1712 |
| S | weak_u0_confidence | 104/1361 | 24 | 5/10 | 90 | 91/146 | 146/151 | 1678 |
| S | start l0_l1 | 111/1314 | 0 | 0/0 | 91 | 105/158 | 142/142 | 2034 |
| S | start tage | 132/1323 | 0 | 0/0 | 81 | 82/132 | 144/144 | 843 |
| S | start all | 121/1292 | 0 | 0/0 | 66 | 96/135 | 134/134 | 852 |

</details>

<details>
<summary>Entry mix and conflicts for weak_alt_first</summary>

A/I denotes aligned/interior. Frequency is the share of accepted requests,
including speculative work. L0/L1 hits divide usable hits by reached CFIs.
TAGE hits divide provider hits by post-scrub conditional lookups, including
speculation. Exit is the percentage of reached taken transfers predicted taken
to the correct target. Sets count distinct L1 indices (L0 has one set). Rows
list distinct readable TAGE rows in bank order. Replacements list L0/L1 row
evictions then L0/L1 changes of exit within a row, attributed to the training
request. T conflicts count occupied nonmatching tagged records across bank and
conditional-slot comparisons, including the slot conflicts shown above.
No BTB diagnostic partial-tag aliases were observed. All rates are percentages.

| Run | Start keys | Entry | Requests | Frequency | L0/L1/TAGE hits | Exit | Sets | Rows | Replacements | T conflicts |
|---|---|---|---:|---:|---|---:|---:|---|---|---:|
| D | none | A | 9915 | 81.9 | 59.3/59.3/48.8 | 10.8 | 8 | 4/16/244/256/128/128 | 0/0/233/233 | 16742 |
| D | none | I | 2189 | 18.1 | 24.5/24.5/65.9 | 86.1 | 2 | 4/16/235/255/128/128 | 0/0/405/405 | 3424 |
| D | l0_l1 | A | 9202 | 77.5 | 75.2/75.2/48.0 | 10.1 | 8 | 4/16/247/256/128/128 | 0/0/155/155 | 16193 |
| D | l0_l1 | I | 2676 | 22.5 | 90.2/90.2/56.1 | 90.4 | 4 | 4/16/242/256/128/128 | 0/0/44/44 | 4521 |
| D | tage | A | 9792 | 82.2 | 58.7/58.7/38.3 | 11.2 | 8 | 8/30/229/256/128/128 | 0/0/241/241 | 16870 |
| D | tage | I | 2126 | 17.8 | 25.0/25.0/86.5 | 92.4 | 2 | 6/16/223/256/128/128 | 0/0/397/397 | 2440 |
| D | all | A | 9127 | 77.7 | 75.5/75.5/37.7 | 11.6 | 8 | 8/30/235/256/128/128 | 0/0/159/159 | 15147 |
| D | all | I | 2622 | 22.3 | 94.0/94.0/77.6 | 93.5 | 4 | 6/16/236/256/128/128 | 0/0/24/24 | 2811 |
| S | none | A | 1436 | 47.7 | 61.4/69.8/37.9 | 90.0 | 30 | 18/24/90/219/127/128 | 40/0/11/20 | 2011 |
| S | none | I | 1574 | 52.3 | 42.6/44.3/52.1 | 68.8 | 18 | 19/28/131/217/128/128 | 17/0/32/39 | 971 |
| S | l0_l1 | A | 1406 | 48.6 | 57.9/73.6/31.1 | 90.9 | 16 | 18/24/89/211/128/128 | 58/0/7/12 | 2040 |
| S | l0_l1 | I | 1485 | 51.4 | 44.0/58.5/51.8 | 71.9 | 39 | 19/28/131/224/128/128 | 47/0/5/7 | 1209 |
| S | tage | A | 1402 | 47.9 | 61.8/69.5/36.7 | 91.9 | 30 | 29/43/105/204/127/128 | 40/0/11/20 | 1165 |
| S | tage | I | 1527 | 52.1 | 42.7/44.3/50.1 | 67.5 | 18 | 43/58/129/225/128/128 | 17/0/32/39 | 800 |
| S | all | A | 1363 | 49.4 | 57.0/73.3/33.7 | 93.2 | 16 | 29/42/94/198/127/127 | 58/0/7/12 | 1200 |
| S | all | I | 1398 | 50.6 | 43.9/58.4/51.6 | 72.5 | 39 | 43/59/125/225/128/128 | 47/0/5/7 | 848 |

</details>

The two-entry bypass is a material modeling limit. Across S, 27 provider
writes differed from the fresh-state diagnostic (three in G1, 24 across the
12 B runs). Seven BTQ drops occurred across S. Both counts were zero on D.
The oracle neither corrects stale writes nor authorizes new ones. The focused
tests cover the same-tag slot race inside and outside the window. The original
278 tests and 15 follow-up tests passed. A 650-instruction seed-42 comparison
against the pre-edit working tree at `31649e1171932d9a76ac9d5477f80a901e805fc3`
matched cycle counts and full event streams for all 19 prior configurations
in `independent.yaml`. This comparison checks simulator regression only.

### Two-record Version B and Exit TAGE

Select either family in `architectures.enabled` or pass its full ID to
`--architectures`. Both use the same layout and PC suffixes as Version B.
For example, this selects bundle keys for the first design and changes only
the tagged key for the second.

```yaml
architectures:
  enabled:
    - basic_block_ooo_commit@fe_tage_two_record_raw_first__single_both
    - basic_block_ooo_commit@fe_tage_exit__single_both__tage_fetch_start
frontend:
  fetch_width: 8
```

Both presets use the six reference banks (128/128/256/256/128/128 rows,
histories 2/4/8/16/32/64, tags 7/7/8/8/9/9) and a full 256 × 8 × 2 BIM.
Use the reference geometry explicitly for an older Version B control, as in
[the study YAML](config/tage-b-embench-len5-eu-rob64-prf96.yaml).
Each bank supplies one row at the existing lookup latency. The request PC
and incoming history determine the saved coordinates, including after a
redirect. The PC inputs are `fetch_pc >> 5` or `fetch_pc >> 2`. The BIM index
and target path are unchanged. The parity, slot comparisons and longest-hit
selection are assumed to fit the same cycle.

**Two records.** `fe_tage_two_record` resolves the configured direction and exit
policies (default `weak_alt_first`). Explicit `fe_tage_two_record_<direction>_<exit>`
supports the same nine choices as Version B. In increasing history order, masks
1, 2, 4, 3, 5, 6 select a record by parity of the masked physical slot. The
parity recovers the lowest masked bit omitted from its two-bit code. Both
records may hit, sharing one tag and one U. A same-tag empty record inherits U.
An occupied collision requires U=0. Replacing the tag invalidates the entire
old pair. Local decisions train each reached conditional even when path
selection suppressed a local taken prediction.

**Exit TAGE.** `fe_tage_exit` selects the longest tagged hit naming a conditional
in the active suffix before a jump or fault. Confidence never gates a hit.
The next eligible tag, or earliest BIM taken slot if absent, supplies the
alternate. With no eligible hit BIM chooses the exit. Earlier branches predict
NT. The resolving BTQ record carries the original bundle through
`Fetched.source`, the physical slot, winning and alternate exits, and whether
this is the last legal conditional. Each reached, admitted conditional trains
BIM. Only the first actual taken branch, the predicted exit proving NT, or
the final NT in a no-exit traversal trains the tagged banks. These cases
are mutually exclusive on the delivered path. A shorter unresolved prefix
produces no tagged update. BTQ confirmation, safe-head service and existing
client completion enforce ordering and single service. Dropping that decisive
record loses the update. Neither discarded records nor redirected requests
can finish it on the original bundle's behalf.

Confidence starts at 1, rises to 7 on a correct exit and drops once on error.
At zero the provider switches to the known earlier taken exit at 1 regardless
of U, or invalidates when no taken exit is known. Only a wrong prediction
with an actual taken exit can allocate, using the ordinary longer-bank mask
unless already retargeted. U changes only when exactly one of provider and
alternate is proven correct. A truncated suffix cannot prove a later exit
or no exit. Each bank retains two recent writes. They forward U across
siblings and check tag and slot for provider updates. A zero-confidence
invalidation remains visible only in that bounded bypass. Writes outside
the window can still be stale. Backing-table hazard checks are diagnostic.

**Logical storage in the limited comparison** includes 4,096 BIM bits in
the array column. The six row widths include two U bits per tag. Two-record
rows use tag width + 14 and the other two designs use tag width + 9.

| Design | Direction arrays | Read outputs | Other direction registers | Extra snapshot per conditional | BTQ entry | Extra transport and BTQ bits |
|---|---:|---:|---:|---:|---:|---:|
| Version B | 21,504 | 118 | 653 | 0 | 103 | 144 |
| Two-record | 26,624 | 148 | 653 | 74 | 159 | 5,776 |
| Exit | 21,504 | 118 | 653 | 83 | 168 | 6,496 |

The last column includes 144 start-slot bits in all three designs.
Conservative delayed-write snapshots reserve six resident identities
(tag plus four bits per bank) and two allocation U bits. Two-record saves
group validity and the selected record's valid/code. Exit saves validity
and physical slot, plus two optional exit IDs and a last-conditional flag.
The charge is 64 lane records times snapshot width plus the actual widening
of 16 BTQ unions. The BTQ column overlaps this total. The two-record test
with 128 rows in every bank uses 20,992 array bits. These are model counts,
with no area or timing inference.

#### Limited cold comparison

From the repository root, use the existing cached `symbols.txt`, Spike
logs and ELFs in `build/simulation/trace_artifacts/benchmarks-tage-b-embench-len5-eu-rob64-prf96`.
The wrapper bypasses the full-call firmware runner. It refuses an existing
output directory. Use a fresh path for an intentional reproduction.

```sh
(cd python/system_level && PYTHONPATH=..:tests .venv/bin/python -B -m unittest $(printf 'test_%s ' record_tage version_b independent frontend decoupled tage_training predictor_hardware audit_corrections ebtb))
timeout -s KILL 600s env PYTHONPATH=python python/system_level/.venv/bin/python -B -m system_level.limited_records --output build/simulation/limited-records-reproduction
```

The run under `build/simulation/limited-records` saved `samples.csv` and
`status.json`. One worker processed all 39 samples in 23.23 seconds including
setup. The wrapper stops at 590 seconds inside the 600-second deadline.
No retries, detailed event logs, warm-up, fast-forward simulation or trace
generation. Each cold input begins at the first cached `benchmark` call
and stops at its return or 3,000 instructions. Each matched group reused
seed 42, the same input and timing samples, block OoO commit, ROB 64,
96 integer and 96 FP physical registers, single-exit bundle-key L0/L1,
fetch-start tagged keys and one-cycle direction latency. Both direction
models used raw/first. Contiguous published trace spans and matching
input digests verified equal work across designs (34,168 commits each).

**Preliminary results** in each cell follow Version B / two-record / Exit.
Conditional MPKI uses all commits. Exit accuracy scores reached decisive
requests with usable post-scrub metadata. Tag conflicts count occupied
mismatches per bank read on conditional-bearing requests. Slot counts
for the direction models count matching-tag wrong-slot comparisons per
conditional. Exit instead counts matching tags naming an ineligible slot.
Both conflict metrics include speculation. Redirects sum L1, final and
backend events. BIM pairs give helpful and harmful override counts when
only one exit choice was correct. A dash means no resolved comparisons.
Unseen suffixes never supply a ground truth.

| Benchmark | Commits | IPC | Cond. MPKI | Exit % | Tag conflicts | Slot conflicts | Redirects | BIM help∶harm |
|---|---:|---|---|---|---|---|---|---|
| aha-mont64 | 3000 | 0.7907/0.7907/0.8143 | 56.00/56.00/52.33 | 72.2/72.2/75.0 | 525/525/45 | 673/326/0 | 541/541/517 | 43∶42/43∶42/28∶10 |
| crc32 | 3000 | 0.9960/0.9960/0.9960 | 0.67/0.67/0.67 | 100.0/100.0/100.0 | 0/0/0 | 0/0/0 | 5/5/5 | —/—/— |
| cubic | 3000 | 1.3575/1.3575/1.3587 | 10.67/10.67/10.67 | 89.0/89.0/89.0 | 24/24/4 | 19/13/0 | 249/249/246 | 0∶1/0∶1/— |
| edn | 3000 | 1.3870/1.3870/1.3870 | 2.67/2.67/2.67 | 99.3/99.3/99.3 | 0/0/0 | 0/0/0 | 29/29/29 | —/—/— |
| matmult-int | 3000 | 1.8856/1.8856/1.8856 | 0.67/0.67/0.67 | 99.8/99.8/99.8 | 0/0/0 | 0/0/0 | 10/10/10 | —/—/— |
| nettle-aes | 3000 | 1.1128/1.1128/1.0830 | 6.67/6.67/9.67 | 88.2/88.2/81.2 | 0/0/2 | 210/85/0 | 48/48/51 | 6∶2/6∶2/— |
| nettle-sha256 | 3000 | 1.0608/1.0608/1.0608 | 3.33/3.33/3.33 | 66.7/66.7/66.7 | 0/0/0 | 0/0/0 | 17/17/17 | —/—/— |
| nsichneu | 2184 | 0.2885/0.2885/0.2866 | 185.44/185.44/186.36 | 28.3/28.3/28.0 | 1542/1543/52 | 157/76/0 | 2087/2087/2100 | 2∶0/2∶0/— |
| sglib-combined | 3000 | 0.8102/0.8062/0.7817 | 51.67/51.67/55.33 | 77.5/77.4/76.3 | 547/535/136 | 1027/504/0 | 518/534/572 | 29∶34/30∶37/18∶26 |
| slre | 3000 | 0.9363/0.9363/0.9146 | 31.33/31.33/32.67 | 72.5/72.5/71.4 | 216/216/28 | 175/59/0 | 523/523/551 | 16∶5/16∶5/7∶0 |
| st | 3000 | 0.9967/0.9967/0.9967 | 4.33/4.33/4.33 | 96.8/96.8/96.8 | 0/0/0 | 0/0/0 | 60/60/60 | 1∶2/1∶2/1∶2 |
| statemate | 401 | 0.6499/0.6499/0.6499 | 67.33/67.33/67.33 | 48.4/48.4/48.4 | 3/3/0 | 1/0/0 | 91/91/91 | —/—/— |
| ud | 1583 | 1.0006/1.0006/1.0360 | 49.27/49.27/46.11 | 65.2/65.2/68.1 | 22/22/1 | 25/14/0 | 226/226/204 | 8∶10/8∶10/6∶1 |

Geometric IPC was 0.94329 / 0.94293 / 0.94128. Relative to Version B
the others scored 0.99963× and 0.99787×. Pooled conditional MPKI was
29.68 / 29.68 / 29.97. Exit accuracy was 3046/3965, 3044/3963 and
3076/4005. The trace windows include initialization and two of the
benchmarks have fewer than 40 scored exits. They cannot establish a
steady-state ranking. The direction designs each flagged six provider
writes differing from the diagnostic live state (four on sglib-combined,
two on ud). Exit flagged zero identity mismatches, a narrower check that
does not exclude stale confidence or U. No additional table read repairs
these discrepancies.

## Packed Exit TAGE

Use `predictor.type: tage_exit` for the configurable model. The original
`fe_tage_exit` remains reproducible as `tage_exit_legacy`. The packed model
defaults to one way, longest history and conservative retargeting. The compact
keys `ways`, `policy`, `retarget_policy` and `nt_mode` resolve under `frontend.tage` as
`exit_tage_ways`, `exit_tage_policy`, `exit_tage_retarget_policy` and `exit_tage_nt_mode`.
In a profile, `ways` accepts an integer from 1 through 4 or one count per bank
in history order, e.g. `ways: [2, 2, 1, 1, 1, 1]`. The configured row depths
stay fixed. A sweep axis takes a list of choices, so wrap a vector in an outer
list there. The CLI accepts a uniform count.
The following rules describe the default `taken_only` control. See
[signed Exit TAGE](#signed-exit-tage) for the three experimental modes.

Each history bank reads one row at the existing lookup latency. Its W ways are
parallel independent records with valid, tag, physical exit slot, C and U.
There are W parallel valid/tag checks and at most one match. A matching tag
blocks duplicate installation even when the exit is outside the active suffix,
past a mandatory jump or fault, or not decoded as a conditional. There is no
direction field. Every valid eligible C from 1 to 7 predicts its stored exit.
The provider overrides BIM, earlier branches predict NT and the suffix is cut.
Rank by history alone, exact confidence then history, or confidence tier then
history. Tiers group C values 1–2, 3–5 and 6–7. Earlier slot and then lower bank
ID settle any ties. The next ranked candidate or earliest BIM-taken exit is
the alternate. With no hit, BIM, jumps, RAS and normal fall-through still apply.

At eight slots the hash input is the original request PC shifted by 5 for
`bundle` or 2 for `fetch_start`. BIM and both BTB keys stay independent.
For each table of 2^k sets the index XORs the low k input bits with k-bit
folded incoming history. The tag XORs the next tag-width bits with history
folded to that width. Halving the sets reduces k by one, so the index history
fold narrows and the tag starts one PC bit lower. The tag history fold retains
its width. Different-tag set misses are
visible to the hardware. Equal partial tags from distinct contexts are
indistinguishable. A diagnostic shadow of normalized PC and the bank's history
window counts those aliases without steering selection or writes.

Each conditional carries the saved provider, alternate, winner, last-conditional
flag and table evidence from its dynamic fetch. Normal BTQ ownership and safe
confirmation still gate updates. Each reached admitted branch trains BIM.
The first taken conditional, a predicted exit resolving NT, or the final
reached NT when no exit was taken decides tagged training once. A dropped
deciding record loses that update. Canceled or younger squashed entries cannot
substitute for it. A later request has its own snapshot. Truncation provides
negative feedback but cannot establish an unseen later alternate or fall-through.

- Correct providers increment C up to 7. Wrong providers decrement once.
  U saturates at 0 and 3, increasing only on a provider-only win and decreasing
  only on an alternate-only win. Two wrong exits, agreement and unresolved
  comparisons leave U alone.
- With a different confirmed taken exit, exhaustion always switches the same
  tag and way to the new slot at C=1. Balanced also switches at C≤2 and U=0.
  Aggressive also switches at any C with U=0. These tests use forwarded values
  before feedback. The original prediction's U update survives the switch.
  Without a replacement exit, exhaustion invalidates the way.
- Only a wrong prediction with a known taken exit can allocate. Retargeting
  skips allocation. Eligible longer histories, or all banks on a miss, use
  the existing masked bank choice. Each row nominates its first invalid way,
  then its first U=0 way with the default `victim: first`. With `victim: weak`
  the least confident U=0 way wins, with the lowest way breaking ties.
  Signed C=0 and C=−1 tie for weakest. New tags start at C=1 and U=0. No replacement pointer
  is needed. Failed allocation after a provider can clear the nominated U in
  each higher blocked row, excluding matching tags. The existing miss policy
  does not clear other banks without a provider.
- One read and one write address per table per cycle. Read-old snapshots hold
  through stalls. Writes mask one way or individual U bits. Periodic maintenance
  clears one U plane across all ways in one row write and defers to training.
  The timing model assumes parallel comparison and ranking fit the existing stage.
- The two-entry per-bank bypass forwards by row and way. Each in-flight snapshot
  has a stale flag per bank. Installs, slot changes, invalidations, U maintenance
  and loss of bypass evidence mark matching outstanding rows. Training suppresses
  stale provider, victim and clear writes in that bank. This conservative guard
  can skip a safe write when another way changed. It requires comparators and
  saved indices, with no new SRAM read or generation array.

### Logical cost

The full BIM uses 4,096 bits. Add `sets × ways × (tag_bits + 9)` per bank. Each
8-bit-tag row reads 17, 34, 51 or 68 bits. Original, half and quarter depths at 1,
2 and 4 ways respectively all give 21,504 bits. Two ways at original depths give
38,912. These are logical capacities with no macro rounding or timing estimate.

For the measured geometries, one way needs 44 set bits and zero way bits
across the six banks. Two ways need 38 set bits and six way bits. Both add six
stale bits to 83 existing snapshot bits, giving 133 per conditional, plus three
request slot bits after compaction. There is no additional request ID or policy
state. The ledger charges 64 frontend/IQ lanes and 16 BTQ entries, including
480 stale bits. Each selected BTQ slot is 218 bits. Extra pipeline and queue
metadata together cost 10,496 bits against the compact non-record layout,
including 1,888 extra BTQ bits after accounting for union slack. Relative to
legacy Exit the increase is 4,000 bits. Both have 310 tagged bypass bits.
Direction SRAM held outputs including BIM cost 118 / 220 bits and other direction
registers including bypass cost 653 / 637 bits for one / two ways.

### Preliminary cold comparison

Use only the bounded runner for this study. It checks the three profiles
against the old study configuration, reads cached traces from
`build/simulation/trace_artifacts/benchmarks-tage-b-embench-len5-eu-rob64-prf96`
and never invokes Spike. It limits the entry search to 500,000 cached records,
starts cold at the first benchmark call and stops on return or 3,000 commits.
It validates contiguous block publication against the same input stream.
The output directory must be fresh. The commands below run from the repo root.

```sh
export PYTHONPATH=python
py=python/system_level/.venv/bin/python
cfg=python/system_level/config/exit-limited.yaml
PYTHONPATH=python:python/system_level/tests "$py" -B -m unittest test_record_tage test_version_b test_independent test_frontend test_decoupled test_predictor_hardware test_tage_training test_exit_packed test_profiles test_audit_corrections test_integration test_matrix test_reporting
timeout -s KILL 600s bash -ec '
  "$1" -B -m system_level.limited_records --config "$2" --dry-run
  "$1" -B -m system_level.limited_records --config "$2" --output build/simulation/limited-exit
' _ "$py" "$cfg"
```

The 39 samples ran in 23.36 seconds, 28 seconds including setup and previews.
One worker ran three consecutive samples per workload, seed 42, zero warm-up,
no event logs, no retries or incomplete samples. The 13 pairs of comparisons
matched program digests and committed counts, 34,168 instructions per design.
The study fixes basic-block OoO commit, the previous ROB64 and 96+96 register
settings, single-exit bundle-keyed L0 and L1, fetch-start tagged lookups and
conservative training. A, B and C below are one-way longest, two-way longest
and two-way tier. Full per-sample counters and resolved settings are in
`samples.csv` and the profile JSON files alongside `status.json`.

| Benchmark | Commits | IPC A / B / C | B/A | C/B | Conditional MPKI A / B / C | Exit accuracy (%) A / B / C |
|---|---:|---|---:|---:|---|---|
| aha-mont64 | 3000 | 0.8058 / 0.8324 / 0.8324 | 1.0330 | 1.0000 | 54.33 / 49.67 / 49.67 | 73.96 / 76.28 / 76.28 |
| crc32 | 3000 | 0.9960 / 0.9960 / 0.9960 | 1.0000 | 1.0000 | 0.67 / 0.67 / 0.67 | 100.00 / 100.00 / 100.00 |
| cubic | 3000 | 1.3587 / 1.3587 / 1.3587 | 1.0000 | 1.0000 | 10.67 / 10.67 / 10.67 | 89.05 / 89.05 / 89.05 |
| edn | 3000 | 1.3870 / 1.3870 / 1.3870 | 1.0000 | 1.0000 | 2.67 / 2.67 / 2.67 | 99.29 / 99.29 / 99.29 |
| matmult-int | 3000 | 1.8856 / 1.8856 / 1.8856 | 1.0000 | 1.0000 | 0.67 / 0.67 / 0.67 | 99.79 / 99.79 / 99.79 |
| nettle-aes | 3000 | 1.0830 / 1.0830 / 1.0830 | 1.0000 | 1.0000 | 9.67 / 9.67 / 9.67 | 81.20 / 81.20 / 81.20 |
| nettle-sha256 | 3000 | 1.0608 / 1.0608 / 1.0608 | 1.0000 | 1.0000 | 3.33 / 3.33 / 3.33 | 66.67 / 66.67 / 66.67 |
| nsichneu | 2184 | 0.2866 / 0.2866 / 0.2866 | 1.0000 | 1.0000 | 186.36 / 186.36 / 186.36 | 27.98 / 27.98 / 27.98 |
| sglib-combined | 3000 | 0.7754 / 0.7768 / 0.7768 | 1.0018 | 1.0000 | 56.00 / 56.00 / 56.00 | 75.96 / 76.03 / 76.03 |
| slre | 3000 | 0.9146 / 0.9146 / 0.9146 | 1.0000 | 1.0000 | 32.67 / 32.67 / 32.67 | 71.38 / 71.38 / 71.38 |
| st | 3000 | 0.9967 / 0.9967 / 0.9967 | 1.0000 | 1.0000 | 4.33 / 4.33 / 4.33 | 96.77 / 96.77 / 96.77 |
| statemate | 401 | 0.6499 / 0.6499 / 0.6499 | 1.0000 | 1.0000 | 67.33 / 67.33 / 67.33 | 48.39 / 48.39 / 48.39 |
| ud | 1583 | 1.0360 / 1.0360 / 1.0360 | 1.0000 | 1.0000 | 46.11 / 46.11 / 46.11 | 68.13 / 68.13 / 68.13 |

| Metric | A | B | C |
|---|---:|---:|---:|
| Geometric mean IPC | 0.93993 | 0.94242 | 0.94242 |
| Pooled conditional MPKI | 30.204 | 29.794 | 29.794 |
| Correct exits / decided requests | 3067/4004 | 3078/4001 | 3078/4001 |
| Occupied different-tag misses / queried banks | 286/42780 | 476/42438 | 476/42438 |
| Diagnostic partial aliases / ineligible slots | 30/0 | 9/9 | 9/9 |
| Blocked allocations | 0 | 0 | 0 |
| Exhaustion / early retargets | 1/0 | 1/0 | 1/0 |
| Invalidations | 70 | 65 | 64 |
| Suppressed provider writes / allocations | 10/0 | 6/0 | 6/0 |
| Selected C counts, 1 through 7 | 345,99,57,23,29,26,25 | 320,124,83,35,16,13,18 | 319,124,83,35,16,14,18 |
| Tier vs longest exit disagreements / multiple hits | 0/30 | 0/9 | 0/9 |
| Confidence vs longest exit disagreements / multiple hits | 0/30 | 0/9 | 0/9 |
| BIM overrides helpful / harmful / compared | 51/40/92 | 63/41/105 | 63/41/105 |
| Unresolved BIM comparisons | 44 | 39 | 39 |
| L1 / final / backend redirects | 351/3088/1038 | 342/3077/1024 | 342/3077/1024 |

MPKI uses committed instructions. Exit and BIM accuracy use reached outcomes
only. Missing comparisons are blank in CSV and unavailable for rates.
Bank conflicts, C and disagreements count speculative eligible-request lookups.
Disagreements compare slots on the same snapshot. Policies may select different
providers for the same slot. Confidence ranking here is a diagnostic, with no
separate timed run.

The paired geometric IPC ratios were 1.002642 for B/A and 1.000000 for C/B.
Only aha-mont64 and sglib-combined finished sooner. The former accounted for all
14 fewer conditional misses. The latter had nine fewer L1 redirects. Halving
sets also changed the hash. The 256-cycle BIM initialization limited both
configurations even though the smaller tagged banks finished earlier. These
short cold samples cannot separate associativity from hashing or establish a
steady-state winner.

### Signed Exit TAGE

Choose `predictor.nt_mode` in the shared defaults, a named profile or a sweep.
The [dry-run YAML](config/exit-nt-modes.yaml) covers all twelve mode/way pairs
at **fixed sets**. Its 1, 2 and 4 way capacities including BIM are 21,504,
38,912 and 73,728 bits. Only the [three-profile limited YAML](config/exit-nt-limited.yaml)
selects the timed, equal-capacity comparison. Each uses the same predictor type.

| Mode | Negative hit at physical slot s |
|---|---|
| `taken_only` (default) | Unsigned C, original rules above |
| `prefix_nt` | Suppress BIM through s, then take the first remaining BIM exit |
| `slot_nt` | Suppress s only, including when BIM selects an earlier branch |
| `bundle_nt` | Suppress all conditional exits, ignoring the anchor on lookup |

Predecode supplies the entire eligible conditional suffix up to the first jump
or fault. A nonnegative C selects its eligible slot. Prefix and slot hits also
require an eligible anchor. A negative bundle hit requires at least one
conditional. When no conditional wins, the mandatory boundary or normal
fall-through still applies. Lookup and training retain the original request
coordinates and incoming history. Interior entry does not renumber slots.

The three signed modes interpret the same three C bits as two's complement.
C=0 predicts weakly taken and C=−1 predicts weakly NT. The way valid bit
controls invalidation. Confidence is C+1 for taken and −C for NT, so the
pairs (0, −1), (1, −2), (2, −3), (3, −4) rank equally at levels 1 through 4.
Tiers group levels 1, 2 and 3–4. The provider and alternate each apply
their own decision to the full BIM vector before delivery. Only their effective
exits need to survive selection. Signed reinforcement saturates at +3 and −4.
A proven error weakens C one step toward the boundary between −1 and 0.
Balanced and aggressive use forwarded pre-update U and confidence, with the
same early-retarget rules as above. At a direction crossing, install the
proven correction at its weakest state or invalidate if none is known.
A sign flip invalidates outstanding row evidence just like a slot change.

A commit-safe deciding branch proves all earlier eligible branches of this
request fell through. An earlier taken outcome supplies 0. A predicted exit
resolving NT supplies −1 for prefix or slot mode. Bundle mode requires the
original last-conditional marker too. A later redirected request supplies no
evidence. Missing markers cannot establish whole-bundle NT. A provider is
graded only on covered slots. An unreached slot has unknown feedback. A
correct prefix still gains C and can gain U over an alternate inside that
prefix even when a later BIM prediction misses. A separate final mistake can
allocate once in a longer history bank. The original BTQ decision gate still
handles drops and squashes.

In the directed `0x103c0` fixture, eligible and BIM-taken masks are both
`0x88`. Slot 3 at `0x103cc` resolves NT. Prefix mode allocates bank 0,
slot 3, C=−1 and U=0. Repeating the request with the same history gives
effective mask `0x80` and selects slot 7 at `0x103dc`. Bundle mode has
insufficient evidence and leaves the row empty.

Signed mode adds zero persistent bits, snapshot bits, bypass bits or request
IDs. The existing provider C carries sign. The eligibility and suppressed BIM
masks are combinational. Timing assumes the masking and priority selection
fit the same stage. Equal-budget two-way indexing removes one set bit per
bank, changes the row history fold and moves the tag slice down one bit.
Quarter depths remove two. Both keep the tag width and tag fold unchanged.

#### Reproduction from the repository root

```sh
export PYTHONPATH=python
py=python/system_level/.venv/bin/python
cfg=python/system_level/config
PYTHONPATH=python:python/system_level/tests "$py" -B -m unittest test_exit_signed test_record_tage test_version_b test_independent test_frontend test_decoupled test_predictor_hardware test_tage_training test_exit_packed test_profiles test_audit_corrections test_integration test_matrix test_reporting
"$py" -B -m system_level --dry-run --config "$cfg/exit-nt-modes.yaml"
timeout -s KILL 600s bash -ec '
  "$1" -B -m system_level.limited_records --config "$2" --dry-run
  "$1" -B -m system_level.limited_records --config "$2" --output build/simulation/limited-exit-nt-reproduction
' _ "$py" "$cfg/exit-nt-limited.yaml"
```

#### Historical cold results with zero reserved

These measurements predate the weak-taken zero encoding. Signed profile
fingerprints now distinguish the new counter rules from these older runs.

The runner processed 39/39 samples serially in 23.36 seconds (30 seconds
including preview and setup), seed 42, no warm-up, one-cycle direction lookup.
It used the same cached ELF/trace inputs and 64-entry ROB block backend as the
earlier limited study. All three input digests and contiguous published counts
matched per benchmark. The control matched every common numerical field in
the earlier limited one-way results. No benchmark sweep ran.

A/B/C below denote taken-only 1 way, prefix 1 way and prefix 2 ways with
half the sets. The last column shows misses on actual taken + actual NT.
Each profile committed 34,168 instructions.

| Benchmark | Commits | IPC A / B / C | B vs A | C vs B | Misses A / B / C |
|---|---:|---|---:|---:|---|
| aha-mont64 | 3000 | 0.8058 / 0.7905 / 0.7862 | -1.90% | -0.55% | 60+103 / 89+80 / 97+72 |
| crc32 | 3000 | 0.9960 / 0.9960 / 0.9960 | +0.00% | +0.00% | 2+0 / 2+0 / 2+0 |
| cubic | 3000 | 1.3587 / 1.3575 / 1.3526 | -0.09% | -0.36% | 2+30 / 3+29 / 3+30 |
| edn | 3000 | 1.3870 / 1.3870 / 1.3870 | +0.00% | +0.00% | 4+4 / 4+4 / 4+4 |
| matmult-int | 3000 | 1.8856 / 1.8856 / 1.8856 | +0.00% | +0.00% | 1+1 / 1+1 / 1+1 |
| nettle-aes | 3000 | 1.0830 / 1.1257 / 1.1257 | +3.94% | +0.00% | 11+18 / 8+9 / 8+9 |
| nettle-sha256 | 3000 | 1.0608 / 1.0608 / 1.0608 | +0.00% | +0.00% | 5+5 / 5+5 / 5+5 |
| nsichneu | 2184 | 0.2866 / 0.2902 / 0.2919 | +1.26% | +0.59% | 19+388 / 19+383 / 20+379 |
| sglib-combined | 3000 | 0.7754 / 0.7922 / 0.7889 | +2.17% | -0.42% | 58+110 / 77+83 / 75+85 |
| slre | 3000 | 0.9146 / 0.9080 / 0.9135 | -0.73% | +0.61% | 22+76 / 29+71 / 29+69 |
| st | 3000 | 0.9967 / 0.9967 / 0.9967 | +0.00% | +0.00% | 5+8 / 5+8 / 5+8 |
| statemate | 401 | 0.6499 / 0.6499 / 0.6499 | +0.00% | +0.00% | 11+16 / 11+16 / 11+16 |
| ud | 1583 | 1.0360 / 1.0000 / 0.9931 | -3.47% | -0.69% | 27+46 / 41+40 / 43+38 |

| Metric | A | B | C |
|---|---:|---:|---:|
| Geometric IPC | 0.93993 | 0.94065 | 0.94005 |
| Pooled conditional MPKI | 30.204 | 29.940 | 29.823 |
| Misses on actual T / NT | 227 / 805 | 294 / 729 | 303 / 716 |
| Correct exits / decisions | 3067 / 4004 | 3040 / 3968 | 3031 / 3955 |
| Negative allocations / retargets | 0 / 0 | 637 / 67 | 629 / 65 |
| Selected negative hits / speculative lookups | 0 / 7130 | 1209 / 7095 | 1274 / 7048 |
| BIM exit overrides helped / hurt / compared | 51 / 40 / 92 | 93 / 88 / 183 | 99 / 99 / 203 |
| Unresolved BIM exit comparisons | 44 | 26 | 21 |
| Blocked allocations | 0 | 0 | 0 |
| Suppressed provider writes / allocations | 10 / 0 | 70 / 5 | 78 / 3 |
| Correct-path BTQ drops | 22 | 28 | 30 |
| L1 / final / backend redirects | 351 / 3088 / 1038 | 337 / 3049 / 1029 | 345 / 3061 / 1025 |

The paired geometric IPC ratios were 1.000762 B/A and 0.999359 C/B.
B removed 76 NT misses but added 67 taken misses. Positive saturation also
changed from 7 to 3. C changes both associativity and indexing. Cold startup
dominates some windows. Only 4,373 of 5,106 reached conditionals had direction
metadata. The short matmult-int window had no negative hits. Per-benchmark
comparisons without observations are blank in `samples.csv`. A zero count
means no such event occurred. No steady-state gain is established.

#### Interpreting earlier BIM counts separately

The earlier 32-entry ROB, two-ALU study measured 62,958 reached conditionals
with direction metadata in each design. The prior per-instruction comparison
used each slot's saved raw BIM bit versus the effective delivered direction.
Raw BIM errors equal final errors plus helpful flips minus harmful flips.
Version B gave 5,193 + 6,173 − 2,166 = 9,200. Exit gave
8,184 + 3,539 − 2,684 = 9,039. The new `bp_slot_bim_*` counters record this
population directly. Whole-exit comparisons use different denominators and
exclude unresolved suffixes.

The saved summaries show 834 vs 674 correct-path BTQ drops, 24,926 vs
24,979 BIM bypass hits, 7,517 vs 6,482 stale snapshots and 3,261 vs 1,672
updates using stale values after bypass misses. Different recovery timing
changes which counter writes reach subsequent lookups. These activity counts
include warm-up boundary effects and all-CFI drops. They cannot attribute
each of the 161 errors to specific writes. No long run was repeated.

## Retirement and recovery

- **Normal OoO** accepts consecutive ready entries from the ROB head into the commit stage, up to the configured width.
- **LEN5 OoO commit** gives the head priority. Its only alternative is the work cursor immediately after the head and any consecutive lookahead entries already accepted. The candidate must have completed, be eligible for OoO commit, have passed the sequential memory-clear walk, and pass the RTL's raw destination-index WAW check. The RTL compares integer and FP destination indices and can compare raw nonwriter index bits. The walk marks its current entry and advances at most one slot per cycle, subject to the full-tail restriction. An eligible CDB result can unblock a matching control transfer in that cycle. The model repeats commit selection for each configured lane. [ROB RTL](../../rtl/expipe/commit-unit/rob.sv)
- **Basic-block OoO commit** locally retires the oldest completed entries, freeing individual ROB slots immediately. Monotonic allocation identities distinguish different occupants of a reused slot. Persistent register results live in independently sized integer and FP PRFs. An original block allocates one physical destination per distinct architectural register. On repeated writes, older results can still wake their own consumers. Only newer broadcasts can replace the persistent value. Issuing consumers latch their input versions before slot or register reuse can affect them. The architectural map starts with 31 integer and 32 FP live registers. Blocks end at control transfers, store or instruction limits, or when resource pressure requires sealing. A load that overlaps an earlier store in its current block starts a new block so it can wait for the store response without holding back store authorization. Both block policies authorize stores when the group's turn comes at the head and every instruction in the group has locally retired. Store retirement records address and data preparation, so the group can publish its architectural map and authorize stores before their memory responses. The store buffer then drains in program order.

Each merge consumes an adjacent younger, completed group into its older neighbor. By default the older group may still have outstanding work. The younger map takes priority, while outstanding writers pin their old destinations and unresolved branches retain a shadow suffix boundary. Two groups with overlapping undrained stores cannot merge. Uncontested merges preserve the age order of store records. The store limit applies only to newly created blocks. Arbitration starts at the oldest eligible pair and recomputes legality after each successful merge, so chains and independent pairs can use the same cycle's bandwidth.


**Ideal Commit** uses an unbounded value ROB and conventional architectural register files. Pending register versions live in the ROB. Each thread's ROB grows on demand, ignores `simulation.rob_size`, and reports actual occupancy. It retires all safe completed entries in the retirement phase immediately following their broadcast or final safety condition. Freed slots are available to dispatch later in that cycle. Unrelated work can bypass an outstanding nontrapping operation. Retirement preserves producer order and writes to the same architectural destination. Unresolved control transfers and potentially faulting memory operations protect younger state. Memory operations retire in order, and stores use the existing authorization, queue and service phases. A mispredicted branch flushes younger work when it can safely retire, using the existing frontend redirect and replay. An explicitly marked fault stops the simulation when the completed fault reaches the ROB head. The timing model has no functional trap-handler execution.

The baseline removes ROB capacity and commit bandwidth limits under these safety rules. Dispatch, reservation stations, execution units, the CDB and memory still have their configured limits. Basic-block OoO can recover from branch speculation through its own policy. Ideal Commit's unbounded ROB has no finite hardware storage estimate, so its storage fields are null and its IPC appears in the performance comparisons.

**Ideal Block Commit** (`ideal_commit_ooo`) uses the basic-block retirement, physical-register, and recovery model. It grows each thread's ROB and both physical-register banks on demand. The block pool also grows on demand. It retires every completed, nonfaulting entry locally, performs every eligible merge, and publishes ready groups in program order in the same cycle. The configured ROB size, active-block count, physical-register capacities, commit width, and merge width do not apply. Merge eligibility, branch recovery and flush bandwidth, and the execution and memory limits still apply. In SMT the block pool grows for both threads, and each thread retains its own block order and checkpoints.

Speculative local retirement can release a ROB slot while the group is still awaiting publication. An explicitly faulted entry keeps its group incomplete, so the group's stores remain unauthorized. A completed fault stops simulation when it is at the ROB head in the oldest group and previously authorized stores have drained. The model does not execute trap handlers or expose partial architectural register state from a faulting group. Reports retain actual block and ROB occupancy and merge counts. Retirement and merge bandwidth utilization and finite storage are unavailable for this baseline.

Both conventional ROBs transfer results at handoff in cycle N and commit them in cycle N+1. An ordinary commit can complete while the next batch is accepted. Sequential allocation can first reuse a handed-off slot in cycle N+1, and the tail cannot skip an occupied slot. A prepared store can receive authorization when it is already at the head and the commit stage is ready. Its retirement still waits for the modeled memory response and CDB completion. The store-preparation broadcast remains part of the Python execution model. [RTL commit stage](../../rtl/expipe/commit-unit/commit_stage.sv)

Branch resolution occurs at CDB broadcast for the original backends and one cycle later for `basic_block_rtl`. Without the frontend, the model uses the younger part of the correct-path dynamic trace as a speculative work proxy and replays it after recovery. With the frontend, mispredictions come from the modeled predictors and the wrong path is fetched as described under [Frontend and branch prediction](#frontend-and-branch-prediction). Program order and the branch snapshot restore the dependency map.

Normal OoO and LEN5 OoO commit start frontend redirection at detection and stop dispatch. Younger instructions can still occupy queues and execute speculatively. A completed mispredicted branch enters the commit stage from the ROB head in cycle N. It commits, flushes the younger instructions, and blocks new commit acceptance and store authorization in cycle N+1. Correct-path dispatch can resume in cycle N+2 if the frontend timer has expired and resources are available. An older detected misprediction can supersede a younger redirect, and its flush discards the younger recovery record. LEN5's memory-clear walk prevents irreversible lookahead commits past an unresolved or mispredicted branch. [RTL backend flush](../../rtl/expipe/commit-unit/commit_cu.sv)

Basic-block OoO commit invalidates younger work at detection before any of that cycle's younger results can broadcast. Recovery detaches any invalid suffix of the branch's merged group, preserves its older span and starts frontend redirection immediately. The flush resource reclaims younger resident groups in reverse age order and charges one operation for a detached suffix that preserves its group's slot. PRF, store and block allocations from invalid groups remain reserved until the relevant flush operation. Correct-path dispatch can use already available resources as soon as redirection finishes. Merging and flushing use separate widths, and unaffected groups may merge during recovery when enabled.

With event logging enabled, `commit_accept` records conventional ROB handoff, `commit` records architectural retirement, and `mispredict` and `backend_flush` record branch detection and flush. `commit_stage_occupancy` samples accepted entries awaiting retirement. `rob_reuse_delayed_cycles` counts dispatch stalls on slots handed off in the same cycle. LEN5 reports `rob_clear_wait_cycles` for a blocked clear cursor and `rob_clear_cdb_bypasses` for advances enabled by the current broadcast. `recovery_pending_cycles` counts cycles awaiting a backend flush. `recovery_wait_for_rob_head_cycles` counts only those cycles with older instructions still in the ROB. `recovery_detection_to_flush` gives the delay for each branch that reaches the head, and `recovery_pending_rob_occupancy` samples outstanding entries during the wait. `recovery_dispatch_extra_delay` measures how long dispatch takes to resume after the frontend timer expires.

## Frontend and branch prediction (legacy configuration)

The optional cycle-level frontend replaces the abstract `branch.misprediction_probability` and `branch.recovery_latency` model with real fetch, prediction and refill timing. It is off by default, so existing configurations and results are unchanged. Enable it for every architecture with `frontend.enabled: true`, or per architecture with a variant name such as `basic_block_ooo_commit@tage` in `architectures.enabled`. A variant is a configuration overlay of the `frontend`, `simulation`, `execution`, `basic_block`, `memory` and `branch` sections and always enables the frontend. Define your own under `frontend.variants`, or use a built-in one:

| Built-in variant | Overlay |
| --- | --- |
| `l0_only`, `l1_bim`, `gshare`, `tage`, `ideal`, `gshare_len5`, `tage_len5` | `frontend.predictor` |
| `gshare_bundle`, `tage_bundle`, `gshare_len5_bundle`, `tage_len5_bundle` | The predictor with one history bit per fetch bundle |
| `len5` | LEN5 RTL predictor: 16-entry direct-mapped full-tag BTB, HLEN=4 gshare and a 4-entry RAS |
| `ideal_frontend` | Ideal predictor, perfect I-cache, perfect RAS, unlimited fetch FIFO, IQ, BTQ and fetch bandwidth |
| `ideal_backend` | TAGE frontend with unlimited ROB, RS, execution lanes, CDB, commit, blocks, PRFs, merge/flush and memory queues |
| `ideal_both` | Both of the above |
| `unlimited_tage`, `unlimited_ras`, `unlimited_btq` | Unlimited storage only; predictors still learn and can mispredict |
| `perfect_ras`, `no_ras`, `ideal_icache` | Oracle return targets, RAS disabled, always-hit I-cache |

```sh
make sim-run CONFIG=python/system_level/config/frontend.yaml PROJECT=hello_world
make sim-run-benchmarks CONFIG=python/system_level/config/frontend.yaml SEEDS=3 BENCHMARKS="wikisort slre"
make sim-sweep PRESET=ras-depth CONFIG=python/system_level/config/frontend.yaml
```

The [frontend example](config/frontend.yaml) compares the LEN5, bimodal, gshare, TAGE, decoupled LEN5 and ideal frontends. Sweep presets `frontend-predictor`, `frontend-history` (gshare, gshare_len5, tage and tage_len5 × full and bundle history), `icache-latency`, `fetch-width` (tage versus tage_len5), `fetch-fifo`, `issue-queue`, `btq-capacity` and `ras-depth` plot IPC and the frontend metrics against the swept setting. Sweeping any `frontend.*` path enables the frontend for that sweep. Each result directory stores the resolved configuration of every variant under `configs/point-N/<architecture>@<variant>.yaml`. The value `unlimited` removes one capacity or bandwidth limit and never stands for a large finite number. Storage capacity, bandwidth, latency and prediction quality are separate keys: an `unlimited` TAGE or RAS still learns and mispredicts; `predictor: ideal` and `ras.perfect` are oracles.

### Pipeline

The model follows [fetch_stage.sv](../../rtl/frontend/fetch_stage.sv). Each row is one RTL element and its modeled timing.

| RTL element | Model |
| --- | --- |
| `pc_gen` + `bpu` | One aligned block of `fetch_width` slots per cycle. A zero-latency L0 prediction steers the next PC in the same cycle. A cycle with any redirect issues no fetch, as `valid_o` does. |
| `fetch_mem_if` request spill cell | Skipped, as with `FETCH_REQ_SPILL_SKIP`. A request leaves when the completion FIFO has a reservation credit and the I-cache accepts it. |
| `completion_fifo` | `memory_fifo.depth` reservations hold metadata until the ordered response leaves. Credit and the IQ's free entries come from registered state, so a slot freed in cycle N is reusable in N+1. With `drain_on_flush`, a flushed reservation stays occupied until its obsolete response returns and is discarded. In cancel mode the slot frees at once, but the memory transaction still occupies I-cache outstanding and response bandwidth. |
| Answer spill cell → `early_jump_unit` | `predecode_latency` cycles. The final prediction is applied here in fetch order, one bundle per cycle, when predecode, direction and BTB data have all arrived. |
| `instr_mixer` + output spill cell | `output_latency` cycles. Two bundles per spill cell (`stage_capacity`). |
| `issue_queue` | `issue_queue.capacity` entries. A bundle enters only when all its instructions fit; the backend dispatch stage reads it in the next cycle at `simulation.dispatch_width`. |

With a 1-cycle I-cache, an instruction fetched in cycle 1 dispatches in cycle 5, matching the RTL register stages. Instruction memory reuses the data cache's L1/L2/LLC/DRAM sampling with its own `frontend.icache` parameters, request and response bandwidth and in-order responses. The I-cache is shared by SMT threads.

Backend recovery follows the existing commit policies. The conventional ROBs detect a misprediction at CDB broadcast. Issue stops immediately, the frontend flushes and redirects `redirect_delay` cycles later (`branch_cu` MIS → MIS_LOAD_PC and `issue_cu` S_FLUSH), and the backend flush still happens at commit. Basic-block commit invalidates younger blocks at detection and redirects after the same delay. The frontend refetches from the correct target instead of waiting for a sampled recovery timer.

### Predictors and timing

| `frontend.predictor` | Stage 0 (PC cycle) | L1 stage | Final stage (predecode) |
| --- | --- | --- | --- |
| `l0_only` | L0 BTB | | L0 counters, decoded direct targets |
| `l1_bim` | L0 BTB | L1 BTB + bimodal | Bimodal, decoded targets |
| `gshare` | L0 BTB | L1 BTB + bimodal | GShare |
| `tage` | L0 BTB | L1 BTB + bimodal | TAGE with the bimodal base |
| `len5` | BTB hit × gshare (committed history) | | Only JAL and canonical `ret` corrected, as in the early-jump unit |
| `gshare_len5`, `tage_len5` | L0 BTB | L1 BTB + bimodal | Early direction; GShare/TAGE corrects it later (below) |
| `ideal` | Correct-path oracle | | Oracle |

The L0 is a register-based, set-associative BTB with direction counters and the configured replacement. The L1 BTB is a set-associative SRAM with short target offsets plus a direct-mapped extended-target table. Both have per-fetch-block rows with separate instruction columns by default. The per-slot organization remains available for modeling alternatives. Short targets can alias on partial tags. An extended reference whose full bundle owner, way or slot differs from the current occupant misses and leaves the corresponding L0 evidence available. Each stage's prediction arrives at its own latency. A later stage that changes the followed exit or target redirects fetch and kills all younger bundles. GShare and TAGE lookups start when the instruction response arrives (`start: response`) or in parallel with the I-cache (`start: pc`). The final prediction waits for both the lookup and predecode. Predecode identifies conditional branches, JAL/JALR, calls, returns and coroutine swaps; computes direct targets; removes predictions on non-control slots; and selects the oldest reachable taken control-flow instruction. A JALR without a target falls through.

The speculative global history is updated in fetch order at the final stage, one bit per conditional branch (`per_branch`, alias `full`) or one per bundle (`per_bundle`, alias `bundle`; nothing without a conditional branch, otherwise 1 if one is predicted taken). A lookup that started before older bundles finalized used stale history. `history.stale_policy: relookup` re-reads the tables with the repaired history (a history-only correction); `use_stale` keeps the prediction and counts it. Backend recovery restores the branch's own history plus its actual outcome.

### EBTB configuration and paired experiments

The L0 and L1 `offset_bits` settings count signed **byte** displacement bits and default to 13. The usable aligned interval is −4096 through +4092 bytes. The model subtracts and adds modulo 2⁶⁴ and requires four-byte target alignment. The L1 `extended_entries` setting is independent of both short offset widths. Set it to zero to disable the EBTB. Set `extended_offset_bits` to `full` for the RTL's absolute 64-bit target or give a signed byte width from 2 through 64. A compressed extended target is relative to its instruction PC. If the selected representation cannot hold a resolved target, the existing L1 column is cleared and any other columns in that row are preserved. Replacement overwrites only the indexed EBTB cell. Owners of old references then fail the lookup. A stale EBTB cell still occupies its SRAM row until overwritten, as in RTL.

Set `l1_btb.rtl_compatible: true` for finite power-of-two sets and ways and an EBTB depth of zero or a power of two no larger than the set count. This mode uses bundled rows, round-robin replacement (`fifo`), a one-cycle 1R1W read captured at request time, read-old on simultaneous training and lookup, and the L1 column counter with a saved value and two recent writes. The separate simulator BIM continues to serve as the TAGE base in this mode. Existing flexible configurations can still choose capacities such as `unlimited`, different replacement, per-slot rows, latency and port counts. Their L1 lookup is scheduled by the existing latency model. An early RAS access configuration remains available for experiments. The RTL uses predecode access, where the model applies the JALR immediate to the full RAS address, clears bit zero and validates alignment before falling back to compatible L1 or L0 evidence.

Spike traces retain the instruction encoding and the trace successor. For direct branches and JAL, training decodes the potential target from the instruction even when the branch fell through. A taken successor can supply a target if the encoding is unavailable. A record without either source skips target-table training and increments `btb_training_unknown_target`. Direction training still takes place. For Spike traces, a conditional whose destination equals fall-through has an ambiguous outcome because both paths have the same successor. Synthetic workloads may still use synthetic predecode targets for timing. Missing targets are excluded from the displacement distribution and reported separately.

`config/ebtb.yaml` runs 42 points across `gshare_len5` and `tage_len5` using the same LEN5 OoO commit backend, traces and paired seeds. Each predictor has one disabled baseline and twenty enabled points crossing depths 16, 32, 64 and 128 with 21-, 24-, 32-, 40-bit displacements and the full address. Both short offsets are 13 bits and the RAS, BTQ, target geometry and training policy stay fixed within each predictor's sweep. The Embench configuration uses the existing timed `benchmark()` region after warm-up.

```sh
source private/init.sh
make sim-run-benchmarks CONFIG=python/system_level/config/ebtb.yaml RUN_NAME=ebtb JOBS=2 NO_PLOTS=1
make sim-plots INPUT=build/simulation/benchmarks/ebtb/summary.json
```

The runner writes per-benchmark reports, `summary.json` and the normal CSV tables. Plots in `plots/ebtb/` show each workload and a suite aggregate using equal-weight means of the benchmark seed means. The depth plot reuses the single disabled baseline for each width. Rates with no observations are left blank. Coverage uses the 64-entry full-target run when available. It counts aligned known targets that fit each candidate width, including targets that never reached training due to BTQ pressure. Raw `target_displacement:<kind>` histograms use a signed minimum-width bucket (negative keys represent negative displacements) and a separate `misaligned` bucket. The four kinds are `branch`, `jal`, `jalr` and `ret` (including pop-then-push RAS hints).

The `ebtb_*` counters separate lookup requests, extended candidates, owner hits/misses, occupied-owner mismatches, writes, first allocation, overwrite, owner replacement and same-index read/write collisions. Range rejection rate is rejected writes divided by aligned far-target training attempts. EBTB target accuracy compares the taken L1 extended candidate with the traced successor. RAS served fallbacks and retained taken L0 predictions after EBTB misses are reported separately. Occupancy reports occupied cells and utilization is average occupancy divided by depth. `ebtb_reads_per_cycle` gives activity independently of occupancy. Compare these metrics with the usual BTQ drop rate and confirmation/residence latency samples to distinguish target range, collisions and delayed training.

### Final branch predictor optimization experiments

Choose `frontend.l1_btb.extended_owner` from `full` (default), `l1` or `physical`. The last two require `l1_btb.rtl_compatible: true`. The `l1` mode compares the partial L1 tag as well as the residual set, way and slot. The `physical` mode compares only the residual set, way and slot. Row replacement clears every old column and a far publication updates both tables at one edge. This allows physical ownership to use the L1 match and removes the EBTB valid bits from the optimized hardware estimate. The simulator stores full source identity for attribution. Physical ownership never uses it to select a prediction. `extended_offset_bits: 64` is an arithmetic displacement. `extended_offset_bits: full` is an absolute target. On high-source aliases, the relative target moves with the lookup PC.

| Config under `python/system_level/config/` | Paired comparison |
|---|---|
| `bp-a.yaml` | Full, L1-precision and physical ownership with absolute and modular-relative formats |
| `bp-b.yaml` | Disabled and 16/32/64/128 entries, with 21/24/32/40/64-bit relative or full absolute |
| `bp-c.yaml` | 64 vs 128 L1 sets, with matching 16- and 64-entry EBTBs |
| `bp-d.yaml` | Fetch/issue widths 8/8, 8/4, 4/4 and 1/1 with predictor row counts fixed |
| `bp-e.yaml` | GShare, T4, T6, doubled-row T6 and T8 with 128/256-bit additional history windows |
| `bp-combined.yaml` | Three representative geometry and target-format combinations |

Run from the checkout root. Each YAML selects the timed Embench `benchmark()` call. Startup runs as warm-up. A bounded startup experiment uses a copy with `workload.region: main` and `INSTRUCTIONS=1200`; the timed region intentionally runs through its return. Choose `BENCHMARKS` explicitly to limit an expensive run.

```sh
source private/init.sh
for group in a b c d e combined; do
  make sim-run-benchmarks CONFIG="python/system_level/config/bp-${group}.yaml" \
    RUN_NAME="bp-${group}" BENCHMARKS="wikisort picojpeg nsichneu statemate crc32" JOBS=1 NO_PLOTS=1 || break
  make sim-plots INPUT="build/simulation/benchmarks/bp-${group}/summary.json" || break
done
```

Plots are under `plots/bp_optimization/<group>/<benchmark>/` and `<group>/aggregate/`. Bars retain the full architecture variant as the grouping key, and the aggregate averages the workloads shared by all variants. Capacity scans keep relative 64 and absolute separate. The central area versus IPC plot marks the non-dominated points. Area charts report the low, central and high assumptions independently.

`ebtb_physical_conflicts` counts occupied owner misses with different physical coordinates. `ebtb_source_alias_hits` counts accepted predictions whose full source differs. `ebtb_alias_final_wrong` counts wrong alias targets still selected after predecode/RAS on the correct path. The narrower `ebtb_alias_wrong_vs_full_fallback` counts cases where the RAS/BTB-selected alias survived and the L0 or sequential fallback would have matched the trace. It is a one-prediction counterfactual, without replaying the different downstream trajectory. Referenced occupancy counts residents whose column is still extended; orphaned occupancy is written residents minus referenced residents. Both use cycle-weighted sampling.

For finite RTL-compatible hierarchical geometries the detailed result includes `predictor_hardware.layouts`. `current` uses the production RTL declarations at that geometry, including the 10-bit L0 and full-source absolute EBTB. `optimized` uses physical ownership and the selected target width. `selected` uses the configured ownership and prices any additional full-source bits in the inline BTQ. The `btq` section includes current, prior inline, proposed, conservative with ROB index, and selected layouts. The simulator keeps its existing abstract BTQ semantics and resolves training information from the trace. This estimator describes hardware, independently of Python object sizes. `frontend.hardware` optionally specifies whether to account for decode and commit spills and a longer history ring using `decode_spill`, `commit_spill` and `history_bits`.

Each layout reports disjoint array bits, held read-output bits and other registers, plus the grouping by predictor, frontend, BTQ, RS and recovery. Array entries and width include maskable TAGE tags/counters and usefulness separately. `predictor_area.scenarios.{low,central,high}` overrides `sram_bit`, `sram_fixed`, `rf_bit`, `rf_fixed`, `reg_bit` and the additional `control` fraction. Override memory rounding through `predictor_area.sram_min_depth`, `rf_min_depth` and `width_quantum`. Coefficients and outputs are in µm². The defaults reproduce the architectural sensitivity model for 65 nm and are engineering assumptions. [Architecture and area methodology](../../BRANCH_PREDICTOR_METADATA_OPTIMIZATION.md)

The new YAMLs enable `frontend.tage.rtl_compatible` for TAGE. It uses the RTL bundle-PC hash, per-lane columns, weak-provider alternate, a bundle-wide 8-bit LFSR allocation mask, saved provider/alternate decisions for usefulness, a saved BIM counter with two-entry forwarding, and periodic single-row/single-plane aging. The bank list supports up to eight power-of-two depths and optional per-bank `counter_bits` and `useful_bits` overriding table-wide defaults. TAGE `tables[].entries` are rows. BIM and bundled GShare `entries` are flat counters, so use rows × fetch width. The RTL-oriented frontend starts a synchronous direction lookup at raw memory response acceptance. It holds the response through predecode backpressure. During initialization, lookup validity and training readiness follow the scrub duration of each array. A TAGE bank ages one row and one usefulness plane every 2,048 cycles after that bank's scrub. The LFSR advances on each accepted lookup. Exploratory configurations without the RTL-compatible frontend retain the older early lookup and replay scheduler.

BTQ resolution, observation and irrevocable safety are separate. Conventional out-of-order commit advances safety only across the actual committed prefix, including older instructions without BTQ records. Basic-block publication advances safety after ordered publication. An eligible head can write L0 and L1 while the direction client waits for maintenance. Those writes complete once. Admission then uses the available credit including a same-cycle pop. Set `frontend.btq.allocation_width` to override the RTL-profile default from the branch unit's issue width. The ordinary queue-full drop remains independent of execution, commit and recovery.

The compatible frontend needs an instruction word, an ELF supplying it or an explicit static target for a direct CFI. Synthetic generation supplies its own PC+16 destination. Spike successor-only traces cannot disambiguate a conditional whose target equals fall-through unless the outcome is known independently, such as a branch comparing a register with itself. The simulator counts ambiguous measured records in `bp_ambiguous_branch_direction` and excludes them from directional accuracy. In the absence of direction evidence the replay proceeds with the fall-through outcome.

Set `frontend.hardware.history_capacity` to a power of two to override the automatically sized diagnostic history ring. Zero selects automatic sizing. The shadow records finite-address aliasing and compares lookup, recovery, confirmed and training windows with the integer model. Training checks a pre-edge window. Positive `bp_ring_overwritten:*` or training/recovery mismatch counts require investigation before interpreting the run. A lookup can see a raw ring bit that was repaired while direction logic still carries speculative history pending recovery. The shadow tracks this difference separately. It does not replace the predictor's functional history snapshots.

Prediction accuracy counts use retiring or published dynamic CFIs in the measured trace region. Cycle-based activity, including lookups, ownership failures, maintenance and speculative RAS activity, follows the cycle boundary. EBTB availability, early selection and final source counts are separate. Range rejection rate uses aligned far training requests. Ownership rates use extended lookup candidates. D-group issue comparisons pin CDB and commit at four and report effective widths. Plotting partitions the optimization panels by sweep and SMT context. For a comparison without access-dependent instruction-memory random draws, set `frontend.icache.perfect: true` in a copy of the experiment. Equal random seeds otherwise pair initial random streams, and different speculative requests advance those streams differently.

## Decoupled LEN5 prediction (`gshare_len5`, `tage_len5`)

These models use exactly the tables, sizes, ports and latencies of `gshare` and `tage`; only history generation and lookup scheduling differ. L0, L1, the bimodal table and the RAS run in the early frontend as before. Predecode (the RTL early-jump unit, after the answer spill cell) generates the speculative history once per bundle, from the predecoded conditional branches up to the first predicted-taken control-flow instruction, with the directions available then: a GShare/TAGE response computed with this bundle's incoming history, otherwise the L0/L1 + bimodal prediction, or the bimodal entry for a branch that neither BTB holds. JAL, JALR, calls and returns append no bits. In bundle mode the bit is attributed to the bundle's last delivered conditional branch, so it is counted once even when the bundle spans several basic blocks. Predecode never waits for GShare/TAGE.

The history generator is a register. A lookup for the next bundle in fetch order starts in the cycle after every older bundle passed predecode, possibly before its instructions return from memory (the lookup needs only the PC). It is pipelined at one request per read port per cycle and answers after `latency` cycles (at least one). Each lookup carries its bundle and a generation number, so responses for flushed, refetched or invalidated bundles are dropped. With the RTL spill cells and a one-cycle memory, a bundle that leaves the completion FIFO in cycle *t* is predecoded in *t*+1, enters the output spill cell and is pushed into the issue queue at the end of *t*+2; the next bundle's lookup can start in *t*+2.

A response for an already predecoded bundle is compared with the early directions. If the next PC or the delivered slots change, fetch redirects: the bundle keeps its older slots, younger bundles and its dropped slots leave every stage including the issue queue, the RAS is restored from the bundle's checkpoint and the history is regenerated from the bundle's saved incoming history. If only the history changes (for example a branch to its own fall-through address), fetched instructions are kept, the history generator replays the younger predecoded bundles one per cycle, and their GShare/TAGE predictions are replayed. Dispatch takes an instruction only when its bundle's direction is final, so the backend never sees an early prediction that GShare/TAGE could still change.

Two histories are kept per thread. Each fetched instruction records the speculative history before its own contribution. Backend recovery restores that history plus the actual direction of a mispredicted conditional branch. A basic block records its incoming history and its combined contribution; merging combines them in program order from the older block's checkpoint, a flush rebuilds the recovery history from the mispredicted branch's block and sends it with the redirect PC, and publication extends the confirmed history. Conventional and Ideal Commit backends extend it at commit, in program order even when commit is out of order. The simulator asserts that every published block and committed branch continues the confirmed history and that block recovery histories equal the branch checkpoints. The BTQ only trains, with the metadata of the GShare/TAGE response that was used.

TAGE uses folded-history index and tag hashes, parallel lookups of all tables, provider and alternate selection, a USE_ALT_ON_NA counter for weak new entries, 3-bit counters, usefulness counters, allocation into a longer table with a free useful bit, usefulness decay on failed allocation and periodic alternate-bit aging. Training uses the metadata saved at prediction time, so it needs no extra SRAM read port. A write-bypass buffer supplies values written since then. Without a bypass hit, a stale saved value overwrites the newer update; the model counts that as a lost update. GShare follows the same rule. Each SRAM has read and write ports per cycle, optionally as one shared port. A prediction read has priority over a training write. A training write blocked by a port conflict stalls the queue head.

### Return address stack

The RAS is a circular buffer of full return addresses with valid bits and write generations, a stack pointer, a live-entry count and a logical depth. Calls push the return address, which is PC plus the instruction length. Returns read the valid top and pop. `jalr` with `rd` and `rs1` both link registers but different (x1/x5) pops, then pushes. A pop moves the pointer without destroying data. With predecode access, each dynamic call or return updates the RAS once, in fetch order, at the final stage. With `access_stage: pcgen`, the update uses L0/L1 call/return metadata. When predecode disagrees, that update is undone and reapplied, and younger bundles refetch, which the model counts as a RAS repair.

For a recognized return the target priority is a valid RAS top, then the L1 BTB, then the L0 BTB, then none. Only BTB data that has already arrived for that bundle counts, and a later L1 response never replaces a valid early RAS target. An invalid top, caused by underflow, overflow loss or corruption, falls back to the BTBs, and the reason is recorded. The BTBs keep learning actual return targets through normal training for that fallback. A RAS prediction never overrides an older taken branch in the same bundle.

Each control instruction carries only the stack pointer, live count, logical depth, the push generation and the saved top entry. Recovery restores the pointer and the top address. It then invalidates live entries below the top whose generation shows that a squashed younger push overwrote them, and finally applies the recovering instruction's own RAS action once. Unaffected older entries are kept. The same checkpoints serve frontend redirects, conventional ROB recovery and basic-block flushes. They live on the backend entry, by stable allocation id, so block merges, selective flushes, slot reuse and BTQ drops cannot change them. An `unlimited` depth never overwrites; `perfect: true` is a separate oracle.

### Branch training queue

Successfully dispatched control instructions (RTL issue) allocate BTQ entries, oldest first, while capacity lasts. A full queue drops the remaining training opportunities and never stalls dispatch, execution or commit. Recovery does not depend on the BTQ. An entry is confirmed when its instruction commits (conventional ROBs and Ideal Commit) or when its basic block's group completes. Younger groups can confirm first. An entry becomes safe at irrevocable commitment: instruction commit, or block publication. Training leaves only from the head of each thread's queue, in order, once the head is safe, so a younger confirmed entry never trains while an older instruction can still squash it. Recovery removes all younger entries, including confirmed ones, and keeps the mispredicted branch's own entry. Wrong-path entries are always removed before they become safe, so wrong-path training is impossible. Training uses the original fetch PC, history and saved metadata with the actual outcome. It is limited by `btq.training_width` and the SRAM write ports. With `coalesce`, entries from the same fetch bundle share one masked row write.

### Wrong-path modes

| `wrong_path` | Behavior |
| --- | --- |
| `bubble` | Fetch stops when the followed path leaves the trace; only frontend corrections or backend recovery restart it |
| `frontend` | Wrong-path bundles use the I-cache, completion FIFO, predecode, history, RAS and IQ but wait at the IQ head until recovery flushes them |
| `full` | Wrong-path instructions also dispatch and use the ROB, blocks, PRFs, RS, execution units, load/store buffers, memory and CDB, then are squashed |

The frontend tracks the correct-path trace position separately from the fetch PC and never identifies a dynamic instruction by PC. Wrong-path encodings come from the ELF (`workload.elf`, set automatically for benchmark runs), or else from PCs seen in the trace; other PCs decode as 4-byte non-control filler. Wrong-path operands come from the encoding. Execution and memory latencies are sampled from the configured distributions. A load or store uses the last correct-path address at that PC, otherwise a private non-aliasing address. Wrong-path loads do not wait for wrong-path stores. Wrong-path control instructions never mispredict, because their real outcomes are unknown. Wrong-path work never updates architectural state or trains predictors.

### Statistics

Every report adds an `occupancy` section. For each structure it gives the capacity, the time-weighted mean over all simulated cycles including idle ones, the mean as a percentage of capacity, the peak, a histogram, empty and full cycles and percentages, allocation failures and stall cycles. Unlimited structures report `capacity: unlimited` with a null percentage and full count. The structures are the ROB, each RS, load and store buffers, outstanding loads, MSHRs, CDB backlog, block slots and both PRFs. Frontend runs add the fetch FIFO, I-cache outstanding requests, both spill-cell stages, the IQ, the BTQ, confirmed BTQ entries, the RAS logical depth, valid RAS entries and the predictor bypass buffers. SMT reports put shared structures in the aggregate and private ones under each thread. All values are in `comparison.csv`/`summary.csv` as `occupancy:<structure>:<field>` and in `occupancy.csv`. Frontend runs add a `frontend` section, exported as `frontend:<metric>`.

| Metric | Definition |
| --- | --- |
| `fetch_ipc`, `correct_path_fetch_ipc` | Instructions entering the IQ per cycle; only correct-path ones |
| `issue_ipc`, `committed_ipc` | Dispatched (all paths) and committed instructions per cycle |
| `frontend_starvation` | Fraction of cycles whose dispatch stopped on an empty IQ, outside recovery |
| `backend_starvation` | Fraction of cycles whose dispatch stopped on a backend resource with a non-empty IQ |
| `mpki`, `conditional_mpki`, `target_mpki`, `return_mpki` | Backend-detected mispredictions per 1000 committed instructions, by type |
| `l0_accuracy`, `l1_accuracy`, `final_accuracy` | Correct next-PC predictions per stage over correct-path control instructions, counted once at the final stage; `*_direction_accuracy` covers conditional branches and `*_target_accuracy` taken non-conditional transfers |
| `bp_override_useful/harmful:<stage>` | A stage made a previously wrong prediction correct, or a correct one wrong |
| `fe_redirects:<source>` | Redirects from `l0` (delayed), `l1`, `final`, `ras_repair` and `backend` |
| `ras_coverage`, `ras_accuracy`, `return_accuracy` | Correct-path returns with a valid RAS top; correct valid RAS predictions; returns not mispredicted by the backend |
| `ras_fallback_reason:<reason>`, `ras_fallback_l1/l0(_correct)` | Invalid-top causes and the BTB fallbacks with their accuracy |
| `ras_override_correct`, `ras_override_harmful` | A valid RAS target that differed from the BTB target and was right, or was wrong while the BTB was right |
| `btq_*` | Allocations, drops by path, trained, flushed and confirmed-then-flushed entries, head-of-line blocking cycles (head not yet safe while confirmed entries wait) and SRAM conflicts; latency samples for prediction→training, issue→confirmation, confirmation→training and residence |
| `branch_resolution_to_recovery`, `recovery_to_first_correct_fetch`, `recovery_to_first_correct_issue` | Detection to frontend flush; flush to the first correct-path bundle in the IQ; flush to its dispatch |
| `tage_*` | Provider and usefulness histograms, allocations per table, allocation failures, replacements, resets, bypass hits, stale metadata, lost updates and valid entries per table |
| `predictor_storage_bits` | Modeled predictor state, or null when any structure is unlimited |

Accuracy counts only correct-path predictions; wrong-path work appears separately as `fe_wrong_path_fetched`, `wrong_path_dispatched` and `icache_wrong_path_requests`. Stall reasons are mutually exclusive per dispatch cycle: the first applicable reason in the order redirect, recovery, empty IQ, wrong-path hold, then backend resources.

`simulation.warmup_instructions` simulates that many committed instructions first, then restarts every statistic while predictor, cache and pipeline state stay warm. The report's `warmup` section gives the boundary. SMT runs reject a warm-up because they measure until the reference workload completes.

### Figures

When frontend statistics exist, plots go under `plots/frontend`, `branch_prediction`, `ras`, `training`, `queue_occupancy`, `memory`, `recovery` and `ideal_comparison`. Single runs and sweeps draw grouped bars per architecture: throughput, starvation, wrong-path work, accuracy by stage, stacked MPKI, redirect sources, overrides, RAS events and accuracy, return target sources, BTQ events, latencies and conflicts, recovery latencies and the I-cache. They also draw TAGE provider, allocation and usefulness distributions, IPC against predictor storage, annotated heatmaps of mean, percentage, peak, empty, full and failure occupancy, and occupancy histograms. Sweeps add curves of IPC, MPKI, return MPKI and BTQ drops against the swept capacity. Benchmark suites draw annotated benchmark × architecture heatmaps of IPC, fetch IPC, starvation, MPKI, accuracy per stage, RAS coverage and return accuracy, return MPKI, BTQ drop rate, I-cache hit rate and recovery latency. They add occupancy heatmaps and IPC relative to the first variant of the same backend. The existing dashboard and suite figures include every `@variant`; its paired ratios still compare backend architectures only.

### Assumptions and limitations

- Traces cover the correct path only. Wrong-path operands, addresses and outcomes are approximated as described above.
- One request per fetch block; an instruction that straddles the block end is fetched with its block.
- The `len5` preset uses this model's RAS and BTQ-based commit-time training. The RTL restores its RAS from a resolution-time confirmed copy and trains the BTB and gshare at branch resolution, so `len5` matches the RTL's prediction structure and early-jump corrections, not its training timing (see [R01](../../tb/frontend/RTL_VERIFICATION_FINDINGS.md)).
- Write generations are unbounded integers in Python; hardware would use wrapping tags compared against the checkpoint.
- The bimodal table trains from its current value; only GShare and TAGE model saved-metadata staleness.
- I-cache hits and misses are sampled per request from one seeded stream per run, not from a tag array, so different wrong paths change later samples.
- Statistical mode steps every cycle when the frontend is enabled. The unified RS needs finite ALU, MUL and DIV counts.
- The Python model was not compared cycle by cycle against an RTL simulation, because the FuseSoC flow was unavailable. Its pipeline latencies come from the RTL sources and directed tests pin them.

## Reports and sweeps

```sh
make sim-sweep PRESET=merge-width
make sim-sweep PRESET=flush-width
make sim-sweep PRESET=branch-flush
make sim-sweep INSTRUCTIONS=1500
make sim-sweep SWEEP='simulation.dispatch_width=[2,4,8]'
make sim-sweep SWEEP='memory.l1.miss_probability=[0.05,0.15]'
```

Presets plot IPC versus merge width, flush width, maximum blocks, misprediction rate across flush widths, physical registers, ROB size and modeled storage. Sweep axes use dotted YAML paths and YAML lists. Join two paths with `+` to vary them together. Use repeated `--sweep` options with the CLI for a Cartesian product. A number selects fixed latency for a distribution and a YAML mapping sets the full distribution.

```sh
PYTHONPATH=python python -m system_level sweep \
  --sweep 'simulation.dispatch_width=[2,4,8]' \
  --sweep 'execution.units.alu.rs_size=[4,12]'
```

| Directory under `BUILD_DIR/simulation/` | Main outputs |
| --- | --- |
| `single/<run_name>/` | Resolved `config.yaml`, full `statistics.json`, `comparison.csv`, per-seed results, and `plots/` |
| `benchmarks/<suite_name>/` | `summary.csv`, `summary.json`, `per_seed_results.csv`, speedup tables, `individual_benchmarks/`, `summary.md`, `dashboard.html`, and suite-wide `plots/` |
| `sweeps/<sweep_name>/` | `results.csv`, full `statistics.json`, IPC summary, paired improvements, and `plots/` |
| `trace_artifacts/` | Firmware and Spike inputs, kept separately from statistics |

### Reading a benchmark matrix

Open `dashboard.html` directly in a browser. All controls and data needed to explore the matrix are embedded. The neighboring CSV and JSON links open the complete saved measurements. Rows select the program on thread 0, columns the program on thread 1. Swapping programs can change scheduling and sampled outcomes. The dashboard shows the measured direction only, outlines identical workloads, and marks unmeasured cells with hatching. A failed work item is identified in the pair detail. A partially measured cell shows its contributing seed count.

Pick an architecture, execution view and metric. Heatmap cells show rounded values and mark missing results with an em dash. Hover or focus a cell for its full-precision estimate, interval, reference thread, completion cycles and IPC. Click it for a compact comparison of all architectures. Filter both axes by entering one or more comma-separated names. Sort by name or normal OoO isolated IPC. The highest/lowest buttons select an observed cell within the filter. On a narrow screen the matrix pane scrolls and the comparison appears beneath it.

For a mixed pair, **serial pair IPC** uses two complete isolated iterations, total instructions divided by their summed cycles. The isolated view also shows each thread's isolated IPC. **SMT aggregate IPC** and each thread's **SMT IPC** use the same core-cycle denominator and include any partial iteration through reference completion. An SMT-disabled suite shows single-thread IPC. **Weighted speedup** sums each thread's measured IPC divided by its own sampled isolated IPC. The relative view includes each thread's IPC ratio and weighted speedup. Architecture IPC ratios use matching pair orientation, seeds, workload and reference policy. A value above 1 favors the numerator. Missing comparisons stay blank. The suite overview gives each pair equal weight and reports the geometric mean of the pair-level mean ratios. Existing CSV tables retain their original aggregation, including the per-seed geometric means. Seed intervals are deterministic percentile bootstrap estimates; a single seed has no uncertainty interval.

### Plot selection and regeneration

```yaml
plotting:
  preset: essential  # essential | detailed | none
```

- **essential** generates the offline dashboard and suite-wide plots. IPC heatmaps are under `plots/performance/` as `ipc.png`, `thread_0_ipc.png`, `thread_1_ipc.png` and `isolated_ipc.png` where the corresponding data exists. The preset also includes architecture ratios, weighted speedup, improvement distribution, geometric means, backend pressure, basic-block engine use, storage breakdown and throughput versus storage when applicable. Architecture-ratio and weighted-speedup heatmaps also have PDF copies. `summary.md` links the available figures, raw data, and largest observed gains and regressions.
- **detailed** adds a bounded set of ROB, CDB and issue-utilization matrices for SMT suites. Figure count is independent of the number of pairs or seeds.
- **none** writes raw data and the suite Markdown overview. Single workloads and sweeps also honor the preset; their IPC figure is `plots/performance/ipc.png`.

```bash
make sim-plots INPUT=build/simulation/benchmarks/embench/summary.json PLOT_PRESET=essential
make sim-plots INPUT=build/simulation/benchmarks/embench/summary.json PLOT_PRESET=detailed
```

Regeneration reads saved JSON and publishes figures after rendering succeeds. It removes stale PNG, PDF and SVG figures from that report's `plots/` directory and leaves CSV, JSON, logs and sibling experiments intact. Use `OUTPUT` to render a separate copy. Raw statistics remain available with every preset, including counters outside the dashboard selection.

### Simulation and reporting performance

Timing sampling advances the original per-instruction random streams but initializes a generator only for outcomes that actually draw from it. Occupancy statistics use existing physical-register free lists and one execution-lane scan for shared and thread totals. Event records are built only when recording is enabled. The suite reuses the per-pair aggregate rows for its CSV and small-seed confidence intervals reuse repeated bootstrap samples. The shared SMT merge histogram records one observation per core cycle.

Occupancies are sampled at cycle end and include still-reserved flush state. Issue throughput counts starts per cycle. Aggregate issue utilization uses the sum of each station's peak starts, bounded per station by its size, issue width and execution-lane count. Older reports used the former global issue width as the denominator. The effective instruction window counts dispatched useful instructions that have not yet committed. Merge delay counts eligible pairs left after that cycle's merge budget. Flush histograms count reclamation operations, including partial restoration. The extra dispatch stall counter counts resource stalls that the outstanding reclamation can resolve. Cache outcome counts include requests from squashed attempts. All architectures reuse the same per-instruction outcomes for each paired seed.

### Storage assumptions and limits

The conventional designs include the architectural RF, value-bearing ROB, register-status tags and control bits. The LEN5 estimate adds its memory/order-critical and clearance fields and cursor state. The block design includes PRFs, physical-tag ROB entries, full maps and ownership bitmaps for every block slot, the architectural physical map, valid/write fields, register and ROB free state, allocation ordering, store-to-block links and budgeted checkpoint maps. Full block maps use `31 * ceil(log2(P_INT)) + 32 * ceil(log2(P_FP))` bits per block, plus `P_INT + P_FP` ownership bits. Resolved spans coalesce, so the estimate provisions a shadow per unresolved boundary. A hardware implementation can clear invalidated events and latch forwarded operands using bounded tags. Python's monotonic identities, object graphs and checkpoint dictionaries are bookkeeping and do not set the estimated hardware bit widths.

The estimates include RS operand and scheduling state, load and store buffer records and ordering bits, and one CDB result latch per execution lane. SMT duplicates private files, ROBs, commit/recovery control, store buffers, and PRF allocation state. It adds a one-bit owner to every shared RS, load-buffer and block entry, and to each buffered CDB result. A shared block pool of 16 entries with 64 physical registers in each bank uses `16 * (378 + 128 + 1) = 8,112` bits (1,014 bytes) for maps, ownership and thread tags. Checkpoint, control, and value storage are accounted separately. The conventional RF and block PRF value subtotals at 64 bits per register are 8,064 and 16,384 bits under SMT.

The figures report modeled state bits and rounded-up bytes. The expanded accounting applies to both modes, so storage totals in older reports can differ. Merge and flush widths affect arbitration and update ports. Their widths alone do not imply more state bits. The estimator excludes execution pipelines, combinational CDB wires, cache and predictor state, shared memory-service queues, and implementation-specific ECC, multiport overhead, routing, and timing costs. Any `unlimited` backend capacity or bandwidth makes the estimate null, like the ideal baselines; the frontend reports its own `predictor_storage_bits`. The model has no functional address generation, fault or CSR execution, or captured wrong-path trace. In statistical mode, SMT retains the simplified execution-lane model and advances the shared scheduler cycle by cycle. Use event-driven mode when modeling initiation intervals matters.
