"""Regular-app Core Manager. All native play is outside this offline suite."""
import json
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QFileDialog

import app
from config import ConfigLoader
from services.emulators import core_manager as manager, trial_runtime
from services.emulators.models import (
    DIRECT, DIRECT_PLATFORMS, GAME_GEAR, GENESIS, MASTER_SYSTEM, NES, RETROARCH, SNES,
    SG1000, SNES9X, selected_backend, selected_route,
)
from services.libretro_runtime import desktop_catalog
from services.libretro_runtime.core_profiles import profile_for_route, profiles_for, route_key
from services.retroarch.core_resolver import core_suffix


@pytest.fixture
def screen(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    for key in ('HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME'):
        monkeypatch.setenv(key, str(tmp_path/key))
    monkeypatch.setattr(ConfigLoader, 'desktop_trial', False)
    loader = ConfigLoader()
    loader.runtime_file.parent.mkdir(parents=True)
    cores = tmp_path/'RetroArch'
    cores.mkdir()
    loader.runtime_file.write_text(json.dumps({
        'library': {'sources': []},
        'retroarch': {'executable': '/usr/bin/true', 'cores': {'directory': str(cores)}},
        'emulation': {'preferred_player': RETROARCH, 'snes_backend': SNES9X, 'libretro_direct_platforms': [NES]},
        'unknown': {'preserve': 42},
    }))
    qt = QApplication.instance() or QApplication([])
    monkeypatch.setattr(trial_runtime, 'environment', lambda: {})
    monkeypatch.setattr(trial_runtime, 'Sandbox', Mock(side_effect=AssertionError('Unexpected play')))
    monkeypatch.setattr(trial_runtime, 'verified_core', Mock(side_effect=FileNotFoundError('uninstalled')))
    window = app.create_window()
    window.resize(800, 600)
    window.show()
    try:
        window.pages.show_page('Core Manager')
        qt.processEvents()
        yield window, window.core_manager, loader
    finally:
        window.close()
        window.deleteLater()
        qt.processEvents()


def test_managed_download_filter_uses_metadata_only_and_distinguishes_installed(screen, monkeypatch):
    from hashlib import sha256
    from services.emulators import core_source

    window, page, loader = screen
    initial = loader.runtime_file.read_bytes()
    pin = desktop_catalog.entry(GENESIS).artifact
    folder = core_source.access_home()
    folder.mkdir(mode=0o700, parents=True)
    index = json.dumps({pin.sha256: [pin.filename, pin.size]}).encode()
    # No credentials in this profile. Browsing must never contact the source.
    for name, data in [('inventory.json', index), ('connection.json', json.dumps(dict(
            port=24681, server='1'*64, client='2'*64, inventory=sha256(index).hexdigest())).encode())]:
        (folder/name).write_bytes(data)
        (folder/name).chmod(0o600)
    monkeypatch.setattr(core_source.Connection, 'credentials', lambda _: pytest.fail('Read a key'))
    monkeypatch.setattr('ui.pages.core_manager.request_core', lambda *a, **kw: pytest.fail('Transfer'))
    page.refresh.click()
    page.scope.setCurrentIndex(page.scope.findData('managed_downloads'))
    assert page.list.count() == 1 and page._active.identifier == 'genesis_plus_gx'
    assert 'Download on first Play' in page.list.item(0).text()
    assert '1 on demand' in page.intro.text()
    for system in (GENESIS, MASTER_SYSTEM):
        page.system_filter.setCurrentIndex(page.system_filter.findData(system))
        assert page.list.count() == 1 and page.system.currentData() == system
        assert page.on_play.isVisible()
    page.system_filter.setCurrentIndex(page.system_filter.findData(NES))
    assert page.list.count() == 0
    page.system_filter.setCurrentIndex(0)
    monkeypatch.setattr(window.emulator_session, 'managed_core_installed', lambda key: True)
    page.refresh.click()
    assert page.list.count() == 0
    assert 'on demand' not in page.intro.text()
    assert loader.runtime_file.read_bytes() == initial
    trial_runtime.Sandbox.assert_not_called()


def test_managed_download_filter_leaves_import_available_with_broken_source(screen):
    from services.emulators import core_source

    _, page, loader = screen
    initial = loader.runtime_file.read_bytes()
    folder = core_source.access_home()
    folder.mkdir(mode=0o700, parents=True)
    (folder/'connection.json').write_bytes(b'{')
    (folder/'connection.json').chmod(0o600)
    page.refresh.click()
    page.scope.setCurrentIndex(page.scope.findData('managed_downloads'))
    assert page.list.count() == 0
    page.scope.setCurrentIndex(page.scope.findData('direct'))
    page.system_filter.setCurrentIndex(page.system_filter.findData(GENESIS))
    assert page.choose_file.isVisible() and page.on_play.isHidden()
    assert 'Check the managed core server' in page.installation.text()
    assert loader.runtime_file.read_bytes() == initial


def test_local_index_is_unique_and_contains_all_reviewed_console_routes():
    records = manager.catalog()
    assert {item.identifier for item in records} == set(manager.CORE_NAMES)
    assert len(records) == len(manager.CORE_NAMES)
    gx, = [core for core in records if core.identifier == 'genesis_plus_gx']
    for query in ('Genesis Plus GX', 'mega drive', 'master system', 'Sega SMS', 'game gear', 'SG-1000'):
        assert manager.matches(gx, query)
    assert not manager.matches(gx, 'Genesis 32X')
    assert set(gx.direct) == {GENESIS, MASTER_SYSTEM, GAME_GEAR, SG1000}
    assert set(gx.direct) < {c.platform for c in gx.consoles}
    assert {key for c in records for key in c.direct} == set(desktop_catalog.PLATFORMS)
    for key, _ in DIRECT_PLATFORMS:
        assert manager.verified_for_direct_play(key)
        assert desktop_catalog.entry(key).artifact.filename == manager.core_profile_for(key).filename
    sg, = [core for core in records if core.identifier == 'gearsystem']
    assert set(sg.direct) == {MASTER_SYSTEM, GAME_GEAR, SG1000}
    assert manager.verified_for_direct_play('platform.sega.sc3000')
    assert 'platform.sega.sc3000' not in sg.direct
    assert not manager.verified_for_direct_play('libretro.sega.sega.cd.mega.cd')


def test_mixed_case_catalog_ids_use_exact_local_filenames():
    from services.emulators.models import GB, GBC
    from services.retroarch.system_index import CORE_NAMES as upstream
    row, = (core for core in manager.catalog() if core.identifier == 'doublecherrygb')
    assert row.name == upstream['DoubleCherryGB']
    assert set(row.direct) == {GB, GBC}
    assert manager.matches(row, 'DoubleCherryGB', platform=GBC)
    filename = desktop_catalog.entry(route_key(GB, row.identifier)).artifact.filename
    assert filename == 'doublecherrygb_libretro.so'
    assert desktop_catalog.entry(route_key(GBC, row.identifier)).artifact.filename == filename


@pytest.mark.parametrize('size', [512, 8192, 32768, 65536, 131072, 262144, 524288, 1048576, 8388608])
def test_nds_chip_selection_is_limited_to_cold_restore(monkeypatch, size):
    from services.emulators.models import NDS
    from services.libretro_runtime import abi
    from services.libretro_runtime.core import CoreSession

    target = CoreSession(desktop_catalog._request(route_key(NDS, 'noods')))
    target.phase, target.frames = 'prepared', 0
    lookup = Mock(return_value=1024)
    capacity = Mock(return_value=size)
    monkeypatch.setattr(abi, 'persistence_function',
                        lambda _lib, symbol: {'retro_get_memory_data': lookup, 'retro_get_memory_size': capacity}[symbol])
    assert target._sram_region(size) == (1024, size)
    lookup.assert_called_once_with(size << 8)
    capacity.assert_called_once_with(size << 8)
    assert target._sram_region(terminal=True) == (1024, size)
    lookup.assert_called_with(abi.RETRO_MEMORY_SAVE_RAM)
    lookup.reset_mock()
    capacity.return_value = size // 2
    with pytest.raises(ValueError, match='does not match'):
        target._sram_region(size)
    lookup.assert_not_called()
    capacity.reset_mock()
    with pytest.raises(ValueError, match='Unknown DS'):
        target._sram_region(size - 1)
    with pytest.raises(RuntimeError, match='first frame'):
        target._sram_region(size, terminal=True)
    target.frames = 1
    with pytest.raises(RuntimeError, match='first frame'):
        target._sram_region(size)
    capacity.assert_not_called()


def test_template_pin_required_even_if_installed(monkeypatch):
    assert manager.verified_in_game_save(GENESIS)
    monkeypatch.setattr(desktop_catalog, 'template_digest', lambda key: 'a'*64)
    assert not manager.verified_for_direct_play(GENESIS)
    assert not manager.verified_in_game_save(GENESIS)


def test_scan_never_loads_or_walks_links(tmp_path):
    outside = tmp_path/'other'
    inside = tmp_path/'cores'
    for folder in (inside, inside/'extra', outside):
        folder.mkdir()
    name = 'genesis_plus_gx_libretro'+core_suffix()
    for folder in (inside, inside/'extra', outside):
        (folder/name).write_bytes(b'not executable')
    (inside/'link').symlink_to(outside, target_is_directory=True)
    (inside/('fceumm_libretro'+core_suffix())).symlink_to(outside/name)
    (inside/('snes9x_libretro'+core_suffix())).touch()
    scan = manager.retroarch_files(str(inside))
    assert scan.problem == ''
    assert scan.files == {'genesis_plus_gx': tuple(sorted([inside/name, inside/'extra'/name]))}
    for invalid in ('', 'relative', str(inside/'link'), '/', str(tmp_path/'missing')):
        assert manager.retroarch_files(invalid).problem
    with pytest.raises(InterruptedError):
        manager.retroarch_files(str(inside), canceled=lambda: True)


def test_scan_error_withholds_partial_list(tmp_path, monkeypatch):
    name = 'fceumm_libretro'+core_suffix()
    (tmp_path/name).write_bytes(b'found')

    def partial(path, *, onerror, followlinks):
        yield path, [], [name]
        onerror(PermissionError('denied'))

    monkeypatch.setattr(manager.os, 'walk', partial)
    result = manager.retroarch_files(str(tmp_path))
    assert result.problem and result.files == {}


def test_no_automatic_action_and_stale_folder_results_ignored(screen, monkeypatch):
    window, page, loader = screen
    session = window.emulator_session
    start = loader.runtime_file.read_bytes()
    downloads, installs = Mock(), Mock()
    monkeypatch.setattr(session, 'request_managed_core', downloads)
    monkeypatch.setattr(session, 'import_managed_core', installs)
    page.search.setText('Genesis Plus GX')
    assert page._active.identifier == 'genesis_plus_gx'
    assert page.choose_file.isVisible() and page.download.isHidden() and not page.change.isEnabled()
    assert page.system.count() == 4
    page.details.click()
    assert desktop_catalog.entry(GENESIS).artifact.sha256 in page.pin.text()
    page.system.setCurrentIndex(page.system.findData(MASTER_SYSTEM))
    assert page.pin.isHidden() and '.sms' in page.build.text()
    assert 'In-game saves and save states restored' in page.validation.text()
    page.system.setCurrentIndex(page.system.findData(SG1000))
    assert 'Save states restored. In-game saves unverified' in page.validation.text()
    assert not manager.verified_in_game_save('platform.sega.sg1000@genesis_plus_gx')
    # jgenesis exposes a zeroed memory bank for this non-battery SG-1000
    # program. Round-tripping it proves no in-game write.
    assert not manager.verified_in_game_save('platform.sega.sg1000@jgenesis')
    assert manager.verified_in_game_save('platform.sega.master.system@jgenesis')
    page.scope.setCurrentIndex(page.scope.findData('installed'))
    assert not page.list.count() and not page.direct_card.isVisible()
    page.scope.setCurrentIndex(page.scope.findData('all'))
    page.search.setText('Sega CD')
    assert page.list.count()
    assert page.direct_card.isHidden() and 'Catalog only' in page.restriction.text()
    page.search.setText('not a real console 88888')
    assert not page.list.count() and page.name.text() == 'No matches'
    page.search.clear()
    page.scope.setCurrentIndex(page.scope.findData('retroarch'))
    token = page._scan
    page.cancel()
    page._scan = Event()
    fake = manager.FolderScan({'fceumm': (Path('/other/fceumm_libretro.so'),)})
    page._accept_files(token, fake)
    assert not page.list.count()
    page._accept_files(page._scan, fake)
    assert page.list.count() == 1 and page.choose_file.isVisible()
    assert 'separate' in page.local.text()
    page.refresh.click()
    downloads.assert_not_called()
    installs.assert_not_called()
    assert loader.runtime_file.read_bytes() == start
    assert not session.process_running()
    trial_runtime.Sandbox.assert_not_called()


def test_changing_one_console_keeps_other_players_and_settings(screen):
    window, page, loader = screen
    trial_runtime.verified_core.side_effect = None
    page.refresh.click()
    page.search.setText('Genesis Plus GX')
    page.system.setCurrentIndex(page.system.findData(MASTER_SYSTEM))
    assert page.change.isEnabled() and page.choose_file.isHidden()
    assert page.system.currentData() == MASTER_SYSTEM
    page.change.click()
    now = loader.load()
    assert selected_backend(now, MASTER_SYSTEM) == DIRECT
    assert selected_backend(now, GENESIS) == selected_backend(now, GAME_GEAR) == RETROARCH
    assert selected_backend(now, NES) == DIRECT and selected_backend(now, SNES) == SNES9X
    assert now['unknown']['preserve'] == 42
    assert page.change.text() == 'Use RetroArch'
    trial_runtime.verified_core.side_effect = FileNotFoundError('missing')
    page.refresh.click()
    assert page.change.isEnabled()
    page.change.click()
    assert selected_backend(loader.load(), MASTER_SYSTEM) == RETROARCH
    page.search.setText('Snes9x')
    trial_runtime.verified_core.side_effect = None
    page.refresh.click()
    assert 'Snes9x standalone' in page.mode.text()
    page.change.click()
    assert selected_backend(loader.load(), SNES) == DIRECT
    page.change.click()
    assert selected_backend(loader.load(), SNES) == SNES9X


def test_exact_file_import_is_separate_from_selection(screen, tmp_path, monkeypatch):
    window, page, loader = screen
    session = window.emulator_session
    received = Mock()
    monkeypatch.setattr(session, 'import_managed_core', received)
    start = loader.runtime_file.read_bytes()
    page.search.setText('Genesis Plus GX')
    choice = tmp_path/'chosen.so'
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *args: ('', ''))
    page.choose_file.click()
    received.assert_not_called()

    def switch_during_choice(*args):
        page.system.setCurrentIndex(page.system.findData(MASTER_SYSTEM))
        return str(choice), ''

    monkeypatch.setattr(QFileDialog, 'getOpenFileName', switch_during_choice)
    page.choose_file.click()
    received.assert_not_called()
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *args: (str(choice), ''))
    received.side_effect = ValueError('wrong SHA-256')
    page.choose_file.click()
    received.assert_called_once_with(MASTER_SYSTEM, choice)
    assert 'wrong SHA-256' in page.feedback.text()
    assert loader.runtime_file.read_bytes() == start
    trial_runtime.Sandbox.assert_not_called()


