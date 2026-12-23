// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
#include "Vrunner_memory.h"
#include "axi.hh"
#include "runner_map.h"
#include <array>
#include <vector>

static Bus<Vrunner_memory> bus;
static auto &d = bus.dut;

static uint32_t pattern(unsigned pos) { return pos * 0x7b67d53u + 0xdeadfeef; }
static void expect_instr(unsigned off) {
    CHECK(d.instr_rvalid_o && !d.instr_except_raised_o);
    for (unsigned lane=0; lane<8; ++lane)
        CHECK(d.instr_rdata_o[lane] == pattern(off + lane*4));
}
static void issue_store(uint32_t addr, uint64_t data, unsigned be=1, unsigned tag=3) {
    d.data_store_addr_i = addr;
    d.data_store_wdata_i = data;
    d.data_store_be_i = be;
    d.data_store_tag_i = tag;
    d.data_store_req_i = 1;
    d.eval();
    CHECK(d.data_store_gnt_o);
    bus.tick();
    d.data_store_req_i = 0;
    CHECK(d.data_store_rvalid_o && d.data_store_tag_o == tag);
}

static void clear_and_load() {
    bus.write(REG_CMD, CMD_CLEAR);
    CHECK(bus.read(REG_STATUS) == STATUS_READY);
    CHECK(bus.read(REG_COUNT) == 0 && bus.read(REG_EXIT) == 0);
    bus.write(IMEM_OFFSET, pattern(0));
    bus.write(REG_CMD, CMD_START, 15, 2);  // no data bank write yet
    bus.write(DMEM_OFFSET, pattern(0));
    bus.write(DMEM_OFFSET+4, pattern(4));
}
static void start() {
    clear_and_load();
    bus.write(REG_CMD, CMD_START);
    CHECK(d.core_rst_no);
    CHECK(!d.instr_rvalid_o && !d.data_load_rvalid_o && !d.data_store_rvalid_o);
}
static void loader() {
    CHECK(!d.core_rst_no && !d.instr_gnt_o && !d.data_load_gnt_o && !d.data_store_gnt_o);
    CHECK(bus.read(REG_ID) == RUNNER_ID && bus.read(REG_BOOT_PC) == BOOT_PC);
    CHECK(bus.read(REG_LATENCY) == (IMEM_LATENCY | (DMEM_LATENCY<<16)));
    CHECK(bus.read(REG_IMEM_SIZE) == IMEM_SIZE_BYTES && bus.read(REG_DMEM_SIZE) == DMEM_SIZE_BYTES);
    bus.write(REG_CMD, CMD_START, 15, 2);
    bus.write(REG_CMD, CMD_CLEAR, 1, 2);
    bus.write(LOG_OFFSET, 0x123, 15, 2);
    bus.write(REG_ID, 0, 15, 2);
    bus.read(REG_CMD, 2);
    bus.read(LOG_OFFSET+LOG_SIZE_BYTES, 2);
    bus.write(REG_SESSION, 0xc001);
    for (uint32_t base: {IMEM_OFFSET, DMEM_OFFSET}) {
        uint32_t end = base + (base == IMEM_OFFSET ? IMEM_SIZE_BYTES : DMEM_SIZE_BYTES);
        for (uint32_t a: {base, end-4}) {
            bus.write(a, 0x44332211);
            bus.write(a, 0x66005500, 10);
            bus.write(a, 0xffffffff, 0);
            CHECK(bus.read(a) == 0x66335511);
        }
        for (uint32_t a: {base-4, base+1, end}) {
            bus.write(a, 0xfeed, 15, 2);
            CHECK(bus.read(a, 2) == 0);
        }
    }
    // Every 32-bit subword across every physical bank, including both ends.
    for (uint32_t base: {IMEM_OFFSET, DMEM_OFFSET}) {
        unsigned size = base == IMEM_OFFSET ? IMEM_SIZE_BYTES : DMEM_SIZE_BYTES;
        for (unsigned i=0; i<size; i+=4) bus.write(base+i, pattern(i));
        for (unsigned i=0; i<size; i+=4) CHECK(bus.read(base+i) == pattern(i));
    }
}

