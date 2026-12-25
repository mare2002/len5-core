/* Copyright 2026 Politecnico di Torino. SPDX-License-Identifier: SHL-2.0 */
/* Self-checking trap test: younger register/memory effects must be absent in
 * the handler, then execute normally when the faulting instruction is skipped. */
.section .text
.globl _start
_start:
    li s0, 0x50000
    sd zero, 0(s0)
    la t0, trap
    csrw mtvec, t0
    li s1, 0
    li s7, 0x123
    li s8, 0x789

    li s2, 7                       /* store access fault */
    li t1, 0xdead0000
    mv s3, t1
    la s4, store_access
    mv a0, s7
    mv a1, s8
store_access:
    sd s7, 0(t1)
    li a0, 0x456
    sd s7, 0(s0)
    li t0, 1
    bne s1, t0, fail
    ld t0, 0(s0)
    bne t0, s7, fail
    sd zero, 0(s0)

    li s2, 5                       /* load access fault */
    la s4, load_access
    mv a0, s7
    mv a1, s8
load_access:
    ld a1, 0(t1)
    li a0, 0x456
    sd s7, 0(s0)
    li t0, 2
    bne s1, t0, fail
    ld t0, 0(s0)
    bne t0, s7, fail
    sd zero, 0(s0)

    li s2, 6                       /* store address misaligned */
    addi t1, s0, 1
    mv s3, t1
    la s4, store_alignment
    mv a0, s7
    mv a1, s8
store_alignment:
    sh s7, 0(t1)
    lbu a1, 0(t1)
    li a0, 0x456
    sd s7, 0(s0)
    li t0, 3
    bne s1, t0, fail
    sd zero, 0(s0)

    li s2, 4                       /* load address misaligned */
    la s4, load_alignment
    mv a0, s7
    mv a1, s8
load_alignment:
    lw a1, 0(t1)
    li a0, 0x456
    sd s7, 0(s0)
    li t0, 4
    bne s1, t0, fail
    li t0, 0x456
    bne a0, t0, fail
    sd zero, 0(s0)

    /* An indirect branch target fault must preserve the old link in a1.
     * Both younger a0 versions and the store are speculative at the trap. */
    li s2, 0
    la s4, jump_alignment
    addi s3, s4, 18
    mv a0, s7
    mv a1, s8
jump_alignment:
    jalr a1, 0(s3)
    li a0, 0x234
    li a0, 0x456
    sd s7, 0(s0)
    li t0, 5
    bne s1, t0, fail
    bne a1, s8, fail
    li t0, 0x456
    bne a0, t0, fail
    ld t0, 0(s0)
    bne t0, s7, fail
    sd zero, 0(s0)

    /* The older divide must retire before the illegal opcode traps. Check
     * the full zero-extended word in mtval after the ROB has been flushed. */
    li s2, 2
    li s3, 0x89abcd7b
    la s4, illegal_opcode
    li t0, 0x12300000000
    li t1, 0x100000000
    divu a0, t0, t1
illegal_opcode:
    .word 0x89abcd7b
    li t0, 6
    bne s1, t0, fail

    /* A read-only CSR write traps without changing a0. The saved word
     * must now belong to this instruction, including its immediate. */
    li s3, 0xc000d573
    la s4, illegal_csr
illegal_csr:
    csrrwi a0, cycle, 1
    li t0, 7
    bne s1, t0, fail
    bne a0, s7, fail
    li t0, 0x20000100
    sd zero, 0(t0)
1:  j 1b

.balign 4
trap:
    csrr t3, mcause
    bne t3, s2, fail
    csrr t3, mtval
    bne t3, s3, fail
    csrr t3, mepc
    bne t3, s4, fail
    bne a0, s7, fail
    bne a1, s8, fail
    ld t4, 0(s0)
    bnez t4, fail
    addi s1, s1, 1
    addi t3, t3, 4
    csrw mepc, t3
    mret
fail:
    addi t3, s1, 1
    li t4, 0x20000100
    sd t3, 0(t4)
2:  j 2b
