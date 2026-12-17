"""Stage and verify D1 artifacts through an injected, run-owned backing store."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Protocol
import hashlib

from .launch_boundary import LaunchPlan, canonical, digest, hex_digest
from .models import Limits

if TYPE_CHECKING:
    from .core_selection import DirectCoreCandidate
    from .profiled_request import ProfiledWorkerPlan


_CORE_BYTES = 64 * 1024 * 1024
_READ_BYTES = 64 * 1024


@dataclass(frozen=True)
class BackingObject:
    run_id: str
    plan_sha256: str
    worker_path: str
    object_id: str
    size: int
    sealed: bool


class StagingRun(Protocol):
    def stage(self, source: str, worker_path: str, limit: int) -> BackingObject: ...
    def observe(self, worker_path: str) -> BackingObject: ...
    def read_at(self, object_id: str, offset: int, length: int) -> bytes: ...


class StagingBackend(Protocol):
    """Own fresh backing objects, including partial stages, until scope exit.

    The backend must bound staging and reads, resolve observations against the
    effective private paths, and keep sealed object identities stable while
    owned. A run scope must clean up on exit without suppressing failures.
    """

    def open_run(self, run_id: str, plan_sha256: str) -> AbstractContextManager[StagingRun]: ...


@dataclass(frozen=True)
class VerifiedArtifact:
    backing: BackingObject
    sha256: str


@dataclass(frozen=True)
class StagingReceipt:
    run_id: str
    plan_sha256: str
    core: VerifiedArtifact
    content: VerifiedArtifact

    @property
    def sha256(self) -> str:
        return digest({'domain': 'retrovault-d1-staging-v1', **asdict(self)})


@dataclass(frozen=True)
class _Artifact:
    role: str
    source: str
    target: str
    sha256: str
    limit: int
    expected_size: int | None = None

    def check(self, backing: BackingObject, run_id: str, plan_sha256: str) -> None:
        if (type(backing) is not BackingObject
                or type(backing.run_id) is not str or backing.run_id != run_id
                or type(backing.plan_sha256) is not str or backing.plan_sha256 != plan_sha256
                or type(backing.worker_path) is not str or backing.worker_path != self.target
                or type(backing.object_id) is not str or not 1 <= len(backing.object_id) <= 128
                or type(backing.size) is not int or not 0 < backing.size <= self.limit
                or (self.expected_size is not None and backing.size != self.expected_size)
                or backing.sealed is not True):
            raise ValueError(f'Invalid staged {self.role} backing object.')

    def verify_bytes(self, run: StagingRun, backing: BackingObject) -> VerifiedArtifact:
        hasher = hashlib.sha256()
        for offset in range(0, backing.size, _READ_BYTES):
            length = min(_READ_BYTES, backing.size - offset)
            block = run.read_at(backing.object_id, offset, length)
            if type(block) is not bytes or len(block) != length:
                raise ValueError(f'Incomplete or oversized staged {self.role} readback.')
            hasher.update(block)
        tail = run.read_at(backing.object_id, backing.size, 1)
        if type(tail) is not bytes or tail:
            raise ValueError(f'Staged {self.role} size does not match its readback.')
        observed_sha256 = hasher.hexdigest()
        if observed_sha256 != self.sha256:
            raise ValueError(f'Staged {self.role} SHA-256 does not match the launch plan.')
        return VerifiedArtifact(backing, observed_sha256)


@contextmanager
def stage_artifacts(plan: LaunchPlan, *, core_file: str, edition_file: str,
                    backend: StagingBackend) -> Iterator[StagingReceipt]:
    """Yield verified evidence while the backend still owns both objects.

    This layer compares bytes and bindings. The caller supplies the source paths
    from the selected-edition handoff. Sealing, backing-object identity and
    isolation depend on the backend. The receipt references the existing plan
    digest and can be retained separately from the plan's admission receipt.
    """
    with verified_staging_run(plan, core_file=core_file, edition_file=edition_file,
                              backend=backend) as (_, receipt):
        yield receipt


@contextmanager
def verified_staging_run(plan: LaunchPlan, *, core_file: str, edition_file: str,
                         backend: StagingBackend) -> Iterator[tuple[StagingRun, StagingReceipt]]:
    """Retain the live staging run for a trusted consumer of verified objects."""
    if type(plan) is not LaunchPlan:
        raise ValueError('Exact D1 launch plan required.')
    plan_sha256 = plan.sha256
    request = plan.request
    if (not canonical(core_file) or core_file == '/'
            or not canonical(edition_file) or PurePosixPath(edition_file).suffix.lower() != '.nes'
            or core_file == edition_file
            or {core_file, edition_file}.intersection((request.core_path, request.content_path))):
        raise ValueError('Separate explicit core and NES source paths are required.')

    artifacts = (
        _Artifact('core', core_file, request.core_path, request.core_sha256, _CORE_BYTES),
        _Artifact('content', edition_file, request.content_path, plan.library_content_sha256, Limits().rom_bytes),
    )
    with _verified_run(request.run_id, plan_sha256, artifacts, backend) as staged:
        yield staged


@contextmanager
def verified_profiled_staging_run(
    plan: ProfiledWorkerPlan,
    *,
    candidate: DirectCoreCandidate,
    core_file: str,
    expected_plan_sha256: str,
    backend: StagingBackend,
) -> Iterator[tuple[StagingRun, StagingReceipt]]:
    """Stage one selected edition under the independent complete plan pin.

    The pin includes runtime and worker identities. This layer compares the
    core and content backing bytes and preserves the backend's owned lifetime.
    Runtime files and actual worker mounts require separate observations.
    """
    from .core_selection import DirectCoreCandidate
    from .profiled_request import ProfiledWorkerPlan

    if type(plan) is not ProfiledWorkerPlan or type(candidate) is not DirectCoreCandidate:
        raise TypeError('Expected an exact profiled plan and selected cartridge candidate.')
    if not hex_digest(expected_plan_sha256) or plan.sha256 != expected_plan_sha256:
        raise ValueError('Profiled staging plan differs from the independent pin.')
    if not hex_digest(plan.candidate_sha256) or candidate.sha256 != plan.candidate_sha256:
        raise ValueError('Profiled staging candidate differs from the selected edition pin.')
    request = plan.request
    candidate.verify_profiled_request(request)
    edition_file = candidate.content.path
    if (not canonical(core_file) or core_file == '/' or core_file.startswith('//') or core_file == edition_file
            or any(PurePosixPath(source).is_relative_to('/d1') for source in (core_file, edition_file))):
        raise ValueError('Separate explicit host sources are required for profiled staging.')

    core_size = candidate.core.size
    artifacts = (
        _Artifact('core', core_file, request.core_path, request.core_sha256, core_size, expected_size=core_size),
        _Artifact('content', edition_file, request.content_path, request.content_sha256, Limits().rom_bytes),
    )
    with _verified_run(request.run_id, expected_plan_sha256, artifacts, backend) as staged:
        yield staged


@contextmanager
def _verified_run(run_id: str, plan_sha256: str, artifacts: tuple[_Artifact, _Artifact],
                  backend: StagingBackend) -> Iterator[tuple[StagingRun, StagingReceipt]]:
    with backend.open_run(run_id, plan_sha256) as run:
        def check_destinations(expected: list[BackingObject]) -> None:
            for artifact, backing in zip(artifacts, expected, strict=True):
                observed = run.observe(artifact.target)
                artifact.check(observed, run_id, plan_sha256)
                if observed != backing:
                    raise ValueError(f'Staged {artifact.role} destination changed backing object.')

        staged = []
        for artifact in artifacts:
            backing = run.stage(artifact.source, artifact.target, artifact.limit)
            artifact.check(backing, run_id, plan_sha256)
            staged.append(backing)
        if staged[0].object_id == staged[1].object_id:
            raise ValueError('Staged core and content share a backing object.')

        check_destinations(staged)
        core, content = (artifact.verify_bytes(run, backing)
                         for artifact, backing in zip(artifacts, staged, strict=True))
        check_destinations(staged)
        yield run, StagingReceipt(run_id, plan_sha256, core, content)
