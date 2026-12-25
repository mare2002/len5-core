// The same autonomous loop runs on the A53 and in the host MMIO tests.
#include "runner.h"
#include "runner_map.h"
#include "bundle.h"

#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum outcome {PASS, FAIL, TIMEOUT, UNSUPPORTED, NOT_RUN, OUTCOMES};
static const char *const names[] = {"PASS", "FAIL", "TIMEOUT", "UNSUPPORTED", "NOT_RUN"};

typedef struct {
    uint64_t cycles, instructions, iterations;
    uint32_t flags, run, session, bytes, code, fault;
    bool verified, exited;
    const char *reason, *validation;
} result_t;

static char output[LOG_SIZE_BYTES + 1];
static uint32_t session, runs;

static void command(uint32_t cmd)
{
    pl_barrier();
    pl_write(REG_CMD, cmd);
    pl_barrier();
}

static bool wait_for(uint32_t mask, uint32_t timeout_ms)
{
    uint64_t begin = host_ms();
    do {
        if ((pl_read(REG_STATUS) & (mask | STATUS_RUNNING)) == mask)
            return true;
    } while (host_ms() - begin < timeout_ms);
    return false;
}

static const char *connect_pl(void)
{
    const uint32_t expected[][2] = {
        {REG_ID, RUNNER_ID}, {REG_VERSION, RUNNER_VERSION},
        {REG_BOOT_PC, BOOT_PC}, {REG_FREQ_MHZ, FREQ_MHZ},
        {REG_IMEM_BASE, IMEM_BASE_ADDR}, {REG_IMEM_SIZE, IMEM_SIZE_BYTES},
        {REG_DMEM_BASE, DMEM_BASE_ADDR}, {REG_DMEM_SIZE, DMEM_SIZE_BYTES},
        {REG_LOG_SIZE, LOG_SIZE_BYTES}, {REG_IMPL, RAM_IMPL},
        {REG_LATENCY, (DMEM_LATENCY << 16) | IMEM_LATENCY},
    };
    for (size_t i = 0; i < sizeof expected / sizeof *expected; ++i) {
        uint32_t actual = pl_read(expected[i][0]);
        if (actual != expected[i][1]) {
            printf("@LEN5 ERROR reg=0x%x expected=0x%x actual=0x%x\n",
                   expected[i][0], expected[i][1], actual);
            return "hardware-mismatch";
        }
    }
    if (!(pl_read(REG_STATUS) & STATUS_READY))
        command(CMD_ABORT);
    if (!wait_for(STATUS_READY, 100))
        return "not-ready";

    runs = pl_read(REG_RUNS);
    session = pl_read(REG_SESSION) + 1;
    if (!session)
        session = 1;
    pl_write(REG_SESSION, session);
    pl_barrier();
    return pl_read(REG_SESSION) == session ? NULL : "session-write";
}

static bool coremark(const case_t *test)
{
    return !strcmp(test->suite, "coremark");
}

