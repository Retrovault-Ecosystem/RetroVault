"""Core Manager for regular RetroVault. Selecting a row only inspects local data."""

from pathlib import Path
from threading import Event, Thread

from PyQt6.QtCore import Qt, QSize, QSignalBlocker, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QFont, QFontDatabase, QFontMetrics, QPainter
from PyQt6.QtWidgets import (
    QComboBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QStyle, QStyledItemDelegate,
    QStyleOptionViewItem, QVBoxLayout, QWidget,
)

from services import file_guard
from services.emulators import core_manager as inventory, core_source, on_demand
from services.emulators.models import (
    DIRECT, DIRECT_PLATFORMS, SNES9X, UNAVAILABLE, alternate_backend, managed_platforms, selected_backend,
    selected_route,
)
from services.retroarch.discovery import retroarch_installed
from services.emulators.play_setup import availability_message
from services.libretro_runtime import desktop_catalog
from services.libretro_runtime.core_profiles import profile_for_route, route_key
from services.retroarch import core_download
from services.retroarch.core_resolver import CoreResolver
from ui.sidebar import nav_icon
from ui.widgets.core_download import request as request_core


_FORMAT_HINTS = {
    '.nx': 'Single-player LowRes NX BASIC programs that use a gamepad. Disk drives, touch and typing are unavailable.',
    '.lutro': 'Single-player gamepad games with main.lua and the three save-state functions. Text scripts only. No networking or loose files.',
    '.vms': 'Standalone VMU mini-games starting with a long jump. Save states keep your progress. No Dreamcast discs, memory cards or save files.',
    '.cas': 'Choose one P2000T BASIC cassette game. The tape stays read-only. Hold Q to choose keys.',
    '.com': 'Put single-file .com games in a folder called DOS or MS-DOS. Supports games using arrow keys and action buttons. No extra files or disk writes. Save with F5.',
    '.st': 'One bootable 720 KiB Atari ST disk. Joystick games only. EmuTOS is included. The disk is read-only, so save with F5.',
    '.adf': 'One bootable 880 KiB Amiga 500 PAL disk. Wait about 12 seconds for AROS. Joystick games only. The disk is read-only, so save with F5.',
    '.pz': 'Choose a PuzzleScript (.pz) or PuzzleScript Plus (.pzp) text game. Press X to begin.',
    '.uw8': 'Choose an unpacked MicroW8 cartridge with a .uw8 file ending. Packed demos and browser games need a different player.',
    '.z64': 'Cartridges up to 16 MiB. Arrows move the stick, W A S D move the D-pad and I J K L are the C buttons.',
    '.gtr': 'Use an 8 or 32 KiB EEPROM game or a 2 MiB SAVE cartridge.',
    '.nds': 'DS only, up to 16 MiB. Click or drag on the lower screen for the stylus.',
    '.gba': 'Choose a single cartridge up to 16 MiB.',
    '.car': 'Standard and XEGS cartridges with a CAR header. Joystick controls.',
    '.32x': 'Use a standalone 32X cartridge. Disc add-ons need a different player.',
    '.sg': 'Put SG-1000 games in an SG-1000 folder to avoid confusion with SC-3000.',
    '.hex': 'Use a standard Arduboy game in Intel HEX format.',
    '.wasm': 'Use a WASM-4 cartridge up to 64 KiB.',
    '.uze': 'ATmega644P cartridges with a standard controller.',
    '.cpr': 'Use a GX4000 cartridge. Keyboard and disk games need a different player.',
    '.sms': 'Master System cartridges. Press Enter to pause, or F1 for controls.',
    '.gg': 'Game Gear cartridges. Press Enter to start, or F1 for controls.',
    '.sc': 'Use a joystick game on a standard SC-3000 cartridge. No tape drive or typing is required.',
    '.mx1': 'MSX cartridges with a built-in program, 8, 16 or 32 KiB. Use .mx2 for MSX2.',
    '.mx2': 'MSX2 cartridges with a built-in program, 8, 16 or 32 KiB. Use .mx1 for MSX.',
    '.p8': 'Choose a self-contained PICO-8 text cartridge. Image cartridges and side files are unsupported.',
    '.p': 'Use a complete 16 KiB ZX81 program image. Z presses 0. Shift opens the keyboard.',
    '.m5': 'Use a 16 KiB Thomson MO5 cartridge. Z fires. Shift opens the keyboard.',
    '.crt': '16 KiB Videoton TVC cartridges with a MOPS header. S fires.',
    '.vec': 'Use a standard Vectrex cartridge. X, Z, S and A are buttons 1 to 4.',
    '.exe': 'Only standalone PlayStation homebrew with a PS-X header. Windows programs and disc games are excluded. Each game has its own memory card.',
    '.prg': 'Use self-starting Commodore 64 programs for joystick port 2. Wait for the program to load before saving a state. Disks and tapes need a different player.',
    '.lnx': 'Choose a version 1 Lynx cartridge or a self-contained BS93 program.',
    '.j64': 'Direct startup cartridges up to 6 MiB. The keypad supports numbers 0 to 6.',
    '.pce': 'Single HuCard games only. CD games need a different player.',
    '.sgx': 'Choose a SuperGrafx HuCard. Use PC Engine for .pce games.',
}


