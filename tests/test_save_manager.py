from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox
from services.emulators.session import EmulatorSession
from services.saves.context import save_context
from services.saves.policy import SavePolicy
from ui.library.widgets.save_manager import SaveManager


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_DATA_HOME', str(tmp_path / 'data'))
    rom = tmp_path / 'Game.sfc'
    rom.write_bytes(b'content')
    core = tmp_path / 'snes9x_libretro.so'
    core.write_bytes(b'core')
    config = {'retroarch': {'executable': '/usr/bin/true', 'cores': {'directory': str(tmp_path)}},
              'emulation': {'preferred_player': 'retroarch'}}
    game = SimpleNamespace(local_file_id='edition', rom=str(rom), core=str(core),
                           rvdb_platform_id='platform.nintendo.snes')
    resolver = Mock()
    resolver.resolve.return_value = SimpleNamespace(path=str(core))
    monkeypatch.setattr('services.saves.context.CoreResolver', lambda config: resolver)
    adapters = [Mock(), Mock()]
    for adapter in adapters:
        adapter.process_running.return_value = False
    return game, Mock(load=Mock(return_value=config)), EmulatorSession(*adapters)


def test_context_is_read_only_and_legacy_paths_not_guessed(setup):
    game, config, _ = setup
    context = save_context(game, config.load())
    assert context.sram is None and context.states is None
    with pytest.raises(ValueError, match='displayed destination'):
        context.target(Path(game.rom).with_suffix('.srm'), 'sram')


def test_ui_cancel_does_not_enable_storage_then_explicit_choice_does(setup, monkeypatch):
    app = QApplication.instance() or QApplication([])
    game, config, session = setup
    dialog = SaveManager(game, config, session)
    monkeypatch.setattr(QMessageBox, 'question', lambda *args: QMessageBox.StandardButton.No)
    dialog.enable_isolation()
    assert save_context(game, config.load()).sram is None
    monkeypatch.setattr(QMessageBox, 'question', lambda *args: QMessageBox.StandardButton.Yes)
    dialog.enable_isolation()
    assert save_context(game, config.load()).sram.is_dir()
    dialog.disable_isolation()
    assert save_context(game, config.load()).sram is None
    dialog.close()


def test_ui_lists_save_kinds_separately_and_excludes_configs(setup):
    app = QApplication.instance() or QApplication([])
    game, config, session = setup
    SavePolicy().enable(session, game.local_file_id, game.core, game.rom)
    context = save_context(game, config.load())
    (context.sram / 'Game.srm').write_bytes(b'sram')
    (context.states / 'Game.state').write_bytes(b'state')
    (context.states / 'config.ini').write_text('not a save')
    (context.states / 'Game.state.png').write_bytes(b'not a save')
    dialog = SaveManager(game, config, session)
    assert dialog.files.count() == 2
    assert [kind for _, kind in dialog.targets] == ['sram', 'state']
    dialog.files.setCurrentRow(0)
    assert dialog.selected_target().local_file_id == 'edition'
    dialog.close()


@pytest.fixture
def dialog_with_save(setup):
    app = QApplication.instance() or QApplication([])
    game, config, session = setup
    SavePolicy().enable(session, game.local_file_id, game.core, game.rom)
    context = save_context(game, config.load())
    save = context.sram / 'Game.srm'
    save.write_bytes(b'old')
    dialog = SaveManager(game, config, session)
    try:
        yield dialog, save
    finally:
        dialog.close()


def test_save_actions_follow_selection_and_size(dialog_with_save):
    dialog, save = dialog_with_save
    assert dialog.context.rom.name in dialog.edition.text()
    assert dialog.description.isHidden()
    dialog.folders.click()
    assert not dialog.description.isHidden()
    assert str(save.parent) in dialog.description.text()
    assert str(dialog.recovery.backup_root) in dialog.description.text()
    assert not dialog.backup_button.isEnabled()
    assert not dialog.restore_button.isEnabled()
    dialog.files.setCurrentRow(0)
    assert dialog.backup_button.isEnabled() and dialog.restore_button.isEnabled()
    assert '3 bytes' in dialog.selection_info.text()
    with save.open('r+b') as handle:
        handle.truncate(8 * 1024 * 1024 + 1)
    dialog.refresh()
    assert dialog.files.currentRow() == 0
    assert not dialog.backup_button.isEnabled() and not dialog.restore_button.isEnabled()
    assert 'exceeds the 8 MiB limit' in dialog.selection_info.text()
    assert not dialog.recovery.backup_root.exists()


@pytest.mark.parametrize('alias', ['symlink', 'hardlink'])
def test_external_alias_never_enables_save_actions(dialog_with_save, alias):
    dialog, save = dialog_with_save
    target = save.with_suffix('.unrelated')
    save.rename(target)
    if alias == 'symlink':
        save.symlink_to(target)
    else:
        save.hardlink_to(target)
    dialog.files.setCurrentRow(0)
    assert not dialog.backup_button.isEnabled() and not dialog.restore_button.isEnabled()
    dialog.refresh()
    assert dialog.files.count() == 0
    assert target.read_bytes() == b'old'


def test_dialog_rejects_invalid_backup_before_confirmation(dialog_with_save, monkeypatch):
    dialog, save = dialog_with_save
    dialog.files.setCurrentRow(0)
    bad = save.with_suffix('.rvsave')
    bad.write_bytes(b'not an archive')
    warning = Mock()
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a: (str(bad), ''))
    monkeypatch.setattr(QMessageBox, 'question', Mock(side_effect=AssertionError))
    monkeypatch.setattr(QMessageBox, 'warning', warning)
    dialog.restore_button.click()
    warning.assert_called_once()
    assert 'backup' in warning.call_args.args[2]
    assert save.read_bytes() == b'old'
    assert not dialog.recovery.backup_root.exists()


@pytest.mark.parametrize('choice', ['cancel', 'approve', 'changed', 'redirected'])
def test_dialog_offers_only_matching_backup_and_preserves_current_progress(
        dialog_with_save, monkeypatch, choice):
    dialog, save = dialog_with_save
    dialog.files.setCurrentRow(0)
    info, warning = Mock(), Mock()
    monkeypatch.setattr(QMessageBox, 'information', info)
    monkeypatch.setattr(QMessageBox, 'warning', warning)
    dialog.backup_button.click()
    backup, = dialog.recovery.backup_root.glob('*.rvsave')
    info.assert_called_once()
    assert dialog.files.currentRow() == 0
    save.write_bytes(b'current')
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a: (str(backup), ''))

    def question(_parent, _title, prompt, _buttons, default):
        assert 'Game.srm (7 bytes)' in prompt and f'{backup.name} (3 bytes)' in prompt
        assert default == QMessageBox.StandardButton.No
        if choice == 'changed':
            dialog.context.rom.write_bytes(b'changed')
        if choice == 'redirected':
            context = dialog.context
            dialog.policy.disable(dialog.session, context.local_file_id, context.core, context.rom)
        return QMessageBox.StandardButton.No if choice == 'cancel' else QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, 'question', question)
    dialog.restore()
    assert dialog.files.currentRow() == 0
    safety = set(dialog.recovery.backup_root.glob('*.rvsave')) - {backup}
    if choice == 'approve':
        assert save.read_bytes() == b'old' and info.call_count == 2
        assert not warning.called
        safety_backup, = safety
        dialog.recovery.restore(dialog.selected_target(), safety_backup)
        assert save.read_bytes() == b'current'
    else:
        assert not safety and save.read_bytes() == b'current'
        assert warning.called == (choice in ('changed', 'redirected'))
        info.assert_called_once()
