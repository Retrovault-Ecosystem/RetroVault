"""Install a caller-pinned Linux Libretro binary only on explicit request."""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
import errno
from hashlib import sha256
import os
from pathlib import Path
import re
from secrets import token_hex
import stat
from typing import BinaryIO


MAX_CORE_BYTES = 64 * 1024 * 1024
_READ_BYTES = 64 * 1024
_FILENAME = re.compile(r'[a-z0-9][a-z0-9_-]{0,63}_libretro\.so')
_SHA256 = re.compile(r'[a-f0-9]{64}')


@dataclass(frozen=True, slots=True)
class PinnedCoreArtifact:
    """The exact filename, byte count and digest from a trusted caller."""

    filename: str
    size: int
    sha256: str

    def __post_init__(self) -> None:
        if type(self.filename) is not str or _FILENAME.fullmatch(self.filename) is None:
            raise ValueError('Expected a fixed Linux Libretro core filename.')
        if type(self.size) is not int or not 0 < self.size <= MAX_CORE_BYTES:
            raise ValueError('Pinned core size is outside the SDK limit.')
        if type(self.sha256) is not str or _SHA256.fullmatch(self.sha256) is None:
            raise ValueError('Expected a lowercase SHA-256 core digest.')


class CorePublicationError(OSError):
    """The verified core is visible but directory durability is unconfirmed."""

    published = True


@contextmanager
def _directory(root: Path) -> Iterator[int]:
    if root.anchor != '/' or len(root.parts) < 2 or '..' in root.parts:
        raise ValueError('Expected an absolute SDK core directory.')
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    walk_flags = flags | os.O_PATH
    parent = os.open('/', walk_flags)
    try:
        for part in root.parts[1:-1]:
            child = os.open(part, walk_flags, dir_fd=parent)
            os.close(parent)
            parent = child
        directory = os.open(root.name, flags | os.O_RDONLY, dir_fd=parent)
    finally:
        os.close(parent)

    try:
        identity = os.fstat(directory)
        if identity.st_uid != os.geteuid() or identity.st_mode & 0o022:
            raise PermissionError('The SDK core directory must be owned by this user and protected from other writers.')
        yield directory
    finally:
        os.close(directory)


def _verify_bytes(source: BinaryIO, artifact: PinnedCoreArtifact, output: BinaryIO | None = None) -> None:
    digest = sha256()
    remaining = artifact.size
    while remaining:
        limit = min(_READ_BYTES, remaining)
        block = source.read(limit)
        if type(block) is not bytes or len(block) > limit:
            raise ValueError('Core transfer returned invalid or oversized data.')
        if not block:
            raise ValueError('Core transfer ended before its pinned size.')
        if output is not None and output.write(block) != len(block):
            raise OSError('Core temporary write was incomplete.')
        remaining -= len(block)
        digest.update(block)

    tail = source.read(1)
    if type(tail) is not bytes or tail:
        raise ValueError('Core transfer did not end at its pinned size.')
    if digest.hexdigest() != artifact.sha256:
        raise ValueError('Core transfer does not match its pinned SHA-256.')


def installed_core_matches(directory: Path, artifact: PinnedCoreArtifact) -> bool:
    """Check availability using the installed bytes and the caller's exact pin."""
    if type(artifact) is not PinnedCoreArtifact:
        raise TypeError('Expected a PinnedCoreArtifact.')

    def identity(entry):
        return (entry.st_dev, entry.st_ino, entry.st_mode, entry.st_uid, entry.st_nlink,
                entry.st_size, entry.st_mtime_ns, entry.st_ctime_ns)

    with _directory(Path(directory)) as dir_fd:
        try:
            entry = os.stat(artifact.filename, dir_fd=dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            return False
        if (not stat.S_ISREG(entry.st_mode) or entry.st_uid != os.geteuid()
                or entry.st_mode & 0o022 or entry.st_nlink != 1 or entry.st_size != artifact.size):
            raise ValueError('Installed core has unsafe metadata or differs from its pinned size.')
        expected = identity(entry)
        flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
        with os.fdopen(os.open(artifact.filename, flags, dir_fd=dir_fd), 'rb') as source:
            if identity(os.fstat(source.fileno())) != expected:
                raise ValueError('Installed core changed while opening.')
            _verify_bytes(source, artifact)
            current = os.stat(artifact.filename, dir_fd=dir_fd, follow_symlinks=False)
            if identity(os.fstat(source.fileno())) != expected or identity(current) != expected:
                raise ValueError('Installed core changed during verification.')
    return True


def install_core(directory: Path, artifact: PinnedCoreArtifact, *,
                 open_transfer: Callable[[PinnedCoreArtifact], AbstractContextManager[BinaryIO]]) -> None:
    """Publish one verified binary in an existing SDK-owned directory.

    The caller supplies authenticated metadata and a streaming transport with
    its own connection and read deadlines. This operation is the only place
    that opens the transfer. Same-directory publication claims the final
    name atomically and refuses to replace an existing entry. File and
    directory syncs complete before success is returned. CorePublicationError
    means a verified binary was published and directory durability is unconfirmed.
    """
    if type(artifact) is not PinnedCoreArtifact:
        raise TypeError('Expected a PinnedCoreArtifact.')
    with _directory(Path(directory)) as dir_fd:
        try:
            os.stat(artifact.filename, dir_fd=dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError(errno.EEXIST, 'Core already exists', artifact.filename)

        temporary = '.core-' + token_hex(16) + '.partial'
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
        fd = os.open(temporary, flags, 0o600, dir_fd=dir_fd)
        try:
            with os.fdopen(fd, 'wb') as output:
                os.fchmod(output.fileno(), 0o600)
                verified = False
                with open_transfer(artifact) as source:
                    _verify_bytes(source, artifact, output)
                    verified = True
                if not verified:
                    raise ValueError('Core transfer suppressed a verification failure.')
                output.flush()
                os.fsync(output.fileno())
            os.link(temporary, artifact.filename, src_dir_fd=dir_fd, dst_dir_fd=dir_fd,
                    follow_symlinks=False)
        except BaseException as primary:
            try:
                os.unlink(temporary, dir_fd=dir_fd)
            except OSError as cleanup:
                primary.add_note(f'Could not remove the temporary core: {cleanup}')
            raise

        try:
            os.unlink(temporary, dir_fd=dir_fd)
            os.fsync(dir_fd)
        except OSError as error:
            raise CorePublicationError(
                error.errno, 'Core was published. Directory durability could not be confirmed.',
                artifact.filename,
            ) from error
