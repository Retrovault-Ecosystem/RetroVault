"""Inputs to an already admitted, isolated profile-bound native session."""

from dataclasses import asdict, dataclass
from pathlib import PurePosixPath

from .core_acquisition import PinnedCoreArtifact
from .core_profiles import CoreBuildPin, CoreProfile, profile_for_artifact
from .launch_boundary import canonical, digest, hex_digest
from .models import HEADER_SHA256


def _bounded_text(value, limit):
    return type(value) is str and 0 < len(value) <= limit and '\0' not in value and len(value.encode()) <= limit


@dataclass(frozen=True, slots=True)
class ProfiledCoreRequest:
    """The trusted caller supplies exact build, content and option inputs.

    The paths refer to separately verified backing objects in the worker's
    namespace. Validation here is structural and does not authorize launch.
    """

    run_id: str
    platform_id: str
    selected_core: PinnedCoreArtifact
    approved_build: CoreBuildPin
    core_path: str
    content_path: str
    content_sha256: str
    expected_library_version: str
    expected_options: tuple[tuple[str, str], ...]
    allow_viewport_updates: bool = False

    system_directory = '/d1/system'
    save_directory = '/d1/save'

    @property
    def profile(self) -> CoreProfile:
        return profile_for_artifact(self.platform_id, self.selected_core)

    @property
    def core_sha256(self) -> str:
        return self.selected_core.sha256

    def validate(self):
        if (type(self.run_id) is not str or not 1 <= len(self.run_id) <= 64
                or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in self.run_id)):
            raise ValueError('Invalid run identifier')
        profile = self.profile
        profile.verify_build(self.selected_core, self.approved_build)
        if type(self.core_path) is not str or self.core_path != f'/d1/core/{profile.filename}':
            raise ValueError('Profiled core must use its exact private path')
        if (not canonical(self.content_path) or PurePosixPath(self.content_path).parent != PurePosixPath('/d1/content')
                or PurePosixPath(self.content_path).suffix.lower() not in profile.content_suffixes
                or not hex_digest(self.content_sha256)):
            raise ValueError('Profiled content must use one pinned private cartridge path')
        if not _bounded_text(self.expected_library_version, 128) or type(self.allow_viewport_updates) is not bool:
            raise ValueError('Invalid library version or viewport pin')
        if type(self.expected_options) is not tuple or len(self.expected_options) > 256:
            raise ValueError('Expected a bounded frozen option map')
        keys = set()
        size = 0
        for entry in self.expected_options:
            if type(entry) is not tuple or len(entry) != 2:
                raise ValueError('Invalid expected option entry')
            key, value = entry
            if not _bounded_text(key, 128) or not _bounded_text(value, 8192) or key in keys:
                raise ValueError('Invalid or duplicate expected option entry')
            size += len(key.encode()) + len(value.encode())
            if size > 49152:
                raise ValueError('Expected option map exceeds its byte budget')
            keys.add(key)


@dataclass(frozen=True, slots=True)
class ProfiledWorkerPlan:
    """One private request and the independently observed launch identities."""

    request: ProfiledCoreRequest
    runtime_tree_sha256: str
    worker_source_sha256: str
    admission_receipt_sha256: str
    header_sha256: str = HEADER_SHA256
    candidate_sha256: str | None = None

    @property
    def sha256(self) -> str:
        if type(self.request) is not ProfiledCoreRequest:
            raise TypeError('Expected an exact profiled core request')
        self.request.validate()
        for value in (self.runtime_tree_sha256, self.worker_source_sha256, self.admission_receipt_sha256):
            if not hex_digest(value):
                raise ValueError('Missing exact profiled worker plan identity')
        if type(self.header_sha256) is not str or self.header_sha256 != HEADER_SHA256:
            raise ValueError('Profiled worker header identity differs')
        fields = asdict(self)
        if self.candidate_sha256 is None:
            # Retain the original digest for the isolated fixture-only plan.
            del fields['candidate_sha256']
        elif not hex_digest(self.candidate_sha256):
            raise ValueError('Invalid selected candidate digest')
        return digest({'domain': 'retrovault-profiled-worker-plan-v2', **fields})
