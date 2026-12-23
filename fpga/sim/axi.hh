// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
#pragma once
#include <cstdint>
#include <cstdio>
#include <cstdlib>

#define CHECK(x) do { if (!(x)) { std::fprintf(stderr, "%s:%d failed: %s\n", __FILE__, __LINE__, #x); std::abort(); } } while (0)

// AXI-Lite master. Sample handshakes before the rising edge.
template<class Model>
struct Bus {
    Model dut;
    uint64_t cycles = 0;
    void tick() {
        dut.clk_i = 0;
        dut.eval();
        dut.clk_i = 1;
        dut.eval();
        ++cycles;
        dut.clk_i = 0;
        dut.eval();
    }
    void reset() {
        dut.s_axi_awvalid = dut.s_axi_wvalid = dut.s_axi_arvalid = 0;
        dut.s_axi_bready = dut.s_axi_rready = 0;
        dut.s_axi_awprot = dut.s_axi_arprot = 0;
        dut.rst_ni = 0;
        tick();
        tick();
        dut.rst_ni = 1;
        tick();
    }
    void write(uint32_t addr, uint32_t data, unsigned strobe=15, unsigned error=0) {
        dut.s_axi_awaddr = addr;
        dut.s_axi_awvalid = 1;
        dut.s_axi_wdata = data;
        dut.s_axi_wstrb = strobe;
        dut.s_axi_wvalid = 1;
        dut.s_axi_bready = 1;
        for (unsigned n=0; n<12; ++n) {
            bool aw = dut.s_axi_awready;
            bool w = dut.s_axi_wready;
            bool b = dut.s_axi_bvalid;
            if (b) CHECK(dut.s_axi_bresp == error);
            tick();
            if (aw) dut.s_axi_awvalid = 0;
            if (w) dut.s_axi_wvalid = 0;
            if (b) {
                dut.s_axi_bready = 0;
                return;
            }
        }
        CHECK(false);
    }
    uint32_t read(uint32_t addr, unsigned error=0) {
        dut.s_axi_araddr = addr;
        dut.s_axi_arvalid = 1;
        dut.s_axi_rready = 1;
        for (unsigned n=0; n<12; ++n) {
            bool ar = dut.s_axi_arready;
            bool r = dut.s_axi_rvalid;
            uint32_t data = dut.s_axi_rdata;
            if (r) CHECK(dut.s_axi_rresp == error);
            tick();
            if (ar) dut.s_axi_arvalid = 0;
            if (r) {
                dut.s_axi_rready = 0;
                return data;
            }
        }
        CHECK(false);
        return 0;
    }
};
