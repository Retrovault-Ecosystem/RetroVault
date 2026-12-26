; SPDX-License-Identifier: 0BSD
; Single PRG with one BASIC line and no disk, cartridge or keyboard dependency.
; Load CODE at $07ff. SYS 2061 branches into the program at $080d.
.setcpu "6502"
.segment "CODE"
        .word $0801
        .word last
        .word 10
        .byte $9e, "2061", 0
last:   .word 0
start:  sei
        cld
        lda #0
        sta $dc02               ; joystick 2, active low
        sta $d011               ; use only the VIC border
        ldx #24
reset:  sta $d400,x
        dex
        bpl reset
        lda #15
        sta $d418
        lda #$f0
        sta $d406
        lda #<7493              ; PAL SID triangle, 985248 * 7493 / 2^24 Hz
        sta $d400
        lda #>7493
        sta $d401
        lda #$11
        sta $d404
        ldx #0
display:
        lda colors,x
        sta $d020
        sta $d021
released:
        lda $dc00
        and #$10
        beq released
pressed:
        lda $dc00
        and #$10
        bne pressed
        inx
        txa
        and #3
        tax
        jmp display
colors: .byte 1, 2, 5, 6
