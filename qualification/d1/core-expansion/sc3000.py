# SPDX-License-Identifier: 0BSD
"""SC-3000 cartridge. Set up the PPI explicitly before polling joysticks."""
from struct import pack

from sg1000 import make_rom as base
from sega8 import RESET, HEADER


def make_rom():
    image = bytearray(base())
    # Both machines use a TMS9918 display and SN76489 tone generator.
    # Route SC-3000 keyboard row 7 (joysticks) to the two input ports.
    start = b'\xf3\x3e\x92\xd3\xdf\x3e\x07\xd3\xde'
    start += b'\xc3' + pack('<H', RESET)
    image[:len(start)] = start
    image[HEADER+10:HEADER+12] = pack('<H', sum(image[:HEADER]) & 65535)
    return bytes(image)