def test_unknown_or_changed_pin_never_enables_player(screen, monkeypatch):
    _, page, loader = screen
    trial_runtime.verified_core.side_effect = None
    page.search.setText('Genesis Plus GX')
    page.refresh.click()
    assert page.change.isEnabled()
    original = loader.runtime_file.read_bytes()
    monkeypatch.setattr(manager, 'verified_for_direct_play', lambda platform: False)
    page.change.click()
    assert loader.runtime_file.read_bytes() == original
    page.refresh.click()
    assert 'pending' in page.validation.text() and not page.change.isEnabled()
    assert 'Ready to play' not in page.installation.text()


def test_console_search_shows_only_the_relevant_direct_routes(screen):
    _, page, loader = screen
    original = loader.runtime_file.read_bytes()
    page.scope.setCurrentIndex(page.scope.findData('direct'))
    for query, platform in [('Master System', MASTER_SYSTEM), ('Game Gear', GAME_GEAR),
                            ('Mega Drive', GENESIS), ('NES', NES), ('SNES', SNES)]:
        page.search.setText(query)
        assert page.list.count() == len(profiles_for(platform))
        assert {page.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(page.list.count())} == {
            p.core_id for p in profiles_for(platform)}
        assert page.system.currentData() == platform
        assert page.direct_card.isVisible()
    page.search.setText('Sega CD')
    assert not page.list.count()
    page.scope.setCurrentIndex(page.scope.findData('all'))
    assert page.list.count() > 0
    assert page.direct_card.isHidden() and page.system.currentData() is None
    assert 'Catalog only' in page.restriction.text()
    page.change.click()
    assert loader.runtime_file.read_bytes() == original
    trial_runtime.Sandbox.assert_not_called()


