/* SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1 */
/* Run alongside the mixed execution and precise fault tests. */
.option norvc
.option norelax
.section .text
.globl _start
_start:
    li s0, 0x50000
    li s1, 0x20000100
    li t0, 0x6000
    csrs mstatus, t0
    li t0, 3
    li t1, -1
    li t2, 11
    sd t0, 0(s0)
    sd t2, 8(s0)
    sd t0, 16(s0)
    sd t2, 24(s0)

    /* Hold up retirement while integer and FP names are overwritten. */
    divu s2, t1, t0
    .balign 32
    addi a0, zero, 7
    addi a1, a0, 5
    addi a0, a0, 2
    addi a0, a0, 1
    addi zero, a0, 1
    sub a2, a1, a0
    fcvt.s.w f0, a2
    fcvt.s.w f1, a0
    fmadd.s f0, f0, f1, f0
    fcvt.w.s a0, f0, rtz
    li a3, 22
    bne a0, a3, fail
    csrrw a0, mscratch, a0
    csrr a0, mscratch
    bne a0, a3, fail
    mul a0, s2, t0
    bne a0, t1, fail

    /* Four independent reads, then a dependent store and reload. */
    ld a0, 0(s0)
    ld a1, 8(s0)
    ld a2, 16(s0)
    ld a3, 24(s0)
    add a4, a0, a1
    add a5, a2, a3
    add a6, a4, a5
    sd a6, 32(s0)
    ld a7, 32(s0)
    li a6, 28
    bne a6, a7, fail

    /* Delay this redirect until younger writes and a divider can issue. */
    li s3, 42
    ld t3, 8(s0)
    addi t3, t3, -11
    beqz t3, recovered
    divu s3, t1, t0
    ld s3, 8(s0)
    addi s3, s3, 1
    addi s3, s3, 2
    fcvt.s.w f0, t0
    sd t0, 32(s0)
    j fail
recovered:
    /* With no older divider left, redirect before the SRAM can respond. */
    addi t3, t2, -11
    beqz t3, drained
    ld s3, 16(s0)
    j fail
drained:
    li a0, 42
    bne s3, a0, fail
    fcvt.w.s a0, f0, rtz
    li a1, 22
    bne a0, a1, fail
    ld a0, 32(s0)
    bne a0, a6, fail
    divu s4, t1, t0
    bne s4, s2, fail

    /* A redirecting indirect call must keep its own link and reclaim younger versions. */
    la a0, called
    jalr ra, 0(a0)
link:
    li ra, 0
    li ra, 1
    j fail
called:
    la a0, link
    bne a0, ra, fail

    /* With one RAS checkpoint, the return waits for the call to retire. */
    divu s5, t1, t0
    jal ra, subroutine
    bne s5, s2, fail

    /* Wrap the ROB repeatedly after the wrong-path allocations. */
    li a0, 32
    li a1, 0
again:
    addi a1, a1, 1
    bnez zero, fail
    addi a1, a1, 1
    bnez zero, fail
    addi a0, a0, -1
    bnez a0, again
    li a0, 64
    bne a1, a0, fail
success:
    sd zero, 0(s1)
    j success
fail:
    li a0, 1
    sd a0, 0(s1)
    j fail
subroutine:
    ret
    .rept 32
    nop
    .endr
