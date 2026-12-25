# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
SHELL := /bin/bash
.SHELLFLAGS := -eo pipefail -c
.NOTPARALLEL:
.DEFAULT_GOAL := help

# Only the two profile paths and the board can be selected on the command line.
FPGA_CONFIG ?= fpga.config
LEN5_CONFIG ?= len5.config
assignments := $(foreach name,$(.VARIABLES),$(if $(findstring command line,$(origin $(name))),$(name)))
forbidden := $(filter-out FPGA_CONFIG LEN5_CONFIG FPGA_BOARD,$(assignments))
ifneq ($(strip $(forbidden)),)
$(error Set $(forbidden) in fpga.config or len5.config. Only FPGA_BOARD and the FPGA_CONFIG and LEN5_CONFIG paths are accepted)
endif

shell_quote = '$(subst ','"'"',$(1))'
settings := $(shell python3 -B scripts/profiles.py $(call shell_quote,$(FPGA_CONFIG)) $(call shell_quote,$(LEN5_CONFIG)))
ifneq ($(.SHELLSTATUS),0)
$(error Cannot load FPGA profiles)
endif
space := $(subst ,, )
$(foreach setting,$(settings),$(eval override export $(subst %20,$(space),$(setting))))
# FPGA_BOARD replaces BOARD from fpga.config for every target of this invocation.
ifneq ($(strip $(FPGA_BOARD)),)
ifeq ($(filter $(FPGA_BOARD),kr260 zcu104),)
$(error Unknown FPGA_BOARD=$(FPGA_BOARD), use kr260 or zcu104)
endif
override export BOARD := $(strip $(FPGA_BOARD))
endif
unexport FPGA_BOARD
export FPGA_CONFIG LEN5_CONFIG
unexport FPGA_BENCHMARK_HW
ifeq ($(VIVADO_THREADS),auto)
unexport VIVADO_THREADS
endif
ifeq ($(FPGA_REF),)
unexport FPGA_REF
endif
ifeq ($(BOARD),zcu104)
ifneq ($(filter platform check-platform arm program launch run capture,$(MAKECMDGOALS)),)
$(error The standalone Vitis and JTAG targets require BOARD=kr260 in fpga.config or FPGA_BOARD=kr260. Use export-pynq for zcu104)
endif
endif
export PYTHONDONTWRITEBYTECODE := 1
export FPGA_ROOT := $(CURDIR)
export FPGA_BOARD_DIR := $(CURDIR)/boards/$(BOARD)
out := $(abspath ../build/fpga/$(BOARD))
config := $(FREQ_MHZ)MHz-i$(IMEM_SIZE_BYTES)l$(IMEM_LATENCY)-d$(DMEM_SIZE_BYTES)l$(DMEM_LATENCY)
ifeq ($(RETIMING),1)
config := $(config)-retimed
endif
config := $(config)-cpu$(LEN5_PROFILE)
export FPGA_HW := $(out)/hw/$(config)
export FPGA_EXPORT := $(out)/export/$(config)
export FPGA_SW := $(out)/sw/$(config)/$(SUITE)-$(BENCHMARK)-$(subst /,-,$(CASE))-s$(SMOKE)-r$(REPEAT)
export XILINX_VITIS_DATA_DIR := $(FPGA_HW)/vitis_config

# FuseSoC arguments. len5_fpga.core describes the rest of the build.
project := $(FPGA_HW)/project/$(BOARD)-vivado
xpr := polito_len5_fpga_0.1.0.xpr
fusesoc = cd .. && fusesoc run --no-export --target=$(BOARD) --tool=vivado \
	--build-root "$$FPGA_HW/project" $(1) polito:len5:fpga \
	$(foreach key,FREQ_MHZ IMEM_SIZE_BYTES DMEM_SIZE_BYTES IMEM_LATENCY DMEM_LATENCY,--$(key)=$($(key))) \
	$(if $(BOARD_REPO),--board_repo_paths="$$BOARD_REPO")

.PHONY: help vivado-fpga vivado-fpga-nobuild config setup elaborate synth impl bitstream xsa reports check-platform platform arm \
        program launch capture run software bundle test test-software test-memory memory \
        test-system test-board test-predictor reference compare clean pynq export-pynq \
        export-hardware import-hardware export-benchmarks test-pynq
