# SPDX-License-Identifier: 0BSD
"""Videoton TV-Computer cartridge for the rear expansion slot."""
from sega8 import Program


def make_cartridge():
    p = Program()
    p.emit(0xf3, 0x31, 0xff, 0x7f)
    p.out(0x03, 8)        # External joystick in row 8, fire on bit 3.
    p.out(0x04, 0x44)
    p.out(0x05, 0x1e)     # 3.125 MHz / 16 / (4096 - 0xe44) = 440 Hz.
    p.out(0x06, 32)       # Two palette entries and volume 8.
    for stage, color in enumerate((0x55, 0x44, 0x50, 0x41)):
        p.out(0x00, color << 1)
        p.out(0x60, color)
        p.out(0x61, color)
        for edge, branch in (('release', 0x28), ('press', 0x20)):
            label = f'{edge}-{stage}'
            p.label(label)
            p.emit(0xdb, 0x58, 0xe6, 8)
            p.relative(branch, label)
    p.emit(0x18, 0xfe)
    return (b'MOPS' + p.bytes()).ljust(16384, b'\xff')
