"""Local, task-based help. Reading a topic never starts a game or a download."""
from dataclasses import dataclass

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from ui.sidebar import _drawing


@dataclass(frozen=True)
class Topic:
    label: str
    title: str
    steps: tuple[str, ...]
    tip: str
    action: str
    keywords: str = ''


TOPICS = {
    'add': Topic('Add games', 'Start with a folder', (
        'Click Choose a game folder below. Pick the folder with your game files.',
        'Wait for the scan to finish. Your games will appear in Game Library.',
        'Put more games in the same folder later? Click Refresh Library in the Library.',
    ), 'Your files stay where they are. RetroVault remembers the folder. Games are never downloaded.',
        'Choose a game folder…', 'rom roms import files'),
    'play': Topic('Find and play', 'Pick a game to play', (
        'Open Game Library. Type a name in the search box or pick a system.',
        'Click the cover once to select it. Look for Play at the bottom.',
        'If you’re asked to choose an edition, pick the one you want to play.',
    ), 'Ctrl + K searches across all your games. Choose Clear filters to bring hidden games back.',
        'Open Game Library', 'start launch search version'),
    'setup': Topic('Game won’t start', 'Check what’s missing', (
        'Select the game in your Library. Look for a gold message by the Play button.',
        'If RetroArch is missing, install it or choose the app in Settings.',
        'A core is the plug-in that plays a system’s games. Follow the message for the missing core.',
    ), 'For Managed Libretro, open Settings and choose Check availability. Opening Settings downloads nothing.',
        'Open Settings', 'help error failed stopped setup missing emulator install'),
    'buttons': Topic('Controls', 'Play with Managed Libretro', (
        'On NES and SNES, move with the arrows. Enter is Start and Shift is Select.',
        'Z and X press B and A. On SNES, A and S press Y and X. Q and W press L and R.',
        'In the game, press F1 to see the keys or F2 to connect a supported controller.',
    ), 'These keys are for Managed Libretro. Other players can use different controls.',
        'Show controller settings', 'keyboard buttons shortcuts gamepad game pad joystick input'),
    'save': Topic('Save and come back', 'Keep your progress', (
        'Use the game’s own Save option when it has one.',
        'In Managed Libretro press Esc, choose Exit game and wait for the Library.',
        'Play the same game edition with the same player. Choose Continue or Load inside the game.',
    ), 'For a snapshot at any moment, see Save states. Managed Libretro and RetroArch keep separate saves.',
        'Open Game Library', 'continue memory progress recover exit quit close'),
    'state': Topic('Save states', 'Save a moment and return to it', (
        'In a managed NES or SNES game, press F6 or F7 to pick a slot from 0 to 99.',
        'Press F5 to save. It replaces anything already in that slot. Pick an empty slot to keep older saves.',
        'Press F8 to load the selected slot. You’ll go back to that moment and lose any unsaved progress.',
    ), 'Each session starts on slot 0. F6 goes back one slot. F7 goes forward. Watch the message on screen.',
        'Open Game Library', 'slots snapshots resume restore load f5 f6 f7 f8 quicksave'),
    'systems': Topic('Find a system', 'Find a console or computer', (
        'In Game Library, open Systems and choose a family, like Atari.',
        'Pick a system, like Atari 7800. You can also type its name directly.',
        'Choose View games to open that part of your Library, or add a folder if it’s empty.',
    ), 'In my Library shows just the systems you’ve added. Some other entries are here for reference only.',
        'Browse systems', 'console family platform'),
    'covers': Topic('Covers and 3D boxes', 'Put pictures on your games', (
        'In Artwork, choose one game, one system or the whole Library.',
        'For a box you can turn, choose 3D box set. This asks for the front, back and spine.',
        'Choose Find missing only when you want to download pictures. Open Game info and choose Artwork to see them.',
    ), 'Pictures stay on this computer. Choose Save preferences to keep your card style. Automatic updates are optional.',
        'Show artwork choices', 'art artwork box art boxart images photos gallery cards media refresh back'),
    'studio': Topic('Change one game’s look', 'Choose where the change applies', (
        'Select a game and choose Media. You can also open Media Studio from the Media page.',
        'Pick One game, One system or All systems. Check the file name if you have more than one copy.',
        'Choose pictures, videos, frames, overlays or filters. Themes and sounds change the whole app.',
    ), 'Save the choice you like. Turn on Show before play to see this window each time you play.',
        'Open Media Studio', 'bezel frame overlay sound movie artwork shader effects studio before play'),
    'frame': Topic('Full screen and borders', 'Decorate the edges', (
        'In Media, choose Bezels. A bezel is a picture around the game.',
        'Choose NES or SNES. Pick a style and preview it before applying.',
        'During managed play, F11 switches full screen on or off. F10 shows or hides the border.',
    ), 'Start in full screen is saved as soon as you check it. This affects the next managed game.',
        'Open Bezels', 'frames fullscreen overlays f10 f11 display'),
    'media': Topic('Themes, sounds and videos', 'Make RetroVault your own', (
        'Open Media → Media Packs. Search by name or choose Included to see what you already have.',
        'Choose Themes for menu colors. Choose Artwork, Bezels, Overlays, Filters, Videos or Sounds for other changes.',
        'For EmuMovies, choose a collection, sign in or open a local file, then select what to keep.',
    ), 'You can browse packs offline. Some download sites require an account.',
        'Browse Media Packs', 'artwork music movies previews download packs colors emumovies login'),
    'lists': Topic('Make a playlist', 'Keep games together', (
        'In Game Library, open Playlists and choose New Collection. Give it a name.',
        'Switch to Games, choose a game and open Game info.',
        'Choose your collection and add the game. Return to Playlists to play from the list.',
    ), 'Removing a game from a collection leaves the game file in place.',
        'Open Playlists', 'favorites favourite organize collections'),
    'folders': Topic('Find missing games', 'Check your folders', (
        'In Game Library, try Clear filters first. Plug in any drive that holds your games.',
        'In Settings, open Library. Check that each saved folder is correct and enabled.',
        'After making changes, save them and choose Refresh Library in Game Library.',
    ), 'Use Add games to include a new folder. If a system is listed for information only, it may have no playable games here.',
        'Show game folders', 'lost disappeared hard drive path disabled sources'),
}


