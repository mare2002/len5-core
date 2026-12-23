/* Forced include selects this port ahead of the vendored barebones header. */
#if !defined(__ASSEMBLER__) && !defined(CORE_PORTME_H)
#define CORE_PORTME_H

#include <stdint.h>
#include <stddef.h>

#define HAS_FLOAT 1
#define MULTITHREAD 1
#define SEED_METHOD SEED_FUNC
#define MEM_METHOD MEM_STACK
#define MEM_LOCATION "Stack in PL DMEM, code in PL IMEM"
#define COMPILER_VERSION "GCC " __VERSION__

typedef uint8_t ee_u8;
typedef uint16_t ee_u16;
typedef int16_t ee_s16;
typedef int32_t ee_s32;
typedef uint32_t ee_u32;
typedef uintptr_t ee_ptr_int;
typedef size_t ee_size_t;
typedef unsigned long CORE_TICKS;
typedef struct { ee_u8 portable_id; } core_portable;
#define align_mem(x) ((void *)(((uintptr_t)(x) + 3u) & ~(uintptr_t)3))

extern volatile ee_s32 core_inputs[5];
#define portme_sys1() core_inputs[0]
#define portme_sys2() core_inputs[1]
#define portme_sys3() core_inputs[2]
#define portme_sys4() core_inputs[3]
#define portme_sys5() core_inputs[4]
extern ee_u32 default_num_contexts;
void portable_init(core_portable *p, int *argc, char *argv[]);
void portable_fini(core_portable *p);
int ee_printf(const char *fmt, ...);

#endif
