// SPDX-License-Identifier: 0BSD
// ATmega32u4. Upper quadrants encode the live count. Lower left is on.
// Lower right means the last count written to EEPROM was one.
.text
    cli
    ldi r16,10
    out 62,r16
    ldi r16,255
    out 61,r16
    ldi r16,7
    out 4,r16
    ldi r16,192
    out 7,r16
    ldi r16,208
    out 10,r16
    ldi r16,128
    out 11,r16
    ldi r16,80
    out 44,r16
    // Horizontal addressing, no mirroring, max contrast.
    ldi r16,32
    rcall .Lspi
    ldi r16,0
    rcall .Lspi
    ldi r16,161
    rcall .Lspi
    ldi r16,200
    rcall .Lspi
    ldi r16,129
    rcall .Lspi
    ldi r16,255
    rcall .Lspi
    ldi r16,175
    rcall .Lspi
    sbi 11,4
    ldi r16,0
    out 33,r16
    out 34,r16
    sbi 31,0
    in r18,32
    ldi r17,0
    ldi r19,0
    ldi r20,64
    rcall .Lpaint
.Lpoll:
    // B at PB4 and A at PE6, active low. One edge per press.
    sbic 3,4
    rjmp .Lup
    sbrc r19,0
    rjmp .Lcommit
    ori r19,1
    inc r17
    andi r17,3
    rcall .Lpaint
    rjmp .Lcommit
.Lup:
    andi r19,254
.Lcommit:
    sbic 12,6
    rjmp .Lrelease
    sbrc r19,1
    rjmp .Ltone
    ori r19,2
    mov r18,r17
    out 32,r18
    sbi 31,2
    sbi 31,1
    rcall .Lpaint
    rjmp .Ltone
.Lrelease:
    andi r19,253
.Ltone:
    out 8,r20
    ldi r16,192
    eor r20,r16
    ldi r24,186
    ldi r25,17
.Lwait:
    sbiw r24,1
    brne .Lwait
    rjmp .Lpoll
.Lpaint:
    ldi r21,8
.Lrow:
    ldi r22,128
.Lcolumn:
    ldi r16,0
    cpi r21,5
    brlo .Lbottom
    cpi r22,65
    brlo .Lright
    sbrc r17,0
    ldi r16,255
    rjmp .Ldraw
.Lright:
    sbrc r17,1
    ldi r16,255
    rjmp .Ldraw
.Lbottom:
    cpi r22,65
    brsh .Llit
    cpi r18,1
    brne .Ldraw
.Llit:
    ldi r16,255
.Ldraw:
    rcall .Lspi
    dec r22
    brne .Lcolumn
    dec r21
    brne .Lrow
    ret
.Lspi:
    out 46,r16
.Lbusy:
    in r23,45
    sbrs r23,7
    rjmp .Lbusy
    in r23,46
    ret
