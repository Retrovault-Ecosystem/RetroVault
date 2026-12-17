"""Normal Library dispatch with an externally supplied managed-runtime substitute."""

import json
from hashlib import sha256
from unittest.mock import Mock

import pytest

from config import ConfigLoader
from config.validation import validate_config
from controllers.game_launch_controller import GameLaunchController
from services.emulators.models import DIRECT, DIRECT_PLATFORMS, RETROARCH, SNES, SNES9X, selected_backend
from services.emulators.session import EmulatorSession
from services.library.models import Game
from services.libretro_runtime.core_acquisition import PinnedCoreArtifact
from services.libretro_runtime.core_profiles import core_profile_for
from services.settings.service import SettingsService


@pytest.mark.parametrize(('platform', 'label', 'suffix'), [
    (*DIRECT_PLATFORMS[0], '.nes'), (*DIRECT_PLATFORMS[1], '.sfc'), (*DIRECT_PLATFORMS[2], '.md'),
])
def test_normal_play_hands_exact_selected_cartridge_to_managed_runtime(tmp_path, platform, label, suffix):
    data = b'selected verification cartridge'
    selected = tmp_path / f'selected{suffix}'
    selected.write_bytes(data)
    pin = PinnedCoreArtifact(core_profile_for(platform).filename, 42, 'a' * 64)
    handle = object()
    runtime = Mock(active_process=None)
    runtime.approved_core.return_value = pin
    runtime.process_running.side_effect = lambda: runtime.active_process is not None

    def launch(candidate):
        runtime.active_process = handle
        return {'success': True}

    runtime.launch.side_effect = launch
    runtime.save_state.return_value = True
    runtime.load_state.return_value = True
    retroarch = Mock(command=str(tmp_path / 'missing-retroarch'))
    retroarch.process_running.return_value = False
    session = EmulatorSession(retroarch, managed_libretro=runtime)
    loader = Mock()
    loader.load.return_value = {'retroarch': {'executable': retroarch.command},
                                'emulation': {'libretro_direct_platforms': [platform]}}
    controller = GameLaunchController(launcher=session, config_loader=loader)
    game = Game('Title', label, 0, '', '', rom=str(tmp_path / f'original{suffix}'),
                local_file_id='local-file:original', rvdb_platform_id=platform)
    played = Mock()
    assert controller.launch(game, choose_edition=lambda: {'name': 'Edition', 'rom': str(selected),
                             'local_file_id': 'local-file:chosen'}, choose_archive=Mock(), choose_cheats=Mock(),
                             status=Mock(), warning=Mock(), played=played)
    runtime.approved_core.assert_called_once_with(platform)
    candidate = runtime.launch.call_args.args[0]
    assert (candidate.platform_id, candidate.local_file_id, candidate.core) == (platform, 'local-file:chosen', pin)
    assert candidate.content.path == str(selected)
    assert candidate.content.sha256 == sha256(data).hexdigest()
    assert played.call_args.args[0].local_file_id == 'local-file:chosen'
    assert session.active_process is handle
    assert session.managed_libretro_running(edition_ids={'local-file:chosen'})
    assert not session.managed_libretro_running(edition_ids={'local-file:original'})
    assert session.save_state(2, owner=handle)
    assert session.load_state(2, owner=handle)
    runtime.save_state.assert_called_once_with(2)
    runtime.load_state.assert_called_once_with(2)
    with pytest.raises(ValueError, match='no longer running'):
        session.load_state(2, owner=object())
    retroarch.launch.assert_not_called()


def test_opted_in_runtime_unavailable_refuses_without_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr('services.emulators.managed_desktop._SOCKET', tmp_path / 'absent.sock')
    cartridge = tmp_path / 'fixture.nes'
    cartridge.write_bytes(b'fixture')
    platform = DIRECT_PLATFORMS[0][0]
    retroarch = Mock(command='missing-retroarch')
    retroarch.process_running.return_value = False
    session = EmulatorSession(retroarch)
    loader = Mock()
    loader.load.return_value = {'retroarch': {'executable': retroarch.command},
                                'emulation': {'libretro_direct_platforms': [platform]}}
    controller = GameLaunchController(launcher=session, config_loader=loader)
    game = Game('Title', 'NES', 0, '', '', rom=str(cartridge), local_file_id='file:one', rvdb_platform_id=platform)
    assert not controller.launch(game, choose_edition=lambda: {'rom': str(cartridge), 'local_file_id': 'file:one'},
                                 choose_archive=Mock(), choose_cheats=Mock(), status=Mock(), warning=Mock())
    assert 'managed Libretro runtime is unavailable' in controller.last_result['error']
    assert not session.process_running()
    retroarch.launch.assert_not_called()


