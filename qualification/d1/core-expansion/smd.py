# SPDX-License-Identifier: 0BSD
"""Encode the diagnostic 68000 image as a bank-interleaved Super Magic Drive dump."""


def cartridge(original: bytes) -> bytes:
    if (not original or len(original) > 4 * 1024 * 1024 or len(original) % 16384
            or original[256:260] != b'SEGA'):
        raise ValueError('Expected whole Genesis banks.')
    dump = bytearray(512)
    dump[0:2] = bytes(((len(original) // 16384) % 256, 3))
    dump[8:11] = b'\xaa\xbb\x06'
    for base in range(0, len(original), 16384):
        bank = original[base:base+16384]
        dump.extend(bank[1::2])
        dump.extend(bank[::2])
    return bytes(dump)
