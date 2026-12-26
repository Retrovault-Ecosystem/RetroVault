"""Per-system setup reminders, independent of launch permission and downloads."""
from threading import Event

from PyQt6.QtCore import QObject, QThreadPool, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy

from services.emulators.models import DIRECT, RETROARCH, SNES9X, UNAVAILABLE
from services.emulators.play_setup import SetupIssue, inspect_setup, target
from ui.library.widgets.game_card import short_system
from ui.sidebar import setup_marker


class SetupNotice(QFrame):
    requested = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.setObjectName('SetupNotice')
        self.issue = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 8, 6)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.open = QPushButton()
        self.open.clicked.connect(lambda: self.requested.emit(self.issue))
        layout.addWidget(self.message, 1)
        layout.addWidget(self.open)
        self.hide()

    def present(self, issue):
        self.issue = issue
        if issue is not None:
            self.message.setText(f'{issue.summary}  ·  {issue.help}')
            self.open.setText('View cores' if issue.catalog else 'Open Settings')
            self.open.setAccessibleDescription(self.message.text())
        self.setVisible(issue is not None)


class PlaySetup(QObject):
    """Publish only a current inventory. Never walk the core directory on the UI thread."""
    finished = pyqtSignal(object, object)
    updated = pyqtSignal()
    list_requested = pyqtSignal()

    def __init__(self, window, library, systems, settings, panels):
        super().__init__(window)
        self.pages, self.library, self.systems = window.pages, library, systems
        self.settings, self.panels = settings, panels
        self.issues = {}
        self._by_platform = {}
        self._marker = setup_marker()
        self._scan = Event()
        self._pending = QTimer(self)
        self._pending.setSingleShot(True)
        self._pending.timeout.connect(self._check)
        self.finished.connect(self._publish, Qt.ConnectionType.QueuedConnection)
        self.menu = QMenu(library.setup_button)
        self.menu.setToolTipsVisible(True)
        library.setup_button.setMenu(self.menu)
        library.catalog_changed.connect(self.refresh)
        settings.play_setup_changed.connect(self.refresh)
        settings.managed_backend_changed.connect(self.refresh)
        systems.system_list.currentItemChanged.connect(self._update_system)
        if systems.families:
            systems.system_list.selection_updated.connect(self._update_system)
        systems.system_list.model().rowsInserted.connect(self._mark_systems)
        systems.setup_notice.requested.connect(self._navigate)
        for panel in panels:
            panel.selection_changed.connect(self._update_panels)
            panel.play_bar.notice.requested.connect(self._navigate)
        self.refresh()

    def refresh(self):
        self.cancel()
        self._pending.start(0)

    def cancel(self):
        self._pending.stop()
        self._scan.set()

    def _check(self):
        names = {}
        for game in self.library.all_games:
            names.setdefault(target(game), set()).add(short_system(game) or 'Other games')
        self._names = names
        self._scan = token = Event()
        if not names:
            self._publish(token, {})
            return
        checks = dict(self.settings.managed_checks)
        try:
            config = self.settings.config_loader.load()
        except (OSError, ValueError):
            self._publish(token, None)
            return
        finished = self.finished

        def inspect():
            try:
                issues = inspect_setup(names, config, checks, canceled=token.is_set)
            except (OSError, ValueError, TypeError, RuntimeError, AttributeError):
                issues = None
            if not token.is_set():
                try:
                    finished.emit(token, issues)
                except RuntimeError:
                    pass  # The window closed during inspection.

        QThreadPool.globalInstance().start(inspect)

    def _publish(self, token, issues):
        if token is not self._scan or token.is_set():
            return
        if issues is None:
            problem = SetupIssue(RETROARCH, 'Check emulator settings',
                                 'We couldn’t check the settings for your games.')
            issues = dict.fromkeys(self._names, problem)
        self.issues = issues
        self._by_platform = {}
        for (platform, _), issue in issues.items():
            self._by_platform.setdefault(platform, issue)
        self.menu.close()
        self.menu.clear()
        labels = {(name, issue) for key, issue in issues.items() for name in self._names[key]}
        for name, issue in sorted(labels, key=lambda pair: (pair[0].casefold(), pair[1].summary)):
            action = self.menu.addAction(f'{name}  ·  {issue.summary}'.replace('&', '&&'))
            action.setToolTip(issue.help)
            action.triggered.connect(lambda checked=False, item=issue: self._navigate(item))
        self.menu.addSeparator()
        self.menu.addAction('Show affected games').triggered.connect(lambda: self.list_requested.emit())
        self.menu.addAction('Check again').triggered.connect(self.settings.refresh_managed_libretro_status)
        button = self.library.setup_button
        count = len({name for name, _ in labels})
        button.setText(f'Setup · {count}')
        description = '1 system needs setup' if count == 1 else f'{count} systems need setup'
        button.setAccessibleName(description)
        button.setToolTip(description + '. See what’s missing. Nothing is installed or downloaded.')
        # The summary is intentionally hidden. Keep checking for the notices
        # beside Play, in Systems and in Quick Find's Needs setup results.
        button.setEnabled(bool(labels))
        self._update_panels()
        self._mark_systems()
        self._update_system()
        self.updated.emit()

    def _mark_systems(self, parent=None, first=0, last=None):
        listing = self.systems.system_list
        for index in range(first, listing.count() if last is None else last + 1):
            item = listing.item(index)
            issue = self._by_platform.get(item.data(Qt.ItemDataRole.UserRole))
            if issue or not item.icon().isNull():
                message = f'{issue.summary}. {issue.help}' if issue else ''
                item.setIcon(self._marker if issue else QIcon())
                item.setToolTip(message)
                item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, message)

    def _update_system(self):
        current = self.systems.system_list.currentItem()
        platform = current.data(Qt.ItemDataRole.UserRole) if current else None
        self.systems.setup_notice.present(self._by_platform.get(platform))

    def _update_panels(self):
        for panel in self.panels:
            game = panel.current_game
            issue = self.issues.get(target(game)) if game is not None else None
            if issue and issue.backend != panel._backend:
                issue = None
            panel.play_bar.notice.present(issue)
            panel.play_bar.sync()

    def _navigate(self, issue):
        if not issue:
            return
        if issue.system and 'Core Manager' in self.pages.pages:
            manager = self.pages.pages['Core Manager']
            self.pages.show_page('Core Manager')
            manager.search.clear()
            manager.system_filter.setCurrentIndex(manager.system_filter.findData(issue.system))
            manager.scope.setCurrentIndex(manager.scope.findData('direct'))
            return
        if issue.catalog and issue.backend == RETROARCH and 'RetroArch' in self.pages.pages:
            self.pages.show_page('RetroArch')
            return
        settings = self.settings
        group = {DIRECT: settings.managed_group, SNES9X: settings.standalone_group,
                 UNAVAILABLE: settings.managed_group, RETROARCH: settings.runtime_group}[issue.backend]
        if group is settings.runtime_group and not settings.has_retroarch:
            group = settings.managed_group
        self.pages.show_page('Settings')
        settings.jump_to_section(settings.section_picker.findText(group.title()))