def test_changed_settings_between_click_and_publication_do_not_get_overwritten(screen, monkeypatch):
    _, page, loader = screen
    trial_runtime.verified_core.side_effect = None
    page.search.setText('Master System')
    page.refresh.click()
    assert page.change.isEnabled()
    writer = page._settings.settings_service.config_writer
    previous = writer.update
    expected = {}

    def concurrent_write(overrides, **kw):
        previous({'emulation': {'libretro_direct_platforms': [NES, GAME_GEAR]}})
        expected['bytes'] = loader.runtime_file.read_bytes()
        previous(overrides, **kw)

    monkeypatch.setattr(writer, 'update', concurrent_write)
    page.change.click()
    assert 'another window' in page.feedback.text()
    assert loader.runtime_file.read_bytes() == expected['bytes']
    assert selected_backend(loader.load(), MASTER_SYSTEM) == RETROARCH


def test_pending_checkbox_and_filtered_settings_do_not_change_other_systems(screen):
    _, page, loader = screen
    trial_runtime.verified_core.side_effect = None
    page.refresh.click()
    settings = page._settings
    settings.managed_filter.setText('Game Gear')
    assert settings.direct_platforms[NES].isHidden()
    settings.direct_platforms[GAME_GEAR].click()
    page.search.setText('Master System')
    page.change.click()
    assert settings.direct_platforms[GAME_GEAR].isChecked()
    assert selected_backend(loader.load(), GAME_GEAR) == RETROARCH
    assert selected_backend(loader.load(), MASTER_SYSTEM) == DIRECT
    settings.settings_service.config_writer.update({'emulation': {'libretro_direct_platforms': [NES, GENESIS, MASTER_SYSTEM]}})
    settings.save_direct_button.click()
    assert set(loader.load()['emulation']['libretro_direct_platforms']) == {NES, MASTER_SYSTEM, GAME_GEAR, GENESIS}
    assert settings.direct_platforms[GENESIS].isChecked()
    assert loader.load()['unknown']['preserve'] == 42


