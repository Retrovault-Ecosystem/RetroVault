; SPDX-License-Identifier: 0BSD
; ST PAL boot diagnostic. This routine only touches the virtual hardware.
; Leave the screen base alone. Tint all planes the same color, play a sustained
; YM2149 note and step the picture once per joystick 1 fire press and release.
        .text
        .short 0x603a
        .ascii "RVST01"
        .byte 82,86,1
        .byte 0,2,2,1,0,2,112,0,160,5,249,3,0,9,0,2,0,0,0
        .space 30
start:
        .short 0x46fc,0x2700
        move.l #0xffff8800,%a1
        move.l #0xfffffc00,%a2
        lea (tone,%pc),%a3
        move.w #11,%d0
        move.w #0,%d1
voice:
        move.b %d1,(%a1)
        move.b (%a3)+,(2,%a1)
        add.w #1,%d1
        cmp.w %d1,%d0
        bne voice
ready:
        btst #1,(%a2)
        beq ready
        move.b #0x14,(2,%a2)
loop:
        move.w #0x0777,%d0
        bsr.w display
        move.w #0x0700,%d0
        bsr.w display
        move.w #0x0070,%d0
        bsr.w display
        move.w #0x0007,%d0
        bsr.w display
        bra loop
display:
        move.l #0xffff8240,%a0
        .rept 16
        move.w %d0,(%a0)+
        .endr
press:
        bsr.w fire
        beq press
release:
        bsr.w fire
        bne release
        rts
fire:
        bsr.w acia
        cmpi.b #0xff,%d1
        bne fire
        bsr.w acia
        btst #7,%d1
        rts
acia:
        btst #0,(%a2)
        beq acia
        move.b (2,%a2),%d1
        rts
tone:
        .byte 28,1,28,1,28,1,0,0xf8,10,10,10
