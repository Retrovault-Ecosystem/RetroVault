# SPDX-License-Identifier: 0BSD
"""Assemble original cartridge probes using the existing frozen cc65 distribution."""
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import subprocess
import sys


def build(frozen, dest, systems=('a26', 'a78'), *, background=False):
    lock = frozen / 'FROZEN-BUILD-INPUTS.json'
    if sha256(lock.read_bytes()).hexdigest() != '8c91e7326c4be9bbd4ca0501dc573af1a43b571a844494f145c82b2bcac74aa6':
        raise ValueError('Unexpected cc65 lock')
    pins = json.loads(lock.read_bytes())['paths']
    lib = frozen/'ubuntu/sysroot/usr/lib/x86_64-linux-gnu'
    tools = frozen/'ubuntu/cc65-tools/usr/bin'
    loader = lib/'ld-linux-x86-64.so.2'
    for target in (loader, lib/'libc.so.6', tools/'ca65', tools/'ld65'):
        with target.open('rb') as f:
            if file_digest(f, 'sha256').hexdigest() != pins[str(target.relative_to(frozen))]['sha256']:
                raise ValueError('cc65 input differs')
    dest.mkdir(mode=0o700)
    # The preserved toolchain ships the loader as data. Use a private copy
    # and independently recheck it before execution.
    executable = dest / loader.name
    with os.fdopen(os.open(executable, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o500), 'wb') as out:
        out.write(loader.read_bytes())
    if sha256(executable.read_bytes()).hexdigest() != pins[str(loader.relative_to(frozen))]['sha256']:
        raise ValueError('cc65 loader copy differs')
    base = [executable, '--inhibit-cache', '--library-path', lib]
    for name in systems:
        size = {'a26': 4096, 'a78': 32768, 'pce': 8192, 'sgx': 8192, 'sv': 32768,
                'lnx': 1024, 'a52': 32768, 'car': 8192, 'gtr': 16384}[name]
        source = Path(__file__).resolve().with_name('hucard.s' if name in ('pce', 'sgx') else 'atari.s')
        if name == 'sv':
            source = source.with_name('supervision.s')
        folder = dest/name
        folder.mkdir()
        start = {'a52': 0x4000, 'lnx': 0x2000, 'car': 0xa000}.get(name, 65536 - size)
        cfg = f"""MEMORY {{ ROM: start = {start}, size = {size}, file = %O, fill = yes, fillval = $ff; }}
SEGMENTS {{ CODE: load = ROM, type = ro; VECTORS: load = ROM, type = ro, start = $fffa; }}
"""
        if name == 'a52':
            source = source.with_name('atari5200.s')
            cfg = cfg.replace('$fffa', '$bffd')
        if name == 'car':
            source = source.with_name('atari800.s')
            cfg = cfg.replace('$fffa', '$bffa')
        if name == 'gtr':
            source = source.with_name('gametank.s')
            cfg = cfg.replace('VECTORS:', 'TAG: load = ROM, type = ro, start = $fff0; VECTORS:')
        if name == 'lnx':
            source = source.with_name('lynx.s')
            cfg = cfg.replace(' VECTORS: load = ROM, type = ro, start = $fffa;', '')
        (folder/'layout.cfg').write_text(cfg)
        flag = ['-D','MARIA=1'] if name == 'a78' else []
        if name == 'sgx':
            flag = ['-D', 'SGX=1']
        if background and name in ('sgx', 'pce'):
            flag += ['-D', 'ACTIVE_BACKGROUND=1']
        for args in ([tools/'ca65', *flag, '-o', 'cart.o', source],
                     [tools/'ld65', '-C', 'layout.cfg', '-o', 'cart.rom', 'cart.o']):
            subprocess.run([*base, *args], cwd=folder, check=True, timeout=10, env={'LANG':'C'})
        data = (folder/'cart.rom').read_bytes()
        if name == 'lnx':
            valid = data[:10] == b'\x80\x08\x20\x0a\x04\x00BS93'
        elif name == 'a52':
            valid = data[-3:] == b'\xff\x00\x40'
        elif name == 'car':
            valid = data[-6:] == b'\x01\xa0\x00\x04\x00\xa0'
        else:
            valid = data[-6:] == start.to_bytes(2, 'little')*3
        if len(data) != size or not valid:
            raise ValueError('Invalid reset vector')
        if name == 'car':
            data = b'CART' + (1).to_bytes(4, 'big') + sum(data).to_bytes(4, 'big') + bytes(4) + data
        if name == 'gtr':
            if data[-16:-12] != b'SAVE':
                raise ValueError('Missing GameTank battery signature')
            data = bytes(2**21 - len(data)) + data
        if name == 'a78':
            header = bytearray(128)
            header[:17] = b'\x01ATARI7800       '
            header[17:49] = b'RV CONTROLLER'.ljust(32)
            header[49:53] = size.to_bytes(4, 'big')
            header[55:57] = b'\1\1'
            header[100:] = b'ACTUAL CART DATA STARTS HERE'
            if len(header) != 128:
                raise ValueError('Invalid A78 header')
            data = bytes(header) + data
        (dest/('rv-check.' + name)).write_bytes(data)
        print(name, len(data), sha256(data).hexdigest())


if __name__ == '__main__':
    from argparse import ArgumentParser
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('inputs', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('systems', nargs='*', default=['a26', 'a78'])
    parser.add_argument('--background', action='store_true', help='Enable HuCard background rendering')
    args = parser.parse_args()
    build(args.inputs.resolve(), args.output.resolve(), args.systems, background=args.background)
