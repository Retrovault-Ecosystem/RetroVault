; SPDX-License-Identifier: 0BSD
; 16-bit DOS .COM file for the emulated machine. No disk I/O.
; One sustained PC-speaker tone. Virtual Control cycles VGA palette entry 0.
        bits 16
        org 100h
        mov ax, 13h
        int 10h
        mov al, 0b6h
        out 43h, al
        mov ax, 2712
        out 42h, al
        mov al, ah
        out 42h, al
        in al, 61h
        or al, 3
        out 61h, al
again:  mov si, palette
        mov cx, 4
tint:   mov dx, 3c8h
        xor al, al
        out dx, al
        inc dx
        lodsb
        out dx, al
        lodsb
        out dx, al
        lodsb
        out dx, al
down:   call key
        jz down
up:     call key
        jnz up
        loop tint
        jmp again
key:    sti
        hlt
        mov ah, 2
        int 16h
        test al, 4
        ret
palette db 63,63,63, 63,0,0, 0,63,0, 0,0,63
