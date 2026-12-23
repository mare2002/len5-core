// A host-only behavioral slave. Every RAM transaction is checked for ownership.
#include "runner.h"
#include "runner_map.h"
#include "bundle.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

#define BIG "254b1c41d32b43b269e1eb4660f9eb24b24fba3aa38c7ab998da735d75c43b50"
#define SMALL "a0c74c21437373b76d0cc4815cc4b2ae5d1cd9c116977c27f5ee3fef2d1678fe"
const uint8_t payload[] = {0x11,0x22,0x33,0x44,0x55,1,2,3,4};
const uint32_t payload_size = sizeof payload;
#define CODE {0,BOOT_PC - IMEM_BASE_ADDR,5,5,0,BOOT_PC}
const segment_t segments[] = {
    CODE, {1,1,4,15,5,DMEM_BASE_ADDR+1},
    CODE, {1,1,1,9,5,DMEM_BASE_ADDR+1},
    CODE, {1,DMEM_SIZE_BYTES - 2,4,15,5,DMEM_BASE_ADDR},
    CODE, {1,1,4,15,UINT32_MAX,DMEM_BASE_ADDR},
    CODE, {0,BOOT_PC - IMEM_BASE_ADDR,1,1,0,BOOT_PC},
};
const uint32_t segment_count = sizeof segments / sizeof *segments;
const case_t cases[] = {
#ifdef BAD_IMAGES
    {"a","embench","a","embench","missing-source","-",6,BOOT_PC,0,0,1,0,0,4,4},
    {"b","embench","b","embench","",BIG,6,BOOT_PC,4,2,1,0,0x8c28b468,4,4},
    {"c","embench","c","embench","",BIG,6,BOOT_PC,6,2,1,0,0x8c28b468,4,4},
    {"d","embench","d","embench","",BIG,6,BOOT_PC,8,2,1,0,0x8c28b468,4,4},
    {"e","embench","e","embench","",BIG,6,BOOT_PC,0,2,1,0,0,4,4},
    {"f","embench","f","embench","",BIG,6,0,0,2,1,0,0x8c28b468,4,4},
    {"g","embench","g","embench","",BIG,6,BOOT_PC,UINT32_MAX,2,1,0,0,4,4},
    {"h","embench","h","embench","",BIG,6,BOOT_PC,0,2,1,0,0x8c28b468,UINT32_MAX,4},
#else
    {"coremark/performance","coremark","coremark","performance","",BIG,6,BOOT_PC,0,2,0,0,0x8c28b468,4,4},
    {"embench/matmult-int","embench","matmult-int","embench","",SMALL,6,BOOT_PC,2,2,1,0,0xe78fe72d,4,4},
    {"diag/coremark-2","coremark","coremark","smoke-performance","",BIG,6,BOOT_PC,0,2,1,1,0x8c28b468,4,4},
#endif
};
const uint32_t case_count = sizeof cases / sizeof *cases;
static uint32_t regs[32] = {
    [REG_ID/4] = RUNNER_ID, [REG_VERSION/4] = RUNNER_VERSION, [REG_IMPL/4] = RAM_IMPL,
    [REG_IMEM_BASE/4] = IMEM_BASE_ADDR, [REG_IMEM_SIZE/4] = IMEM_SIZE_BYTES,
    [REG_DMEM_BASE/4] = DMEM_BASE_ADDR, [REG_DMEM_SIZE/4] = DMEM_SIZE_BYTES,
    [REG_LATENCY/4] = DMEM_LATENCY << 16 | IMEM_LATENCY,
    [REG_FREQ_MHZ/4] = FREQ_MHZ, [REG_BOOT_PC/4] = BOOT_PC, [REG_LOG_SIZE/4] = LOG_SIZE_BYTES,
    [REG_STATUS/4] = STATUS_DONE | STATUS_READY, [REG_SESSION/4] = 17, [REG_RUNS/4] = 9,
    [REG_COUNT/4] = 7,
};
#define REG(name) regs[REG_##name/4]
static uint32_t code[IMEM_SIZE_BYTES/4], data[DMEM_SIZE_BYTES/4];
static char log_bytes[LOG_SIZE_BYTES];
static unsigned index, writes, reads, aborts;
static const char *scenario;
#define IN(s) (strcmp(scenario, (s)) == 0)

uint64_t host_ms(void)
{
    static uint64_t tick;
    return ++tick;
}

void pl_barrier(void) {}

