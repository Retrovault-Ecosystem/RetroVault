from collections import defaultdict
from copy import copy
from dataclasses import replace
from pathlib import Path
import re
import unicodedata

from services.library.game_variants import (
    CATEGORY_TITLES,
    GameFamilyResolver,
    VariantClassifier,
)


# Presentation only. None of these are identity evidence for the scanner,
# a save, a core, or an RVDB record. Keep unknown subtitles and compilations.
_EDITION_SUFFIX = re.compile(
    r"\s*\((?:mapper \d+|[a-z]{1,3}-\d{2,5}|[a-z]\d{4}|"
    r"color dreams|sachen|tengen|hes|namco|jvc|taito|ubi soft|kasing|"
    r"yoko|supergame|mega soft|nintendo|capcom|konami|sega|"
    r"v\d+(?:\.\d+)+[a-z]?|pal|ntsc(?:-[ju])?|unl|copy)\)$",
    re.IGNORECASE,
)
_PAREN = re.compile(r"\s*\(([^()]*)\)$")
_TERRITORIES = {'ue': 'USA / Europe', 'eu': 'Europe', 'ju': 'Japan / USA',
                'uj': 'USA / Japan', 'je': 'Japan / Europe', 'jue': 'World',
                'jpu': 'Japan / USA', 'a': 'Australia'}


def edition_title(title):
    """Remove trailing release metadata only when every part is understood."""
    while title:
        match = _PAREN.search(title)
        if not match or not match.start():
            break
        tags = [tag.strip().casefold() for tag in re.split('[,/+]', match[1])]
        if not _EDITION_SUFFIX.search(title) and not all(
            t in VariantClassifier.REGION_ALIASES or t in VariantClassifier.LANGUAGE_ALIASES
            or t in _TERRITORIES for t in tags
        ):
            break
        title = title[:match.start()].rstrip()
    return title


def title_key(title):
    """Conservative alias key for one platform. Never erase &, +, numerals or subtitles."""
    text = unicodedata.normalize("NFC", title).casefold().replace("’", "'")
    text = " ".join(text.replace("_", " ").split())
    text = re.sub(r"^(.+),\s*(the|an|a)$", r"\2 \1", text)
    # Known joined spellings. Removing all spaces conflates distinct games.
    return re.sub(r"^megaman\b", "mega man", text)


