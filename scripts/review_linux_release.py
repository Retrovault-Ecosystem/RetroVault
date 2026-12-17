"""Reconstruct a Linux candidate from two independently approved Git objects.

Run from a trusted checkout. Rebuild the payload from committed objects and
locked wheels without fetching, loading a signing key or running archive code.
"""
import argparse
import io
import json
import os
from pathlib import Path
import re
import subprocess

from scripts import linux_release as release


def _git(repo, *args, data=b''):
    return subprocess.run(
        ['/usr/bin/git', '--no-lazy-fetch', '--no-replace-objects', *args],
        cwd=repo, input=data, capture_output=True, check=True, timeout=60,
        env={'PATH': os.defpath, 'LANG': 'C', 'GIT_CONFIG_NOSYSTEM': '1',
             'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_OPTIONAL_LOCKS': '0'},
    ).stdout


def _committed_files(repo, commit, roots):
    if not re.fullmatch('[0-9a-f]{40}', commit) or _git(repo, 'cat-file', '-t', commit) != b'commit\n':
        raise ValueError('Expected an exact Git commit')
    tree = _git(repo, 'ls-tree', '-rz', '--full-tree', commit, '--', *sorted(roots))
    objects = {}
    for row in tree.split(b'\0'):
        if not row:
            continue
        header, name = row.split(b'\t', 1)
        mode, kind, oid = header.split()
        if mode not in (b'100644', b'100755') or kind != b'blob':
            raise ValueError('Linked or non-file release source')
        objects[name.decode('utf-8')] = oid
    if not objects:
        raise ValueError('Empty release source tree')
    request = b''.join(oid + b'\n' for oid in objects.values())
    reader = io.BytesIO(_git(repo, 'cat-file', '--batch', data=request))
    files = {}
    for name, expected in objects.items():
        oid, kind, size = reader.readline().split()
        if oid != expected or kind != b'blob' or not size.isdigit():
            raise ValueError('Unexpected Git object identity')
        content = reader.read(int(size))
        if len(content) != int(size) or reader.read(1) != b'\n':
            raise ValueError('Incomplete Git object')
        files[name] = content
    if reader.read(1):
        raise ValueError('Unexpected Git object data')
    return files


def review(archive, expected, release_id, repo, source_commit, rvdb_repo, producer_commit,
           bundle_sha, wheels):
    # Recreate every byte, including the archive metadata. Do not unpack a
    # candidate to learn what commits, flags or wheels should be trusted.
    release._pinned_archive(archive, expected)
    files = _committed_files(repo, source_commit, release.TOP | release.ROOTS)
    if not release.MANAGED_SOURCES.issubset(files):
        raise ValueError('Committed application is missing required sources or the trusted manager')
    release.check_manager_sources(files)
    if release.RVDB_PATH in files:
        raise ValueError('Ambiguous RVDB source')
    release._validate_requirements(files['requirements.txt'])
    original = _committed_files(rvdb_repo, producer_commit, {'rvdb.bundle.json'})
    payload, omitted = release._checked_bundle(original['rvdb.bundle.json'], bundle_sha)
    files[release.RVDB_PATH] = payload
    files[release.WHEEL_LOCK] = release.wheel_lock()
    files.update(release._wheel_files(wheels))
    provenance = dict(source_commit=source_commit, source_dirty=False, additional_sources=[],
                      rvdb_commit=producer_commit, rvdb_source_sha256=bundle_sha,
                      rvdb_omitted_rom_paths=omitted, rvdb_sha256=release.sha(payload))
    release.check_publishable(provenance, files)
    rebuilt = release.archive_bytes(files, release_id, provenance, version=2)
    if release.sha(rebuilt) != expected:
        raise ValueError('Candidate differs from the approved commits, wheels or release metadata')
    return dict(release=release_id, archive_sha256=expected, files=len(files),
                wheel_lock_sha256=release.sha(release.wheel_lock()), **provenance)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive')
    parser.add_argument('--sha256', dest='expected', required=True)
    parser.add_argument('--release', dest='release_id', required=True)
    parser.add_argument('--repo', default='.')
    for arg in ('source-commit', 'rvdb-repo', 'producer-commit', 'bundle-sha', 'wheels'):
        parser.add_argument('--' + arg, required=True)
    try:
        print(json.dumps(review(**vars(parser.parse_args())), sort_keys=True, indent=2))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
