; SPDX-License-Identifier: 0BSD
; Copyright (C) 2026 RetroVault contributors
.setcpu "65816"
.export Reset, WriteTile, MapRow, MapCell, WritePalette, WaitActive, WaitVBlank, Idle, Palette
.export InitialAudio, PollFrame, PollVBlank, WriteCheckpoint, ReadCheckpoint, PaintMarkers, AudioBoot, AudioEcho
.export VolatileColors, SavedColors
.export AudioIplReady, AudioIplRetry, AudioUploadBegin, AudioTransfer, AudioFinish, AudioFailure
.export SPCBlob, SPCEntry, SPCLoop, SPCKofDrain, SPCIdle, SPCRegisters, SPCTone, SPCBlobEnd

INIDISP  = $2100
BGMODE   = $2105
MOSAIC   = $2106
BG1SC    = $2107
BG12NBA  = $210b
BG1HOFS  = $210d
BG1VOFS  = $210e
VMAIN    = $2115
VMADDL   = $2116
VMADDH   = $2117
VMDATAL  = $2118
VMDATAH  = $2119
CGADD    = $2121
CGDATA   = $2122
TM       = $212c
TS       = $212d
TMW      = $212e
TSW      = $212f
CGWSEL   = $2130
CGADSUB  = $2131
SETINI   = $2133
APUIO0   = $2140
APUIO1   = $2141
APUIO2   = $2142
APUIO3   = $2143
JOYPAD1  = $4016
NMITIMEN = $4200
MDMAEN   = $420b
HDMAEN   = $420c
HVBJOY   = $4212
SPC_BASE = $0200
SPC_ACK  = $5a
Count = $00
LastPad = $01
PadSample = $02
SaveMarker = $03
PadEdges = $04
SaveMagic0 = $700000
SaveMagic1 = $700001
SaveCount = $700002
SaveCheck = $700003

.segment "CODE"
Reset:
    sei
    cld
    clc
    xce
    rep #$30
    .a16
    .i16
    ldx #$1fff
    txs
    lda #0
    tcd
    phk
    plb
    sep #$20
    .a8
    stz Count
    stz LastPad

    ; Keep output blank while writing CGRAM and VRAM, with IRQ/NMI and DMA off.
    lda #$80
    sta INIDISP
    stz NMITIMEN
    stz MDMAEN
    stz HDMAEN
    stz BGMODE
    stz MOSAIC
    stz BG1SC                 ; 32 x 32, word address $0000
    stz BG1HOFS               ; Each scroll write uses a shared previous-byte latch.
    stz BG1HOFS
    stz BG1VOFS
    stz BG1VOFS
    stz TS
    stz TMW
    stz TSW
    stz CGWSEL
    stz CGADSUB
    stz SETINI                ; Progressive, 224 visible lines

    lda #$01
    sta BG12NBA              ; BG1 tile data at VRAM word $1000
    sta TM                   ; BG1 alone on the main screen
    lda #$80
    sta VMAIN                ; Increment one word after the high-byte write
    stz VMADDL
    lda #$10
    sta VMADDH
    ldx #8
    lda #$ff
WriteTile:
    sta VMDATAL              ; Plane 0 set for every pixel, plane 1 clear
    stz VMDATAH
    dex
    bne WriteTile

    stz VMADDL
    stz VMADDH
    ldy #0
MapRow:
    ldx #0
MapCell:
    stz VMDATAL              ; Every tile uses character 0
    lda #0
    cpx #16                  ; Right half uses the next palette
    bcc :+
    ora #$04
:
    cpy #14                  ; Bottom half starts after 14 of 28 visible tile rows
    bcc :+
    ora #$08
:
    sta VMDATAH
    inx
    cpx #32
    bne MapCell
    iny
    cpy #32
    bne MapRow

    stz CGADD
    ldx #0
WritePalette:
    lda Palette,x
    sta CGDATA
    inx
    cpx #32
    bne WritePalette

InitialAudio:
    jsr AudioBoot
    bcc WaitActive
    ; Distinct top-left magenta indicates the audio program did not acknowledge.
    lda #1
    sta CGADD
    lda #$1f
    sta CGDATA
    lda #$7c
    sta CGDATA

WaitActive:
    bit HVBJOY
    bmi WaitActive
WaitVBlank:
    bit HVBJOY
    bpl WaitVBlank
    lda #$0f
    sta INIDISP

