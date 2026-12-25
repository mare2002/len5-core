/* SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1 */
/* The SRAM request stream must contain a burst of independent loads. */
.option norvc
.section .text
.org 0x180
.globl _start
_start:
  li s0, 0x50000
  li s1, 0x20000100
  ld a0, 0(s0)
  ld a1, 8(s0)
  ld a2, 16(s0)
  ld a3, 24(s0)
  ld a4, 32(s0)
  ld a5, 40(s0)
  ld a6, 48(s0)
  ld a7, 56(s0)
  add a0, a0, a1
  add a2, a2, a3
  add a4, a4, a5
  add a6, a6, a7
  add a0, a0, a2
  add a4, a4, a6
  add a0, a0, a4
  addi a0, a0, -36
  snez a0, a0
  sd a0, 0(s1)
1:
  j 1b

.section .data
.dword 1, 2, 3, 4, 5, 6, 7, 8
