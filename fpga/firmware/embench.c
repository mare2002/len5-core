/* Use the repository's workload, warmup and oracle. Only benchmark() is timed. */
#include <stdio.h>
#include "support.h"

int main(void)
{
    initialise_benchmark();
    warm_caches(WARMUP_HEAT);
    unsigned long first = read_cycles();
    unsigned long retired = read_instructions();
    volatile int result = benchmark();
    unsigned long cycles = read_cycles() - first;
    unsigned long instructions = read_instructions() - retired;
    int valid = verify_benchmark(result) == 1;
    printf("Cycles: %lu\nInstructions: %lu\nIPC (x1000): %lu\n",
           cycles, instructions, cycles ? 1000 * instructions / cycles : 0);
    printf("LEN5 %lu %lu %u %d\n", cycles, instructions, EMBENCH_REPETITIONS, valid);
    return !valid;
}
