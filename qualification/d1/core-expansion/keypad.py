# SPDX-License-Identifier: 0BSD
"""Build the CHIP-8 keypad, extended sound and persistent flags diagnostic."""
from hashlib import sha256
import argparse
from pathlib import Path


def cartridge():
    code = []
    labels = {}

    def emit(*values):
        code.extend(values)

    def label(name):
        labels[name] = 0x200 + 2 * len(code)

    # Extended resolution. A repeating 8-sample waveform at 4000 Hz.
    # V1 holds a persistent user flag, V2 the live counter. Buttons
    # 0 and 6 map to B and A. Do not write a flag until the commit edge.
    emit(0x00ff, 0xa380, 0xf002, 0x60ff, 0xf018, 0xf085, 0x8100,
         0x6200, 0x6300, 0x6406, 0x6501, 0x6602, 0x6703, 0x6800, 0x6900, 'paint')
    label('poll')
    emit(0x60ff, 0xf018, 0xe39e, 'b_up', 0x3800, 'check_a',
         0x6801, 0x7201, 0x8272, 'paint')
    label('b_up')
    emit(0x6800)
    label('check_a')
    emit(0xe49e, 'a_up', 0x3900, 'poll', 0x6901, 0x8020, 0xf075, 0x8100, 'paint')
    label('a_up')
    emit(0x6900, 'poll')
    label('paint')
    emit(0x00e0, 0xa390, 0x6a22, 0x6b0e, 0x8020, 0x8052, 0x3000, 0xdab0,
         0x6a4e, 0x8020, 0x8062, 0x3000, 0xdab0,
         0x6a22, 0x6b23, 0xdab0, 0x6a4e, 0x4101, 0xdab0, 'poll')
    words = (0x1000 | labels[word] if isinstance(word, str) else word for word in code)
    program = b''.join(word.to_bytes(2, 'big') for word in words)
    if len(program) > 0x180:
        raise ValueError('Program overlaps waveform')
    return program.ljust(0x180, b'\0') + bytes([240])*16 + bytes([255])*32


def classic_cartridge():
    """64 × 32, plain CHIP-8 opcodes, no extended sound or storage."""
    # V2 is a two-bit counter. On each fresh press of 0, increment,
    # erase the screen, then draw both bits above a fixed reference square.
    blocks = {
        'reset': (0x6200, 0x6300, 0x6501, 0x6602, 0x6703, 0x6800, 'paint'),
        'poll': (0x60ff, 0xf018, 0xe39e, 'up', 0x3800, 'poll'),
        'down': (0x6801, 0x7201, 0x8272, 'paint'),
        'up': (0x6800, 'poll'),
        'paint': (0x00e0, 0xa300, 0x6a12, 0x6b06, 0x8020, 0x8052, 0x3000, 0xdab8,
                  0x6a26, 0x8020, 0x8062, 0x3000, 0xdab8, 0x6a12, 0x6b12, 0xdab8, 'poll'),
    }
    code, labels = [], {}
    for name, items in blocks.items():
        labels[name] = 0x200 + len(code) * 2
        code.extend(items)
    words = (0x1000 | labels[word] if isinstance(word, str) else word for word in code)
    return b''.join(x.to_bytes(2, 'big') for x in words).ljust(256, b'\0') + b'\xff' * 8


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--classic', action='store_true')
    args = parser.parse_args()
    destination = args.destination
    destination.mkdir(mode=0o700)
    data = classic_cartridge() if args.classic else cartridge()
    (destination/'rv-check.ch8').write_bytes(data)
    print(len(data), sha256(data).hexdigest())
