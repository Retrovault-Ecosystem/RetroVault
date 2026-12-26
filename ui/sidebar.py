"""Application navigation. Destination IDs stay independent of their display names."""

from PyQt6.QtCore import Qt, QSize, pyqtSignal
from PyQt6.QtGui import QIcon, QKeySequence, QPixmap, QShortcut
from PyQt6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)


# Local line drawings use the same 24-unit grid. No icon theme, network or
# emoji font is needed, including in the standalone desktop installation.
_SYMBOLS = {
    "Find": '<circle cx="10" cy="10" r="7"/><path d="m15.5 15.5 5.5 5.5"/>',
    "Library": '<rect x="3" y="3" width="7" height="7" rx="1.5"/>'
               '<rect x="14" y="3" width="7" height="7" rx="1.5"/>'
               '<rect x="3" y="14" width="7" height="7" rx="1.5"/>'
               '<rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    "Systems": '<path d="M7 6h10q3 0 4 5l1 6c.4 3-2 4-4 2l-3-3H9l-3 3c-2 2-4.4 1-4-2l1-6q1-5 4-5Z'
               ' M6 11h4m-2-2v4m7-1h.3m2.2-2.5h.3"/>',
    "Playlists": '<path d="M3 5h17M3 10h10M3 15h7M3 20h7M15 13l6 4-6 4Z"/>',
    "Catalog": '<circle cx="12" cy="12" r="9"/><path d="m16.5 7.5-3 6-6 3 3-6Z"/>',
    "Overlays": '<path d="M4 8V4h4m8 0h4v4m0 8v4h-4M8 20H4v-4"/>'
                '<rect x="7" y="8" width="10" height="8" rx="1"/>',
    "RetroVault Visuals": '<path d="M12 3l10 5-10 5L2 8ZM2 12l10 5 10-5M2 16l10 5 10-5"/>',
    "Shaders": '<path d="M4 4v7m0 4v5M12 4v2m0 4v10M20 4v10m0 4v2"/>'
               '<circle cx="4" cy="13" r="2"/><circle cx="12" cy="8" r="2"/>'
               '<circle cx="20" cy="16" r="2"/>',
    "RetroArch": '<rect x="5" y="5" width="14" height="14" rx="2"/>'
                 '<path d="M9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3M19 9h3m-3 6h3"/>',
    "Core Manager": '<path d="M5 3h14v13l-4 5H9l-4-5ZM8 3v6h8V3M9 16v4m3-4v4m3-4v4"/>',
    "Settings": '<circle cx="12" cy="12" r="3"/>'
                '<path d="M10 3h4l.6 2.3 1.8.9 2.2-.6 2 3.4-1.7 1.7v2.6l1.7 1.7-2 3.4-2.2-.6'
                '-1.8.9L14 21h-4l-.6-2.3-1.8-.9-2.2.6-2-3.4 1.7-1.7v-2.6L3.4 9l2-3.4 2.2.6 1.8-.9Z"/>',
    "Themes": '<path d="M12 3a9 9 0 1 0 0 18c2 0 2-2 1-3.5s0-3 2-3h2a5 5 0 0 0 4-5C21 6 17 3 12 3Z"/>'
              '<circle cx="7" cy="12" r=".8"/><circle cx="10" cy="8" r=".8"/><circle cx="15" cy="8" r=".8"/>',
    "Bezels": '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="M7 4v16M17 4v16M4 9h.4M19.6 15h.4"/>',
    "Artwork": '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8" cy="9" r="1.8"/>'
               '<path d="m3 17 5-4 3 2 5-5 5 5"/>',
    "Movies": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m10 9 5 3-5 3Z"/>',
    "Sounds": '<path d="M3 10v4m4-8v12m5-15v18m5-14v10m4-7v4"/>',
    "Creators": '<path d="M12 2l2.6 7.4L22 12l-7.4 2.6L12 22l-2.6-7.4L2 12l7.4-2.6Z"/>',
    "Details": '<rect x="3" y="4" width="18" height="16" rx="1.6"/><path d="M10 4v16M13 9h5M13 13h4"/>',
    "Compact": '<path d="M4 6h.2M8 6h12M4 12h.2M8 12h12M4 18h.2M8 18h12"/>',
    "Help": '<circle cx="12" cy="12" r="9"/><path d="M9 9a3 3 0 1 1 4.5 2.6q-1.5.9-1.5 2.4m0 3h.01"/>',
    "Exit": '<path d="M12 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h7M10 12h11m-5-5 5 5-5 5"/>',
}


def _drawing(body, size, color):
    # Render at twice logical resolution for fractional and HiDPI scaling.
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size*2}" height="{size*2}" '
           f'viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" '
           f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>')
    pixmap = QPixmap()
    pixmap.loadFromData(svg.encode(), "SVG")
    pixmap.setDevicePixelRatio(2)
    return pixmap


def setup_marker():
    return QIcon(_drawing('<circle cx="12" cy="12" r="9"/><path d="M12 7v6m0 4v-.3"/>',
                          18, '#ffca78'))


class _NavButton(QPushButton):
    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return):
            if not event.isAutoRepeat():
                self.click()
            return
        super().keyPressEvent(event)


# Previous page IDs and accelerators are stable even as the visible grouping changes.
LIBRARY, MEDIA, SETTINGS = "Library", "RetroVault Visuals", "Settings"
WORKSPACES = {
    LIBRARY: ("My Games", "Game Library", "Browse games, systems and playlists"),
    MEDIA: ("Game Visuals", "Media", "Open media packs, artwork, themes, borders, videos and sounds"),
    SETTINGS: ("Configuration", "Settings", "Manage settings, players and cores"),
}
SHORTCUTS = {
    LIBRARY: "Alt+1", "Systems": "Alt+2", "Playlists": "Alt+3",
    "Overlays": "Alt+4", MEDIA: "Alt+5", "Shaders": "Alt+6",
    "RetroArch": "Alt+7", "Catalog": "Alt+8", SETTINGS: "Ctrl+,",
}


