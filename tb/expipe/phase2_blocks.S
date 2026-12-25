/* Copyright 2026 Politecnico di Torino. SPDX-License-Identifier: SHL-2.0 */
/* Same architectural checks in ordered, unmerged and both merge modes.
 * The full-core monitor checks that the intended overlap actually occurs. */
.option norvc
.option norelax
.section .text
.globl _start
_start:
    li s0, 0x50000
    li s1, 0x20000100
    li s2, -1
    /* Four independent one-instruction ALU writes in a W=4 bundle. */
independent:
    li s3, 3
    li s4, 0x135
    li s5, 0
    li s8, 0
    li s11, 1
    la t0, trap
    csrw mtvec, t0
    csrw mscratch, s4
    sd s4, 0(s0)
    sd s4, 8(s0)

    /* A remains live until the independent long unsigned divide finishes.
     * B can finish quickly. C stays open because only one multiply issues
     * at a time. Backward and forward merging therefore see the same code. */
    .balign 32
    bne zero, zero, fail
older:
    divu a0, s2, s3
    bne zero, zero, fail
middle:
    addi a1, zero, 17
    bne zero, zero, fail
younger:
    mul a2, s3, s3
    .rept 6
    mul a2, a2, s3
    .endr
    bne zero, zero, fail
    li t0, 6561
    bne a2, t0, fail
    li t0, 17
    bne a1, t0, fail
    mul t0, a0, s3
    bne t0, s2, fail

    /* Repeated destinations create intermediate mappings in several
     * groups. Complete younger instructions while the divide owns its ROB
     * slot, then wrap the allocator and consume the surviving values. */
    li s11, 2
    divu a3, s2, s3
    bne zero, zero, fail
    .rept 6
    .rept 7
    addi s5, s5, 1
    .endr
    bne zero, zero, fail
    .endr
    bne a3, a0, fail
    li t0, 42
    bne s5, t0, fail

    /* A younger taken branch redirects while the older taken branch waits
     * for DIV. Neither wrong path may publish registers or stores. */
    li s11, 3
    li s6, 99
    bne zero, zero, fail
    divu a4, s2, s3
    beq a4, a0, recovered
    addi s6, s6, 1
    sd s6, 0(s0)
    beq zero, zero, inner
    addi s6, s6, 2
    sd s6, 8(s0)
    j fail
inner:
    addi s6, s6, 4
    ld s6, 0(s0)
    sd s6, 8(s0)
    divu s6, s2, s3
    bne zero, zero, fail
    j fail
recovered:
    li t0, 99
    bne s6, t0, fail
    ld t1, 0(s0)
    ld t2, 8(s0)
    bne t1, s4, fail
    bne t2, s4, fail
    bne a4, a0, fail

    /* The partial overlap needs data from memory as well as the byte
     * store. Precise replay must execute the increment only once. */
    li s11, 4
    li t0, 0x44
    bne zero, zero, fail
    addi s5, s5, 1
    sb t0, 0(s0)
    ld t1, 0(s0)
    li t2, 0x144
    bne t1, t2, fail
    li t0, 43
    bne s5, t0, fail

    /* CSR read/write ordering and exact trap state after an illegal word.
     * The handler observes the older increment and store, but neither
     * younger update. Returning skips exactly the faulting instruction. */
    li s11, 5
    li s7, 0x45
    csrrw t0, mscratch, s7
    bne t0, s4, fail
    csrr t1, mscratch
    bne t1, s7, fail
    li s9, 2
    la s10, illegal
    li a7, 0x89abcd7b
    bne zero, zero, fail
    addi s4, s4, 1
    sd s4, 0(s0)
illegal:
    .word 0x89abcd7b
    addi s5, s5, 1
    sd s5, 8(s0)
    li t0, 1
    bne s8, t0, fail
    li t0, 44
    bne s5, t0, fail
    ld t1, 8(s0)
    bne t1, s5, fail

    /* A prepared address fault must not authorize any write. */
    li s11, 6
    li s9, 6
    la s10, misaligned
    addi a7, s0, 1
misaligned:
    sd s2, 1(s0)
    li t0, 2
    bne s8, t0, fail
    ld t0, 0(s0)
    bne t0, s4, fail
    ld t0, 8(s0)
    bne t0, s5, fail
    /* Both writers target t0. The younger value is ready first, but t1
     * waits for the original producer and t2 sees the overwrite. */
    li s11, 7
    bne zero, zero, fail
waw_consumer:
    divu t0, s2, s3
    addi t1, t0, 7
    addi t0, zero, 37
    addi t2, t0, 5
    bne zero, zero, fail
    addi t3, a0, 7
    bne t1, t3, fail
    li t3, 42
    bne t2, t3, fail
    li t3, 37
    bne t0, t3, fail

    /* Here the obsolete divide is the last completion of the group. */
    li s11, 8
    bne zero, zero, fail
waw_last:
    divu t0, s2, s3
    addi t0, zero, 53
    addi t1, t0, 1
    bne zero, zero, fail
    li t2, 53
    bne t0, t2, fail
    li t2, 54
    bne t1, t2, fail

    /* The first sample counts itself and the four intervening ALU writes.
     * Neither sample may count its younger lanes. */
    li s11, 9
    rdinstret t0
    addi a0, zero, 1
    addi a1, zero, 2
    addi a2, zero, 3
    addi a3, zero, 4
    rdinstret t1
    sub t1, t1, t0
    li t2, 5
    bne t1, t2, fail
    add a0, a0, a1
    add a2, a2, a3
    add a0, a0, a2
    li t2, 10
    bne a0, t2, fail

    /* Overwriting f0 does not erase the older divide-by-zero flag.
     * The inexact conversion accumulates a second bit before the clear. */
    li s11, 10
    li t0, 0x6000
    csrs mstatus, t0
    csrw fcsr, zero
    fcvt.s.w f0, s3
    fcvt.s.w f1, zero
    fdiv.s f0, f0, f1
    fcvt.s.w f0, s3
    fcvt.w.s t1, f0, rtz
    bne t1, s3, fail
    csrr t0, fflags
    li t1, 8
    bne t0, t1, fail
    li t0, 0x3fc00000
    fmv.w.x f0, t0
    fcvt.w.s t1, f0, rtz
    li t2, 1
    bne t1, t2, fail
    csrr t0, fflags
    li t1, 9
    bne t0, t1, fail
    csrw fflags, zero
    csrr t0, fflags
    bnez t0, fail

    sd zero, 0(s1)
done:
    j done

.balign 4
trap:
    csrr t0, mcause
    bne t0, s9, fail
    csrr t0, mtval
    bne t0, a7, fail
    csrr t0, mepc
    bne t0, s10, fail
    csrr t1, mscratch
    bne t1, s7, fail
    li t1, 0x136
    bne s4, t1, fail
    ld t2, 0(s0)
    bne t2, t1, fail
    ld t2, 8(s0)
    bnez s8, second
    li t1, 43
    bne s5, t1, fail
    li t1, 0x135
    bne t2, t1, fail
    j resume
second:
    li t1, 44
    bne t2, t1, fail
resume:
    addi s8, s8, 1
    addi t0, t0, 4
    csrw mepc, t0
    mret

fail:
    sd s11, 0(s1)
    j fail
    .rept 32
    nop
    .endr
