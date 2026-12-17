"""Explicit save inspection/recovery; services own routing and file writes."""
import os
from pathlib import Path
import re
import stat

from PyQt6.QtWidgets import (QDialog, QFormLayout, QHBoxLayout, QSpinBox, QVBoxLayout, QLabel, QPushButton, QListWidget,
                             QFileDialog, QMessageBox)
from PyQt6.QtCore import Qt
from config.paths import data_home
from services import file_guard as guard
from services.saves.context import save_context
from services.saves.policy import SavePolicy
from services.saves.recovery import SAVE_LIMITS, SaveRecovery


def _save_files(root, kind):
    try:
        with guard.directory(root) as folder:
            paths = []
            pattern = r'.*\.srm' if kind == 'sram' else r'.*(?:\.state\d*|\.\d{3})'
            for name in sorted(os.listdir(folder.fd)):
                if not re.fullmatch(pattern, name):
                    continue
                info = folder.info(name)
                if info and stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                    paths.append(folder.path / name)
            folder.check()
            return paths
    except FileNotFoundError:
        return []


class ManagedSaveStates(QDialog):
    def __init__(self, session, parent=None):
        super().__init__(parent)
        from services.libretro_runtime.save_storage import MAX_STATE_SLOT

        self.setWindowTitle('Managed Libretro save states')
        self.session = session
        self.owner = session.active_process
        layout = QVBoxLayout(self)
        note = QLabel('Use the game’s save feature for cartridge progress and quit normally. '
                      'Loading a state returns to that exact point in this edition.')
        note.setWordWrap(True)
        layout.addWidget(note)
        slots = QFormLayout()
        self.slot = QSpinBox()
        self.slot.setRange(0, MAX_STATE_SLOT)
        # Keep the local player's F6/F7 slot and the Library dialog in sync.
        player = getattr(self.owner, 'player', None)
        if type(getattr(player, 'state_slot', None)) is int:
            self.slot.setValue(player.state_slot)
            self.slot.setWrapping(True)
            self.slot.valueChanged.connect(player.select_state_slot)
        slots.addRow('Save-state slot', self.slot)
        layout.addLayout(slots)
        actions = QHBoxLayout()
        save = QPushButton('Save State')
        save.setAutoDefault(False)
        save.clicked.connect(lambda: self._run(self.session.save_state, 'Save state stored.',
                                                'Saving a state is unavailable for this game.'))
        actions.addWidget(save)
        restore = QPushButton('Load State')
        restore.setAutoDefault(False)
        restore.clicked.connect(lambda: self._run(self.session.load_state, 'Save state restored.',
                                                   'No state is available in this slot for this edition.'))
        actions.addWidget(restore)
        close = QPushButton('Close')
        close.clicked.connect(self.accept)
        actions.addWidget(close)
        layout.addLayout(actions)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.slot.valueChanged.connect(self.status.clear)
        layout.addWidget(self.status)

    def _run(self, action, success, unavailable):
        try:
            result = action(self.slot.value(), owner=self.owner)
            if result is False:
                self.status.setText(unavailable)
                return
            if result is not True:
                raise RuntimeError('The managed worker did not confirm the operation.')
        except (OSError, RuntimeError, ValueError) as error:
            self.status.setText(str(error))
        else:
            self.status.setText(success)


