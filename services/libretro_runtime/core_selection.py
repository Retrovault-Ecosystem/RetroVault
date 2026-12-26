"""Bind an explicit Library edition to a pinned direct Libretro candidate."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from services.library.core_mapper import CoreMapper

from .core_acquisition import PinnedCoreArtifact
from .core_profiles import CoreBuildPin, CoreProfile, core_profile_for, profile_for_artifact, route_key
from .launch_boundary import LaunchPlan, canonical, digest, hex_digest
from .models import LaunchRequest

if TYPE_CHECKING:
    from .profiled_request import ProfiledCoreRequest, ProfiledWorkerPlan


@dataclass(frozen=True, slots=True)
class ResolvedContent:
    """Identity supplied by the caller's trusted content resolver."""

    source_path: str
    archive_member: str
    path: str
    sha256: str


@dataclass(frozen=True, slots=True)
class DirectCoreCandidate:
    platform_id: str
    local_file_id: str
    content: ResolvedContent
    core: PinnedCoreArtifact

    @property
    def profile(self) -> CoreProfile:
        return profile_for_artifact(self.platform_id, self.core)

    @property
    def route(self) -> str:
        return route_key(self.platform_id, self.profile.core_id)

    @property
    def sha256(self) -> str:
        if type(self.content) is not ResolvedContent:
            raise TypeError('Expected exact resolved cartridge content.')
        select_direct_candidate(
            self.platform_id, {'rom': self.content.source_path, 'local_file_id': self.local_file_id},
            self.content, self.core, archive_member=self.content.archive_member,
        )
        return digest({'domain': 'retrovault-direct-core-candidate-v1', **asdict(self)})

    def verify_profiled_request(self, request: ProfiledCoreRequest) -> None:
        from .profiled_request import ProfiledCoreRequest

        if type(request) is not ProfiledCoreRequest:
            raise TypeError('Expected an exact profiled core request.')
        request.validate()
        if (request.platform_id != self.platform_id or request.selected_core != self.core
                or request.content_sha256 != self.content.sha256
                or PurePosixPath(request.content_path).suffix.lower() != PurePosixPath(self.content.path).suffix.lower()):
            raise ValueError('The profiled request differs from the selected platform, content or core.')

    def bind_profiled_plan(
        self,
        request: ProfiledCoreRequest,
        *,
        runtime_tree_sha256: str,
        worker_source_sha256: str,
        admission_receipt_sha256: str,
    ) -> ProfiledWorkerPlan:
        """Bind an already selected edition to its exact private request."""
        from .profiled_request import ProfiledWorkerPlan

        selected = self.sha256
        self.verify_profiled_request(request)
        plan = ProfiledWorkerPlan(request, runtime_tree_sha256, worker_source_sha256,
                                  admission_receipt_sha256, candidate_sha256=selected)
        _ = plan.sha256
        return plan

    def bind_v1_plan(
        self,
        request: LaunchRequest,
        approved_build: CoreBuildPin,
        *,
        runtime_tree_sha256: str,
        worker_source_sha256: str,
        admission_receipt_sha256: str,
    ) -> LaunchPlan:
        """Use the existing plan contract for a selected loose NES edition."""
        profile = self.profile
        if (profile.core_id != 'fceumm' or self.content.archive_member
                or PurePosixPath(self.content.path).suffix.lower() != '.nes'):
            raise ValueError('The v1 worker admits only loose FCEUmm NES content.')
        profile.verify_build(self.core, approved_build)
        if type(request) is not LaunchRequest:
            raise TypeError('Expected a v1 LaunchRequest.')
        if (request.core_sha256 != self.core.sha256 or request.content_sha256 != self.content.sha256
                or request.source_commit != approved_build.source_commit
                or request.build_manifest_sha256 != approved_build.manifest_sha256):
            raise ValueError('The v1 request differs from the selected content or approved build.')
        plan = LaunchPlan(
            request=request,
            runtime_tree_sha256=runtime_tree_sha256,
            worker_source_sha256=worker_source_sha256,
            library_content_sha256=self.content.sha256,
            admission_receipt_sha256=admission_receipt_sha256,
        )
        plan.validate()
        return plan


def _content_path(path: str) -> bool:
    return canonical(path) and path != '/' and not path.startswith('//')


def _member_path(value: str) -> PurePosixPath:
    member = PurePosixPath(value)
    if (member.is_absolute() or not member.parts or '..' in member.parts
            or str(member) != value or '\\' in value or ':' in member.parts[0]
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
            or len(value.encode()) >= 2048):
        raise ValueError('Expected a canonical relative archive member.')
    return member


def select_direct_candidate(
    platform_id: str,
    selected_edition: dict,
    content: ResolvedContent,
    core: PinnedCoreArtifact,
    *,
    archive_member: str = '',
) -> DirectCoreCandidate:
    """Apply Phase 4's edition and member choices before managed admission.

    The platform comes from the canonical Library game and the edition comes
    from its explicit selection. For an archive, pass the separate selected
    member and the corresponding resolved path and digest. A trusted resolver
    must establish the content observation. The caller supplies the approved
    core metadata, and staging must still verify the actual bytes.
    """
    primary = core_profile_for(platform_id)
    if type(selected_edition) is not dict:
        raise TypeError('Expected the explicit Phase 4 edition selection.')
    if type(content) is not ResolvedContent or type(core) is not PinnedCoreArtifact:
        raise TypeError('Expected resolved content and a pinned core artifact.')
    profile = profile_for_artifact(platform_id, core)

    source = selected_edition.get('rom')
    edition_id = selected_edition.get('local_file_id')
    if (not _content_path(source) or type(edition_id) is not str or not edition_id.strip()
            or len(edition_id) > 256 or '\0' in edition_id):
        raise ValueError('An explicit physical Library edition is required.')
    if (type(content.source_path) is not str or content.source_path != source
            or not _content_path(content.path) or not hex_digest(content.sha256)
            or type(archive_member) is not str or type(content.archive_member) is not str
            or content.archive_member != archive_member):
        raise ValueError('Resolved content differs from the selected edition or archive member.')

    if PurePosixPath(source).suffix.lower() == '.7z':
        member = _member_path(archive_member)
        prepared = PurePosixPath(content.path)
        if prepared.parts[-len(member.parts):] != member.parts:
            raise ValueError('Resolved path differs from the selected archive member.')
    elif archive_member or content.path != source:
        raise ValueError('A loose edition must keep its original content path.')
    if PurePosixPath(content.path).suffix.lower() not in profile.content_suffixes:
        raise ValueError('Content suffix is incompatible with the selected platform.')

    # Several systems have a separate verified player in the desktop
    # service. The Phase 4 mapping still identifies the RetroArch choice.
    legacy = {
        'platform.sega.sg1000': 'genesis_plus_gx_libretro.so',
        'platform.nintendo.n64': 'mupen64plus_next_libretro.so',
    }.get(platform_id, primary.filename)
    if core.filename != profile.filename or CoreMapper().get_core(platform_id) != legacy:
        raise ValueError('Pinned core is incompatible with the selected platform.')
    return DirectCoreCandidate(platform_id, edition_id, content, core)
