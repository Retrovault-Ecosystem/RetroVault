; SPDX-License-Identifier: 0BSD
; Self-starting PET 4032 PRG at $0401. A graphics-keyboard Space
; press advances the upper two markers. CB2 carries a continuous tone.
.setcpu "6502"
.segment "CODE"
        .word $0401
        .word last
        .word 10
        .byte $9e, "1037", 0
last:   .word 0
start:  sei
        cld
        lda #16
        sta $e84b
        lda #140
        sta $e848
        lda #$0f
        sta $e84a
        lda $e810
        and #$f0
        ora #9
        sta $e810
        ldy #0
paint:  ldx #0
clear:  lda #$20
        sta $8000,x
        sta $8100,x
        sta $8200,x
        sta $82e8,x
        inx
        bne clear
        ldx #0
mark:   lda left,y
        sta $80a8,x
        sta $80d0,x
        sta $80f8,x
        sta $8120,x
        sta $8148,x
        sta $8170,x
        lda right,y
        sta $80b4,x
        sta $80dc,x
        sta $8104,x
        sta $812c,x
        sta $8154,x
        sta $817c,x
        lda #$a0
        sta $8238,x
        sta $8260,x
        sta $8288,x
        sta $82b0,x
        sta $82d8,x
        sta $8300,x
        inx
        cpx #12
        bne mark
released:
        lda $e812
        and #4
        beq released
pressed:
        lda $e812
        and #4
        bne pressed
        iny
        cpy #4
        bne advance
        ldy #0
advance:
        jmp paint
left:   .byte $20, $a0, $20, $a0
right:  .byte $20, $20, $a0, $a0
