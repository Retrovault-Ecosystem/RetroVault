# SPDX-License-Identifier: 0BSD
"""Build independent WonderSwan and WonderSwan Color 128 KiB SRAM fixtures."""
from hashlib import sha256
from pathlib import Path
import subprocess
import argparse


def build(out, *, set_output=False):
    out.mkdir(mode=0o700)
    tools = {'as': 'cb72133e568e798f7110b2b8b7322c8ede627cb046de08df19c53d127ef5cbd8',
             'objcopy': 'e3e1108f4e3bfed8a93aa49773fa5f73ef2caceb0df2e2ea50e12946d8450c87'}
    for name, pin in tools.items():
        if sha256((Path('/usr/bin') / name).read_bytes()).hexdigest() != pin:
            raise ValueError('Unexpected assembler or object copier')
    for ext in ('ws', 'wsc'):
        obj = ext + '.o'
        flags = ['--defsym', 'COLOR=1'] if ext == 'wsc' else []
        if set_output:
            flags.extend(['--defsym', 'SET_OUTPUT=1'])
        for argv in (['/usr/bin/as', '--32', *flags, '-o', obj, Path(__file__).resolve().with_suffix('.s')],
                     ['/usr/bin/objcopy', '-j', '.text', '-O', 'binary', obj, ext + '.rom']):
            subprocess.run(argv, check=True, timeout=10, cwd=out, env={'LANG': 'C'})
        code = (out / (ext + '.rom')).read_bytes()
        if (len(code) != 65536 or code[-16:-11] != b'\xea\x00\x00\x00\xf0'
                or code[-9] != (ext == 'wsc') or code[-5] != 1):
            raise ValueError('Wrong header or entry point')
        body = b'\xff' * 65536 + code[:-2]
        cart = body + (sum(body) & 0xffff).to_bytes(2, 'little')
        (out / ('rv-check.' + ext)).write_bytes(cart)
        print(ext, sha256(cart).hexdigest())


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('out', type=Path)
    cli.add_argument('--set-output', action='store_true',
                     help='enable sound explicitly on cold boot')
    args = cli.parse_args()
    build(args.out, set_output=args.set_output)
