; SPDX-License-Identifier: 0BSD
; A HuCard with a volatile red counter (II) and persistent green latch (I).
; The SuperGrafx variant also checks that the second RAM bank is independent.
.setcpu "huc6280"
.segment "CODE"
reset:
        sei
        csh
        cld
        lda #$ff
        tam #1
        lda #$f8
        tam #2
        lda #$f7
        tam #4
        ldx #$ff
        txs
.ifdef SGX
        lda #$f9
        tam #8
        stz $2010
        lda #$a5
        sta $6010
        cmp $6010
        bne failed
        lda $2010
        beq verified
failed: bra failed
verified:
.endif
        stz $2000                  ; last read
        stz $2001                  ; counter
        stz $0400                  ; 256 pixel clock
        st0 #5
        st1 #0
        st2 #0
        st0 #10
        st1 #2
        st2 #2
        st0 #11
        st1 #31
        st2 #4
        st0 #12
        st1 #2
        st2 #15
        st0 #13
        st1 #239
        st2 #0
        st0 #14
        st1 #4
        st2 #0
.ifdef ACTIVE_BACKGROUND
        ; Burst mode (both display layers disabled) is black on some VDCs.
        ; Point every background cell at tile zero and clear that tile.
        st0 #9
        st1 #0
        st2 #0
        st0 #7
        st1 #0
        st2 #0
        st0 #8
        st1 #0
        st2 #0
        st0 #0
        st1 #0
        st2 #0
        st0 #2
        ldx #4
        ldy #0
bat:    st1 #0
        st2 #0
        dey
        bne bat
        dex
        bne bat
        st0 #5
        st1 #$80
        st2 #0
.endif
        stz $0800                  ; PSG 0, stereo, 32 five-bit samples
        lda #$ff
        sta $0801
        sta $0805
        lda #254
        sta $0802
        stz $0803
        lda #$40
        sta $0804
        stz $0804
        ldx #0
wave:   lda samples,x
        sta $0806
        inx
        cpx #32
        bne wave
        lda #$9c
        sta $0804
        stz $1000
poll:   lda #3                     ; select first pad
        sta $1000
        nop
        nop
        stz $1000
        nop
        nop
        lda $1000
        eor #$ff
        and #3
        tax
        eor $2000
        stx $2000
        and $2000
        tax
        and #2
        beq check_i
        inc $2001
check_i:
        txa
        and #1
        beq paint
        lda $2001
        and #3
        sta $4008                  ; preserve the eight-byte BRAM header
paint:  lda $2001
        and #3
        tax
        lda red,x
        ldx $4008
        beq fresh
        ora #$c0
        ldx #1
fresh:  stz $0402
        stz $0403
        sta $0404
        stx $0405
        ldy #1
        stz $0402
        sty $0403
        sta $0404
        stx $0405
        ldy #0
delay:  dey
        bne delay
        jmp poll
red:    .byte $07,$17,$27,$3f
samples:
        .byte 16,19,22,24,27,29,30,31,31,31,30,29,27,24,22,19
        .byte 16,12,9,7,4,2,1,0,0,0,1,2,4,7,9,12
.segment "VECTORS"
        .word reset, reset, reset
