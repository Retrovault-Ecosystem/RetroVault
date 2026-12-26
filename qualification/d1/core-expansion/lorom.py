"""Adapt the project-owned 0BSD SNES battery diagnostic to older LoROM loaders.

Snes9x 2010 requires at least a 128 KiB size exponent. The first 32 KiB
bank, vectors, buttons, tile patterns, SPC program and SRAM allocation stay
the same. Only the size and checksum fields of the header change.
"""

from hashlib import sha256
import struct


def extend(cartridge: bytes) -> bytes:
    """Pad exactly this fixture to 128 KiB and recalculate its LoROM checksum."""
    if sha256(cartridge).hexdigest() != '834e1122fa8e837153b53eeaec6355f30e0010741e1d3b1905e56248a63b34c6':
        raise ValueError('Expected the verified SNES save diagnostic.')
    result = bytearray(cartridge.ljust(128 * 1024, b'\xff'))
    result[0x7fd7] = 7
    result[0x7fdc:0x7fe0] = b'\xff\xff\0\0'
    checksum = sum(result) & 0xffff
    struct.pack_into('<HH', result, 0x7fdc, checksum ^ 0xffff, checksum)
    if sum(result) & 0xffff != checksum:
        raise ValueError('LoROM checksum differs.')
    return bytes(result)


if __name__ == '__main__':
    from argparse import ArgumentParser
    from pathlib import Path
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('original', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    rom = extend(args.original.read_bytes())
    with args.destination.open('xb') as stream:
        stream.write(rom)
    if args.destination.read_bytes() != rom:
        raise OSError('LoROM readback differs.')
    print(sha256(rom).hexdigest())
