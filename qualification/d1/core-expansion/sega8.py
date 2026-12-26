# SPDX-License-Identifier: 0BSD
"""Original Sega mapper diagnostic for Master System and Game Gear.

0BSD. Uses the existing RetroVault Z80 tile and tone generator. Button 1
advances an unsaved counter. Button 2 commits its value to cartridge RAM.
"""

from struct import pack


RESET = 0x0100
HEADER = 0x7FF0
ROM_SIZE = 0x10000   # More than 48 KiB selects the standard Sega mapper.


class Program:
    def __init__(self):
        self.code = bytearray()
        self.labels = {}
        self.fixups = []

    def emit(self, *octets):
        self.code.extend(octets)

    def label(self, name):
        if name in self.labels:
            raise ValueError(f"Repeated symbol {name}")
        self.labels[name] = len(self.code)

    def absolute(self, opcode, label):
        self.fixups.append((len(self.code) + 1, label, False))
        self.emit(opcode, 0, 0)

    def relative(self, opcode, label):
        self.fixups.append((len(self.code) + 1, label, True))
        self.emit(opcode, 0)

    def out(self, port, value):
        self.emit(0x3E, value, 0xD3, port)       # LD A,value / OUT (port),A

    def vdp_command(self, word):
        self.out(0xBF, word & 0xFF)
        self.out(0xBF, word >> 8)

    def write_data(self, loop):
        self.label(loop)
        self.emit(0x7E, 0xD3, 0xBE, 0x23)       # LD A,(HL) / OUT ($BE),A / INC HL
        self.relative(0x10, loop)                # DJNZ

    def bytes(self):
        for offset, name, relative in self.fixups:
            target = self.labels[name]
            if relative:
                displacement = target - offset - 1
                if not -128 <= displacement <= 127:
                    raise ValueError(f"Out-of-range JR to {name}")
                self.code[offset] = displacement & 0xFF
            else:
                self.code[offset:offset + 2] = pack('<H', RESET + target)
        return bytes(self.code)


def color_bytes(sms, gear):
    if gear:
        r, g, b = ((sms >> shift & 3) * 5 for shift in (0, 2, 4))
        return (r | g << 4, b)
    return (sms,)