def test_shared_core_groups_have_identical_binary_and_distinct_console_profiles():
    for item in manager.catalog():
        if not item.direct:
            continue
        routes = [route_key(key, item.identifier) for key in item.direct]
        pins = [desktop_catalog.entry(key).artifact for key in routes]
        assert len(set(pins)) == 1 and pins[0].filename == item.identifier + '_libretro.so'
        assert len({desktop_catalog.template_digest(key) for key in routes}) == len(item.direct)
        assert all(manager.verified_for_direct_play(key) for key in routes)
        assert all(selected_backend({}, key) == DIRECT for key in item.direct)


def test_busy_session_blocks_local_import(screen, monkeypatch):
    window, _, _ = screen
    session = window.emulator_session
    with monkeypatch.context() as scoped:
        scoped.setattr(session, 'process_running', lambda: True)
        with pytest.raises(ValueError, match='Stop the current game'):
            session.import_managed_core(NES, Path('/nothing'))



def test_local_build_option_only_installs_when_clicked_and_rechecks_bytes(screen, monkeypatch):
    window, page, loader = screen
    pin = desktop_catalog.entry(GENESIS).artifact
    source = manager.build_path(GENESIS)
    assert source == manager.build_path(MASTER_SYSTEM)
    source.parent.mkdir(mode=0o700, parents=True)
    with source.open('xb') as f:
        f.truncate(pin.size)
    before = loader.runtime_file.read_bytes()
    page.search.setText('Genesis Plus GX')
    page.refresh.click()
    assert page.install.isVisible() and page.download.isHidden()
    assert 'Not installed' in page.installation.text()
    assert loader.runtime_file.read_bytes() == before
    # Same size but wrong bytes must still be refused at the publication boundary.
    page.install.click()
    assert 'SHA-256' in page.feedback.text()
    runtime = window.emulator_session.direct._runtime
    assert not (runtime.root/'cores'/pin.filename).exists()
    assert not list((runtime.root/'cores').glob('.core-*'))
    # Even if a stale offer stays visible, a new link cannot be selected.
    other = source.with_name('different')
    source.rename(other)
    source.symlink_to(other)
    importer = Mock()
    monkeypatch.setattr(window.emulator_session, 'import_managed_core', importer)
    page.install.click()
    assert page.install.isHidden()
    importer.assert_not_called()
    assert 'unavailable' in page.feedback.text()
    assert loader.runtime_file.read_bytes() == before
    trial_runtime.Sandbox.assert_not_called()


