# SPDX-License-Identifier: 0BSD
"""Original, input-responsive cartridge checks. No external BIOS or graphics.

B increments a volatile counter. A commits it to battery-backed RAM. The
lower left field shows live progress, the right field shows the checkpoint.
"""
from hashlib import sha256
from pathlib import Path
import struct
import subprocess
import sys


def game_boy(color=False, *, identify=False):
    """32 KiB MBC1, 8 KiB battery. Starts at $0100 with boot ROM disabled."""
    rom = bytearray(32768)
    rom[0x100:0x104] = bytes.fromhex('00 c3 50 01')
    if identify:
        # Four-byte GBIsROM signature used by mGBA to select GB versus GBA.
        rom[0x104:0x108] = bytes.fromhex('ce ed 66 66')
    rom[0x134:0x13e] = b'RV BATTERY'
    rom[0x143] = 0xc0 if color else 0
    rom[0x147:0x14b] = bytes((3, 0, 2, 1))
    rom[0x14d] = -sum(x+1 for x in rom[0x134:0x14d]) & 255
    pos, symbols, fixups = 0x150, {}, []

    def op(s):
        nonlocal pos
        data = bytes.fromhex(s)
        rom[pos:pos + len(data)] = data
        pos += len(data)

    def label(name):
        symbols[name] = pos

    def absolute(s, target):
        op(s)
        fixups.append((pos, target))
        op('00 00')

    def io(port, value):
        op(f'3e {value:02x} e0 {port:02x}')

    op('f3 31 fe ff')                         # DI / stack
    op('f0 40 cb 7f')
    absolute('ca', 'off')
    label('vblank')
    op('f0 44 fe 90')
    absolute('da', 'vblank')                   # JP C, vblank
    label('off')
    op('af e0 40 e0 42 e0 43')                 # LCD off / scroll zero
    if color:
        io(0x4f, 1)
        op('21 00 98 01 00 04')
        label('attributes')
        op('af 22 0b 78 b1')
        absolute('c2', 'attributes')
        io(0x4f, 0)
    op('21 00 80')
    # Four flat tiles with pixel values 0, 1, 2, 3
    for level in range(4):
        for _ in range(8):
            op('3e ' + ('ff' if level & 1 else '00') + ' 22 3e ' + ('ff' if level & 2 else '00') + ' 22')
    # Map all 20x18 visible cells. The tile map has a stride of 32.
    for row in range(18):
        op('21 ' + struct.pack('<H', 0x9800 + row * 32).hex())
        for side in range(2):
            op(f'3e {2*(row >= 9)+side:02x}' + ' 22' * 10)
    op('3e 0a ea 00 00')                       # MBC1 enable RAM
    op('af ea 00 c0 ea 01 c0 ea 02 c0')         # count, previous keys, checkpoint
    for off, expected in ((0, 0x52), (1, 0x56)):
        op(f'fa {off:02x} a0 fe {expected:02x}')
        absolute('c2', 'start')
    op('fa 02 a0 47 fa 03 a0 2f b8')
    absolute('c2', 'start')
    op('78 e6 03 ea 02 c0')
    label('start')
    # Square channel at 131072/(2048 - 1750) Hz, both channels.
    for reg, val in ((0x26,0),(0x26,0x80),(0x24,0x77),(0x25,0x11),
                     (0x10,0),(0x11,0x80),(0x12,0x80),(0x13,0xd6),(0x14,0x86),
                     (0x00,0x10),(0x47,0xe4),(0x40,0x91)):
        io(reg, val)
    label('frame')
    op('f0 44 fe 90')
    absolute('d2', 'frame')                    # wait until visible
    label('edge')
    op('f0 44 fe 90')
    absolute('da','edge')
    op('f0 00 f0 00 2f e6 03 47 fa 01 c0 2f a0 4f 78 ea 01 c0')
    op('cb 49')                                # BIT 1,C (B)
    absolute('ca', 'maybe_commit')
    op('fa 00 c0 3c e6 03 ea 00 c0')
    label('maybe_commit')
    op('cb 41')                                # BIT 0,C (A)
    absolute('ca','paint')
    op('21 00 a0 3e 52 22 3e 56 22 fa 00 c0 ea 02 c0 22 2f 22')
    label('paint')
    if color:
        io(0x68,0x80)
        for val in (31, 0, 0xe0, 3):           # red and green
            io(0x69,val)
        for address, table in ((0,'live'), (2,'saved')):
            op(f'fa {address:02x} c0 87 5f 16 00')
            absolute('21', table)
            op('19 2a e0 69 7e e0 69')
    else:
        # Fixed white and gray above. Four brightness levels on the left,
        # black until a checkpoint has been loaded or written on the right.
        op('fa 00 c0 2f e6 03 cb 37 f6 04 47 fa 02 c0 a7 78')
        absolute('c2', 'set_palette')
        op('f6 c0')
        label('set_palette')
        op('e0 47')
    absolute('c3', 'frame')
    label('live')
    op('00 7c e0 7f 1f 7c ff 7f')
    label('saved')
    op('ff 03 e0 03 00 7c ff 7f')
    for offset, symbol in fixups:
        struct.pack_into('<H', rom, offset, symbols[symbol])
    struct.pack_into('>H', rom, 0x14e, sum(rom) & 65535)
    return bytes(rom)


def advance(directory):
    """64 KiB ARMv4T ROM using the compiler-independent LLVM assembler."""
    source = Path(__file__).with_name('advance.s')
    obj = directory/'advance.o'
    raw = directory/'advance.bin'
    subprocess.run(['/usr/bin/llvm-mc-21', '-triple=armv4t-none-eabi', '-filetype=obj',
                    str(source), '-o', str(obj)], check=True, timeout=10)
    relocations = subprocess.check_output(['/usr/bin/readelf', '-r', obj],
                                          env={'LANG': 'C'}, timeout=5)
    if relocations.strip() != b'There are no relocations in this file.':
        raise ValueError("ARM cartridge contains unapplied relocations")
    subprocess.run(['/usr/bin/llvm-objcopy-21', '-O', 'binary', '--only-section=.text', str(obj),
                    str(raw)], check=True, timeout=10)
    code = raw.read_bytes()
    if not 192 < len(code) < 65536 or code[3] != 0xea:
        raise ValueError("Unexpected ARM image")
    data = bytearray(code.ljust(65536, b'\xff'))
    data[0xa0:0xb0] = b'RV BATTERY  ARVE'
    data[0xb0:0xb3] = b'00\x96'
    data[0xbd] = (0xe7 - sum(data[0xa0:0xbd])) & 255
    return bytes(data)


if __name__ == '__main__':
    dest = Path(sys.argv[1])
    dest.mkdir()
    for platform, image in (('gb', game_boy()), ('gbc', game_boy(True)), ('gba', advance(dest))):
        with (dest / ('rv-check.' + platform)).open('xb') as cartridge:
            cartridge.write(image)
        print(platform, len(image), sha256(image).hexdigest())
