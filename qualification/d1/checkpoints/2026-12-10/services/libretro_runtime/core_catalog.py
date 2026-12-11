"""Local offers for optional Libretro cores with caller-approved build pins."""

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import BinaryIO

from .core_acquisition import PinnedCoreArtifact, install_core, installed_core_matches
from .core_profiles import CoreBuildPin, core_profile_for


@dataclass(frozen=True, slots=True)
class CoreOffer:
    """One reviewed platform and exact offered build."""

    platform_id: str
    build: CoreBuildPin

    def __post_init__(self) -> None:
        profile = core_profile_for(self.platform_id)
        if type(self.build) is not CoreBuildPin:
            raise TypeError('Expected an approved core build pin.')
        profile.verify_build(self.build.artifact, self.build)


class OptionalCoreCatalog:
    """List eligible builds and transfer only on an explicit install request.

    The trusted caller supplies authenticated build metadata and a bounded
    transfer port. Listing and installed-state checks take no transfer port.
    """

    def __init__(self, approved_builds: Mapping[str, CoreBuildPin]):
        offers = {}
        by_filename = {}
        for platform_id, build in approved_builds.items():
            offer = CoreOffer(platform_id, build)
            artifact = offer.build.artifact
            if by_filename.setdefault(artifact.filename, artifact) != artifact:
                raise ValueError('Conflicting approved core binaries share one installation filename.')
            offers[platform_id] = offer
        self._offers = MappingProxyType(offers)

    def offers(self) -> tuple[CoreOffer, ...]:
        return tuple(self._offers[platform] for platform in sorted(self._offers))

    def _approved_artifact(self, offer: CoreOffer) -> PinnedCoreArtifact:
        if type(offer) is not CoreOffer:
            raise TypeError('Select an exact core offer from the catalog.')
        approved = self._offers.get(offer.platform_id)
        if approved != offer:
            raise ValueError('Requested core does not match an approved catalog offer.')
        return approved.build.artifact

    def is_installed(self, directory: Path, offer: CoreOffer) -> bool:
        return installed_core_matches(directory, self._approved_artifact(offer))

    def request_install(
        self,
        directory: Path,
        offer: CoreOffer,
        *,
        open_transfer: Callable[[PinnedCoreArtifact], AbstractContextManager[BinaryIO]],
    ) -> None:
        """Install exactly the selected approved build into an existing SDK directory."""
        install_core(directory, self._approved_artifact(offer), open_transfer=open_transfer)
