# SPDX-License-Identifier: 0BSD
"""Build a self-contained LC8670 game. B advances the two-tone LCD marker."""

from pathlib import Path
import sys


def diagnostic():
    # The VMU game header and one four-bit icon start in the second block.
    image = bytearray(8 * 512)
    image[0:3] = b'\x21\x05\x00'       # JMPF $0500
    for vector in range(3, 0x50, 8):
        image[vector] = 0xb0           # RETI
    image[512:528] = b'RetroVault probe'
    image[528:560] = b'LCD and 500 Hz pulse'.ljust(32)
    image[560:576] = b'RV-LCD'.ljust(16, b'\0')
    image[576] = 1
    image[608:612] = bytes.fromhex('00f0ffff')
    image[640:1152] = (bytes([17] * 8 + [0] * 8) * 16 + bytes([0] * 8 + [17] * 8) * 16)
    # 600 kHz RC / 6. Counter 56, compare 156, 50% duty with a period of 200.
    program = bytearray.fromhex('23 0e 83 23 7f 00 23 1b 38 23 1a 9c 23 18 50')
    restart = 0x500 + len(program)
    for quadrants in ((1, 1, 0, 0), (0, 1, 0, 1), (1, 0, 1, 0), (0, 0, 1, 1)):
        for bank in range(2):
            program.extend((0x23, 0x25, bank))
            # Six bytes per scanline, four unused bytes after each pair.
            for y in range(16):
                for x in range(6):
                    row = (y // 2) * 16 + (y % 2) * 6
                    program.extend((0x23, 0x80 + row + x, 255 * quadrants[bank * 2 + x // 3]))
        for branch in (0x80, 0x90):
            # Active low P3 bit 5. Wait first for release, then a new press.
            program.extend((0x03, 0x4c, 0xe1, 0x20, branch, 0xfa))
    program.extend((0x21, restart >> 8, restart & 0xff))
    assert 0x500 + len(program) <= len(image)
    image[0x500:0x500 + len(program)] = program
    return bytes(image)


if __name__ == '__main__':
    with Path(sys.argv[1]).open('xb') as file:
        file.write(diagnostic())
