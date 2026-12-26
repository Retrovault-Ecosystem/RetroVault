# SPDX-License-Identifier: 0BSD
"""Thomson MO5 joystick and 6-bit DAC test for a 16 KiB MEMO5."""
from struct import pack


def make_rom():
    code = bytearray.fromhex('1a 50 10 ce 9f 00')  # ORCC, LDS

    def store(addr, value):
        code.extend((0x86, value, 0xb7, addr >> 8, addr & 255))

    store(0xa7cf, 4)
    for pen in (7, 1, 2, 4):
        store(0xa7c0, pen << 1)  # Switch to the attribute plane.
        code.extend((0x8e, 0, 0, 0x86, pen * 17))
        # Equal foreground and background colors at every pixel.
        code.extend(bytes.fromhex('a7 80 8c 1f 40 26 f9'))
        code.extend((0x86, 0x10))
        for condition in (0x27, 0x26):
            # 1 MHz CPU, 1,134 cycles per half period. Button 1 is
            # an active-low input on bit 6 of the second PIA data port.
            # Invert all six DAC bits so the signal is centered at 31.5.
            code.extend(bytes.fromhex('b7 a7 cd 88 3f c6 df 5a 26 fd f6 a7 cd c5 40'))
            code.extend((condition, 0xef))
    code.extend((0x20, 0xfe))
    return bytes(code).ljust(16382, b'\xff') + pack('>H', 0xb000)
