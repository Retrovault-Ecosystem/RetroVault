"""Offline core import and status for RetroVault and the Desktop Trial."""
import argparse
import json
from pathlib import Path
import sys

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config.paths import data_home
from services.emulators.managed_desktop import _private_tree
from services.libretro_runtime.desktop_catalog import PLATFORMS, entry, install_core, verified_core
from services.libretro_runtime.desktop_sandbox import environment


def main():
    platforms = {p.rsplit('.', 1)[-1]: p for p in PLATFORMS}
    command = argparse.ArgumentParser(description=__doc__)
    sub = command.add_subparsers(dest='command', required=True)
    sub.add_parser('status')
    accept = sub.add_parser('import-core', help='Import one explicitly selected verified local build')
    accept.add_argument('console', choices=platforms)
    accept.add_argument('file', type=Path)
    args = command.parse_args()
    environment()
    root = data_home() / 'retrovault/libretro/cores'
    if args.command == 'import-core':
        _private_tree(root)
        install_core(root, platforms[args.console], args.file)
    report = {}
    for console, platform in platforms.items():
        artifact = entry(platform).artifact
        try:
            verified_core(root, platform)
            present = True
        except FileNotFoundError:
            present = False
        report[console] = dict(installed=present, filename=artifact.filename, expected=artifact.sha256)
    print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc))