static const char *check_image(const case_t *test)
{
    if (test->entry != BOOT_PC)
        return "bad-entry";
    if (strlen(test->sha256) != 64 || strspn(test->sha256, "0123456789abcdef") != 64)
        return "bad-identity";
    if (!test->timeout_ms || !test->segment_count || test->first_segment > segment_count ||
        test->segment_count > segment_count - test->first_segment)
        return "bad-descriptor";
    const char *mode = test->mode;
    if (!strncmp(mode, "smoke-", 6))
        mode += 6;
    if (coremark(test) ? (strcmp(mode, "performance") && strcmp(mode, "validation")) :
        (strcmp(test->suite, "embench") || strcmp(test->mode, "embench")))
        return "bad-mode";

    uint32_t crc = UINT32_MAX;
    bool entry_loaded = false;
    uint32_t data_top = 0, zero_tail = 0;
    const segment_t *first = &segments[test->first_segment];
    for (uint32_t i = 0; i < test->segment_count; ++i) {
        const segment_t *s = &first[i];
        if (s->bank > 1 || !s->mem_size || s->file_size > s->mem_size ||
            s->paddr > UINT32_MAX - (s->mem_size - 1) ||
            s->payload_offset > payload_size || s->file_size > payload_size - s->payload_offset)
            return "bad-segment";
        uint32_t capacity = s->bank ? DMEM_SIZE_BYTES : IMEM_SIZE_BYTES;
        uint64_t end = (uint64_t)s->offset + s->mem_size;
        if (end > capacity) {
            printf("@LEN5 ERROR id=%s bank=%s capacity=%u shortfall=%llu\n", test->id,
                   s->bank ? "DMEM" : "IMEM", capacity, (unsigned long long)(end - capacity));
            return s->bank ? "dmem-size" : "imem-size";
        }
        for (uint32_t j = 0; j < i; ++j) {
            const segment_t *other = &first[j];
            if (s->bank == other->bank && s->offset < other->offset + other->mem_size &&
                end > other->offset)
                return "overlap";
        }
        if (s->bank && end > data_top) {
            data_top = (uint32_t)end;
            zero_tail = s->mem_size - s->file_size;
        } else if (!s->bank && s->offset <= BOOT_PC - IMEM_BASE_ADDR &&
                   s->offset + s->file_size >= BOOT_PC - IMEM_BASE_ADDR + 4) {
            entry_loaded = true;
        }

        for (uint32_t j = 0; j < s->file_size; ++j) {
            crc ^= payload[s->payload_offset + j];
            for (unsigned bit = 0; bit < 8; ++bit)
                crc = (crc >> 1) ^ ((crc & 1) ? 0xedb88320U : 0);
        }
    }
    if (!entry_loaded || !test->stack || (uint64_t)test->stack + test->heap > zero_tail)
        return "bad-layout";
    return ~crc == test->crc32 ? NULL : "image-crc";
}

// One write pass followed by an independent read pass. File tails clear BSS,
// stack and heap on each launch. Partial words may share adjacent segments.
static bool transfer(const case_t *test, bool verify)
{
    for (uint32_t i = 0; i < test->segment_count; ++i) {
        const segment_t *s = &segments[test->first_segment + i];
        uint32_t base = s->bank ? DMEM_OFFSET : IMEM_OFFSET;
        uint32_t end = s->offset + s->mem_size;
        for (uint32_t pos = s->offset & ~3U; pos < end; pos += 4) {
            uint32_t mask = 0, word = 0;
            for (uint32_t lane = 0; lane < 4; ++lane) {
                uint32_t j = pos + lane - s->offset;
                if (j < s->mem_size)
                    mask |= 0xffU << (8 * lane);
                if (j < s->file_size)
                    word |= (uint32_t)payload[s->payload_offset + j] << (8 * lane);
            }
            if (!verify) {
                if (mask != UINT32_MAX)
                    word |= pl_read(base + pos) & ~mask;
                pl_write(base + pos, word);
            } else {
                uint32_t got = pl_read(base + pos) & mask;
                if (got != word) {
                    printf("@LEN5 ERROR id=%s bank=%s offset=0x%x expected=0x%x actual=0x%x mask=0x%x\n",
                           test->id, s->bank ? "DMEM" : "IMEM", pos, word, got, mask);
                    return false;
                }
            }
        }
    }
    pl_barrier();
    return true;
}

static bool decimal(const char **s, uint64_t *value)
{
    if (**s < '0' || **s > '9')
        return false;
    char *end;
    errno = 0;
    uint64_t x = strtoull(*s, &end, 10);
    if (errno || *end != ' ')
        return false;
    *s = end + 1;
    *value = x;
    return true;
}

static bool crc_matches(const char *field, uint32_t expected)
{
    const char *p = strstr(output, field);
    if (!p || (p != output && p[-1] != '\n'))
        return false;
    p += strlen(field);
    p += strspn(p, " \t");
    if (*p++ != ':')
        return false;
    p += strspn(p, " \t");
    char *end;
    return strtoul(p, &end, 16) == expected && end - p == 6 && *end == '\n' &&
           !strstr(end, field);
}

