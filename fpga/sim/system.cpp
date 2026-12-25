// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
#include "Vlen5_fpga.h"
#include "axi.hh"
#include "runner.h"
#include "runner_map.h"

static Bus<Vlen5_fpga> bus;

uint32_t pl_read(uint32_t addr) { return bus.read(addr); }
void pl_write(uint32_t addr, uint32_t value) { bus.write(addr, value); }
void pl_barrier() {}  // Blocking transactions retire only after R/B.
uint64_t host_ms() { return bus.cycles / (FREQ_MHZ * 1000); }

int main(int argc, char **argv) {
    Verilated::commandArgs(argc, argv);
    setvbuf(stdout, nullptr, _IOLBF, 0);
    bus.reset();
    int status = run_suite();
    bus.dut.final();
    std::fprintf(stderr, "Total simulated PL clocks including loader: %llu\n",
                 static_cast<unsigned long long>(bus.cycles));
    return status;
}
