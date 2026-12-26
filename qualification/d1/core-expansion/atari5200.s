; SPDX-License-Identifier: 0BSD
; Self-contained 32 KiB cartridge. The internal Altirra OS reads the
; immediate-start byte and little-endian entry point at the top of ROM.
        .setcpu "6502"
        .segment "CODE"
        sei
        cld
        ldx #$ff
        txs
        lda #0
        sta $d40e             ; no display interrupts
        sta $d400             ; the GTIA background is the whole screen
        sta $c01d
        sta $c01b
        sta $e808
        sta $e80e
        sta $e80f
        sta $e803
        sta $e805
        sta $e807
        lda #3
        sta $e80f
        lda #71
        sta $e800
        lda #$a6              ; pure tone, /28, /72, square wave
        sta $e801
        lda #0
        sta $e809
        ldx #0
level:  lda luminance,x
        sta $c01a
release:lda $c010
        beq release
press:  lda $c010
        bne press
        inx
        txa
        and #3
        tax
        jmp level
luminance:
        .byte 14,8,4,0
        .segment "VECTORS"
        .byte $ff
        .word $4000
