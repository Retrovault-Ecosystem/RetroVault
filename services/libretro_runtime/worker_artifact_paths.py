"""Materialize verified D1 bytes at read-only worker paths using Bubblewrap.

Anonymous Linux memfds cannot be bind-mounted from the kernel's internal
filesystem. The binding is explicitly a read-only copy from a verified memfd
and has its own inode. This module prepares mounts and verifies observations.
It has no process launcher or authority to release a worker.
"""

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
import hashlib
import os
import stat

from .artifact_staging import (
    BackingObject, StagingReceipt, VerifiedArtifact, _CORE_BYTES, _READ_BYTES, verified_staging_run,
)
from .launch_boundary import LaunchPlan, canonical, digest
from .linux_backing_store import LinuxStagingBackend, _CORE_TARGET, _source_identity
from .models import Limits


@dataclass(frozen=True)
class WorkerArtifactMounts:
    staging: StagingReceipt
    options: tuple[str, ...]
    pass_fds: tuple[int, int]


@contextmanager
def worker_artifact_mounts(plan: LaunchPlan, *, core_file: str,
                           edition_file: str) -> Iterator[WorkerArtifactMounts]:
    """Lend sealed data sources to trusted setup while the staging run is live."""
    backend = LinuxStagingBackend(core_file=core_file, edition_file=edition_file)
    with verified_staging_run(plan, core_file=core_file, edition_file=edition_file,
                              backend=backend) as (run, staging), ExitStack() as owned:
        core = owned.enter_context(run.open_verified_source(staging.core.backing))
        content = owned.enter_context(run.open_verified_source(staging.content.backing))
        options = (
            '--perms', '0444', '--ro-bind-data', str(core), plan.request.core_path,
            '--perms', '0444', '--ro-bind-data', str(content), plan.request.content_path,
        )
        yield WorkerArtifactMounts(staging, options, (core, content))


@dataclass(frozen=True)
class WorkerPathObservation:
    path: str
    device: int
    inode: int
    size: int
    sha256: str
    read_only: bool


@dataclass(frozen=True)
class WorkerArtifactMapping:
    plan_sha256: str
    staging_sha256: str
    core: WorkerPathObservation
    content: WorkerPathObservation

    @property
    def sha256(self) -> str:
        return digest({'domain': 'd1-read-only-worker-artifacts-v1', **asdict(self)})


def observe_worker_path(path: str) -> WorkerPathObservation:
    """Measure a private path from inside the prepared namespace."""
    if not canonical(path):
        raise ValueError('Worker artifact path must be canonical.')
    if path == _CORE_TARGET:
        limit = _CORE_BYTES
    elif path.endswith('.nes') and PurePosixPath(path).parent == PurePosixPath('/d1/content'):
        limit = Limits().rom_bytes
    else:
        raise ValueError('Path is outside the D1 worker artifact pair.')

    parts = PurePosixPath(path).parts
    with ExitStack() as owned:
        flags = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        directory = os.open('/', flags)
        owned.callback(os.close, directory)
        for part in parts[1:-1]:
            directory = os.open(part, flags, dir_fd=directory)
            owned.callback(os.close, directory)
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                     dir_fd=directory)
        owned.callback(os.close, fd)
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= limit:
            raise ValueError('Worker artifact is outside the approved type or size.')
        if not os.fstatvfs(fd).f_flag & os.ST_RDONLY:
            raise ValueError('Worker artifact mount is writable.')
        hashed = hashlib.sha256()
        for offset in range(0, before.st_size, _READ_BYTES):
            length = min(_READ_BYTES, before.st_size - offset)
            block = os.pread(fd, length, offset)
            if len(block) != length:
                raise ValueError('Worker artifact readback was incomplete.')
            hashed.update(block)
        if os.pread(fd, 1, before.st_size):
            raise ValueError('Worker artifact grew during readback.')
        after = os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)
        if _source_identity(after) != _source_identity(before):
            raise ValueError('Worker artifact changed during readback.')
        if not os.fstatvfs(fd).f_flag & os.ST_RDONLY:
            raise ValueError('Worker artifact lost its read-only mount.')
        return WorkerPathObservation(path, before.st_dev, before.st_ino,
                                     before.st_size, hashed.hexdigest(), True)


def verify_worker_mapping(plan: LaunchPlan, staging: StagingReceipt,
                          observed: tuple[WorkerPathObservation, WorkerPathObservation]) -> WorkerArtifactMapping:
    """Bind trusted path measurements to the two expected artifacts and plan."""
    if type(plan) is not LaunchPlan:
        raise ValueError('Exact D1 launch plan required.')
    plan_sha256 = plan.sha256
    if (type(staging) is not StagingReceipt or staging.run_id != plan.request.run_id
            or staging.plan_sha256 != plan_sha256):
        raise ValueError('Worker paths refer to a different staging run.')
    if type(observed) is not tuple or len(observed) != 2:
        raise ValueError('Exactly two worker path observations are required.')

    expected = (
        (staging.core, plan.request.core_path, plan.request.core_sha256, _CORE_BYTES),
        (staging.content, plan.request.content_path, plan.library_content_sha256, Limits().rom_bytes),
    )
    for actual, (source, path, sha256, limit) in zip(observed, expected, strict=True):
        if (type(source) is not VerifiedArtifact or type(source.backing) is not BackingObject
                or source.backing.run_id != staging.run_id or source.backing.plan_sha256 != plan_sha256
                or source.backing.worker_path != path or source.backing.sealed is not True
                or type(source.backing.size) is not int or not 0 < source.backing.size <= limit
                or source.sha256 != sha256
                or type(actual) is not WorkerPathObservation or actual.path != path
                or actual.sha256 != sha256 or actual.read_only is not True
                or type(actual.device) is not int or actual.device < 0
                or type(actual.inode) is not int or actual.inode <= 0
                or type(actual.size) is not int or actual.size != source.backing.size):
            raise ValueError(f'Worker artifact does not match verified staging at {path}.')
    core, content = observed
    if (core.device, core.inode) == (content.device, content.inode):
        raise ValueError('Worker paths refer to the same inode.')
    if staging.core.backing.object_id == staging.content.backing.object_id:
        raise ValueError('Worker paths share a staged source object.')
    return WorkerArtifactMapping(plan_sha256, staging.sha256, core, content)
