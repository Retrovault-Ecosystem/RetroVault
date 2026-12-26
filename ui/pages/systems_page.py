from services.library.library_service import LibraryService
from ui.widgets.play_setup import SetupNotice
from ui.widgets.system_browser import KEY, KINDS, SystemBrowser
from PyQt6.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QComboBox,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QSizePolicy,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from services.rvdb import (
    RVDBError,
    RVDBService,
)


class SystemsPage(QWidget):
    """Browse Library connections and, when supplied, the offline RetroArch menu."""

    add_games_requested = pyqtSignal()

    library_requested = pyqtSignal(str)
    library_favorites_requested = pyqtSignal(str)
    library_recent_requested = pyqtSignal(str)
    library_collections_requested = pyqtSignal(str)

    EMPTY = "Not currently recorded"

    def __init__(
        self,
        service: RVDBService | None = None,
        games_provider=None,
        recent_provider=None,
        *,
        families=None,
        has_retroarch=True,
    ):
        super().__init__()

        self.service = service
        self.has_retroarch = has_retroarch
        self.families = families
        self._local_platforms = {}
        self._library_ids = set()
        self.games_provider = games_provider
        self.recent_provider = recent_provider

        self.title_label = QLabel("Systems")
        self.subtitle_label = QLabel(
            "Platform knowledge from RVDB"
        )
        self.subtitle_label.setObjectName(
            "SystemsSubtitle"
        )
        self.title_label.setObjectName(
            "SystemsTitle"
        )
        self.count_label = QLabel()

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(
            "Search systems..."
        )
        self.search_input.setObjectName(
            "SystemsSearch"
        )
        self.count_label.setObjectName(
            "SystemsCount"
        )

        self.category_filter = QComboBox()
        self.category_filter.addItem(
            "All Categories"
        )

        self.system_list = SystemBrowser() if families else QListWidget()

        self._platforms = []

        self.name_label = QLabel(
            "Select a system"
        )
        self.name_label.setObjectName(
            "SystemsPlatformName"
        )
        self.system_list.setObjectName(
            "SystemsList"
        )
        self.id_label = QLabel()

        self.category_value = QLabel("—")
        self.category_value.setObjectName(
            "SystemsFieldValue"
        )
        self.manufacturer_value = QLabel("—")
        self.manufacturer_value.setObjectName(
            "SystemsFieldValue"
        )
        self.release_year_value = QLabel("—")
        self.release_year_value.setObjectName(
            "SystemsFieldValue"
        )
        self.generation_value = QLabel("—")
        self.generation_value.setObjectName(
            "SystemsFieldValue"
        )
        self.media_value = QLabel("—")
        self.media_value.setObjectName(
            "SystemsFieldValue"
        )
        self.extensions_value = QLabel("—")
        self.extensions_value.setObjectName(
            "SystemsFieldValue"
        )
        self.aliases_value = QLabel("—")
        self.aliases_value.setObjectName(
            "SystemsFieldValue"
        )
        self.retroarch_value = QLabel("—")
        self.retroarch_value.setObjectName(
            "SystemsFieldValue"
        )

        self.cores_value = QLabel("—")
        self.cores_value.setObjectName(
            "SystemsFieldValue"
        )
        self.emulators_value = QLabel("—")
        self.emulators_value.setObjectName(
            "SystemsFieldValue"
        )
        self.frontends_value = QLabel("—")
        self.frontends_value.setObjectName(
            "SystemsFieldValue"
        )

        self.library_games_value = QLabel("—")
        self.library_games_value.setObjectName(
            "SystemsMetricValue"
        )
        self.library_favorites_value = QLabel("—")
        self.library_favorites_value.setObjectName(
            "SystemsMetricValue"
        )
        self.library_recent_value = QLabel("—")
        self.library_recent_value.setObjectName(
            "SystemsMetricValue"
        )
        self.library_collections_value = QLabel("—")
        self.library_collections_value.setObjectName(
            "SystemsMetricValue"
        )

        self.view_library_button = QPushButton(
            "View Games in Library"
        )
        self.view_library_button.setObjectName(
            "SystemsPrimaryAction"
        )
        self.id_label.setObjectName(
            "SystemsPlatformId"
        )
        self.view_library_button.setEnabled(
            False
        )

        self.view_favorites_button = QPushButton(
            "View Favorites in Library"
        )
        self.view_favorites_button.setObjectName(
            "SystemsSecondaryAction"
        )
        self.view_favorites_button.setEnabled(
            False
        )

        self.view_recent_button = QPushButton(
            "View Recently Played in Library"
        )
        self.view_recent_button.setObjectName(
            "SystemsSecondaryAction"
        )
        self.view_recent_button.setEnabled(
            False
        )

        self.view_collections_button = QPushButton(
            "View Collections with Games"
        )
        self.view_collections_button.setObjectName(
            "SystemsSecondaryAction"
        )
        self.view_collections_button.setEnabled(
            False
        )

        self.status_label = QLabel()

        self._build_ui()
        self._connect_signals()
        self._load_systems()

    def _build_ui(self) -> None:
        main = QVBoxLayout(self)
        main.setContentsMargins(20, 16, 20, 12)
        main.setSpacing(10)
        title = QHBoxLayout()
        title.addWidget(self.title_label)
        title.addStretch()
        title.addWidget(self.count_label)
        main.addLayout(title)
        if self.families:
            self.subtitle_label.setText('Choose a family to see its systems, or type a name to find one.')
            self.search_input.setPlaceholderText('Find a system, like NES or Atari 7800')
        self.subtitle_label.setWordWrap(True)
        main.addWidget(self.subtitle_label)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setAccessibleName('Find a system')
        self.category_filter.setAccessibleName('Show systems')
        self.category_filter.setMinimumHeight(36)
        filters = QHBoxLayout()
        filters.addWidget(self.search_input, 1)
        filters.addWidget(self.category_filter)
        self.reset_filter = QPushButton('Clear')
        self.reset_filter.setAccessibleName('Show all systems')
        self.reset_filter.setObjectName('SystemsSecondaryAction')
        self.reset_filter.clicked.connect(self._reset)
        filters.addWidget(self.reset_filter)
        main.addLayout(filters)

        content = QHBoxLayout()
        content.setSpacing(14)
        self.system_list.setMinimumWidth(206)
        content.addWidget(self.system_list, 2)
        frame = QFrame()
        frame.setObjectName('SystemsDetailsPanel')
        details = QVBoxLayout(frame)
        details.setContentsMargins(16, 16, 16, 16)
        details.setSpacing(10)
        for label in (self.name_label, self.id_label):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            details.addWidget(label)
        self.setup_notice = SetupNotice()
        details.addWidget(self.setup_notice)

        self.shortcuts = QWidget()
        self.shortcuts.setObjectName('SystemContent')
        jumps = QVBoxLayout(self.shortcuts)
        jumps.setContentsMargins(0, 6, 0, 0)
        self.shortcuts_title = self._section_label('Popular systems')
        jumps.addWidget(self.shortcuts_title)
        self.jumps = []
        for _ in range(4):
            button = QPushButton()
            button.setObjectName('SystemShortcut')
            button.clicked.connect(lambda checked=False, b=button: self._jump(b.property('system')))
            jumps.addWidget(button)
            self.jumps.append(button)
        self.shortcuts.hide()
        details.addWidget(self.shortcuts)

        self.library_panel = QWidget()
        self.library_panel.setObjectName('SystemContent')
        actions = QVBoxLayout(self.library_panel)
        actions.setContentsMargins(0, 2, 0, 4)
        self.metrics = (
            ('View games', self.library_games_value, self.view_library_button),
            ('Favorites', self.library_favorites_value, self.view_favorites_button),
            ('Recently played', self.library_recent_value, self.view_recent_button),
            ('Collections', self.library_collections_value, self.view_collections_button),
        )
        for name, value, button in self.metrics:
            value.setParent(self.library_panel)
            value.hide()
            button.setText(name)
            actions.addWidget(button)
        details.addWidget(self.library_panel)
        self.studio_button = QPushButton('Edit media…')
        self.studio_button.setToolTip('Set pictures, video folders and screen effects for this system in Media Studio.')
        self.studio_button.hide()
        details.addWidget(self.studio_button)
        self.add_games = QPushButton('Add games from a folder…')
        self.add_games.setObjectName('SystemsPrimaryAction')
        self.add_games.setToolTip('Choose a folder to scan. Your files stay where they are.')
        self.add_games.clicked.connect(self.add_games_requested)
        self.add_games.hide()
        details.addWidget(self.add_games)

        self.more = QPushButton('Show system details')
        self.more.setObjectName('SystemsSecondaryAction')
        self.more.setCheckable(True)
        details.addWidget(self.more)
        self.reference = QWidget()
        self.reference.setObjectName('SystemContent')
        fields = QVBoxLayout(self.reference)
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setSpacing(6)
        self.field_labels = {}
        for name, value in (
            ('Type', self.category_value), ('Made by', self.manufacturer_value),
            ('First released', self.release_year_value), ('Generation', self.generation_value),
            ('Game media', self.media_value), ('File types', self.extensions_value),
            ('Also called', self.aliases_value), ('RetroArch support', self.retroarch_value),
            ('Cores in RetroVault’s catalog', self.cores_value),
            ('Other emulators', self.emulators_value), ('Launchers', self.frontends_value),
        ):
            if value is self.retroarch_value and not self.has_retroarch:
                continue
            title = self._relationship_label(name)
            self.field_labels[value] = title
            title.setWordWrap(True)
            value.setWordWrap(True)
            value.setTextFormat(Qt.TextFormat.PlainText)
            value.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            fields.addWidget(title)
            fields.addWidget(value)
        self.module_title = self._section_label('Cores listed by Libretro')
        self.modules = QLabel()
        for label in (self.module_title, self.modules):
            label.setWordWrap(True)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            fields.addWidget(label)
            label.hide()
        self.modules.setObjectName('SystemsFieldValue')
        self.more.toggled.connect(self._details_visible)
        self._details_visible(not self.families)
        self.more.setVisible(bool(self.families))
        details.addWidget(self.reference)
        details.addStretch()
        scroll = self.system_details_scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(frame)
        content.addWidget(scroll, 3)
        main.addLayout(content, 1)
        self.status_label.setObjectName('SystemsStatus')
        self.status_label.setWordWrap(True)
        main.addWidget(self.status_label)

    def _details_visible(self, visible):
        self.reference.setVisible(visible)
        self.more.setText('Hide system details' if visible else 'Show system details')

    def _reset(self):
        with QSignalBlocker(self.category_filter), QSignalBlocker(self.search_input):
            self.category_filter.setCurrentIndex(0)
            self.search_input.clear()
        self._apply_filters()
        self.search_input.setFocus()

    def _jump(self, key):
        self._reset()
        item = self.system_list.rows[key]
        if item.isHidden():
            family = self.system_list.entries[key].family
            self.system_list.toggle(self.system_list.headers[family])
        self.system_list.setCurrentItem(item)
        self.system_list.scrollToItem(item)
        self.system_list.setFocus()

    @staticmethod
    def _section_label(
        text: str,
    ) -> QLabel:
        label = QLabel(text)
        label.setObjectName(
            "SystemsSectionTitle"
        )

        return label

    @staticmethod
    def _relationship_label(
        text: str,
    ) -> QLabel:
        label = QLabel(text)
        label.setObjectName(
            "SystemsFieldLabel"
        )

        return label

    def _connect_signals(self) -> None:
        self.system_list.currentItemChanged.connect(
            self._system_selected
        )

        self.search_input.textChanged.connect(
            self._apply_filters
        )

        self.category_filter.currentTextChanged.connect(
            self._apply_filters
        )

        self.view_library_button.clicked.connect(
            self._request_library
        )

        self.view_favorites_button.clicked.connect(
            self._request_library_favorites
        )

        self.view_recent_button.clicked.connect(
            self._request_library_recent
        )

        self.view_collections_button.clicked.connect(
            self._request_library_collections
        )

    def _load_systems(self) -> None:
        if self.families:
            if self.service is not None:
                self._local_platforms = {p.id: p for p in self.service.platforms()}
            self.system_list.populate(self.families, self._local_platforms)
            self.system_list.selection_updated.connect(
                lambda: self._system_selected(self.system_list.currentItem(), None))
            with QSignalBlocker(self.category_filter):
                self.category_filter.clear()
                self.category_filter.addItem('All systems')
                self.category_filter.addItem('In my Library', 'local')
                for kind, title in KINDS.items():
                    self.category_filter.addItem(title, kind)
            self.refresh_page()
            return
        self.system_list.clear()
        self.category_filter.clear()
        self.category_filter.addItem(
            "All Categories"
        )
        self._platforms = []

        if self.service is None:
            self.count_label.setText(
                "RVDB unavailable"
            )
            self.status_label.setText(
                "No RVDB service was supplied."
            )
            return

        platforms = list(
            self.service.platforms()
        )

        self._platforms = platforms

        categories = set()

        for platform in platforms:
            values = platform.categories

            for value in values:
                if value not in (
                    None,
                    "",
                ):
                    categories.add(
                        str(value)
                    )

        for category in sorted(
            categories,
            key=str.casefold,
        ):
            self.category_filter.addItem(
                category
            )

        self.status_label.setText(
            "RVDB bundle loaded successfully."
        )

        self._apply_filters()

    def _apply_filters(self) -> None:
        self.reset_filter.setEnabled(
            bool(self.search_input.text()) or self.category_filter.currentIndex() > 0)
        if self.families:
            visible = self.system_list.filter_rows(
                self.search_input.text(), self.category_filter.currentData(), self._library_ids)
            total = len(self.system_list.entries)
            count = f'{visible} of {total}' if visible != total else str(total)
            self.count_label.setText(f'{count} entries')
            return
        if self.service is None:
            return

        search_text = (
            self.search_input.text()
            .strip()
            .casefold()
        )

        selected_category = (
            self.category_filter
            .currentText()
        )

        selected_id = None
        current = self.system_list.currentItem()

        if current is not None:
            selected_id = current.data(
                Qt.ItemDataRole.UserRole
            )

        matches = []

        for platform in self._platforms:
            name = platform.name

            entity_id = platform.id

            aliases = (
                platform.aliases
                or []
            )

            if isinstance(aliases, str):
                aliases = [aliases]

            searchable = [
                name,
                entity_id,
                *[
                    str(alias)
                    for alias in aliases
                ],
            ]

            if (
                search_text
                and not any(
                    search_text
                    in value.casefold()
                    for value in searchable
                )
            ):
                continue

            categories = (
                platform.categories
                or []
            )

            if isinstance(
                categories,
                str,
            ):
                categories = [
                    categories
                ]

            if (
                selected_category
                != "All Categories"
                and selected_category
                not in categories
            ):
                continue

            matches.append(
                platform
            )

        self.system_list.clear()

        selected_row = None

        for row, platform in enumerate(
            matches
        ):
            item = QListWidgetItem(
                platform.name
            )

            item.setData(
                Qt.ItemDataRole.UserRole,
                platform.id,
            )

            self.system_list.addItem(
                item
            )

            if (
                platform.id
                == selected_id
            ):
                selected_row = row

        total = len(
            self._platforms
        )
        visible = len(matches)

        if (
            not search_text
            and selected_category
            == "All Categories"
        ):
            self.count_label.setText(
                f"{total} platforms"
            )
        else:
            self.count_label.setText(
                f"{visible} of {total} platforms"
            )

        if matches:
            self.system_list.setCurrentRow(
                selected_row
                if selected_row is not None
                else 0
            )
        else:
            self._clear_details()

    def _system_selected(
        self,
        current: QListWidgetItem | None,
        previous: QListWidgetItem | None,
    ) -> None:
        del previous
        self.studio_button.hide()
        if self.families:
            self.system_details_scroll.verticalScrollBar().setValue(0)
            self._clear_details()
            self.more.setChecked(False)
            self.more.hide()
            self.add_games.hide()
            self.library_panel.hide()
            self.shortcuts.hide()
            self.status_label.setText('Browsing here won’t download anything or change how games play.')
            entry = self.system_list.entries.get(current.data(KEY)) if current else None
            if not entry:
                self._overview()
                return
            self._show_entry(entry)
            if entry.key not in self._local_platforms:
                return

        if current is None:
            self._clear_details()
            return

        if self.service is None:
            self._clear_details()
            return

        platform_id = current.data(
            Qt.ItemDataRole.UserRole
        )

        try:
            view = self.service.platform_view(
                platform_id
            )
        except RVDBError as exc:
            self._clear_details()
            self.status_label.setText(
                str(exc)
            )
            return

        platform = view.platform

        self.system_details_scroll.verticalScrollBar().setValue(0)
        self.name_label.setText(
            platform.name
        )
        self.id_label.setText(
            platform.id
        )

        self.category_value.setText(
            self._display_values(
                platform.categories
            )
        )

        self.manufacturer_value.setText(
            self._entity_names(
                platform.manufacturers
            )
        )

        self.release_year_value.setText(
            self._display_scalar(
                platform.release_year
            )
        )

        self.generation_value.setText(
            self._display_scalar(
                platform.generation
            )
        )

        self.media_value.setText(
            self._display_values(
                platform.media
            )
        )

        self.extensions_value.setText(
            self._display_extensions(
                platform.extensions
            )
        )

        self.aliases_value.setText(
            self._display_values(
                platform.aliases
            )
        )

        self.retroarch_value.setText(
            self._display_boolean(
                platform.retroarch_supported
            )
        )

        self.cores_value.setText(
            self._entity_names(
                view.cores
            )
        )
        self.emulators_value.setText(
            self._entity_names(
                view.emulators
            )
        )
        self.frontends_value.setText(
            self._entity_names(
                view.frontends
            )
        )

        self._show_library_counts(
            platform.id
        )

        if self.families:
            self._finish_entry()
            return
        self.status_label.setText(
            "Showing live data from the "
            "local RVDB data bundle."
        )

    def _overview(self):
        self._details_visible(False)
        self.shortcuts.hide()
        self.add_games.hide()
        if not any(self.system_list.members.values()):
            self.name_label.setText('No systems found')
            if not self.search_input.text() and self.category_filter.currentData() == 'local':
                self.id_label.setText('Choose a folder of game files to get started.')
                self.add_games.setVisible(bool(self._local_platforms))
            else:
                self.id_label.setText('Try a shorter name, or choose Clear to see all systems.')
            return
        self.shortcuts.show()
        self.name_label.setText('Which system?')
        self.id_label.setText('Pick a shortcut below or open a family on the left.')
        local = self._library_ids & self.system_list.entries.keys()
        if local:
            self.shortcuts_title.setText('In your Library')
            keys = sorted(local, key=lambda key: self.system_list.entries[key].name)
        else:
            self.shortcuts_title.setText('Popular systems')
            keys = ['platform.' + suffix for suffix in (
                'nintendo.nes', 'nintendo.snes', 'sega.genesis', 'atari.7800')]
            self.add_games.setVisible(bool(self._local_platforms))
        for i, button in enumerate(self.jumps):
            entry = self.system_list.entries.get(keys[i]) if i < len(keys) else None
            button.setVisible(bool(entry))
            if entry:
                button.setText(entry.name.replace('&', '&&') + '   ›')
                button.setProperty('system', entry.key)

    def _show_entry(self, entry):
        self.modules.setText(', '.join(entry.core_names))
        self.module_title.setVisible(bool(entry.cores))
        self.modules.setVisible(bool(entry.cores))
        if entry.key in self._local_platforms:
            return
        self.name_label.setText(entry.name)
        if self._local_platforms:
            reason = 'You can look up this system here. RetroVault can’t start its games yet.'
        else:
            reason = 'The local system list is unavailable. You can still browse this guide.'
        self.id_label.setText(reason)
        self.category_value.setText(KINDS.get(entry.kind, 'Other'))
        if entry.collections:
            self.aliases_value.setText(' · '.join(entry.collections))
        if not entry.cores:
            self.retroarch_value.setText('No matching core is listed in the offline guide.')
        self._finish_entry()
        self.more.hide()
        self._details_visible(True)

    def _finish_entry(self):
        for value, title in self.field_labels.items():
            shown = value.text() not in ('', '—', self.EMPTY)
            title.setVisible(shown)
            value.setVisible(shown)
        self.status_label.setText('A core is a plug-in that plays games. The core list includes ones you may need to install.')

    def _platform_key(self):
        item = self.system_list.currentItem()
        key = item.data(KEY) if item else None
        return key if not self.families or key in self._local_platforms else None

    def _open_library(self, signal):
        key = self._platform_key()
        if key:
            signal.emit(str(key))

    def _request_library(self):
        self._open_library(self.library_requested)

    def _request_library_favorites(self):
        self._open_library(self.library_favorites_requested)

    def _request_library_recent(self):
        self._open_library(self.library_recent_requested)

    def _request_library_collections(self):
        self._open_library(self.library_collections_requested)

    def refresh_page(self) -> None:
        if self.families:
            games = self.games_provider() if self.games_provider else ()
            self._library_ids = {g.rvdb_platform_id for g in games if getattr(g, 'rvdb_platform_id', '')}
            if self.category_filter.currentData() == 'local' or not self.system_list.currentItem():
                self._apply_filters()
                return
            if not self.system_list.currentItem().data(KEY):
                self._overview()
                return
        platform_id = self._platform_key()
        if platform_id:
            self._show_library_counts(str(platform_id))

    def _show_library_counts(self, platform_id: str) -> None:
        provider = getattr(self, 'statistics_provider', None)
        if provider is not None:
            stats = provider(platform_id)
        else:
            stats = LibraryService.query_platform_statistics(
                platform_id, games_provider=self.games_provider,
                recent_provider=self.recent_provider,
                collection_names_provider=getattr(self, 'collection_names_provider', None),
                collection_games_provider=getattr(self, 'collection_games_provider', None))
        for key, label, button in (
            ('games', self.library_games_value, self.view_library_button),
            ('favorites', self.library_favorites_value, self.view_favorites_button),
            ('recent', self.library_recent_value, self.view_recent_button),
            ('collections', self.library_collections_value, self.view_collections_button)):
            count = stats[key]
            label.setText(self.EMPTY if count is None else str(count))
            label.setToolTip(stats.get('errors', {}).get(key, ''))
            button.setEnabled(count is not None and count > 0)
        if self.families:
            empty = stats['games'] == 0
            self.library_panel.setVisible(not empty)
            self.studio_button.setVisible(bool(self.studio_button.property('connected'))
                                          and platform_id in self._local_platforms)
            self.add_games.setVisible(empty)
            self.more.show()
            for name, value, button in self.metrics:
                button.setVisible(button.isEnabled())
                button.setText(f'{name}  ·  {value.text()}')
            if empty:
                self.id_label.setText('No games here yet. Choose a folder with your game files.')
            elif stats['games'] is None:
                self.id_label.setText('Your Library count is unavailable. Try opening Library again.')
            else:
                self.id_label.setText('Open your games to see covers, saves and play options.')

    @classmethod
    def _display_values(
        cls,
        values,
    ) -> str:
        if values is None:
            return cls.EMPTY

        if isinstance(
            values,
            str,
        ):
            values = [values]

        values = [
            str(value)
            for value in values
            if value not in (
                None,
                "",
            )
        ]

        if not values:
            return cls.EMPTY

        values.sort(
            key=str.casefold
        )

        return ", ".join(values)

    @classmethod
    def _display_extensions(
        cls,
        values,
    ) -> str:
        if not values:
            return cls.EMPTY

        extensions = [
            f".{str(value).lstrip('.')}"
            for value in values
        ]

        extensions.sort(
            key=str.casefold
        )

        return ", ".join(
            extensions
        )

    @classmethod
    def _display_scalar(
        cls,
        value,
    ) -> str:
        if value is None or value == "":
            return cls.EMPTY

        return str(value)

    @classmethod
    def _display_boolean(
        cls,
        value,
    ) -> str:
        if value is True:
            return "Supported"

        if value is False:
            return "Not supported"

        return cls.EMPTY

    @classmethod
    def _entity_names(
        cls,
        entities,
    ) -> str:
        if not entities:
            return cls.EMPTY

        names = [
            entity.name
            for entity in entities
        ]

        names.sort(
            key=str.casefold
        )

        return "\n".join(names)

    def _clear_details(self) -> None:
        self.name_label.setText(
            "Select a system"
        )
        self.id_label.clear()

        for label in (
            self.category_value,
            self.manufacturer_value,
            self.release_year_value,
            self.generation_value,
            self.media_value,
            self.extensions_value,
            self.aliases_value,
            self.retroarch_value,
            self.cores_value,
            self.emulators_value,
            self.frontends_value,
            self.library_games_value,
            self.library_favorites_value,
            self.library_recent_value,
            self.library_collections_value,
        ):
            label.setText("—")

        self.view_library_button.setEnabled(
            False
        )
        self.view_favorites_button.setEnabled(
            False
        )
        self.view_recent_button.setEnabled(
            False
        )
        self.view_collections_button.setEnabled(
            False
        )