static const char *validate(const case_t *test, result_t *r)
{
    const char *p = strstr(output, "LEN5 ");
    if (!p || (p != output && p[-1] != '\n') || strlen(output) != r->bytes)
        return "missing-result";
    p += 5;
    if (!decimal(&p, &r->cycles) || !decimal(&p, &r->instructions) ||
        !decimal(&p, &r->iterations) || (strcmp(p, "0\n") && strcmp(p, "1\n")))
        return "bad-result";
    if (!r->cycles || !r->instructions || !r->iterations ||
        (test->iterations && r->iterations != test->iterations))
        return "bad-measurement";
    if (coremark(test)) {
        bool validation = strstr(test->mode, "validation") != NULL;
        bool smoke = !strncmp(test->mode, "smoke-", 6);
        if (!crc_matches("seedcrc", validation ? 0x18f2 : 0xe9f5) ||
            !crc_matches("[0]crclist", validation ? 0xe3c1 : 0xe714) ||
            !crc_matches("[0]crcmatrix", validation ? 0x0747 : 0x1fd7) ||
            !crc_matches("[0]crcstate", validation ? 0x8d84 : 0x8e3a))
            return "coremark-crc";
        if (!smoke && r->cycles < PL_CLOCK_HZ * 10ULL)
            return "short-coremark";
    }
    if (*p != '1')
        return "target-check";
    if (r->code != 0)
        return "exit-code";
    r->validation = coremark(test) ? "crc" : "oracle";
    return NULL;
}

static enum outcome execute(const case_t *test, result_t *r, const char **fatal)
{
    if (*fatal) {
        r->reason = *fatal;
        return NOT_RUN;
    }
    if (*test->unsupported) {
        r->reason = test->unsupported;
        return UNSUPPORTED;
    }
    r->reason = check_image(test);
    if (r->reason)
        return FAIL;
    if (!wait_for(STATUS_READY, 100)) {
        *fatal = r->reason = "not-ready";
        return NOT_RUN;
    }
    command(CMD_CLEAR);
    if (pl_read(REG_STATUS) != STATUS_READY || pl_read(REG_COUNT) != 0 ||
        pl_read(REG_SESSION) != session || pl_read(REG_RUNS) != runs) {
        *fatal = r->reason = "stale-state";
        return NOT_RUN;
    }
    transfer(test, false);
    if (!transfer(test, true)) {
        r->reason = "readback";
        return FAIL;
    }
    r->verified = true;
    command(CMD_START);
    ++runs;
    bool timed_out = !wait_for(STATUS_READY | STATUS_DONE, test->timeout_ms);
    if (timed_out) {
        command(CMD_ABORT);
        if (!wait_for(STATUS_READY, 100)) {
            r->flags = pl_read(REG_STATUS);
            r->fault = pl_read(REG_FAULT);
            *fatal = r->reason = "abort-failed";
            return TIMEOUT;
        }
    }
    pl_barrier();
    r->run = pl_read(REG_RUNS);
    r->session = pl_read(REG_SESSION);
    r->flags = pl_read(REG_STATUS);
    r->fault = pl_read(REG_FAULT);
    if (r->session != session || r->run != runs) {
        *fatal = r->reason = "lost-session";
        return FAIL;
    }
    r->bytes = pl_read(REG_COUNT);
    if (r->bytes > LOG_SIZE_BYTES) {
        r->bytes = 0;
        r->reason = "bad-count";
        return timed_out ? TIMEOUT : FAIL;
    }
    for (uint32_t i = 0; i < r->bytes; i += 4) {
        uint32_t word = pl_read(LOG_OFFSET + i);
        for (unsigned j = 0; j < 4 && i + j < r->bytes; ++j)
            output[i + j] = (char)(word >> (8 * j));
    }
    output[r->bytes] = '\0';
    if (timed_out) {
        r->reason = "deadline";
        return TIMEOUT;
    }
    if (!(r->flags & (STATUS_ABORTED | STATUS_ERROR))) {
        r->exited = true;
        r->code = pl_read(REG_EXIT);
    }
    if (r->flags & STATUS_OVERFLOW)
        r->reason = "output-overflow";
    else if (r->flags != (STATUS_READY | STATUS_DONE))
        r->reason = "pl-fault";
    else
        r->reason = validate(test, r);
    return r->reason ? FAIL : PASS;
}

static void number(const char *label, bool available, uint64_t value)
{
    if (available)
        printf(" %s=%llu", label, (unsigned long long)value);
    else
        printf(" %s=NA", label);
}