def test_shared_build_import_never_implies_another_choice(screen, monkeypatch):
    window, page, loader = screen
    importer = Mock()
    monkeypatch.setattr(window.emulator_session, 'import_managed_core', importer)
    page.search.setText('Genesis Plus GX')
    page.system.setCurrentIndex(page.system.findData(GAME_GEAR))
    pin = desktop_catalog.entry(GAME_GEAR).artifact
    source = manager.build_path(GAME_GEAR)
    source.parent.mkdir(mode=0o700, parents=True)
    with source.open('xb') as f:
        f.truncate(pin.size)
    page.refresh.click()
    before = loader.runtime_file.read_bytes()
    importer.assert_not_called()
    assert page.install.isVisible() and page.choose_file.isVisible()
    page.install.click()
    importer.assert_called_once_with(GAME_GEAR, source)
    assert loader.runtime_file.read_bytes() == before
    assert 'installed' in page.feedback.text()
    page.system.setCurrentIndex(page.system.findData(MASTER_SYSTEM))
    assert page.feedback.isHidden()


@pytest.mark.parametrize('capacity', [512, 8192, 32768, 65536, 131072])
def test_mgba_restore_only_admits_a_known_chip_with_unchanged_tail(capacity):
    import ctypes as c
    from services.libretro_runtime.core import CoreSession

    erased = b'\xff' * 131072
    car = c.create_string_buffer(erased, len(erased))
    session = Mock(phase='prepared', frames=0)
    session._require_payload = CoreSession._require_payload
    session._sram_region.return_value = c.addressof(car), len(erased)
    session._persistence_call.side_effect = lambda fn, *args: fn(*args)
    payload = b'\x53' * capacity
    CoreSession._restore_gba_sram(session, payload)
    assert car.raw == payload + erased[capacity:]
    for wrong in (b'', b'abcd', b'x'*131073):
        with pytest.raises(ValueError):
            CoreSession._restore_gba_sram(session, wrong)
    session._sram_region.return_value = c.addressof(car), capacity + 1
    with pytest.raises(ValueError, match='chip'):
        CoreSession._restore_gba_sram(session, payload)
    session._sram_region.return_value = c.addressof(car), len(erased)
    if capacity < len(erased):
        car[-1] = b'X'
        with pytest.raises(ValueError, match='erased'):
            CoreSession._restore_gba_sram(session, payload)
    session.frames = 1
    with pytest.raises(RuntimeError, match='pre-frame'):
        CoreSession._restore_gba_sram(session, payload)


