from dataclasses import replace

import pytest

from services.libretro_runtime.core_acquisition import PinnedCoreArtifact
from services.libretro_runtime.core_profiles import CoreBuildPin, NativeContentMode, core_profile_for
from services.libretro_runtime.core_selection import ResolvedContent, select_direct_candidate
from services.libretro_runtime.models import LaunchRequest, SOURCE_COMMIT


NES = 'platform.nintendo.nes'
SNES = 'platform.nintendo.snes'
GENESIS = 'platform.sega.genesis'
MASTER_SYSTEM = 'platform.sega.master.system'
SNES_COMMIT = '185488cd83aaf274752a742c94d45561cbecb7af'
GENESIS_COMMIT = 'f2b40ca6c97b2ff7f70d3c00d7ace84200bb31eb'
GENESIS_EXTENSIONS = 'm3u|mdx|md|smd|gen|bin|cue|iso|chd|bms|sms|gg|sg|68k|sgd'
CONTENT_SHA = 'a' * 64
CORE_SHA = 'b' * 64
MANIFEST_SHA = 'c' * 64
PLAN_IDENTITIES = {
    'runtime_tree_sha256': 'd' * 64,
    'worker_source_sha256': 'e' * 64,
    'admission_receipt_sha256': 'f' * 64,
}


@pytest.mark.parametrize(
    ('platform', 'identity', 'name', 'commit', 'suffixes', 'extensions', 'mode', 'rate', 'device'), [
        (NES, 'fceumm', 'FCEUmm', SOURCE_COMMIT, ('.nes', '.unf', '.unif'), 'fds|nes|unf|unif',
         NativeContentMode.FULL_PATH, 48000, 513),
        (SNES, 'snes9x', 'Snes9x', SNES_COMMIT, ('.sfc', '.smc'), 'smc|sfc|swc|fig|bs|st',
         NativeContentMode.BUFFER, 32040, 1),
        (GENESIS, 'genesis_plus_gx', 'Genesis Plus GX', GENESIS_COMMIT, ('.bin', '.gen', '.md', '.smd'),
         GENESIS_EXTENSIONS, NativeContentMode.FULL_PATH, 44100, 257),
        (MASTER_SYSTEM, 'genesis_plus_gx', 'Genesis Plus GX', GENESIS_COMMIT, ('.sms',),
         GENESIS_EXTENSIONS, NativeContentMode.FULL_PATH, 44100, 769),
    ],
)
def test_exact_core_profiles(platform, identity, name, commit, suffixes, extensions, mode, rate, device):
    profile = core_profile_for(platform)
    assert profile.core_id == identity
    assert profile.filename == f'{identity}_libretro.so'
    assert profile.library_name == name
    assert profile.source_commit == commit
    assert profile.content_suffixes == frozenset(suffixes)
    assert profile.advertised_extensions == extensions
    assert profile.content_mode is mode
    assert profile.sample_rate_hz == rate
    assert profile.port_zero_device == device
    profile.verify_metadata(library_name=name, valid_extensions=extensions,
                            need_fullpath=mode is NativeContentMode.FULL_PATH,
                            block_extract=False, sample_rate=float(rate))


@pytest.mark.parametrize('changes', [
    {'library_name': 'Genesis Plus GX'},
    {'library_name': b'Snes9x'},
    {'valid_extensions': 'smc|sfc'},
    {'valid_extensions': 'smc|sfc|swc|fig|bs|st|zip'},
    {'need_fullpath': True},
    {'need_fullpath': 0},
    {'block_extract': True},
    {'block_extract': 0},
    {'sample_rate': 48000},
    {'sample_rate': 32000},
    {'sample_rate': '32040'},
    {'sample_rate': float('nan')},
])
def test_rejects_metadata_other_than_the_pinned_profile(changes):
    profile = core_profile_for(SNES)
    observed = {
        'library_name': 'Snes9x', 'valid_extensions': 'smc|sfc|swc|fig|bs|st',
        'need_fullpath': False, 'block_extract': False, 'sample_rate': 32040.0,
    }
    with pytest.raises(ValueError, match='metadata differs'):
        profile.verify_metadata(**(observed | changes))


def selected(platform=NES, extension='.nes', member=''):
    profile = core_profile_for(platform)
    source = '/library/edition.7z' if member else f'/library/edition{extension}'
    edition = {'rom': source, 'local_file_id': 'local-edition-63'}
    resolved = ResolvedContent(source, member, f'/cache/{member}' if member else source, CONTENT_SHA)
    artifact = PinnedCoreArtifact(profile.filename, 32768, CORE_SHA)
    build = CoreBuildPin(artifact, profile.source_commit, MANIFEST_SHA)
    return select_direct_candidate(platform, edition, resolved, artifact, archive_member=member), build


def request():
    return LaunchRequest('frozen-run', '/d1/core/fceumm_libretro.so', CORE_SHA, '/d1/content/fixture.nes',
                         CONTENT_SHA, '/d1/system', '/d1/save', MANIFEST_SHA)


def test_selected_nes_candidate_binds_to_the_original_v1_launch_plan():
    candidate, build = selected()
    original_request = request()
    plan = candidate.bind_v1_plan(original_request, build, **PLAN_IDENTITIES)
    assert plan.request is original_request
    assert plan.library_content_sha256 == candidate.content.sha256
    assert plan.requirements()['core_sha256'] == candidate.core.sha256
    assert plan.requirements()['build_manifest_sha256'] == build.manifest_sha256
    assert candidate.local_file_id == 'local-edition-63'
    assert type(plan.sha256) is str and len(plan.sha256) == 64


@pytest.mark.parametrize('changes', [
    {'core_sha256': '1' * 64},
    {'content_sha256': '1' * 64},
    {'source_commit': SNES_COMMIT},
    {'build_manifest_sha256': '1' * 64},
    {'core_path': '/d1/core/snes9x_libretro.so'},
    {'content_path': '/d1/content/fixture.sfc'},
    {'content_path': '/home/elsewhere/fixture.nes'},
])
def test_v1_plan_rejects_substituted_request_artifacts(changes):
    candidate, build = selected()
    with pytest.raises(ValueError):
        candidate.bind_v1_plan(replace(request(), **changes), build, **PLAN_IDENTITIES)


@pytest.mark.parametrize('changes', [
    {'source_commit': GENESIS_COMMIT},
    {'manifest_sha256': 'invalid'},
    {'artifact': PinnedCoreArtifact('snes9x_libretro.so', 32768, CORE_SHA)},
    {'artifact': PinnedCoreArtifact('fceumm_libretro.so', 32769, CORE_SHA)},
    {'artifact': PinnedCoreArtifact('fceumm_libretro.so', 32768, '9' * 64)},
])
def test_selected_artifact_must_match_the_approved_build_exactly(changes):
    candidate, build = selected()
    with pytest.raises(ValueError, match='build identity differs'):
        candidate.profile.verify_build(candidate.core, replace(build, **changes))


@pytest.mark.parametrize(('platform', 'extension', 'member'), [
    (SNES, '.sfc', ''),
    (GENESIS, '.md', ''),
    (MASTER_SYSTEM, '.sms', ''),
    (NES, '.unif', ''),
    (NES, '.nes', 'Edition A/fixture.nes'),
])
def test_candidate_profile_does_not_extend_v1_admission(platform, extension, member):
    candidate, build = selected(platform, extension, member)
    candidate.profile.verify_build(candidate.core, build)
    with pytest.raises(ValueError, match='v1 worker admits only loose FCEUmm NES content'):
        candidate.bind_v1_plan(request(), build, **PLAN_IDENTITIES)
