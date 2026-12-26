# SPDX-License-Identifier: 0BSD
"""Original GX4000 joystick, color, PSG tone and state diagnostic."""
from struct import pack

from sega8 import Program


def make_rom():
    p = Program()

    def port(addr, value):
        p.emit(0x01, 0, addr, 0x3e, value, 0xed, 0x79)  # BC, A, OUT (C),A

    def address(index):
        port(0xf4, index)
        port(0xf6, 0xc0)
        port(0xf6, 0)

    def sound(index, value):
        address(index)
        port(0xf4, value)
        port(0xf6, 0x80)
        port(0xf6, 0)

    p.emit(0xf3, 0x31, 0, 0x80)
    for reg, value in enumerate((63, 40, 46, 0x8e, 38, 0, 25, 30, 0, 7, 0, 0, 0x30, 0, 0, 0)):
        port(0xbc, reg)
        port(0xbd, value)
    port(0x7f, 0x89)  # Mode 1, keep the cartridge at zero.
    port(0xf7, 0x82)
    sound(2, 142)     # AY channel B, 1 MHz / (16 * 142)
    sound(3, 0)
    sound(7, 0x3d)
    sound(9, 12)
    address(14)
    port(0xf7, 0x92)
    port(0xf6, 0x49)  # Joystick on row 9, active low.
    for stage, color in enumerate((0x0b, 0x0c, 0x12, 0x15)):
        for pen in (*range(4), 16):
            port(0x7f, pen)
            port(0x7f, 0x40 | color)
        for state, branch in (('up', 0x28), ('down', 0x20)):
            label = f'{state}-{stage}'
            p.label(label)
            p.emit(0x01, 0, 0xf4, 0xed, 0x78, 0xe6, 0x10)
            p.relative(branch, label)
    p.emit(0x18, 0xfe)
    bank = p.bytes().ljust(16384, b'\xff')
    payload = b'AMS!cb00' + pack('<I', len(bank)) + bank
    return b'RIFF' + pack('<I', len(payload)) + payload
