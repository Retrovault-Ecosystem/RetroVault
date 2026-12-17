"""Durable ownership across worker exit and host save publication."""

from dataclasses import asdict
import os
from pathlib import Path

from services import file_guard as guard
from .launch_boundary import digest
from .library_admission import canonical, document
from .save_storage import _edition_directory, _root_directory


def _write(directory, name, raw):
    fd = os.open(name, os.O_WRONLY | os.O_CLOEXEC | os.O_EXCL | os.O_CREAT | os.O_NOFOLLOW,
                 0o600, dir_fd=directory)
    with os.fdopen(fd, 'wb') as output:
        if output.write(raw) != len(raw):
            raise OSError('Short Library lease write')
        output.flush()
        os.fsync(fd)
        published = os.fstat(fd)
    os.fsync(directory)
    if _read(directory, name) != raw:
        raise ValueError('Library lease readback differs')
    guard.require(name, published, guard.info_at(directory, name))
    return published


def _read(directory, name):
    with guard.regular(directory, name) as (source, info):
        data = source.read(4097)
        if (not 0 < len(data) == info.st_size <= 4096 or info.st_uid != os.geteuid()
                or info.st_mode & 0o077):
            raise ValueError('Library lease file is unsafe or changed')
        return data


def _archive(directory, name, original, intent, *, linked=False, check):
    """Durably archive the intent, then retire only that exact active link."""
    check()
    guard.require('active', original, guard.info_at(directory, 'active'))
    if not linked:
        os.link('active', name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
    os.fsync(directory)
    active = guard.info_at(directory, 'active')
    if active is None or not os.path.samestat(original, active) or active.st_nlink != 2:
        raise guard.Changed('Active Library lease changed while archiving')
    guard.require(name, active, guard.info_at(directory, name))
    with guard.detached(directory, 'active', active) as (temporary, moved):
        with guard.regular(directory, temporary, expected=moved, single=False) as (stream, _):
            if stream.read(len(intent) + 1) != intent:
                raise guard.Changed('Library intent changed while retiring the lease')
        check()
        guard.require(name, moved, guard.info_at(directory, name))
        guard.require(temporary, moved, guard.info_at(directory, temporary))
        os.unlink(temporary, dir_fd=directory)
    os.fsync(directory)
    if _read(directory, name) != intent:
        raise ValueError('Library intent archive readback differs')


class EditionLease:
    """Never discard an outstanding intent, even after a launcher crash."""

    def __init__(self, root):
        self.root = Path(root)
        self._edition = self._intent = self._release = None

    def acquire(self, candidate, ticket):
        if self._intent is not None or candidate.sha256 != ticket.candidate_sha256:
            raise ValueError('Foreign or spent Library lease')
        edition = digest({'domain': 'library-save-lease-v1', 'edition': candidate.local_file_id,
                          'content': candidate.content.sha256, 'core': candidate.core.sha256})
        intent = canonical({'ticket': ticket.sha256, 'run_id': ticket.run_id, 'edition': edition})
        with _root_directory(self.root) as root, _edition_directory(root, edition, writing=True) as directory:
            try:
                _read(directory, 'active')
            except FileNotFoundError:
                pass
            else:
                raise RuntimeError('Unresolved managed save lease for this cartridge')
            try:
                os.stat(ticket.run_id + '.done', dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise RuntimeError('The Library run is already closed')
            self._active = _write(directory, 'active', intent)
            self._origin = guard.inode(os.fstat(directory))
            self._root = guard.inode(os.fstat(root))
        self._edition, self._intent = edition, intent

    def release(self, ticket, verdict, receipt):
        if (self._release is not None or self._intent is None
                or document(self._intent)['ticket'] != ticket.sha256
                or receipt.finalization_sha256 != verdict.sha256 or receipt.binding != verdict.binding
                or receipt.worker_pid != verdict.worker_pid or verdict.binding.run_id != ticket.run_id):
            raise ValueError('Save lease finalization does not belong to this run')
        done = canonical({'intent': document(self._intent), 'verdict': asdict(verdict), 'receipt': asdict(receipt)})
        with _root_directory(self.root) as root, _edition_directory(root, self._edition, writing=True) as directory:
            if self._root != guard.inode(os.fstat(root)) or self._origin != guard.inode(os.fstat(directory)):
                raise guard.Changed('Library lease directory changed during play')
            guard.require('active', self._active, guard.info_at(directory, 'active'))
            if _read(directory, 'active') != self._intent:
                raise ValueError('Another session owns the current lease')
            folder = guard.Directory(directory, self.root / self._edition)
            completion = ticket.run_id + '.done'
            stored = _write(directory, completion, done)

            def check():
                folder.check()
                folder.verify(completion, stored)

            _archive(directory, ticket.run_id + '.intent', self._active, self._intent, check=check)
            self._release = done

    def read_back(self, ticket, receipt):
        if not self._release:
            return None
        with _root_directory(self.root) as root, _edition_directory(root, self._edition, writing=False) as directory:
            if (directory is None or _read(directory, ticket.run_id + '.intent') != self._intent
                    or _read(directory, ticket.run_id + '.done') != self._release
                    or document(self._release)['receipt'] != asdict(receipt)):
                raise ValueError('Missing or inconsistent local lease release evidence')
        return receipt
