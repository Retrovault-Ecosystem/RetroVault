"""A local, per-game gallery. Provider work always starts from an explicit control."""
from pathlib import Path

from PyQt6.QtCore import Qt, QSignalBlocker, pyqtSignal
from PyQt6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QInputDialog,
                             QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy, QSlider,
                             QStackedWidget, QVBoxLayout, QWidget)

from services.artwork.collection import Image, ROLES, artwork_root, face_set
from .box_art import ArtView


def _button(text, hint, slot, primary=False):
    item = QPushButton(text)
    item.setObjectName('PakAction' if primary else 'PakButton')
    item.setAutoDefault(False)
    item.setToolTip(hint)
    item.setAccessibleDescription(hint)
    item.clicked.connect(slot)
    return item


def _line(layout, text='', role='PakBody'):
    label = QLabel()
    label.setObjectName(role)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    label.setText(text)
    layout.addWidget(label)
    return label


class _Gallery:
    """One album and set of editing controls for both the standalone and embedded views."""

    def _build(self, game, folder, *, embedded=False):
        from .game_card import CoverLabel, short_system
        self.fixed_game = embedded
        body = QHBoxLayout(self)
        margins = (0, 4, 0, 0) if embedded else (18, 18, 16, 18)
        body.setContentsMargins(*margins)
        body.setSpacing(13 if embedded else 20)
        left = QVBoxLayout()
        body.addLayout(left, 3)
        self.stage = QStackedWidget()
        self.image = CoverLabel()
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.view = ArtView()
        if embedded:
            self.view.setMinimumSize(128, 115)
        self.stage.addWidget(self.image)
        self.stage.addWidget(self.view)
        left.addWidget(self.stage, 1)
        self.rotate = QWidget()
        bar = QHBoxLayout(self.rotate)
        bar.setContentsMargins(0, 1, 0, 1)
        self.slider = QSlider(Qt.Orientation.Horizontal, self.rotate)
        self.slider.setRange(0, 359)
        self.slider.setAccessibleName('Box rotation in degrees')
        self.slider.valueChanged.connect(self.view.turn)
        self.view.angle_changed.connect(self.angle)
        for label, angle in (('Front', 0), ('Spine', 90), ('Back', 180)):
            bar.addWidget(_button(label, f'Turn to the {label.lower()} of the box.',
                                  lambda _, a=angle: self.view.turn(a)))
        if embedded:
            self.slider.hide()
        else:
            bar.addWidget(self.slider, 1)
        left.addWidget(self.rotate)
        self.hint = _line(left, '', 'LibrarySubtitle')
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.switch = _button('View in 3D', 'Rotate the real cover scans or open one flat to read it.',
                              self._switch_view)
        left.addWidget(self.switch)
        aside = QScrollArea()
        aside.setWidgetResizable(True)
        aside.setFrameShape(QScrollArea.Shape.NoFrame)
        aside.setMinimumWidth(248 if embedded else 300)
        aside.setWidget(QWidget())
        body.addWidget(aside, 2)
        info = QVBoxLayout(aside.widget())
        info.setContentsMargins(1, 0, 8, 1)
        info.setSpacing(10)
        if embedded:
            _line(info, 'Picture on the Library card', 'SectionTitle')
        else:
            _line(info, short_system(game), 'LibrarySubtitle')
            title = _line(info, str(game.name), 'PakTitle')
            title.setMaximumHeight(title.fontMetrics().lineSpacing() * 3 + 10)
            title.setToolTip(str(game.name))
        self.mode = QComboBox()
        self.mode.setAccessibleName('Artwork view')
        self.mode.setMinimumContentsLength(15)
        self.mode.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        info.addWidget(self.mode)
        self.variants = QComboBox()
        self.variants.setAccessibleName('Alternate pictures')
        self.variants.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        info.addWidget(self.variants)
        self.caption = _line(info)
        self.card = _button('Use on Library card', 'Show this view for this game on every launch.',
                            lambda: self._use(False), True)
        self.reset = _button('Use system setting', 'Follow the system or Library card style again.',
                             lambda: self._use(True))
        info.addWidget(self.card)
        info.addWidget(self.reset)
        self.add = _button('Add a local picture…', 'Copy one PNG, JPEG or WebP into this album. '
                           'You pick the type. Your original stays in place.', self._add)
        self.online = _button('Find or refresh artwork…', 'Choose what to download just for this game.',
                              self._downloads, True)
        info.addWidget(self.add)
        info.addWidget(self.online)
        self.status = _line(info, '', 'PakNotice')
        self.status.hide()
        if not embedded:
            info.addSpacing(8)
            _line(info, 'Match pictures from a folder', 'SectionTitle')
            self.filename = QLineEdit(Path(str(getattr(game, 'rom', '') or '')).stem + '.png')
            self.filename.setAccessibleName('Suggested cover filename')
            self.filename.setReadOnly(True)
            self.filename.setCursorPosition(0)
            self.filename.setToolTip('Use the same name for a JPG or WebP. Press Ctrl+A, then Ctrl+C to copy.')
            info.addWidget(self.filename)
            base = artwork_root(folder)
            shown = Path('~') / base.relative_to(Path.home()) if base.is_relative_to(Path.home()) else base
            self.folder = _line(info, str(shown), 'LibrarySubtitle')
            self.folder.setMaximumHeight(44)
            self.folder.setToolTip(str(base))
            _line(info, 'Use that filename in Box Front, Box Back or Spine folders, then refresh the Library.')
            info.addStretch()
            buttons = QHBoxLayout()
            self.settings = _button('Artwork settings', 'Choose your local artwork folder.', lambda: self.settings_requested.emit())
            self.settings.clicked.connect(self.accept)
            close = _button('Done', 'Return to the game.', self.accept)
            close.setDefault(True)
            buttons.addWidget(self.settings)
            buttons.addWidget(close)
            info.addLayout(buttons)
        else:
            info.addStretch()
        self._aside = aside
        self.mode.currentIndexChanged.connect(self._types)
        self.variants.currentIndexChanged.connect(self._show)
        self.selected = None
        self.pictures = ()
        self._reload()
        if self.jobs:
            self.jobs.changed.connect(self._changed)
            self.jobs.busy_changed.connect(self._busy)
        self._busy(bool(self.jobs and self.jobs.worker))

    def _busy(self, busy):
        for b in (self.add, self.online, self.card, self.reset):
            b.setEnabled(bool(self.jobs) and not busy)

    def _changed(self, game):
        if self.game is game:
            self._reload(self.mode.currentData(), self.selected)

    def _reload(self, requested=None, active=None):
        self.pictures = tuple(getattr(self.game, 'artwork_items', ()))
        path = getattr(self.game, 'artwork', '')
        if not self.pictures and path and Path(path).is_file():
            self.pictures = (Image('front', path),)
        if not self.pictures:
            self.image.set_missing(self.game)
        roles = {i.role for i in self.pictures}
        if not active:
            active = next((i for i in self.pictures if i.path == path), None)
        if not requested:
            requested = '3d' if getattr(self.game, 'artwork_style', '') else active.role if active else ''
        with QSignalBlocker(self.mode):
            self.mode.clear()
            for key, name in ROLES.items():
                if key in roles:
                    self.mode.addItem(name, key)
                if key == 'front' and roles.intersection({'front', 'back', 'spine'}):
                    self.mode.addItem('3D box  ·  Rotate', '3d')
            self.mode.setCurrentIndex(max(0, self.mode.findData(requested)))
        self.mode.setVisible(bool(self.pictures))
        self.has_box = self.mode.findData('3d') >= 0
        self._types(active=active)

    def _types(self, *_, active=None):
        mode = self.mode.currentData()
        if mode == '3d':
            self.group = [p for p in self.pictures if p.role == 'front']
            regions = {p.region for p in self.group}
            for item in self.pictures:
                if item.role in ('back', 'spine') and item.region not in regions:
                    self.group.append(item)
                    regions.add(item.region)
        else:
            self.group = [p for p in self.pictures if p.role == mode]
        with QSignalBlocker(self.variants):
            self.variants.clear()
            for index, item in enumerate(self.group, 1):
                label = '  ·  '.join(filter(None, [item.region, item.source]))
                self.variants.addItem(f'{index} / {len(self.group)}   {label}')
                self.variants.setItemData(index-1, item.path, Qt.ItemDataRole.ToolTipRole)
            if active and active not in self.group and active.region:
                active = next((p for p in self.group if p.region == active.region), None)
            if active in self.group:
                self.variants.setCurrentIndex(self.group.index(active))
        self.variants.setVisible(len(self.group) > 1)
        self._show()

    def _show(self):
        self.selected = self.group[self.variants.currentIndex()] if self.group else None
        rotating = self.mode.currentData() == '3d'
        self.rotate.setVisible(rotating)
        self.switch.setVisible(self.has_box)
        self.switch.setEnabled(True)
        self.switch.setText('View in 3D')
        self.stage.setCurrentWidget(self.view if self.selected else self.image)
        self.card.setText('Use 3D box on card' if rotating else 'Use on Library card')
        self.card.setVisible(bool(self.selected) and (not rotating or self.selected.role == 'front'))
        self.reset.setVisible(bool(getattr(self.game, 'artwork_choice', '')))
        if not self.selected:
            self.caption.setText(getattr(self.game, 'artwork_note', '') or
                                 'No local picture yet. Add your own or choose which images to download.')
            self.hint.setText('RetroVault illustration')
            return
        self.view.choose(self.pictures, self.selected, rotating)
        self.caption.setToolTip(self.selected.path)
        if rotating:
            self.view.turn(27 if self.selected.role == 'front' else 160)
        else:
            self.caption.setText('  ·  '.join(filter(None, (self.selected.source, self.selected.region))))
            self.hint.setText('Scroll to zoom  ·  Drag to pan')

    def _switch_view(self):
        if self.view.box:
            self._reload(self.face.role, self.face)
        else:
            active = self.selected
            self._reload('3d', active)
            self.view.turn({'back': 180, 'spine': 90}.get(active.role, 27))
        self.view.setFocus()

    def angle(self, angle):
        with QSignalBlocker(self.slider):
            self.slider.setValue(angle)
        if self.view.box:
            side = ('front', 'spine', 'back', 'edge')[((angle + 45) // 90) % 4]
            self.face = face_set(self.pictures, self.selected).get(side)
            ready = self.face is not None and side not in self.view.box.missing
            self.switch.setEnabled(ready)
            self.switch.setText('Open ' + ROLES[side].lower() + ' flat to zoom' if ready
                                else 'No scan for this side')
            missing = [role for role in ('front', 'back', 'spine') if role in self.view.box.missing]
            note = 'Missing ' + ', '.join(missing) if missing else 'All three faces available'
            self.caption.setText('  ·  '.join(filter(None, (self.selected.region, note))))
            self.hint.setText(f'Drag to rotate  ·  ←  →  ·  {angle}°')

    def _tell(self, text):
        self.status.setText(text)
        self.status.show()
        self._aside.ensureWidgetVisible(self.status)

    def _use(self, reset):
        choice = '' if reset else ('3d:' if self.view.box else '') + self.selected.choice
        try:
            if self.fixed_game:
                self.studio.check_active(self)
            self.jobs.edit(self.game, choice=choice)
        except (OSError, ValueError) as exc:
            self._tell(str(exc))
            return
        self._tell('Following the system or Library setting.' if reset else 'Saved for this game.')

    def _add(self):
        role, ok = QInputDialog.getItem(self, 'Add a picture', 'What type of artwork is this?',
                                        list(ROLES.values()), max(0, list(ROLES).index(self.selected.role)
                                                                  if self.selected else 0), False)
        if not ok:
            return
        filename, _ = QFileDialog.getOpenFileName(self, 'Choose a picture', '',
                                                  'Artwork (*.png *.jpg *.jpeg *.webp *.PNG *.JPG *.JPEG *.WEBP)')
        if filename:
            try:
                if self.fixed_game:
                    self.studio.check_active(self)
                key = next(k for k, text in ROLES.items() if text == role)
                image = self.jobs.edit(self.game, path=filename, role=key)
            except (OSError, ValueError) as exc:
                self._tell(str(exc))
                return
            self._reload(key, image)
            self._tell('Picture added to this game.')

    def _downloads(self):
        from ui.pages.artwork import ArtworkDialog
        ArtworkDialog(self, self.jobs, self.game,
                      target='selected' if getattr(self, 'fixed_game', False) else None).open()


class CoverPreview(QDialog, _Gallery):
    settings_requested = pyqtSignal()

    def __init__(self, parent, game, folder):
        super().__init__(parent)
        self.game = game
        self.jobs = getattr(parent, 'artwork_jobs', None)
        self.setWindowTitle('Game artwork')
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(900, 590)
        area = self.screen().availableGeometry()
        self.resize(min(self.width(), area.width()-48), min(self.height(), area.height()-80))
        self.setMinimumSize(620, 410)
        self._build(game, folder)


class StudioGallery(QWidget, _Gallery):
    """A docked album. Its editor can never target a different card."""

    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.game = studio.picker.game
        self.jobs = studio.hub.jobs
        self._build(self.game, self.jobs.directory, embedded=True)