def game(gear):
    p = Program()
    p.emit(0xF3, 0xED, 0x56, 0x31, 0xF0, 0xDF)       # DI / IM 1 / LD SP,$DFF0
    p.out(0x3E, 0xAB)                                 # Map cartridge, RAM and I/O.
    p.out(0x3F, 0xFF)                                 # Controller pins treated as inputs.
    if gear:
        p.out(0x06, 0xFF)                              # PSG stereo, both channels.
    p.emit(0xDB, 0xBF)                                # IN A,($BF), reset VDP write latch.

    # Mode 4, 192 lines. Names at $3800, sprites at $3F00, scroll zero.
    # On the 315-5124, R2 bit 0 gates the name table's A10. Keep it
    # high so rows 16..23 do not alias rows 0..7. GG forces A10 on.
    registers = (0x04, 0, 0x0E if gear else 0x0F, 0xFF, 0xFF, 0x7E, 4, 0, 0, 0, 0xFF)
    for number, value in enumerate(registers):
        p.vdp_command(((0x80 | number) << 8) | value)

    p.vdp_command(0xC000)                             # CRAM palette 0.
    for color in (0, 0x03, 0x0C, 0x30, 0x0F):
        for octet in color_bytes(color, gear):
            p.out(0xBE, octet)

    p.vdp_command(0x4000)                             # VRAM patterns, offset 0.
    p.absolute(0x21, 'patterns')                      # LD HL,patterns
    p.emit(0x06, 160)                                 # LD B,5 tiles x 32 bytes
    p.write_data('patterns_write')

    p.vdp_command(0x7800)                             # VRAM names, offset $3800.
    p.absolute(0x21, 'names')                         # LD HL,names
    p.emit(0x16, 7)                                   # LD D,7 (1792 bytes / 256)
    p.label('name_page')
    p.emit(0x06, 0)                                   # LD B,0; DJNZ loops 256 times.
    p.write_data('names_write')
    p.emit(0x15)                                      # DEC D
    p.relative(0x20, 'name_page')                     # JR NZ,name_page

    p.vdp_command(0x7F00)                             # First sprite Y $D0 ends sprite list.
    p.out(0xBE, 0xD0)
    for psg_write in (0x9F, 0xBF, 0xDF, 0xFF, 0x8E, 0x0F, 0x94):
        p.out(0x7F, psg_write)                        # PSG tone 0 period 0x0fe.

    p.emit(0x3E, 8, 0x32, 0xFC, 0xFF)                 # Page in battery RAM at $8000.
    p.emit(0xAF, 0x32, 0, 0xC0)                       # Volatile count starts at 0.
    p.emit(0x3E, 4, 0x32, 1, 0xC0)                   # Saved count 4 means missing.
    p.emit(0x2A, 0, 0x80, 0x7D, 0xFE, 0x52)          # Check signature "RV".
    p.relative(0x20, 'enable')
    p.emit(0x7C, 0xFE, 0x56)
    p.relative(0x20, 'enable')
    p.emit(0x2A, 2, 0x80, 0x7D, 0xFE, 4)             # Stored value in range 0..3.
    p.relative(0x30, 'enable')
    p.emit(0x2F, 0xBC)                                # CPL / CP H
    p.relative(0x20, 'enable')
    p.emit(0x7D, 0x32, 1, 0xC0)
    p.label('enable')
    p.vdp_command(0x8140)
    p.emit(0x0E, 0)                                   # Previous active-high buttons.
    p.label('vblank')
    p.emit(0xDB, 0xBF, 0xE6, 0x80)                    # IN A,($BF) / AND $80
    p.relative(0x28, 'vblank')                        # JR Z,vblank
    p.emit(0xDB, 0xDC, 0x2F, 0xE6, 0x30, 0x47)       # B = pressed
    p.emit(0x79, 0x2F, 0xA0, 0x48, 0x47)              # B = pressed & ~previous
    p.emit(0xCB, 0x60)                                # BIT 4,B
    p.relative(0x28, 'check_save')
    p.emit(0x3A, 0, 0xC0, 0x3C, 0xE6, 3, 0x32, 0, 0xC0)
    p.label('check_save')
    p.emit(0xCB, 0x68)                                # BIT 5,B
    p.relative(0x28, 'paint')
    p.emit(0xAF, 0x32, 0, 0x80)                       # Invalidate old marker.
    p.emit(0x3A, 0, 0xC0, 0x32, 2, 0x80, 0x32, 1, 0xC0)
    p.emit(0x2F, 0x32, 3, 0x80)                       # Complement
    p.emit(0x21, 0x52, 0x56, 0x22, 0, 0x80)           # Write signature last.
    p.label('paint')
    p.vdp_command(0xC006 if gear else 0xC003)
    for index, table in enumerate(('live_palette', 'save_palette')):
        p.emit(0x3A, index, 0xC0)
        if gear:
            p.emit(0x87)                              # Two bytes per color.
        p.emit(0x5F, 0x16, 0)                         # DE = byte offset
        p.absolute(0x21, table)
        p.emit(0x19, 0x7E, 0xD3, 0xBE)
        if gear:
            p.emit(0x23, 0x7E, 0xD3, 0xBE)
    p.absolute(0xC3, 'vblank')
    p.label('live_palette')
    for value in (0x30, 0x3C, 0x33, 0x3F):
        p.emit(*color_bytes(value, gear))
    p.label('save_palette')
    for value in (0x03, 0x0C, 0x30, 0x3F, 0x0F):
        p.emit(*color_bytes(value, gear))

    p.label('patterns')
    for color in range(5):
        for _ in range(8):
            p.emit(*(0xFF if color & (1 << plane) else 0 for plane in range(4)))
    p.label('names')
    for row in range(28):
        for col in range(32):
            if row >= 24:
                tile = 0
            else:
                tile = 1 + (col >= 16) + 2 * (row >= 12)
            p.emit(tile, 0)
    return p.bytes(), {name: RESET + index for name, index in p.labels.items()}


def make_rom(*, gear=False):
    rom = bytearray(b'\xff' * ROM_SIZE)
    rom[:3] = b'\xc3' + pack('<H', RESET)           # JP reset
    rom[0x38:0x3A] = b'\xed\x4d'                    # RETI (interrupts stay disabled)
    rom[0x66:0x68] = b'\xed\x45'                    # RETN for hardware pause
    program, symbols = game(gear)
    if RESET + len(program) >= HEADER:
        raise ValueError("SMS program overlaps cartridge header")
    rom[RESET:RESET + len(program)] = program
    checksum = (sum(rom[:HEADER]) + sum(rom[HEADER+16:])) & 0xFFFF
    rom[HEADER:HEADER+16] = (b'TMR SEGA\x00\x00' + pack('<H', checksum)
                            + bytes((0, 0, 0, 0x6E if gear else 0x4E)))
    return bytes(rom), symbols
