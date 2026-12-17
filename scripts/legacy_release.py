"""Reversible preservation of a managed legacy installation; never executes it.

Removal means moving the complete installation out of its active location, not
deleting its contents. A local inventory is evidence of preservation, not source
authenticity or a qualification of the legacy Python environment.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time
import uuid

from services import file_guard as guard
from scripts.linux_release import _ownership, root_path

MAX_ENTRIES = 100_000
MAX_BYTES = 8 * 1024**3
MAX_SECONDS = 120
MAX_RECEIPT = 64 * 1024**2


def _rename_noreplace(source, destination, parent=None):
    """Move between siblings using one previously opened parent."""
    if source.parent != destination.parent:
        raise ValueError('Legacy preservation is restricted to sibling locations')
    if parent is None:
        with guard.directory(source.parent) as folder:
            return _rename_noreplace(source, destination, folder)
    parent.check()
    guard.rename(parent.fd, source.name, parent.fd, destination.name, guard.NOREPLACE)


def _sync_parent(path, parent):
    parent.check()
    os.fsync(parent.fd)


def inventory(root):
    """Bounded no-follow inventory, including unknown files and stored link text."""
    with guard.directory(root_path(root)) as folder:
        base = os.fstat(folder.fd)
        result = {'.': {'kind': 'directory', 'mode': stat.S_IMODE(base.st_mode),
                        'uid': base.st_uid, 'gid': base.st_gid}}
        budget = 0
        deadline = time.monotonic() + MAX_SECONDS

        def collect(parent, name, relative, entry):
            nonlocal budget
            if time.monotonic() > deadline:
                raise ValueError('Inventory time limit exceeded')
            mode = stat.S_IMODE(entry.st_mode)
            if stat.S_ISLNK(entry.st_mode):
                record = {'kind': 'link', 'mode': mode, 'target': os.readlink(name, dir_fd=parent)}
            elif stat.S_ISDIR(entry.st_mode):
                record = {'kind': 'directory', 'mode': mode}
            elif stat.S_ISREG(entry.st_mode):
                budget += entry.st_size
                if budget > MAX_BYTES:
                    raise ValueError('Inventory byte limit exceeded')
                digest = hashlib.sha256()
                with guard.regular(parent, name, expected=entry, single=False) as (stream, _):
                    remaining = entry.st_size
                    while remaining:
                        if time.monotonic() > deadline:
                            raise ValueError('Inventory time limit exceeded')
                        chunk = stream.read(min(1024**2, remaining))
                        if not chunk:
                            raise ValueError('Incomplete inventory read')
                        digest.update(chunk)
                        remaining -= len(chunk)
                    if stream.read(1):
                        raise guard.Changed('File changed during inventory')
                record = {'kind': 'file', 'mode': mode, 'size': entry.st_size,
                          'sha256': digest.hexdigest()}
            else:
                raise ValueError('Unsupported special file: ' + relative)
            result[relative] = record

        pins = guard.scan(folder.fd, collect, limit=MAX_ENTRIES)
        guard.require('.', base, pins['.'])
        guard.verify_tree(folder.fd, pins)
        folder.check()
        if time.monotonic() > deadline:
            raise ValueError('Inventory time limit exceeded')
        return dict(sorted(result.items()))


def _payload(record):
    data = (json.dumps(record, sort_keys=True, indent=2) + '\n').encode()
    if len(data) > MAX_RECEIPT:
        raise ValueError('Preservation receipt exceeds size limit')
    return data


def _create_receipt(path, record, parent):
    return parent.write(path.name, _payload(record), expected=None, prefix='.preservation-')


def _save_receipt(path, record, parent, expected, check):
    parent.write(path.name, _payload(record), expected=expected, check=check, prefix='.preservation-')


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate receipt field: ' + key)
        result[key] = value
    return result


def _read_receipt(root, receipt, parent):
    root = root_path(root)
    receipt = root_path(receipt)
    if receipt.parent != root.parent:
        raise ValueError('Receipt must be adjacent to the original installation')
    match = re.fullmatch(re.escape(root.name) + r'\.preservation-([0-9a-f]{32})\.json', receipt.name)
    if not match:
        raise ValueError('Receipt name does not identify this installation')
    observed = parent.info(receipt.name)
    data = parent.read(receipt.name, MAX_RECEIPT, expected=observed)
    record = json.loads(data, object_pairs_hook=_unique_object)
    preserved = root.with_name(root.name + '.preserved-' + match[1])
    if (not isinstance(record, dict) or record.get('format') != 1
            or record.get('root') != str(root) or record.get('preserved') != str(preserved)
            or record.get('status') not in ('PREPARED', 'PRESERVED', 'RECOVERED')
            or record.get('qualification') != 'UNVERIFIED'
            or not isinstance(record.get('inventory'), dict) or not record['inventory']):
        raise ValueError('Invalid preservation receipt')
    return root, preserved, receipt, record, observed


def _verify_preserved(path, expected):
    actual = inventory(path)
    if actual != expected:
        raise ValueError('Preserved contents differ from receipt')


def _finish_transition(source, destination, receipt, record, status, *,
                       parent, owner, check_owner, pins, observed, vacant):
    """Move only the locked directory. Never overwrite a changed journal."""
    move = 'not requested'
    try:
        check_owner()
        guard.verify_tree(owner.fd, pins)
        parent.verify(receipt.name, observed)
        parent.verify(vacant.name, None)
        if source != destination:
            move = 'requested; completion not recorded'
            _rename_noreplace(source, destination, parent)
            move = 'completed'
            transferred = parent.info(destination.name)
            if transferred is None or not os.path.samestat(transferred, pins['.']):
                if transferred is not None and parent.info(source.name) is None:
                    guard.rename(parent.fd, destination.name, parent.fd, source.name, guard.NOREPLACE)
                    os.fsync(parent.fd)
                    move = 'unexpected directory returned to original name'
                raise guard.Changed('Installation changed at directory move')
            _sync_parent(destination, parent)

        def check():
            parent.check()
            parent.verify((source if source != destination else vacant).name, None)
            guard.require(destination.name, os.fstat(owner.fd), parent.info(destination.name))
            guard.verify_tree(owner.fd, pins, moved=source != destination)

        check()
        _verify_preserved(destination, record['inventory'])
        record['status'] = status
        _save_receipt(receipt, record, parent, observed, check)
    except BaseException as exc:
        exc.add_note(f'Move: {move}; source: {source}; destination: {destination}; '
                     f'recovery receipt: {receipt}. Journal update may be incomplete; '
                     'inspect recorded endpoints before resuming.')
        raise


def preserve_remove(root, receipt=None):
    """Preserve every entry, including unknown files. Resume only by explicit receipt."""
    if receipt is not None:
        return _resume(root, receipt, recover=False)
    root = root_path(root)
    with guard.directory(root.parent, lock=fcntl.LOCK_EX) as parent, _ownership(root) as (owner, check):
        pins = guard.scan(owner.fd, limit=MAX_ENTRIES)
        snapshot = inventory(root)
        token = uuid.uuid4().hex
        receipt = root.with_name(root.name + '.preservation-' + token + '.json')
        preserved = root.with_name(root.name + '.preserved-' + token)
        record = {'format': 1, 'root': str(root), 'preserved': str(preserved),
                  'qualification': 'UNVERIFIED', 'status': 'PREPARED', 'inventory': snapshot}
        check()
        guard.verify_tree(owner.fd, pins)
        observed = _create_receipt(receipt, record, parent)
        print('Preservation receipt: ' + str(receipt), flush=True)
        _finish_transition(root, preserved, receipt, record, 'PRESERVED', parent=parent, owner=owner,
                           check_owner=check, pins=pins, observed=observed, vacant=preserved)
        return record | {'receipt': str(receipt)}


def _resume(root, receipt, *, recover):
    root = root_path(root)
    with guard.directory(root.parent, lock=fcntl.LOCK_EX) as parent:
        root, preserved, receipt, record, observed = _read_receipt(root, receipt, parent)
        if not recover and record['status'] == 'RECOVERED':
            raise ValueError('This transaction was recovered; start a new preservation transaction')
        if parent.info(root.name) is not None and parent.info(preserved.name) is not None:
            raise ValueError('Both locations occupied; refusing to overwrite either')
        source, vacant = (root, preserved) if parent.info(root.name) is not None else (preserved, root)
        with _ownership(source) as (owner, check):
            pins = guard.scan(owner.fd, limit=MAX_ENTRIES)
            _verify_preserved(source, record['inventory'])
            _finish_transition(source, root if recover else preserved, receipt, record,
                               'RECOVERED' if recover else 'PRESERVED', parent=parent, owner=owner,
                               check_owner=check, pins=pins, observed=observed, vacant=vacant)
        return record | {'receipt': str(receipt)}


def recover_preserved(root, receipt):
    """Restore recorded contents to their original path, without launching them."""
    return _resume(root, receipt, recover=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    remove = commands.add_parser('preserve-remove')
    remove.add_argument('--root', type=Path, required=True)
    remove.add_argument('--receipt', type=Path, help='Exact receipt for an interrupted transaction')
    recover = commands.add_parser('recover-preserved')
    recover.add_argument('--root', type=Path, required=True)
    recover.add_argument('--receipt', type=Path, required=True)
    args = parser.parse_args()
    try:
        operation = preserve_remove if args.command == 'preserve-remove' else recover_preserved
        result = operation(args.root, args.receipt)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, '\n'.join([str(exc), *getattr(exc, '__notes__', [])]) + '\n')
    print(json.dumps({key: value for key, value in result.items() if key != 'inventory'}, indent=2))


if __name__ == '__main__':
    main()
