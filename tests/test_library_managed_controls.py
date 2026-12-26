"""Offscreen Library controls with a disposable in-memory managed worker."""
from unittest.mock import Mock

import pytest
from PyQt6.QtWidgets import QApplication, QPushButton

from controllers.game_launch_controller import GameLaunchController
from services.emulators.models import NES, SNES
from services.emulators.session import EmulatorSession
from services.library.models import Game
from services.libretro_runtime.core_acquisition import PinnedCoreArtifact
from services.libretro_runtime.core_profiles import core_profile_for
from ui.library.details.game_details import GameDetails
from ui.library.widgets.save_manager import ManagedSaveStates


@pytest.fixture
def panel(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication.instance() or QApplication([])
    worker = Mock(active_process=None, last_error=None)
    worker.approved_core.side_effect = lambda platform: PinnedCoreArtifact(
        core_profile_for(platform).filename, 42, 'a' * 64)
    worker.process_running.side_effect = lambda: worker.active_process is not None

    def launch(candidate):
        worker.active_process = object()
        return {'success': True}

    worker.launch.side_effect = launch
    worker.stop.return_value = worker.save_state.return_value = worker.load_state.return_value = True
    retroarch = Mock(command='/missing/retroarch')
    retroarch.process_running.return_value = False
    session = EmulatorSession(retroarch, managed_libretro=worker)
    monkeypatch.setattr(session, 'managed_libretro_status', Mock(return_value=(True, 'Ready')), raising=False)
    config = {'emulation': {'preferred_player': 'retroarch', 'libretro_direct_platforms': [NES, SNES]},
              'retroarch': {'executable': '/usr/bin/true'}}
    loader = Mock()
    loader.load.return_value = config
    controller = GameLaunchController(launcher=session, config_loader=loader)
    details = GameDetails(launch_controller=controller)
    try:
        yield details, worker, config['emulation']['libretro_direct_platforms']
    finally:
        details.close()
        app.processEvents()


@pytest.mark.parametrize('platform,suffix,core', [(NES, 'nes', 'FCEUmm'), (SNES, 'sfc', 'Snes9x')])
def test_managed_controls_follow_edition_and_session(panel, platform, suffix, core, tmp_path, monkeypatch):
    details, worker, _ = panel
    cartridge = tmp_path / f'selected.{suffix}'
    cartridge.write_bytes(b'local test fixture')
    other = Game('Other', 'Test', 0, '', 'legacy', rom=f'other.{suffix}', local_file_id='other',
                 rvdb_platform_id=platform)
    selected = {'name': 'Second edition', 'rom': str(cartridge), 'local_file_id': 'selected'}
    game = Game('Grouped', 'Test', 0, '', 'legacy', rom=f'grouped.{suffix}', local_file_id='first',
                rvdb_platform_id=platform, variants=[{'rom': f'first.{suffix}', 'local_file_id': 'first'}, selected])
    monkeypatch.setattr(details, '_select_game_edition', lambda: selected)
    details.show_game(game)
    assert f'Core: {core}' in details.metadata.text()
    assert details.presentation_studio.isHidden()
    assert 'separate' in details.backend_note.text()
    assert not details.save_button.isEnabled()
    details.launch_button.click()
    assert worker.launch.call_args.args[0].local_file_id == 'selected'
    assert details.save_button.isEnabled() and not details.launch_button.isEnabled()
    assert details.stop_button.isEnabled()
    details.show_game(other)
    assert not details.save_button.isEnabled()
    details.show_game(game)
    assert details.save_button.isEnabled()

    def interact(dialog):
        assert dialog.owner is worker.active_process
        actions = {b.text(): b for b in dialog.findChildren(QPushButton)}
        dialog.slot.setValue(3)
        actions['Save State'].click()
        assert dialog.status.text() == 'Save state stored.'
        dialog.slot.setValue(4)
        assert not dialog.status.text()
        worker.load_state.return_value = False
        actions['Load State'].click()
        assert 'No state' in dialog.status.text()
        worker.load_state.return_value = True
        dialog.slot.setValue(3)
        actions['Load State'].click()
        assert dialog.status.text() == 'Save state restored.'

    monkeypatch.setattr(ManagedSaveStates, 'exec', interact)
    details.save_button.click()
    worker.save_state.assert_called_once_with(3)
    worker.load_state.assert_called_with(3)
    details.stop_button.click()
    details.stop_button.click()
    worker.stop.assert_called_once_with()
    assert not details.save_button.isEnabled() and not details.stop_button.isEnabled()
    worker.active_process = None
    details.process_exited()
    details.sync_process_session()
    assert details.launch_button.isEnabled() and not details.save_button.isEnabled()
    assert 'Stopping' not in details.launch_status.text()
    details.launcher.retroarch.launch.assert_not_called()


def test_refresh_switches_backend_without_starting_or_downloading(panel, tmp_path):
    details, worker, platforms = panel
    details.refresh_backend()
    assert not details.launch_button.isEnabled()
    game = Game('Game', 'NES', 0, '', 'legacy', rom=str(tmp_path/'test.nes'),
                local_file_id='chosen', rvdb_platform_id=NES)
    details.launcher.managed_libretro_status.return_value = False, 'Core unavailable.'
    details.show_game(game)
    assert 'Settings' in details.backend_note.text()
    assert details.launch_button.isEnabled()
    worker.approved_core.assert_not_called()
    worker.launch.assert_not_called()
    details.sync_process_session()
    details.launcher.managed_libretro_status.assert_called_once_with(NES)
    platforms.clear()
    details.refresh_backend()
    assert not details.presentation_studio.isHidden()
    assert details.backend_note.isHidden()
    assert 'Core: legacy' in details.metadata.text()
    assert 'RetroArch' in details.launch_button.toolTip()
    assert details.save_button.isEnabled()
    details.clear_game()
    assert not details.save_button.isEnabled()
    assert not details.metadata.text()


@pytest.mark.parametrize('accept', [True, False])
def test_desktop_archive_uses_the_version_picker_and_retains_identity(panel, tmp_path, monkeypatch, accept):
    from PyQt6.QtWidgets import QInputDialog
    from services.emulators import managed_archive
    from zlib import crc32

    details, worker, _ = panel
    worker.supports_archives = True
    archive = tmp_path / 'Test.7z'
    archive.write_bytes(b'fixture')
    listing = ''.join(f'Path = {name}\nSize = 3\nCRC = {crc32(b"nes"):08X}\n'
                      'Attributes = A\nEncrypted = -\n\n'
                      for name in ('Test (E).nes', 'Test (U) [!].nes', 'Unrelated.sfc'))
    monkeypatch.setattr(managed_archive, '_read', Mock(side_effect=[listing.encode(), b'nes']))
    details.archive_runtime.resolve = Mock()

    def select(parent, title, prompt, labels, default, editable):
        assert len(labels) == 2 and default == 1 and 'Recommended' in labels[1]
        return labels[default], accept

    monkeypatch.setattr(QInputDialog, 'getItem', select)
    details.show_game(Game('Test', 'NES', 0, '', 'legacy', rom=str(archive),
                           local_file_id='file:archive', rvdb_platform_id=NES))
    assert 'version' in details.backend_note.text()
    details.launch_button.click()
    if accept:
        candidate = worker.launch.call_args.args[0]
        assert candidate.local_file_id == 'file:archive'
        assert candidate.content.source_path == str(archive)
        assert candidate.content.archive_member == 'Test (U) [!].nes'
    else:
        worker.launch.assert_not_called()
        assert 'cancelled' in details.launch_status.text()
    details.archive_runtime.resolve.assert_not_called()
    details.launcher.retroarch.launch.assert_not_called()


def test_archive_guidance_skips_retroarch_extraction_and_presentation(panel, tmp_path):
    details, worker, _ = panel
    archive = tmp_path/'packed.7z'
    archive.write_bytes(b'fixture')
    details.presentation_studio.service.state_for = Mock()
    details.archive_runtime.resolve = Mock()
    details.show_game(Game('Packed', 'NES', 0, '', 'legacy', rom=str(archive),
                           local_file_id='file:archive', rvdb_platform_id=NES))
    assert 'loose cartridge' in details.backend_note.text()
    details.launch_button.click()
    assert 'loose cartridge' in details.launch_status.text()
    details.presentation_studio.service.state_for.assert_not_called()
    details.launcher.managed_libretro_status.assert_not_called()
    details.archive_runtime.resolve.assert_not_called()
    details.launcher.retroarch.launch.assert_not_called()
    worker.launch.assert_not_called()


def test_managed_stop_waits_for_this_games_confirmation(panel, tmp_path):
    from types import SimpleNamespace
    details, worker, _ = panel
    cartridge = tmp_path / 'test.nes'
    cartridge.write_bytes(b'local test fixture')
    details.show_game(Game('Game', 'NES', 0, '', 'legacy', rom=str(cartridge),
                           local_file_id='chosen', rvdb_platform_id=NES))
    details.launch_button.click()
    confirm = Mock(return_value=True)
    worker.active_process = SimpleNamespace(player=SimpleNamespace(confirm_exit=confirm))
    details.stop_button.click()
    assert confirm.call_args.args[0] == 'library_stop'
    old = confirm.call_args.args[1]
    worker.active_process = SimpleNamespace(player=SimpleNamespace(confirm_exit=confirm))
    old()
    worker.stop.assert_not_called()
    assert details.stop_button.isEnabled()
    details.stop_button.click()
    confirm.return_value = False
    confirm.call_args.args[1]()
    worker.stop.assert_called_once_with()


def test_stale_status_does_not_block_launch_or_hide_synchronous_cleanup_error(panel, tmp_path):
    details, worker, _ = panel
    cartridge = tmp_path / 'test.nes'
    cartridge.write_bytes(b'local test fixture')
    game = Game('Game', 'NES', 0, '', 'legacy', rom=str(cartridge),
                local_file_id='chosen', rvdb_platform_id=NES)
    details.launcher.managed_libretro_status.return_value = False, 'Check Managed Libretro in Settings.'
    details.show_game(game)
    assert details.backend_note.text() == 'Check Managed Libretro in Settings.'
    details.launch_button.click()
    worker.launch.assert_called_once()
    assert 'In-game saves' in details.backend_note.text()
    details.clear_game()
    details.show_game(game)
    assert 'In-game saves' in details.backend_note.text()

    def stop():
        worker.last_error = 'Unable to confirm cartridge save.'
        worker.active_process = None
        return True

    worker.stop.side_effect = stop
    details.stop_button.click()
    details.process_exited()
    details.sync_process_session()
    assert worker.last_error in details.launch_status.text()
    assert not details.save_button.isEnabled()
