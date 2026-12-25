#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "coremark.h"

#define HZ (1UL * PL_CLOCK_HZ)

ee_u32 default_num_contexts = 1;
volatile ee_s32 core_inputs[5] __attribute__((used)) = {0, 0, 0x66, 1, 0};
static unsigned long ticks, instructions;

void portable_init(core_portable *p, int *argc, char *argv[])
{
    p->portable_id = 1;
    if (core_inputs[3] == 1)
        printf("SMOKE ONLY - no CoreMark score\n");
}

void start_time(void)
{
    ticks = read_cycles();
    instructions = read_instructions();
}

void stop_time(void)
{
    ticks = read_cycles() - ticks;
    instructions = read_instructions() - instructions;
}

CORE_TICKS get_time(void)
{
    return ticks;
}

secs_ret time_in_secs(CORE_TICKS count)
{
    return (double)count / HZ;
}

/* This release passes ee_u32 to %lu for three report fields on RV64.
 * Widen at the port boundary and use the complete counter for Total ticks. */
int ee_printf(const char *fmt, ...)
{
    va_list args;
    va_start(args, fmt);
    int n;
    if (strstr(fmt, "%lu")) {
        unsigned long value = va_arg(args, ee_u32);
        n = printf(fmt, strncmp(fmt, "Total ticks", 11) == 0 ? ticks : value);
    } else {
        n = vprintf(fmt, args);
    }
    va_end(args);
    return n;
}

/* core_main returns zero even on a CRC error. Publish its own check result
 * from the finalization hook and require the ten-second minimum for scores. */
void portable_fini(core_portable *p)
{
    const core_results *r = (const core_results *)((char *)p - offsetof(core_results, port));
    int smoke = core_inputs[3] == 1;
    int valid = !r->err && !check_data_types() && r->execs == ALL_ALGORITHMS_MASK &&
                r->size == 2000 / NUM_ALGORITHMS && (smoke || ticks >= 10 * HZ);
    printf("LEN5 %lu %lu %u %d\n", ticks, instructions, r->iterations, valid);
    exit(!valid);
}