PollFrame:
    bit HVBJOY
    bmi PollFrame
PollVBlank:
    bit HVBJOY
    bpl PollVBlank
    lda #1
    sta JOYPAD1
    stz JOYPAD1
    lda JOYPAD1              ; B is the first serial bit.
    and #1
    sta PadSample
    ldx #7
SkipPadBits:
    lda JOYPAD1              ; Skip Y, Select, Start, Up, Down, Left and Right.
    dex
    bne SkipPadBits
    lda JOYPAD1              ; A is the ninth serial bit.
    and #1
    asl a
    ora PadSample
    sta PadSample
    lda LastPad
    eor #$ff
    and PadSample            ; Rising edges only. Advance before saving on a tie.
    sta PadEdges
    lda PadSample
    sta LastPad
    lda PadEdges
    and #1
    beq CheckCommit
    lda Count
    inc a
    and #3
    sta Count
CheckCommit:
    lda PadEdges
    and #2
    beq ReadCheckpoint
WriteCheckpoint:
    lda #0
    sta SaveMagic0           ; Invalidate before writing the signed checkpoint.
    lda #$56
    sta SaveMagic1
    lda Count
    sta SaveCount
    eor #$ff
    sta SaveCheck
    lda #$52
    sta SaveMagic0           ; Commit magic last.
ReadCheckpoint:
    stz SaveMarker
    lda SaveMagic0
    cmp #$52
    bne PaintMarkers
    lda SaveMagic1
    cmp #$56
    bne PaintMarkers
    lda SaveCount
    cmp #4
    bcs PaintMarkers
    pha
    eor #$ff
    cmp SaveCheck
    bne BadComplement
    pla
    inc a
    sta SaveMarker
    bra PaintMarkers
BadComplement:
    pla
PaintMarkers:
    lda #$09                 ; BG1 palette 2, color 1, lower-left volatile count.
    sta CGADD
    rep #$20
    .a16
    lda Count
    and #$00ff
    asl a
    tax
    sep #$20
    .a8
    lda VolatileColors,x
    sta CGDATA
    lda VolatileColors+1,x
    sta CGDATA
    lda #$0d                 ; BG1 palette 3, color 1, lower-right saved count.
    sta CGADD
    rep #$20
    .a16
    lda SaveMarker
    and #$00ff
    asl a
    tax
    sep #$20
    .a8
    lda SavedColors,x
    sta CGDATA
    lda SavedColors+1,x
    sta CGDATA
    jmp PollFrame

Idle:
    bra Idle

AudioBoot:
    ldy #$ffff
AudioIplReady:
    lda APUIO0
    cmp #$aa
    bne AudioIplRetry
    lda APUIO1
    cmp #$bb
    beq AudioUploadBegin
AudioIplRetry:
    dey
    bne AudioIplReady
    sec
    rts
AudioUploadBegin:
    lda #<SPC_BASE
    sta APUIO2
    lda #>SPC_BASE
    sta APUIO3
    lda #1                   ; The IPL nonzero command selects RAM upload.
    sta APUIO1
    lda #$cc
    sta APUIO0
    jsr AudioEcho
    bcs AudioFailure
    ldx #0
AudioTransfer:
    lda SPCBlob,x
    sta APUIO1
    txa
    sta APUIO0
    jsr AudioEcho
    bcs AudioFailure
    inx
    cpx #SPCBlobEnd - SPCBlob
    bne AudioTransfer
AudioFinish:
    ; A zero command with index two ahead of the last byte jumps to the entry.
    lda #<(SPC_BASE + SPCEntry - SPCBlob)
    sta APUIO2
    lda #>(SPC_BASE + SPCEntry - SPCBlob)
    sta APUIO3
    stz APUIO1
    inx
    txa
    sta APUIO0
    lda #SPC_ACK
    jsr AudioEcho            ; Match the program's marker, independent of IPL echo timing.
    rts
AudioFailure:
    sec
    rts

AudioEcho:
    ldy #$ffff
@check:
    cmp APUIO0
    beq @matched
    dey
    bne @check
    sec
    rts
@matched:
    clc
    rts

.segment "RODATA"
Palette:
    .word 0, $001f, 0, 0      ; Top-left red
    .word 0, $03e0, 0, 0      ; Top-right green
    .word 0, $7c00, 0, 0      ; Bottom-left blue
    .word 0, $03ff, 0, 0      ; Bottom-right yellow until a valid save is read.
