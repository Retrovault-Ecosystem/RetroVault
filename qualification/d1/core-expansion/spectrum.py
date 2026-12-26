# SPDX-License-Identifier: 0BSD
"""48K ZX Spectrum diagnostic, directly in an uncompressed SNA.

Only display RAM, a small Z80 program and the snapshot's initial
registers. The joystick moves through four paper colours. There is
no battery. The display and tone must survive a state round trip.
"""
from sega8 import Program


def cartridge() -> bytes:
    p = Program()
    p.emit(0xf3, 0x11, 0, 0, 0x0e, 0)       # DI / DE = stage + held / C = beeper
    p.label('loop')
    p.emit(0x3e, 0xef, 0xdb, 0xfe)          # Cursor up maps to key 7
    p.emit(0x2f, 0xe6, 8)                   # active low, bit 3 of $EFFE
    p.emit(0x6f, 0xab, 0x5d, 0xa3)          # L=A / A^=E / E=L / A&=E
    p.relative(0x28, 'idle')
    p.emit(0x14, 0x7a, 0xe6, 3, 0x57)       # D = (D+1)&3
    p.emit(0xd5, 0xc5, 0x5f, 0x16, 0)       # push DE,BC / DE = index
    p.emit(0x21, 0, 0x81, 0x19, 0x7e)       # load attribute from table
    p.emit(0x21, 0, 0x58, 0x77)             # first paper cell
    p.emit(0x11, 1, 0x58, 0x01, 0xff, 2)    # spread to all 768 attributes
    p.emit(0xed, 0xb0, 0xc1, 0xd1)
    p.label('idle')
    p.emit(0x79, 0xee, 16, 0x4f, 0xd3, 0xfe)
    # Approx. 3975 T-states per edge at the PAL clock.
    for count in (255, 43):
        p.emit(0x06, count, 0x10, 0xfe)
    p.relative(0x18, 'loop')
    image = bytearray(27 + 49152)
    image[23:26] = b'\xfc\xff\x01'             # stack and IM 1
    mem = memoryview(image)[27:]
    code = p.bytes()
    mem[0x4000:0x4000 + len(code)] = code
    mem[0x1800:0x1b00] = b'\x78' * 768
    mem[0x4100:0x4104] = bytes((0x78, 0x60, 0x48, 0x40))
    mem[0xbffc:0xbffe] = b'\x00\x80'           # PC restored from stack
    return bytes(image)
