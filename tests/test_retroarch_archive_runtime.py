import subprocess
import sys
from pathlib import Path

import pytest

from unittest.mock import patch
from services.retroarch.archive_runtime import ArchiveRuntime


def _make_7z(
    tmp_path,
    name,
    members,
):
    source = (
        tmp_path
        / "source"
    )
    source.mkdir()

    for relative, content in members:
        path = source / relative
        path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )
        path.write_bytes(content)

    archive = (
        tmp_path
        / name
    )

    subprocess.run(
        [
            "7z",
            "a",
            "-y",
            str(archive),
            ".",
        ],
        cwd=source,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    return archive


def test_non_archive_is_unchanged(
    tmp_path,
):
    rom = (
        tmp_path
        / "game.nes"
    )
    rom.write_bytes(
        b"NES"
    )

    runtime = ArchiveRuntime(
        cache_root=(
            tmp_path
            / "cache"
        )
    )

    assert runtime.resolve(
        rom
    ) == str(
        rom.resolve()
    )


def test_7z_single_rom_extracts(
    tmp_path,
):
    archive = _make_7z(
        tmp_path,
        "Duck Tales 2.7z",
        [
            (
                "Duck Tales 2.nes",
                b"NES-ROM",
            ),
        ],
    )

    runtime = ArchiveRuntime(
        cache_root=(
            tmp_path
            / "cache"
        )
    )

    resolved = Path(
        runtime.resolve(
            archive
        )
    )

    assert resolved.is_file()
    assert resolved.suffix == ".nes"
    assert resolved.read_bytes() == b"NES-ROM"


def test_nested_7z_rom_extracts(
    tmp_path,
):
    archive = _make_7z(
        tmp_path,
        "Nested Game.7z",
        [
            (
                "folder/Nested Game.sfc",
                b"SNES-ROM",
            ),
        ],
    )

    runtime = ArchiveRuntime(
        cache_root=(
            tmp_path
            / "cache"
        )
    )

    resolved = Path(
        runtime.resolve(
            archive
        )
    )

    assert resolved.is_file()
    assert resolved.name == "Nested Game.sfc"


def test_unsupported_files_are_ignored(
    tmp_path,
):
    archive = _make_7z(
        tmp_path,
        "Game.7z",
        [
            (
                "README.txt",
                b"README",
            ),
            (
                "Game.nes",
                b"NES-ROM",
            ),
        ],
    )

    runtime = ArchiveRuntime(
        cache_root=(
            tmp_path
            / "cache"
        )
    )

    resolved = Path(
        runtime.resolve(
            archive
        )
    )

    assert resolved.name == "Game.nes"


@pytest.mark.parametrize(
    "extension",
    [
        ".unf",
        ".unif",
    ],
)
def test_unif_family_archive_member_is_playable(
    tmp_path,
    extension,
):
    archive = _make_7z(
        tmp_path,
        "UNIF Game.7z",
        [
            (
                f"UNIF Game (U) [!]{extension}",
                b"UNIF-ROM",
            ),
        ],
    )

    runtime = ArchiveRuntime(
        cache_root=(
            tmp_path
            / "cache"
        )
    )

    members = runtime.playable_members(
        archive
    )

    assert members == [
        f"UNIF Game (U) [!]{extension}",
    ]

    resolved = Path(
        runtime.resolve(
            archive
        )
    )

    assert resolved.is_file()
    assert resolved.suffix == extension
    assert (
        resolved.read_bytes()
        == b"UNIF-ROM"
    )


@pytest.mark.parametrize(
    "extension",
    [
        ".unf",
        ".unif",
    ],
)
def test_unif_family_unsafe_member_is_rejected(
    tmp_path,
    extension,
):
    archive = (
        tmp_path
        / "Unsafe UNIF.7z"
    )

    archive.write_bytes(
        b"archive"
    )

    runtime = ArchiveRuntime(
        cache_root=(
            tmp_path
            / "cache"
        ),
        executable="7z",
    )

    members = [
        f"../escape{extension}",
        f"nested/Safe Game (U) [!]{extension}",
    ]

    with patch.object(
        runtime,
        "_list_members",
        return_value=members,
    ):
        assert runtime.playable_members(
            archive
        ) == [
            f"nested/Safe Game (U) [!]{extension}",
        ]


@pytest.mark.parametrize(
    "extension",
    [
        ".unf",
        ".unif",
    ],
)
def test_preferred_member_supports_unif_family(
    tmp_path,
    extension,
):
    archive = (
        tmp_path
        / "UNIF Ranked Game.7z"
    )

    archive.write_bytes(
        b"archive"
    )

    runtime = ArchiveRuntime(
        cache_root=(
            tmp_path
            / "cache"
        ),
        executable="7z",
    )

    members = [
        f"UNIF Ranked Game (U) [b1]{extension}",
        f"UNIF Ranked Game (U) [!]{extension}",
    ]

    with patch.object(
        runtime,
        "_list_members",
        return_value=members,
    ):
        assert (
            runtime.preferred_member(
                archive
            )
            == (
                "UNIF Ranked Game "
                f"(U) [!]{extension}"
            )
        )


@pytest.mark.parametrize(
    "extension",
    [
        ".unf",
        ".unif",
    ],
)
def test_preferred_from_members_supports_unif_family(
    tmp_path,
    extension,
):
    archive = (
        tmp_path
        / "UNIF Variant Game.7z"
    )

    archive.write_bytes(
        b"archive"
    )

    runtime = ArchiveRuntime()

    selected = runtime.preferred_from_members(
        archive,
        [
            (
                "UNIF Variant Game "
                f"(U) [b1]{extension}"
            ),
            (
                "UNIF Variant Game "
                f"(U) [!]{extension}"
            ),
        ],
    )

    assert selected == (
        "UNIF Variant Game "
        f"(U) [!]{extension}"
    )


def test_archive_without_rom_is_rejected(
    tmp_path,
):
    archive = _make_7z(
        tmp_path,
        "No ROM.7z",
        [
            (
                "README.txt",
                b"README",
            ),
        ],
    )

    runtime = ArchiveRuntime(
        cache_root=(
            tmp_path
            / "cache"
        )
    )

    with pytest.raises(
        ValueError,
        match="no supported ROM",
    ):
        runtime.resolve(
            archive
        )


def test_multi_rom_archive_is_deterministic(
    tmp_path,
):
    archive = _make_7z(
        tmp_path,
        "Collection.7z",
        [
            (
                "Game B.nes",
                b"B",
            ),
            (
                "Game A.nes",
                b"A",
            ),
        ],
    )

    runtime = ArchiveRuntime(
        cache_root=(
            tmp_path
            / "cache"
        )
    )

    resolved = Path(
        runtime.resolve(
            archive
        )
    )

    assert resolved.name == "Game A.nes"
    assert resolved.read_bytes() == b"A"


def test_goodset_verified_dump_is_preferred(
    tmp_path,
):
    archive = _make_7z(
        tmp_path,
        "GoodSet Game.7z",
        [
            (
                "GoodSet Game (U) [b1].nes",
                b"BAD",
            ),
            (
                "GoodSet Game (U) [!].nes",
                b"GOOD",
            ),
            (
                "GoodSet Game (J).nes",
                b"JAPAN",
            ),
        ],
    )

    runtime = ArchiveRuntime(
        cache_root=(
            tmp_path
            / "cache"
        )
    )

    resolved = Path(
        runtime.resolve(
            archive
        )
    )

    assert (
        resolved.name
        == "GoodSet Game (U) [!].nes"
    )
    assert resolved.read_bytes() == b"GOOD"


def test_goodset_bad_dump_is_deprioritized(
    tmp_path,
):
    archive = _make_7z(
        tmp_path,
        "Ranked Game.7z",
        [
            (
                "Ranked Game (U) [b1].nes",
                b"BAD",
            ),
            (
                "Ranked Game (U).nes",
                b"NORMAL",
            ),
        ],
    )

    runtime = ArchiveRuntime(
        cache_root=(
            tmp_path
            / "cache"
        )
    )

    resolved = Path(
        runtime.resolve(
            archive
        )
    )

    assert (
        resolved.name
        == "Ranked Game (U).nes"
    )
    assert resolved.read_bytes() == b"NORMAL"


def test_matching_archive_stem_wins_multi_rom(
    tmp_path,
):
    archive = _make_7z(
        tmp_path,
        "Mortal Kombat 3.7z",
        [
            (
                "Mortal Kombat 3.nes",
                b"PRIMARY",
            ),
            (
                "Mortal Kombat 3 (Alt).nes",
                b"ALT",
            ),
        ],
    )

    runtime = ArchiveRuntime(
        cache_root=(
            tmp_path
            / "cache"
        )
    )

    resolved = Path(
        runtime.resolve(
            archive
        )
    )

    assert (
        resolved.name
        == "Mortal Kombat 3.nes"
    )

    assert (
        resolved.read_bytes()
        == b"PRIMARY"
    )


def test_extraction_is_cached(
    tmp_path,
):
    archive = _make_7z(
        tmp_path,
        "Cached Game.7z",
        [
            (
                "Cached Game.nes",
                b"CACHED",
            ),
        ],
    )

    runtime = ArchiveRuntime(
        cache_root=(
            tmp_path
            / "cache"
        )
    )

    first = runtime.resolve(
        archive
    )

    with patch.object(runtime, '_extract', side_effect=AssertionError):
        second = runtime.resolve(archive)

    assert first == second


@pytest.mark.parametrize('bad_cache', [b'orig', b'WRONG!!!'])
def test_partial_and_same_length_corrupt_cache_are_rebuilt(tmp_path, bad_cache):
    archive = _make_7z(tmp_path, 'Game.7z', [('game.gen', b'original')])
    original = archive.read_bytes()
    runtime = ArchiveRuntime(cache_root=tmp_path / 'cache')
    game = Path(runtime.resolve(archive))
    game.write_bytes(bad_cache)
    assert runtime.resolve(archive) == str(game)
    assert game.read_bytes() == b'original' and archive.read_bytes() == original


@pytest.mark.parametrize('name', ['@Game.nes', '-Game.nes', 'Game?.nes', 'Game*.nes', '日本/Game.nes'])
def test_launch_selects_only_the_literal_member(tmp_path, name):
    archive = _make_7z(tmp_path, 'Game.7z', [(name, b'selected'), ('Game1.nes', b'other')])
    cache = tmp_path / 'cache'
    runtime = ArchiveRuntime(cache_root=cache)
    game = Path(runtime.resolve(archive, member=name))
    assert game.read_bytes() == b'selected'
    assert [p for p in cache.rglob('*') if p.is_file()] == [game]


@pytest.mark.parametrize('result', ['short', 'wrong', 'long', 'exit', 'timeout', 'changed'])
def test_damaged_extraction_never_replaces_cache_or_leaks_child(tmp_path, monkeypatch, result):
    from services.retroarch import archive_runtime as module
    archive = _make_7z(tmp_path, 'Game.7z', [('game.sfc', b'complete')])
    cache = tmp_path / 'cache'
    runtime = ArchiveRuntime(cache_root=cache)
    game = Path(runtime.resolve(archive))
    game.write_bytes(b'incomplete')
    original_popen = subprocess.Popen
    children = []

    def start(args, **kwargs):
        if args[1] != 'x':
            return original_popen(args, **kwargs)
        payload = {'short': b'abc', 'long': b'complete+', 'wrong': b'different'[:8]}.get(result, b'complete')
        code = f'import os,time; os.write(1, {payload!r})'
        if result == 'exit':
            code += '; raise SystemExit(2)'
        if result == 'timeout':
            code += '; os.close(1); time.sleep(20)'
        if result == 'changed':
            replacement = tmp_path / 'replacement'
            replacement.write_bytes(archive.read_bytes())
            replacement.replace(archive)
        child = original_popen([sys.executable, '-I', '-S', '-B', '-c', code], **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(module.subprocess, 'Popen', start)
    monkeypatch.setattr(module, '_EXTRACT_SECONDS', .3 if result == 'timeout' else 5)
    with pytest.raises(TimeoutError if result == 'timeout' else ValueError):
        runtime.resolve(archive)
    assert len(children) == 1 and children[0].returncode is not None
    assert game.read_bytes() == b'incomplete'
    assert [p for p in cache.rglob('*') if p.is_file()] == [game]


@pytest.mark.parametrize('linked', ['directory', 'file'])
def test_cache_links_cannot_redirect_extraction(tmp_path, linked):
    archive = _make_7z(tmp_path, 'Game.7z', [('folder/game.md', b'new')])
    runtime = ArchiveRuntime(cache_root=tmp_path / 'cache')
    folder = runtime._destination(archive) / 'folder'
    outside = tmp_path / 'outside'
    outside.mkdir()
    existing = outside / 'game.md'
    existing.write_bytes(b'old')
    if linked == 'directory':
        folder.parent.mkdir(parents=True)
        folder.symlink_to(outside)
    else:
        folder.mkdir(parents=True)
        (folder / existing.name).symlink_to(existing)
    with pytest.raises(ValueError, match='symbolic'):
        runtime.resolve(archive)
    assert existing.read_bytes() == b'old'
    assert list(outside.iterdir()) == [existing]


def test_listing_limit_precedes_parsing_or_extraction(tmp_path, monkeypatch):
    monkeypatch.setattr('services.retroarch.archive_runtime._MAX_LIST_BYTES', 8)
    archive = _make_7z(tmp_path, 'Game.7z', [('game.nes', b'x')])
    runtime = ArchiveRuntime(cache_root=tmp_path / 'cache')
    with pytest.raises(ValueError, match='exceeded'):
        runtime.resolve(archive)
    assert not runtime.cache_root.exists()


def test_ambiguous_or_linked_entries_never_become_playable():
    row = 'Path = Game.nes\nSize = 4\nAttributes = A\nEncrypted = -\nCRC = DEADBEEF'
    for changed in ['Attributes = A lrwxrwxrwx', 'Attributes = D', 'Symbolic Link = out',
                    'Hard Link = other', 'Folder = +']:
        assert not ArchiveRuntime._parse_members(row.replace('Attributes = A', changed))
    for malformed in [row + '\n\n' + row, row + '\nSize = 5', row.replace('DEADBEEF', 'bogus')]:
        with pytest.raises(ValueError):
            ArchiveRuntime._parse_members(malformed)
    assert not ArchiveRuntime._parse_members(row.replace('Encrypted = -', 'Encrypted = +'))
    assert not ArchiveRuntime._parse_members(row.replace('Size = 4', 'Size = 134217729'))


def test_missing_checksum_prohibits_reusing_unverified_cached_bytes(tmp_path):
    archive = _make_7z(tmp_path, 'Game.7z', [('game.nes', b'good')])
    runtime = ArchiveRuntime(cache_root=tmp_path / 'cache')
    game = Path(runtime.resolve(archive))
    game.write_bytes(b'bad!')
    members = runtime._parse_members('Path = game.nes\nSize = 4\nEncrypted = -\nCRC = ')
    with patch.object(runtime, '_list_members', return_value=members):
        assert Path(runtime.resolve(archive)).read_bytes() == b'good'


def test_playable_members_exposes_archive_variants(
    tmp_path,
):
    archive = _make_7z(
        tmp_path,
        "Variant Game.7z",
        [
            (
                "Variant Game (U) [!].nes",
                b"GOOD",
            ),
            (
                "Variant Game (J).nes",
                b"JAPAN",
            ),
            (
                "Variant Game (U) [h1].nes",
                b"HACK",
            ),
        ],
    )

    runtime = ArchiveRuntime(
        cache_root=(
            tmp_path
            / "cache"
        )
    )

    members = runtime.playable_members(
        archive
    )

    assert members == [
        "Variant Game (J).nes",
        "Variant Game (U) [!].nes",
        "Variant Game (U) [h1].nes",
    ] or sorted(members) == sorted(
        [
            "Variant Game (J).nes",
            "Variant Game (U) [!].nes",
            "Variant Game (U) [h1].nes",
        ]
    )


def test_preferred_member_exposes_default_variant(
    tmp_path,
):
    archive = _make_7z(
        tmp_path,
        "Variant Game.7z",
        [
            (
                "Variant Game (J).nes",
                b"JAPAN",
            ),
            (
                "Variant Game (U) [!].nes",
                b"GOOD",
            ),
            (
                "Variant Game (U) [h1].nes",
                b"HACK",
            ),
        ],
    )

    runtime = ArchiveRuntime(
        cache_root=(
            tmp_path
            / "cache"
        )
    )

    assert (
        runtime.preferred_member(
            archive
        )
        == "Variant Game (U) [!].nes"
    )


def test_playable_members_rejects_unsafe_archive_paths(
    tmp_path,
):
    archive = tmp_path / "Unsafe Members.7z"
    archive.write_bytes(b"archive")

    runtime = ArchiveRuntime(
        cache_root=tmp_path / "cache",
        executable="7z",
    )

    members = [
        "Safe Game (U) [!].nes",
        "nested/Safe Game (J).nes",
        "../escape.nes",
        "nested/../../escape.nes",
        "/tmp/absolute.nes",
        r"C:\temp\drive.nes",
        r"\\server\share\unc.nes",
        r"..\backslash-escape.nes",
    ]

    with patch.object(
        runtime,
        "_list_members",
        return_value=members,
    ):
        assert runtime.playable_members(
            archive
        ) == [
            "Safe Game (U) [!].nes",
            "nested/Safe Game (J).nes",
        ]


def test_preferred_member_cannot_select_unsafe_variant(
    tmp_path,
):
    archive = tmp_path / "Ranked Game.7z"
    archive.write_bytes(b"archive")

    runtime = ArchiveRuntime(
        cache_root=tmp_path / "cache",
        executable="7z",
    )

    members = [
        "../Ranked Game (U) [!].nes",
        "Ranked Game (U) [b1].nes",
    ]

    with patch.object(
        runtime,
        "_list_members",
        return_value=members,
    ):
        assert runtime.preferred_member(
            archive
        ) == "Ranked Game (U) [b1].nes"


def test_resolve_refuses_archive_with_only_unsafe_rom_members(
    tmp_path,
):
    archive = tmp_path / "Unsafe Only.7z"
    archive.write_bytes(b"archive")

    runtime = ArchiveRuntime(
        cache_root=tmp_path / "cache",
        executable="7z",
    )

    members = [
        "../escape.nes",
        r"..\escape-too.nes",
        "/tmp/absolute.nes",
        r"C:\temp\drive.nes",
        r"\\server\share\unc.nes",
    ]

    with patch.object(
        runtime,
        "_list_members",
        return_value=members,
    ):
        with pytest.raises(
            ValueError,
            match="contains no supported ROM content",
        ):
            runtime.resolve(archive)


@pytest.mark.parametrize(
    "member",
    [
        "../escape.nes",
        "nested/../../escape.nes",
        "/tmp/absolute.nes",
        r"C:\temp\drive.nes",
        r"\\server\share\unc.nes",
        r"..\backslash-escape.nes",
    ],
)
def test_archive_member_path_safety_rejects_escape_forms(
    member,
):
    assert (
        ArchiveRuntime._member_is_safe(member)
        is False
    )


@pytest.mark.parametrize(
    "member",
    [
        "Game.nes",
        "nested/Game.nes",
        "nested/deeper/Game.sfc",
    ],
)
def test_archive_member_path_safety_accepts_relative_members(
    member,
):
    assert (
        ArchiveRuntime._member_is_safe(member)
        is True
    )


def test_resolve_can_extract_explicit_archive_member(tmp_path):
    preferred = 'Variant Game (U) [!].nes'
    selected = 'Variant Game (J).nes'
    archive = _make_7z(tmp_path, 'Variant Game.7z', [(preferred, b'usa'), (selected, b'rom')])
    runtime = ArchiveRuntime(cache_root=tmp_path / 'cache')
    assert runtime.preferred_member(archive) == preferred
    resolved = Path(runtime.resolve(archive, member=selected))
    assert resolved.name == selected
    assert resolved.read_bytes() == b'rom'
    assert not resolved.with_name(preferred).exists()


def test_resolve_rejects_unknown_explicit_archive_member(
    tmp_path,
):
    archive = tmp_path / "Variant Game.7z"
    archive.write_bytes(b"archive")

    runtime = ArchiveRuntime(
        cache_root=tmp_path / "cache",
        executable="7z",
    )

    with patch.object(
        runtime,
        "_list_members",
        return_value=[
            "Variant Game (U) [!].nes",
            "Variant Game (J).nes",
        ],
    ):
        with pytest.raises(
            ValueError,
            match="not playable or is not present",
        ):
            runtime.resolve(
                archive,
                member="Variant Game (E).nes",
            )


def test_resolve_rejects_unsafe_explicit_archive_member(
    tmp_path,
):
    archive = tmp_path / "Variant Game.7z"
    archive.write_bytes(b"archive")

    runtime = ArchiveRuntime(
        cache_root=tmp_path / "cache",
        executable="7z",
    )

    with patch.object(
        runtime,
        "_list_members",
        return_value=[
            "Variant Game (U) [!].nes",
        ],
    ):
        with pytest.raises(
            ValueError,
            match="unsafe path",
        ):
            runtime.resolve(
                archive,
                member="../Variant Game (U) [!].nes",
            )


def test_preferred_from_members_reuses_existing_listing(
    tmp_path,
):
    archive = tmp_path / "Variant Game.7z"
    archive.write_bytes(b"archive")

    runtime = ArchiveRuntime()

    members = [
        "Variant Game (U) [b1].nes",
        "Variant Game (J) [!].nes",
        "Variant Game (U) [!].nes",
    ]

    selected = runtime.preferred_from_members(
        archive,
        members,
    )

    assert selected == "Variant Game (U) [!].nes"


def test_preferred_from_members_filters_unsafe_members(
    tmp_path,
):
    archive = tmp_path / "Variant Game.7z"
    archive.write_bytes(b"archive")

    runtime = ArchiveRuntime()

    selected = runtime.preferred_from_members(
        archive,
        [
            "../Variant Game (U) [!].nes",
            "Variant Game (E) [!].nes",
        ],
    )

    assert selected == "Variant Game (E) [!].nes"


def test_preferred_from_members_rejects_nonplayable_members(
    tmp_path,
):
    archive = tmp_path / "Variant Game.7z"
    archive.write_bytes(b"archive")

    runtime = ArchiveRuntime()

    selected = runtime.preferred_from_members(
        archive,
        [
            "README.txt",
            "manual.pdf",
        ],
    )

    assert selected == ""