def welcome_picture():
    """Original folder with two cartridges, drawn in the sidebar icon style."""
    return _drawing(
        '<g stroke-width=".8">'
        '<path fill="#162f4b" d="M2 7a1 1 0 0 1 1-1h5l2 2h10a1 1 0 0 1 1 1v10H3Z"/>'
        '<g transform="rotate(-12 9 12)"><rect x="5" y="4" width="8" height="12" rx=".9" '
        'fill="#235378"/><path d="M6.7 6h4.6v3H6.7Z" fill="#b2edff"/></g>'
        '<g transform="rotate(10 14 12)"><rect x="11" y="3" width="8" height="12" rx=".9" '
        'fill="#173557"/><path d="M12.6 5h4.8v3h-4.8Z" fill="#f3bf6f" stroke="#f3bf6f"/></g>'
        '<path d="M2 10h19.8L20 20H4Z" fill="#205376"/>'
        '<path d="M11.1 13.1 14 15l-2.9 1.9Z" stroke="#cdf6ff" fill="#cdf6ff"/></g>',
        76, '#66ddff')


def _label(text='', name='GuideText'):
    label = QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(True)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


class PlayGuide(QDialog):
    """F1 in the main window. The managed game's own F1 key remains independent."""

    navigate = pyqtSignal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle('How do I…?  ·  RetroVault')
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setObjectName('PlayGuide')
        self.resize(752, 482)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)
        root.addWidget(_label('What would you like to do?', 'GuideHeading'))
        self.search = QLineEdit()
        self.search.setPlaceholderText('Find help, like “save”, “controller” or “covers”')
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName('Search help')
        root.addWidget(self.search)
        columns = QHBoxLayout()
        columns.setSpacing(12)
        root.addLayout(columns, 1)
        self.topics = QListWidget()
        self.topics.setAccessibleName('Help topics')
        self.topics.setFixedWidth(225)
        self.topics.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for key, topic in TOPICS.items():
            item = QListWidgetItem(topic.label)
            item.setData(Qt.ItemDataRole.UserRole, key)
            self.topics.addItem(item)
        columns.addWidget(self.topics)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        body = QFrame()
        body.setObjectName('GuideBody')
        scroll.setWidget(body)
        self.scroll = scroll
        columns.addWidget(scroll, 1)
        article = QVBoxLayout(body)
        article.setSpacing(11)
        article.setContentsMargins(14, 13, 14, 13)
        self.title = _label(name='GuideTitle')
        article.addWidget(self.title)
        self.lines = []
        for number in range(1, 4):
            row = QHBoxLayout()
            badge = QLabel(str(number))
            badge.setObjectName('GuideNumber')
            badge.setFixedSize(23, 23)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
            line = _label()
            self.lines.append((badge, line))
            row.addWidget(line, 1)
            article.addLayout(row)
        article.addStretch()
        self.tip = _label(name='GuideTip')
        article.addWidget(self.tip)
        footer = QHBoxLayout()
        root.addLayout(footer)
        self.close_button = QPushButton('Close help')
        self.close_button.setAutoDefault(False)
        self.close_button.clicked.connect(self.reject)
        footer.addWidget(self.close_button)
        footer.addStretch()
        self.go = QPushButton()
        self.go.setAutoDefault(False)
        self.go.setObjectName('PakAction')
        self.go.clicked.connect(self._navigate)
        footer.addWidget(self.go)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self.topics.setFocus)
        self.topics.currentItemChanged.connect(self._display)

    def show_topic(self, key):
        self.search.clear()
        self.topics.setCurrentRow(tuple(TOPICS).index(key))
        self.search.setFocus()
        self.open()
        self.topics.scrollToItem(self.topics.currentItem())

    def _filter(self, query):
        words = query.casefold().split()
        hits = []
        for row, (key, topic) in enumerate(TOPICS.items()):
            main = f'{topic.label} {topic.title} {topic.keywords}'.casefold()
            all_text = ' '.join((main, *topic.steps, topic.tip)).casefold()
            found = all(w in all_text for w in words)
            self.topics.item(row).setHidden(not found)
            if found:
                hits.append((not all(w in main for w in words), row))
        self.topics.setCurrentRow(min(hits)[1] if hits else -1)

    def _display(self, item, previous):
        self.current = item.data(Qt.ItemDataRole.UserRole) if item else None
        topic = TOPICS.get(self.current)
        self.title.setText(topic.title if topic else 'Try a different word')
        for index, (badge, line) in enumerate(self.lines):
            badge.setVisible(bool(topic))
            line.setVisible(bool(topic))
            line.setText(topic.steps[index] if topic else '')
        self.tip.setText(topic.tip if topic else 'Clear the search to show every help topic.')
        self.go.setVisible(bool(topic))
        self.go.setText(topic.action if topic else '')
        self.scroll.verticalScrollBar().setValue(0)

    def _navigate(self):
        key = self.current
        if key in TOPICS:
            self.accept()
            self.navigate.emit(key)
