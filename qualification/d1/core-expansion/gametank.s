; SPDX-License-Identifier: 0BSD
; Original GameTank controller, battery and audio probe for RetroVault.
; Only the 16 KiB fixed bank is used. The reset bank maps the lower 16 KiB
; of the 32 KiB save chip at $8000. Both processors have private RAM.
.setcpu "65C02"
.segment "CODE"
reset:
    sei
    cld
    ldx #$ff
    txs
    lda #0
    sta $2005
    sta $02                ; volatile step
    sta $03                ; previous input
    lda #32
    sta $2007              ; expose the visible page at $4000
    ldx #0
copy:
    lda acp,x
    sta $3300,x
    inx
    cpx #acp_end-acp
    bne copy
    lda #$00
    sta $3ffc
    lda #$03
    sta $3ffd
    sta $3fff
    lda #irq-acp
    sta $3ffe
    sta $2000
    lda #$f8               ; clock / 240 / 34 = 438.67 Hz
    sta $2006
render:
    jsr paint
scan:
    lda $2009              ; force first port to its low byte
    lda $2008
    and #$10               ; A
    lsr
    sta $04
    lda $2008
    and #$10               ; B
    ora $04
    eor #$18
    tax
    eor $03
    stx $03
    and $03
    beq scan
    and #8
    beq step
    lda #$52
    sta $8000
    lda #$56
    sta $8001
    lda #1
    sta $8002
    lda #$fe
    sta $8003
    bra render
step:
    inc $02
    bra render

; Four 64 x 64 regions. The two lower regions depend on independent
; volatile and non-volatile data. Use the core's HDMI-independent scaled LUT.
paint:
    lda #0
    sta $00
    lda #$40
    sta $01
    lda #90
    sta $05
    lda #252
    sta $06
    jsr band
    lda $02
    and #3
    tax
    lda colors,x
    sta $05
    lda #30
    ldx $8002
    cpx #1
    bne :+
    lda #252
:   sta $06
band:
    ldx #64
    ldy #0
line:
    lda $05
left:
    sta ($00),y
    iny
    tya
    and #63
    beq half
    lda $05
    bra left
half:
    lda $06
right:
    sta ($00),y
    iny
    tya
    and #127
    beq advance
    lda $06
    bra right
advance:
    cpy #0
    bne :+
    inc $01
:   dex
    bne line
    rts
colors:
    .byte 153,222,123,143

; Audio coprocessor firmware, copied to $0300 with an IRQ square wave.
acp:
    sei
    cld
    ldx #$ff
    txs
    ldx #17
    lda #$50
    cli
idle:
    jmp $0300+(idle-acp)
irq:
    dex
    bne :+
    ldx #17
    eor #$ff
    sta $8000
:   rti
acp_end:

.segment "TAG"
    .byte "SAVE"
.segment "VECTORS"
    .word reset,reset,reset
