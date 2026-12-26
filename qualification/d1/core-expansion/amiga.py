# SPDX-License-Identifier: 0BSD
"""Wrap the assembled, position-independent Amiga 500 probe in an OFS boot block."""

import hashlib
import struct
import sys
from pathlib import Path


def disk(block: bytes) -> bytes:
    if hashlib.sha256(block).hexdigest() != '20dd2a0d1cb20d7d1a93f5a09907bfec3c1f891cd2c42c77c514d3ae23a975ea':
        raise ValueError('Unexpected 68000 assembly')
    image = bytearray(80 * 2 * 11 * 512)
    image[:len(block)] = block
    check = 0
    for word, in struct.iter_unpack('>I', image[:1024]):
        check += word
        check = (check & 0xffffffff) + (check >> 32)
    struct.pack_into('>I', image, 4, check ^ 0xffffffff)
    return bytes(image)


if __name__ == '__main__':
    data = disk(Path(sys.argv[1]).read_bytes())
    with Path(sys.argv[2]).open('xb') as output:
        output.write(data)