static void report(uint32_t index, enum outcome status, const result_t *r)
{
    const case_t *t = &cases[index];
    if (r->bytes) {
        printf("@LEN5 OUTPUT index=%u id=%s bytes=%u\n", index + 1, t->id, r->bytes);
        fwrite(output, 1, r->bytes, stdout);
        putchar('\n');
    }
    printf("@LEN5 CASE index=%u id=%s suite=%s benchmark=%s mode=%s diagnostic=%u image=%s"
           " status=%s reason=%s validation=%s verified=%u run=%u session=%u flags=0x%x"
           " fault=0x%x bytes=%u",
           index + 1, t->id, t->suite, t->benchmark, t->mode, t->diagnostic, t->sha256,
           names[status], r->reason ? r->reason : "-", r->validation, (unsigned)r->verified,
           r->run, r->session, r->flags, r->fault, r->bytes);
    number("exit", r->exited, r->code);
    number("cycles", r->cycles != 0, r->cycles);
    number("instructions", r->instructions != 0, r->instructions);
    number("iterations", r->iterations != 0, r->iterations);
    putchar('\n');
    fflush(stdout);
}

static unsigned summary(const char *level, const char *name, const enum outcome *status)
{
    uint32_t counts[OUTCOMES] = {0};
    uint32_t planned = 0;
    for (uint32_t i = 0; i < case_count; ++i) {
        const case_t *t = &cases[i];
        if (strcmp(level, "FINAL") && !!t->diagnostic != !strcmp(level, "DIAGNOSTIC"))
            continue;
        if (!strcmp(level, "SUITE") && strcmp(name, t->suite))
            continue;
        if (!strcmp(level, "BENCHMARK") && strcmp(name, t->benchmark))
            continue;
        ++planned;
        ++counts[status[i]];
    }
    bool ok = counts[PASS] == planned && (planned || strcmp(level, "FINAL"));
    printf("@LEN5 %s name=%s planned=%u passed=%u failed=%u timeout=%u unsupported=%u"
           " not_run=%u status=%s\n", level, name, planned, counts[PASS], counts[FAIL],
           counts[TIMEOUT], counts[UNSUPPORTED], counts[NOT_RUN], ok ? "PASS" : "FAIL");
    return !ok;
}

int run_suite_checked(const char *startup_error)
{
    session = runs = 0;
    const char *fatal = startup_error ? startup_error : connect_pl();
    printf("\n@LEN5 BEGIN count=%u freq_mhz=%u pl_clock_hz=%u imem_latency=%u dmem_latency=%u"
           " imem_bytes=%u dmem_bytes=%u log_bytes=%u ram_impl=0x%x session=%u runs=%u\n",
           case_count, FREQ_MHZ, PL_CLOCK_HZ, IMEM_LATENCY, DMEM_LATENCY, IMEM_SIZE_BYTES,
           DMEM_SIZE_BYTES, LOG_SIZE_BYTES, RAM_IMPL, session, runs);

    enum outcome status[case_count ? case_count : 1];
    for (uint32_t i = 0; i < case_count; ++i) {
        result_t r = {.validation = "NA", .session = session};
        for (uint32_t j = 0; j < i; ++j)
            if (!strcmp(cases[j].id, cases[i].id))
                r.reason = "duplicate-id";
        status[i] = r.reason ? FAIL : execute(&cases[i], &r, &fatal);
        report(i, status[i], &r);
    }

    for (uint32_t i = 0; i < case_count; ++i) {
        const case_t *t = &cases[i];
        if (t->diagnostic)
            continue;
        bool first_suite = true, first_benchmark = true;
        for (uint32_t j = 0; j < i; ++j) {
            if (!cases[j].diagnostic) {
                first_suite &= strcmp(t->suite, cases[j].suite) != 0;
                first_benchmark &= strcmp(t->benchmark, cases[j].benchmark) != 0;
            }
        }
        if (first_benchmark)
            summary("BENCHMARK", t->benchmark, status);
        if (first_suite)
            summary("SUITE", t->suite, status);
    }
    summary("TOTAL", "standard", status);
    summary("DIAGNOSTIC", "repeat", status);
    int failed = summary("FINAL", "all", status);
    fflush(stdout);
    return failed;
}

int run_suite(void)
{
    return run_suite_checked(NULL);
}
