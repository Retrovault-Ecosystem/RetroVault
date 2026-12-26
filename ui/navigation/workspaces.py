"""Three desktop workspaces sharing the live page stack and its original actions."""
from PyQt6.QtCore import Qt, QSignalBlocker, QSize
from PyQt6.QtGui import QIcon, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QTabBar, QWidget,
)

from ui.sidebar import Brand, LIBRARY, MEDIA, SETTINGS, SHORTCUTS, WORKSPACES, nav_button, nav_icon


def _row(parent, spacing=8):
    row = QHBoxLayout(parent)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(spacing)
    return row


class _Actions(QWidget):
    """Move the actual controls here so state, signal connections and focus stay together."""

    def __init__(self):
        super().__init__()
        self.setObjectName('WorkspaceActions')
        self.items = {}
        self.row = _row(self)
        self.row.addStretch(1)

    def add(self, key, *controls):
        host = QWidget()
        host.setObjectName('ActionGroup')
        group = _row(host, 7)
        for widget in controls:
            group.addWidget(widget)
        self.items[key] = host
        self.row.addWidget(host)
        return group

    def select(self, key):
        for name, host in self.items.items():
            host.setVisible(key == name)
        self.setVisible(key in self.items)


class _Tabs(QTabBar):
    """Keep the same tab identities and labels when icons collapse."""

    def __init__(self, label):
        super().__init__()
        self.setObjectName('WorkspaceTabs')
        self.setAccessibleName(label + ' views')
        self.setDocumentMode(True)
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setUsesScrollButtons(True)
        self.setElideMode(Qt.TextElideMode.ElideNone)
        self.setIconSize(QSize(17, 17))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.entries = {}

    def add(self, key, name, hint):
        symbol = nav_icon(key)
        index = self.addTab(symbol, name)
        self.setTabData(index, key)
        self.setAccessibleTabName(index, name)
        shortcut = '  ·  ' + SHORTCUTS[key] if key in SHORTCUTS else ''
        self.setTabToolTip(index, name + shortcut + '\n' + hint)
        self.entries[key] = (index, symbol)

    def show_icons(self, visible):
        if visible == getattr(self, '_icons', True):
            return
        self._icons = visible
        for index, symbol in self.entries.values():
            self.setTabIcon(index, symbol if visible else QIcon())

    def reflect(self, key):
        # A Library action, help topic or shortcut may have changed the page.
        # Reflect it without firing a second refresh or losing the new selection.
        with QSignalBlocker(self):
            self.setCurrentIndex(self.entries[key][0])


