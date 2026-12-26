# SPDX-License-Identifier: 0BSD
"""Build RetroVault's original dual-screen ARM diagnostic without a vendor SDK."""
from hashlib import sha256
from pathlib import Path
from struct import pack_into
import subprocess
import sys

TOOLS = {
    'mc': '500b83140384a0b1c997ea0c9caac21557fc5cd6a8d2374d823c46043eb3f6ad',
    'readelf': '35716d1eaa870ee4a723aa89c843df941d00645e734da803d797f230c31de50b',
    'objcopy': '0de5f7adbb648ed88aa04f2d91bd05c08306b99a27741540cc0473cbac0a0b40',
}


def tool(directory, name, *args):
    path = Path('/usr/lib/llvm-21/bin/llvm-' + name)
    if sha256(path.read_bytes()).hexdigest() != TOOLS[name]:
        raise ValueError('Unexpected assembler tool')
    return subprocess.check_output([path, *args], cwd=directory, env={'LANG': 'C'}, timeout=10)


def checksum(data):
    value = 65535
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0xa001 if value & 1 else 0)
    return value


def build(directory, *, eeprom_128k=False, main_upper=False):
    directory.mkdir(mode=0o700)
    cart = bytearray(128 * 1024)
    cart[:18] = b'RV TWIN TESTRV2X00'
    for cpu, arch, start, address, header in (('arm9', 'armv5te', 0x8000, 0x02000000, 32),
                                               ('arm7', 'armv4t', 0x9000, 0x03800000, 48)):
        src = Path(__file__).resolve().with_name(f'ds_{cpu}.s')
        obj = cpu + '.o'
        flags = []
        if cpu == 'arm9' and (main_upper or eeprom_128k):
            flags.append('-defsym=MAIN_UPPER=1')
            if eeprom_128k:
                flags.append('-defsym=EEPROM128K=1')
        tool(directory, 'mc', '-triple=' + arch + '-none-eabi', '-filetype=obj', *flags, src, '-o', obj)
        if b'There are no relocations' not in tool(directory, 'readelf', '-r', obj):
            raise ValueError('Diagnostic has unresolved relocations')
        tool(directory, 'objcopy', '-O', 'binary', '--only-section=.text', obj, cpu + '.bin')
        data = (directory/(cpu + '.bin')).read_bytes()
        if not 0 < len(data) <= 4096 or len(data) % 4:
            raise ValueError('Unexpected image size')
        pack_into('<IIII', cart, header, start, address, address, len(data))
        cart[start:start+len(data)] = data
    pack_into('<II', cart, 0x80, len(cart), 512)
    pack_into('<H', cart, 0x15e, checksum(cart[:0x15e]))
    (directory/'rv-check.nds').write_bytes(cart)
    print(sha256(cart).hexdigest())


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--main-upper', action='store_true',
                        help='Explicitly select the upper display for the main graphics engine')
    parser.add_argument('--eeprom-128k', action='store_true',
                        help='Three address bytes and explicit display routing for SkyEmu')
    args = parser.parse_args()
    build(args.directory, eeprom_128k=args.eeprom_128k, main_upper=args.main_upper)