def test_7800_profiles_require_matching_television_and_pcm_clocks():
    from services.emulators.models import ATARI_7800
    profile = manager.core_profile_for(ATARI_7800)
    for fps, rate in [(50, 31200), (60, 31440)]:
        assert profile.audio_rate(fps) == rate
        fields = dict(library_name='ProSystem', valid_extensions='a78|bin|cdf',
                      block_extract=False, need_fullpath=False, sample_rate=rate)
        profile.verify_metadata(fps=fps, **fields)
        with pytest.raises(ValueError):
            profile.verify_metadata(fps=110-fps, **fields)
        with pytest.raises(ValueError):
            profile.verify_metadata(fps=fps + .01, **fields)


def test_system_filter_never_offers_a_different_platform(screen):
    _, page, loader = screen
    before = loader.runtime_file.read_bytes()
    page.scope.setCurrentIndex(page.scope.findData('direct'))
    for platform, name in DIRECT_PLATFORMS:
        page.system_filter.setCurrentIndex(page.system_filter.findData(platform))
        expected = {p.core_id for p in profiles_for(platform)}
        assert page.system.count() == 1 and page.system.currentData() == platform, name
        assert page._active.identifier == manager.core_profile_for(platform).core_id
        assert {page.list.item(i).data(Qt.ItemDataRole.UserRole)
                for i in range(page.list.count())} == expected
        assert {core.identifier for core in manager.catalog()
                if manager.matches(core, name)
                and any(c.platform in core.direct for c in manager.matching_systems(core, name))} == expected
    page.system_filter.setCurrentIndex(page.system_filter.findData(MASTER_SYSTEM))
    page.search.setText('Genesis Plus GX')
    assert page.system.count() == 1 and page.system.currentData() == MASTER_SYSTEM
    page.search.setText('Sega CD')
    assert page.list.count() == 0
    page.search.setText('Genesis Plus GX')
    cd = next(c for c in page._catalog if c.identifier == 'genesis_plus_gx')
    key = next(c.platform for c in cd.consoles if c.name.startswith('Sega CD'))
    page.system_filter.setCurrentIndex(page.system_filter.findData(key))
    assert not page.list.count()
    page.scope.setCurrentIndex(page.scope.findData('all'))
    assert page.list.count() and page.direct_card.isHidden() and not page.system.currentData()
    assert loader.runtime_file.read_bytes() == before


@pytest.mark.parametrize('query', [
    'Genesis Plus GX Sega CD', 'PicoDrive Mega CD', 'Sega CD PicoDrive',
    'FCEUmm Famicom Disk System', 'melonDS DSi',
])
def test_mixed_search_never_substitutes_a_cartridge_for_unavailable_system(screen, query):
    _, page, loader = screen
    page.search.setText(query)
    assert page.list.count() and not page.direct_card.isVisible()
    page.scope.setCurrentIndex(page.scope.findData('direct'))
    assert not page.list.count()


def test_remember_alternates_per_console_and_return_to_previous_player(screen):
    window, page, loader = screen
    trial_runtime.verified_core.side_effect = None
    page.refresh.click()
    for key, core in [(GENESIS, 'picodrive'), (MASTER_SYSTEM, 'smsplus'),
                      (SNES, 'bsnes_mercury_balanced')]:
        page.system_filter.setCurrentIndex(page.system_filter.findData(key))
        page.search.setText(core)
        assert page._active.identifier == core and page.change.isEnabled()
        page.change.click()
        assert selected_backend(loader.load(), key) == DIRECT
        assert selected_route(loader.load(), key) == route_key(key, core)
        assert page._active.name in page.mode.text()
        assert page._active.name in page._settings.direct_platforms[key].text()
        page.search.clear()
        assert page._active.identifier == core
    page.search.setText('bsnes_mercury_accuracy')
    assert 'Balanced' in page.mode.text() and 'Accuracy' in page.change.text()
    page.change.click()
    assert 'Accuracy' in page.mode.text() and page.change.text() == 'Use Snes9x standalone'
    page.change.click()
    assert selected_backend(loader.load(), SNES) == SNES9X
    assert selected_route(loader.load(), SNES) == route_key(SNES, 'bsnes_mercury_accuracy')
    assert selected_backend(loader.load(), NES) == DIRECT
    assert selected_backend(loader.load(), GAME_GEAR) == RETROARCH
    assert selected_route(loader.load(), GENESIS) == route_key(GENESIS, 'picodrive')
    assert selected_route(loader.load(), MASTER_SYSTEM) == route_key(MASTER_SYSTEM, 'smsplus')
    page.system_filter.setCurrentIndex(page.system_filter.findData(GENESIS))
    page.search.setText('Genesis Plus GX')
    page.change.click()
    assert selected_route(loader.load(), GENESIS) == GENESIS
    assert selected_route(loader.load(), MASTER_SYSTEM) == route_key(MASTER_SYSTEM, 'smsplus')
    assert not window.emulator_session.process_running()
    trial_runtime.Sandbox.assert_not_called()