def _format_hint(profile):
    """Explain format limits where the extension alone is ambiguous."""
    if '.md' in profile.content_suffixes:
        return 'Genesis and Mega Drive cartridges only. A .bin file needs a Genesis header.'
    if profile.core_id == 'fmsx':
        return ('For 8, 16 or 32 KiB MSX1 cartridges. Use blueMSX for MSX2. '
                'fMSX by Marat Fayzullin is for personal, noncommercial use.')
    if profile.core_id == 'emux_chip8':
        return 'Use classic 64 × 32 CHIP-8 games up to 3584 bytes. For Super-CHIP and XO-CHIP, use JAXE.'
    if profile.core_id in ('emux_nes', 'fixnes'):
        return 'Only for standard NROM cartridges with 8 KiB of graphics data. Use FCEUmm for wider compatibility.'
    if profile.core_id == 'fixgb':
        return 'MBC1 games up to 512 KiB with 8 KiB battery saves.'
    if profile.core_id == 'emux_gb':
        return 'Original Game Boy MBC1 games up to 512 KiB with 8 KiB battery saves. Includes the open SameBoy startup program.'
    if profile.core_id == 'emux_sms':
        return 'Use standard Master System cartridges with Sega memory mapping and a 192-line screen.'
    if profile.core_id == 'sameduck':
        return 'Put cartridges in a Mega Duck or Cougar Boy folder so RetroVault can identify them.'
    if profile.core_id in ('mednafen_lynx', 'holani', 'gearlynx'):
        return 'BS93 homebrew programs only. For standard Atari Lynx cartridges, choose Handy.'
    if profile.core_id == 'crocods':
        return 'Choose a V1 Amstrad CPC snapshot with 64 or 128 KiB of memory.'
    if profile.core_id == 'vice_xcbm2':
        return 'For cc65 programs for the CBM 610 PAL. Put them in a CBM-II folder. Z presses Space.'
    if profile.core_id == 'vice_xcbm5x0':
        return 'For cc65 programs for the CBM 510 PAL. Put them in a CBM-5x0 folder. Z presses Space.'
    if profile.core_id == 'vice_xpet':
        return 'Put self-starting PET 4032 programs in a PET folder. Z presses Space. Shift opens the keyboard.'
    if profile.core_id == 'vice_xvic':
        return 'Put self-starting PAL programs for the 8 KB expansion in a VIC-20 folder. Wait for the program to load before saving a state.'
    if profile.core_id == 'vice_xplus4':
        return 'Put self-starting PAL programs in a Plus 4 folder. Use joystick port 2. Wait for the program to load before saving a state.'
    if profile.core_id == 'fuse':
        return 'Choose a 48K Spectrum snapshot with Cursor joystick controls.'
    if profile.core_id == 'jgenesis' and '.nes' in profile.content_suffixes:
        return 'Only standard MMC1 cartridges work here. Unsure which kind you have? Choose FCEUmm.'
    if profile.core_id == 'jgenesis' and '.sfc' in profile.content_suffixes:
        return 'Tested with standard LoROM games. Choose Snes9x for games with special chips.'
    if profile.core_id in ('higan_sfc', 'nside_sfc_balanced'):
        return 'Standard LoROM cartridges only. Choose Snes9x if you’re unsure which type of SNES game you have.'
    return next((msg for ext, msg in _FORMAT_HINTS.items() if ext in profile.content_suffixes), '')


class _CoreRow(QStyledItemDelegate):
    """Keep the full name and status in the model for assistive readers."""

    def sizeHint(self, option, index):
        return QSize(160, max(56, 2 * option.fontMetrics.height() + 16))

    def paint(self, painter, option, index):
        row = QStyleOptionViewItem(option)
        self.initStyleOption(row, index)
        name, _, status = index.data(Qt.ItemDataRole.DisplayRole).partition('\n')
        row.text = ''
        row.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, row, painter, row.widget)
        selected = bool(row.state & QStyle.StateFlag.State_Selected)
        color = index.data(Qt.ItemDataRole.UserRole + 1)
        painter.save()
        try:
            r = row.rect.adjusted(12, 0, -8, 0)
            painter.setClipRect(r)
            font = QFont(row.font)
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            painter.setPen(QColor('#f4fcff' if selected else '#deebfb'))
            mid = r.center().y()
            painter.drawText(r.left(), mid - 1,
                             QFontMetrics(font).elidedText(name, Qt.TextElideMode.ElideRight, r.width()))
            font.setWeight(QFont.Weight.Normal)
            font.setPixelSize(max(12, row.fontMetrics.height() - 7))
            painter.setFont(font)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(r.left(), mid + 9, 7, 7)
            painter.setPen(QColor('#d6f3ff' if selected else '#b0c7dc'))
            painter.drawText(r.left() + 13, mid + 17,
                             QFontMetrics(font).elidedText(status, Qt.TextElideMode.ElideRight, r.width() - 13))
        finally:
            painter.restore()


def _label(text='', name='CoreText', *, wrap=True):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setObjectName(name)
    label.setWordWrap(wrap)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
    return label


def _button(title, slot, *, primary=False):
    control = QPushButton(title)
    control.setObjectName('CorePrimary' if primary else 'CoreAction')
    control.setCursor(Qt.CursorShape.PointingHandCursor)
    control.clicked.connect(slot)
    return control


