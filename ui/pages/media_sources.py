"""Media Studio's provider and multi-system download picker."""
from collections import Counter
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QButtonGroup, QDialog, QFrame, QHBoxLayout, QLineEdit, QProgressBar,
    QPushButton, QScrollArea, QSizePolicy, QTextEdit, QVBoxLayout, QWidget,
)

from services import media_sources as sources, member_packs
from services.artwork.collection import key_for
from ui.library.widgets.studio_targets import edition_for
from ui.pages.artwork import _check
from ui.pages.media_paks import MediaCheck, _button, _label, _row
from ui.widgets.media_preview import Bezel
from ui.widgets.member_session import MemberSession

ABOUT = {
    'libretro': 'Covers, logos and screenshots for games in your Library. No sign-in needed.',
    'launchbox': 'Box art, cartridges, arcade artwork and more. The first download may include a '
                 'picture list of about 110 MB. No sign-in needed.',
    'github': 'System borders by Duimon, game borders by The Bezel Project, colors by Catppuccin '
              'and sounds by Virix. No sign-in needed.',
    'emumovies': 'Use one private sign-in. Confirm each pack on EmuMovies. RetroVault matches the files '
                 'for you. Membership and site limits apply.',
}


def _column(row, heading):
    frame = QFrame()
    frame.setObjectName('PakPanel')
    body = QVBoxLayout(frame)
    body.setContentsMargins(12, 10, 12, 10)
    body.setSpacing(6)
    row.addWidget(frame, 1)
    caption = _label(heading, 'SourceHeading')
    body.addWidget(caption)
    return body


def _scroll(layout):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setMinimumHeight(48)
    area.setObjectName('SourceChoices')
    layout.addWidget(area, 1)
    return area


def _content(area):
    widget = QWidget()
    body = QVBoxLayout(widget)
    body.setContentsMargins(0, 0, 6, 0)
    body.setSpacing(2)
    prior = area.takeWidget()
    if prior is not None:
        prior.hide()
        prior.deleteLater()
    area.setWidget(widget)
    return body


class _Choice(MediaCheck):
    """The whole row is clickable. Keep long system names readable in the tooltip."""

    def __init__(self, caption, hint, checked):
        super().__init__()
        self.caption = caption
        self.setObjectName('MediaCheck')
        self.setAccessibleName(caption)
        self.setAccessibleDescription(hint)
        self.setToolTip(caption + '\n' + hint)
        self.setText(caption.replace('&', '&&'))
        self.setChecked(checked)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        text = self.fontMetrics().elidedText(self.caption, Qt.TextElideMode.ElideRight,
                                             max(20, self.width() - 48))
        self.setText(text.replace('&', '&&'))


