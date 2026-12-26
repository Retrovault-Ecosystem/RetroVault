# SPDX-License-Identifier: 0BSD
"""Self-contained MSX cartridge for checking video, PSG, input and state."""

from sega8 import Program


def make_rom(*, second=False):
    p = Program()
    p.emit(0xf3, 0x31, 0x00, 0xf0)        # Disable interrupts, own stack.

    def vdp(reg, value):
        p.out(0x99, value)
        p.out(0x99, 128 | reg)

    def ay(reg, value):
        p.out(0xa0, reg)
        p.out(0xa1, value)

    vdp(0, 0)
    vdp(1, 0x80)
    if second:
        # Program two distinctive colors using the V9938 palette port.
        for idx, rg, green in ((2, 0x00, 7), (4, 0x07, 0), (15, 0x77, 7)):
            vdp(16, idx)
            p.out(0x9a, rg)
            p.out(0x9a, green)
    ay(7, 0xbe)                            # Tone A, joystick A input, B output
    ay(0, 254)                             # 1.79 MHz / 16 / 254
    ay(1, 0)
    ay(8, 12)
    ay(9, 0)
    ay(10, 0)
    ay(15, 0x0f)
    p.out(0xa0, 14)
    for stage, color in enumerate((15, 2, 4, 1)):
        vdp(7, color)
        for edge, condition in (('release', 0x28), ('press', 0x20)):
            label = f'{stage}-{edge}'
            p.label(label)
            p.emit(0xdb, 0xa2, 0xe6, 0x20)  # Active-low joystick button 2
            p.relative(condition, label)
    p.emit(0x18, 0xfe)
    header = b'AB\x10\x40' + bytes(12)
    return (header + p.bytes()).ljust(16384, b'\xff')
