; SPDX-License-Identifier: 0BSD
; Unencrypted, directly loadable BS93 homebrew. No cartridge BIOS needed.
        .setcpu "65C02"
        .segment "CODE"
        bra start
        .byte $20,$0a,$04,$00,"BS93"
start:  sei
        cld
        ldx #$ff
        txs
        stz $fd94
        lda #$40
        sta $fd95             ; video DMA reads zero-filled RAM from $4000
        stz $fd50
        lda #32
        sta $fd20
        lda #1
        sta $fd21             ; invert the low bit each tick
        lda #141
        sta $fd24
        sta $fd26
        lda #$5b              ; 1 MHz / 8 / 142 / 2
        sta $fd25
        ldx #0
level:  lda luminance,x
        sta $fdb0
        and #15
        sta $fda0
release:lda $fcb0
        and #2
        bne release
press:  lda $fcb0
        and #2
        beq press
        inx
        txa
        and #3
        tax
        bra level
luminance:
        .byte $ff,$aa,$55,0
