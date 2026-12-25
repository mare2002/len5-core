#!/usr/bin/env bash
# Use the Edalize Verilator command file for both the component and full CPU.
set -euo pipefail
target=$1
case "$target" in
    memory) top=runner_memory; test=memory ;;
    sim) top=len5_fpga; test=system ;;
    *) exit 2 ;;
esac
cd "$FPGA_ROOT/.."
out="$FPGA_HW/model/$target-verilator"
args=()
for var in IMEM_SIZE_BYTES DMEM_SIZE_BYTES IMEM_LATENCY DMEM_LATENCY FREQ_MHZ; do
    args+=("--$var=${!var}")
done
# A fresh setup removes compiled models. Keep Verilator's incremental build
# intact when only a benchmark or test harness changes.
if [[ ! -f $out/Makefile || "$FPGA_ROOT/len5_fpga.core" -nt $out/Makefile ||
      fusesoc.conf -nt $out/Makefile || -n $(find rtl -name '*.core' -newer "$out/Makefile" -print -quit) ]]; then
    fusesoc run --no-export --target="$target" --tool=verilator --build-root "$FPGA_HW/model" \
        --setup polito:len5:fpga "${args[@]}"
fi
cd "$out"
export CCACHE_DISABLE=1
extra=()
if [[ $target == sim ]]; then
    for src in "$FPGA_ROOT/arm/runner.c" "$FPGA_SW/bundle.c"; do
        cc -std=c11 -O2 -I"$FPGA_ROOT/arm" -I"$FPGA_HW/config" -c "$src" -o "$(basename "$src" .c).o"
    done
    extra+=("$out/runner.o" "$out/bundle.o")
fi
# Edalize generates the C++ flags and every RTL dependency. Bundle changes
# only require relinking. Verilator compares source timestamps on reentry.
make -j1 -f Makefile -f - generate TOP="$top" TEST="$FPGA_ROOT/sim/$test.cpp" \
    INC="-I$FPGA_ROOT/arm -I$FPGA_HW/config" OBJS="${extra[*]}" <<'MAKE'
.PHONY: generate
generate:
	$(VERILATOR) -f $(VC_FILE) $(VERILATOR_OPTIONS) --threads 1 -CFLAGS "$(INC)" $(TEST) $(OBJS)
MAKE
make -j"${JOBS:-1}" -f "V$top.mk" -f - "V$top" OPT_FAST=-O1 OBJCACHE= <<<"$test.o: ${extra[*]}"
