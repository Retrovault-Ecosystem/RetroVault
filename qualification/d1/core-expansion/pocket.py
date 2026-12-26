# SPDX-License-Identifier: 0BSD
"""Original TLCS-900/H diagnostic for Neo Geo Pocket and Pocket Color.

The first control advances the volatile display. The second commits a
marker to the last cartridge page. The marker has a different visual
effect on boot from either the volatile state or the commit screen.
"""
from struct import pack

BASE = 0x200000
SAVE = 0xff00
ENTRY = 0x100


def make_rom(*, color: bool, byte_program: bool = False) -> bytes:
    """Use the small HLE cartridge or the 4-Mbit flash command sequence."""
    rom = bytearray(524288 if byte_program else 65536)
    if byte_program:
        # RACE requires the fixed 19-byte file identification at offset 9.
        rom[0:28] = b'RV 0BSD  ' + b' BY SNK CORPORATION'
        rom[-256:] = b'\xff' * 256
    else:
        rom[0:28] = b'RETROVAULT 0BSD DIAGNOSTIC'.ljust(28)
    save = len(rom) - 256 if byte_program else SAVE
    rom[28:48] = pack('<IHBB12s', BASE + ENTRY, 0x7256, 1, 16 if color else 0, b'RV POCKET')
    code = bytearray()

    def addr(address):
        return (b'\xf1' + pack('<H', address) if address < 65536
                else b'\xf2' + address.to_bytes(3, 'little'))

    def put(address, value):
        if address < 256:
            code.extend((8, address, value))
        else:
            code.extend(addr(address) + bytes((0, value)))

    def test(address, bit):
        code.extend(addr(address) + bytes((0xc8 | bit,)))

    def wait(bit, pressed):
        pos = len(code)
        test(0x6f82, bit)
        code.extend((0x66 if pressed else 0x6e, 254+pos-len(code)))

    def button(bit):
        wait(bit, True)
        wait(bit, False)

    def display(index):
        put(0x8118, 0x80 | index)

    put(0x8000, 0)                            # Poll inputs without interrupts.
    put(0xb9, 0xaa)                            # Main CPU drives the PSG.
    put(0xb8, 0x55)
    for value in (0x8a, 0x0d, 0x95):           # 3072000 / (32 * 218) Hz
        put(0xa1, value)
    put(0xa0, 0x95)
    if color or byte_program:
        palette = ((0xfff, 0xf00, 0x000, 0x00f, 0x000, 0x0f0, 0xff0, 0xf0f) if color
                   else (0xfff, 0xddd, 0xbbb, 0x999, 0x777, 0x555, 0x333, 0x111))
        for i, rgb in enumerate(palette):
            put(0x83e0 + 2*i, rgb & 255)
            put(0x83e1 + 2*i, rgb >> 8)
    display(0)
    test(BASE + save, 0)
    code.extend((0x6e if byte_program else 0x66, 5))  # Skip if blank.
    display(6)
    button(4)
    display(1)
    button(5)
    for pos, octet in enumerate(b'\x00RV\xfe' if byte_program else b'\x01RV\xfe'):
        put(0x205555, 0xaa)
        if byte_program:
            put(0x202aaa, 0x55)
            put(0x205555, 0xa0)
        put(BASE + save + pos, octet)
    display(3)
    button(4)
    display(5)
    button(4)
    display(7)
    code.extend((0x68, 0xfe))                  # Idle, preserve tone and display.
    rom[ENTRY:ENTRY+len(code)] = code
    return bytes(rom)
