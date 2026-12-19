"""One shared artwork job for Library, Game info, Playlists and Media Packs."""
from time import monotonic

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from services.artwork.catalog import Target
from services.artwork.collection import Album, CARDS, Options, artwork_root, card_styles, key_for
from services.artwork.download import ArtworkPass
from services.artwork.service import apply_record
from services.artwork import shelf
from services import file_guard
from ui.widgets.media_download import MediaThread


def root(config):
    return artwork_root(config.get('paths', {}).get('artwork', {}).get('directory', ''))


class ArtworkJobs(QObject):
    notice = pyqtSignal(str)
    progress = pyqtSignal(int, int)
    busy_changed = pyqtSignal(bool)
    changed = pyqtSignal(object)
    idle = pyqtSignal()

    def __init__(self, window, settings, library, discovery):
        super().__init__(window)
        self.window, self.settings, self.library = window, settings, library
        self.discovery = discovery
        self.worker = None
        self.closing = self.pending = False
        self.status = ''
        self.failures = []
        self.total = self.count = 0
        config = self.config()
        self.options = Options.read(config)
        self.cards = card_styles(config)
        self.directory = root(config)
        self._automatic = QTimer(self)
        self._automatic.setInterval(6 * 3600 * 1000)
        self._automatic.timeout.connect(self._periodic)
        self._schedule()
        self.preview = None
        discovery.published.connect(self._published)
        discovery.busy_changed.connect(self._scanning)

    def config(self):
        return self.settings.config_loader.load()

    def _schedule(self):
        if self.options.days:
            self._automatic.start()
        else:
            self._automatic.stop()

    def _periodic(self):
        if not self.worker and not self.discovery.busy and not self.closing:
            self.start('auto', self.library.all_games)

    def _scanning(self, busy):
        if busy:
            self.cancel()
        else:
            if self.preview is not None:
                self.library.results.removeWidget(self.preview)
                self.preview.deleteLater()
                self.preview = None
            self._after_scan()

    def startup(self):
        """Attach cached cards to their own non-interactive grid, never to the live controller."""
        if self.closing or self.discovery.busy:
            return
        from .widgets.game_grid import GameGrid
        try:
            rows = shelf.preview(self.config())
        except (OSError, ValueError):
            rows = []
        self.discovery.request('startup')
        if rows and self.discovery.busy and not self.library.all_games:
            panel = self.library
            self.preview = GameGrid(rows, card_size=panel.grid.card_size, responsive=True)
            self.preview.setEnabled(False)
            self.preview.setAccessibleDescription('Last Library preview. Checking game files before play.')
            panel.results.addWidget(self.preview)
            panel.results.setCurrentWidget(self.preview)
            panel.caption.setText('Checking saved Library…')

    def _published(self, result):
        try:
            config = self.config()
            self.directory, self.options = root(config), Options.read(config)
            self.cards = card_styles(config)
        except (OSError, ValueError):
            self._tell('Artwork paused. Could not read settings.')
            return
        shelf.remember(config, self.library.all_games)
        self.pending = self.options.missing or bool(self.options.days)

    def _after_scan(self):
        if self.pending and self.worker is None and not self.discovery.busy and not self.closing:
            self.pending = False
            QTimer.singleShot(0, self._periodic)

    def _tell(self, text):
        self.status = text
        self.notice.emit(text)

    def _progress(self, name, count, total):
        if self.sender() is self.worker and not self.closing:
            self.total, self.count = total, count
            self.progress.emit(count, total)
            self._tell(f'{count:,} of {total:,}  ·  {name}')

    def configure(self, options):
        options.save(self.settings)
        self.options = options
        self.cards = card_styles(self.config())
        self._schedule()
        self._repaint()
        if self.worker:
            self.cancel()
        self.pending = options.missing or bool(options.days)
        self._after_scan()

    def set_card_style(self, system, style):
        """Changing the look of existing covers must never start a network job."""
        if self.closing or self.worker or self.discovery.busy:
            raise ValueError('Wait for the scan or artwork download to finish.')
        if style not in CARDS and not (system and style == ''):
            raise ValueError('Choose a picture style first.')
        from services.media_paks import MOVIE_SYSTEMS
        if system is not None and system not in MOVIE_SYSTEMS:
            raise ValueError('Choose a system in your Library.')
        current = self.config().get('library_artwork', {})
        if not isinstance(current, dict) or not isinstance(current.get('system_cards', {}), dict):
            raise ValueError('Artwork preferences need repair. Nothing was changed.')
        update = {'system_cards': {system: style}} if system else {'card': style}
        self.settings.config_writer.update({'library_artwork': update})
        config = self.config()
        self.options = Options.read(config)
        self.cards = card_styles(config)
        self._repaint()

    def _repaint(self):
        # Only the presentation changes. Leave sorting, selection and scroll position alone.
        for game in self.library.all_games:
            items = getattr(game, 'artwork_items', ())
            if items:
                from services.artwork.collection import paint_choice
                prior = (game.artwork, game.artwork_style)
                game.artwork = paint_choice(game, items, game.artwork_choice, self.cards)
                if prior != (game.artwork, game.artwork_style):
                    self._redraw(game)

    def start(self, mode, games, options=None):
        if self.closing or self.worker or self.discovery.busy:
            self._tell('Wait for the current scan or download to finish.')
            return False
        options = options or self.options
        if mode == 'auto' and not (options.missing or options.days):
            return False
        try:
            options.check()
            config = self.config()
            if root(config) != self.directory:
                raise ValueError('The artwork folder changed. Refresh the Library first.')
            if mode == 'auto' and options != Options.read(config):
                raise ValueError('Artwork preferences changed. Refresh the Library first.')
            members = {id(g) for g in self.library.all_games}
            selected = {key_for(g): g for g in games if id(g) in members}
            targets = tuple(Target.from_game(g) for key, g in selected.items() if key)
            if not targets:
                raise ValueError('Choose a game currently in the Library.')
        except (OSError, ValueError) as exc:
            self._tell(str(exc))
            return False
        directory = self.directory
        self._targets = selected
        self.failures = []
        self.count, self.total = 0, len(targets)

        def download(fetch, worker):
            last = 0

            def report(name, stats):
                nonlocal last
                now = monotonic()
                if now - last >= .1 or stats.examined == len(targets):
                    worker.progress.emit(name, stats.examined, len(targets))
                    last = now

            work = ArtworkPass(directory, options, mode, fetch, saved=worker.saved.emit,
                               cancelled=worker.isInterruptionRequested, progress=report)
            worker.stats = work.count
            worker.failures = work.failures
            work.run(targets)

        worker = self.worker = MediaThread(download, self)
        worker.progress.connect(self._progress)
        worker.saved.connect(self._received)
        worker.finished.connect(self._finished)
        self._tell('Checking the local artwork folder…')
        self.busy_changed.emit(True)
        self.progress.emit(0, len(targets))
        worker.start()
        return True

    def _received(self, key, images, choice):
        if self.sender() is self.worker and not self.closing and not self.discovery.busy:
            game = self._targets.get(key)
            if game is not None and key_for(game) == key:
                self._apply(game, images, choice)

    def _apply(self, game, images, choice):
        personal = tuple(i for i in game.artwork_items if i.source in ('Selected', 'Folder'))
        game.artwork = apply_record(game, personal, images, choice, self.cards)
        for row in getattr(game, 'variants', ()):
            if isinstance(row, dict) and row.get('rom') == game.rom:
                for attr in ('artwork', 'artwork_origin', 'artwork_items', 'artwork_style', 'artwork_choice'):
                    row[attr] = getattr(game, attr)
        self._redraw(game)

    def _redraw(self, game):
        card = self.library.grid._cards.get(id(game))
        if card is not None:
            card.load_cover()
        for panel in self.window._launch_status_details:
            if panel.current_game is game:
                panel._refresh_cover()
        self.changed.emit(game)

    def edit(self, game, *, choice=None, path=None, role=None, data=None):
        from services.artwork.collection import MAX_BYTES
        if self.discovery.busy or self.worker or self.closing:
            raise ValueError('Wait for the current task to finish.')
        if (root(self.config()) != self.directory
                or not any(g is game for g in self.library.all_games)):
            raise ValueError('The Library changed. Reopen this game.')
        key = key_for(game)
        album = Album(self.directory)
        image = None
        if path or data is not None:
            if path and data is not None:
                raise ValueError('Choose a single source for this picture.')
            image = album.add(key, role, data if data is not None else
                              file_guard.read(path, limit=MAX_BYTES, single=False))
        elif choice is not None:
            if choice not in ('', '3d') and not any(p.choice == choice.removeprefix('3d:')
                                                   for p in game.artwork_items):
                raise ValueError('Select a current picture.')
            album.update(key, choice=choice)
        record = album.read(key)
        self._apply(game, album.available(record), record.choice)
        return image

    def _finished(self):
        thread, self.worker = self.worker, None
        self._targets = {}
        stats = getattr(thread, 'stats', None)
        self.failures = list(getattr(thread, 'failures', ()))
        summary = stats.text() if stats else ''
        self._tell((thread.problem + '  ' + summary).strip())
        thread.deleteLater()
        self.busy_changed.emit(False)
        self.idle.emit()
        self._after_scan()

    def cancel(self):
        if self.worker:
            self.worker.requestInterruption()

    def shutdown(self):
        self.closing = True
        self._automatic.stop()
        self.cancel()
        return self.worker is None
