"""Durable ownership across worker exit and host save publication."""

from dataclasses import asdict
import os
from pathlib import Path
import stat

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
    os.fsync(directory)
    if _read(directory, name) != raw:
        raise ValueError('Library lease readback differs')


def _read(directory, name):
    fd = os.open(name, os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
    with os.fdopen(fd, 'rb') as source:
        info = os.fstat(fd)
        data = source.read(4097) if stat.S_ISREG(info.st_mode) else b''
        current = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if (not 0 < len(data) == info.st_size <= 4096 or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_mode & 0o077 or not os.path.samestat(info, current)
                or info.st_ctime_ns != current.st_ctime_ns):
            raise ValueError('Library lease file is unsafe or changed')
        return data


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
            _write(directory, 'active', intent)
        self._edition, self._intent = edition, intent

    def release(self, ticket, verdict, receipt):
        if (self._release is not None or self._intent is None
                or document(self._intent)['ticket'] != ticket.sha256
                or receipt.finalization_sha256 != verdict.sha256 or receipt.binding != verdict.binding
                or receipt.worker_pid != verdict.worker_pid or verdict.binding.run_id != ticket.run_id):
            raise ValueError('Save lease finalization does not belong to this run')
        done = canonical({'intent': document(self._intent), 'verdict': asdict(verdict), 'receipt': asdict(receipt)})
        with _root_directory(self.root) as root, _edition_directory(root, self._edition, writing=True) as directory:
            if _read(directory, 'active') != self._intent:
                raise ValueError('Another session owns the current lease')
            _write(directory, ticket.run_id + '.done', done)
            # Preserve the exact acquisition intent and never replace a prior record.
            os.link('active', ticket.run_id + '.intent', src_dir_fd=directory, dst_dir_fd=directory,
                    follow_symlinks=False)
            os.fsync(directory)
            os.unlink('active', dir_fd=directory)
            os.fsync(directory)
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
