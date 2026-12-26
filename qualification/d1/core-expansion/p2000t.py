# SPDX-License-Identifier: 0BSD
"""One read-only P2000T BASIC cassette record with a Z80 beeper exercise."""

from struct import pack

from sega8 import Program


def cassette():
    p = Program()
    p.emit(0xf3, 0x31, 0x00, 0xc0)              # DI, stack in main RAM
    p.out(0x10, 0)
    p.out(0x30, 0)
    # Fill the 24 teletext lines with spaces. Column two adopts the
    # foreground as background. The first cell selects the foreground.
    p.emit(0x21, 0, 0x50, 0x11, 1, 0x50, 0x36, 32, 0x01, 0x7f, 7, 0xed, 0xb0)
    for y in range(24):
        p.emit(0x21, *pack('<H', 0x5001 + 80*y), 0x36, 0x1d)
    p.emit(0x0e, 0, 0x16, 0, 0x1e, 2)         # C=phase, D=beeper, E=Space
    p.label('tick')
    p.emit(0x7a, 0xee, 1, 0x57, 0xd3, 0x50)
    p.emit(0xdb, 2, 0xe6, 2, 0xbb)
    p.relative(0x28, 'paint')
    p.emit(0x5f, 0xb7)
    p.relative(0x20, 'paint')
    p.emit(0x0c, 0x79, 0xe6, 3, 0x4f)
    p.label('paint')
    p.emit(0x79, 0x3c)
    for y in range(24):
        p.emit(0x32, *pack('<H', 0x5000 + 80*y))
    # 2.5 MHz, alternating every 2,838 cycles outside key transitions.
    p.emit(0x06, 188)
    p.label('delay')
    p.relative(0x10, 'delay')
    p.relative(0x18, 'tick')
    # A tokenized DEFUSR with an absolute entry, then one USR call.
    line = b'\xa3\xb5\xca&H6600:R\xca\xb5(0)\x00'
    load = 0x6547
    basic = pack('<HH', load + len(line) + 4, 10) + line + bytes(2)
    code = basic.ljust(0x6600-load, b'\0') + p.bytes()
    length = len(code)
    header = pack('<HHH8s5sH10sB', load, length, length, b'RVBEEPER', b'BASBN', length, bytes(10), 1)
    return bytes(48) + header + bytes(176) + code.ljust(1024, b'\0')


if __name__ == '__main__':
    import sys
    with open(sys.argv[1], 'xb') as stream:
        stream.write(cassette())

