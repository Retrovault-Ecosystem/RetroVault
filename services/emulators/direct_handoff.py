"""Bind an approved NES edition and core to the existing D1 launch plan."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath

from services.libretro_runtime.launch_boundary import LaunchPlan, canonical, hex_digest
from services.libretro_runtime.models import LaunchRequest


@dataclass(frozen=True)
class DirectLaunchHandoff:
    """Expected artifact identities and a separate digest observation port.

    Host source paths identify the files to observe. The request carries the
    worker's private paths and expected digests. The caller supplies the build
    manifest and admission receipt identities in advance. Neither comparing
    digests here nor constructing a plan authenticates those records or stages
    immutable backing objects for the worker.
    """

    request: LaunchRequest
    edition_file: str
    edition_id: str
    core_file: str
    runtime_tree_sha256: str
    worker_source_sha256: str
    admission_receipt_sha256: str
    observe_sha256: Callable[[str], str]

    def plan_for(self, edition_file: str, edition_id: str) -> LaunchPlan:
        if not canonical(edition_file) or PurePosixPath(edition_file).suffix.lower() != '.nes':
            raise ValueError('D1 requires a loose NES file at a canonical absolute path.')
        if (type(self.edition_file) is not str or type(self.edition_id) is not str
                or type(edition_id) is not str or not self.edition_id
                or edition_id != self.edition_id or edition_file != self.edition_file):
            raise ValueError('Selected NES edition does not match the approved edition.')
        if type(self.request) is not LaunchRequest:
            raise ValueError('D1 requires a frozen launch request.')
        if (not canonical(self.core_file) or self.core_file in ('/', edition_file)
                or self.core_file == self.request.core_path):
            raise ValueError('D1 requires a separate, explicit host core path.')
        if not callable(self.observe_sha256):
            raise ValueError('D1 artifact digest observation is unavailable.')

        plan = LaunchPlan(
            request=self.request,
            runtime_tree_sha256=self.runtime_tree_sha256,
            worker_source_sha256=self.worker_source_sha256,
            library_content_sha256=self.request.content_sha256,
            admission_receipt_sha256=self.admission_receipt_sha256,
        )
        plan.validate()
        self._require_digest(edition_file, plan.library_content_sha256, 'Selected NES content')
        self._require_digest(self.core_file, plan.request.core_sha256, 'FCEUmm core')
        return plan

    def _require_digest(self, path: str, expected: str, artifact: str) -> None:
        observed = self.observe_sha256(path)
        if not hex_digest(observed):
            raise ValueError(f'{artifact} has no valid SHA-256 observation.')
        if observed != expected:
            raise ValueError(f'{artifact} SHA-256 does not match the approved identity.')
