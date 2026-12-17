from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Mapping

from services.rvdb.consumer import RVDBConsumer
from services.rvdb.models import (
    RVDBCoreView,
    RVDBCompatibilityView,
    RVDBEvidenceView,
    RVDBEntityRef,
    RVDBGameSummary,
    RVDBPlatformMetadata,
    RVDBPlatformSummary,
    RVDBPlatformView,
    RVDBRetroArchView,
)


class RVDBService:
    """
    Application-owned boundary over the low-level RVDB consumer.

    RVDBConsumer owns portable-bundle mechanics.

    RVDBService owns the shape presented to the rest of RetroVault.

    UI, controllers, and higher-level application services should
    eventually depend on this boundary instead of directly inspecting
    RVDB bundle nodes or edges.
    """

    def __init__(
        self,
        consumer: RVDBConsumer,
    ) -> None:
        self._consumer = consumer

    @classmethod
    def from_bundle(
        cls,
        bundle_path: str | Path,
    ) -> "RVDBService":
        return cls(
            RVDBConsumer(
                bundle_path
            )
        )

    @staticmethod
    def validate_payload(payload: bytes) -> None:
        """Check held bundle bytes without reopening a movable filesystem name."""
        RVDBConsumer.decode(payload)

    @property
    def bundle_sha256(self) -> str:
        return self._consumer.bundle_sha256

    @property
    def consumer(
        self,
    ) -> RVDBConsumer:
        """
        Expose the underlying consumer for lower-level integration only.

        New application-facing code should prefer RVDBService methods.
        """
        return self._consumer

    @staticmethod
    def _values(
        value: Any,
    ) -> tuple[str, ...]:
        if value is None:
            return ()

        if isinstance(
            value,
            str,
        ):
            return (
                value,
            )

        if isinstance(
            value,
            Iterable,
        ):
            return tuple(
                str(item)
                for item in value
                if item not in (
                    None,
                    "",
                )
            )

        return (
            str(value),
        )

    @staticmethod
    def _refs(
        entities: Iterable[
            Mapping[str, Any]
        ],
    ) -> tuple[RVDBEntityRef, ...]:
        refs = [
            RVDBEntityRef.from_entity(
                entity
            )
            for entity in entities
        ]

        refs.sort(
            key=lambda ref: (
                ref.name.casefold(),
                ref.id,
            )
        )

        return tuple(
            refs
        )

    def _entity_refs(
        self,
        entity_ids: Any,
    ) -> tuple[RVDBEntityRef, ...]:
        refs = []

        for entity_id in self._values(
            entity_ids
        ):
            entity = self._consumer.get_entity(
                entity_id
            )

            if entity is None:
                refs.append(
                    RVDBEntityRef(
                        id=entity_id,
                        entity_type="unknown",
                        name=entity_id,
                    )
                )
                continue

            refs.append(
                RVDBEntityRef.from_entity(
                    entity
                )
            )

        refs.sort(
            key=lambda ref: (
                ref.name.casefold(),
                ref.id,
            )
        )

        return tuple(
            refs
        )

    def _refs_for_ids(
        self,
        entity_ids: Iterable[str],
    ) -> tuple[RVDBEntityRef, ...]:
        """
        Resolve canonical relationship target IDs into entity refs.

        Relationship targets expose stable IDs. Raw RVDB entity
        dictionaries remain behind the RVDBService boundary.
        """
        refs = []

        for entity_id in entity_ids:
            entity = self._consumer.get_entity(
                entity_id
            )

            if entity is None:
                refs.append(
                    RVDBEntityRef(
                        id=str(entity_id),
                        entity_type="unknown",
                        name=str(entity_id),
                    )
                )
                continue

            refs.append(
                RVDBEntityRef.from_entity(
                    entity
                )
            )

        refs.sort(
            key=lambda ref: (
                ref.name.casefold(),
                ref.id,
            )
        )

        return tuple(
            refs
        )

    def games(
        self,
    ) -> tuple[RVDBGameSummary, ...]:
        """
        Return canonical RVDB Game title summaries.

        Raw bundle dictionaries remain behind RVDBService.
        Platform relationships are read through the canonical
        RVDB graph rather than inferred from filenames or ROM paths.
        """

        games = []

        for entity in self._consumer.nodes.values():
            if entity.get("type") != "game":
                continue

            game_id = str(
                entity["id"]
            )

            platforms = tuple(
                sorted(
                    set(
                        self._consumer.relationship_targets(
                            game_id,
                            "platform",
                        )
                    )
                )
            )

            games.append(
                RVDBGameSummary(
                    id=game_id,
                    name=str(
                        entity.get(
                            "name",
                            game_id,
                        )
                    ),
                    aliases=self._values(
                        entity.get(
                            "aliases"
                        )
                    ),
                    platforms=platforms,
                    release_year=entity.get(
                        "release_year"
                    ),
                    developers=self._refs_for_ids(
                        self._consumer.relationship_targets(
                            game_id,
                            "developed_by",
                        )
                    ),
                    publishers=self._refs_for_ids(
                        self._consumer.relationship_targets(
                            game_id,
                            "published_by",
                        )
                    ),
                    genres=self._refs_for_ids(
                        self._consumer.relationship_targets(
                            game_id,
                            "genre",
                        )
                    ),
                )
            )

        games.sort(
            key=lambda game: (
                game.name.casefold(),
                game.id,
            )
        )

        return tuple(
            games
        )

    def game(
        self,
        game_id: str,
    ) -> RVDBGameSummary | None:
        """
        Return one canonical RVDB Game summary by stable identity.

        Missing entities and non-Game entities intentionally return
        None. Raw RVDB bundle dictionaries remain behind RVDBService.
        """

        entity = self._consumer.get_entity(
            game_id
        )

        if (
            entity is None
            or entity.get("type") != "game"
        ):
            return None

        canonical_id = str(
            entity["id"]
        )

        platforms = tuple(
            sorted(
                set(
                    self._consumer.relationship_targets(
                        canonical_id,
                        "platform",
                    )
                )
            )
        )

        return RVDBGameSummary(
            id=canonical_id,
            name=str(
                entity.get(
                    "name",
                    canonical_id,
                )
            ),
            aliases=self._values(
                entity.get(
                    "aliases"
                )
            ),
            platforms=platforms,
            release_year=entity.get(
                "release_year"
            ),
            developers=self._refs_for_ids(
                self._consumer.relationship_targets(
                    canonical_id,
                    "developed_by",
                )
            ),
            publishers=self._refs_for_ids(
                self._consumer.relationship_targets(
                    canonical_id,
                    "published_by",
                )
            ),
            genres=self._refs_for_ids(
                self._consumer.relationship_targets(
                    canonical_id,
                    "genre",
                )
            ),
        )

    def platforms(
        self,
    ) -> tuple[RVDBPlatformSummary, ...]:
        """
        Return all Platforms required for Systems-page discovery.

        Raw bundle node dictionaries do not escape this boundary.
        """

        platforms = []

        for entity in self._consumer.nodes.values():
            if entity.get("type") != "platform":
                continue

            platforms.append(
                RVDBPlatformSummary(
                    id=str(
                        entity["id"]
                    ),
                    name=str(
                        entity.get(
                            "name",
                            entity["id"],
                        )
                    ),
                    aliases=self._values(
                        entity.get(
                            "aliases"
                        )
                    ),
                    categories=self._values(
                        entity.get(
                            "category"
                        )
                    ),
                    extensions=self._values(
                        entity.get(
                            "extensions"
                        )
                    ),
                )
            )

        platforms.sort(
            key=lambda platform: (
                platform.name.casefold(),
                platform.id,
            )
        )

        return tuple(
            platforms
        )

    def platform_view(
        self,
        platform_id: str,
    ) -> RVDBPlatformView:
        """
        Return the stable RetroVault read model for one Platform.

        No emulator, Core, or Frontend preference is invented here.
        All RVDB-supported alternatives are preserved.
        """

        raw_view = self._consumer.platform_view(
            platform_id
        )

        raw_platform = raw_view[
            "platform"
        ]

        metadata = raw_platform.get(
            "metadata",
            {}
        )

        if not isinstance(
            metadata,
            Mapping,
        ):
            metadata = {}

        platform = RVDBPlatformMetadata(
            id=str(
                raw_platform["id"]
            ),
            name=str(
                raw_platform.get(
                    "name",
                    raw_platform["id"],
                )
            ),
            aliases=self._values(
                raw_platform.get(
                    "aliases"
                )
            ),
            categories=self._values(
                raw_platform.get(
                    "category"
                )
            ),
            manufacturers=self._entity_refs(
                raw_platform.get(
                    "manufacturer"
                )
            ),
            release_year=raw_platform.get(
                "release_year"
            ),
            generation=raw_platform.get(
                "generation"
            ),
            media=self._values(
                raw_platform.get(
                    "media"
                )
            ),
            extensions=self._values(
                raw_platform.get(
                    "extensions"
                )
            ),
            retroarch_supported=metadata.get(
                "retroarch_supported"
            ),
        )

        cores = self._refs(
            raw_view["cores"]
        )

        emulators = self._refs(
            raw_view["emulators"]
        )

        frontends = self._refs(
            raw_view["frontends"]
        )

        return RVDBPlatformView(
            platform=platform,
            cores=cores,
            emulators=emulators,
            frontends=frontends,
        )

    def compatibility_records(self, *, core_id=None, platform_id=None):
        """Knowledge-only claims, optionally intersected by core and platform.

        No local binary/configuration/qualification lookup belongs in this query.
        Missing scope remains unspecified; claims are never collapsed into a verdict.
        """
        result = []
        for record in self._consumer.nodes.values():
            if record.get("type") != "compatibility":
                continue
            if core_id is not None and record.get("subject") != core_id:
                continue
            if platform_id is not None and record.get("platform") != platform_id:
                continue
            target = str(record.get("platform") or "")
            platform = self._consumer.get_entity(target) or {}
            evidence = record.get("evidence") or []
            if not isinstance(evidence, (list, tuple)):
                evidence = []
            result.append(RVDBCompatibilityView(
                id=str(record.get("id") or ""),
                subject_id=str(record.get("subject") or ""),
                platform_id=target,
                platform_name=str(platform.get("name") or target),
                playability=str(record.get("playability") or "unknown"),
                notes=str(record.get("notes") or ""),
                version=str(record.get("version") or ""),
                evidence=tuple(RVDBEvidenceView(
                    source=str(item.get("source") or ""), url=str(item.get("url") or ""),
                    checked_at=str(item.get("checked_at") or ""),
                    version=str(item.get("version") or ""), notes=str(item.get("notes") or ""))
                    for item in evidence if isinstance(item, dict))))
        return tuple(sorted(result, key=lambda item: (item.platform_name.casefold(), item.id)))

    def retroarch_view(
        self,
        frontend_id: str = "frontend.retroarch",
    ) -> RVDBRetroArchView | None:
        """
        Return the typed RetroArch application read model.

        RVDB graph traversal and compatibility aggregation remain
        inside the application-owned service boundary.
        """

        frontend = self._consumer.get_entity(
            frontend_id
        )

        if (
            frontend is None
            or frontend.get("type")
            != "frontend"
        ):
            return None

        # Use the exported graph consistently with platform and frontend views.
        # Embedded node relationships are descriptive payload, not a second
        # source of relationship authority.
        core_ids = self._consumer.relationship_targets(
            frontend_id,
            "launches_core",
        )

        compatibility_entities = [
            entity
            for entity
            in self._consumer.nodes.values()
            if entity.get("type")
            == "compatibility"
        ]

        cores: list[RVDBCoreView] = []

        for core_id in core_ids:
            core = self._consumer.get_entity(
                core_id
            )

            if (
                core is None
                or core.get("type")
                != "core"
            ):
                continue

            compatibility = [
                entity
                for entity
                in compatibility_entities
                if entity.get("subject")
                == core_id
            ]

            compatibility.sort(
                key=lambda entity: str(
                    entity.get(
                        "id",
                        "",
                    )
                )
            )

            platform_names: list[str] = []
            playability_values: list[str] = []
            evidence_count = 0

            for record in compatibility:
                platform_id = record.get(
                    "platform"
                )

                if (
                    platform_id is not None
                    and platform_id != ""
                ):
                    platform_id = str(
                        platform_id
                    )

                    platform = (
                        self._consumer.get_entity(
                            platform_id
                        )
                    )

                    if platform is None:
                        platform_name = (
                            platform_id
                        )
                    else:
                        platform_name = str(
                            platform.get(
                                "name",
                                platform_id,
                            )
                        )

                    platform_names.append(
                        platform_name
                    )

                playability = record.get(
                    "playability"
                )

                if (
                    playability is not None
                    and playability != ""
                ):
                    playability_values.append(
                        str(
                            playability
                        )
                    )

                evidence = record.get(
                    "evidence",
                    [],
                )

                if isinstance(
                    evidence,
                    (list, tuple),
                ):
                    evidence_count += len(
                        evidence
                    )

            platform_names = sorted(
                set(
                    platform_names
                ),
                key=str.casefold,
            )

            playability_values = sorted(
                set(
                    playability_values
                ),
                key=str.casefold,
            )

            frontend_refs = self._refs(
                self._consumer.frontends_for_core(
                    core_id
                )
            )

            cores.append(
                RVDBCoreView(
                    id=core_id,
                    compatibility=self.compatibility_records(core_id=core_id),
                    name=str(
                        core.get(
                            "name",
                            core_id,
                        )
                    ),
                    platforms=tuple(
                        platform_names
                    ),
                    playability=tuple(
                        playability_values
                    ),
                    evidence_count=(
                        evidence_count
                    ),
                    frontends=tuple(
                        ref.name
                        for ref
                        in frontend_refs
                    ),
                )
            )

        cores.sort(
            key=lambda core: (
                core.name.casefold(),
                core.id,
            )
        )

        return RVDBRetroArchView(
            frontend=(
                RVDBEntityRef.from_entity(
                    frontend
                )
            ),
            cores=tuple(
                cores
            ),
        )
