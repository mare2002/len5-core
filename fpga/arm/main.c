// Standalone AArch64 BSP entry.
#include "runner.h"
#include "runner_map.h"
#include "xil_io.h"
#include "xil_printf.h"
#include "bspconfig.h"
#ifdef XPAR_XILTIMER_ENABLED
#include "xiltimer.h"
#else
#include "xtime_l.h"
#endif
#include <stdbool.h>
#include <stdio.h>

_Static_assert(PL_BASE % 0x200000 == 0 && PL_RANGE % 0x200000 == 0, "BSP L2 block alignment");
_Static_assert(COUNTS_PER_SECOND >= 1000, "missing PS timer frequency");

// The weak BSP _write translates LF to CRLF. The log protocol carries raw,
// length-delimited bytes, even if they contain newlines or NULs.
sint32 _write(sint32 fd, char8 *buf, sint32 size)
{
    (void)fd;
    for (sint32 i = 0; i < size; ++i)
        outbyte(buf[i]);
    return size;
}

// Verify the active translation instead of changing global cache attributes.
// ZynqMP standalone maps the lower PL region as 2 MiB Device-nGnRnE blocks.
static bool aperture_ok(void)
{
    uint64_t el, result;
    __asm__ volatile("mrs %0, CurrentEL" : "=r"(el));
    for (uintptr_t addr = PL_BASE; addr < (uintptr_t)PL_BASE + PL_RANGE; addr += 0x200000) {
        if (el == 12)
            __asm__ volatile("at s1e3w, %0" :: "r"(addr) : "memory");
        else if (el == 4)
            __asm__ volatile("at s1e1w, %0" :: "r"(addr) : "memory");
        else
            return false;
        __asm__ volatile("isb\n mrs %0, par_el1" : "=r"(result) :: "memory");
        if ((result & 1) || (result >> 56) != 0 || (result & 0x0000fffffffff000ULL) != addr)
            return false;
    }
    return true;
}

uint32_t pl_read(uint32_t offset)
{
    return Xil_In32((UINTPTR)PL_BASE + offset);
}

void pl_write(uint32_t offset, uint32_t value)
{
    Xil_Out32((UINTPTR)PL_BASE + offset, value);
}

void pl_barrier(void)
{
    __asm__ volatile("dsb sy" ::: "memory");
}

uint64_t host_ms(void)
{
    XTime ticks;
    XTime_GetTime(&ticks);
    return ticks / COUNTS_PER_SECOND * 1000 + ticks % COUNTS_PER_SECOND * 1000 / COUNTS_PER_SECOND;
}

int main(void)
{
    setvbuf(stdout, NULL, _IONBF, 0);
    if (!aperture_ok())
        return run_suite_checked("pl-mapping");
    // A disabled counter would otherwise defeat the recovery deadline.
    uint64_t start = host_ms();
    for (unsigned i = 0; i < 1000000; ++i)
        if (host_ms() != start)
            return run_suite();
    return run_suite_checked("ps-timer");
}