def test_changed_core_refuses_a_stale_switch_or_pending_checkbox(screen):
    _, page, loader = screen
    trial_runtime.verified_core.side_effect = None
    page.refresh.click()
    page.search.setText('Master System')
    assert page.change.isEnabled()
    settings = page._settings
    settings.direct_platforms[MASTER_SYSTEM].click()
    settings.settings_service.config_writer.update(
        {'emulation': {'libretro_core_choices': {MASTER_SYSTEM: 'picodrive'}}})
    expected = loader.runtime_file.read_bytes()
    page.change.click()
    assert 'player changed' in page.feedback.text()
    settings.save_direct_button.click()
    assert 'core changed' in settings.direct_status.text()
    assert loader.runtime_file.read_bytes() == expected


def test_shared_suffix_help_and_navigation_are_console_specific(screen):
    from services.emulators.models import CPC, MEGA_DUCK, THOMSON, ZX_SPECTRUM

    _, page, loader = screen
    before = loader.runtime_file.read_bytes()
    page.scope.setCurrentIndex(page.scope.findData('direct'))
    for key, hint in ((GENESIS, 'Genesis header'), (MEGA_DUCK, 'Mega Duck or Cougar Boy'),
                      (CPC, 'Amstrad CPC'), (ZX_SPECTRUM, '48K Spectrum'), (THOMSON, '16 KiB Thomson MO5')):
        page.search.setText(dict(DIRECT_PLATFORMS)[key])
        assert page.system.currentData() == key
        assert hint in page.build.text()
        assert page.install.isHidden() and page.download.isHidden()
    assert loader.runtime_file.read_bytes() == before


def test_help_opens_manager_without_mutating_choices(screen):
    w, page, loader = screen
    before = loader.runtime_file.read_bytes()
    w._help()
    assert w.guide.current == 'cores'
    w.guide.go.click()
    assert w.pages.currentWidget() is page
    assert loader.runtime_file.read_bytes() == before
    trial_runtime.Sandbox.assert_not_called()



def test_every_listed_console_can_be_inspected_without_a_download(screen, monkeypatch):
    window, page, loader = screen
    request = Mock(side_effect=AssertionError('Browsing must stay offline'))
    monkeypatch.setattr('ui.pages.core_manager.request_core', request)
    before = loader.runtime_file.read_bytes()
    systems = {row[2] for rows in manager.FAMILIES.values() for row in rows}
    assert {page.system_filter.itemData(i) for i in range(1, page.system_filter.count())} == systems
    page.system_filter.setCurrentIndex(page.system_filter.findData('libretro.casio.loopy'))
    assert page.list.count() == 0 and 'no compatible core' in page.feedback.text()
    assert page.folder_card.isHidden() and page.direct_card.isHidden()
    assert loader.runtime_file.read_bytes() == before
    request.assert_not_called()


def test_deferred_core_choice_is_opt_in_and_only_affects_one_system(screen, monkeypatch):
    window, page, loader = screen
    request, importer = Mock(), Mock()
    monkeypatch.setattr('ui.pages.core_manager.request_core', request)
    monkeypatch.setattr(window.emulator_session, 'import_managed_core', importer)
    before = loader.load()
    source = manager.build_path(GENESIS)
    source.parent.mkdir(mode=0o700, parents=True)
    with source.open('xb') as f:
        f.truncate(desktop_catalog.entry(GENESIS).artifact.size)
    page.system_filter.setCurrentIndex(page.system_filter.findData(MASTER_SYSTEM))
    page.search.setText('Genesis Plus GX')
    page.refresh.click()
    assert page.on_play.isVisible() and page.on_play.isEnabled()
    assert loader.load() == before
    page.on_play.click()
    after = loader.load()
    assert selected_backend(after, MASTER_SYSTEM) == DIRECT
    assert selected_backend(after, GENESIS) == RETROARCH
    assert selected_route(after, MASTER_SYSTEM) == MASTER_SYSTEM
    assert after['unknown'] == before['unknown']
    assert after['emulation']['snes_backend'] == SNES9X
    assert 'Use RetroArch' in page.change.text()
    page.change.click()
    assert loader.load() == before
    request.assert_not_called()
    importer.assert_not_called()


