# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
# Spike smoke, with an extended JALR, nested link-register hints and conditional training.
    .option norvc
    .text
    .globl _start
_start:
    li s0, 128
    li s1, 0
    la t1, far_function
    addi t1, t1, -7
loop:
    jalr ra, 8(t1)
    andi t3, s0, 1
    beq t3, zero, even
    addi s1, s1, 1
even:
    addi s0, s0, -1
    bne s0, zero, loop
    li t0, 0x20000100
    addi a0, s1, -192
    sd a0, 0(t0)
finish:
    j finish

    .balign 32
    .org 0x6000
far_function:
    addi s1, s1, 1
    jal x5, nested
    ret
nested:
    jalr zero, x5, 0
