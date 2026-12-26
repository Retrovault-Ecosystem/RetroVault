; SPDX-License-Identifier: 0BSD
; Original Atari joystick and save-state probes. Four distinct luma fields.
; B / Fire advances a counter on each press, never on a held button.
.setcpu "6502"
.ifdef MARIA
COUNT = $1800
HELD = $1801
BACK = $20
.else
COUNT = $80
HELD = $81
BACK = $09
.endif
.segment "CODE"
reset:
    sei
    cld
    ldx #$ff
    txs
    lda #0
    sta COUNT
    sta HELD
.ifdef MARIA
    lda #7
    sta $01
    lda #>list
    sta $2c
    lda #<list
    sta $30
    lda #$40
    sta $3c
.else
    ldx #$2c
clear:
    sta $00,x
    dex
    bpl clear
.endif
    lda #4
    sta $15
    lda #31
    sta $17
    lda #9
    sta $19
frame:
.ifdef MARIA
display:
    bit $28
    bmi display
vblank:
    bit $28
    bpl vblank
.else
    lda #2
    sta $01
    sta $00
    .repeat 3
        sta $02
    .endrepeat
    lda #0
    sta $00
.endif
    bit $0c
    bmi clear_fire
    lda HELD
    bne show
    inc COUNT
    lda #1
    sta HELD
    bne show
clear_fire:
    lda #0
    sta HELD
show:
    lda COUNT
    and #3
    tax
    lda shades,x
    sta BACK
.ifndef MARIA
    ldx #37
pre:
    sta $02
    dex
    bne pre
    lda #0
    sta $01
    ldx #192
visible:
    sta $02
    dex
    bne visible
    lda #2
    sta $01
    ldx #30
overscan:
    sta $02
    dex
    bne overscan
.endif
    jmp frame
shades:
    .byte $00, $04, $08, $0e
.ifdef MARIA
list:
    .repeat 20
        .byte $0f, >empty, <empty
    .endrepeat
empty:
    .byte 0, 0, 0, 0
.endif
.segment "VECTORS"
    .word reset, reset, reset