def test_deferred_choice_disappearing_source_blocks_selection(screen):
    _, page, loader = screen
    source = manager.build_path(GENESIS)
    source.parent.mkdir(mode=0o700, parents=True)
    with source.open('xb') as f:
        f.truncate(desktop_catalog.entry(GENESIS).artifact.size)
    before = loader.runtime_file.read_bytes()
    page.search.setText('Genesis Plus GX')
    page.refresh.click()
    assert page.on_play.isVisible()
    source.rename(source.with_suffix('.gone'))
    page.on_play.click()
    assert 'changed' in page.feedback.text()
    assert loader.runtime_file.read_bytes() == before


def test_retroarch_download_scope_distinguishes_library_and_manual_use(screen, monkeypatch):
    import ui.pages.core_manager as manager_view

    window, page, loader = screen
    monkeypatch.setattr(manager_view.core_download, 'supported', lambda key: True)
    monkeypatch.setattr(manager_view.core_download, 'filename', lambda key: key + '_libretro.so')
    request = Mock(return_value=False)
    monkeypatch.setattr(manager_view, 'request_core', request)
    before = loader.runtime_file.read_bytes()
    page._accept_files(page._scan, manager.FolderScan({}))
    page.system_filter.setCurrentIndex(page.system_filter.findData(GENESIS))
    page.scope.setCurrentIndex(page.scope.findData('downloads'))
    page.search.setText('Genesis Plus GX')
    assert page._active.identifier == 'genesis_plus_gx'
    assert 'Library launches' in page.ra_support.text()
    assert page._sections.indexOf(page.folder_card) < page._sections.indexOf(page.direct_card)
    assert page.get_ra.isVisible()
    request.assert_not_called()
    page.get_ra.click()
    request.assert_called_once()
    offer = request.call_args.args[1]
    assert offer.player == RETROARCH and offer.identifier == 'genesis_plus_gx'
    assert request.call_args.kwargs == {'play': False}
    page.search.setText('PicoDrive')
    assert 'Manual use' in page.ra_support.text()
    assert loader.runtime_file.read_bytes() == before
    assert not window.emulator_session.process_running()


@pytest.mark.parametrize('result', ['accept', 'cancel', 'installed', 'drift', 'unverified'])
def test_first_play_for_system_without_retroarch_requires_explicit_choice(
        result, screen, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QMessageBox
    from services.emulators.models import PCE
    from services.library.models import Game

    window, page, loader = screen
    session = window.emulator_session
    core = desktop_catalog.entry(PCE).artifact
    game_file = tmp_path / 'example.pce'
    game_file.write_bytes(b'fixture')
    game = Game('Example', 'PC Engine', 1991, '', core.filename, rom=str(game_file),
                rvdb_platform_id=PCE, local_file_id='local-file:test')
    window.pages.show_page('Library')
    panel = window.pages.pages['Library'].details
    panel.show_game(game)
    before = loader.load()
    assert selected_backend(before, PCE) == RETROARCH
    installed = result == 'installed'
    accepted = []
    launches = Mock(return_value={'success': True})
    monkeypatch.setattr(session, 'launch_direct', launches)
    monkeypatch.setattr(session, 'launch', Mock(side_effect=AssertionError('No player fallback')))
    monkeypatch.setattr(session, 'managed_core_installed', lambda route: installed and route == PCE)
    monkeypatch.setattr(session, 'managed_libretro_status', lambda route: (
        (True, 'Available') if installed and result != 'unverified' else (False, 'Missing')))
    monkeypatch.setattr(QMessageBox, 'question', Mock(return_value=QMessageBox.StandardButton.Yes))

    def authorize(parent, offer, owner, check, *, select_for):
        nonlocal installed
        assert owner is session and offer.route == PCE
        assert select_for == dict(DIRECT_PLATFORMS)[PCE]
        accepted.append(offer)
        if result == 'cancel':
            return False
        if result == 'drift':
            game_file.write_bytes(b'replaced')
        check()
        installed = True
        return True

    monkeypatch.setattr('ui.pages.core_manager.request_core', authorize)
    panel.launch_button.click()
    after = loader.load()
    if result in ('cancel', 'drift', 'unverified'):
        assert after == before
        launches.assert_not_called()
    else:
        launches.assert_called_once()
        assert launches.call_args.args[0].route == PCE
        assert selected_backend(after, PCE) == DIRECT
        assert after['emulation']['libretro_direct_platforms'] == [NES, PCE]
        assert after['retroarch'] == before['retroarch']
        assert panel._backend == DIRECT
    assert len(accepted) == int(result != 'installed')
    assert QMessageBox.question.call_count == int(result == 'installed')
    trial_runtime.Sandbox.assert_not_called()