def test_play_button_uses_selected_backend_without_calling_retroarch(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PyQt6.QtWidgets import QApplication
    from ui.library.details.game_details import GameDetails

    app = QApplication.instance() or QApplication([])
    cartridge = tmp_path / 'diagnostic.md'
    cartridge.write_bytes(b'fixture')
    platform = DIRECT_PLATFORMS[2][0]
    retroarch = Mock(command=str(tmp_path / 'missing-retroarch'))
    retroarch.process_running.return_value = False
    loader = Mock()
    loader.load.return_value = {'retroarch': {'executable': retroarch.command},
                                'emulation': {'libretro_direct_platforms': [platform]}}
    controller = GameLaunchController(launcher=EmulatorSession(retroarch), config_loader=loader)
    details = GameDetails(launch_controller=controller)
    try:
        details.show_game(Game('Fixture', 'Sega Genesis', 0, '', 'genesis_plus_gx', rom=str(cartridge),
                               local_file_id='file:genesis', rvdb_platform_id=platform))
        assert details.launch_button.isEnabled()
        assert 'Managed Libretro' in details.launch_button.text()
        details.launch_button.click()
        assert 'managed Libretro runtime is unavailable' in details.launch_status.text()
        retroarch.launch.assert_not_called()
    finally:
        details.close()
        app.processEvents()


def test_managed_archive_refuses_before_legacy_extraction(tmp_path):
    archive = tmp_path / 'fixture.7z'
    archive.write_bytes(b'archive fixture')
    platform = DIRECT_PLATFORMS[0][0]
    launcher = Mock()
    launcher.process_running.return_value = False
    loader = Mock()
    loader.load.return_value = {'retroarch': {'executable': 'missing-retroarch'},
                                'emulation': {'libretro_direct_platforms': [platform]}}
    extraction = Mock()
    controller = GameLaunchController(launcher=launcher, config_loader=loader, archive_runtime=extraction)
    game = Game('Title', 'NES', 0, '', '', rom=str(archive), local_file_id='file:one', rvdb_platform_id=platform)
    assert not controller.launch(game, choose_edition=lambda: {'rom': str(archive), 'local_file_id': 'file:one'},
                                 choose_archive=Mock(), choose_cheats=Mock(), status=Mock(), warning=Mock())
    assert 'loose cartridge file' in controller.last_result['error']
    extraction.resolve.assert_not_called()
    launcher.launch_direct.assert_not_called()
    launcher.launch.assert_not_called()


def test_settings_preserve_defaults_and_apply_only_explicit_platforms(tmp_path):
    runtime = tmp_path / 'runtime.json'
    runtime.write_text(json.dumps({'emulation': {'snes_backend': SNES9X}}))
    loader = ConfigLoader(runtime_file=runtime)
    service = SettingsService(config_loader=loader)
    assert selected_backend(loader.load(), SNES) == SNES9X
    enabled = [platform for platform, _ in DIRECT_PLATFORMS]
    saved = service.save_direct_libretro(enabled).config
    assert all(selected_backend(saved, platform) == DIRECT for platform in enabled)
    assert selected_backend(saved, 'platform.sega.master.system') == RETROARCH
    assert saved['emulation']['snes_backend'] == SNES9X
    assert selected_backend(service.save_direct_libretro([]).config, SNES) == SNES9X
    with pytest.raises(ValueError, match='distinct NES, SNES or Sega Genesis'):
        validate_config({'emulation': {'libretro_direct_platforms': ['platform.sega.master.system']}})


def test_state_dialog_keeps_the_original_owner_for_both_actions(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PyQt6.QtWidgets import QApplication, QPushButton
    from ui.library.widgets.save_manager import ManagedSaveStates

    app = QApplication.instance() or QApplication([])
    owner = object()
    session = Mock(active_process=owner)
    session.save_state.return_value = True
    session.load_state.side_effect = ValueError('The selected worker has exited.')
    dialog = ManagedSaveStates(session)
    try:
        buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
        dialog.slot.setValue(8)
        buttons['Save State'].click()
        assert dialog.status.text() == 'Save state stored.'
        session.save_state.assert_called_once_with(8, owner=owner)
        session.active_process = object()
        buttons['Load State'].click()
        assert dialog.status.text() == 'The selected worker has exited.'
        session.load_state.assert_called_once_with(8, owner=owner)
    finally:
        dialog.close()
        app.processEvents()