def nav_icon(symbol, size=18):
    icon = QIcon()
    for state, color in ((QIcon.State.Off, "#adc4db"), (QIcon.State.On, "#eaf8ff")):
        pic = _drawing(_SYMBOLS[symbol], size, color)
        if not pic.isNull():
            icon.addPixmap(pic, QIcon.Mode.Normal, state)
    return icon


def nav_button(text, symbol, hint):
    button = _NavButton(text)
    button.setObjectName("NavButton")
    button.setAccessibleName(text)
    button.setAccessibleDescription(hint)
    button.setToolTip(hint)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setIcon(nav_icon(symbol, 20))
    button.setIconSize(QSize(20, 20))
    return button


class Brand(QFrame):
    """Left end of the shared top bar, aligned to the width of the rail."""

    def __init__(self):
        super().__init__()
        self.setObjectName('VaultBrand')
        brand = QHBoxLayout(self)
        brand.setContentsMargins(12, 0, 12, 0)
        brand.setSpacing(8)
        mark = QLabel()
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setPixmap(_drawing(
            '<path fill="#133a52" d="M12 1.5 22 6v8l-4 5-6 3.5L6 19l-4-5V6Z"/>'
            '<path d="M8 16V7h6a2.5 2.5 0 0 1 0 5H8m4 0 4 4" stroke="#dcf7ff" stroke-width="2.2"/>',
            32, "#56d4f3"))
        brand.addWidget(mark)
        self.wordmark = QLabel("RetroVault")
        self.wordmark.setObjectName("VaultWordmark")
        brand.addWidget(self.wordmark, 1)
        self.setAccessibleName("RetroVault")


class Sidebar(QFrame):
    """Only workspace homes belong here. The full views live in the work area."""

    exit_requested = pyqtSignal()

    def __init__(self, callback):
        super().__init__()
        self.callback = callback
        self.buttons = {}
        self.setObjectName("Sidebar")
        self.setFixedWidth(194)
        self._compact = False
        self._headings = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 12)
        layout.setSpacing(0)
        search = QHBoxLayout()
        search.setContentsMargins(10, 9, 10, 7)
        self.quick = nav_button('Quick Find    Ctrl+K', 'Find', 'Search all games from any page · Ctrl+K')
        self.quick.setObjectName('QuickButton')
        # Don't send the next typed character to the old edit during a button animation.
        find = QShortcut(QKeySequence("Ctrl+K"), self)
        find.setAutoRepeat(False)
        find.activated.connect(self.quick.click)
        search.addWidget(self.quick)
        layout.addLayout(search)

        self.button_group = QButtonGroup(self)
        self.button_group.setExclusive(True)
        self.navigation = QScrollArea()
        self.navigation.setFrameShape(QFrame.Shape.NoFrame)
        self.navigation.setWidgetResizable(True)
        self.navigation.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.navigation.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        menu = QWidget()
        menu.setObjectName("NavigationItems")
        self.links = links = QVBoxLayout(menu)
        links.setContentsMargins(10, 0, 10, 8)
        links.setSpacing(4)
        for page, (heading, title, hint) in WORKSPACES.items():
            label = QLabel(heading.upper())
            label.setObjectName("NavHeading")
            self._headings.append(label)
            links.addWidget(label)
            button = nav_button(title, page, hint)
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, p=page: self._page_clicked(p))
            self.button_group.addButton(button)
            self.buttons[page] = button
            label.setBuddy(button)
            self._describe(page, button)
            links.addWidget(button)
        links.addStretch(1)
        self.navigation.setWidget(menu)
        layout.addWidget(self.navigation, 1)

        footer = QHBoxLayout()
        footer.setContentsMargins(10, 10, 10, 0)
        self.exit_button = nav_button("Exit RetroVault", "Exit", "Close RetroVault")
        self.exit_button.setObjectName("ExitVault")
        self.exit_button.clicked.connect(self.exit_requested.emit)
        footer.addWidget(self.exit_button)
        layout.addLayout(footer)
        self.set_active_page(LIBRARY)

    def _describe(self, page, button):
        heading, title, hint = WORKSPACES[page]
        button.setText("" if self._compact else title)
        button.setShortcut(SHORTCUTS[page])
        button.setToolTip(f"{heading}  /  {title}  ·  {SHORTCUTS[page]}\n{hint}")

    def adapt(self, compact):
        if self._compact == compact:
            return
        self._compact = compact
        self.setFixedWidth(68 if compact else 194)
        self.links.setSpacing(7 if compact else 4)
        inset = 9 if compact else 10
        self.links.setContentsMargins(inset, 9 if compact else 0, inset, 8)
        for label in self._headings:
            label.setVisible(not compact)
        for page, button in self.buttons.items():
            self._describe(page, button)
        for button in (self.quick, self.exit_button):
            button.setText('' if compact else button.accessibleName())
        self.setProperty('narrow', compact)
        for button in (self.quick, *self.buttons.values(), self.exit_button):
            button.style().unpolish(button)
            button.style().polish(button)

    def _page_clicked(self, page):
        self.set_active_page(page)
        self.callback(page)

    def set_active_page(self, page):
        button = self.buttons.get(page)
        if button is not None:
            button.setChecked(True)
            self.navigation.ensureWidgetVisible(button, 0, 6)
