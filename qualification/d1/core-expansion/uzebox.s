// SPDX-License-Identifier: 0BSD
// ATmega644P diagnostic. Port B is sync, C is RGB332, A is a serial pad.
.text
    cli
    clr  r1
    ldi  r16, 0xff
    out  7, r16
    ldi  r16, 1
    sts  0xb1, r16
    out  4, r16
    ldi  r16, 12
    out  1, r16
    ldi  r22, 0x70
    ldi  r23, 18
    clr  r17
    clr  r19
    ldi  r18, 0xff
    out  33, r1
    out  34, r1
    ldi  r16, 1
    out  31, r16
    in   r16, 32
    cpi  r16, 1
    brne .Lframe
    ldi  r18, 0xf8
.Lframe:
    ldi  r16, 4
    out  2, r16
    out  2, r1
    in   r16, 0
    andi r16, 1
    ldi  r21, 8
    ldi  r20, 8
.Lpad:
    out  2, r21
    out  2, r1
    dec  r20
    brne .Lpad
    in   r20, 0
    andi r20, 1
    lsl  r20
    or   r16, r20
    com  r16
    andi r16, 3
    com  r17
    and  r17, r16
    mov  r20, r17
    mov  r17, r16
    cpi  r19, 1
    breq .Lcommit
    sbrs r20, 0
    rjmp .Lrender
    inc  r19
    ldi  r18, 0xc0
    cpi  r19, 1
    breq .Lrender
    ldi  r18, 0x38
    cpi  r19, 3
    breq .Lrender
    ldi  r18, 0xc7
    rjmp .Lrender
.Lcommit:
    sbrs r20, 1
    rjmp .Lrender
    ldi  r16, 1
    out  32, r16
    ldi  r16, 4
    out  31, r16
    ldi  r16, 2
    out  31, r16
    ldi  r18, 0x07
    inc  r19
.Lrender:
    out  8, r18
    ldi  r16, 1
    out  5, r16
    out  5, r1
    ldi  r24, 227
.Lhalf:
    nop
    dec  r24
    brne .Lhalf
    out  5, r16
    out  5, r1
    ldi  r24, 6
    ldi  r25, 1
.Lline:
    sts  0xb3, r22
    dec  r23
    brne .Ltone
    com  r22
    ldi  r23, 18
.Ltone:
    ldi  r26, 0xc4
    ldi  r27, 1
.Ldelay:
    sbiw r26, 1
    brne .Ldelay
    out  5, r16
    out  5, r1
    sbiw r24, 1
    brne .Lline
    rjmp .Lframe