# Descriptions are the "## target: text" lines next to each rule, grouped by "## @section".
# Keep the "Hardware" line last, scripts/test_portable.py reads the configuration name from it.
help:
	@echo 'Usage: make <target> [FPGA_BOARD=kr260|zcu104] [FPGA_CONFIG=<file>] [LEN5_CONFIG=<file>]'
	@awk '/^## @section / {printf "\n%s\n", substr($$0, 13); next} \
		/^## [a-z-]+: / {name = $$2; sub(/:$$/, "", name); sub(/^## [a-z-]+: /, ""); printf "  %-20s %s\n", name, $$0}' \
		$(firstword $(MAKEFILE_LIST))
	@printf '\n%s\n' 'Settings'
	@printf '  %-20s %s\n' \
		'FPGA_BOARD' 'Replaces BOARD from fpga.config. Pass the same value to every target of a build' \
		'FPGA_CONFIG' 'Board, clock, memories, Vivado threads, benchmark selection and UART (default fpga.config)' \
		'LEN5_CONFIG' 'Processor configuration (default len5.config)' \
		'' 'Everything else is set in these two files and rejected on the command line'
	@printf '\n%s\n' 'Current selection'
	@echo '  Build under  $(out)     Hardware $(config)'

## @section Configuration
## config: Check both configuration files, generate the RTL package and address map, print the output directories
config:
	@python3 -B scripts/config.py
	@printf 'Hardware %s\nSoftware %s\n' "$$FPGA_HW" "$$FPGA_SW"

## @section Hardware build (needs Vivado, every target starts from a clean project)
## vivado-fpga: Full FuseSoC build: synthesis, implementation, timing and DRC checks, bitstream and XSA
# One FuseSoC build runs synthesis, implementation, checks, bitstream and XSA export.
# Its last hook writes hardware.json. Remove the old one so a failed build cannot be exported.
vivado-fpga: config
	@python3 -B scripts/hardware.py check-board
	@rm -f "$$FPGA_HW/hardware.json" "$$FPGA_HW/len5.bit" "$$FPGA_HW/len5.xsa"
	$(call fusesoc,--build)
## xsa: Same as vivado-fpga, as are bitstream, impl and reports
xsa bitstream impl reports: vivado-fpga

## vivado-fpga-nobuild: Only generate the build directory with FuseSoC, without starting Vivado (alias: setup)
# Create the build directory only. Synthesis and elaboration continue from there.
vivado-fpga-nobuild: config
	@python3 -B scripts/hardware.py check-board
	$(call fusesoc,--setup)
setup: vivado-fpga-nobuild
## synth: Create the project and block design, then stop after synthesis
synth: vivado-fpga-nobuild
	cd "$(project)" && make synth
## elaborate: Create the project and block design, then only elaborate the RTL. Quick check of the setup
elaborate: vivado-fpga-nobuild
	cd "$(project)" && make $(xpr) && \
		vivado -notrace -mode batch -source "$$FPGA_ROOT/boards/elaborate.tcl" $(xpr)

## @section Packages (only pynq needs Vivado)
## pynq: Run vivado-fpga, then export-pynq
## export-pynq: Package an existing build for PYNQ: bitstream, HWH, Python driver and notebook
## export-hardware: Package an existing build, including the XSA, for another checkout of the same sources
## import-hardware: Import such a package from HARDWARE in fpga.config after checking it against the sources
# Only the explicit hardware build target can start Vivado. Exports are reusable.
pynq: vivado-fpga export-pynq
export-hardware export-pynq import-hardware: config
	python3 -B scripts/portable.py $@

## @section Benchmark software (needs the RISC-V compiler, no AMD tools)
## bundle: Cross-compile the selected benchmarks into one image for the runner (alias: software)
software: bundle
bundle: config
	python3 -B firmware/package.py

## export-benchmarks: Build and package the selected benchmarks to upload next to the PYNQ package
export-benchmarks: export FPGA_BENCHMARK_HW := $(HARDWARE)
export-benchmarks: bundle
	python3 -B scripts/portable.py $@

## @section KR260 standalone application (needs Vitis, KR260 only)
## platform: Build the Vitis platform from the XSA: A53 BSP, FSBL and PMU firmware
platform: config
	python3 -B scripts/hardware.py check-xsa
	cd "$$FPGA_HW" && vitis -s "$$FPGA_BOARD_DIR/software.py" platform

## check-platform: Check that the hardware and platform are present and match the current sources
check-platform: config
	@python3 -B scripts/hardware.py $@