class SaveManager(QDialog):
    def __init__(self, game, config_loader, session, parent=None):
        super().__init__(parent)
        self.game, self.config_loader, self.session = game, config_loader, session
        self.policy = SavePolicy()
        self.recovery = SaveRecovery(session, data_home() / 'retrovault/save-backups')
        self.setWindowTitle('Saves and recovery')
        self.resize(680, 420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        heading = QHBoxLayout()
        self.edition = QLabel()
        self.edition.setObjectName('SectionTitle')
        self.edition.setTextFormat(Qt.TextFormat.PlainText)
        self.edition.setWordWrap(True)
        heading.addWidget(self.edition, 1)
        self.folders = QPushButton('Show folders')
        self.folders.setCheckable(True)
        self.folders.setAutoDefault(False)
        self.folders.toggled.connect(self._toggle_folders)
        heading.addWidget(self.folders)
        layout.addLayout(heading)
        self.description = QLabel()
        self.description.setTextFormat(Qt.TextFormat.PlainText)
        self.description.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.description.setWordWrap(True)
        layout.addWidget(self.description)
        self.files = QListWidget()
        self.files.setAccessibleName('In-game saves and emulator states')
        layout.addWidget(self.files, 1)
        self.selection_info = QLabel()
        self.selection_info.setTextFormat(Qt.TextFormat.PlainText)
        self.selection_info.setWordWrap(True)
        layout.addWidget(self.selection_info)
        self.enable = QPushButton('Use separate saves for this edition…')
        self.enable.setAutoDefault(False)
        self.enable.clicked.connect(self.enable_isolation)
        layout.addWidget(self.enable)
        actions = QHBoxLayout()
        self.backup_button = QPushButton('Back up save')
        self.restore_button = QPushButton('Restore backup…')
        for button in (self.backup_button, self.restore_button):
            button.setAutoDefault(False)
            button.setStyleSheet('QPushButton:disabled { color: #939393; background: #191919; }')
            actions.addWidget(button)
        self.backup_button.clicked.connect(self.backup)
        self.restore_button.clicked.connect(self.restore)
        actions.addStretch()
        self.disable = QPushButton('Use RetroArch’s save folders…')
        self.disable.setAutoDefault(False)
        self.disable.clicked.connect(self.disable_isolation)
        actions.addWidget(self.disable)
        close = QPushButton('Close')
        close.clicked.connect(self.accept)
        actions.addWidget(close)
        self.targets = []
        self.files.currentRowChanged.connect(self._update_selection)
        notice = QLabel('Quit the game normally first. Stop can lose unsaved progress. '
                        'Restore requires the same game edition, emulator, core and save location.')
        notice.setWordWrap(True)
        layout.addWidget(notice)
        layout.addLayout(actions)
        self.refresh()

    def _toggle_folders(self, show):
        self.folders.setText('Hide folders' if show else 'Show folders')
        self.description.setVisible(show or self.context.sram is None)

    def refresh(self):
        row = self.files.currentRow()
        selected = self.targets[row] if row >= 0 else None
        self.context = save_context(self.game, self.config_loader.load(), self.policy)
        context = self.context
        backend = 'RetroArch' if context.backend == 'retroarch' else 'Snes9x'
        self.edition.setText(f'{context.rom.name} · {backend}')
        self.files.clear()
        self.targets = []
        for widget in (self.files, self.selection_info, self.backup_button, self.restore_button, self.folders):
            widget.setVisible(context.sram is not None)
        self._toggle_folders(self.folders.isChecked())
        self.enable.setVisible(context.backend == 'retroarch' and context.sram is None)
        self.disable.setVisible(context.backend == 'retroarch' and context.sram is not None)
        if context.sram is None:
            self._update_selection(-1)
            self.description.setText('RetroArch manages this game’s saves. To use backup and restore here, '
                                     'choose separate saves for this edition. Your existing RetroArch files '
                                     'will stay in place.')
            return
        self.description.setText(f'In-game saves   {context.sram}\nEmulator states   {context.states}\n'
                                 f'Backups   {self.recovery.backup_root}')
        for kind, root in (('sram', context.sram), ('state', context.states)):
            for path in _save_files(root, kind):
                self.targets.append((path, kind))
                self.files.addItem(f'{"In-game save" if kind == "sram" else "Emulator state"}: {path.name}')
        if selected in self.targets:
            self.files.setCurrentRow(self.targets.index(selected))
        else:
            self._update_selection(-1)

    def _update_selection(self, row):
        available = False
        if row < 0:
            if self.context.sram is None:
                message = ''
            elif self.targets:
                message = 'Select a save to back it up or restore it.'
            else:
                message = 'No files yet. Save in the game or create an emulator state first.'
        else:
            path, kind = self.targets[row]
            limit = SAVE_LIMITS[kind]
            try:
                with guard.directory(path.parent) as folder:
                    with guard.regular(folder.fd, path.name) as (_, info):
                        size = info.st_size
                    folder.check()
            except (OSError, ValueError):
                message = 'This file is no longer available. Reopen Saves and recovery.'
            else:
                available = size <= limit
                amount = f'{limit // (1024 * 1024)} MiB'
                if available:
                    message = f'{size:,} bytes · Backup and restore limit {amount}'
                else:
                    message = f'This file exceeds the {amount} limit. Backup and restore are unavailable.'
        self.selection_info.setText(message)
        self.backup_button.setEnabled(available)
        self.restore_button.setEnabled(available)

    def _current_context(self):
        current = save_context(self.game, self.config_loader.load(), self.policy)
        if current != self.context:
            raise ValueError('The save location or emulator changed. Reopen Saves and recovery.')
        return current

    def selected_target(self):
        row = self.files.currentRow()
        if row < 0:
            raise ValueError('Select one existing save file first.')
        return self._current_context().target(*self.targets[row])

    def run_action(self, action):
        try:
            action()
            self.refresh()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, 'Save operation unavailable', str(exc))

    def enable_isolation(self):
        answer = QMessageBox.question(self, 'Start separate save storage?',
            'RetroVault will reuse this edition’s separate saves if available. Otherwise it will start '
            'with empty folders. Files in RetroArch’s original folders stay in place. Continue?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self.run_action(lambda: self._change_routing(self.policy.enable))

    def _change_routing(self, action):
        context = self._current_context()
        action(self.session, context.local_file_id, context.core, str(context.rom))

    def backup(self):
        def action():
            path = self.recovery.backup(self.selected_target())
            QMessageBox.information(self, 'Backup saved', str(path))
        self.run_action(action)

    def disable_isolation(self):
        answer = QMessageBox.question(self, 'Return to existing save routing?',
            'RetroArch will use its existing save routing again. Separate saves remain on disk; '
            'nothing is moved, deleted or merged. Continue?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self.run_action(lambda: self._change_routing(self.policy.disable))

    def restore(self):
        def action():
            filename, _ = QFileDialog.getOpenFileName(self, 'Select matching save backup',
                                                      str(self.recovery.backup_root), 'Save backups (*.rvsave)')
            if not filename:
                return
            target = self.selected_target()

            def confirm(current_size, backup_size):
                answer = QMessageBox.question(self, 'Restore this save?',
                    f'Replace {target.path.name} ({current_size:,} bytes) with the matching backup '
                    f'{Path(filename).name} ({backup_size:,} bytes)?\n\n'
                    'RetroVault will back up the current save first.',
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No)
                if answer != QMessageBox.StandardButton.Yes:
                    return False
                if self.selected_target() != target:
                    raise ValueError('The game or emulator changed. Select the backup again.')
                return True

            result = self.recovery.restore(target, filename, confirm=confirm)
            if result is None:
                return
            message = 'Save restored. Safety backup: ' + result['safety_backup']
            if result['permission_warning']:
                message += '\nPermissions could not be restored: ' + result['permission_warning']
            QMessageBox.information(self, 'Save restored', message)
        self.run_action(action)
