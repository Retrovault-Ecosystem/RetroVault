# SPDX-License-Identifier: 0BSD
"""Original, self-starting ZX81 .p program. Requires the Zon X-81 sound card."""
from struct import pack, pack_into

from sega8 import Program


def make_program():
    p = Program()
    # Zon X-81 expansion. Tone A at 1,625,000 / 16 / 231 Hz.
    for reg, value in ((0, 231), (1, 0), (7, 62), (8, 12), (9, 0), (10, 0)):
        p.out(0xcf, reg)
        p.out(0x0f, value)
    for stage, bits in enumerate((0, 5, 3, 15)):
        p.emit(0x2a, 0x0c, 0x40, 0x23)   # HL = first character in display file
        for row in (0, 2):
            p.emit(0x1e, 12)
            p.label(f'rows{row}-{stage}')
            for col in (0, 1):
                p.emit(0x06, 16)
                p.label(f'cell{row+col}-{stage}')
                p.emit(0x36, 128 if bits & (1 << (row+col)) else 0, 0x23)
                p.relative(0x10, f'cell{row+col}-{stage}')
            p.emit(0x23, 0x1d)
            p.relative(0x20, f'rows{row}-{stage}')
        for edge, branch in (('release', 0x28), ('press', 0x20)):
            label = f'{edge}-{stage}'
            p.label(label)
            p.emit(1, 0xfe, 0xef, 0xed, 0x78, 0xe6, 1)  # key 0
            p.relative(branch, label)
    p.emit(0x18, 0xfe)

    def line(n, body):
        return pack('>H', n) + pack('<H', len(body)+1) + body + b'\x76'

    # Machine code lives in a REM at 16514. RAND USR VAL "16514" calls it.
    rem = line(1, b'\xea' + p.bytes())
    run = line(10, b'\xf9\xd4\xc5\x0b\x1d\x22\x21\x1d\x20\x0b')
    next_line = 0x407d + len(rem)
    display = b'\x76' + (bytes(32) + b'\x76') * 24
    start = next_line + len(run)
    end = start + len(display)
    header = bytearray(0x407d - 0x4009)
    for address, value in (
        (0x400a, 1), (0x400c, start), (0x400e, start+1), (0x4010, end),
        (0x4014, end+1), (0x4016, end+5), (0x401a, end+6), (0x401c, end+6),
        (0x401f, 0x405d), (0x4023, 1), (0x4025, 0xffff), (0x4029, next_line),
        (0x4034, 0xffff), (0x4039, 0x1821),
    ):
        pack_into('<H', header, address-0x4009, value)
    for address, value in ((0x4022, 2), (0x4027, 15), (0x4028, 55),
                           (0x4038, 0xbc), (0x403b, 0x40), (0x405c, 0x76)):
        header[address-0x4009] = value
    return bytes(header) + rem + run + display + b'\x80'
