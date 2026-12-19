from types import SimpleNamespace

from services.library.canonicalization import (
    LibraryCanonicalizer,
)
from services.library.models import Game


def _game(
    name,
    rom,
    *,
    platform="Nintendo Entertainment System",
    rvdb_platform_id="platform.nes",
    rvdb_game_id="",
):
    return Game(
        name=name,
        platform=platform,
        year=0,
        genre="",
        core="nestopia",
        rom=rom,
        source="Test",
        rvdb_platform_id=rvdb_platform_id,
        rvdb_game_id=rvdb_game_id,
    )


def test_single_game_remains_visible():
    canonicalizer = LibraryCanonicalizer()

    games = canonicalizer.canonicalize(
        [
            _game(
                "Example Game (USA)",
                "/roms/Example Game (USA).nes",
            )
        ]
    )

    assert len(games) == 1

    game = games[0]

    assert game.canonical_title
    assert game.family_key
    assert game.is_primary_variant is True
    assert len(game.variants) == 1
    assert game.variants[0]["preferred"] is True


def test_region_variants_collapse_to_one_visible_family():
    canonicalizer = LibraryCanonicalizer()

    games = canonicalizer.canonicalize(
        [
            _game(
                "Example Game (Japan)",
                "/roms/Example Game (Japan).nes",
            ),
            _game(
                "Example Game (USA)",
                "/roms/Example Game (USA).nes",
            ),
        ]
    )

    assert len(games) == 1

    game = games[0]

    assert len(game.variants) == 2

    roms = {
        variant["rom"]
        for variant in game.variants
    }

    assert roms == {
        "/roms/Example Game (Japan).nes",
        "/roms/Example Game (USA).nes",
    }


def test_revision_is_preserved_as_hidden_variant():
    canonicalizer = LibraryCanonicalizer()

    games = canonicalizer.canonicalize(
        [
            _game(
                "Example Game (USA)",
                "/roms/Example Game (USA).nes",
            ),
            _game(
                "Example Game (USA) (Rev 1)",
                "/roms/Example Game (USA) (Rev 1).nes",
            ),
        ]
    )

    assert len(games) == 1
    assert len(games[0].variants) == 2


def test_hack_is_preserved_as_hidden_variant():
    canonicalizer = LibraryCanonicalizer()

    games = canonicalizer.canonicalize(
        [
            _game(
                "Example Game (USA)",
                "/roms/Example Game (USA).nes",
            ),
            _game(
                "Example Game (USA) [h1]",
                "/roms/Example Game (USA) [h1].nes",
            ),
        ]
    )

    assert len(games) == 1
    assert len(games[0].variants) == 2


def test_translation_is_preserved_as_hidden_variant():
    canonicalizer = LibraryCanonicalizer()

    games = canonicalizer.canonicalize(
        [
            _game(
                "Example Game (Japan)",
                "/roms/Example Game (Japan).nes",
            ),
            _game(
                "Example Game (J) [T+Eng]",
                "/roms/Example Game (J) [T+Eng].nes",
            ),
        ]
    )

    assert len(games) == 1
    assert len(games[0].variants) == 2


def test_rvdb_identity_groups_differently_named_editions():
    canonicalizer = LibraryCanonicalizer()

    games = canonicalizer.canonicalize(
        [
            _game(
                "Localized Name",
                "/roms/Localized Name (USA).nes",
                rvdb_game_id="game.example",
            ),
            _game(
                "Original Name",
                "/roms/Original Name (Japan).nes",
                rvdb_game_id="game.example",
            ),
        ]
    )

    assert len(games) == 1
    assert len(games[0].variants) == 2
    assert games[0].family_key.startswith(
        "rvdb|"
    )


def test_different_platforms_do_not_merge():
    canonicalizer = LibraryCanonicalizer()

    games = canonicalizer.canonicalize(
        [
            _game(
                "Example Game (USA)",
                "/nes/Example Game (USA).nes",
            ),
            _game(
                "Example Game (USA)",
                "/snes/Example Game (USA).sfc",
                platform="Super Nintendo",
                rvdb_platform_id="platform.snes",
            ),
        ]
    )

    assert len(games) == 2


def test_game_model_defaults_are_backward_compatible():
    game = Game(
        name="Legacy",
        platform="NES",
        year=0,
        genre="",
        core="nestopia",
    )

    assert game.canonical_title == ""
    assert game.family_key == ""
    assert game.variant_category == ""
    assert game.variant_label == ""
    assert game.variant_region == ""
    assert game.variant_language == ""
    assert game.variant_revision == ""
    assert game.is_primary_variant is True
    assert game.variants == []


def test_versions_recognize_real_dump_labels_without_coalescing_distinct_games():
    names = ['Mega Man (USA)', 'Megaman', 'MEGA MAN (JE) (Rev 1)', 'Mega Man 2',
             'Mega Man 2 (USA, Europe) (En,Fr)', 'Castle Quest', 'Castlequest',
             'Final Fantasy I & II', 'Final Fantasy III', 'Game (Color Dreams)', 'Game (Tengen)',
             'The Adventure', 'Adventure, The (UE)', 'Game (The Other Story)', '星', '光']
    physical = [_game(n, '/roms/' + n + ('.7z' if n == 'Megaman' else '.nes')) for n in names]
    before = [(g.name, g.rom) for g in physical]
    cards = LibraryCanonicalizer().canonicalize(physical + physical[:1])
    assert len(cards) == len(names) - 5
    assert sorted(len(c.variants) for c in cards if len(c.variants) > 1) == [2, 2, 2, 3]
    mega = next(c for c in cards if c.name == 'Mega Man')
    assert mega.rom.endswith('Mega Man (USA).nes')
    assert {row['name'] for row in mega.variants} == set(names[:3])
    assert [(g.name, g.rom) for g in physical] == before
    again = LibraryCanonicalizer().canonicalize(physical)
    assert [c.variants for c in again] == [c.variants for c in cards]


def test_unindexed_versions_only_join_an_unambiguous_same_system_id():
    a = _game('Orbit', '/a/Orbit.nes', rvdb_game_id='first')
    b = _game('Orbit', '/b/Orbit.nes', rvdb_game_id='second')
    extra = _game('Orbit (JU)', '/c/Orbit (JU).7z')
    assert len(LibraryCanonicalizer().canonicalize([a, b, extra])) == 3
    merged, = LibraryCanonicalizer().canonicalize([extra, a])
    assert {v['rvdb_game_id'] for v in merged.variants} == {'first', ''}
    from services.library.query import find_games, search_entry
    assert find_games([search_entry(merged)], 'Japan') == [merged]