uint32_t pl_read(uint32_t pos)
{
    assert(pos % 4 == 0);
    if (pos < sizeof regs)
        return regs[pos/4];
    assert(REG(STATUS) & STATUS_READY);
    if (pos >= IMEM_OFFSET && pos < IMEM_OFFSET + IMEM_SIZE_BYTES) {
        ++reads;
        return code[(pos-IMEM_OFFSET)/4] ^ (index == 1 && IN("corrupt"));
    }
    if (pos >= DMEM_OFFSET && pos < DMEM_OFFSET + DMEM_SIZE_BYTES) {
        ++reads;
        return data[(pos-DMEM_OFFSET)/4];
    }
    assert(pos >= LOG_OFFSET && pos < LOG_OFFSET + REG(COUNT) && pos < LOG_OFFSET + LOG_SIZE_BYTES);
    uint32_t value;
    memcpy(&value, log_bytes + pos - LOG_OFFSET, 4);
    return value;
}

static void launch(void)
{
    ++REG(RUNS);
    assert(REG(STATUS) == STATUS_READY && REG(COUNT) == 0);
    assert(REG(SESSION) == 18 && writes && reads >= writes);
    assert(code[(BOOT_PC - IMEM_BASE_ADDR)/4] == 0x44332211);
    assert(code[(BOOT_PC - IMEM_BASE_ADDR)/4+1] == 0xaaaaaaaaU - 0x55U);
    const uint8_t *bytes = (const uint8_t *)data;
    assert(bytes[0] == 0xaa && bytes[1] == 1);
    if (index == 2) {
        for (int j = 2; j < 10; ++j)
            assert(!bytes[j]);  // BSS overlapped the first image's initialized data.
    } else {
        assert(bytes[4] == 4);
    }
    if (index == 1 && (IN("timeout") || IN("stuck"))) {
        REG(STATUS) = STATUS_RUNNING;
        return;
    }
    REG(STATUS) = STATUS_READY | STATUS_DONE;  // Complete even before the first poll.
    if (index == 1 && IN("overflow"))
        REG(STATUS) |= STATUS_OVERFLOW;
    if (index == 1 && IN("lost"))
        ++REG(SESSION);
    if (index == 2) {
        strcpy(log_bytes, "LEN5 32 11 1 1\n");
    } else {
        snprintf(log_bytes, sizeof log_bytes,
                 "seedcrc  : 0xe9f5\n[0]crclist : 0x%s\n[0]crcmatrix : 0x1fd7\n"
                 "[0]crcstate : 0x8e3a\nLEN5 %llu 1234 %u %d\n",
                 index == 1 && IN("crc") ? "dead" : "e714",
                 index == 1 && !IN("short") ? 10ULL * PL_CLOCK_HZ : 12345ULL,
                 index == 1 ? 1000U : 1U, index != 1 || !IN("invalid"));
    }
    REG(EXIT) = index == 1 && IN("exit");
    REG(COUNT) = index == 1 && IN("count") ? LOG_SIZE_BYTES + 1 : strlen(log_bytes);
}

void pl_write(uint32_t pos, uint32_t word)
{
    assert(pos % 4 == 0);
    if (pos == REG_CMD && word == CMD_ABORT) {
        assert(REG(STATUS) & STATUS_RUNNING);
        ++aborts;
        if (!IN("stuck"))
            REG(STATUS) = STATUS_READY | STATUS_ABORTED | STATUS_ERROR | STATUS_DONE;
        return;
    }
    assert(REG(STATUS) & STATUS_READY);
    if (pos == REG_SESSION)
        REG(SESSION) = word;
    else if (pos == REG_CMD && word == CMD_CLEAR) {
        ++index;
        REG(STATUS) = STATUS_READY;
        REG(COUNT) = IN("stale") ? 7 : 0;
        reads = writes = 0;
    } else if (pos == REG_CMD && word == CMD_START)
        launch();
    else {
        ++writes;
        if (pos >= IMEM_OFFSET && pos < IMEM_OFFSET + IMEM_SIZE_BYTES)
            code[(pos-IMEM_OFFSET)/4] = word;
        else {
            assert(pos >= DMEM_OFFSET && pos < DMEM_OFFSET + DMEM_SIZE_BYTES);
            data[(pos-DMEM_OFFSET)/4] = word;
        }
    }
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    scenario = argv[1];
    memset(code, 0xaa, sizeof code);
    memset(data, 0xaa, sizeof data);
    if (IN("bad-id"))
        REG(ID) = 0;
    int result = run_suite();
    if (IN("malformed") || IN("bad-id") || IN("stale"))
        assert(!writes && REG(RUNS) == 9);
    else if (IN("stuck") || IN("lost"))
        assert(REG(RUNS) == 10);
    else
        assert(REG(RUNS) == (IN("corrupt") ? 11U : 12U));
    assert(aborts == (IN("timeout") || IN("stuck")));
    return result;
}
