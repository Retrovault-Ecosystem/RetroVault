; SPDX-License-Identifier: 0BSD
; Supervision cartridge. Each B edge advances one of four monochrome levels.
.segment "CODE"
reset:
    sei
    cld
    ldx #$ff
    txs
    lda #0
    sta $2026
    sta $2002
    sta $2003
    sta $02
    sta $00
    lda #160
    sta $2000
    ; Both 50 percent pulse generators, period 284, nominally 441 Hz.
    lda #$1c
    sta $2010
    sta $2014
    lda #$01
    sta $2011
    sta $2015
    lda #$6c
    sta $2012
    sta $2016
paint:
    lda #$40
    sta $01
    ldy #0
    lda $02
    tax
    lda levels,x
    ldx #32
fill:
    sta ($00),y
    iny
    bne fill
    inc $01
    dex
    bne fill
release:
    lda $2020
    and #$10
    beq release
press:
    lda $2020
    and #$10
    bne press
    lda $02
    clc
    adc #1
    and #3
    sta $02
    jmp paint
levels:
    .byte $00,$55,$aa,$ff
.segment "VECTORS"
    .word reset,reset,reset
