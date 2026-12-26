# SPDX-License-Identifier: 0BSD
"""32 KiB Mega Duck diagnostic. B rotates the four grey markers.

No boot firmware, cartridge SRAM or borrowed data. A saved machine state
must also restore the volatile marker index, not only the last picture.
"""
from hashlib import sha256
from pathlib import Path
import sys


def cartridge():
    rom = bytearray(32768)
    for entry in (0, 0x100):
        rom[entry:entry+3] = bytes.fromhex('c3 50 01')
    pos, labels, fixups = 0x150, {}, []

    def emit(s):
        nonlocal pos
        data = bytes.fromhex(s)
        rom[pos:pos+len(data)] = data
        pos += len(data)

    def label(name):
        labels[name] = pos

    def jump(opcode, name):
        emit(opcode)
        fixups.append((pos, name))
        emit('00 00')

    def io(port, value):
        emit(f'3e {value:02x} e0 {port:02x}')

    emit('f3 31 fe ff af e0 10 e0 12 e0 13')  # DI, SP, LCD off, SCY/SCX
    emit('21 00 80')
    for pixel in range(4):
        lo, hi = (('ff' if pixel & bit else '00') for bit in (1, 2))
        emit(f'3e {lo} 22 3e {hi} 22 ' * 8)
    for y in (0, 9):
        emit(f'21 00 {0x98+y//8:02x}')  # 32 tiles per row
        if y:
            emit('2e 20')
        emit('06 09')
        label(f'row{y}')
        for x in range(2):
            emit(f'3e {x + 2 * bool(y):02x}' + ' 22' * 10)
        emit('11 0c 00 19 05')
        jump('c2', f'row{y}')
    # 4.194304 MHz / 32 / (2048 - 1750) = 439.84 Hz.
    for register, value in ((0x45, 0x80), (0x44, 0x77), (0x46, 0x11),
                            (0x20, 0), (0x22, 0x80), (0x21, 8),
                            (0x23, 0xd6), (0x24, 0x86), (0x1b, 0xe4),
                            (0x10, 0xd0), (0, 0x10)):
        io(register, value)
    emit('0e e4')                             # C stores the palette
    label('released')
    emit('f0 00 e6 02')
    jump('ca', 'released')
    label('pressed')
    emit('f0 00 e6 02')
    jump('c2', 'pressed')
    label('blank')
    emit('f0 18 fe 90')
    jump('da', 'blank')
    emit('79 0f 0f 4f e0 1b')                 # rotate one two-bit shade
    jump('c3', 'released')
    for offset, name in fixups:
        rom[offset:offset+2] = labels[name].to_bytes(2, 'little')
    return bytes(rom)


if __name__ == '__main__':
    data = cartridge()
    with Path(sys.argv[1]).open('xb') as target:
        target.write(data)
    print(sha256(data).hexdigest())

