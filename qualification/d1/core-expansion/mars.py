# SPDX-License-Identifier: 0BSD
"""Build an original 32X cartridge around the accepted project Genesis test.

Both SH-2s have to execute code copied into their SDRAM before the 68000
can reach the original controller, stereo tone, palette or save operations.
No external BIOS or commercial content is included.
"""
from hashlib import sha256
from pathlib import Path
import struct
import sys


def build(source, destination):
    original = source.read_bytes()
    if sha256(original).hexdigest() != '55091a617db90d55cdc39c7e83a128afcf75d3be7ff2306bf664a76f482192de':
        raise ValueError('Expected the pinned project-owned Genesis cartridge')
    rom = bytearray(len(original))
    rom[:512] = original[:512]
    rom[4:8] = (0x400).to_bytes(4, 'big')
    rom[0x100:0x110] = b'SEGA 32X'.ljust(16)
    for i in (0x120, 0x150):
        rom[i:i+48] = b'RETROVAULT MARS DUAL CPU SAVE'.ljust(48)
    for i in range(46):
        struct.pack_into('>HI', rom, 0x200+i*6, 0x4ef9, 0x880400 if not i else 0x880a00)
    rom[0x3c0:0x3d0] = b'RV MARS'.ljust(16)
    # Initial data load, destinations, entry points and vector bases.
    struct.pack_into('>8I', rom, 0x3d0, 0, 0x500, 0, 32, 0x06000000, 0x06000010,
                     0x06000100, 0x06000300)
    for offset, reply, register in ((0x500, 82, 0x2c), (0x510, 86, 0x2e)):
        # MOV #reply,R0 / MOV.W R0,@(register,GBR) / BRA . / NOP
        struct.pack_into('>4H', rom, offset, 0xe000 | reply, 0xc100 | (register//2), 0xaffe, 9)

    # Disable interrupts and enable the adapter. Continue from the fixed
    # 32X mapping. Wait for both replies, then select the save RAM bank.
    bootstrap = bytes.fromhex(
        '46fc2700 33fc000300a15100 4ef900880412 '
        '303900a1512c 0c400052 66f4 '
        '303900a1512e 0c400056 66f4 '
        '33fc000200a15104 4ef900880800'
    )
    rom[0x400:0x400+len(bootstrap)] = bootstrap
    logic = original[0x200:0x2000]
    pointer = bytes.fromhex('287c00200000')
    if logic.count(pointer) != 1:
        raise ValueError('Unexpected battery mapping')
    rom[0x800:0x800+len(logic)] = logic.replace(pointer, bytes.fromhex('287c00900000'))
    checksum = sum(x[0] for x in struct.iter_unpack('>H', rom[0x200:])) & 65535
    struct.pack_into('>H', rom, 0x18e, checksum)
    destination.mkdir(mode=0o700)
    (destination/'rv-check.32x').write_bytes(rom)
    print(len(rom), sha256(rom).hexdigest())


if __name__ == '__main__':
    build(Path(sys.argv[1]), Path(sys.argv[2]))
