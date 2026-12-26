# SPDX-License-Identifier: 0BSD
"""A tiny original V810 diagnostic for the flat monochrome Virtual Boy display path."""
from hashlib import sha256
from pathlib import Path
from struct import pack
import sys


def cartridge():
    code = bytearray()
    labels = {}
    branches = []

    def ins(op, src, dst=0, imm=None):
        code.extend(pack('<H', op << 10 | dst << 5 | src))
        if imm is not None:
            code.extend(pack('<H', imm & 0xffff))

    def number(reg, n):
        ins(0x2c, 0, reg, n)  # ORI

    def branch(cond, target):
        branches.append((len(code), cond, target))
        code.extend(b'\0\0')

    def emit(reg, offset, val):
        number(10, val)
        ins(0x34, reg, 10, offset)  # ST.B

    ins(0x2f, 0, 2, 0x0100)    # VSU
    ins(0x2f, 0, 3, 0x0200)    # input
    ins(0x2f, 0, 4, 0x0600)    # battery-backed RAM
    ins(0x2f, 0, 5, 6)         # VIP registers use signed displacements
    number(6, 0)               # next left framebuffer address
    ins(0x2f, 0, 7, 1)         # next right framebuffer address
    number(8, 0x3000)
    number(9, 0x5555)
    labels['fill'] = len(code)
    for address in (6, 7):
        ins(0x35, address, 9, 0)   # ST.H
        ins(0x11, 2, address)      # ADD +2
    ins(0x11, 31, 8)              # ADD -1
    branch(10, 'fill')
    number(10, 2)
    ins(0x35, 5, 10, -0x1fde)     # DPCTRL, enable display, keep framebuffer 0
    for x in range(32):
        emit(2, x * 4, 14 if x < 16 else 49)
    for offset, value in ((4, 0xcc), (8, 0x9d), (12, 6), (16, 0xd0), (0, 0x80)):
        emit(2, 0x400 + offset, value)  # 5 MHz / (355 * 32)
    number(8, 0)                    # last button sample
    number(9, 0)                    # volatile count
    labels['poll'] = len(code)
    emit(3, 0x28, 0x84)
    number(11, 0x1800)
    labels['settle'] = len(code)
    ins(0x11, 31, 11)
    branch(10, 'settle')
    ins(0x30, 3, 12, 0x10)          # SDLR
    ins(0x00, 12, 13)                # MOV
    ins(0x0e, 8, 13)                 # XOR with old sample
    ins(0x0d, 12, 13)                # AND with current sample
    ins(0x00, 12, 8)
    ins(0x2d, 13, 10, 8)             # B
    branch(2, 'check_a')
    ins(0x11, 1, 9)
    ins(0x2d, 9, 9, 3)
    labels['check_a'] = len(code)
    ins(0x2d, 13, 10, 4)             # A
    branch(2, 'draw')
    ins(0x34, 4, 9, 0)
    labels['draw'] = len(code)
    ins(0x30, 4, 10, 0)
    ins(0x2d, 10, 10, 1)
    ins(0x14, 2, 10)
    ins(0x01, 9, 10)                 # saved * 4 + counter
    ins(0x01, 1, 10)                 # ROM base in r1
    ins(0x30, 10, 10, 0x800)
    ins(0x35, 5, 10, -0x1fdc)        # LED intensity A
    branch(5, 'poll')

    for pos, cond, target in branches:
        displacement = labels[target] - pos
        if displacement % 2 or not -256 <= displacement <= 254:
            raise ValueError('Bad branch')
        code[pos:pos + 2] = pack('<H', 0x8000 | cond << 9 | displacement & 511)
    if len(code) >= 0x800:
        raise ValueError('Code overlaps brightness table')
    code.extend(bytes(0x800 - len(code)))
    code.extend(bytes((1, 4, 10, 19, 34, 56, 85, 122)))
    code.extend(bytes(0xffe0 - len(code)))
    code.extend(b'RV DISPLAY'.ljust(16))
    ins(0x2f, 0, 1, 0x0700)         # reset at 0xfffffff0
    ins(0x06, 1)                    # JMP [r1]
    return bytes(code).ljust(65536, b'\0')


if __name__ == '__main__':
    dest = Path(sys.argv[1])
    dest.mkdir(mode=0o700)
    content = cartridge()
    if len(content) != 65536 or content[-16:-10] != b'\x20\xbc\x00\x07\x01\x18':
        raise ValueError('Invalid size or reset vector')
    (dest / 'rv-check.vb').write_bytes(content)
    print('vb', sha256(content).hexdigest())
