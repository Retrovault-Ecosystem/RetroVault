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
        'If you see Choose game versions, filter by region, language, dump quality or release type.',
        'Check the versions you want and click Import. To add a skipped version, choose the folder again.',
    ), 'Only checked results are added. Your files stay where they are. Games are never downloaded.',
        'Choose a game folder…', 'rom roms import files region language dump hack fan mod release version'),
    'disks': Topic('Discs, floppies & BIOS', 'Add the whole game together', (
        'Choose Add games… and pick the folder containing all the parts. Leave the tracks and disks as they are.',
        'Choose Files to check, select the game, then View required files… for missing tracks or system files (BIOS).',
        'Press Play once. If the game asks for another disc, use Disc Control in the player’s Quick Menu.',
    ), 'RetroVault groups numbered discs and sides. It never joins your files or downloads BIOS files.',
        'Open Game Library', 'cd dvd m3u cue bin track bios firmware floppy disk discs multi disc change swap'),
    'play': Topic('Find and play', 'Pick a game to play', (
        'Open Game Library. Type a name in the search box or pick a system.',
        'Click the cover once to select it. Look for Play at the bottom.',
        'If you’re asked to choose an edition, pick the one you want to play.',
    ), 'Ctrl + K searches across all your games. Choose Clear filters to bring hidden games back.',
        'Open Game Library', 'start launch search version'),
    'setup': Topic('Game won’t start', 'Check what’s missing', (
        'Select the game in your Library. Look for a gold message by the Play button.',
        'Look for the game’s system in Core Manager. Managed Libretro is the first choice on supported systems.',
        'Press Play to get a missing core automatically if a verified download is available.',
    ), 'A core is the plug-in that plays a system’s games. Play keeps the verified copy for next time.',
        'Open Settings', 'help error failed stopped setup missing emulator install'),
    'cores': Topic('Core Manager', 'Play with Managed Libretro', (
        'Choose a system in Core Manager. Pick Managed Libretro in the filters to see direct players.',
        'Look for Selected. To change your choice, pick another available core for that system.',
        'Press Play in Game Library. A missing core downloads once, then the game starts. Play again offline.',
    ), 'Each player or core keeps separate saves. Browsing never installs a core.',
        'Open Core Manager', 'core manager direct libretro play sega master system genesis'),
    'buttons': Topic('Controls', 'Play with Managed Libretro', (
        'Move with the arrows. On NES and SNES, Enter starts the game. Z and X press B and A.',
        'On Genesis, A, Z and X are A, B and C. On Master System, Z and X are 1 and 2. Enter pauses.',
        'In the game, press F1 to see the keys or F2 to connect a supported controller.',
    ), 'These keys are for Managed Libretro. Other players can use different controls.',
        'Show controller settings', 'keyboard buttons shortcuts gamepad game pad joystick input'),
    'save': Topic('Save and come back', 'Keep your progress', (
        'Use the game’s own Save option when it has one.',
        'In Managed Libretro press Esc, choose Exit game and wait for the Library.',
        'Play the same game edition with the same player. Choose Continue or Load inside the game.',
    ), 'For a snapshot at any moment, see Save states. Each player keeps separate saves.',
        'Open Game Library', 'continue memory progress recover exit quit close'),
    'state': Topic('Save states', 'Save a moment and return to it', (
        'In a Managed Libretro game, press F6 or F7 to pick a slot from 0 to 99.',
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
    'catalog': Topic('Browse the catalog', 'Find games beyond your own collection', (
        'Open Game Library → Catalog. Choose Get game catalog if you need the game list.',
        'Search or choose a system. In my Games shows your files. Saved covers shows pictures on this computer.',
        'Choose Get cover to save one matching front. Auto covers only gets missing fronts as you browse this tab.',
    ), 'You can browse offline. A title card means there’s no local cover. To play, add your game and a compatible core.',
        'Open Catalog', 'browse catalogue game list cover image library search'),
    'covers': Topic('Covers and 3D boxes', 'Put pictures on your games', (
        'In Artwork, choose a system or Entire Library to get one matching cover for each empty card.',
        'For a box you can turn, select an individual game and choose 3D box set for its front, back and spine.',
        'Choose Find missing only when you want to download pictures. Open Game info and choose Artwork to see them.',
    ), 'Automatic downloads only fill an empty card with one matching front cover. Your own pictures stay in place.',
        'Show artwork choices', 'art artwork box art boxart images photos gallery cards media refresh back'),
    'studio': Topic('Change one game’s look', 'Choose where the change applies', (
        'Select a game and choose Media. You can also open Media Studio from the Media page.',
        'Pick One game, One system or All systems. Check the file name if you have more than one copy.',
        'For downloads choose Download media, pick a source, check systems and media types, then choose Download.',
    ), 'Save the choice you like. Turn on Show before play to see this window each time you play.',
        'Open Media Studio', 'bezel frame overlay sound movie artwork shader effects studio before play download libretro launchbox github emumovies'),
    'frame': Topic('Full screen and borders', 'Decorate the edges', (
        'In Media, choose Bezels. A bezel is a picture around the game.',
        'In Media Studio, open Bezels → Download media → GitHub. Keep Only the selected game checked '
        'for one title, or uncheck it to pick whole systems. Preview before saving.',
        'During managed play, F11 switches full screen on or off. F10 shows or hides the border.',
    ), 'Start in full screen is saved as soon as you check it. This affects the next managed game.',
        'Open Bezels', 'frames fullscreen overlays f10 f11 display'),
    'media': Topic('Themes, sounds and videos', 'Make RetroVault your own', (
        'Open Media → Media Packs. Search by name or choose Included to see what you already have.',
        'Choose Themes for menu colors. Look under Artwork, Bezels, Videos or Sounds for other changes.',
        'For multiple systems use Media Studio → Download media. On EmuMovies, sign in once and confirm each pack.',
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
        self._topics = {key: topic for key, topic in TOPICS.items()
                        if key != 'cores' or hasattr(parent, 'core_manager')}
        for key, topic in self._topics.items():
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
        self.topics.setCurrentRow(tuple(self._topics).index(key))
        self.search.setFocus()
        self.open()
        self.topics.scrollToItem(self.topics.currentItem())

    def _filter(self, query):
        words = query.casefold().split()
        hits = []
        for row, (key, topic) in enumerate(self._topics.items()):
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
