# SPDX-License-Identifier: 0BSD
"""SG-1000 input, display, PSG and state diagnostic. No system ROM needed."""
from struct import pack

from sega8 import Program, HEADER, RESET


def make_rom():
    p = Program()
    p.emit(0xF3, 0x31, 0xFF, 0xC3)          # DI / stack in 1 KiB of RAM
    # Graphics I. No visible tiles or sprites. The backdrop is the marker.
    for n, value in enumerate((0, 0x80, 6, 0x80, 0, 0x36, 0, 15)):
        p.vdp_command(0x8000 | n << 8 | value)
    p.vdp_command(0x4000)
    p.emit(0x11, 0, 0x40)                   # Clear all 16 KiB of VRAM
    p.label('clear')
    p.emit(0xAF, 0xD3, 0xBE, 0x1B, 0x7A, 0xB3)
    p.relative(0x20, 'clear')
    p.vdp_command(0x5B00)
    p.out(0xBE, 0xD0)
    p.vdp_command(0x81C0)
    for data in (0x9F, 0xBF, 0xDF, 0xFF, 0x8E, 0x0F, 0x94):
        p.out(0x7F, data)                   # 3.58 MHz / (32 * 254)
    p.emit(0x11, 0, 0)                      # D = prior input, E = index
    p.label('edge')
    p.emit(0xDB, 0xBF, 0xE6, 0x80)
    p.relative(0x28, 'edge')
    p.emit(0xDB, 0xDC, 0x2F, 0xE6, 0x10, 0x4F)
    p.emit(0x7A, 0x2F, 0xA1, 0x51)          # Rising edge of button 1
    p.relative(0x28, 'edge')
    p.emit(0x1C, 0x7B, 0xE6, 3, 0x5F, 0x4F, 0x06, 0)
    p.absolute(0x21, 'colors')
    p.emit(0x09, 0x7E, 0xD3, 0xBF)
    p.out(0xBF, 0x87)
    p.relative(0x18, 'edge')
    p.label('colors')
    p.emit(15, 2, 4, 1)                     # White, green, blue, black
    rom = bytearray(b'\xff' * 32768)
    rom[:3] = b'\xc3' + pack('<H', RESET)
    rom[0x66:0x68] = b'\xed\x45'
    code = p.bytes()
    rom[RESET:RESET+len(code)] = code
    checksum = sum(rom[:HEADER]) & 0xFFFF
    rom[HEADER:] = b'TMR SEGA\0\0' + pack('<H', checksum) + b'\0\0\0\x3c'
    return bytes(rom)