class Workspaces(QWidget):
    """The shared header, workspace tabs and the single set of application pages."""

    def __init__(self, sidebar, pages):
        super().__init__()
        self.sidebar = sidebar
        self.pages = pages
        self.library = pages.pages[LIBRARY]
        self.media = pages.pages[MEDIA]
        self.settings = pages.pages[SETTINGS]
        self._artwork_busy = False
        # A stacked widget advertises its widest page. Let the Library switch
        # to its small controls before a desktop-sized toolbar can lock us wide.
        pages.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self._layout = QGridLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self._layout.setColumnStretch(1, 1)
        self._layout.setRowStretch(2, 1)
        self._top_bar()
        self._layout.addWidget(sidebar, 1, 0, 2, 1)
        self._view_bar()
        self._layout.addWidget(pages, 2, 1)
        self._integrate_pages()
        self._bind_shortcuts()
        self.pages.currentChanged.connect(self.sync)
        self.media.tabs.currentChanged.connect(self._media_changed)
        self.sync()
        self.adapt(800)

    def _top_bar(self):
        bar = QFrame()
        bar.setObjectName('WorkspaceTop')
        row = QGridLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        # Equal wings center help on the window, even when the rail collapses
        # or the selected game changes how much space the actions need.
        row.setColumnStretch(0, 1)
        row.setColumnStretch(2, 1)
        left = QWidget()
        left.setObjectName('WorkspaceIdentity')
        left.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        name = _row(left, 20)
        self.brand = Brand()
        self.title = QLabel()
        self.title.setObjectName('WorkspaceTitle')
        name.addWidget(self.brand)
        name.addWidget(self.title, 1)
        row.addWidget(left, 0, 0)
        self.help = nav_button('How do I…?    F1', 'Help', 'Get help with this view · F1')
        self.help.setObjectName('WorkspaceHelp')
        self.help.setAccessibleName('How do I…?')
        row.addWidget(self.help, 0, 1, Qt.AlignmentFlag.AlignCenter)
        self.tools = _Actions()
        self.tools.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.tools.row.setContentsMargins(6, 0, 18, 0)
        row.addWidget(self.tools, 0, 2)
        self._layout.addWidget(bar, 0, 0, 1, 2)

    def _view_bar(self):
        strip = QFrame()
        strip.setObjectName('WorkspaceStrip')
        row = _row(strip, 8)
        row.setContentsMargins(18, 0, 18, 0)
        self.tabs = {}
        for primary, (_, name, _) in WORKSPACES.items():
            self.tabs[primary] = bar = _Tabs(name)
            row.addWidget(bar)
        library = self.tabs[LIBRARY]
        library.add(LIBRARY, 'Games', 'Browse, search and play your games.')
        library.add('Systems', 'Systems', 'Find a system, see its games or set its media.')
        library.add('Playlists', 'Playlists', 'Make collections and play games from your lists.')
        if 'Catalog' in self.pages.pages:
            library.add('Catalog', 'Catalog', 'Explore games on every system, including games you don’t own.')

        # The original media widget still owns its previews and download jobs.
        # Surface each live panel once, alongside the installed assets.
        packs = self.media.tabs
        self.pack_pages = {
            MEDIA: self.media.packs, 'Artwork': self.media.artwork,
            'Themes': self.media.themes, 'Bezels': self.media.bezels,
            'Movies': self.media.movies, 'Sounds': self.media.sounds, 'Creators': self.media.creators,
        }
        media = self.tabs[MEDIA]
        media.setProperty('media', True)

        def panel(key):
            index = packs.indexOf(self.pack_pages[key])
            media.add(key, packs.tabText(index), packs.tabToolTip(index))

        panel(MEDIA)
        panel('Artwork')
        panel('Themes')
        panel('Bezels')
        if 'Overlays' in self.pages.pages:
            media.add('Overlays', 'Overlays', 'Preview and organize installed borders for RetroArch.')
            media.add('Shaders', 'Filters', 'Choose a RetroArch screen effect.')
        panel('Movies')
        panel('Sounds')
        panel('Creators')
        # Clicking an already active tab also goes back from a pack's detail view.
        media.tabBarClicked.connect(lambda index: self.media.show_packs()
                                    if index == media.currentIndex() == 0 else None)
        packs.setProperty('merged', True)
        packs.tabBar().hide()

        config = self.tabs[SETTINGS]
        config.add(SETTINGS, 'Settings', 'Manage game folders, players and controllers.')
        if 'Core Manager' in self.pages.pages:
            config.add('Core Manager', 'Core Manager', 'Find a core and choose how to play each system.')
        if 'RetroArch' in self.pages.pages:
            config.add('RetroArch', 'RetroArch Cores', 'Browse cores and see which systems they support.')
        self.owners = {}
        for primary, bar in self.tabs.items():
            self.owners.update(dict.fromkeys(bar.entries, primary))
            bar.currentChanged.connect(lambda index, source=bar: self._switch(source.tabData(index)))
        row.addStretch(1)
        self.context = _Actions()
        row.addWidget(self.context)
        self._layout.addWidget(strip, 1, 1)

    def _integrate_pages(self):
        pages = self.pages.pages
        library, media, settings = self.library, self.media, self.settings
        playlists, systems, cores = pages['Playlists'], pages['Systems'], pages.get('RetroArch')

        library.heading.hide()
        library.caption.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.tools.add(LIBRARY, library.caption, library.reset_filters)
        actions = QWidget()
        actions.setObjectName('LibraryActions')
        self.context.add(LIBRARY, actions)
        library.toolbar.place_actions(_row(actions, 6))
        self.tools.add('Systems', systems.count_label)
        self.tools.add('Playlists', playlists.create_button, playlists.rename_button, playlists.delete_button)
        for key in ('Systems', 'Playlists', 'Overlays', 'Shaders', 'RetroArch'):
            if key not in pages:
                continue
            page = pages[key]
            page.title_label.hide()
            if key in ('Overlays', 'Shaders'):
                page.media_title.show()
            page.layout().setContentsMargins(20, 10, 18, 12)
            page.layout().setSpacing(10)
        library.layout().setContentsMargins(20, 10, 18, 12)
        library.layout().setSpacing(10)
        media.heading.hide()
        media.layout().setContentsMargins(20, 6, 18, 12)
        # One Studio action at a time. The installed-file views already know
        # how to pass their selected overlay or shader into the editor.
        self.studio = {key: pages[key].studio_button for key in (MEDIA, 'Overlays', 'Shaders') if key in pages}
        self.tools.add(MEDIA, *self.studio.values(), media.artwork_button, media.downloads_button)
        self.tools.add(SETTINGS, settings.appearance_button)
        self.context.add(SETTINGS, settings.section_picker)
        settings.settings_header.hide()
        if cores is not None:
            self.tools.add('RetroArch', cores.all_systems, cores.core_settings)

    def _bind_shortcuts(self):
        for key, shortcut in SHORTCUTS.items():
            if key not in WORKSPACES and key in self.owners:
                action = QShortcut(QKeySequence(shortcut), self)
                action.setAutoRepeat(False)
                action.activated.connect(lambda k=key: self.pages.show_page(k))
        help_key = QShortcut(QKeySequence('F1'), self)
        help_key.setAutoRepeat(False)
        help_key.activated.connect(self.help.click)
        for sequence, delta in (('Ctrl+PgDown', 1), ('Ctrl+PgUp', -1)):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(lambda step=delta: self._cycle(step))

    def _cycle(self, delta):
        bar = self.tabs[self.current]
        bar.setCurrentIndex((bar.currentIndex() + delta) % bar.count())
        bar.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _switch(self, key):
        if key in self.pack_pages:
            if key == MEDIA:
                self.media.show_packs()
            self.media.tabs.setCurrentWidget(self.pack_pages[key])
            if self.pages.currentWidget() is not self.media:
                self.pages.show_page(MEDIA)
        else:
            self.pages.show_page(key)

    def _media_changed(self):
        if self.pages.currentWidget() is self.media:
            self.sync()

    def sync(self):
        current = self.pages.currentWidget()
        route = next(k for k, page in self.pages.pages.items() if page is current)
        view = route
        if route == MEDIA:
            view = next(k for k, panel in self.pack_pages.items() if panel is self.media.tabs.currentWidget())
        self.current = primary = self.owners[route]
        self.sidebar.set_active_page(primary)
        self.title.setText('Configuration' if primary == SETTINGS else WORKSPACES[primary][1])
        for key, bar in self.tabs.items():
            bar.setVisible(primary == key)
        self.tabs[primary].reflect(view)
        if primary == MEDIA:
            for key, button in self.studio.items():
                button.setVisible(route == key)
        self.tools.select(MEDIA if primary == MEDIA else route)
        self.context.select(route)

    def adapt(self, width):
        """Respond to the available client area without replacing a live widget."""
        self.sidebar.adapt(width < 1024)
        space = width - self.sidebar.width()
        self.brand.setFixedWidth(self.sidebar.width())
        self.brand.wordmark.setVisible(width >= 1024)
        self.library.adapt(space < 910)
        self.library.toolbar.view_selector.fit_workspace(space < 1080)
        compact = space < 820
        if getattr(self, '_compact_preview', None) != compact:
            self.media.adapt(compact)
            if 'Overlays' in self.pages.pages:
                self.pages.pages['Overlays'].overlay_list.setMinimumWidth(254 if compact else 300)
                self.pages.pages['Shaders'].shader_list.setMinimumWidth(254 if compact else 300)
            self._compact_preview = compact
        self.tabs[MEDIA].show_icons(space >= 985)
        self.tabs[LIBRARY].show_icons(space >= 790)
        self.tabs[SETTINGS].show_icons(space >= 790)
        small = width < 966
        if getattr(self, '_compact_tools', None) == small:
            return
        for button in self.studio.values():
            button.setText('Studio…' if small else 'Media Studio…')
            button.setAccessibleName('Media Studio')
        self._compact_tools = small
        self.artwork_label(self._artwork_busy)

    def artwork_label(self, busy):
        self._artwork_busy = busy
        if self._compact_tools:
            text = 'Progress…' if busy else 'Artwork…'
        else:
            text = 'Artwork progress…' if busy else 'Library artwork…'
        self.media.artwork_button.setText(text)
