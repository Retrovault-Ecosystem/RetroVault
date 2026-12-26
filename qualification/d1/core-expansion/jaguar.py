# SPDX-License-Identifier: 0BSD
"""Original 68000 diagnostic for a direct-entry Jaguar cartridge.

Read the first EEPROM word at cold start. B advances through the colors.
At red, A writes the marker. A fresh boot with that marker is cyan. Green
exists only in game memory, allowing a separate state restoration check.
"""
from struct import pack, pack_into


def make_rom():
    code = bytearray()

    def emit(*words):
        code.extend(pack('>' + 'H' * len(words), *words))

    def write(address, data, *, byte=False):
        emit(0x13fc if byte else 0x33fc, data, address >> 16, address & 0xffff)

    def read(address):
        emit(0x3039, address >> 16, address & 0xffff)

    def serial(opcode, data=''):
        write(0xf15001, 1, byte=True)
        for bit in '1' + opcode + ('110000' if opcode == '00' else '000000') + data:
            write(0xf14801, int(bit), byte=True)

    def color(value):
        write(0xf00058, value)

    def wait(button):
        write(0xf14000, 0x81fe if button == 'A' else 0x81fd)
        for branch in (0x6700, 0x6600):  # Wait for release, then press.
            start = len(code)
            read(0xf00006)               # Vertical counter bit 5, eight cycles per field.
            emit(0x0240, 32, 0xe148)     # ANDI.W #32,D0 / LSL.W #8,D0
            for port in (0xa14a, 0xa14e):
                emit(0x33c0, 0xf1, port)
            read(0xf14002)
            emit(0x0240, 2)
            emit(branch, (start - len(code) - 2) & 0xffff)

    emit(0x46fc, 0x2700)                 # Interrupts masked. Poll the pads.
    emit(0x23fc, 0, 0, 0, 0x4000)       # One STOP object in RAM.
    emit(0x23fc, 0, 4, 0, 0x4004)
    emit(0x23fc, 0x4000, 0, 0xf0, 0x20)
    write(0xf00028, 0x06c7)             # RGB16, background enabled, 4 clocks/pixel.
    write(0xf1a156, 0x15)
    write(0xf1a152, 8)
    serial('10')
    emit(0x7200)
    for _ in range(16):
        emit(0x4a79, 0xf1, 0x4800)      # Strobe serial clock before sampling data.
        read(0xf14000)
        emit(0x0240, 1, 0xd241, 0x8240)
    color(0xffff)
    emit(0x0c41, 0x5256, 0x6608)        # Skip cyan when the marker is absent.
    color(0x07ff)
    wait('B')
    color(0xf800)
    wait('A')
    serial('00')                         # Enable writes.
    serial('01', f'{0x5256:016b}')
    color(0xffc0)
    wait('B')
    color(0x003f)
    wait('B')
    color(0x07c0)
    wait('B')
    emit(0x60fe)
    rom = bytearray([0xff]) * 0x20000
    pack_into('>II', rom, 0x400, 0x04040404, 0x00802000)
    rom[0x2000:0x2000 + len(code)] = code
    return bytes(rom)
