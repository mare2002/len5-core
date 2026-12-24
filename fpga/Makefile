# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
SHELL := /bin/bash
.SHELLFLAGS := -eo pipefail -c
.NOTPARALLEL:
.DEFAULT_GOAL := help

# Only the two profile paths can be selected on the command line.
FPGA_CONFIG ?= fpga.config
LEN5_CONFIG ?= len5.config
assignments := $(foreach name,$(.VARIABLES),$(if $(findstring command line,$(origin $(name))),$(name)))
forbidden := $(filter-out FPGA_CONFIG LEN5_CONFIG,$(assignments))
ifneq ($(strip $(forbidden)),)
$(error Set $(forbidden) in fpga.config or len5.config. Only FPGA_CONFIG and LEN5_CONFIG paths are accepted)
endif

shell_quote = '$(subst ','"'"',$(1))'
settings := $(shell python3 -B scripts/profiles.py $(call shell_quote,$(FPGA_CONFIG)) $(call shell_quote,$(LEN5_CONFIG)))
ifneq ($(.SHELLSTATUS),0)
$(error Cannot load FPGA profiles)
endif
space := $(subst ,, )
$(foreach setting,$(settings),$(eval override export $(subst %20,$(space),$(setting))))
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
$(error The standalone Vitis and JTAG targets require BOARD=kr260 in fpga.config. Use export-pynq for zcu104)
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

.PHONY: help config setup elaborate synth impl bitstream xsa reports check-platform platform arm \
        program launch capture run software bundle test test-software test-memory memory \
        test-system test-board test-predictor reference compare clean pynq export-pynq \
        export-hardware import-hardware export-benchmarks test-pynq
help:
	@echo 'Hardware     setup elaborate synth impl bitstream xsa reports platform program'
	@echo 'Settings     edit fpga.config and len5.config. Only file paths can be passed to Make.'
	@echo 'Profiles     make FPGA_CONFIG=/path/to/fpga.config LEN5_CONFIG=/path/to/len5.config config'
	@echo 'Software     software/bundle arm launch run capture'
	@echo 'Portable     export-hardware | import-hardware (set HARDWARE in fpga.config)'
	@echo 'PYNQ         Select kr260 or zcu104 in fpga.config. pynq builds XSA + export, export-pynq packages existing hardware'
	@echo 'Laptop       export-benchmarks (optional HARDWARE in fpga.config) (no AMD tools)'
	@echo 'Python tests test-pynq (no board required)'
	@echo 'Tests        test test-memory test-predictor test-software test-board test-system reference compare'
	@echo 'One time     make bitstream xsa platform program'
	@echo 'Full suite   make run (configure UART, REPEAT and CAPTURE in fpga.config)'
	@echo 'fpga.config  SUITE=coremark|embench|all BENCHMARK=matmult-int CASE=coremark/performance'
	@echo 'Simulation   make test-system (set SMOKE=1 in fpga.config)'
	@echo 'Build under  $(out)     Hardware $(config)'

config:
	@python3 -B scripts/config.py
	@printf 'Hardware %s\nSoftware %s\n' "$$FPGA_HW" "$$FPGA_SW"

# Requesting both bitstream and XSA should route once.
ifneq ($(filter xsa pynq,$(MAKECMDGOALS)),)
bitstream: xsa
else
bitstream: config
	python3 -B scripts/hardware.py $@
endif
setup elaborate synth impl xsa reports: config
	python3 -B scripts/hardware.py $@

# Only the explicit hardware build target can start Vivado. Exports are reusable.
pynq: xsa export-pynq
export-hardware export-pynq import-hardware: config
	python3 -B scripts/portable.py $@

export-benchmarks: export FPGA_BENCHMARK_HW := $(HARDWARE)
export-benchmarks: bundle
	python3 -B scripts/portable.py $@

platform: config
	python3 -B scripts/hardware.py check-xsa
	cd "$$FPGA_HW" && vitis -s "$$FPGA_BOARD_DIR/software.py" platform

check-platform: config
	@python3 -B scripts/hardware.py $@

program: check-platform
	cd "$$FPGA_HW" && xsdb "$$FPGA_BOARD_DIR/program.tcl"

software: bundle
bundle: config
	python3 -B firmware/package.py

arm: check-platform bundle
	cd "$$FPGA_SW" && python3 -B "$$FPGA_BOARD_DIR/software.py" arm

launch: arm
	cd "$$FPGA_SW" && xsdb "$$FPGA_BOARD_DIR/launch.tcl"

ifeq ($(CAPTURE),0)
run: launch
else
run: arm
	@bash scripts/capture.sh launch
endif
capture: config
	@bash scripts/capture.sh

test: test-software test-board test-memory test-predictor test-pynq
test-software: config
	python3 -B firmware/test_build.py
	python3 -B arm/test/test_runner.py --config "$$FPGA_HW/config" --output "$$FPGA_HW/arm-test"
test-board: config
ifeq ($(BOARD),kr260)
	tclsh "$$FPGA_BOARD_DIR/test.tcl"
	python3 -B "$$FPGA_BOARD_DIR/test.py"
endif
	python3 -B boards/test_boards.py
test-pynq: config
	python3 -B scripts/test_portable.py
	python3 -B pynq/test_runner.py
test-predictor: config
	@for impl in rtl ../tb/memory; do \
		out="$$FPGA_HW/predictor/$${impl##*/}"; mkdir -p "$$out"; \
		verilator --binary -j 1 --timing --assert --top-module predictor_tb --Mdir "$$out" \
			"$$impl/sram_1r1w.sv" sim/predictor_tb.sv >"$$out/compile.log" 2>&1 || \
			{ tail -25 "$$out/compile.log"; exit 1; }; \
		"$$out/Vpredictor_tb"; \
	done

test-memory: config
	python3 -B scripts/test_memory.py

memory: config
	@ulimit -c 0; bash sim/model.sh memory >"$$FPGA_HW/memory-build.log" 2>&1 || \
		{ tail -25 "$$FPGA_HW/memory-build.log"; exit 1; }; \
	"$$FPGA_HW/model/memory-verilator/Vrunner_memory" | tee "$$FPGA_HW/memory-test.log"

test-system: bundle
	@test "$$SMOKE" = 1 || { echo 'Set SMOKE=1 in fpga.config for simulation'; exit 1; }
	@bash sim/model.sh sim >"$$FPGA_HW/model-build.log" 2>&1 || \
		{ tail -25 "$$FPGA_HW/model-build.log"; exit 1; }
	@ulimit -c 0; status=0; "$$FPGA_HW/model/sim-verilator/Vlen5_fpga" \
		>"$$FPGA_SW/system.log" 2>"$$FPGA_SW/sim.log" || status=$$?; \
	python3 -B arm/uart.py --manifest "$$FPGA_SW/manifest.json" --input "$$FPGA_SW/system.log" \
		--output "$$FPGA_SW/simulation"; exit $$status

reference: bundle
	python3 -B firmware/reference.py | tee "$$FPGA_SW/reference.log"

compare: config
	python3 -B sim/compare.py
clean:
	python3 -c 'import shutil, pathlib; p = pathlib.Path("../build/fpga/$(BOARD)"); p.exists() and shutil.rmtree(p)'
