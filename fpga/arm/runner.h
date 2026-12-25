// PS hardware accessors, also implemented by the MMIO and RTL test drivers.
#ifndef LEN5_FPGA_RUNNER_H
#define LEN5_FPGA_RUNNER_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

uint32_t pl_read(uint32_t offset);
void pl_write(uint32_t offset, uint32_t value);
void pl_barrier(void);
uint64_t host_ms(void);

int run_suite(void);
int run_suite_checked(const char *startup_error);

#ifdef __cplusplus
}
#endif

#endif
