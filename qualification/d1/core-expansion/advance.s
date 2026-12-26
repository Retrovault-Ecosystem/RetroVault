@ SPDX-License-Identifier: 0BSD
@ RetroVault GBA. Background 2 mode 3, live counter on B, SRAM commit on A.
.syntax unified
.cpu arm7tdmi
.arm
.text
.global _start
_start:
    b begin
    .org 0xc0
begin:
    mov r8, #0x04000000
    mov r9, #0x0e000000
    mov r10, #0                    @ previous keys
    mov r6, #0                     @ current step
    mov r7, #0                     @ checkpoint
    ldrb r0, [r9]
    cmp r0, #0x52
    bne setup
    ldrb r0, [r9, #1]
    cmp r0, #0x56
    bne setup
    ldrb r0, [r9, #2]
    ldrb r1, [r9, #3]
    eor r1, r1, #0xff
    cmp r0, r1
    andeq r7, r0, #3
setup:
    mov r0, #0x80
    strh r0, [r8, #0x84]           @ master sound
    ldr r0, =0x1177
    strh r0, [r8, #0x80]           @ channel 1, left and right
    mov r0, #2
    strh r0, [r8, #0x82]
    mov r0, #0
    strh r0, [r8, #0x60]
    ldr r0, =0x8080
    strh r0, [r8, #0x62]
    ldr r0, =0x86d6
    strh r0, [r8, #0x64]
    ldr r0, =0x403
    strh r0, [r8]
    b draw
active:
    ldrh r0, [r8, #6]
    cmp r0, #160
    bhs active
blank:
    ldrh r0, [r8, #6]
    cmp r0, #160
    blo blank
    add r0, r8, #0x100
    ldrh r0, [r0, #0x30]
    mvn r0, r0
    and r0, r0, #3
    bic r1, r0, r10
    mov r10, r0
    cmp r1, #0
    beq active
    tst r1, #2
    addne r6, r6, #1
    and r6, r6, #3
    tst r1, #1
    beq draw
    mov r7, r6
    mov r0, #0x52
    strb r0, [r9]
    mov r0, #0x56
    strb r0, [r9, #1]
    strb r7, [r9, #2]
    eor r0, r7, #0xff
    strb r0, [r9, #3]
draw:
    mov r5, #0x06000000
    mov r2, #31
    mov r3, #0x03e0
    mov lr, pc
    b half
    adr r0, colors
    ldr r2, [r0, r6, lsl #2]
    add r0, r0, #16
    ldr r3, [r0, r7, lsl #2]
    mov lr, pc
    b half
    b active
half:
    orr r2, r2, r2, lsl #16
    orr r3, r3, r3, lsl #16
    mov r4, #80
row:
    mov r0, #60
left:
    str r2, [r5], #4
    subs r0, r0, #1
    bne left
    mov r0, #60
right:
    str r3, [r5], #4
    subs r0, r0, #1
    bne right
    subs r4, r4, #1
    bne row
    bx lr
colors:
    .word 0x7c00, 0x7fe0, 0x7c1f, 0x7fff
    .word 0x03ff, 0x03e0, 0x7c00, 0x7fff
    .ltorg
    .ascii "SRAM_V113"

