# SPDX-License-Identifier: 0BSD
"""One Vectrex calibration bar at four heights and a 440 Hz tone.

The first five bytes and the title block are part of the cartridge ABI.
The program uses the original machine's BIOS entry points. No system
image, game data or music is included.
"""


def cartridge() -> bytes:
    image = bytearray(b'g GCE 2026\x80\xfd\x0d\xf8\x48\x10\xc0RV TEST\x80\0')

    def call(address):
        image.extend((0xbd, address >> 8, address & 255))

    def pair(y, x):
        image.extend((0xcc, y & 255, x & 255))

    image.extend((0x7f, 0xc8, 0x80))                    # CLR button count
    loop = len(image)
    call(0xf192)                                      # Wait_Recal
    call(0xf1ba)                                      # Read_Btns
    image.extend((0x85, 2, 0x27, 3, 0x7c, 0xc8, 0x80))  # rising edge of button 2
    for reg, value in ((0, 213), (1, 0), (7, 0x3e), (8, 12), (9, 0), (10, 0)):
        pair(reg, value)
        call(0xf256)                                  # AY period 1,500,000 / (16 * 213)
    call(0xf2a9)                                      # full intensity
    for sweep in range(-3, 4):
        call(0xf354)                                  # Reset0Ref
        image.extend((0xb6, 0xc8, 0x80))               # LDA count
        image.extend([0x48] * 6)                      # ASLA x 6
        image.extend((0x8b, 96 + sweep, 0xc6, 196))   # ADDA #y, LDB #-60
        call(0xf2fc)                                  # Moveto_d_7F
        image.extend((0x7f, 0xc8, 0x23))              # one segment
        pair(0, 120)
        call(0xf3df)                                  # Draw_Line_d
    image.extend((0x7e, loop >> 8, loop & 255))        # JMP loop
    return bytes(image).ljust(8192, b'\xff')
