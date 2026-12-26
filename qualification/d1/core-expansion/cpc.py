# SPDX-License-Identifier: 0BSD
"""CPC 6128 snapshot of our original Amstrad input and PSG diagnostic."""
from struct import pack_into

from amstrad import make_rom


def snapshot() -> bytes:
    # The original Z80 program is position-independent. Start in the mid
    # bank, with a stack at 0x7ffe, disabled interrupts and mode one.
    image = bytearray(256 + 128 * 1024)
    image[:8] = b'MV - SNA'
    image[16] = 1
    pack_into('<HHB', image, 33, 0x7ffe, 0x8000, 1)
    image[64] = 0x89
    image[67:83] = bytes((63, 40, 46, 0x8e, 38, 0, 25, 30, 0, 7, 0, 0, 0x30, 0, 0, 0))
    image[89] = 0x82
    image[107:110] = bytes((128, 0, 2))
    bank = make_rom()[20:]
    # On a CPC pad B is fire 2. Read just that active-low input.
    scan = b'\xed\x78\xe6\x10'
    if len(bank) != 16384 or bank.count(scan) != 8:
        raise ValueError('Unexpected Amstrad program.')
    image[256+0x8000:256+0xc000] = bank.replace(scan, b'\xed\x78\xe6\x20')
    return bytes(image)
