; SPDX-License-Identifier: 0BSD
; PAL Amiga double-density boot disk, 68000, OCS. Position-independent.
; Stay entirely in the loaded boot block. No file accesses or disk writes.
        .text
        .ascii "DOS\0"
        .long 0
        .long 880
start:
        move.l #0x00dff000,%a6
        move.l #0x00bfe001,%a1
        move.w #0x7fff,(0x9a,%a6)    ; mask interrupts
        move.w #0x7fff,(0x96,%a6)    ; stop DMA
        move.w #0x7fff,(0x9c,%a6)
        move.w #0x0200,(0x100,%a6)   ; no bitplanes
        move.w #0x0fff,(0x180,%a6)
        lea (wave,%pc),%a0
        move.l %a0,(0xa0,%a6)
        move.l %a0,(0xb0,%a6)
        move.w #16,(0xa4,%a6)
        move.w #16,(0xb4,%a6)
        move.w #252,(0xa6,%a6)       ; PAL audio clock / 252 / 32
        move.w #252,(0xb6,%a6)
        move.w #40,(0xa8,%a6)
        move.w #40,(0xb8,%a6)
        move.w #0x8203,(0x96,%a6)    ; master + stereo channels 0 and 1
loop:
        bsr.w press
        move.w #0x0f00,(0x180,%a6)
        bsr.w press
        move.w #0x00f0,(0x180,%a6)
        bsr.w press
        move.w #0x000f,(0x180,%a6)
        bsr.w press
        move.w #0x0fff,(0x180,%a6)
        bra loop
press:
        btst #7,(%a1)                ; joystick port 2 fire
        bne press
release:
        btst #7,(%a1)
        beq release
        rts
        .balign 4
wave:
        .byte 0,22,43,62,79,93,103,110,112,110,103,93,79,62,43,22
        .byte 0,-22,-43,-62,-79,-93,-103,-110,-112,-110,-103,-93,-79,-62,-43,-22

