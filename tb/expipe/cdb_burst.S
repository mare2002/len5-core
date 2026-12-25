/* SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1 */
.option norvc
.option norelax
.section .text
.globl _start
_start:
    /* Distinct tags, live destinations, and a valid zero payload. */
    li a0, 0
    li a1, 11
    li a2, 12
    li a3, 13
    li a4, 14
    li a5, 15
    li a6, 16
    li a7, 17

    /* Each operand of the reduction may arrive from a different wire. */
    add t0, a0, a1
    add t1, a2, a3
    add t2, a4, a5
    add t3, a6, a7
    add t4, t0, t1
    add t5, t2, t3
    add t6, t4, t5
    li s1, 0x20000100
    li t0, 98
    bne t0, t6, fail

    /* The first and third producers have consumers before the overwrite. */
    li s0, 0x50000
    li s2, -1
    li s3, 3
    csrw mscratch, zero
    li a0, 37
    addi t0, a0, 1
    li a0, 39
    addi t1, a0, 1
    li a0, 41
    addi t2, a0, 1
    li a0, 43
    addi t3, a0, 1
    add t0, t0, t1
    add t2, t2, t3
    add t4, t0, t2
    li t5, 164
    bne t4, t5, fail

    /* The superseded divide finishes after the new writer. */
    divu a1, s2, s3
    sd a1, 0(s0)
    li a1, 99
    sd a1, 8(s0)
    ld t0, 0(s0)
    ld t1, 8(s0)
    mul t2, t0, s3
    bne t2, s2, fail
    bne t1, a1, fail
    li t3, 99
    bne a1, t3, fail

    /* Repeated independent bursts expose any artificial channel bubbles. */
    .rept 4
    addi a0, a0, 1
    addi a1, a1, 2
    addi a2, a2, 3
    addi a3, a3, 4
    addi a4, a4, 5
    addi a5, a5, 6
    addi a6, a6, 7
    addi a7, a7, 8
    .endr
    li t0, 107
    bne a1, t0, fail
    li t0, 49
    bne a7, t0, fail
success:
    sd zero, 0(s1)
    j success
fail:
    li a0, 1
    sd a0, 0(s1)
    j fail
    .rept 32
    nop
    .endr
