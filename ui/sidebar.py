"""Application navigation. Destination IDs stay independent of their display names."""

from PyQt6.QtCore import Qt, QSize, pyqtSignal
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)


# Local line drawings use the same 24-unit grid. No icon theme, network or
# emoji font is needed, including in the standalone desktop installation.
_SYMBOLS = {
    "Library": '<rect x="3" y="3" width="7" height="7" rx="1.5"/>'
               '<rect x="14" y="3" width="7" height="7" rx="1.5"/>'
               '<rect x="3" y="14" width="7" height="7" rx="1.5"/>'
               '<rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    "Systems": '<path d="M7 6h10q3 0 4 5l1 6c.4 3-2 4-4 2l-3-3H9l-3 3c-2 2-4.4 1-4-2l1-6q1-5 4-5Z'
               ' M6 11h4m-2-2v4m7-1h.3m2.2-2.5h.3"/>',
    "Playlists": '<path d="M3 5h17M3 10h10M3 15h7M3 20h7M15 13l6 4-6 4Z"/>',
    "Overlays": '<path d="M4 8V4h4m8 0h4v4m0 8v4h-4M8 20H4v-4"/>'
                '<rect x="7" y="8" width="10" height="8" rx="1"/>',
    "RetroVault Visuals": '<path d="M12 3l10 5-10 5L2 8ZM2 12l10 5 10-5M2 16l10 5 10-5"/>',
    "Shaders": '<path d="M4 4v7m0 4v5M12 4v2m0 4v10M20 4v10m0 4v2"/>'
               '<circle cx="4" cy="13" r="2"/><circle cx="12" cy="8" r="2"/>'
               '<circle cx="20" cy="16" r="2"/>',
    "RetroArch": '<rect x="5" y="5" width="14" height="14" rx="2"/>'
                 '<path d="M9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3M19 9h3m-3 6h3"/>',
    "Settings": '<circle cx="12" cy="12" r="3"/>'
                '<path d="M10 3h4l.6 2.3 1.8.9 2.2-.6 2 3.4-1.7 1.7v2.6l1.7 1.7-2 3.4-2.2-.6'
                '-1.8.9L14 21h-4l-.6-2.3-1.8-.9-2.2.6-2-3.4 1.7-1.7v-2.6L3.4 9l2-3.4 2.2.6 1.8-.9Z"/>',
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


class _NavButton(QPushButton):
    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return):
            if not event.isAutoRepeat():
                self.click()
            return
        super().keyPressEvent(event)


class Sidebar(QFrame):
    """Keep the selected route visible, even when navigation starts in a page."""

    exit_requested = pyqtSignal()
    PRIMARY_PAGES = ["Library", "Systems", "Playlists", "Overlays",
                     "RetroVault Visuals", "Shaders", "RetroArch"]
    FOOTER_PAGES = ["Settings"]
    _destinations = {
        "Library": ("Game Library", "Browse, find and play your games"),
        "Systems": ("Systems", "See consoles and browse their games"),
        "Playlists": ("Playlists", "Create and edit your game collections"),
        "Overlays": ("Screen Overlays", "Browse and organize installed RetroArch overlays"),
        "RetroVault Visuals": ("Media Paks", "Themes, bezels, overlays and movie previews"),
        "Shaders": ("Shader Filters", "Browse RetroArch shaders and screen effects"),
        "RetroArch": ("RetroArch Cores", "Explore RetroArch cores and supported systems"),
        "Settings": ("Settings", "Manage game folders, emulators, controls and preferences"),
    }

    def __init__(self, callback):
        super().__init__()
        self.callback = callback
        self.buttons = {}
        self.setObjectName("Sidebar")
        self.setFixedWidth(202)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 12)
        layout.setSpacing(0)
        brand = QHBoxLayout()
        brand.setContentsMargins(17, 20, 12, 16)
        brand.setSpacing(9)
        mark = QLabel()
        mark.setPixmap(_drawing(
            '<path fill="#133a52" d="M12 1.5 22 6v8l-4 5-6 3.5L6 19l-4-5V6Z"/>'
            '<path d="M8 16V7h6a2.5 2.5 0 0 1 0 5H8m4 0 4 4" stroke="#dcf7ff" stroke-width="2.2"/>',
            32, "#56d4f3"))
        brand.addWidget(mark)
        name = QLabel("RetroVault")
        name.setObjectName("VaultWordmark")
        brand.addWidget(name, 1)
        layout.addLayout(brand)

        self.button_group = QButtonGroup(self)
        self.button_group.setExclusive(True)
        self.navigation = QScrollArea()
        self.navigation.setFrameShape(QFrame.Shape.NoFrame)
        self.navigation.setWidgetResizable(True)
        self.navigation.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.navigation.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        menu = QWidget()
        menu.setObjectName("NavigationItems")
        links = QVBoxLayout(menu)
        links.setContentsMargins(10, 0, 10, 8)
        links.setSpacing(4)

        for heading, pages in (
            ("My games", self.PRIMARY_PAGES[:3]),
            ("Game display", self.PRIMARY_PAGES[3:6]),
            ("Setup", self.PRIMARY_PAGES[6:] + self.FOOTER_PAGES),
        ):
            label = QLabel(heading.upper())
            label.setObjectName("NavHeading")
            links.addWidget(label)
            for page in pages:
                title, hint = self._destinations[page]
                button = self._button(title, page, hint)
                button.setCheckable(True)
                button.clicked.connect(lambda checked=False, p=page: self._page_clicked(p))
                self.button_group.addButton(button)
                self.buttons[page] = button
                key = "Ctrl+," if page == "Settings" else f"Alt+{len(self.buttons)}"
                button.setShortcut(key)
                button.setToolTip(button.toolTip() + "  ·  " + key)
                links.addWidget(button)
        links.addStretch(1)
        self.navigation.setWidget(menu)
        layout.addWidget(self.navigation, 1)

        footer = QHBoxLayout()
        footer.setContentsMargins(10, 10, 10, 0)
        self.exit_button = self._button("Exit The Vault", "Exit", "Close RetroVault")
        self.exit_button.setObjectName("ExitVault")
        self.exit_button.clicked.connect(self.exit_requested.emit)
        footer.addWidget(self.exit_button)
        layout.addLayout(footer)
        self.set_active_page("Library")

    def _button(self, text, symbol, hint):
        button = _NavButton(text)
        button.setObjectName("NavButton")
        button.setAccessibleName(text)
        button.setAccessibleDescription(hint)
        button.setToolTip(hint)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        icon = QIcon()
        for state, color in ((QIcon.State.Off, "#9db8d1"), (QIcon.State.On, "#7fe6ff")):
            pic = _drawing(_SYMBOLS[symbol], 20, color)
            if not pic.isNull():
                icon.addPixmap(pic, QIcon.Mode.Normal, state)
        button.setIcon(icon)
        button.setIconSize(QSize(20, 20))
        return button

    def _page_clicked(self, page):
        self.set_active_page(page)
        self.callback(page)

    def set_active_page(self, page):
        button = self.buttons.get(page)
        if button is not None:
            button.setChecked(True)
            self.navigation.ensureWidgetVisible(button, 0, 6)