## program: Reset the board over JTAG, load the bitstream and boot the FSBL. Once per power-up or new bitstream
program: check-platform
	cd "$$FPGA_HW" && xsdb "$$FPGA_BOARD_DIR/program.tcl"

## arm: Build the A53 application that contains the benchmark image
arm: check-platform bundle
	cd "$$FPGA_SW" && python3 -B "$$FPGA_BOARD_DIR/software.py" arm

## launch: Build the application and start it over JTAG, without recording the UART
launch: arm
	cd "$$FPGA_SW" && xsdb "$$FPGA_BOARD_DIR/launch.tcl"

## run: Build, start and record the UART output (launch only if CAPTURE=0)
ifeq ($(CAPTURE),0)
run: launch
else
run: arm
	@bash scripts/capture.sh launch
endif
## capture: Record the UART output of a session that is started separately
capture: config
	@bash scripts/capture.sh

## @section Tests (no board or Vivado needed)
## test: Run test-software, test-board, test-memory, test-predictor and test-pynq
test: test-software test-board test-memory test-predictor test-pynq
## test-software: Benchmark packer, ARM runner and UART log parser, on the host
test-software: config
	python3 -B firmware/test_build.py
	python3 -B arm/test/test_runner.py --config "$$FPGA_HW/config" --output "$$FPGA_HW/arm-test"
## test-board: Board presets, block design and run settings Tcl, on stub commands
test-board: config
ifeq ($(BOARD),kr260)
	tclsh "$$FPGA_BOARD_DIR/test.tcl"
	python3 -B "$$FPGA_BOARD_DIR/test.py"
endif
	python3 -B boards/test_boards.py
## test-pynq: Export, import, driver and notebook, on a simulated PYNQ board
test-pynq: config
	python3 -B scripts/test_portable.py
	python3 -B pynq/test_runner.py
## test-predictor: Branch predictor SRAM model for FPGA and simulation, in Verilator
test-predictor: config
	@for impl in rtl ../tb/memory; do \
		out="$$FPGA_HW/predictor/$${impl##*/}"; mkdir -p "$$out"; \
		verilator --binary -j 1 --timing --assert --top-module predictor_tb --Mdir "$$out" \
			"$$impl/sram_1r1w.sv" sim/predictor_tb.sv >"$$out/compile.log" 2>&1 || \
			{ tail -25 "$$out/compile.log"; exit 1; }; \
		"$$out/Vpredictor_tb"; \
	done

## test-memory: AXI loader and memories at every latency combination, in Verilator
test-memory: config
	python3 -B scripts/test_memory.py

## memory: Same test for the selected memory configuration only
memory: config
	@ulimit -c 0; bash sim/model.sh memory >"$$FPGA_HW/memory-build.log" 2>&1 || \
		{ tail -25 "$$FPGA_HW/memory-build.log"; exit 1; }; \
	"$$FPGA_HW/model/memory-verilator/Vrunner_memory" | tee "$$FPGA_HW/memory-test.log"

## @section Full system simulation (set SMOKE=1 in fpga.config, slow)
## test-system: Run the selected benchmarks on the complete design in Verilator
test-system: bundle
	@test "$$SMOKE" = 1 || { echo 'Set SMOKE=1 in fpga.config for simulation'; exit 1; }
	@bash sim/model.sh sim >"$$FPGA_HW/model-build.log" 2>&1 || \
		{ tail -25 "$$FPGA_HW/model-build.log"; exit 1; }
	@ulimit -c 0; status=0; "$$FPGA_HW/model/sim-verilator/Vlen5_fpga" \
		>"$$FPGA_SW/system.log" 2>"$$FPGA_SW/sim.log" || status=$$?; \
	python3 -B arm/uart.py --manifest "$$FPGA_SW/manifest.json" --input "$$FPGA_SW/system.log" \
		--output "$$FPGA_SW/simulation"; exit $$status

## reference: Run the same benchmarks in the LEN5 testbench to get reference results
reference: bundle
	python3 -B firmware/reference.py | tee "$$FPGA_SW/reference.log"

## compare: Compare the output and timing of test-system with the reference
compare: config
	python3 -B sim/compare.py

## @section Cleanup
## clean: Delete all build output of the selected board, including packages and UART recordings
clean:
	python3 -c 'import shutil, pathlib; p = pathlib.Path("../build/fpga/$(BOARD)"); p.exists() and shutil.rmtree(p)'
