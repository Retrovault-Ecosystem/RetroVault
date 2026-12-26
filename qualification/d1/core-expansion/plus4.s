; SPDX-License-Identifier: 0BSD
; Load as a single PAL Plus/4 program. Joystick port 2.
.setcpu "6502"
.segment "CODE"
        .word $1001
        .word last
        .word 10
        .byte $9e, "4109", 0
last:   .word 0
start:  sei
        cld
        lda #$ff
        sta $fd30
        lda #0
        sta $ff06
        lda #3                ; TED voice 0. 1773447 / (16 * 252)
        sta $ff0e
        sta $ff12
        lda #$14
        sta $ff11
        ldx #0
show:   lda pitches,x
        sta $ff0e
        lda codes,x
        sta $ff19
        sta $ff15
up:     lda #$fd
        sta $ff08
        lda $ff08
        bpl up
down:   lda #$fd
        sta $ff08
        lda $ff08
        bmi down
        inx
        txa
        and #3
        tax
        jmp show
codes:  .byte $71,$32,$35,$16
pitches:.byte 3,3,39,3