static void handoff() {
    clear_and_load();
    // R must not be lost when AW for START arrives on the same edge.
    d.s_axi_arvalid = d.s_axi_awvalid = 1;
    d.s_axi_araddr = IMEM_OFFSET+28;
    d.s_axi_awaddr = REG_CMD;
    CHECK(d.s_axi_awready && d.s_axi_arready);
    bus.tick();
    d.s_axi_awvalid = d.s_axi_arvalid = 0;
    d.s_axi_wdata = CMD_START;
    d.s_axi_wstrb = 15;
    d.s_axi_wvalid = 1;
    for (int i=0; i<5; ++i) {
        bus.tick();
        CHECK(!d.core_rst_no && !d.s_axi_bvalid);
        if (i) CHECK(d.s_axi_rvalid && !d.s_axi_rresp && d.s_axi_rdata == pattern(28));
    }
    d.s_axi_rready = 1;
    bus.tick();
    d.s_axi_rready = 0;
    CHECK(d.s_axi_wready);
    bus.tick();
    d.s_axi_wvalid = 0;
    bus.tick();
    for (int i=0; i<4; ++i) {
        CHECK(d.s_axi_bvalid && !d.s_axi_bresp && d.core_rst_no);
        bus.tick();
    }
    d.s_axi_bready = 1;
    bus.tick();
    d.s_axi_bready = 0;
    CHECK(bus.read(REG_RUNS) == 1);
    // W arrives during execution, AW arrives after exit. Reject the write.
    d.s_axi_wdata = 0;
    d.s_axi_wvalid = 1;
    CHECK(d.s_axi_wready);
    bus.tick();
    d.s_axi_wvalid = 0;
    issue_store(EXIT_ADDR, 0);
    bus.tick();
    CHECK(!d.core_rst_no && d.s_axi_awready);
    d.s_axi_awaddr = IMEM_OFFSET;
    d.s_axi_awvalid = 1;
    bus.tick();
    d.s_axi_awvalid = 0;
    bus.tick();
    CHECK(d.s_axi_bvalid && d.s_axi_bresp == 2);
    d.s_axi_bready = 1;
    bus.tick();
    d.s_axi_bready = 0;
    CHECK(bus.read(IMEM_OFFSET) == pattern(0));
    bus.write(REG_CMD, CMD_START, 15, 2); // sticky DONE needs CLEAR
}

static unsigned io(unsigned n) {
    return n%2 ? IMEM_SIZE_BYTES-32-(n%16)*32 : (n%17)*32;
}
static unsigned data_offset(unsigned n) {
    return ((n*32768) % DMEM_SIZE_BYTES) + (n%16)*8;
}

// Return a trace to compare unpolled execution against hostile PS accesses.
static std::vector<uint64_t> burst(bool polling) {
    start();
    std::vector<uint64_t> trace;
    constexpr int count = 96;
    unsigned replies = 0;
    for (int i=0; i<count+2; ++i) {
        d.instr_addr_i = IMEM_BASE_ADDR + io(i);
        d.instr_req_i = d.data_load_req_i = d.data_store_req_i = (i<count);
        d.data_load_addr_i = DMEM_BASE_ADDR + data_offset(i);
        d.data_load_be_i = 0xff;
        d.data_load_tag_i = i%8;
        d.data_store_addr_i = DMEM_BASE_ADDR + 256 + i;
        d.data_store_be_i = 1;
        d.data_store_tag_i = i%16;
        d.data_store_wdata_i = 0xa0+i;
        if (polling && i<count) {
            d.s_axi_arvalid = i%12 == 0 || i%12 == 6;
            d.s_axi_araddr = i%12 == 0 ? REG_STATUS : IMEM_OFFSET;
            d.s_axi_awvalid = d.s_axi_wvalid = i%12 == 0;
            d.s_axi_awaddr = DMEM_OFFSET + data_offset(i);
            d.s_axi_wdata = 0;
            d.s_axi_bready = 1;
            d.s_axi_rready = i%12 >= 5; // Hold R until after the denied write receives B.
        }
        d.eval();
        CHECK(d.instr_gnt_o && d.data_load_gnt_o && d.data_store_gnt_o);
        bus.tick();
        const int a = i+1-IMEM_LATENCY, b = i+1-DMEM_LATENCY;
        CHECK(d.instr_rvalid_o == (a>=0 && a<count));
        CHECK(d.data_load_rvalid_o == (b>=0 && b<count));
        CHECK(d.data_store_rvalid_o == (i<count));
        if (d.instr_rvalid_o) {
            expect_instr(io(a));
            for (int j=0; j<8; ++j) trace.push_back(d.instr_rdata_o[j]);
        }
        if (d.data_load_rvalid_o) {
            auto off = data_offset(b);
            CHECK(!d.data_load_except_raised_o && d.data_load_tag_o == b%8);
            CHECK(d.data_load_rdata_o == (pattern(off) | (uint64_t(pattern(off+4))<<32)));
            trace.push_back(d.data_load_rdata_o);
        }
        if (d.data_store_rvalid_o) CHECK(d.data_store_tag_o == i%16 && !d.data_store_except_raised_o);
        if (d.s_axi_rvalid) {
            if (i%12 >= 2 && i%12 < 5) CHECK(!d.s_axi_rresp && d.s_axi_rdata == STATUS_RUNNING);
            else CHECK(i%12 == 8 && d.s_axi_rresp == 2 && !d.s_axi_rdata);
            ++replies;
        }
        if (d.s_axi_bvalid) {
            CHECK(i%12 == 3 && d.s_axi_bresp == 2);
            ++replies;
        }
    }
    CHECK(replies == (polling ? 40u : 0u));
    d.s_axi_bready = d.s_axi_rready = 0;
    issue_store(EXIT_ADDR, 6);
    CHECK(bus.read(REG_STATUS) == (STATUS_READY|STATUS_DONE));
    CHECK(bus.read(REG_EXIT) == 6);
    for (int i=0; i<count; i+=4)
        CHECK(bus.read(DMEM_OFFSET+256+i) == (0xa3a2a1a0u + i*0x01010101u));
    return trace;
}

