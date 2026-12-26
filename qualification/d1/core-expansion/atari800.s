; SPDX-License-Identifier: 0BSD
; Standard 8K computer cartridge. Four GTIA luminance levels and POKEY.
        .setcpu "6502"
        .segment "CODE"
init:   rts
boot:   sei
        cld
        ldx #$ff
        txs
        lda #0
        sta $d40e
        sta $d400
        sta $d01d
        sta $d01b
        sta $d208
        sta $d20e
        sta $d20f
        sta $d203
        sta $d205
        sta $d207
        lda #3
        sta $d20f
        lda #71
        sta $d200
        lda #$a6
        sta $d201
        lda #0
        sta $d209
        tax
level:  lda shades,x
        sta $d01a
up:     lda $d010
        beq up
down:   lda $d010
        bne down
        inx
        txa
        and #3
        tax
        jmp level
shades: .byte 14,8,4,0
        .segment "VECTORS"
        .word boot
        .byte 0,4
        .word init
