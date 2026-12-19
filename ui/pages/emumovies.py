"""Interactive EmuMovies sign-in, pack review and local media placement."""
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from PyQt6.QtCore import QProcess, QProcessEnvironment, QSignalBlocker, Qt, QTimer, QUrl
from PyQt6.QtGui import QDesktopServices, QPixmap
from PyQt6.QtWidgets import (QDialog, QFileDialog, QFrame, QGridLayout, QLabel,
                             QLineEdit, QListWidget, QListWidgetItem, QProgressBar, QPushButton,
                             QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from services import emumovies as em, file_guard
from services.artwork.collection import ROLES
from services.media_paks import (
    CLASSIC, MOVIE_SYSTEMS, display_editions, frame_id, game_display, movie_override,
)
from ui.library.widgets.studio_targets import TargetPicker, card_key, current_card, file_key
from ui.pages.artwork import _combo
from ui.pages.media_paks import _button, _label, _panel, _row
from ui.widgets import emumovies_browser
from ui.widgets.media_download import MediaThread
from ui.widgets.media_preview import Bezel, FramePreview

KINDS = {
    'art': ('Artwork', 'Pictures for your Library. Pick the type of picture you want to add.'),
    'bezel': ('Bezel', 'A PNG frame with a clear middle for Managed Libretro on NES or SNES.'),
    'overlay': ('Screen overlay', 'A still PNG in Media → Overlays. You choose where to use it later. '
                'RetroVault creates the settings itself and skips scripts and presets.'),
    'video': ('Gameplay video', 'An MP4 preview in Game info. Plays only when you choose Watch.'),
    'theme': ('Theme video', 'An animated MP4 preview in Game info. For menu colors, use Media → Themes.'),
}
SECTIONS = {'Artwork': 'art', 'Videos': 'video', 'Overlays': 'overlay', 'Bezels': 'bezel', 'Themes': 'theme'}
CHECKED = Qt.CheckState.Checked
UNCHECKED = Qt.CheckState.Unchecked
INDEX = Qt.ItemDataRole.UserRole


def size_label(number):
    return f'{number / 1048576:,.1f} MB' if number >= 1048576 else f'{(number + 1023) // 1024:,} KB'


def checked_spool(pack, rows, kind, thread):
    """Validate the full selection before changing any links or artwork."""
    stream = em.prepare(pack, [m.index for m in rows], kind, thread.isInterruptionRequested)
    try:
        for i, member in enumerate(rows):
            if thread.isInterruptionRequested():
                raise ValueError('Cancelled.')
            data = stream.read(member.size)
            if len(data) != member.size:
                raise ValueError('Incomplete media item.')
            em.validate(kind, data)
            if kind in em.BORDERS:
                Bezel(data)
            thread.progress.emit('Checking files', i + 1, len(rows))
        stream.seek(0)
        return stream
    except BaseException:
        stream.close()
        raise


class EmuMoviesDialog(QDialog):
    """Nothing is fetched on open. A download is temporary until the user applies it."""

    def __init__(self, downloads, parent, section, game=None, edition=None, platform=''):
        super().__init__(parent)
        self.setObjectName('EmuMoviesDialog')
        self.setWindowTitle('EmuMovies  ·  RetroVault')
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMinimumSize(590, 428)
        area = self.screen().availableGeometry()
        self.resize(min(795, area.width() - 48), min(676, area.height() - 76))
        self.downloads, self.jobs = downloads, downloads.jobs
        self.preferences = downloads.preferences
        self.applied = set()
        self.worker = self.process = self.temporary = self.stream = None
        self.stop_timer = QTimer(self)
        self.stop_timer.setSingleShot(True)
        self.stop_timer.timeout.connect(self._stop_browser)
        self.pack = None
        self.stale = self.leaving = False
        self.matches = {}
        self.targets = {}
        self.imported = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(21, 16, 21, 14)
        layout.setSpacing(10)
        self.step = _label('1   /   Choose media', 'PakKicker')
        self.step.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        _row(layout, _label('EmuMovies', 'PakTitle'), self.step)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidget(QWidget())
        layout.addWidget(self.scroll, 1)
        body = QVBoxLayout(self.scroll.widget())
        body.setContentsMargins(1, 0, 7, 1)
        body.setSpacing(9)
        controls = QGridLayout()
        controls.setHorizontalSpacing(10)
        self.kind_box = _combo('What to get')
        self.role = _combo('Artwork type')
        for key, (name, tip) in KINDS.items():
            self.kind_box.addItem(name, key)
            self.kind_box.setItemData(self.kind_box.count()-1, tip, Qt.ItemDataRole.ToolTipRole)
        self.kind_box.setCurrentIndex(self.kind_box.findData(SECTIONS.get(section, 'art')))
        for role, label in ROLES.items():
            self.role.addItem(label, role)
        self.role_label = QLabel('Picture')
        controls.addWidget(QLabel('Get'), 0, 0)
        controls.addWidget(self.kind_box, 0, 1)
        controls.addWidget(self.role_label, 0, 2)
        controls.addWidget(self.role, 0, 3)
        controls.setColumnStretch(1, 3)
        controls.setColumnStretch(3, 4)
        body.addLayout(controls)
        self.description = _label('')
        body.addWidget(self.description)
        if game is not None and game.rvdb_platform_id not in MOVIE_SYSTEMS:
            game = None
        self.picker = TargetPicker(self.jobs.library.all_games, game,
                                   platform if platform in MOVIE_SYSTEMS else '')
        if self.picker.key == 'default':
            self.picker.scope.setCurrentIndex(1)
        self.picker.scope.removeItem(self.picker.scope.findData('default'))
        if game is not None and edition is not None:
            choice = next((i for i, v in enumerate(self.picker.variants)
                           if file_key(v) == file_key(edition)), None)
            if choice is None:
                raise ValueError('That game file changed. Reopen Media Studio.')
            self.picker.files.setCurrentIndex(choice)
        body.addWidget(self.picker)
        self.destination = _label('', 'PakKicker')
        body.addWidget(self.destination)
        self.stage = QStackedWidget()
        body.addWidget(self.stage, 1)
        start, review = QWidget(), QWidget()
        self.stage.addWidget(start)
        self.stage.addWidget(review)
        first = QVBoxLayout(start)
        first.setContentsMargins(0, 0, 0, 0)
        card = _panel(first)
        card.addWidget(_label('Sign in on EmuMovies', 'SectionTitle'))
        card.addWidget(_label('Use the private sign-in window, then choose Browse selected media. '
                              'Your password stays on the site. Each download opens a fresh session.'))
        self.login = _button('Sign in && browse…',
                             'Open emumovies.com in a private window. Select and confirm one download.',
                             self.sign_in, True)
        self.external = _button('Use my browser ↗', 'Open the collection in your usual browser. '
                                 'Use Choose local file when the download finishes.', self.open_external)
        _row(card, self.login, self.external, None)
        card.addWidget(_label('Some files require membership. Check the size on the site. A pack may contain '
                              'many games. You choose what to keep here.'))
        self.local = _button('Choose local file…', 'Review a downloaded file without signing in.', self.choose_file)
        self.local.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        _row(first, self.local, _label('ZIP, 7z, RAR or individual pictures and MP4 clips. 4 GB per download.'))
        first.addStretch()

        review_layout = QVBoxLayout(review)
        review_layout.setContentsMargins(0, 0, 0, 0)
        self.file_title = _label('', 'SectionTitle')
        self.reset = _button('Change file…', 'Discard this temporary selection and choose another file.', self.clear_file)
        self.reset.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        _row(review_layout, self.file_title, self.reset)
        self.search = QLineEdit()
        self.search.setPlaceholderText('Find a file or a game…')
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName('Filter files in this collection')
        self.mark = _button('Check visible', 'Check only the visible matches.', lambda: self._mark(CHECKED))
        self.unmark = _button('Clear', 'Uncheck every match, including hidden ones.', lambda: self._mark(UNCHECKED))
        _row(review_layout, self.search, self.mark, self.unmark)
        self.listing = QListWidget()
        self.listing.setObjectName('EmuMoviesFiles')
        self.listing.setAccessibleName('Files to add to RetroVault')
        self.listing.setMinimumHeight(126)
        self.listing.setUniformItemSizes(True)
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.listing.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        review_layout.addWidget(self.listing, 1)
        self.list_info = _label('')
        review_layout.addWidget(self.list_info)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setMaximumHeight(6)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.notice = _label('', 'PakNotice')
        layout.addWidget(self.notice)
        self.preview = _button('Preview', 'See the selected picture before adding it.', self.show_preview)
        self.stop = _button('Cancel', 'Stop this operation. Already added files stay in place.', self.cancel)
        self.stop.hide()
        self.done_button = _button('Done', 'Return to RetroVault. Temporary downloads will be removed.', self.reject)
        self.add = _button('Add selection', 'Apply only the items shown in your selection.', self.apply_selection, True)
        _row(layout, self.preview, self.stop, None, self.done_button, self.add)
        for control in self.findChildren(QPushButton):
            control.setAutoDefault(False)
        self.kind_box.currentIndexChanged.connect(self.sync)
        self.role.currentIndexChanged.connect(self.sync)
        self.picker.changed.connect(self.sync)
        self.search.textChanged.connect(self._filter)
        self.listing.currentRowChanged.connect(self.selection)
        self.listing.itemChanged.connect(self.selection)
        self.jobs.library.catalog_changed.connect(self._stale)
        self.sync()

    @property
    def kind(self):
        return self.kind_box.currentData()

    @property
    def batch(self):
        return self.kind not in em.BORDERS and self.picker.key == 'system'

    @property
    def busy(self):
        return self.worker is not None or self.process is not None or self.stream is not None

    def tell(self, text):
        self.notice.setText(text)
        self.notice.setToolTip(text)

    def _stale(self):
        self.stale = True
        self.cancel()
        self.scroll.setEnabled(False)
        self.add.setEnabled(False)
        self.tell('The Library changed. Close this window and choose the game again.')

    def _where(self):
        system, game = self.picker.platform, self.picker.game
        name = MOVIE_SYSTEMS.get(system, '')
        if self.kind == 'overlay':
            directory = em.overlay_root(self.preferences.config())
            return f'Media → Overlays  /  {directory}'
        if self.picker.key == 'game' and game is None:
            raise ValueError('Choose a game above, or switch to One system.')
        if self.kind == 'bezel':
            if system not in CLASSIC:
                raise ValueError('Choose NES or SNES for a managed bezel. For other systems, choose Screen overlay.')
            if game:
                target = self.picker.target()
                if display_editions(game).get(target.local_file_id) != target.rom:
                    raise ValueError('Choose a game file with a Library ID.')
                return f'Use for {Path(target.rom).name} only  /  Managed Libretro'
            return f'Use as the {name} default  /  Individual game choices stay in place'
        if self.batch:
            if not self.picker.rows:
                raise ValueError('There are no games on this system. Add games before matching a pack.')
            return f'{name}  /  Review matching files for {len(self.picker.rows):,} Library games'
        if self.kind == 'art':
            return f'{game.name}  /  Pictures  /  {self.role.currentText()}'
        return f'{game.name}  /  Game info  /  Video preview'

    def sync(self, *_):
        self.role.setVisible(self.kind == 'art')
        self.role_label.setVisible(self.kind == 'art')
        self.description.setText(KINDS[self.kind][1])
        self.description.setVisible(not self.pack)
        self.kind_box.setToolTip(self.description.text())
        self.picker.setVisible(self.kind != 'overlay')
        self.picker.show_file_choice(self.kind == 'bezel')
        self.problem = ''
        try:
            destination = self._where()
        except (ValueError, OSError) as exc:
            self.problem = destination = str(exc)
        self.destination.setText(destination)
        self.destination.setToolTip(destination)
        self.login.setEnabled(not self.problem)
        self.stage.setCurrentIndex(int(self.pack is not None))
        for i in range(self.stage.count()):
            vertical = QSizePolicy.Policy.Preferred if self.stage.currentIndex() == i else QSizePolicy.Policy.Ignored
            self.stage.widget(i).setSizePolicy(QSizePolicy.Policy.Ignored, vertical)
        self.step.setText('2   /   Review files' if self.pack else '1   /   Choose media')
        self.add.setVisible(bool(self.pack))
        self.preview.setVisible(bool(self.pack) and self.kind not in em.CLIPS)
        if not self.pack:
            self.tell('Nothing downloads until you choose a file.' if not self.problem else self.problem)
            return
        self.file_title.setText(self.pack.name)
        self.file_title.setToolTip(self.pack.name)
        self.mark.setVisible(self.batch)
        self.unmark.setVisible(self.batch)
        with QSignalBlocker(self.search):
            self.search.clear()
        rows = [m for m in self.pack.members if m.supports(self.kind)]
        self.matches = em.matches(rows, self.picker.rows, self.picker.platform) if self.kind not in em.BORDERS else {}
        counts = Counter(id(g) for g in self.matches.values())
        if self.batch:
            rows = [m for m in rows if m.index in self.matches and counts[id(self.matches[m.index])] == 1]
        elif self.kind != 'overlay':
            rows.sort(key=lambda m: self.matches.get(m.index) is not self.picker.game)
        with QSignalBlocker(self.listing):
            self.listing.clear()
            for member in rows:
                prefix = self.matches[member.index].name + '   ←   ' if self.batch else ''
                line = f'{prefix}{member.name}   ·   {size_label(member.size)}'
                item = QListWidgetItem(line)
                item.setData(INDEX, member.index)
                item.setToolTip(line)
                if self.batch:
                    item.setCheckState(UNCHECKED)
                self.listing.addItem(item)
            if (not self.batch and rows and
                    (len(rows) == 1 or (self.picker.game and self.matches.get(rows[0].index) is self.picker.game
                                       and counts[id(self.picker.game)] == 1))):
                self.listing.setCurrentRow(0)
        skipped = len(self.pack.members) - len(rows)
        text = f'{len(rows):,} available'
        if skipped:
            text += f'  ·  {skipped:,} skipped'
        if self.batch:
            text += '. Only unique matches appear. Switch to One game to pick a file yourself.'
        elif not rows:
            text += '. Switch media type or choose a different file.'
        self.list_info.setText(text)
        self.selection()

    def _items(self):
        for n in range(self.listing.count()):
            yield self.listing.item(n)

    def _filter(self, text):
        with QSignalBlocker(self.listing):
            for item in self._items():
                hidden = text.strip().casefold() not in item.text().casefold()
                item.setHidden(hidden)
                if hidden and self.batch:
                    item.setCheckState(UNCHECKED)
            current = self.listing.currentItem()
            if current and current.isHidden():
                self.listing.setCurrentRow(-1)
        self.selection()

    def _mark(self, check):
        with QSignalBlocker(self.listing):
            for item in self._items():
                if not item.isHidden() or check == UNCHECKED:
                    item.setCheckState(check)
        self.selection()

    def _selected(self):
        if self.batch:
            return tuple(i.data(INDEX) for i in self._items() if not i.isHidden() and i.checkState() == CHECKED)
        item = self.listing.currentItem()
        return (item.data(INDEX),) if item and not item.isHidden() else ()

    def selection(self, *_):
        items = self._selected()
        self.preview.setEnabled(self.listing.currentItem() is not None)
        self.add.setEnabled(False)
        self.add.setText({'bezel': 'Use bezel', 'overlay': 'Add overlay',
                          'art': 'Add artwork'}.get(self.kind, 'Link video'))
        if self.problem or not items:
            self.tell(self.problem or ('Check the files to keep.' if self.batch else 'Select the file to keep.'))
            return
        try:
            rows = em.selected_members(self.pack, items, self.kind)
        except ValueError as exc:
            self.tell(str(exc))
            return
        if self.batch:
            self.add.setText(f'Add {len(rows):,} selected')
        self.add.setEnabled(not self.stale and not self.busy)
        size = size_label(sum(m.size for m in rows))
        info = 'Adds to your collection. Pinned covers stay selected.'
        if self.kind in em.CLIPS:
            info = 'Replaces the linked preview only. Your original files stay on disk.'
        elif self.kind == 'bezel':
            info = 'Changes the selected bezel. Your full-screen setting stays the same.'
        elif self.kind == 'overlay':
            info = 'Adds a border. Select it in Media → Overlays when you want to use it.'
        self.tell(f'{size}  ·  {info}')

    def website(self):
        return em.catalog_url(self.kind, self.picker.platform, self.role.currentData())

    def open_external(self):
        if QDesktopServices.openUrl(QUrl(self.website())):
            self.tell('After downloading in your browser, use Choose local file here.')
        else:
            self.tell('Could not open your browser.')

    def _lock(self, text):
        self.cancelled = False
        self.scroll.setDisabled(True)
        self.add.setEnabled(False)
        self.preview.setEnabled(False)
        self.progress.setRange(0, 0)
        self.progress.show()
        self.stop.show()
        self.done_button.hide()
        self.tell(text)

    def _unlock(self, message=''):
        if self.leaving:
            self.reject()
            return
        self.scroll.setEnabled(not self.stale)
        self.progress.hide()
        self.stop.hide()
        self.done_button.show()
        if self.stale:
            self.tell('Your Library changed. Close this window and choose the game again.')
            return
        if self.pack:
            self.selection()
        if message:
            self.tell(message)

    def sign_in(self):
        if self.busy or self.stale or self.problem or self.pack:
            return
        try:
            self.temporary = TemporaryDirectory(prefix='retrovault-media-')
        except OSError:
            self.tell('Could not create a private download folder.')
            return
        self._lock('Sign in on EmuMovies. After signing in, choose Browse selected media there.')
        process = self.process = QProcess(self)
        environment = QProcessEnvironment()
        system = QProcessEnvironment.systemEnvironment()
        for key in ('HOME', 'USER', 'LOGNAME', 'DISPLAY', 'XAUTHORITY', 'WAYLAND_DISPLAY',
                    'XDG_RUNTIME_DIR', 'XDG_SESSION_TYPE', 'XDG_CURRENT_DESKTOP', 'XDG_DATA_DIRS',
                    'DBUS_SESSION_BUS_ADDRESS', 'LANG', 'LC_ALL', 'GDK_SCALE', 'GDK_DPI_SCALE'):
            if system.contains(key):
                environment.insert(key, system.value(key))
        environment.insert('PATH', '/usr/bin:/bin')
        process.setProcessEnvironment(environment)
        process.setStandardInputFile(QProcess.nullDevice())
        process.setStandardOutputFile(QProcess.nullDevice())
        process.setStandardErrorFile(QProcess.nullDevice())
        process.errorOccurred.connect(self.browser_error)
        process.finished.connect(self.browser_finished)
        process.start('/usr/bin/python3', ['-IB', str(Path(emumovies_browser.__file__).absolute()),
                                           self.website(), self.temporary.name])

    def browser_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.browser_finished(4, QProcess.ExitStatus.NormalExit)

    def browser_finished(self, code, status):
        if self.sender() is not self.process or self.process is None:
            return
        self.stop_timer.stop()
        self.process.deleteLater()
        self.process = None
        if not self.cancelled and status == QProcess.ExitStatus.NormalExit and code == 0:
            path = Path(self.temporary.name)
            try:
                name = file_guard.read(path / 'name', limit=255).decode('utf-8')
            except (ValueError, OSError):
                code = 2
            else:
                self.review_file(path / 'media', name)
                return
        self._discard()
        if status != QProcess.ExitStatus.NormalExit:
            code = 4
        if self.cancelled or code == 1:
            self._unlock('Cancelled. No media added.')
        elif code == 3:
            self._unlock('Check the file format, membership and free space. Or use your browser and Choose local file.')
        else:
            self._unlock('The private window could not finish. Try Use my browser, then Choose local file.')

    def choose_file(self):
        if self.busy or self.stale:
            return
        path, _ = QFileDialog.getOpenFileName(
            self, 'Choose downloaded media', '', 'Media (*.7z *.zip *.rar *.png *.jpg *.jpeg *.webp *.mp4);;All files (*)')
        if path and not self.stale:
            self.review_file(path)

    def review_file(self, path, name=None):
        if self.busy or self.stale:
            return
        self._run('Checking what’s inside…',
                  lambda worker: em.inspect_file(path, name, worker.isInterruptionRequested), self._reviewed)

    def _reviewed(self, pack):
        self.pack = pack
        self.sync()
        self._unlock()

    def _run(self, text, task, callback):
        self._lock(text)
        self.worker = MediaThread(lambda _, thread: task(thread), self)
        self.callback = callback
        self.worker.progress.connect(self._progress)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _progress(self, title, step, total):
        self.progress.setRange(0, total)
        self.progress.setValue(step)
        self.tell(f'{title}  ·  {step:,} of {total:,}')

    def _finished(self):
        worker, self.worker = self.worker, None
        callback, self.callback = self.callback, None
        worker.deleteLater()
        if self.cancelled or worker.problem or self.stale:
            if hasattr(worker.result, 'close'):
                worker.result.close()
            if not self.pack:
                self._discard()
            self._unlock('Cancelled.' if self.cancelled else worker.problem)
            return
        try:
            callback(worker.result)
        except (ValueError, OSError, RuntimeError) as exc:
            self._unlock(str(exc))

    def show_preview(self):
        item = self.listing.currentItem()
        if not item or self.busy or self.stale or not self.pack:
            return
        row = self.pack.members[item.data(INDEX)]
        pack, kind = self.pack, self.kind
        self._run('Preparing preview…', lambda w: checked_spool(pack, (row,), kind, w),
                  lambda s: self._preview(s, row))

    def _preview(self, stream, member):
        with closing(stream):
            data = stream.read(member.size)
        preview = QDialog(self)
        preview.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        preview.setWindowTitle('Preview  ·  ' + Path(member.name).name)
        body = QVBoxLayout(preview)
        if self.kind in em.BORDERS:
            canvas = FramePreview()
            canvas.frame = Bezel(data)
            canvas.setMinimumWidth(min(650, self.width() - 65))
            canvas.setMinimumHeight(canvas.minimumWidth() * 9 // 16)
        else:
            canvas = QLabel()
            canvas.setAlignment(Qt.AlignmentFlag.AlignCenter)
            picture = QPixmap()
            if not picture.loadFromData(data):
                raise ValueError('Cannot preview this picture.')
            canvas.setPixmap(picture.scaled(self.width()-60, self.height()-118,
                                            Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))
        body.addWidget(canvas)
        body.addWidget(_button('Back to files', 'Return without making changes.', preview.accept))
        self._unlock()
        preview.open()

    def _frame_choice(self, config):
        game, platform = self.picker.game, self.picker.platform
        if game is None:
            return frame_id(config, platform)
        if current_card(self.jobs.library.all_games, game) is not game:
            raise ValueError('The Library changed. Choose the game again.')
        return game_display(config, platform, self.picker.target().local_file_id).frame

    def _snapshot(self, member, cards, config):
        if self.kind == 'overlay':
            return em.overlay_root(config)
        if self.kind == 'bezel':
            return self._frame_choice(config)
        game = self.matches[member.index] if self.batch else self.picker.game
        key = card_key(game)
        if not any(key[1:]) or cards.get(key) is not game:
            raise ValueError('This game changed. Pick it again in the Library.')
        if self.kind == 'art':
            return game, key, self.jobs.directory
        return game, key, movie_override(config, game)

    def apply_selection(self):
        if self.busy or self.stale or not self.pack or not self.add.isEnabled():
            return
        try:
            if self.jobs.discovery.busy:
                raise ValueError('Wait for the Library scan to finish.')
            self._where()
            self.rows = em.selected_members(self.pack, self._selected(), self.kind)
            self.binding = (self.kind, self.role.currentData(), self.picker.binding())
            # Index once for a large selection. A duplicate identity is ambiguous.
            # Each individual write still rechecks the live Library below.
            cards = {}
            for game in self.jobs.library.all_games:
                key = card_key(game)
                cards[key] = game if key not in cards else None
            config = self.preferences.config()
            self.targets = {m.index: self._snapshot(m, cards, config) for m in self.rows}
        except (ValueError, OSError, KeyError) as exc:
            self.tell(str(exc))
            return
        pack, kind, rows = self.pack, self.kind, self.rows
        self._run('Checking your selection…', lambda w: checked_spool(pack, rows, kind, w), self._ready)

    def _ready(self, output):
        self.stream = output
        self.imported = 0
        self._next()

    def _next(self):
        if self.stream is None:
            return
        try:
            if self.cancelled or self.stale:
                self._finish_import('Cancelled.')
                return
            if self.imported == len(self.rows):
                self._finish_import('')
                return
            if (self.jobs.discovery.busy or self.binding !=
                    (self.kind, self.role.currentData(), self.picker.binding())):
                raise ValueError('The selection changed. Review it again.')
            row = self.rows[self.imported]
            data = self.stream.read(row.size)
            if len(data) != row.size:
                raise ValueError('This selection is incomplete.')
            self._save(row, data)
            self.imported += 1
            self.applied.add(self.kind)
            self._progress('Adding files', self.imported, len(self.rows))
            QTimer.singleShot(0, self._next)
        except (OSError, RuntimeError, ValueError, KeyError) as exc:
            self._finish_import(str(exc))

    def _save(self, row, data):
        target = self.targets[row.index]
        if self.kind == 'overlay':
            if target != em.overlay_root(self.preferences.config()):
                raise ValueError('The overlay folder changed.')
            em.keep_overlay(target, row.name, data)
        elif self.kind == 'bezel':
            game = self.picker.game
            self._where()
            if target != self._frame_choice(self.preferences.config()):
                raise ValueError('Your bezel changed. Review the new selection.')
            edition = self.picker.target().local_file_id if game else None
            platform = self.picker.platform
            frame = Bezel(data)
            self.preferences.choose_frame(platform, data, edition=edition)
            if not game and self.downloads.media.bezels.set_frame:
                self.downloads.media.bezels.set_frame(platform, frame)
        else:
            game, expected, old = target
            if (card_key(game) != expected or current_card(self.jobs.library.all_games, game) is not game):
                raise ValueError('The game changed. Reopen this window.')
            if self.kind == 'art':
                if self.jobs.directory != old:
                    raise ValueError('The artwork folder changed.')
                self.jobs.edit(game, role=self.role.currentData(), data=data)
            else:
                if movie_override(self.preferences.config(), game) != old:
                    raise ValueError('Your video choice changed. Review the new selection.')
                self.preferences.choose_movie(game, str(em.keep_clip(data)))

    def _finish_import(self, problem):
        self.stream.close()
        self.stream = None
        if self.imported:
            if self.kind == 'overlay':
                self.downloads.window_owner.pages.pages['Overlays'].refresh_overlays()
            elif self.kind in em.CLIPS:
                self.downloads.media.movies.refresh()
                self.downloads.media.movies.folder_changed.emit()
            elif self.kind == 'bezel':
                self.downloads.media.bezels.load()
        with QSignalBlocker(self.listing):
            self.listing.setCurrentRow(-1)
            if self.batch:
                for i in self._items():
                    i.setCheckState(UNCHECKED)
        added = f'{self.imported:,} of {len(self.rows):,} added.'
        self._unlock(f'{added} {problem or "You can add more from this file or choose Done."}')

    def _discard(self):
        self.pack = None
        if self.temporary:
            self.temporary.cleanup()
            self.temporary = None

    def clear_file(self):
        if not self.busy:
            self._discard()
            self.sync()

    def _stop_browser(self):
        if self.process is not None and self.cancelled:
            self.process.kill()

    def cancel(self):
        self.cancelled = True
        if self.worker:
            self.worker.requestInterruption()
        if self.process:
            self.process.terminate()
            self.stop_timer.start(1600)
        if self.busy:
            self.tell('Cancelling…')

    def reject(self):
        if self.busy:
            self.leaving = True
            self.cancel()
            return
        self._discard()
        super().reject()
