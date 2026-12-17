"""Linux sealed backing objects for the parent-side D1 staging interface."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import PurePosixPath
import os
import re
from secrets import token_hex
import stat
import sys
from typing import TYPE_CHECKING

from .artifact_staging import BackingObject, StagingRun, _CORE_BYTES, _READ_BYTES
from .launch_boundary import canonical, hex_digest
from .models import Limits

if TYPE_CHECKING:
    from .profiled_request import ProfiledWorkerPlan

if sys.platform == 'linux':
    import fcntl


# Linux UAPI values for flags absent from some Python builds.
_MFD_NOEXEC_SEAL = getattr(os, 'MFD_NOEXEC_SEAL', 0x0008)
_F_SEAL_EXEC = getattr(fcntl, 'F_SEAL_EXEC', 0x0020) if sys.platform == 'linux' else 0x0020
_CORE_TARGET = '/d1/core/fceumm_libretro.so'


def _source_path(path: str) -> bool:
    return canonical(path) and path != '/' and not path.startswith('//')


def _source_identity(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


@contextmanager
def _open_regular_source(path: str) -> Iterator[tuple[int, os.stat_result]]:
    """Walk without symlinks and pin the regular object before opening for read."""
    dirs = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    parts = PurePosixPath(path).parts
    with ExitStack() as owned:
        directory = os.open('/', dirs)
        try:
            for part in parts[1:-1]:
                parent, directory = directory, os.open(part, dirs, dir_fd=directory)
                os.close(parent)
            leaf = os.open(parts[-1], os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=directory)
            owned.callback(os.close, leaf)
        finally:
            os.close(directory)
        pinned = os.fstat(leaf)
        if not stat.S_ISREG(pinned.st_mode):
            raise ValueError('D1 staging source must be a regular file.')

        # Reopen only the descriptor we own. This uses the host's procfs
        # descriptor reference, never a symlink from the source path.
        fd = os.open(f'/proc/self/fd/{leaf}', os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        owned.callback(os.close, fd)
        before = os.fstat(fd)
        if _source_identity(before) != _source_identity(pinned):
            raise ValueError('D1 staging source changed before copying.')
        yield fd, before


def _copy_source(source: int, before: os.stat_result, destination: int) -> None:
    for offset in range(0, before.st_size, _READ_BYTES):
        length = min(_READ_BYTES, before.st_size - offset)
        raw = os.pread(source, length, offset)
        if len(raw) != length:
            raise ValueError('D1 staging source read was incomplete.')
        remaining = memoryview(raw)
        while remaining:
            written = os.write(destination, remaining)
            if written <= 0:
                raise OSError('D1 backing write made no progress.')
            remaining = remaining[written:]
    if (os.pread(source, 1, before.st_size)
            or _source_identity(os.fstat(source)) != _source_identity(before)):
        raise ValueError('D1 staging source changed during copying.')


def observe_cartridge_sha256(path: str) -> str:
    """Measure an explicit regular cartridge before the authority stages its bytes."""
    from hashlib import sha256

    if not _source_path(path):
        raise ValueError('Expected a canonical cartridge path.')
    with _open_regular_source(path) as (source, before):
        if not 0 < before.st_size <= Limits().rom_bytes:
            raise ValueError('Cartridge size is outside the managed runtime limit.')
        digest = sha256()
        for offset in range(0, before.st_size, _READ_BYTES):
            size = min(_READ_BYTES, before.st_size - offset)
            data = os.pread(source, size, offset)
            if len(data) != size:
                raise ValueError('Cartridge changed while reading.')
            digest.update(data)
        if os.pread(source, 1, before.st_size) or _source_identity(os.fstat(source)) != _source_identity(before):
            raise ValueError('Cartridge changed while measuring its identity.')
        return digest.hexdigest()


def _byte_seals() -> int:
    return fcntl.F_SEAL_WRITE | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL


@dataclass(frozen=True, kw_only=True)
class LinuxStagingBackend:
    """Stage only the two approved source paths, without persistent copies.

    Requires Linux memfd sealing and the host's procfs descriptor interface.
    Worker paths are logical destinations within the store. Before any worker
    release, a separate authority must bind and verify its effective namespace.
    The backing store can lend revalidated read-only descriptors to a trusted
    consumer within a run scope.
    """

    core_file: str
    edition_file: str
    profiled_plan: ProfiledWorkerPlan | None = None

    def __post_init__(self) -> None:
        separate_sources = (_source_path(self.core_file) and _source_path(self.edition_file)
                            and self.core_file != self.edition_file)
        plan = self.profiled_plan
        if plan is None:
            if not separate_sources or PurePosixPath(self.edition_file).suffix.lower() != '.nes':
                raise ValueError('Separate canonical core and NES source files are required.')
            return
        from .profiled_request import ProfiledWorkerPlan

        if type(plan) is not ProfiledWorkerPlan or not hex_digest(plan.candidate_sha256):
            raise ValueError('An exact selected-candidate plan is required for profiled backing.')
        _ = plan.sha256
        if (not separate_sources or PurePosixPath(self.edition_file).suffix.lower()
                != PurePosixPath(plan.request.content_path).suffix.lower()
                or any(PurePosixPath(path).is_relative_to('/d1') for path in (self.core_file, self.edition_file))):
            raise ValueError('Separate canonical core and cartridge host sources are required.')

    @contextmanager
    def open_run(self, run_id: str, plan_sha256: str) -> Iterator[StagingRun]:
        if sys.platform != 'linux' or not hasattr(os, 'memfd_create'):
            raise RuntimeError('D1 backing store requires Linux memfd support.')
        if (type(run_id) is not str or re.fullmatch(r'[A-Za-z0-9_-]{1,64}', run_id) is None
                or not hex_digest(plan_sha256)):
            raise ValueError('Invalid D1 backing store run identity.')
        plan = self.profiled_plan
        if plan is not None and (run_id != plan.request.run_id or plan_sha256 != plan.sha256):
            raise ValueError('Profiled backing run differs from its selected plan.')
        with ExitStack() as owned:
            run = _LinuxStagingRun(self, run_id, plan_sha256, owned)
            try:
                yield run
            finally:
                run.invalidate()


class _LinuxStagingRun:
    def __init__(self, backend: LinuxStagingBackend, run_id: str,
                 plan_sha256: str, owned: ExitStack) -> None:
        self._backend = backend
        self._run_id = run_id
        self._plan_sha256 = plan_sha256
        self._scope = token_hex(16)
        self._owned = owned
        self._active = True
        self._objects: dict[str, tuple[int, BackingObject]] = {}
        self._sources: set[str] = set()

    def invalidate(self) -> None:
        self._active = False
        self._objects.clear()
        self._sources.clear()

    def _require_active(self) -> None:
        if not self._active:
            raise RuntimeError('D1 backing store run is closed.')

    def stage(self, source: str, worker_path: str, limit: int) -> BackingObject:
        self._require_active()
        if not _source_path(source) or not canonical(worker_path):
            raise ValueError('Invalid D1 staging paths.')
        plan = self._backend.profiled_plan
        core_target = _CORE_TARGET if plan is None else plan.request.core_path
        content_target = (worker_path.endswith('.nes') and PurePosixPath(worker_path).parent == PurePosixPath('/d1/content')
                          if plan is None else worker_path == plan.request.content_path)
        exact_size = None
        if source == self._backend.core_file and worker_path == core_target:
            cap, name = _CORE_BYTES, 'core'
            if plan is not None:
                cap = exact_size = plan.request.selected_core.size
        elif source == self._backend.edition_file and content_target:
            cap, name = Limits().rom_bytes, 'content'
        else:
            raise ValueError('D1 source and worker path are outside the approved staging pair.')
        if (type(limit) is not int or not 1 <= limit <= cap
                or (exact_size is not None and limit != exact_size)
                or source in self._sources or worker_path in self._objects):
            raise ValueError('Invalid limit or duplicate D1 staging request.')

        with ExitStack() as pending:
            with _open_regular_source(source) as (fd, before):
                if not 0 < before.st_size <= limit or (exact_size is not None and before.st_size != exact_size):
                    raise ValueError('D1 staging source size is outside the approved limit.')
                flags = os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING | _MFD_NOEXEC_SEAL
                backing = os.memfd_create(f'retrovault-d1-{name}', flags)
                pending.callback(os.close, backing)
                _copy_source(fd, before, backing)
                fcntl.fcntl(backing, fcntl.F_ADD_SEALS, _byte_seals())
                record = self._observe(backing, worker_path)
                if record.size != before.st_size:
                    raise ValueError('D1 backing size differs from source.')
            self._owned.enter_context(pending.pop_all())
            self._objects[worker_path] = backing, record
            self._sources.add(source)
            return record

    def _observe(self, fd: int, path: str) -> BackingObject:
        info = os.fstat(fd)
        required = _byte_seals() | _F_SEAL_EXEC
        seals = fcntl.fcntl(fd, fcntl.F_GET_SEALS)
        if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o111
                or seals & required != required or os.get_inheritable(fd)):
            raise ValueError('D1 backing object lost its required seals or descriptor flags.')
        object_id = f'{self._scope}:{info.st_dev:x}:{info.st_ino:x}'
        return BackingObject(self._run_id, self._plan_sha256, path, object_id, info.st_size, True)

    def _checked(self, fd: int, expected: BackingObject) -> BackingObject:
        observed = self._observe(fd, expected.worker_path)
        if observed != expected:
            raise ValueError('D1 backing object identity or size changed.')
        return observed

    def observe(self, worker_path: str) -> BackingObject:
        self._require_active()
        if type(worker_path) is not str or worker_path not in self._objects:
            raise ValueError('No staged backing object for the requested D1 path.')
        return self._checked(*self._objects[worker_path])

    @contextmanager
    def open_verified_source(self, expected: BackingObject) -> Iterator[int]:
        """Lend a fresh, read-only descriptor at offset zero for this object."""
        self._require_active()
        if type(expected) is not BackingObject or type(expected.worker_path) is not str:
            raise ValueError('A staged backing object is required.')
        owned = self._objects.get(expected.worker_path)
        if owned is None or self._checked(*owned) != expected:
            raise ValueError('D1 backing object is outside this run.')
        fd = os.open(f'/proc/self/fd/{owned[0]}', os.O_RDONLY | os.O_CLOEXEC)
        try:
            self._checked(fd, expected)
            yield fd
        finally:
            os.close(fd)

    def read_at(self, object_id: str, offset: int, length: int) -> bytes:
        self._require_active()
        if (type(object_id) is not str or type(offset) is not int or offset < 0
                or type(length) is not int or not 1 <= length <= _READ_BYTES):
            raise ValueError('Invalid D1 backing read bounds.')
        for fd, expected in self._objects.values():
            if expected.object_id == object_id:
                self._checked(fd, expected)
                if offset > expected.size:
                    raise ValueError('D1 backing read starts past EOF.')
                return os.pread(fd, length, offset)
        raise ValueError('Unknown D1 backing object in this run.')
