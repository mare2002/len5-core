/* Include before the stock LEN5 runtime so LTO preserves every MMIO write. */
#ifndef __ASSEMBLER__
#include "runner_map.h"
#include "len5.h"
#define LEN5_SERIAL_ADDR SERIAL_ADDR
#define LEN5_EXIT_ADDR EXIT_ADDR
#undef UART_WRITE_REG
#undef EXIT_REG
#define UART_WRITE_REG (*(volatile unsigned char *)LEN5_SERIAL_ADDR)
#define EXIT_REG (*(volatile unsigned char *)LEN5_EXIT_ADDR)

static inline unsigned long read_cycles(void)
{
    unsigned long value;
    __asm__ volatile ("csrr %0, mcycle" : "=r"(value) : : "memory");
    return value;
}

static inline unsigned long read_instructions(void)
{
    unsigned long value;
    __asm__ volatile ("csrr %0, minstret" : "=r"(value) : : "memory");
    return value;
}
#endif