class LibraryCanonicalizer:
    """
    Convert scanned/imported Game objects into one visible canonical
    Library entry per game family while preserving every discovered
    edition as launchable variant metadata.

    Canonicalization is deliberately performed after scanning so the
    scanner remains responsible for exact physical ROM discovery and
    RVDB enrichment while this service owns presentation identity.
    """

    def __init__(
        self,
        classifier=None,
        family_resolver=None,
    ):
        self.classifier = (
            classifier
            if classifier is not None
            else VariantClassifier()
        )

        self.family_resolver = (
            family_resolver
            if family_resolver is not None
            else GameFamilyResolver()
        )

    @staticmethod
    def _source_name(game):
        from .media_sets import media_for
        media = media_for(game)
        if media:
            # The classifier strips known ROM suffixes. A disk number is not an edition.
            return media.title + '.cue'
        rom = str(
            getattr(
                game,
                "rom",
                "",
            )
            or ""
        )

        if rom:
            return Path(rom).name

        return str(
            getattr(
                game,
                "name",
                "",
            )
            or ""
        )

    def _classify(self, game):
        variant = self.classifier.classify(self._source_name(game))
        from .import_files import arcade_release
        from .game_variants import VariantCategory
        arcade = arcade_release(game)
        if arcade:
            category = {'bootleg': VariantCategory.UNLICENSED, 'hack': VariantCategory.HACK,
                        'prototype': VariantCategory.PROTOTYPE, 'location test': VariantCategory.PROTOTYPE,
                        'clone': VariantCategory.OTHER}.get(arcade.kind, variant.category)
            return replace(variant, canonical_title=arcade.name, category=category)
        title = edition_title(variant.canonical_title)
        if title != variant.canonical_title:
            region = variant.region
            for group in re.findall(r"\(([^()]*)\)", variant.canonical_title[len(title):]):
                tokens = [t.strip().casefold() for t in re.split('[,/+]', group)]
                regions = [_TERRITORIES.get(t) or VariantClassifier.REGION_ALIASES.get(t)
                           for t in tokens]
                if all(regions):
                    region = ' / '.join(regions)
                    break
            variant = replace(variant, canonical_title=title, region=region)
        return variant

    @staticmethod
    def _family_key(
        game,
        variant,
    ):
        rvdb_game_id = str(
            getattr(
                game,
                "rvdb_game_id",
                "",
            )
            or ""
        ).strip()

        platform = str(
            getattr(
                game,
                "rvdb_platform_id",
                "",
            )
            or getattr(
                game,
                "platform",
                "",
            )
            or ""
        ).strip().casefold()

        if rvdb_game_id:
            return (
                "rvdb",
                platform,
                rvdb_game_id.casefold(),
            )

        canonical = str(
            getattr(
                variant,
                "canonical_title",
                "",
            )
            or getattr(
                game,
                "name",
                "",
            )
            or ""
        ).strip().casefold()

        return (
            "title",
            platform,
            title_key(canonical),
        )

    @staticmethod
    def _variant_value(
        variant,
        name,
    ):
        value = getattr(
            variant,
            name,
            "",
        )

        if value is None:
            return ""

        if hasattr(value, "value"):
            return str(value.value)

        return str(value)

    def _decorate_game(
        self,
        game,
        variant,
        *,
        family_key,
        primary,
    ):
        game.canonical_title = str(
            getattr(
                variant,
                "canonical_title",
                "",
            )
            or getattr(
                game,
                "name",
                "",
            )
            or ""
        )

        game.family_key = "|".join(
            str(part)
            for part in family_key
        )

        category = getattr(
            variant,
            "category",
            "",
        )

        game.variant_category = (
            CATEGORY_TITLES.get(
                category,
                self._variant_value(
                    variant,
                    "category",
                ),
            )
        )

        game.variant_label = str(
            getattr(
                variant,
                "display_name",
                "",
            )
            or getattr(
                game,
                "name",
                "",
            )
            or ""
        )

        game.variant_region = self._variant_value(
            variant,
            "region",
        )

        game.variant_language = self._variant_value(
            variant,
            "language",
        )

        game.variant_revision = self._variant_value(
            variant,
            "revision",
        )

        game.is_primary_variant = bool(
            primary
        )

        return game

    @staticmethod
    def _preference_key(
        game,
        variant,
    ):
        """
        Prefer the normal USA/English release, then other standard
        releases, then revisions/languages/regions/special variants.

        The A.6 classifier owns category semantics. This ranking only
        chooses the visible representative within a family.
        """

        category = str(
            getattr(
                getattr(
                    variant,
                    "category",
                    "",
                ),
                "value",
                getattr(
                    variant,
                    "category",
                    "",
                ),
            )
        ).casefold()

        region = str(
            getattr(
                variant,
                "region",
                "",
            )
            or ""
        ).casefold()

        language = str(
            getattr(
                variant,
                "language",
                "",
            )
            or ""
        ).casefold()

        revision = str(
            getattr(
                variant,
                "revision",
                "",
            )
            or ""
        ).casefold()

        category_rank = {
            "standard": 0,
            "standard edition": 0,
            "revision": 1,
            "revisions": 1,
            "translation": 2,
            "translations & languages": 2,
            "regional": 3,
            "region": 3,
            "regional editions": 3,
            "hack": 4,
            "hacks & mods": 4,
            "prototype": 5,
            "prototypes & betas": 5,
            "unlicensed": 6,
            "unlicensed / aftermarket": 6,
            "other": 7,
            "other variants": 7,
        }.get(
            category,
            8,
        )

        usa_rank = 0 if (
            "usa" in region
            or region in {
                "us",
                "u",
                "north america",
            }
        ) else 1

        english_rank = 0 if (
            not language
            or "english" in language
            or language in {
                "en",
                "eng",
            }
        ) else 1

        revision_rank = (
            0
            if not revision
            else 1
        )

        return (
            category_rank,
            usa_rank,
            english_rank,
            revision_rank,
            str(
                getattr(
                    game,
                    "name",
                    "",
                )
            ).casefold(),
            str(
                getattr(
                    game,
                    "rom",
                    "",
                )
            ).casefold(),
        )

    def canonicalize(
        self,
        games,
    ):
        # A known ID wins. Allow an unindexed edition into a known family
        # only if its exact platform + title points to just one ID.
        rows = []
        known = defaultdict(set)
        seen = set()
        for game in games:
            variant = self._classify(game)
            key = self._family_key(game, variant)
            rom = getattr(game, 'rom', '')
            if rom:
                # Overlapping import roots can report the very same file twice.
                file = (key[1], str(Path(rom)), getattr(game, 'local_file_id', ''))
                if file in seen:
                    continue
                seen.add(file)
            title = (key[1], title_key(variant.canonical_title))
            if key[0] == "rvdb":
                known[title].add(key)
            rows.append((key, title, game, variant))

        groups = {}
        for key, title, game, variant in rows:
            matches = known.get(title)
            if key[0] == "title" and matches and len(matches) == 1:
                key = next(iter(matches))
            groups.setdefault(key, []).append((game, variant))

        canonical_games = []

        for key, entries in groups.items():
            ordered = sorted(
                entries,
                key=lambda item: (
                    self._preference_key(
                        item[0],
                        item[1],
                    )
                ),
            )

            primary_game, primary_variant = (
                ordered[0]
            )

            variants = []

            for index, (
                game,
                variant,
            ) in enumerate(
                ordered
            ):
                self._decorate_game(
                    game,
                    variant,
                    family_key=key,
                    primary=(
                        index == 0
                    ),
                )

                from .media_sets import media_for
                variants.append(
                    {
                        **({'media_set': game.media_set, 'media_choices': game.media_choices}
                           if media_for(game) else {}),
                        "core": getattr(game, "core", ""),
                        "local_file_id": getattr(game, "local_file_id", ""),
                        "rvdb_game_id": getattr(game, "rvdb_game_id", ""),
                        "artwork": getattr(game, "artwork", ""),
                        "artwork_origin": getattr(game, "artwork_origin", ""),
                        "artwork_explicit": getattr(game, "artwork_explicit", ""),
                        "artwork_items": getattr(game, "artwork_items", ()),
                        "artwork_style": getattr(game, "artwork_style", ""),
                        "artwork_choice": getattr(game, "artwork_choice", ""),
                        "name": str(
                            getattr(
                                game,
                                "name",
                                "",
                            )
                            or ""
                        ),
                        "rom": str(
                            getattr(
                                game,
                                "rom",
                                "",
                            )
                            or ""
                        ),
                        "source": str(
                            getattr(
                                game,
                                "source",
                                "",
                            )
                            or ""
                        ),
                        "category": str(
                            getattr(
                                game,
                                "variant_category",
                                "",
                            )
                            or ""
                        ),
                        "label": str(
                            getattr(
                                game,
                                "variant_label",
                                "",
                            )
                            or ""
                        ),
                        "region": str(
                            getattr(
                                game,
                                "variant_region",
                                "",
                            )
                            or ""
                        ),
                        "language": str(
                            getattr(
                                game,
                                "variant_language",
                                "",
                            )
                            or ""
                        ),
                        "revision": str(
                            getattr(
                                game,
                                "variant_revision",
                                "",
                            )
                            or ""
                        ),
                        "preferred": (
                            index == 0
                        ),
                    }
                )

            canonical_title = str(
                getattr(
                    primary_variant,
                    "canonical_title",
                    "",
                )
                or getattr(
                    primary_game,
                    "name",
                    "",
                )
                or ""
            )

            if len(entries) > 1:
                # Rebuilding a view (e.g. after a cover refresh) must not
                # overwrite the original edition name in the physical index.
                primary_game = copy(primary_game)
                primary_game.name = canonical_title

            primary_game.variants = (
                variants
            )

            canonical_games.append(
                primary_game
            )

        canonical_games.sort(
            key=lambda game: (
                str(
                    getattr(
                        game,
                        "platform",
                        "",
                    )
                ).casefold(),
                str(
                    getattr(
                        game,
                        "name",
                        "",
                    )
                ).casefold(),
                str(
                    getattr(
                        game,
                        "rom",
                        "",
                    )
                ).casefold(),
            )
        )

        return canonical_games
