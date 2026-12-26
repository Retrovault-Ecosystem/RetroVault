@ SPDX-License-Identifier: 0BSD
@ Four independently sampled color regions. The lower display shows
@ volatile progress on the left and the EEPROM check on the right.
.syntax unified
.arm
.macro call label
    adr lr, .+8
    b \label
.endm
.macro send value, hold
    mov r0, #\value
    ldr r1, =(0xa000+64*\hold)
    call spi
.endm
.macro address_zero
    send 0,1
    send 0,1
.ifdef EEPROM128K
    send 0,1
.endif
.endm
.ifdef MAIN_UPPER
    @ Set engine A on the upper LCD regardless of power-up defaults.
    ldr r0, =0x04000304
    ldr r1, =0x8203
    strh r1, [r0]
.endif
    ldr r0, =0x04000240
    mov r1, #0x81
    strb r1, [r0]
    mov r1, #0x84
    strb r1, [r0,#2]
    ldr r0, =0x04000000
    call screen
    add r0, r0, #0x1000
    call screen
    ldr r0, =0x06000000
    ldr r1, =0x801f801f
    ldr r2, =0x83e083e0
    call fill
    ldr r10, =0x040001a0
    send 3,1
    address_zero
    send 0,0
    mov r4, #0
    mov r5, #0
    mov r6, #0
    cmp r0, #1
    moveq r6, #1
    mov r7, #0
    ldr r8, =0x04000130
    ldr r9, =0x02010000
draw:
    ldr r0, =0x06200000
    adr r1, colors
    ldr r1, [r1,r4,lsl #2]
    cmp r7, #0
    ldrne r1, =0x80008000
    cmp r6, #0
    ldreq r2, =0x83ff83ff
    ldrne r2, =0x83e083e0
    call fill
poll:
    ldrh r0, [r8]
    eor r0, r0, #3
    and r0, r0, #3
    bic r1, r0, r5
    mov r5, r0
    tst r1, #1
    bne commit
    tst r1, #2
    addne r4, r4, #1
    andne r4, r4, #3
    bne draw
    ldr r0, [r9]
    cmp r7, r0
    movne r7, r0
    bne draw
    b poll
commit:
    send 6,0
    send 2,1
    address_zero
    send 1,0
    send 3,1
    address_zero
    send 0,0
    cmp r0, #1
    moveq r6, #1
    b draw
spi:
    strh r1, [r10]
    strb r0, [r10,#2]
1:  ldrh r1, [r10]
    tst r1, #128
    bne 1b
    ldrb r0, [r10,#2]
    bx lr
screen:
    ldr r1, =0x10405
    str r1, [r0]
    ldr r1, =0x4084
    strh r1, [r0,#12]
    mov r1, #256
    strh r1, [r0,#0x20]
    strh r1, [r0,#0x26]
    bx lr
fill:
    mov r3, #192
1:  mov r12, #64
2:  str r1, [r0], #4
    subs r12, r12, #1
    bne 2b
    mov r12, #64
3:  str r2, [r0], #4
    subs r12, r12, #1
    bne 3b
    subs r3, r3, #1
    bne 1b
    bx lr
colors:
    .word 0xfc00fc00,0xffe0ffe0,0xfc1ffc1f,0xffffffff
.ltorg