VolatileColors:
    .word $7c00, $7fe0, $7c1f, $7fff  ; Blue, cyan, magenta, white.
SavedColors:
    .word $03ff, $001f, $03e0, $7c00, $7fff  ; Invalid, then 0 through 3.

; Original SPC700 machine code. The small upload includes one BRR directory row,
; the program, its register data, and one BRR block. ca65 links the data as bytes.
.macro spc_mov_imm port, value
    .byte $8f, value, port    ; MOV dp,#imm
.endmacro

SPCBlob:
    .word SPC_BASE + SPCTone - SPCBlob, SPC_BASE + SPCTone - SPCBlob
SPCEntry:
    .byte $20                ; CLRP: direct page $0000
    spc_mov_imm $f1, 0       ; IPL disabled once running in RAM, all timers off
    .byte $cd, 0             ; MOV X,#0
SPCLoop:
    .byte $f5                ; MOV A,!SPCRegisters+X
    .word SPC_BASE + SPCRegisters - SPCBlob
    .byte $c4, $f2, $3d      ; MOV DSPADDR,A / INC X
    .byte $f5                ; MOV A,!SPCRegisters+X
    .word SPC_BASE + SPCRegisters - SPCBlob
    .byte $c4, $f3, $3d      ; MOV DSPDATA,A / INC X
    .byte $c8, SPCTone - SPCRegisters ; CMP X,#table size
    .byte $d0                         ; BNE SPCLoop
    .byte <(SPCLoop - (* + 1))
    .byte $cd, $20                    ; MOV X,#32
SPCKofDrain:
    .byte $1d                         ; DEC X
    .byte $d0                         ; BNE SPCKofDrain
    .byte <(SPCKofDrain - (* + 1))     ; Wait through two DSP sample pairs
    spc_mov_imm $f2, $6c
    spc_mov_imm $f3, $20     ; FLG: echo writes off, mute and reset clear
    spc_mov_imm $f2, $4c
    spc_mov_imm $f3, $01     ; KON: voice 0 only
    spc_mov_imm $f4, SPC_ACK ; Signal that voice programming finished
SPCIdle:
    .byte $2f, $fe           ; BRA SPCIdle, DSP autonomously plays its BRR loop
SPCRegisters:
    .byte $6c, $e0, $5c, $ff ; Start muted with all voices keyed off
    .byte $0c, $60, $1c, $60 ; Stereo master levels
    .byte $2c, 0, $3c, 0     ; No echo output
    .byte $2d, 0, $3d, 0, $4d, 0 ; No pitch modulation, noise or echo
    .byte $5d, >SPC_BASE     ; Sample directory at $0200, source index 0
    .byte $00, $50, $01, $50 ; Voice 0 left and right levels
    .byte $02, 0, $03, $08   ; Pitch $0800: one BRR source sample every 2 output samples
    .byte $04, 0, $05, 0, $06, 0, $07, $7f ; Source 0, fixed gain, no ADSR
    .byte $5c, 0            ; Clear key-off before key-on
SPCTone:
    .byte $a3               ; Scale 10, filter 0, end and loop
    .byte $03, $56, $76, $53, $0d, $ba, $9a, $bd ; 16 signed samples, one cycle
SPCBlobEnd:
.assert SPCEntry - SPCBlob = 4, error, "SPC entry must follow the directory row"
.assert SPCBlobEnd - SPCBlob < $7f, error, "SPC transfer must never cross IPL index wrap"
.assert SPCBlobEnd - SPCBlob - 1 <> SPC_ACK, error, "Acknowledgment overlaps the last byte index"
.assert SPCBlobEnd - SPCBlob + 1 <> SPC_ACK, error, "Acknowledgment overlaps the jump token"

.segment "HEADER"
    .byte "RETROVAULT SNES SAVES"
    .byte $20, $02, $05, $03, $01, $00, $00  ; Slow LoROM, battery RAM, 32 KiB ROM, 8 KiB SRAM, NTSC
    .word 0, 0               ; Checksum complement and checksum filled after linking

.segment "VECTORS"
    .word 0, 0, Idle, Idle, Idle, Idle, 0, Idle   ; Native vectors
    .word 0, 0, Idle, 0, Idle, Idle, Reset, Idle   ; Emulation vectors
