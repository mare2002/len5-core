// Immutable data linked into PS DDR. All offsets and sizes are in bytes.
#ifndef LEN5_FPGA_BUNDLE_H
#define LEN5_FPGA_BUNDLE_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    uint32_t bank;  // 0 = IMEM, 1 = DMEM
    uint32_t offset;  // bank-relative destination (ELF VMA)
    uint32_t file_size, mem_size;
    uint32_t payload_offset;
    uint32_t paddr;  // original ELF LMA
} segment_t;

typedef struct {
    const char *id, *suite, *benchmark, *mode, *unsupported, *sha256;
    uint32_t timeout_ms, entry, first_segment, segment_count;
    uint32_t iterations, diagnostic, crc32, stack, heap;
} case_t;

extern const case_t cases[];
extern const segment_t segments[];
extern const uint8_t payload[];
extern const uint32_t case_count, segment_count, payload_size;

#ifdef __cplusplus
}
#endif

#endif
