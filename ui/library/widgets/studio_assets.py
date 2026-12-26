"""Installed screen art and effects. Keep assignment and effective launch choices separate."""
from hashlib import sha256
from pathlib import Path

from PyQt6.QtCore import Qt, QSignalBlocker
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QSizePolicy

from services import file_guard
from services.artwork.collection import MAX_BYTES, image_type
from services.emulators.models import DIRECT, RETROARCH, selected_backend
from services.media_paks import DISPLAY_SYSTEMS
from services.presentation.platform_policy import PlatformPresentationPolicyRegistry, PlatformPresentationPolicyState
from services.presentation.visual_tuning import controls
from ui.pages.media_paks import _Tab, _button, _label, _row
from ui.widgets.browser_filter import BrowserFilter
from .presentation_studio import TVAdjustments


def _paths(field, asset):
    if field == 'overlay':
        return asset.config_path, asset.relative_config, asset.image_paths
    return asset.preset_path, asset.relative_preset, asset.shader_paths


def _snapshot(field, asset, root):
    """Bind the selection to the displayed descriptor and inputs. Never run them here."""
    source, relative, media = _paths(field, asset)
    root = Path(root).expanduser().resolve(strict=True)
    path = source.expanduser().resolve(strict=True)
    if not asset.ready or not path.is_relative_to(root) or path != root / relative:
        raise ValueError('Choose an installed file in this folder.')
    if len(media) > 256:
        raise ValueError('This set has too many files to check here.')
    digest = sha256(file_guard.read(path, limit=1024 * 1024)).digest()
    stamps, picture = [], None
    for member in media:
        if not member.is_file():
            raise ValueError('A picture or effect file is missing.')
        info = member.stat()
        stamps.append((str(member), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
    if field == 'overlay':
        # Never use an arbitrary path from a downloaded descriptor as a media preview.
        image = media[0].resolve(strict=True)
        if image.is_relative_to(root):
            picture = file_guard.read(image, limit=MAX_BYTES)
            image_type(picture)
    return (str(path), digest, tuple(stamps)), picture


class Effects(_Tab, TVAdjustments):
    def __init__(self, studio, field):
        overlay = field == 'overlay'
        super().__init__('Screen overlays' if overlay else 'Screen filters',
                         'An overlay is a picture around or over the game.' if overlay else
                         'A filter changes the game picture, for example to imitate an old TV. '
                         'RetroArch calls these shaders.')
        self.studio = studio
        self.field = field
        self.source = studio.hub.galleries[field]
        self.service = studio.hub.presentation
        picker = studio.picker
        self.scope, self.target = picker.key, picker.target()
        self.name = 'overlay' if overlay else 'filter'
        self.saved = self.stamp = None
        self.current = _label('', 'PakNotice')
        self.body.addWidget(self.current)
        self.current_game = self.target
        if self._tuning_available():
            self._build_tuning_ui(self.body, scope=self.scope + 's')
            self.tuning_panel.setToolTip('Brightness controls light. Mask strength adjusts the texture of a TV screen. '
                                         'Scanlines add horizontal lines on supported systems.')
            self._refresh_tuning()
        self.listing = QListWidget()
        self.listing.setAccessibleName('Installed ' + self.name + 's')
        self.listing.setMinimumSize(145, 134)
        self.listing.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        hint = 'No files here yet. Check the folder in Settings.'
        if studio.playing is None:
            hint += ' Or open Get media.' if overlay else ' Or open Included filters.'
        self.search = BrowserFilter(self.listing, 'Find ' + self.name + 's', hint)
        self.reload = _button('Refresh', 'Check the local folder again.', lambda: self.scan(True))
        self.search.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        _row(self.body, self.search, self.reload)
        row = QHBoxLayout()
        row.addWidget(self.listing, 3)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setWordWrap(True)
        self.preview.setMinimumWidth(140)
        self.preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.preview.setTextFormat(Qt.TextFormat.PlainText)
        self.preview.setVisible(overlay)
        row.addWidget(self.preview, 2)
        self.body.addLayout(row, 1)
        self.caption = _label('')
        self.body.addWidget(self.caption)
        self.as_frame = _button('Try as a bezel…', 'Preview this single picture for Managed Libretro. '
                                'Use this frame saves it.', self.try_frame)
        self.as_frame.hide()
        self.reset = _button({'game': 'Use system setting', 'system': 'Use default', 'default': 'Reset default'}[self.scope],
                             'Remove just this ' + self.name + ' choice. Files and other settings stay in place.',
                             self.clear)
        self.apply = _button('Save ' + self.name, 'Save this RetroArch choice for the selected scope.', self.save, True)
        _row(self.body, self.as_frame, None, self.reset, self.apply)
        self.body.addWidget(self.status)
        self.listing.currentRowChanged.connect(self._remember)
        self.listing.itemClicked.connect(self._keep_preview)
        self.scan()

    def _tuning_available(self):
        if (self.field != 'shader' or self.studio.backend != RETROARCH or self.scope == 'default'
                or not controls(self.studio.picker.platform)):
            return False
        if self.scope == 'system':
            policy = PlatformPresentationPolicyRegistry.state_for(self.studio.picker.platform)
            return policy == PlatformPresentationPolicyState.READY
        if not self.target.local_file_id.startswith('local-file:'):
            return False
        try:
            decision = self.service.state_for(self.target).launch_decision
        except (OSError, ValueError, RuntimeError):
            return False
        return bool(decision and decision.available and decision.package)

    def _check_tuning(self):
        self.studio.check_active(self)
        if (self.tuning_scope.currentData() != self.scope + 's' or
                selected_backend(self.studio.hub.preferences.config(), self.studio.picker.platform) != RETROARCH):
            raise ValueError('The player or selection changed. Reopen Media Studio.')
        super()._check_tuning()

    def refresh(self):
        self._refresh_tuning()
        self.studio.hub.refresh_effects()

    def _state(self):
        return self.service.assignment_display_state(self.target)

    def describe(self):
        self.reset.setEnabled(False)
        state = self._state()
        self.saved = getattr(state[self.scope], self.field)
        text = 'Saved here  ·  ' + (Path(self.saved).name if self.saved else 'No override')
        self.current.setToolTip(self.saved)
        platform = self.studio.picker.platform
        policy = PlatformPresentationPolicyRegistry.state_for(platform)
        if self.studio.backend == DIRECT:
            text += '\nFor Managed Libretro, choose Bezels. This choice is for RetroArch only.'
        elif self.studio.backend != RETROARCH:
            text += '\nThis choice is for RetroArch. The current player uses its own display.'
        elif policy == PlatformPresentationPolicyState.READY:
            text += '\nThe built-in RetroVault set takes priority over saved RetroArch choices here.'
        elif state['error'] and self.scope == 'game':
            text += '\nCheck the launch setup. ' + state['error']
        elif self.scope == 'game':
            reference = getattr(state['effective'], self.field)
            text += '\nAt play  ·  ' + (Path(reference).name if reference else 'Player default')
        else:
            text += '\nMore specific choices and built-in RetroVault sets take priority.'
        self.current.setText(text)
        self.reset.setEnabled(bool(self.saved))

    def _keep_preview(self, *_):
        if self.stamp:
            self.studio.previews[self.field] = self.stamp[0]

    def _remember(self, *_):
        index = self.listing.currentRow()
        if index >= 0 and not self.listing.isRowHidden(index):
            self.studio.previews[self.field] = str(_paths(self.field, self.entries[index])[0])
        else:
            self.studio.previews.pop(self.field, None)
        self.show_choice()

    def scan(self, refresh=False):
        self.apply.setEnabled(False)
        self.tell('')
        with QSignalBlocker(self.listing):
            self.listing.clear()
            self.entries = []
            try:
                self.describe()
                if refresh or self.field not in self.studio.assets:
                    self.studio.assets[self.field] = tuple(self.source.scan())
                self.entries = self.studio.assets[self.field]
            except (OSError, ValueError, RuntimeError) as exc:
                self.tell(f'Could not read the current choices. {exc}', True)
            choice = self.studio.previews.get(self.field, self.saved)
            current = -1
            for index, item in enumerate(self.entries):
                path, relative, _ = _paths(self.field, item)
                row = QListWidgetItem(str(relative) + ('' if item.ready else '  ·  Incomplete'))
                row.setToolTip(str(path))
                if not item.ready:
                    row.setFlags(row.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                elif choice in (str(path), str(relative)):
                    current = index
                self.listing.addItem(row)
            self.listing.setCurrentRow(current)
        self.search.refresh()
        self.show_choice()
        if current == -1 and self.field in self.studio.previews:
            self.tell('That file is no longer available. Refresh and choose another one.', True)

    def preview_download(self, available):
        """Preview only this scope's downloaded border. Save stays an explicit choice."""
        from services.artwork.catalog import Target
        from services.media_borders import overlay_location
        from services.media_paks import PICTURES, overlay_picture

        system = self.studio.picker.platform
        target = None
        if system not in PICTURES or self.scope == 'default':
            return
        try:
            if 'game_overlay' in available and self.scope == 'game':
                digest = overlay_picture(system, self.target.local_file_id)
                if not digest:
                    return
                target = Target.from_game(self.target)
            elif 'overlay' in available:
                digest = PICTURES[system]['day'].digest
            else:
                return
            _, path, _ = overlay_location(self.source.directory, system, digest, target)
        except (OSError, ValueError) as exc:
            self.tell(str(exc), True)
            return
        for i, overlay in enumerate(self.entries):
            if overlay.ready and _paths('overlay', overlay)[0] == path:
                with QSignalBlocker(self.listing):
                    self.listing.setCurrentRow(i)
                self.show_choice()
                break

    def show_choice(self):
        self.stamp = None
        self.apply.setEnabled(False)
        self.as_frame.hide()
        self.preview.setText('Select a picture')
        self.caption.setText('')
        index = self.listing.currentRow()
        if index < 0 or self.listing.isRowHidden(index):
            return
        item = self.entries[index]
        try:
            self.stamp, picture = _snapshot(self.field, item, self.source.directory)
        except (OSError, RuntimeError, ValueError) as exc:
            self.caption.setText(f'Check these files first. {exc}')
            return
        filename, relative, media = _paths(self.field, item)
        self.caption.setText('Preview  ·  ' + str(relative) if self.field == 'overlay'
                             else 'Selected filter  ·  ' + str(relative))
        self.caption.setToolTip(str(filename))
        if self.field == 'overlay':
            if picture:
                image = QPixmap()
                if image.loadFromData(picture):
                    self.preview.setPixmap(image.scaled(226, 144, Qt.AspectRatioMode.KeepAspectRatio,
                                                        Qt.TransformationMode.SmoothTransformation))
            else:
                self.preview.setText('Image is outside the overlay folder.')
            self.as_frame.setVisible(self.studio.picker.platform in DISPLAY_SYSTEMS and len(media) == 1 and bool(picture))
        self.apply.setEnabled(self.saved is not None and self.saved != self.stamp[0])

    def selected(self):
        self.studio.check_active(self)
        index = self.listing.currentRow()
        if self.stamp is None or index < 0 or self.listing.isRowHidden(index):
            raise ValueError('Choose an installed file first.')
        item = self.entries[index]
        if item not in self.source.scan() or _snapshot(self.field, item, self.source.directory)[0] != self.stamp:
            raise ValueError('The files changed. Refresh and choose again.')
        return self.stamp[0]

    def try_frame(self):
        try:
            path = self.selected()
            self.studio.preview_frame(path)
        except (OSError, RuntimeError, ValueError) as exc:
            self.tell(str(exc), True)

    def save(self):
        self._change(False)

    def clear(self):
        self._change(True)

    def _change(self, reset):
        try:
            self.studio.check_active(self)
            if self.saved is None or getattr(self._state()[self.scope], self.field) != self.saved:
                raise ValueError('The saved choice changed. Refresh and choose again.')
            if reset:
                self.service.clear_assignment(self.field, self.scope, self.target)
            else:
                self.service.assign(self.field, self.scope, self.selected(), self.target)
        except (OSError, RuntimeError, ValueError) as exc:
            self.tell(str(exc), True)
            return
        self.studio.hub.refresh_effects()
        try:
            self.describe()
            self.show_choice()
        except (OSError, RuntimeError, ValueError) as exc:
            self.tell(f'Saved. Reopen Media Studio to read the change. {exc}', True)
            return
        self.tell('Choice cleared.' if reset else 'RetroArch choice saved.')
