"""One download surface for the selected game, a console or the entire Library."""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QComboBox, QDialog, QGridLayout, QProgressBar, QScrollArea,
                             QVBoxLayout, QWidget)

from services.artwork.collection import CARDS, DOWNLOADS, Options, ROLES
from .media_paks import _button, _label, _panel, _row, MediaCheck


def _check(text, tip, value):
    control = MediaCheck(text)
    control.setObjectName('MediaCheck')
    control.setToolTip(tip)
    control.setAccessibleDescription(tip)
    control.setChecked(value)
    return control


def _combo(name):
    field = QComboBox()
    field.setAccessibleName(name)
    field.setMinimumContentsLength(13)
    field.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    field.currentTextChanged.connect(field.setToolTip)
    return field


class ArtworkDialog(QDialog):
    """Button actions capture current choices. Only Save changes future behavior."""

    def __init__(self, parent, jobs, game=None, *, target=None):
        super().__init__(parent)
        self.setWindowTitle('Library artwork')
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        screen = self.screen().availableGeometry()
        self.resize(min(875, screen.width()-52), min(740, screen.height()-85))
        self.jobs = jobs
        self.game = game
        self.target = target
        options = jobs.options
        layout = QVBoxLayout(self)
        layout.setContentsMargins(21, 17, 21, 15)
        layout.setSpacing(10)
        heading = _label('Library artwork', 'PakTitle')
        folder = _button('Artwork folder…', str(jobs.directory), self._folder)
        folder.setVisible(game is None and target is None)
        _row(layout, heading, folder)
        self.scope = _combo('Which games to update')
        self._targets()
        self.target_hint = _label('')
        _row(layout, self.scope, self.target_hint)
        self.scope.currentIndexChanged.connect(self._count)
        self._count()
        scroll = QScrollArea()
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(QWidget())
        content = QVBoxLayout(scroll.widget())
        content.setContentsMargins(1, 1, 8, 1)
        content.setSpacing(12)
        layout.addWidget(scroll, 1)

        one = _panel(content)
        self.one_cover = one.parentWidget()
        one.addWidget(_label('One cover per game', 'SectionTitle'))
        one.addWidget(_label('Get a matching front cover for each empty card. Keep existing artwork '
                             'and skip uncertain matches. No extra regions or alternate pictures.'))
        choices = _panel(content)
        self.extra_pictures = choices.parentWidget()
        self.all_types = _button('Select all', 'Choose every online picture type.', self._select_all)
        self.covers = _button('3D box set', 'Choose the front, back and spine for a rotating box.',
                              lambda: self._select(('front', 'back', 'spine')))
        _row(choices, _label('Pictures to get', 'SectionTitle'), self.covers, self.all_types)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(9)
        self.types = {}
        for n, role in enumerate(DOWNLOADS):
            source = ('the community catalog or Libretro' if role == 'front' else
                      'the community catalog' if role in ('back', 'spine', 'cart', 'cart_back', 'disc')
                      else 'Libretro')
            check = self.types[role] = _check(ROLES[role], f'Look for {ROLES[role].lower()} from {source}.',
                                              role == 'front')
            grid.addWidget(check, n//3, n%3)
            check.toggled.connect(self._types_changed)
        self._types_changed()
        choices.addLayout(grid)
        choices.addWidget(_label('Automatic downloads only fill empty cards with one matching cover. '
                                 'Extra picture types require a separate selection here.'))
        choices.addWidget(_label('3D box set selects the scans for a rotating box. Open Game info → Artwork '
                                 'to turn it or add your own manuals, full scans, flyers and more.'))
        self._count()

        providers = _panel(content)
        providers.addWidget(_label('Picture sources', 'SectionTitle'))
        self.scans = _check('Community scans', 'Cover, back, spine, cartridge and disc scans from the '
                            'LaunchBox Games Database via Denarmo’s public catalog.', options.scans)
        self.thumbnails = _check('Libretro thumbnails', 'Covers, gameplay pictures, title screens and clear logos.',
                                 options.thumbnails)
        _row(providers, self.scans, self.thumbnails, None)
        providers.addWidget(_label('GitHub supplies the public lists and Libretro pictures. Community scans come '
                                   'from the LaunchBox Games Database. Matching happens on this computer. '
                                   'Providers see requested lists and pictures. No game files are uploaded.'))
        providers.addWidget(_label('Each run transfers up to 1 GB. Available pictures vary by game and system. '
                                   'For personal use.'))

        defaults = _panel(content)
        defaults.addWidget(_label('Library defaults  ·  All games', 'SectionTitle'))
        self.card = _combo('Preferred picture for Library cards')
        for key, value in CARDS.items():
            self.card.addItem(value, key)
        self.card.setCurrentIndex(self.card.findData(options.card))
        self.period = _combo('Recheck empty cards for a matching front cover')
        for name, days in (('Off', 0), ('Every week', 7), ('Every 30 days', 30), ('Every 90 days', 90)):
            self.period.addItem(name, days)
        self.period.setCurrentIndex(self.period.findData(options.days))
        self.auto = _check('Fill missing artwork after imports and on startup',
                           'Checks new games on every system. Gets one matching front cover per game.', options.missing)
        _row(defaults, _label('Card picture'), self.card)
        defaults.addWidget(self.auto)
        _row(defaults, _label('Recheck missing covers'), self.period)
        defaults.addWidget(_label('Applies to every system. Your pictures come first. If there’s no exact match, '
                                  'you’ll see a RetroVault title card until a cover is available.'))
        self.path = _label(str(jobs.directory), 'PakPath')
        self.path.setToolTip(str(jobs.directory))
        defaults.addWidget(self.path)
        self.save = _button('Save preferences', 'Save card style, sources and automatic choices. '
                            'Automatic downloads only check for missing front covers.', self._save)
        defaults.addWidget(self.save)
        if target is not None:
            defaults.parentWidget().hide()
        content.addStretch()

        self.status = _label('', 'PakNotice')
        self.status.setMaximumHeight(78)
        layout.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setAccessibleName('Artwork search progress')
        self.bar.setTextVisible(False)
        self.bar.setMaximumHeight(7)
        layout.addWidget(self.bar)
        self.find = _button('Find missing', 'Get only missing pictures for the chosen games. Skip existing files.',
                            lambda: self._start('missing'), True)
        self.refresh = _button('Refresh artwork', 'Recheck the available artwork. Existing covers stay in place.',
                               lambda: self._start('refresh'))
        self.cancel = _button('Cancel download', 'Keep finished pictures and stop this task.', jobs.cancel)
        self.done = _button('Close', 'Return to the Library. An active download continues in the background.', self.accept)
        _row(layout, self.find, self.refresh, self.cancel, None, self.done)
        for button in (self.find, self.refresh, self.cancel, self.done, self.covers, self.all_types, self.save, folder):
            button.setAutoDefault(False)
        jobs.progress.connect(self._progress)
        jobs.busy_changed.connect(self._busy)
        jobs.notice.connect(self._notice)
        jobs.discovery.busy_changed.connect(self._scanning)
        jobs.library.catalog_changed.connect(self._targets)
        self._busy(bool(jobs.worker))
        self._progress(jobs.count, jobs.total)
        self._notice(jobs.status or 'Nothing downloads until you choose. Local pictures work offline.')

    def _targets(self):
        old = self.scope.currentData()
        self.scope.clear()
        games = self.jobs.library.all_games
        candidate = self.game or self.jobs.library.details.current_game
        self.selected = candidate if any(g is candidate for g in games) else None
        if self.selected:
            self.scope.addItem('Game  ·  ' + self.selected.name, 'selected')
        self.scope.addItem('Entire Library', 'all')
        systems = {g.rvdb_platform_id: g.platform for g in games if g.rvdb_platform_id}
        for platform, label in sorted(systems.items(), key=lambda item: item[1].casefold()):
            self.scope.addItem('System  ·  ' + label, platform)
        wanted = self.target if self.target is not None else old if old is not None else ('selected' if self.game else 'all')
        self.scope.setCurrentIndex(self.scope.findData(wanted))
        if hasattr(self, 'target_hint'):
            self._count()

    def _games(self):
        item = self.scope.currentData()
        if self.target is not None and item != self.target:
            return ()
        if item == 'selected':
            return (self.selected,) if self.selected else ()
        return tuple(g for g in self.jobs.library.all_games if item == 'all' or g.rvdb_platform_id == item)

    def _count(self):
        n = len(self._games())
        self.target_hint.setText(f'{n:,} game' + ('' if n == 1 else 's'))
        self.scope.setToolTip(self.scope.currentText())
        if hasattr(self, 'extra_pictures'):
            individual = self.scope.currentData() == 'selected' and n == 1
            self.extra_pictures.setVisible(individual)
            self.one_cover.setVisible(not individual)
            if not individual:
                # Switching from a single game's editor must never turn its
                # temporary choices into a system or Library-wide transfer.
                self._select(('front',))

    def _notice(self, text):
        self.status.setText(text)
        self.status.setToolTip('\n'.join([text, *self.jobs.failures]))

    def _progress(self, done, total):
        self.bar.setRange(0, max(1, total))
        self.bar.setValue(done)

    def _busy(self, busy):
        self.cancel.setVisible(busy)
        self.bar.setVisible(busy)
        self.scope.setDisabled(busy or self.target is not None)
        self._scanning(self.jobs.discovery.busy)

    def _scanning(self, scanning):
        for button in (self.save, self.find, self.refresh):
            button.setEnabled(not scanning and not self.jobs.worker)

    def _folder(self):
        self.accept()
        self.jobs.window._open_artwork_settings()

    def _options(self):
        return Options(self.auto.isChecked(), self.period.currentData(),
                       tuple(k for k, b in self.types.items() if b.isChecked()),
                       self.card.currentData(), False, self.scans.isChecked(),
                       self.thumbnails.isChecked())

    def _select_all(self):
        self._select(() if all(b.isChecked() for b in self.types.values()) else DOWNLOADS)

    def _types_changed(self):
        full = all(b.isChecked() for b in self.types.values())
        self.all_types.setText('Clear all' if full else 'Select all')
        tip = 'Clear the picture choices. Your files stay in place.' if full else 'Choose every online picture type.'
        self.all_types.setToolTip(tip)
        self.all_types.setAccessibleDescription(tip)

    def _select(self, keys):
        for k, button in self.types.items():
            button.setChecked(k in keys)

    def _start(self, mode):
        self.jobs.start(mode, self._games(), self._options(),
                        individual=self.scope.currentData() == 'selected')

    def _save(self):
        if self.target is not None:
            return
        try:
            self.jobs.configure(self._options())
        except (OSError, ValueError) as exc:
            self._notice(str(exc))
            return
        self._notice('Preferences saved. Individual game choices take priority.')
