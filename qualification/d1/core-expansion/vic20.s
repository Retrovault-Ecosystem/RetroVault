; SPDX-License-Identifier: 0BSD
; Load with 8 KiB expanded PAL VIC-20, one controller.
.setcpu "6502"
.segment "CODE"
        .word $1201
        .word last
        .word 10
        .byte $9e, "4621", 0
last:   .word 0
start:  sei
        cld
        lda #0
        sta $9113
        sta $9002
        sta $9003
        sta $900a
        sta $900b
        sta $900d
        lda #$d8              ; 1108405 / (16 * 4 * 39)
        sta $900c
        lda #6
        sta $900e
        ldx #0
show:   lda pitches,x
        sta $900c
        lda codes,x
        sta $900f
up:     lda $9111
        and #32
        beq up
down:   lda $9111
        and #32
        bne down
        inx
        txa
        and #3
        tax
        jmp show
codes:  .byte $19,$2a,$5d,$6e
pitches:.byte $d8,$d8,$de,$d8