class MediaSources(QDialog):
    """Source changes always start a new selection. Only Download starts a media transfer."""

    def __init__(self, downloads, platform='', section='', *, focus=None):
        super().__init__(downloads.window_owner)
        self.downloads, self.jobs = downloads, downloads.jobs
        self.overlays = 'Overlays' in downloads.GROUPS
        self.setWindowTitle('Media Studio · Download media')
        self.setObjectName('MediaSources')
        space = self.screen().availableGeometry()
        self.resize(min(928, space.width()-44), min(700, space.height()-70))
        self.setMinimumSize(620, 470)
        self.initial = platform
        self.focus = focus
        self.focused_game = sources.Game.snapshot(focus[1]) if focus else None
        self.provider = ''
        self.worker = self.member = None
        self.stale = self.leaving = self.stopping = False
        self.settled = False
        self.receipt = None
        self.added = set()
        self.ready = set()
        self.queue = []
        self.library_counts = Counter(getattr(g, 'rvdb_platform_id', '') for g in self.jobs.library.all_games)
        self.systems, self.types = {}, {}
        self.providers = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 14, 18, 14)
        outer.setSpacing(10)
        self.heading = _label('Download media', 'PakTitle')
        self.heading.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.private = _button('Sign in…', 'Sign in on EmuMovies. RetroVault never sees your password.',
                               self._login)
        self.private.setVisible(False)
        _row(outer, self.heading, self.private)
        self.picker = QWidget()
        body = QVBoxLayout(self.picker)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(9)
        outer.addWidget(self.picker, 1)
        group = QButtonGroup(self)
        row = QHBoxLayout()
        row.setSpacing(6)
        for source, name in sources.SOURCES.items():
            button = _button(name, ABOUT[source], lambda _, key=source: self._source(key))
            button.setCheckable(True)
            button.setObjectName('DownloadCategory')
            group.addButton(button)
            self.providers[source] = button
            row.addWidget(button, 1)
        body.addLayout(row)
        self.about = _label('')
        body.addWidget(self.about)
        panels = QHBoxLayout()
        panels.setSpacing(12)
        body.addLayout(panels, 1)
        left = _column(panels, '1    Choose systems')
        self.scope_label = left.itemAt(0).widget()
        self.one_game = _check('Only the selected game', 'Uncheck to choose whole systems instead.',
                               bool(focus and section in ('frame', 'overlay')))
        self.one_game.clicked.connect(lambda: self._source('github', reset=True))
        left.addWidget(self.one_game)
        self.file_note = _label('', 'LibrarySubtitle')
        self.file_note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        left.addWidget(self.file_note)
        self.search = QLineEdit()
        self.search.setPlaceholderText('Find a system')
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName('Find a system')
        self.search.textChanged.connect(self._filter)
        self.all_systems = _button('Select all', 'Select all visible systems.', self._toggle_visible)
        _row(left, self.search, self.all_systems)
        self.system_scroll = _scroll(left)
        self.mine = _check('In Library only', 'Show only systems with games in your Library.', True)
        self.mine.toggled.connect(self._filter)
        left.addWidget(self.mine)
        right = _column(panels, '2    Choose media')
        self.coverage = _label('', 'LibrarySubtitle')
        right.addWidget(self.coverage)
        self.type_scroll = _scroll(right)
        self.tip = _label('', 'LibrarySubtitle')
        right.addWidget(self.tip)
        self.summary = _label('', 'PakKicker')
        outer.addWidget(self.summary)
        self.bar = QProgressBar()
        self.bar.setAccessibleName('Media download progress')
        self.bar.hide()
        outer.addWidget(self.bar)
        self.message = _label('')
        self.message.hide()
        outer.addWidget(self.message)
        self.details = _button('Details…', 'See results by system and type.', self._details)
        self.details.hide()
        self.cancel = _button('Stop', 'Stop this download. Finished files stay in your Library.', self._cancel)
        self.cancel.hide()
        self.close_button = _button('Close', 'Back to RetroVault.', self.reject)
        self.download = _button('Download', 'Get only the selected media. Existing media stays in place.',
                                self._start, True)
        _row(outer, self.details, None, self.cancel, self.close_button, self.download)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
            button.setDefault(False)
        self.jobs.library.catalog_changed.connect(self._stale)
        self.jobs.busy_changed.connect(self._sync)
        self.jobs.discovery.busy_changed.connect(self._scanning)
        provider = {'frame': 'github', 'overlay': 'github', 'theme': 'github', 'sound': 'github',
                    'movie': 'emumovies'}.get(section, 'libretro')
        if section in ('theme', 'sound'):
            self.initial = sources.APP
        if platform and platform not in sources.offers(provider) and provider != 'github':
            provider = next((key for key in sources.PUBLIC if platform in sources.offers(key)), provider)
        self._source(provider)

    @property
    def busy(self):
        return (self.worker is not None or bool(self.queue)
                or (self.member is not None and self.member.state != 'idle'))

    def _source(self, key, *, reset=False):
        if self.busy or (self.provider == key and not reset):
            return
        self.provider = key
        self.receipt = None
        self.details.hide()
        self.providers[key].setChecked(True)
        self.private.setVisible(key == 'emumovies' or self.member is not None)
        self.about.setText(ABOUT[key])
        self.catalog = sources.offers(key, overlays=self.overlays)
        can_focus = (key == 'github' and self.focused_game is not None and
                     'game' in self.catalog.get(self.initial, ()))
        self.one_game.setVisible(can_focus)
        self.single = can_focus and self.one_game.isChecked()
        self.scope_label.setText('1    Game or systems' if can_focus else '1    Choose systems')
        self.counts = Counter({self.initial: 1}) if self.single else self.library_counts
        self.options = sources.available(key, self.counts, overlays=self.overlays)
        self.file_note.setVisible(self.single)
        self.search.setVisible(not self.single)
        self.all_systems.setVisible(not self.single)
        if self.single:
            roles = tuple(k for k in self.options[self.initial] if k in sources.GAME_BORDERS)
            self.catalog = self.options = {self.initial: roles}
            title = self.focused_game.name
            filename = Path(self.focused_game.rom).name
            shorten = self.file_note.fontMetrics().elidedText
            self.file_note.setText(shorten(title, Qt.TextElideMode.ElideRight, 245) + '\n'
                                   + shorten(filename, Qt.TextElideMode.ElideMiddle, 245))
            self.file_note.setToolTip(title + '\n' + filename)
        self.systems.clear()
        self.types.clear()
        self.search.clear()
        self.mine.setVisible(key != 'github')
        self.mine.setChecked(key != 'github' and bool(self.options))
        body = _content(self.system_scroll)
        for system in sorted(self.catalog, key=lambda s: (
                s != sources.APP, not self.counts[s], sources.LABELS[s].casefold())):
            n = self.counts[system]
            caption = sources.LABELS[system]
            if system != sources.APP:
                caption += f'  ·  {n:,}' if n else '  ·  no games'
            active = system in self.options
            tip = ('Applies to the app, once.' if system == sources.APP else
                   f'{n:,} games in your Library. Select to see matching media.' if n else
                   'Console frames work without games.' if active else 'Import games to use this collection.')
            field = _Choice(caption, tip, active and system == self.initial)
            field.setEnabled(active and not self.single)
            field.setAccessibleName(caption)
            self.systems[system] = field
            field.toggled.connect(self._kinds)
            body.addWidget(field)
        self.empty = _label('No matching systems. Try another source or clear the search.')
        body.addWidget(self.empty)
        body.addStretch()
        self._filter()
        self._kinds()
        missing_border = key == 'github' and self.initial and self.initial not in self.catalog
        self._notice('No border collection for this system here. Choose another system or use a local picture.'
                     if missing_border else '')

    def _visible(self):
        return [b for b in self.systems.values() if not b.isHidden() and b.isEnabled()]

    def _filter(self, *_):
        if not self.systems:
            return
        term = self.search.text().casefold().strip()
        for key, button in self.systems.items():
            show = (not self.mine.isChecked() or self.counts[key] or key == sources.APP)
            button.setVisible(bool(show) and term in sources.LABELS[key].casefold())
        self.empty.setVisible(all(b.isHidden() for b in self.systems.values()))
        self._sync()

    def _toggle_visible(self):
        visible = self._visible()
        value = any(not b.isChecked() for b in visible)
        for button in visible:
            button.blockSignals(True)
            button.setChecked(value)
            button.blockSignals(False)
        self._kinds()

    def _checked(self, buttons):
        return tuple(key for key, box in buttons.items() if box.isChecked())

    def _kinds(self, *_):
        selected = self._checked(self.systems)
        enabled = Counter(kind for s in selected for kind in self.options[s])
        previous = self._checked(self.types)
        expected = enabled or Counter(k for types in self.catalog.values() for k in types)
        body = _content(self.type_scroll)
        self.types.clear()
        self.coverage.setText('Only available combinations are included.' if len(selected) > 1 else
                              'Choose a system to see its options.' if not selected else
                              sources.LABELS[selected[0]] + '  ·  ' + str(len(expected)) + ' options')
        for key in sources.MEDIA:
            if key not in expected:
                continue
            caption = sources.MEDIA[key].removesuffix('s') if self.single else sources.MEDIA[key]
            if selected and expected[key] != len(selected):
                caption += f'  ·  {expected[key]} of {len(selected)}'
            hint = sources.HELP.get(key, f'{sources.MEDIA[key]} for matching games in your Library.')
            if selected:
                matches = [sources.LABELS[s] for s in selected if key in self.options[s]]
                hint += '\n' + ', '.join(matches)
            box = _Choice(caption, hint, key in previous and key in enabled)
            box.setEnabled(key in enabled)
            box.toggled.connect(self._sync)
            self.types[key] = box
            body.addWidget(box)
        body.addStretch()
        hint = ('Bezels for Managed Libretro. Overlays for RetroArch. ' if self.overlays else
                'Bezels for Managed Libretro. ')
        self.tip.setText('The site sends whole packs, sometimes several GB. Only exact matches are kept.'
                         if self.provider == 'emumovies' else
                         hint + 'Pictures on disk are reused.'
                         if self.provider == 'github' else
                         'Only matching games. Existing pictures and other editions are skipped.')
        self._sync()

    def _selection(self):
        return sources.Selection.choose(self.provider, self._checked(self.systems),
                                        self._checked(self.types), self.counts, overlays=self.overlays)

    def _sync(self, *_):
        visible = self._visible()
        self.all_systems.setEnabled(bool(visible))
        self.all_systems.setText('Clear shown' if visible and all(b.isChecked() for b in visible)
                                 else 'Select shown' if self.search.text() else 'Select all')
        if self.busy:
            return
        chosen = self._checked(self.systems)
        active = self._checked(self.types)
        hidden = sum(self.systems[s].isHidden() for s in chosen)
        affected = [s for s in chosen if not active or set(self.options[s]).intersection(active)]
        n = sum(self.counts[s] for s in affected)
        parts = []
        if self.stale:
            parts.append('The Library changed. Reopen Downloads to see your current games.')
        elif self.jobs.worker or self.jobs.discovery.busy:
            parts.append('Waiting for the current Library job to finish…')
        elif not self.options:
            parts.append('Import games for this source, or try GitHub for console frames and themes.')
        elif not chosen:
            parts.append('Choose one or more systems on the left.')
        else:
            if len(affected) != len(chosen) and sources.APP not in chosen:
                parts.append(f'{len(affected)} of {len(chosen)} systems')
            elif len(affected) == 1:
                parts.append(sources.LABELS[affected[0]])
            else:
                parts.append(f'{len(affected) - int(sources.APP in affected)} systems' +
                             (' + menus' if sources.APP in affected else ''))
            if n and (self.provider != 'github' or set(active).intersection(sources.GAME_BORDERS)):
                parts.append('1 Library game' if n == 1 else f'{n:,} Library games')
            if hidden:
                parts.append(f'{hidden} hidden by search')
            parts.append(f'{len(active)} types' if len(active) > 1 else
                         sources.MEDIA[active[0]] if active else 'Choose media on the right')
        self.summary.setText('   ·   '.join(parts))
        self.download.setEnabled(bool(chosen and active) and not self.stale and not self.jobs.worker
                                 and not self.jobs.discovery.busy and not self.jobs.closing)

    def _notice(self, text):
        self.message.setText(text)
        self.message.setToolTip(text)
        self.message.setVisible(bool(text))

    def _details(self):
        if not self.receipt:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle('Download details')
        content = QVBoxLayout(dialog)
        report = QTextEdit()
        report.setReadOnly(True)
        report.setPlainText(self.receipt.summary() + '\n\n' + self.receipt.details())
        content.addWidget(report)
        content.addWidget(_button('Done', 'Return to downloads.', dialog.accept))
        dialog.resize(600, 380)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()

    def _targets(self, selection):
        if self.single:
            card, chosen = self.focus
            if (any(k not in sources.GAME_BORDERS or s != self.initial for s, k in selection.pairs)
                    or sources.Game.snapshot(edition_for(card, chosen)) != self.focused_game):
                raise ValueError('The game file changed. Open Media Studio again.')
            return {key_for(card): card}
        systems = {s for s, role in selection.pairs if role not in (*sources.MENUS, *sources.SYSTEM_BORDERS)}
        cards = {}
        for game in self.jobs.library.all_games:
            if getattr(game, 'rvdb_platform_id', '') in systems:
                key = key_for(game)
                if not key or key in cards:
                    raise ValueError('Duplicate game file identity. Refresh your Library before downloading.')
                cards[key] = game
        return cards

    def _start(self):
        if not self.download.isEnabled() or self.busy or self.stale:
            return
        try:
            choice = self._selection()
            cards = self._targets(choice)
            receipt = self.receipt = sources.Receipt()
            self.details.hide()
            self._notice('')
            self.stopping = False
            if choice.provider == 'emumovies':
                self._begin_packs(choice, cards)
                return
            games = (self.focused_game,) if self.single else tuple(sources.Game.snapshot(g) for g in cards.values())
            directory = self.jobs.directory
            overlay_config = self.downloads.preferences.config if self.overlays else None

            def transfer(fetch, worker):
                return sources.download(choice, games, directory, fetch, worker, receipt, Bezel,
                                        overlay_config=overlay_config)

            self.worker = self.jobs.start_media(transfer, cards, self._progress, self._finished)
            self._lock('Checking your selection…')
        except (ValueError, OSError) as exc:
            self._notice(str(exc))

    def _lock(self, text):
        self.picker.setEnabled(False)
        self.download.hide()
        self.close_button.hide()
        self.private.setEnabled(False)
        self.cancel.setEnabled(True)
        self.cancel.show()
        self.bar.setRange(0, 0)
        self.bar.show()
        self.summary.setText(text)

    def _progress(self, text, n, total):
        if self.stopping:
            return
        self.bar.setRange(0, total)
        self.bar.setValue(n)
        self.summary.setText(self.summary.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight,
                                                                  max(280, self.summary.width()-30)))

    def _finished(self):
        worker, self.worker = self.worker, None
        self._finish(worker.problem)

    def _login(self):
        if self.member is not None:
            # End session is also available while browsing a public source.
            # Keep the selected source and its choices intact until the browser exits.
            self.picker.setEnabled(False)
            self.download.setEnabled(False)
            self.private.setEnabled(False)
            self.member.stop()
            return
        self.stopping = False
        try:
            self.member = MemberSession(self)
        except OSError:
            self._finish('Could not create a private folder.')
            self._notice('Could not create a private folder.')
            return
        self.member.ready.connect(self._member_ready)
        self.member.completed.connect(self._pack_received)
        self.member.closed.connect(self._member_closed)
        self._lock('Sign in on EmuMovies, then choose Continue to Media Studio.')
        self.member.start()

    def _member_ready(self):
        if self.leaving or self.stopping or self.stale:
            self._cancel()
            return
        self.private.setText('End session')
        self.private.setToolTip('Close the private EmuMovies session and clear its website data.')
        if self.queue:
            self._next_pack()
        else:
            self._finish()
            self._notice('Private window ready. EmuMovies checks your access when you open a pack.')

    def _begin_packs(self, choice, cards):
        self.cards = cards
        games = tuple(sources.Game.snapshot(g) for g in cards.values())
        directory, preferences, receipt = self.jobs.directory, self.downloads.preferences, self.receipt

        def check(_, worker):
            return member_packs.pending(choice, games, directory, preferences, worker, receipt)

        self.worker = self.jobs.start_media(check, cards, self._progress, self._checked_packs)
        self._lock('Checking which packs you need…')

    def _checked_packs(self):
        worker, self.worker = self.worker, None
        if worker.problem or self.stopping or self.stale or self.leaving:
            self._finish(worker.problem or 'Stopped.')
            return
        if not worker.result:
            self._finish()
            return
        self.queue = worker.result
        self.pack_total = len(self.queue)
        if self.member is None:
            self._login()
        else:
            self._next_pack()

    def _next_pack(self):
        if not self.queue or self.stale or self.stopping:
            self._finish()
            return
        system, role = self.queue[0]
        self._lock(f'Pack {self.pack_total-len(self.queue)+1} of {self.pack_total}  ·  '
                   f'{sources.LABELS[system]}  ·  {sources.MEDIA[role]}  ·  Confirm on EmuMovies')
        try:
            self.member.request(system, role)
        except ValueError as exc:
            self._finish(str(exc))

    def _pack_received(self, folder):
        if not self.queue or self.stopping or self.stale:
            self._cancel()
            return
        system, role = self.queue[0]
        if folder is None:
            self.receipt.add(system, role, 'skipped')
            self._pack_finished()
            return
        try:
            games = tuple(sources.Game.snapshot(g) for g in self.cards.values()
                          if g.rvdb_platform_id == system)
            directory, preferences = self.jobs.directory, self.downloads.preferences
            receipt = self.receipt

            def install(_, worker):
                return member_packs.install(folder, system, role, games, directory,
                                            preferences, worker, receipt)

            self.worker = self.jobs.start_media(install, self.cards, self._progress, self._pack_finished)
            self._lock('Checking the pack and matching your Library…')
        except (OSError, ValueError) as exc:
            self._pack_finished(str(exc))

    def _pack_finished(self, problem=''):
        if self.worker:
            problem, self.worker = self.worker.problem, None
        try:
            self.member.release()
        except OSError:
            problem = 'The private download folder could not be cleared.'
            if self.member.state != 'closed':
                self.member.stop(problem)
                return
        if self.member.state == 'closed':
            problem = problem or self.member.problem or 'Session ended.'
            self._member_closed(problem)
        elif problem or self.stopping or self.stale:
            self._finish(problem or 'Stopped.')
        else:
            self.queue.pop(0)
            self._next_pack()

    def _member_closed(self, problem):
        if self.worker and self.provider == 'emumovies':
            self.stopping = True
            self.worker.requestInterruption()
            if self.queue:
                return  # Keep its private file alive until the reader has closed it.
        self.member.deleteLater()
        self.member = None
        self.private.setText('Sign in…')
        self.private.setVisible(self.provider == 'emumovies')
        self.private.setToolTip('Open a private EmuMovies sign-in window.')
        if not self.worker and (self.provider == 'emumovies' or self.leaving):
            self._finish(problem or ('Stopped.' if self.stopping else ''))
            if not self.leaving and not self.receipt:
                self._notice(problem or 'Private session closed.')
        elif not self.worker:
            self.picker.setEnabled(not self.stale)
            self.private.setEnabled(not self.stale)
            if problem:
                self._notice(problem)
            self._sync()

    def _finish(self, problem=''):
        if self.receipt:
            self.added.update(k for (_, k), counts in self.receipt.rows.items() if counts['added'])
            self.ready.update(pair for pair, counts in self.receipt.rows.items()
                              if counts['added'] or counts['existing'])
        self.queue.clear()
        self.cards = {}
        self.picker.setEnabled(not self.stale)
        self.private.setEnabled(not self.stale)
        self.bar.hide()
        self.cancel.hide()
        self.download.show()
        self.close_button.show()
        if self.leaving:
            self.reject()
            return
        if self.receipt:
            self.details.show()
            if problem:
                self.receipt.warning(problem)
            self._notice(problem if problem else self.receipt.summary())
        elif problem:
            self._notice(problem)
        if self.provider == 'github' and not self.downloads.closing:
            self.downloads.media.themes.load_palettes()
            self.downloads._sync()
        self._sync()

    def _cancel(self):
        self.stopping = True
        self.cancel.setEnabled(False)
        self.summary.setText('Stopping…')
        if self.worker:
            self.worker.requestInterruption()
        if self.member and (self.provider == 'emumovies' or self.leaving or self.stale):
            self.member.stop()

    def _scanning(self, busy):
        if busy and self.busy:
            self._cancel()
        self._sync()

    def _stale(self):
        self.stale = True
        self.picker.setEnabled(False)
        self.private.setEnabled(False)
        if self.busy:
            self._cancel()
        self._sync()

    def reject(self):
        if self.settled:
            return
        self.leaving = True
        if self.worker is not None or self.member is not None:
            # stop() can notify us synchronously. The last owner to finish
            # calls reject again. Only that call may emit the dialog result.
            self._cancel()
            return
        self.settled = True
        super().reject()
