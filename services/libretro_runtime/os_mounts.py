"""Strict mountinfo projection comparison, not a containment attestation.

The future trusted observer must obtain bytes from the frozen workload's mount
namespace while its gate remains closed. No /proc access occurs here. Backing
objects, namespace ownership, credentials, devices and lifetime are separate.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Mount:
    mount_id: int
    parent_id: int
    device: str
    root: str
    target: str
    options: tuple
    filesystem: str
    source: str
    super_options: tuple


def parse_mountinfo(raw):
    if type(raw) is not bytes or not raw or len(raw) > 262144:
        raise ValueError('Invalid mount evidence size')
    lines = raw.decode('utf-8', errors='strict').splitlines()
    if len(lines) > 128:
        raise ValueError('Too many mounts')
    mounts = []
    ids = set()
    targets = set()
    for line in lines:
        fields = line.split(' ')
        # Reject optional propagation fields rather than silently ignoring them.
        if len(fields) != 10 or fields[6] != '-' or any(not x for x in fields):
            raise ValueError('Unexpected mount fields or propagation')
        if any('\\' in x for x in fields):
            raise ValueError('Escaped paths outside frozen layout')
        mid, parent, device, root, target, options, _, fs, source, sup = fields
        if not mid.isascii() or not mid.isdecimal() or not parent.isascii() or not parent.isdecimal():
            raise ValueError('Invalid mount identity')
        major_minor = device.split(':')
        if len(major_minor) != 2 or any(not x.isascii() or not x.isdecimal() for x in major_minor):
            raise ValueError('Invalid device identity')
        if int(mid) <= 0 or int(mid) in ids or target in targets:
            raise ValueError('Duplicate/stacked mount')
        from .launch_boundary import canonical
        if not canonical(root) or not canonical(target):
            raise ValueError('Noncanonical mount path')
        opts, sopts = tuple(sorted(options.split(','))), tuple(sorted(sup.split(',')))
        if any(not x for x in opts + sopts) or len(set(opts)) != len(opts) or len(set(sopts)) != len(sopts):
            raise ValueError('Invalid option set')
        if ('ro' in opts) == ('rw' in opts):
            raise ValueError('Missing or ambiguous access mode')
        ids.add(int(mid)); targets.add(target)
        mounts.append(Mount(int(mid), int(parent), device, root, target, opts, fs, source, sopts))
    return tuple(mounts)


def compare_mountinfo(raw, expected):
    """Exact independently supplied projection, including IDs and backing device.

    Expected must come from broker-owned setup evidence, never this parser's
    observed output. Matching does not authenticate either input.
    """
    if type(expected) is not tuple or not expected or any(type(x) is not Mount for x in expected):
        raise ValueError('Missing frozen expected mounts')
    actual = parse_mountinfo(raw)
    if len({x.target for x in expected}) != len(expected):
        raise ValueError('Ambiguous expected mounts')
    if sorted(actual, key=lambda x:x.target) != sorted(expected, key=lambda x:x.target):
        raise ValueError('Effective mount projection mismatch')
    return actual
