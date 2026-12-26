# SPDX-License-Identifier: 0BSD
"""Build a read-only, bootable 720 KiB image from our ST diagnostic."""
from pathlib import Path
import struct
import sys


def disk(boot):
    if len(boot) > 510 or boot[:8] != b'\x60\x3aRVST01':
        raise ValueError("Expected the ST diagnostic boot sector.")
    data = bytearray(80 * 2 * 9 * 512)
    data[:len(boot)] = boot
    check = 0x1234 - sum(struct.unpack_from('>255H', data))
    struct.pack_into('>H', data, 510, check & 0xffff)
    for offset in (512, 2048):
        data[offset:offset + 3] = b'\xf9\xff\xff'
    return data


if __name__ == '__main__':
    with Path(sys.argv[2]).open('xb') as output:
        output.write(disk(Path(sys.argv[1]).read_bytes()))
