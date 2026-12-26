@ SPDX-License-Identifier: 0BSD
@ RetroVault's dual-screen test. ARM7 supplies a PSG tone and samples
@ pen pressure for the companion program in shared main memory.
.syntax unified
.arm
    ldr r0, =0x04000500
    ldr r1, =0x807f
    strh r1, [r0]
    ldr r0, =0x04000480
    ldr r1, =65536-4766
    strh r1, [r0,#8]
    ldr r1, =0xe3400020
    str r1, [r0]
    ldr r0, =0x04000136
    ldr r1, =0x02010000
1:  ldrh r2, [r0]
    and r2, r2, #64
    eor r2, r2, #64
    str r2, [r1]
    b 1b
.ltorg
