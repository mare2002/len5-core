/* SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1 */
.option norvc
.option norelax
.section .text
.globl _start
_start:
    /* The following CSR write closes exactly one four-ALU group. */
    li t0, 11
    li t1, 12
    li t2, 13
    li t3, 14
    csrw mscratch, t0
    li s0, 0x20000100
    add t4, t0, t1
    add t5, t2, t3
    add t4, t4, t5
    li t5, 50
    bne t4, t5, fail
    csrr t5, mscratch
    bne t5, t0, fail

    /* A pure FP status read has no dependency on integer division. */
    li t0, 0x6000
    li t1, -1
    li t2, 3
    csrs mstatus, t0
    csrw fcsr, zero
    divu t3, t1, t2
    csrr t4, fflags
    bnez t4, fail
    mul t5, t3, t2
    bne t5, t1, fail
    fence rw, rw

    /* The older divide delays the address fault. The group containing
     * fault_store can absorb its successor or inherit its predecessor.
     * Only the earlier increments may be visible in the handler. */
    li s1, 0
    li s2, 0
    li s3, 0
    li s4, 0
    li s5, 0x50000
    la t0, trap
    csrw mtvec, t0
    divu t0, t1, t2
    bne zero, zero, fail
    addi s1, s1, 1
    bne zero, zero, fail
    addi s2, s2, 1
    sub t5, t0, t3
    add t5, s5, t5
fault_store:
    sd t1, 1(t5)
    bne zero, zero, fail
    addi s3, s3, 1
    bne zero, zero, fail
    li t0, 1
    bne s3, t0, fail
    bne s4, t0, fail
    sd zero, 0(s0)
stop:
    j stop
trap:
    li t0, 1
    bne s1, t0, fail
    bne s2, t0, fail
    bnez s3, fail
    bnez s4, fail
    csrr t0, mcause
    li t1, 6
    bne t0, t1, fail
    csrr t0, mtval
    addi t1, s5, 1
    bne t0, t1, fail
    csrr t0, mepc
    la t1, fault_store
    bne t0, t1, fail
    addi s4, s4, 1
    addi t0, t0, 4
    csrw mepc, t0
    mret
fail:
    li t0, 1
    sd t0, 0(s0)
    j stop