static void stalls() {
    start();
    bus.read(LOG_OFFSET, 2);
    bus.read(DMEM_OFFSET, 2);
    bus.write(IMEM_OFFSET+4, 0, 15, 2);
    bus.write(REG_CMD, CMD_CLEAR, 15, 2);
    bus.write(REG_CMD, CMD_START, 15, 2);
    d.instr_rready_i = d.data_load_rready_i = d.data_store_rready_i = 0;
    d.instr_addr_i = IMEM_BASE_ADDR + 4; // fetch aligns to complete bundle
    d.data_load_be_i = 3;
    d.data_load_addr_i = DMEM_BASE_ADDR+6;
    d.data_load_tag_i = 5;
    d.instr_req_i = d.data_load_req_i = 1;
    issue_store(SERIAL_ADDR, 'A');
    d.instr_req_i = d.data_load_req_i = 0;
    d.data_load_flush_i = 1; // load buffer drains on redirect
    bus.tick();
    d.data_load_flush_i = 0;
    d.data_store_req_i = 1;
    d.data_store_wdata_i = 'B';
    for (int i=0; i<5; ++i) {
        bus.tick();
        expect_instr(0);
        CHECK(!d.instr_gnt_o && !d.data_load_gnt_o && !d.data_store_gnt_o);
        CHECK(d.data_load_rvalid_o && d.data_load_tag_o == 5 && d.data_load_rdata_o == pattern(4)>>16);
        CHECK(d.data_store_rvalid_o && d.data_store_tag_o == 3);
    }
    d.instr_rready_i = d.data_load_rready_i = d.data_store_rready_i = 1;
    bus.tick();
    d.data_store_req_i = 0;
    CHECK(!d.instr_rvalid_o && !d.data_load_rvalid_o && d.data_store_rvalid_o);
    d.instr_req_i = 1;
    d.instr_addr_i = IMEM_BASE_ADDR;
    bus.tick();
    d.instr_req_i = 0;
    d.mem_flush_i = 1;
    bus.tick();
    d.mem_flush_i = 0;
    bus.tick();
    CHECK(!d.instr_rvalid_o);

    // Only the conflicting word is interlocked. A later load sees new data.
    d.data_load_addr_i = DMEM_BASE_ADDR;
    d.data_load_be_i = 0xff;
    d.data_load_req_i = 1;
    d.data_store_req_i = 1;
    d.data_store_addr_i = DMEM_BASE_ADDR+2;
    d.data_store_wdata_i = 0xdeadbcde;
    d.data_store_be_i = 3;
    d.eval();
    CHECK(!d.data_load_gnt_o && d.data_store_gnt_o);
    bus.tick();
    d.data_store_req_i = 0;
    d.eval();
    CHECK(d.data_load_gnt_o);
    bus.tick();
    d.data_load_req_i = 0;
    if (DMEM_LATENCY == 2) bus.tick();
    CHECK(d.data_load_rvalid_o && uint32_t(d.data_load_rdata_o) == (0xbcde0000|(pattern(0)&0xffff)));

    // Leave stalled responses in both pipes when the PS aborts.
    d.instr_req_i = d.data_load_req_i = 1;
    d.data_load_addr_i = DMEM_BASE_ADDR + DMEM_SIZE_BYTES;
    d.instr_addr_i = IMEM_BASE_ADDR-4;
    d.eval();
    CHECK(d.instr_gnt_o && d.data_load_gnt_o);
    bus.tick();
    d.data_load_rready_i = d.instr_rready_i = 0;
    d.instr_req_i = d.data_load_req_i = 0;
    bus.tick();
    CHECK(d.instr_rvalid_o && d.instr_except_raised_o == 255 && (d.instr_except_code_o&31) == 1);
    CHECK(d.data_load_rvalid_o && d.data_load_except_raised_o && d.data_load_except_code_o == 5);
    bus.write(REG_CMD, CMD_ABORT);
    CHECK(!d.core_rst_no && !d.instr_rvalid_o && !d.data_load_rvalid_o);
    CHECK(bus.read(REG_STATUS) == (STATUS_ABORTED|STATUS_ERROR|STATUS_DONE|STATUS_READY));
    CHECK(bus.read(REG_COUNT)==2 && (bus.read(LOG_OFFSET)&65535)==0x4241);
    d.instr_rready_i = d.data_load_rready_i = 1;
    start();
    issue_store(SERIAL_ADDR, 'C');
    issue_store(EXIT_ADDR, 0);
    CHECK(bus.read(REG_COUNT)==1 && (bus.read(LOG_OFFSET)&255)=='C');
    CHECK(bus.read(REG_STATUS)==(STATUS_DONE|STATUS_READY));
}

