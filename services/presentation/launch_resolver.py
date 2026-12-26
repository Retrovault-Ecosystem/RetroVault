"""Coordinate intent and existing production policy without runtime side effects."""
from pathlib import Path

from .models import LaunchPresentation, PresentationProfile
from .platform_policy import PlatformPresentationPolicyRegistry, PlatformPresentationPolicyState
from .production_package_resolver import CanonicalProductionPackageResolver
from .system_bezels import ARCADE, NEO_GEO, SYSTEM_BEZELS, system_frame
from services.retroarch.core_identity import canonical_libretro_core_identity


def _standalone_arcade_set(platform_id, core_identity, rom, archive_member):
    """Arcade cores render an intact set without a console geometry package."""
    if not (
        platform_id == ARCADE
        and PlatformPresentationPolicyRegistry.state_for(platform_id)
        is PlatformPresentationPolicyState.UNCONFIGURED
        and core_identity in PlatformPresentationPolicyRegistry.compatible_core_identities(
            platform_id, include_set_specific=True)
        and not archive_member
        and isinstance(rom, (str, Path)) and Path(rom).suffix.casefold() == '.zip'
    ):
        return False
    if core_identity == 'fbneo':
        from services.library.import_files import fbneo_qsound_set
        return fbneo_qsound_set(rom)
    return core_identity == 'mame'


class LaunchPresentationResolver:
    def __init__(self, *, intent_resolver=None, config=None, visual_tuning=None):
        self.intent_resolver = intent_resolver
        self.config = config
        self.visual_tuning = visual_tuning or {}

    def select(self, *, platform_id, core_identity, requested, sources=(), rom='', archive_member=''):
        # Decide before resolving a package. Never turn a validation failure
        # into a fallback or label the optional arcade presentation READY.
        package = None
        arcade_set = _standalone_arcade_set(platform_id, core_identity, rom, archive_member)
        if not arcade_set:
            package = CanonicalProductionPackageResolver.resolve(
                platform_id=platform_id, core_identity=core_identity,
                **({"config": self.config} if self.config is not None else {}),
            )
        if package is not None:
            # Suppressed intent is retained for display, not materialized as a
            # prerequisite for a package that does not consume it.
            return LaunchPresentation(requested, PresentationProfile(
                shader=package.shader, overlay=package.overlay,
                artwork=""), tuple(sources), "production package", package)
        # A system default takes precedence over the global fallback shader.
        # Retain the user's selections and never stack a bezel over an overlay.
        sources = tuple(sources)
        neo_set = (platform_id == NEO_GEO and core_identity == 'fbneo' and not archive_member
                   and isinstance(rom, (str, Path)) and Path(rom).suffix.casefold() == '.zip')
        if (self.intent_resolver is not None and (arcade_set or neo_set)
                and not requested.overlay
                and (not requested.shader or dict(sources).get('shader') == 'default')
                and system_frame(self.config, platform_id)):
            bezel = SYSTEM_BEZELS[platform_id]
            bezel.verified_picture()
            selected = self.intent_resolver.asset_resolver.resolve_profile(
                PresentationProfile(shader=str(bezel.preset), artwork=requested.artwork))
            return LaunchPresentation(requested, selected, sources, 'system bezel')
        selected = (self.intent_resolver.asset_resolver.resolve_profile(requested)
                    if self.intent_resolver is not None else requested)
        return LaunchPresentation(requested, selected, sources)

    def describe(self, game):
        requested, sources = self.intent_resolver.references_with_sources(game)
        core = getattr(game, "core", "") or ""
        try:
            decision = self.select(
                platform_id=str(getattr(game, "rvdb_platform_id", "") or ""),
                core_identity=canonical_libretro_core_identity(core) if core else "",
                requested=requested, sources=sources.items(),
                rom=getattr(game, 'rom', ''), archive_member=getattr(game, 'archive_member', ''),
            )
            from dataclasses import replace
            from services.library.identity import game_identity
            from .visual_tuning import resolve_values
            values = resolve_values(self.visual_tuning, getattr(game, 'rvdb_platform_id', ''),
                                    game_identity(game)) if self.visual_tuning else {}
            if values and decision.package is None:
                raise ValueError('CRT adjustments require a production package.')
            return replace(decision, visual_tuning=tuple(values.items()))
        except (OSError, ValueError) as exc:
            return LaunchPresentation(requested, PresentationProfile(), tuple(sources.items()),
                                      "unavailable", error=str(exc))

    def resolve(self, game):
        decision = self.describe(game)
        if not decision.available:
            raise ValueError(decision.error)
        return decision.selected
