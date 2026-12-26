from dataclasses import replace

import pytest

from services.libretro_runtime.core_acquisition import PinnedCoreArtifact
from services.libretro_runtime.core_selection import ResolvedContent, select_direct_candidate


NES = 'platform.nintendo.nes'
SNES = 'platform.nintendo.snes'
GENESIS = 'platform.sega.genesis'
MASTER_SYSTEM = 'platform.sega.master.system'
EDITION = 'local-file:748fe47c-6c2d-4d6d-8bc4-a14a8f3ae41c'
CORE_SHA = 'a' * 64
CONTENT_SHA = 'b' * 64


def core(name):
    return PinnedCoreArtifact(f'{name}_libretro.so', 32768, CORE_SHA)


def loose(filename='fixture.nes'):
    source = f'/library/{filename}'
    edition = {'name': 'Selected edition', 'rom': source, 'local_file_id': EDITION}
    return edition, ResolvedContent(source, '', source, CONTENT_SHA)


def archived(member='Rev B/fixture.sfc'):
    source = '/library/fixture pack.7z'
    edition = {'rom': source, 'local_file_id': EDITION}
    return edition, ResolvedContent(source, member, f'/cache/extracted/{member}', CONTENT_SHA)


@pytest.mark.parametrize(('platform', 'filename', 'name'), [
    (NES, 'fixture.NES', 'fceumm'),
    (SNES, 'fixture.sfc', 'snes9x'),
    (SNES, 'fixture.smc', 'snes9x'),
    (GENESIS, 'fixture.gen', 'genesis_plus_gx'),
    (GENESIS, 'fixture.md', 'genesis_plus_gx'),
    (GENESIS, 'fixture.bin', 'genesis_plus_gx'),
    (MASTER_SYSTEM, 'fixture.sms', 'genesis_plus_gx'),
    ('platform.sega.game.gear', 'fixture.gg', 'genesis_plus_gx'),
])
def test_keeps_the_explicit_edition_and_pins_for_each_platform(platform, filename, name):
    edition, observation = loose(filename)
    artifact = core(name)
    candidate = select_direct_candidate(platform, edition, observation, artifact)
    edition['rom'] = '/library/other edition.nes'
    edition['local_file_id'] = 'changed'
    assert candidate.platform_id == platform
    assert candidate.local_file_id == EDITION
    assert candidate.content == observation
    assert candidate.core == artifact


def test_persists_the_exact_selected_archive_and_member_after_resolution():
    edition, observation = archived()
    candidate = select_direct_candidate(
        SNES, edition, observation, core('snes9x'), archive_member='Rev B/fixture.sfc',
    )
    assert candidate.local_file_id == EDITION
    assert candidate.content.source_path == '/library/fixture pack.7z'
    assert candidate.content.archive_member == 'Rev B/fixture.sfc'
    assert candidate.content.path == '/cache/extracted/Rev B/fixture.sfc'
    assert candidate.content.sha256 == CONTENT_SHA


@pytest.mark.parametrize(('platform', 'filename', 'name'), [
    (NES, 'fixture.nes', 'snes9x'),
    (GENESIS, 'fixture.gen', 'snes9x'),
    (MASTER_SYSTEM, 'fixture.gen', 'genesis_plus_gx'),
    (GENESIS, 'fixture.sms', 'genesis_plus_gx'),
    (SNES, 'fixture.bin', 'snes9x'),
    (GENESIS, 'fixture.chd', 'genesis_plus_gx'),
    ('platform.sega.game.gear', 'fixture.sms', 'genesis_plus_gx'),
    ('platform.sega.saturn', 'fixture.gg', 'genesis_plus_gx'),
    ('NES', 'fixture.nes', 'fceumm'),
])
def test_rejects_foreign_platform_suffix_or_core(platform, filename, name):
    edition, observation = loose(filename)
    with pytest.raises(ValueError, match='platform'):
        select_direct_candidate(platform, edition, observation, core(name))


@pytest.mark.parametrize('edition', [
    {}, {'rom': '/library/fixture.nes'}, {'local_file_id': EDITION},
    {'rom': '/library/fixture.nes', 'local_file_id': 42},
    {'rom': '/library/fixture.nes', 'local_file_id': ' '},
    {'rom': '/library/../fixture.nes', 'local_file_id': EDITION},
])
def test_rejects_inherited_or_invalid_editions(edition):
    _, observation = loose()
    with pytest.raises(ValueError, match='explicit physical Library edition'):
        select_direct_candidate(NES, edition, observation, core('fceumm'))


@pytest.mark.parametrize('replacement', [
    {'source_path': '/library/different.nes'},
    {'path': '/library/different.nes'},
    {'sha256': 'bad'},
    {'archive_member': 'fixture.nes'},
])
def test_rejects_loose_observation_substitution(replacement):
    edition, observation = loose()
    with pytest.raises(ValueError):
        select_direct_candidate(NES, edition, replace(observation, **replacement), core('fceumm'))


@pytest.mark.parametrize('replacement', [
    {'archive_member': 'Rev A/fixture.sfc'},
    {'path': '/cache/extracted/Rev A/fixture.sfc'},
    {'path': '/cache/extracted/other/fixture.sfc'},
    {'source_path': '/library/same title different edition.7z'},
])
def test_cannot_rebind_an_archive_member_to_another_prepared_file(replacement):
    edition, observation = archived()
    with pytest.raises(ValueError):
        select_direct_candidate(
            SNES, edition, replace(observation, **replacement), core('snes9x'),
            archive_member='Rev B/fixture.sfc',
        )


@pytest.mark.parametrize('member', [
    '', '../fixture.sfc', '/fixture.sfc', 'Rev B//fixture.sfc',
    'C:/fixture.sfc', 'Rev B\\fixture.sfc',
])
def test_rejects_missing_or_noncanonical_archive_member(member):
    edition, observation = loose()  # Safe paths even when the selected member is invalid.
    edition['rom'] = '/library/fixture.7z'
    observation = ResolvedContent(edition['rom'], member, observation.path, CONTENT_SHA)
    with pytest.raises(ValueError, match='canonical relative archive member'):
        select_direct_candidate(SNES, edition, observation, core('snes9x'), archive_member=member)