def _row(parent):
    layout = QHBoxLayout()
    layout.setSpacing(10)
    parent.addLayout(layout)
    return layout


def _section(parent, title):
    frame = QFrame()
    frame.setObjectName('CorePanel')
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(17, 14, 17, 15)
    layout.setSpacing(9)
    layout.addWidget(_label(title, 'CoreHeading'))
    parent.addWidget(frame)
    return frame, layout


class CoreManagerPage(QWidget):
    """Catalog, local core checks and explicit, per-console player choices."""

    _scanned = pyqtSignal(object, object)

    def __init__(self, session, settings, navigate, parent=None):
        super().__init__(parent)
        self.setObjectName('CoreCenter')
        self._session = session
        self._settings = settings
        self._has_retroarch = settings.has_retroarch
        self._navigate = navigate
        self._catalog = inventory.catalog()
        self._by_id = {record.identifier: record for record in self._catalog}
        self._scan = Event()
        self._checked = False
        self._files = inventory.FolderScan({}, '')
        self._direct = {}
        self._local = set()
        self._managed_downloads = set()
        self._query_changed = False
        self._active = None
        self._query = ''
        self._platform = ''
        self._show_direct = False
        self._config = {}
        self._config_error = ''
        self._scanned.connect(self._accept_files)
        self._build()
        self._settings.managed_backend_changed.connect(self._on_settings_change)

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        header = _row(layout)
        header.addWidget(_label('Core Manager', 'CoreTitle', wrap=False), 1)
        self.count = QLabel()
        self.count.setObjectName('CoreCount')
        header.addWidget(self.count)
        self.refresh = _button('Check again', self.refresh_page)
        self.refresh.setIcon(nav_icon('Find'))
        header.addWidget(self.refresh)
        self.intro = _label('A core runs your games. Search by system to see which player you can use.')
        layout.addWidget(self.intro)
        filters = _row(layout)
        self.search = QLineEdit()
        self.search.setAccessibleName('Find a core or system')
        self.search.setMaxLength(128)
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText('Find a core or system…')
        filters.addWidget(self.search, 1)
        self.system_filter = QComboBox()
        self.system_filter.setAccessibleName('Filter by system')
        self.system_filter.addItem('All systems', '')
        systems = {row[2]: row[0] for rows in inventory.FAMILIES.values() for row in rows}
        self._listed_only = set(systems) - {c.platform for core in self._catalog for c in core.consoles}
        systems.update(DIRECT_PLATFORMS)
        for platform, name in sorted(systems.items(), key=lambda item: item[1].casefold()):
            self.system_filter.addItem(name, platform)
        self.system_filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.system_filter.setMinimumContentsLength(13)
        self.system_filter.setMaximumWidth(282)
        self.system_filter.view().setMinimumWidth(334)
        self.system_filter.setMaxVisibleItems(18)
        filters.addWidget(self.system_filter, 1)
        self.scope = QComboBox()
        self.scope.setAccessibleName('Filter cores')
        for label, value in (('All cores', 'all'), ('Managed Libretro', 'direct'),
                             ('Managed downloads', 'managed_downloads'),
                             ('Local builds to install', 'local'),
                             ('Installed for direct play', 'installed'), ('RetroArch files', 'retroarch'),
                             ('RetroArch downloads', 'downloads')):
            if value in ('retroarch', 'downloads') and not self._has_retroarch:
                continue
            self.scope.addItem(label, value)
        self.scope.setMinimumContentsLength(21)
        filters.addWidget(self.scope)

        body = _row(layout)
        self.list = QListWidget()
        self.list.setObjectName('CoreList')
        self.list.setAccessibleName('Cores')
        self.list.setItemDelegate(_CoreRow(self.list))
        self.list.setUniformItemSizes(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.setMinimumWidth(176)
        body.addWidget(self.list, 3)
        self.scroll = QScrollArea()
        self.scroll.setObjectName('CoreScroll')
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        body.addWidget(self.scroll, 6)
        layout.setStretchFactor(body, 1)
        content = QWidget()
        content.setMinimumWidth(0)
        content.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.scroll.setWidget(content)
        self._sections = right = QVBoxLayout(content)
        right.setContentsMargins(3, 0, 10, 0)
        right.setSpacing(12)
        self.name = _label('', 'CoreName')
        right.addWidget(self.name)
        self.feedback = _label('', 'CoreFeedback')
        self.feedback.hide()
        right.addWidget(self.feedback)
        self.direct_card, direct = _section(right, 'Play directly in RetroVault')
        self.system = QComboBox()
        self.system.setAccessibleName('Choose console for this core')
        direct.addWidget(self.system)
        self.build = _label()
        direct.addWidget(self.build)
        self.installation = _label('', 'CoreStrong')
        direct.addWidget(self.installation)
        self.validation = _label()
        direct.addWidget(self.validation)
        self.io = _row(direct)
        self.install = _button('Install local build', self._install, primary=True)
        self.choose_file = _button('Import local core…', self._import)
        self.download = _button('Download…', self._request)
        self.io.addWidget(self.install)
        self.io.addWidget(self.choose_file)
        self.io.addWidget(self.download)
        self.io.addStretch()
        self.mode = _label('', 'CoreStrong')
        direct.addWidget(self.mode)
        self.on_play = _button('Set up on first Play', lambda: self._switch_player(on_play=True), primary=True)
        self.on_play.setToolTip('Choose Managed Libretro. Play sets up the missing core once, then starts the game.')
        direct.addWidget(self.on_play)
        self.change = _button('Use Managed Libretro', self._switch_player, primary=True)
        direct.addWidget(self.change)
        self.note = _label()
        direct.addWidget(self.note)
        self.details = _button('Show build details', self._toggle_pin)
        direct.addWidget(self.details, 0, Qt.AlignmentFlag.AlignLeft)
        self.pin = _label('', 'CorePin')
        self.pin.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.pin.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse |
                                        Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.pin.hide()
        direct.addWidget(self.pin)
        self.source_button = _button('Managed core server…', self._source)
        self.source_button.setToolTip('Optional. Use a private HTTPS server for these exact verified builds.')
        self.source_button.hide()
        direct.addWidget(self.source_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.compat_card, compat = _section(right, 'Systems listed for this core')
        self.compatibility = _label()
        compat.addWidget(self.compatibility)
        self.restriction = _label()
        compat.addWidget(self.restriction)
        self.folder_card, folder = _section(right, 'RetroArch')
        self.ra_support = _label('', 'CoreStrong')
        folder.addWidget(self.ra_support)
        self.local = _label()
        folder.addWidget(self.local)
        self.get_ra = _button('Download for RetroArch…', self._get_retroarch, primary=True)
        self.get_ra.setToolTip('Ask before downloading one signed core. Keeps your player settings unchanged.')
        folder.addWidget(self.get_ra, 0, Qt.AlignmentFlag.AlignLeft)
        self.open_ra = _button('Show downloaded cores', self._show_downloads)
        folder.addWidget(self.open_ra, 0, Qt.AlignmentFlag.AlignLeft)
        self.see_retroarch = _button('Browse RetroArch Cores', lambda: self._navigate('RetroArch'))
        folder.addWidget(self.see_retroarch, 0, Qt.AlignmentFlag.AlignLeft)
        if not self._has_retroarch:
            self.folder_card.hide()
            self.folder_card.setEnabled(False)
        right.addStretch()
        self.search.textChanged.connect(self._filter)
        self.scope.currentIndexChanged.connect(self._filter)
        self.system_filter.currentIndexChanged.connect(self._filter)
        self.list.currentItemChanged.connect(self._selection)
        self.system.currentIndexChanged.connect(self._change_console)

    def cancel(self):
        self._scan.set()

    def _on_settings_change(self):
        if self.isVisible():
            self.refresh_page()

    def refresh_page(self):
        self.cancel()
        self.feedback.hide()
        self._scan = token = Event()
        self._checked = False
        self._config_error = ''
        try:
            self._config = self._settings.config_loader.load()
        except (OSError, ValueError) as error:
            self._config = {}
            self._config_error = str(error)
            self._say('Cannot read your settings. No changes saved. ' + str(error))
        self._settings.refresh_managed_libretro_status()
        self._direct = {}
        self._local = set()
        self._managed_downloads = set()
        for core in self._catalog:
            if not core.direct:
                continue
            route = route_key(core.direct[0], core.identifier)
            try:
                installed = self._session.managed_core_installed(route)
                self._direct[core.identifier] = (installed, '')
                if installed is not False:
                    continue
                if inventory.available_build(route):
                    self._local.add(core.identifier)
                    continue
            except (OSError, ValueError, RuntimeError) as error:
                self._direct[core.identifier] = (None, str(error))
                continue
            try:
                # Availability is a local hint. Play rechecks the actual choice.
                offer = on_demand.managed(route)
            except (OSError, ValueError, RuntimeError):
                # A source error must leave manual import available in the details.
                continue
            if offer and offer.url:
                self._managed_downloads.add(core.identifier)
        self._files = inventory.FolderScan({}, 'Checking the RetroArch folder…' if self._has_retroarch else '')
        tested = [(core.identifier, key) for core in self._catalog for key in core.direct
                  if inventory.verified_for_direct_play(route_key(key, core.identifier))]
        installed = sum(state is True for state, _ in self._direct.values())
        verified = len({core for core, _ in tested})
        platforms = len({key for _, key in tested})
        counts = [f'{installed} installed']
        if self._local:
            counts.append(f'{len(self._local)} ready to import')
        if self._managed_downloads:
            counts.append(f'{len(self._managed_downloads)} on demand')
        self.intro.setText(f'A core runs your games.  {verified} verified cores for {platforms} systems  ·  '
                           + '  ·  '.join(counts))
        self.intro.setToolTip('Counts cover all direct-play systems. Browsing never installs or downloads a core.')
        self._filter()
        if not self._has_retroarch:
            return
        directory = self._config.get('retroarch', {}).get('cores', {}).get('directory', '')
        executable = self._config.get('retroarch', {}).get('executable', '')
        emit = self._scanned.emit

        def inspect():
            try:
                result = inventory.player_files(directory, canceled=token.is_set, executable=executable)
                if not token.is_set():
                    emit(token, result)
            except (InterruptedError, RuntimeError):
                pass  # Canceled or window closed.

        Thread(target=inspect, daemon=True, name='RetroVault core folder').start()

    def _accept_files(self, token, result):
        if token is not self._scan or token.is_set():
            return
        self._files = result
        self._checked = True
        if self.scope.currentData() in ('retroarch', 'downloads'):
            self._filter()
        else:
            self._folder()

    def _matching(self, core):
        if self._platform:
            return tuple(c for c in core.consoles if c.platform == self._platform)
        return inventory.matching_systems(core, self._query)

    def _retroarch_systems(self, core):
        from services.library.media_formats import SYSTEMS
        systems = self._matching(core) or core.consoles
        disk_platforms = {s.platform for s in SYSTEMS.values()
                          if any(name == core.identifier for name, _ in s.players)}
        return [s.name for s in systems if (s.platform in disk_platforms or
                CoreResolver.selection(core.identifier, s.platform).status == 'selected')]

    def _filter(self):
        keep = self._active
        scope = self.scope.currentData()
        position = 2 if scope in ('retroarch', 'downloads') else 4
        if self._sections.indexOf(self.folder_card) != position:
            self._sections.removeWidget(self.folder_card)
            self._sections.insertWidget(position, self.folder_card)
        search = self.search.text()
        platform = self.system_filter.currentData()
        self._query_changed = (search, platform) != (self._query, self._platform)
        self._query = search
        self._platform = platform
        self.system_filter.setToolTip(self.system_filter.currentText())
        self.list.setUpdatesEnabled(False)
        with QSignalBlocker(self.list):
            self.list.clear()
            index = 0
            results = []
            for core in self._catalog:
                if not inventory.matches(core, search, platform=platform):
                    continue
                state, problem = self._direct.get(core.identifier, (None, ''))
                present = state is True
                systems = self._matching(core)
                direct = core.direct and (not systems or any(c.platform in core.direct for c in systems))
                local = core.identifier in self._local
                downloadable = core.identifier in self._managed_downloads
                if ((scope == 'direct' and not direct)
                        or (scope == 'downloads' and not core_download.supported(core.identifier))
                        or (scope == 'managed_downloads' and not (direct and downloadable))
                        or (scope == 'local' and not (local and direct))
                        or (scope == 'installed' and not (present and direct))
                        or (scope == 'retroarch' and not self._files.paths_for(core))):
                    continue
                choices = [c.platform for c in systems if c.platform in core.direct]
                preferred = [key for key in choices or core.direct
                             if selected_route(self._config, key) == route_key(key, core.identifier)]
                active = any(selected_backend(self._config, key, installed=self._has_retroarch) == DIRECT
                             for key in preferred)
                if scope == 'downloads':
                    if self._files.paths_for(core):
                        label, color = 'RetroArch file found', '#54e2b7'
                    elif self._retroarch_systems(core):
                        label, color = 'Download for Library', '#6bd8fc'
                    else:
                        label, color = 'Manual in RetroArch', '#bcabf6'
                elif not direct:
                    label, color = 'Catalog only', '#829ab5'
                elif problem:
                    label, color = 'Check local file', '#ffc796'
                elif state is None:
                    label, color = 'External manager', '#bcabf6'
                elif present:
                    label, color = 'Installed', '#54e2b7'
                elif local:
                    label, color = 'Local build available', '#6bd8fc'
                elif downloadable:
                    label, color = 'Download on first Play', '#6bd8fc'
                else:
                    label, color = 'Needs a build', '#f4c987'
                if active and direct:
                    label = 'Selected · ' + label
                exact = search.strip().casefold() in (core.name.casefold(), core.identifier.casefold())
                priority = (not exact, not direct, not active, not (choices and preferred), not present, not local)
                results.append((priority, core, label, color))
            # Prefer the player's existing choice on a fresh console search.
            # A rescan or scope change should keep the user's selection.
            for _, core, label, color in sorted(results, key=lambda row: row[0]):
                if core == keep and not self._query_changed:
                    index = self.list.count()
                item = QListWidgetItem(core.name + '\n' + label)
                item.setToolTip(core.name + '  ·  ' + core.identifier + '\n' + label)
                item.setData(Qt.ItemDataRole.UserRole, core.identifier)
                item.setData(Qt.ItemDataRole.UserRole + 1, color)
                self.list.addItem(item)
            if self.list.count():
                self.list.setCurrentRow(index)
        self.list.setUpdatesEnabled(True)
        self.count.setText(f'{self.list.count()} of {len(self._catalog)} cores')
        self._selection(self.list.currentItem())
        self._query_changed = False

    def _selection(self, item, old=None):
        core = self._by_id[item.data(Qt.ItemDataRole.UserRole)] if item else None
        previous = self.system.currentData() if core == self._active and not self._query_changed else None
        if self._active != core or self._query_changed:
            self._hide_pin()
            if not self._config_error:
                self.feedback.hide()
        self._active = core
        self.scroll.verticalScrollBar().setValue(0)
        matches = self._matching(core) if core else ()
        preferred = [item.platform for item in matches if item.platform in core.direct]
        self._show_direct = bool(core and core.direct and (not matches or preferred))
        self.direct_card.setVisible(self._show_direct)
        self.compat_card.setVisible(bool(core))
        self.folder_card.setVisible(self._has_retroarch and bool(core))
        if not core:
            unknown = self._platform in self._listed_only
            self.name.setText(self.system_filter.currentText() if unknown else 'No matches')
            if not self._config_error:
                message = self._files.problem if self.scope.currentData() == 'retroarch' else ''
                if self.scope.currentData() == 'managed_downloads':
                    message = 'No downloads match. Choose Managed Libretro to see installed cores and local files too.'
                if unknown:
                    message = 'This system is listed, but no compatible core is available in this catalog yet.'
                self._say(message or 'Try another name, or choose All systems and All cores.')
            return
        self.name.setText(core.name)
        self.compatibility.setText('  •  '.join(c.name for c in core.consoles) or 'No console association listed.')
        if core.direct and not self._show_direct:
            self.restriction.setText('Catalog only for this search. Direct play with this core is limited to ' +
                                     ', '.join(dict(DIRECT_PLATFORMS)[key] for key in core.direct) + '.')
        elif core.direct:
            self.restriction.setText('Direct play in RetroVault  ·  ' +
                                     ', '.join(dict(DIRECT_PLATFORMS)[key] for key in core.direct))
        else:
            self.restriction.setText('Catalog only. This core has no verified Managed Libretro route.')
        self._folder()
        with QSignalBlocker(self.system):
            self.system.clear()
            names = dict(DIRECT_PLATFORMS)
            choices = preferred if self._platform else core.direct
            for platform in choices if self._show_direct else ():
                self.system.addItem(names[platform], platform)
            if previous and previous in choices:
                self.system.setCurrentIndex(self.system.findData(previous))
            elif preferred:
                self.system.setCurrentIndex(self.system.findData(preferred[0]))
        if self._show_direct:
            self._console()

    def _folder(self):
        if not self._has_retroarch or not self._active:
            return
        paths = self._files.paths_for(self._active)
        systems = self._retroarch_systems(self._active)
        self.ra_support.setText('Library launches with RetroArch  ·  ' + ', '.join(systems) if systems else
                                'Manual use in RetroArch only. Choose Load Core there to open this file.')
        available = core_download.supported(self._active.identifier)
        self.get_ra.setVisible(self._checked and available and not paths and not self._config_error)
        self.open_ra.setVisible(any(path.parent == core_download.directory() for path in paths))
        if not paths:
            message = self._files.problem or 'No matching file in the configured RetroArch folder.'
            if self._checked and available:
                message += ' You can request a Linux build for RetroArch. A valid signature is required.'
            elif self._checked:
                message += ' No supported download for this computer.'
        elif len(paths) == 1 and paths[0].parent == core_download.directory():
            message = 'Stored for RetroArch. RetroVault checks the signature before play.'
        elif len(paths) == 1:
            message = 'Found ' + paths[0].name + ' in your RetroArch folder. This is a separate copy.'
        else:
            message = f'{len(paths)} matching files. Choose a folder with just one copy in Settings.'
        self.local.setToolTip('\n'.join(map(str, paths)))
        self.local.setText(message)

    def _show_downloads(self):
        if not self._has_retroarch:
            return
        path = core_download.directory()
        if not path.is_dir() or path.is_symlink() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self._say('Your RetroArch downloads folder is ' + str(path))

    def _get_retroarch(self):
        selected = self._active
        if not self._has_retroarch or not selected or self.get_ra.isHidden():
            return
        offer = on_demand.retroarch(selected.identifier)
        if offer is None:
            return

        def check():
            if selected != self._active or self.get_ra.isHidden():
                raise ValueError('Your selection changed. Check again.')
            config = self._settings.config_loader.load()
            if not retroarch_installed(config):
                raise ValueError('The selected player is no longer installed.')
            current = CoreResolver(config)
            resolved = current.resolve(selected.identifier)
            # The guarded writer checks both before and after publication.
            if resolved.path == str(core_download.directory() / offer.filename):
                return
            if resolved.status != 'missing':
                raise ValueError(resolved.message or 'This core is already present.')

        try:
            check()
            if core_download.installed(selected.identifier):
                raise ValueError('This core is already installed.')
            if not request_core(self, offer, self._session, check, play=False):
                return
            message = f'{offer.name} is installed for RetroArch. Your player settings are unchanged.'
        except (OSError, RuntimeError, ValueError) as error:
            message = 'Could not confirm installation. ' + str(error)
        self.refresh_page()
        self._say(message)

    def _source(self):
        try:
            snapshot = file_guard.Snapshot(on_demand.source_file())
            current = (snapshot.data or b'').decode('ascii').strip()
            use_private = current == '@private' or snapshot.data is None
            address = ''
            other = True
            if (core_source.access_home() / 'connection.json').is_file():
                items = ['My private source on this computer', 'Another HTTPS server', 'Local files only']
                selected, ok = QInputDialog.getItem(
                    self, 'Managed core server',
                    'Where should RetroVault look if a core is missing?\nPlay downloads and verifies it automatically.',
                    items, 0 if use_private else 1 if current else 2, False)
                if not ok:
                    return
                other = selected == items[1]
                if selected == items[0]:
                    address = None
            if other:
                address, ok = QInputDialog.getText(
                    self, 'Managed core server',
                    'Optional HTTPS address for verified builds.\nLeave blank to use local files only.\n'
                    'Play downloads and verifies a missing core automatically.', text='' if use_private else current)
                if not ok:
                    return
            on_demand.set_source(snapshot, address)
            self.refresh_page()
            self._say('Core source saved. No files downloaded.')
        except (OSError, ValueError) as error:
            self._say('Could not save the core source. ' + str(error))

    def _toggle_pin(self):
        if self.pin.isHidden():
            self.pin.show()
            self.source_button.show()
            self.details.setText('Hide build details')
        else:
            self._hide_pin()

    def _hide_pin(self):
        self.pin.hide()
        self.source_button.hide()
        self.details.setText('Show build details')

    def _change_console(self):
        if not self._config_error:
            self.feedback.hide()
        self._console()

    def _console(self):
        platform = self.system.currentData()
        core = self._active
        if not self._show_direct or not core or platform not in core.direct:
            return
        self._hide_pin()
        self.change.setEnabled(False)
        self.install.hide()
        self.on_play.hide()
        self.choose_file.hide()
        self.download.hide()
        self._current_backend = None
        self.pin.clear()
        self.mode.clear()
        self.build.clear()
        self.note.clear()
        self.validation.clear()
        self.details.hide()
        self.change.hide()
        installed, problem = self._direct[core.identifier]
        try:
            route = route_key(platform, core.identifier)
            pin = desktop_catalog.entry(route)
            profile = profile_for_route(route)
            verified = inventory.verified_for_direct_play(route)
            local = installed is False and not problem and inventory.available_build(route)
            self._current_backend = selected_backend(self._config, platform)
            self._current_route = selected_route(self._config, platform)
            ready, detail = self._session.managed_libretro_status(route)
            offered = (route == selected_route(self._settings.config, platform)
                       and self._session.managed_libretro_can_request(route))
        except (OSError, ValueError, RuntimeError) as error:
            self.installation.setText('Build unavailable. ' + str(error))
            return
        self.details.show()
        self.pin.setText(f'{pin.artifact.filename}\n{pin.artifact.size:,} bytes\n'
                         f'SHA-256\n{pin.artifact.sha256}\nSource revision\n{pin.source_commit}')
        formats = ', '.join(sorted(profile.content_suffixes))
        sharing = f'  ·  One installation for {len(core.direct)} systems' if len(core.direct) > 1 else ''
        hint = _format_hint(profile)
        self.build.setText(f'Game files  ·  {formats} or .7z{sharing}' + ('\n' + hint if hint else ''))
        self.build.setToolTip('Choose one supported game file, loose or inside a .7z archive. '
                              'The game itself must fit within 16 MiB. Some systems have a lower limit.')
        if problem:
            status = 'Check local file  ·  ' + problem
        elif installed is None:
            status = 'External manager  ·  ' + availability_message(detail)
        elif installed:
            status = 'Installed  ·  ' + (('Ready to play' if verified else 'Awaiting gameplay checks')
                                        if ready else availability_message(detail))
        elif local:
            status = 'Not installed  ·  Local build found. RetroVault will check it before installation.'
        else:
            status = 'Core needed  ·  Import the verified build to play directly.'
        self.installation.setText(status)
        if installed is None:
            checked = 'This service manages its own build.'
        elif not verified:
            checked = 'Desktop gameplay checks pending for this console.'
        elif inventory.verified_in_game_save(route):
            checked = 'Play tested  ·  In-game saves and save states restored.'
        else:
            checked = 'Play tested  ·  Save states restored. In-game saves unverified.'
        self.validation.setText(checked)
        self.validation.setToolTip(
            'We checked video, sound and controls with a test game. Each game can have different '
            'requirements. In-game saves use the game’s own save option. Save states use F5 and F8.'
            if verified and installed is not None else '')
        self.install.setVisible(bool(local))
        self.install.setToolTip(f'Check and install {core.name} from this computer. '
                                'No download. Your current player and saves stay unchanged.')
        self.choose_file.setText('Choose file…' if local else 'Import local core…')
        self.choose_file.setVisible(installed is False and not problem)
        self.choose_file.setToolTip('Choose ' + pin.artifact.filename + '. Only the exact build is accepted.')
        self.download.setVisible(offered is True and not ready and not local)
        managed = self._current_backend == DIRECT
        selected = managed and self._current_route == route
        label = self.system.currentText()
        alternative = alternate_backend(self._config, platform, installed=self._has_retroarch)
        other = 'Snes9x standalone' if alternative == SNES9X else 'RetroArch'
        current = inventory.display_name(profile_for_route(self._current_route)) if managed else other
        self.mode.setText(f'{label} now uses {current}' + (' · Managed Libretro' if managed else ''))
        self.change.setText(f'Use {other}' if selected else
                            f'Use {core.name}' if managed else 'Use Managed Libretro')
        can_change = not selected or alternative != UNAVAILABLE
        self.change.setEnabled(can_change and not self._config_error and (selected or
                               (ready and verified and installed is not False and not problem)))
        self.change.setVisible(can_change)
        if installed is False and verified and not problem and not self._config_error:
            try:
                offer = on_demand.managed(route)
            except (ValueError, OSError) as error:
                self.installation.setText('Check the managed core server. ' + str(error))
                offer = None
            if offer and (offer.local or offer.url):
                action = ('install the local build' if offer.local else
                          'download from your private source' if offer.connection else 'download the verified build')
                self.installation.setText(f'Not installed  ·  Play will {action}, then start the game.')
                self.on_play.setVisible(not selected)
                self.change.setVisible(selected and can_change)
                self.on_play.setText('Set up ' + core.name + ' on first Play')
        self.note.setText('Each system has its own player. Switching cores keeps their saves separate.')

    def _say(self, text):
        self.feedback.setText(text)
        self.feedback.show()

    def _install(self):
        platform = self.system.currentData()
        if not self._active or platform not in self._active.direct or self.install.isHidden():
            return
        try:
            path = inventory.available_build(route_key(platform, self._active.identifier))
        except (OSError, ValueError, RuntimeError):
            path = None
        if path is None:
            self.refresh_page()
            self._say('Local build unavailable. Choose a verified file or check again.')
            return
        self._install_from(platform, path)

    def _import(self):
        platform = self.system.currentData()
        if not self._active or platform not in self._active.direct or self.choose_file.isHidden():
            return
        selected = self._active
        file, _ = QFileDialog.getOpenFileName(self, 'Import verified local core', '', 'Libretro cores (*.so)')
        if (not file or selected != self._active or platform != self.system.currentData()
                or self.choose_file.isHidden()):
            return
        self._install_from(platform, Path(file))

    def _install_from(self, platform, path):
        try:
            self._session.import_managed_core(route_key(platform, self._active.identifier), path)
            message = 'Core installed. Choose a system to turn on direct play.'
            if self.scope.currentData() == 'local':
                with QSignalBlocker(self.scope):
                    self.scope.setCurrentIndex(self.scope.findData('direct'))
        except (OSError, ValueError, RuntimeError) as error:
            message = 'Could not confirm installation. ' + str(error)
        self.refresh_page()
        self._say(message)

    def _request(self):
        platform = self.system.currentData()
        if self._active and platform in self._active.direct and not self.download.isHidden():
            if selected_route(self._settings.config, platform) != route_key(platform, self._active.identifier):
                self._say('The selected core changed. Check availability again.')
                return
            self._settings.core_download_buttons[platform].click()
            result = self._settings.direct_status.text()
            self.refresh_page()
            self._say(result)

    def choose_for_play(self, parent, platform, route, config, check):
        """One explicit player choice where there is no RetroArch Library route."""
        system = dict(DIRECT_PLATFORMS)[platform]
        name = inventory.display_name(profile_for_route(route))
        installed = self._session.managed_core_installed(route)
        if installed is None or not inventory.verified_for_direct_play(route):
            raise ValueError('Check this player in Core Manager before starting.')
        if installed:
            choice = QMessageBox.question(
                parent, 'Choose a player', f'Play with {name} and use Managed Libretro for {system}?\n\n'
                'This changes only this system. Your existing saves stay in place.',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel)
            if choice != QMessageBox.StandardButton.Yes:
                return False
        else:
            offer = on_demand.managed(route)
            if not offer or not request_core(parent, offer, self._session, check, select_for=system):
                return False
        check()
        ready, detail = self._session.managed_libretro_status(route)
        if ready is not True or self._session.managed_core_installed(route) is not True:
            raise ValueError(availability_message(detail))
        selected = managed_platforms(config)
        selected.append(platform)
        settings = self._settings
        result = settings.settings_service.save_direct_libretro(selected, expected_config=config)
        settings.apply_player_selection(result.config, changed=platform)
        settings.refresh_managed_libretro_status()
        settings.managed_backend_changed.emit()
        return True

    def _switch_player(self, *, on_play=False):
        platform = self.system.currentData()
        if (not self._show_direct or not self._active or platform not in self._active.direct
                or (self.on_play.isHidden() if on_play else not self.change.isEnabled())):
            return
        settings = self._settings
        try:
            current = settings.config_loader.load()
            selected = managed_platforms(current)
            route = route_key(platform, self._active.identifier)
            if (self._has_retroarch != retroarch_installed(current)
                    or self._current_backend != selected_backend(current, platform)
                    or self._current_route != selected_route(current, platform)):
                raise ValueError('Your player changed. Check again before switching.')
            enabled = platform not in selected or self._current_route != route
            choices = None
            if on_play:
                offer = on_demand.managed(route)
                if (not enabled or not offer or not (offer.local or offer.url)
                        or self._session.managed_core_installed(route) is not False):
                    raise ValueError('The available core changed. Check again before switching.')
            if enabled:
                if (not inventory.verified_for_direct_play(route)
                        or (not on_play and self._session.managed_libretro_status(route)[0] is not True)):
                    raise ValueError('Check the core before enabling direct play.')
                if self._current_route != route:
                    choices = {platform: self._active.identifier}
                if platform not in selected:
                    selected.append(platform)
            else:
                if alternate_backend(current, platform) == UNAVAILABLE:
                    raise ValueError('There is no other player installed for this system.')
                selected.remove(platform)
            result = settings.settings_service.save_direct_libretro(
                selected, expected_config=current, core_choices=choices)
        except (OSError, ValueError, RuntimeError) as error:
            self._say('Could not change the player. ' + str(error))
            return
        settings.apply_player_selection(result.config, changed=platform)
        settings.managed_backend_changed.emit()
        self._say('Saved for the next launch.' if not result.refresh_error else
                  'The choice was saved. Check settings again. ' + result.refresh_error)

