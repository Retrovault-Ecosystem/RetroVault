# SPDX-License-Identifier: 0BSD
"""Assemble the two original handheld/virtual fixtures. Never run a cartridge."""
from hashlib import sha256
from pathlib import Path
import subprocess
import sys

LLVM = Path('/usr/lib/llvm-21/bin')
TOOLS = {
    LLVM/'llvm-mc': '500b83140384a0b1c997ea0c9caac21557fc5cd6a8d2374d823c46043eb3f6ad',
    LLVM/'llvm-objcopy': '0de5f7adbb648ed88aa04f2d91bd05c08306b99a27741540cc0473cbac0a0b40',
    Path('/usr/bin/readelf'): '2150b1cd18df31fdf5a71c088d398f514ebc4b8c55867923a97e60a0a0e7d538',
    Path('/usr/bin/wat2wasm'): '96dbd66718bf3abbee1cc74c27a36dbed29fac3cb26a0c9b45c8931fdd228252',
    Path('/usr/bin/wasm-validate'): '81a0842e9f4e7141490bf02de62aa0d90c2cb03312d3197b01a98f9be3057786',
}


def run(folder, tool, *args):
    if sha256(tool.read_bytes()).hexdigest() != TOOLS[tool]:
        raise ValueError(f'Unexpected tool {tool}')
    return subprocess.check_output([tool, *args], cwd=folder, env={'LC_ALL': 'C'}, timeout=10)


def cartridge(source, folder):
    folder.mkdir(mode=0o700)
    if source.name == 'uzebox.s':
        from struct import pack_into
        from zlib import crc32

        run(folder, LLVM/'llvm-mc', '-triple=avr', '-mcpu=atmega644p', '-filetype=obj', source, '-o', 'cart.o')
        if run(folder, Path('/usr/bin/readelf'), '-Wr', 'cart.o').strip() != b'There are no relocations in this file.':
            raise ValueError('Unresolved ATmega644P branch')
        run(folder, LLVM/'llvm-objcopy', '-O', 'binary', '--only-section=.text', 'cart.o', 'cart.bin')
        program = (folder/'cart.bin').read_bytes()
        header = bytearray(512)
        pack_into('<6sBBIH32s32s', header, 0, b'UZEBOX', 1, 0, len(program), 2026, b'RV Fixture', b'RetroVault')
        pack_into('<I', header, 334, crc32(program))
        out = folder/'rv-check.uze'
        out.open('xb').write(header+program)
    elif source.suffix == '.wat':
        out = folder/'rv-check.wasm'
        run(folder, Path('/usr/bin/wat2wasm'), source, '-o', out)
        run(folder, Path('/usr/bin/wasm-validate'), out)
    else:
        run(folder, LLVM/'llvm-mc', '-triple=avr', '-mcpu=atmega32u4', '-filetype=obj', source, '-o', 'cart.o')
        if run(folder, Path('/usr/bin/readelf'), '-Wr', 'cart.o').strip() != b'There are no relocations in this file.':
            raise ValueError('Unresolved branch in the ATmega32u4 program')
        run(folder, LLVM/'llvm-objcopy', '-O', 'binary', '--only-section=.text', 'cart.o', 'cart.bin')
        out = folder/'rv-check.hex'
        program = (folder/'cart.bin').read_bytes()
        if not 0 < len(program) <= 32768:
            raise ValueError('Invalid ATmega32u4 program size')
        with out.open('x', encoding='ascii', newline='\n') as stream:
            for pos in range(0, len(program), 16):
                block = program[pos:pos+16]
                line = bytes([len(block), pos >> 8, pos & 255, 0]) + block
                stream.write(':' + line.hex().upper() + f'{-sum(line)&255:02X}\n')
            stream.write(':00000001FF\n')
    print(out.name, len(out.read_bytes()), sha256(out.read_bytes()).hexdigest())


if __name__ == '__main__':
    name = {'hex': 'arduboy.s', 'wasm': 'console.wat', 'uze': 'uzebox.s'}[sys.argv[1]]
    cartridge(Path(__file__).with_name(name).resolve(), Path(sys.argv[2]).resolve())