static void bounds() {
    start();
    d.instr_addr_i = IMEM_BASE_ADDR+1;
    d.data_load_addr_i = DMEM_BASE_ADDR+3;
    d.data_load_be_i = 15;
    d.instr_req_i = d.data_load_req_i = 1;
    bus.tick();
    d.instr_req_i = d.data_load_req_i = 0;
    for (unsigned i=1; i<=2; ++i) {
        if (i==IMEM_LATENCY)
            CHECK(d.instr_rvalid_o && d.instr_except_raised_o == 255 && !d.instr_except_code_o);
        if (i==DMEM_LATENCY)
            CHECK(d.data_load_rvalid_o && d.data_load_except_raised_o && d.data_load_except_code_o == 4);
        bus.tick();
    }
    issue_store(DMEM_BASE_ADDR+DMEM_SIZE_BYTES, 1);
    CHECK(d.data_store_except_raised_o && d.data_store_except_code_o == 7);
    CHECK(bus.read(REG_STATUS) == (STATUS_READY|STATUS_DONE|STATUS_ERROR));
    CHECK(bus.read(REG_FAULT) == DMEM_BASE_ADDR + DMEM_SIZE_BYTES);
    start();
    for (unsigned i=0; i<LOG_SIZE_BYTES; ++i) issue_store(SERIAL_ADDR, i);
    issue_store(SERIAL_ADDR, 0xff);
    issue_store(EXIT_ADDR, 0);
    CHECK(bus.read(REG_STATUS) == (STATUS_READY|STATUS_DONE|STATUS_ERROR|STATUS_OVERFLOW));
    CHECK(bus.read(REG_COUNT) == LOG_SIZE_BYTES);
    CHECK(bus.read(LOG_OFFSET) == 0x03020100 && bus.read(LOG_OFFSET+LOG_SIZE_BYTES-4) == 0xfffefdfc);
    CHECK(bus.read(REG_SESSION) == 0xc001);
    start();
    d.instr_req_i = d.data_load_req_i = 1;
    bus.tick();
    bus.reset();
    d.instr_req_i = d.data_load_req_i = 0;
    CHECK(!d.core_rst_no && !d.instr_rvalid_o && !d.data_load_rvalid_o);
    CHECK(bus.read(REG_RUNS) == 0 && bus.read(REG_SESSION) == 0);
}

int main(int argc, char **argv) {
    Verilated::commandArgs(argc, argv);
    d.instr_req_i = d.data_load_req_i = d.data_store_req_i = 0;
    d.instr_rready_i = d.data_load_rready_i = d.data_store_rready_i = 1;
    d.mem_flush_i = d.data_load_flush_i = d.instr_we_i = d.data_load_we_i = 0;
    d.data_store_we_i = 1;
    bus.reset();
    loader();
    handoff();
    auto first = burst(false);
    CHECK(first == burst(true));
    stalls();
    bounds();
    std::printf("PASS IMEM=%u latency=%u DMEM=%u latency=%u, 96 simultaneous reads and stores in 96 clocks, identical polled trace\n",
                IMEM_SIZE_BYTES, IMEM_LATENCY, DMEM_SIZE_BYTES, DMEM_LATENCY);
    d.final();
}
