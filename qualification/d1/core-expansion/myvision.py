# SPDX-License-Identifier: 0BSD
"""Standalone Nichibutsu My Vision keypad and state check for the Z80.

Pressing 1 advances a TMS9918 backdrop. A state at blue must restore the
internal index too, so pressing 1 after the restore advances it to black.
"""
from hashlib import sha256
from pathlib import Path
from struct import pack
import sys

from sega8 import Program, RESET


def make_rom():
    p = Program()

    def vdp(word):
        for value in (word & 255, word >> 8):
            p.emit(0x3E, value, 0x32, 2, 0xE0)

    p.emit(0xF3, 0x31, 0xFF, 0xA7)        # DI and stack in console RAM
    for reg, value in enumerate((0, 0x80, 6, 0x80, 0, 0x36, 0, 15)):
        vdp(0x8000 | reg << 8 | value)
    vdp(0x4000)
    p.emit(0x11, 0, 0x40)
    p.label('clear')
    p.emit(0xAF, 0x32, 0, 0xE0, 0x1B, 0x7A, 0xB3)
    p.relative(0x20, 'clear')
    vdp(0x5B00)
    p.emit(0x3E, 0xD0, 0x32, 0, 0xE0)   # terminate sprite list
    vdp(0x81C0)
    # AY channel A at 170673 / (2 * 194) Hz. B output, A input.
    for register, value in ((0, 194), (1, 0), (7, 0xBE), (8, 12),
                            (9, 0), (10, 0), (15, 0x7F)):
        p.out(0, register)
        p.out(1, value)
    p.out(0, 14)
    p.emit(0x11, 0, 0)
    p.label('edge')
    p.emit(0x3A, 2, 0xE0, 0xE6, 0x80)     # frame boundary
    p.relative(0x28, 'edge')
    p.emit(0xDB, 2, 0x2F, 0xE6, 0x80, 0x4F)
    p.emit(0x7A, 0x2F, 0xA1, 0x51)
    p.relative(0x28, 'edge')
    p.emit(0x1C, 0x7B, 0xE6, 3, 0x5F, 0x4F, 0x06, 0)
    p.absolute(0x21, 'colors')
    p.emit(0x09, 0x7E, 0x32, 2, 0xE0, 0x3E, 0x87, 0x32, 2, 0xE0)
    p.relative(0x18, 'edge')
    p.label('colors')
    p.emit(15, 2, 4, 1)
    rom = bytearray(b'\xff' * 0x6000)
    rom[:3] = b'\xc3' + pack('<H', RESET)
    image = p.bytes()
    rom[RESET:RESET + len(image)] = image
    return bytes(rom)


if __name__ == '__main__':
    data = make_rom()
    with Path(sys.argv[1]).open('xb') as target:
        target.write(data)
    print(sha256(data).hexdigest())

