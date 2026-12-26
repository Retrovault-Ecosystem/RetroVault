# SPDX-License-Identifier: 0BSD
# V30MZ, flat binary at F000:0000. The counter lives in BL, its battery
# checkpoint in the first byte of cartridge SRAM. B advances and A records.
.code16
.intel_syntax noprefix
    cli
    cld
    xor ax,ax
    mov ds,ax
    mov ss,ax
    mov sp,0x1ff0
    mov es,ax
    out 0,al
    out 1,al
    out 0xc1,al
.ifdef COLOR
    mov al,0x80
    out 0x60,al
.else
    out 0x60,al
.endif
    mov al,1
    out 0x14,al
    # One 32-sample square wave at 3072000 / 32 / 218 Hz
    xor al,al
    out 0x90,al
.ifdef SET_OUTPUT
    # Enable the headphone outputs and speaker on machines that
    # power up muted. Leave the original diagnostic reproducible.
    mov al,0x0f
    out 0x91,al
.endif
    mov di,0x400
    mov cx,8
    mov al,0x33
    rep stosb
    mov cx,8
    mov al,0xcc
    rep stosb
    mov al,0x10
    out 0x8f,al
    mov al,0x26
    out 0x80,al
    mov al,7
    out 0x81,al
    mov al,0x99
    out 0x88,al
    mov al,1
    out 0x90,al
    mov ax,0x1000
    mov es,ax
    xor bx,bx
poll:
    mov al,0x40
    out 0xb5,al
    nop
    nop
    in al,0xb5
    mov ah,al
    xor al,bh
    mov bh,ah
    and al,ah
    test al,8
    jz commit
    inc bl
    and bl,3
commit:
    test al,4
    jz color
    mov byte ptr es:[0],bl
color:
    mov al,bl
    cmp byte ptr es:[0],1
    jne step
    add al,4
step:
    shl al,1
    inc al
.ifdef COLOR
    # Red encodes the state, with blue as a constant reference channel.
    mov ah,al
    mov al,15
    mov word ptr [0xfe00],ax
.else
    xor al,15
    out 0x1c,al
.endif
    mov cx,200
delay:
    loop delay
    jmp poll
.org 0xfff0,0xff
    ljmp 0xf000,0
    .byte 0,0
.ifdef COLOR
    .byte 1
.else
    .byte 0
.endif
    .byte 0,0,0,1,0,0,0,0
