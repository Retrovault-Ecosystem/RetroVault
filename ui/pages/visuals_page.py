from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from services.library.presentation_studio import LibraryPresentationStudioService
from services.media_paks import GENESIS, NES, SNES, CONSOLES
from PyQt6.QtCore import Qt, QSize, QRect
from PyQt6.QtGui import QPixmap, QColor, QImageReader, QFontMetrics
from ui.pages.media_paks import Themes, Bezels, Overlays, Movies
from ui.pages.media_hub import EditorTab, PackShelf, system_title
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QComboBox,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTabWidget,
    QStyle, QStyledItemDelegate,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


from services.presentation.service import (
    NativeVisualInstallStatus,
    NativeVisualService,
)

from services.presentation.visual_catalog import (
    VisualAsset,
    VisualAssetType,
)
from services.presentation.visual_discovery import (
    VisualAssetDiscovery,
)

_DESKTOP_ORIGINALS = {'rvv.overlay.nes.classic': NES, 'rvv.overlay.snes.classic': SNES,
                      'rvv.overlay.genesis.classic': GENESIS}


@dataclass(frozen=True)
class _UnavailableVisual:
    """Catalog information only. Never pass a failed plan to the installer."""
    asset: VisualAsset
    reason: str
    status = None


class _CollectionRows(QStyledItemDelegate):
    """Keep the searchable, accessible label and draw two compact lines."""

    def sizeHint(self, option, index):
        return QSize(240, max(64, option.fontMetrics.height() * 2 + 18))

    def paint(self, painter, option, index):
        info = index.data(Qt.ItemDataRole.UserRole)
        if not info:
            return super().paint(painter, option, index)
        title, kind, status, icon = info
        painter.save()
        try:
            selected = option.state & QStyle.StateFlag.State_Selected
            hover = option.state & QStyle.StateFlag.State_MouseOver
            area = option.rect.adjusted(2, 2, -2, -2)
            painter.setClipRect(area)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor('#18405c' if selected else '#1d3043' if hover else '#101b29'))
            painter.drawRoundedRect(area, 6, 6)
            thumb = QRect(area.x()+9, area.center().y()-17, 60, 34)
            painter.fillRect(thumb, QColor('#080e15'))
            if icon and not icon.isNull():
                painter.drawImage(thumb, icon)
            else:
                painter.setPen(QColor('#5cabc0'))
                for y in range(thumb.y()+4, thumb.bottom(), 4):
                    painter.drawLine(thumb.x()+5, y, thumb.right()-5, y)
            if selected:
                painter.fillRect(area.x(), area.y()+5, 3, area.height()-10, QColor('#69d7f8'))
            font = option.font
            left, width = thumb.right()+12, max(1, area.width()-92)
            for line, text in enumerate((title, kind + '  ·  ' + status)):
                font.setBold(line == 0)
                if line:
                    font.setPixelSize(max(12, font.pixelSize()-1))
                painter.setFont(font)
                painter.setPen(QColor('#f4f9ff' if not line else '#bbcede'))
                block = QRect(left, area.y()+6+(area.height()-12)//2*line, width, (area.height()-12)//2)
                painter.drawText(block, Qt.AlignmentFlag.AlignVCenter,
                                 QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, width))
        finally:
            painter.restore()


def _thumbnail(status):
    if isinstance(status, _UnavailableVisual):
        return None
    for source in status.deployment.source_files:
        if Path(source).suffix.lower() == '.png':
            try:
                info = Path(source).stat()
            except OSError:
                return None
            return _scaled_picture(str(source), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    return None


@lru_cache(maxsize=16)
def _scaled_picture(path, *version):
    # A small preview cache only. The installer still validates its own inputs.
    decoder = QImageReader(path)
    decoder.setScaledSize(QSize(120, 68))
    return decoder.read()


class _OriginalPreview(QLabel):
    """Fit the same source on first show, compact windows and later resizes."""

    _original = None

    def clear(self):
        self._original = None
        super().clear()

    def setPixmap(self, image):
        self._original = image
        self._fit()

    def _fit(self):
        if self._original:
            super().setPixmap(self._original.scaled(
                self.contentsRect().size(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


class NativeVisualsPage(QWidget):
    """
    Curated RetroVault-native visual collection.

    This page deliberately consumes NativeVisualService rather than
    scanning RetroArch visual directories.

    Installed RetroArch, third-party, and user overlays remain the
    responsibility of the existing OverlaysPage.
    """

    def __init__(
        self,
        native_visual_service=None,
        presentation_store=None,
        current_game_provider=None,
        presentation_resolver_provider=None,
        has_retroarch=True,
    ):
        super().__init__()

        self.has_retroarch = has_retroarch
        self.native_visual_service = (
            native_visual_service
            or NativeVisualService()
        )

        self.presentation_store = (
            presentation_store
        )

        self.current_game_provider = (
            current_game_provider
        )

        self.presentation_resolver_provider = presentation_resolver_provider

        self.assets = []
        self.statuses = []
        self._all_statuses = []
        self._pack_system = ''

        self.title_label = QLabel(
            "Included media"
        )
        self.title_label.setObjectName(
            "PageTitle"
        )

        self.subtitle_label = QLabel(
            "Choose a frame or TV filter to preview. These files are already on your computer."
        )
        self.subtitle_label.setObjectName(
            "PageSubtitle"
        )
        self.subtitle_label.setWordWrap(
            True
        )

        self.collection_label = QLabel(
            "From RetroVault"
        )
        self.collection_label.setObjectName(
            "VisualsCollectionTitle"
        )

        self.count_label = QLabel()
        self.count_label.setObjectName(
            "VisualsCount"
        )

        self.status_label = QLabel()
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status_label.setObjectName(
            "VisualsStatus"
        )

        self.search_edit = QLineEdit()
        self.search_edit.setObjectName(
            "VisualsSearch"
        )
        self.search_edit.setPlaceholderText(
            "Search included items…"
        )
        self.search_edit.setClearButtonEnabled(
            True
        )

        self.type_filter = QComboBox()
        self.type_filter.setObjectName(
            "VisualsTypeFilter"
        )
        self.type_filter.addItem(
            "All types",
            "",
        )

        for asset_type in VisualAssetType:
            self.type_filter.addItem(
                {'overlay': 'Overlays', 'shader': 'Filters'}.get(asset_type.value, asset_type.value.title()),
                asset_type.value,
            )

        self.clear_filters_button = QPushButton(
            "Clear Filters"
        )
        self.clear_filters_button.setObjectName(
            "VisualsClearFiltersButton"
        )
        self.clear_filters_button.setEnabled(
            False
        )

        self.visual_list = QListWidget()
        self.visual_list.setObjectName(
            "VisualsCollectionList"
        )
        self.visual_list.setMinimumWidth(
            280
        )
        self.visual_list.setMaximumWidth(
            390
        )

        self.visual_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.visual_list.setItemDelegate(_CollectionRows(self.visual_list))
        self.visual_list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self._show_first_frame = False
        self.visual_list.setMouseTracking(True)
        self.preview = _OriginalPreview(
            "RETROVAULT VISUALS\n"
            "Select a visual from the collection to begin."
        )
        self.preview.setTextFormat(Qt.TextFormat.PlainText)
        self.preview.setWordWrap(True)
        self.preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.preview.setObjectName(
            "VisualsPreview"
        )
        self.preview.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )
        self.preview.setMinimumSize(
            420,
            300,
        )

        self.name_value = QLabel(
            "Select a RetroVault visual"
        )
        self.name_value.setObjectName(
            "VisualsName"
        )
        self.name_value.setWordWrap(
            True
        )

        self.source_value = QLabel("—")
        self.source_value.setObjectName(
            "VisualsMetadataValue"
        )
        self.type_value = QLabel("—")
        self.type_value.setObjectName(
            "VisualsMetadataValue"
        )
        self.author_value = QLabel("—")
        self.author_value.setObjectName(
            "VisualsMetadataValue"
        )
        self.install_status_value = QLabel("—")
        self.install_status_value.setObjectName(
            "VisualsInstallStatus"
        )

        self.reference_value = QLabel("—")
        self.reference_value.setObjectName(
            "VisualsReferenceValue"
        )
        self.reference_value.setWordWrap(
            True
        )
        self.reference_value.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        self.attribution_value = QLabel("—")
        self.attribution_value.setObjectName(
            "VisualsAttributionValue"
        )
        self.attribution_value.setWordWrap(
            True
        )

        self.install_button = QPushButton(
            "Install"
        )
        self.install_button.setEnabled(
            False
        )

        self.refresh_button = QPushButton(
            "Refresh"
        )

        self.default_button = QPushButton(
            "Set as Default"
        )

        self.system_button = QPushButton(
            "Set for System"
        )

        self.game_button = QPushButton(
            "Set for Game"
        )

        self.clear_default_button = QPushButton(
            "Clear Default"
        )

        self.clear_system_button = QPushButton(
            "Clear System"
        )

        self.clear_game_button = QPushButton(
            "Clear Game"
        )

        self.default_assignment_value = QLabel(
            "Default: —"
        )
        self.default_assignment_value.setObjectName(
            "VisualsAssignmentValue"
        )

        self.system_assignment_value = QLabel(
            "System: —"
        )
        self.system_assignment_value.setObjectName(
            "VisualsAssignmentValue"
        )

        self.game_assignment_value = QLabel(
            "Game: —"
        )
        self.game_assignment_value.setObjectName(
            "VisualsAssignmentValue"
        )

        self.effective_assignment_value = QLabel(
            "Effective: —"
        )
        self.effective_assignment_value.setObjectName(
            "VisualsEffectiveAssignment"
        )

        for assignment_value in (
            self.default_assignment_value,
            self.system_assignment_value,
            self.game_assignment_value,
            self.effective_assignment_value,
        ):
            assignment_value.setWordWrap(
                True
            )
            assignment_value.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )

        self.clear_default_button.setEnabled(
            self.presentation_store is not None
        )

        self.clear_system_button.setEnabled(
            self.presentation_store is not None
        )

        self.clear_game_button.setEnabled(
            self.presentation_store is not None
        )

        button_object_names = (
            (
                self.install_button,
                "VisualsInstallButton",
            ),
            (
                self.refresh_button,
                "VisualsRefreshButton",
            ),
            (
                self.default_button,
                "VisualsAssignDefaultButton",
            ),
            (
                self.system_button,
                "VisualsAssignSystemButton",
            ),
            (
                self.game_button,
                "VisualsAssignGameButton",
            ),
            (
                self.clear_default_button,
                "VisualsClearDefaultButton",
            ),
            (
                self.clear_system_button,
                "VisualsClearSystemButton",
            ),
            (
                self.clear_game_button,
                "VisualsClearGameButton",
            ),
        )

        for button, object_name in (
            button_object_names
        ):
            button.setObjectName(
                object_name
            )

        self.default_button.setEnabled(
            False
        )

        self.system_button.setEnabled(
            False
        )

        self.game_button.setEnabled(
            False
        )

        self._build_ui()
        self._connect_signals()
        self.refresh_visuals()

    def _build_ui(self):
        shell = QVBoxLayout(self)
        shell.setContentsMargins(26, 20, 22, 16)
        shell.setSpacing(12)
        banner = QHBoxLayout()
        self.heading = heading = QLabel("Media")
        heading.setObjectName("PageTitle")
        banner.addWidget(heading)
        banner.addStretch()
        self.studio_button = QPushButton('Media Studio…')
        self.studio_button.setToolTip('Choose a game or system to change its pictures, frames, overlays and videos.')
        self.studio_button.setObjectName('PakAction')
        self.studio_button.hide()
        banner.addWidget(self.studio_button)
        self.artwork_button = QPushButton('Library artwork…')
        self.artwork_button.setToolTip('View local artwork settings, find missing pictures or refresh games by system.')
        self.artwork_button.setObjectName('PakButton')
        self.artwork_button.hide()
        banner.addWidget(self.artwork_button)
        self.downloads_button = QPushButton('Get media…')
        self.downloads_button.setToolTip('Choose additional themes, bezels, overlays, videos and menu sounds.')
        self.downloads_button.setObjectName('PakButton')
        self.downloads_button.hide()
        banner.addWidget(self.downloads_button)
        shell.addLayout(banner)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("PakTabs")
        self.tabs.setUsesScrollButtons(True)
        shell.addWidget(self.tabs, 1)
        self.packs = QStackedWidget()
        self.shelf = PackShelf(has_retroarch=self.has_retroarch)
        self.included = QWidget()
        self.packs.addWidget(self.shelf)
        self.packs.addWidget(self.included)
        self.artwork = EditorTab('art')
        self.sounds = EditorTab('sound')
        self.themes = Themes()
        self.bezels = Bezels()
        self.creators = Overlays(has_retroarch=self.has_retroarch)
        self.movies = Movies()
        for page, name, tip in (
            (self.packs, 'Media Packs', 'Browse the included collections and choose optional downloads.'),
            (self.artwork, 'Artwork', 'Choose a game to manage its covers, logos, screenshots and more.'),
            (self.themes, 'Themes', 'Try a new color for the menus and Library.'),
            (self.bezels, 'Bezels', 'Preview system bezels, including Arcade and Neo Geo, or choose a game border.'),
            (self.movies, 'Videos', 'Add video previews to your games or link a folder of movies.'),
            (self.sounds, 'Sounds', 'Choose a sound for moving between menus or keep them silent.'),
            (self.creators, 'Creators', 'Explore the people and sites behind these collections.'),
        ):
            index = self.tabs.addTab(page, name)
            self.tabs.setTabToolTip(index, tip)
            self.tabs.tabBar().setAccessibleTabName(index, name)

        layout = QVBoxLayout(self.included)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(9)
        top = QHBoxLayout()
        self.back_to_packs = QPushButton('←  Back to packs')
        self.back_to_packs.setObjectName('PakButton')
        self.back_to_packs.clicked.connect(self.show_packs)
        top.addWidget(self.back_to_packs)
        top.addWidget(self.title_label)
        top.addSpacing(6)
        top.addWidget(self.subtitle_label, 1)
        layout.addLayout(top)
        self.install_button.setToolTip(
            "Copy this included frame or TV-style filter into your RetroArch folder. No internet download.")
        self.default_button.setToolTip("Save the fallback for games without a specific choice. "
                                       "System packages can take priority.")
        self.system_button.setToolTip("Save a preference for the console of the selected Library game.")
        self.game_button.setToolTip("Save this preference for the selected Library game only.")

        discovery_controls = QHBoxLayout()
        discovery_controls.setSpacing(
            10
        )

        discovery_controls.addWidget(
            self.search_edit,
            1,
        )

        discovery_controls.addWidget(
            self.type_filter
        )

        discovery_controls.addWidget(
            self.clear_filters_button
        )

        layout.addLayout(
            discovery_controls
        )

        header = QHBoxLayout()
        header.setSpacing(10)

        header.addWidget(
            self.collection_label
        )

        header.addStretch(1)

        header.addWidget(
            self.refresh_button
        )

        layout.addLayout(
            header
        )

        header.insertWidget(1, self.count_label)

        content = QHBoxLayout()
        content.setSpacing(20)

        content.addWidget(
            self.visual_list,
            1,
        )

        details_frame = QFrame()
        details_frame.setObjectName(
            "VisualsDetailsPanel"
        )
        details_frame.setFrameShape(
            QFrame.Shape.StyledPanel
        )

        details = QVBoxLayout(
            details_frame
        )

        details.setContentsMargins(
            20,
            20,
            20,
            20,
        )

        details.setSpacing(10)

        selected_row = QHBoxLayout()
        selected_row.addWidget(self.name_value, 1)
        selected_row.addWidget(self.install_button)
        details.addLayout(selected_row)

        details.addWidget(
            self.preview,
            1,
        )

        metadata_frame = QFrame()
        metadata_frame.setObjectName(
            "VisualsMetadataPanel"
        )

        metadata_grid = QGridLayout(
            metadata_frame
        )
        metadata_grid.setContentsMargins(
            14,
            12,
            14,
            12,
        )
        metadata_grid.setHorizontalSpacing(
            18
        )
        metadata_grid.setVerticalSpacing(
            8
        )
        metadata_grid.setColumnStretch(
            0,
            0,
        )
        metadata_grid.setColumnStretch(
            1,
            1,
        )

        metadata_rows = (
            (
                "Collection",
                self.source_value,
            ),
            (
                "Visual type",
                self.type_value,
            ),
            (
                "Author",
                self.author_value,
            ),
            (
                "Installation",
                self.install_status_value,
            ),
            (
                "Portable reference",
                self.reference_value,
            ),
            (
                "Attribution",
                self.attribution_value,
            ),
        )

        for row_index, (
            label_text,
            value_widget,
        ) in enumerate(
            metadata_rows
        ):
            field_label = QLabel(
                label_text
            )
            field_label.setObjectName(
                "VisualsMetadataLabel"
            )

            metadata_grid.addWidget(
                field_label,
                row_index,
                0,
            )
            metadata_grid.addWidget(
                value_widget,
                row_index,
                1,
            )

        assignment_label = QLabel(
            "Where to use it"
        )
        assignment_label.setObjectName(
            "VisualsAssignmentTitle"
        )

        details.addWidget(
            assignment_label
        )

        assignment_summary = QFrame()
        assignment_summary.setObjectName(
            "VisualsAssignmentSummary"
        )

        assignment_summary_layout = QVBoxLayout(
            assignment_summary
        )
        assignment_summary_layout.setContentsMargins(
            12,
            10,
            12,
            10,
        )
        assignment_summary_layout.setSpacing(
            7
        )

        assignment_summary_layout.addWidget(
            self.effective_assignment_value
        )

        for (
            value_widget,
            set_button,
            clear_button,
        ) in (
            (
                self.default_assignment_value,
                self.default_button,
                self.clear_default_button,
            ),
            (
                self.system_assignment_value,
                self.system_button,
                self.clear_system_button,
            ),
            (
                self.game_assignment_value,
                self.game_button,
                self.clear_game_button,
            ),
        ):
            row = QHBoxLayout()
            row.setSpacing(
                8
            )

            row.addWidget(
                value_widget,
                1,
            )

            set_button.setMinimumWidth(
                118
            )
            clear_button.setMinimumWidth(
                78
            )

            row.addWidget(
                set_button
            )
            row.addWidget(
                clear_button
            )

            assignment_summary_layout.addLayout(
                row
            )

        details.addWidget(
            assignment_summary
        )

        self.file_details = QPushButton('File details and credits')
        self.file_details.setCheckable(True)
        self.file_details.setObjectName('PakButton')
        metadata_frame.hide()
        self.file_details.toggled.connect(metadata_frame.setVisible)
        details.addWidget(self.file_details)
        details.addWidget(metadata_frame)
        details.addStretch(1)

        self.details_scroll = QScrollArea()
        self.details_scroll.setObjectName(
            "VisualsDetailsScroll"
        )
        self.details_scroll.setWidgetResizable(
            True
        )
        self.details_scroll.setFrameShape(
            QFrame.Shape.NoFrame
        )
        self.details_scroll.setWidget(
            details_frame
        )

        content.addWidget(
            self.details_scroll,
            2,
        )

        layout.addLayout(
            content,
            1,
        )

        footer = QHBoxLayout()
        footer.addWidget(self.status_label, 1)
        self.try_bezel = QPushButton('Try in Bezels')
        self.try_bezel.setToolTip('Preview this included frame for Managed Libretro. No changes until you choose Use this frame.')
        self.try_bezel.clicked.connect(self._try_desktop_frame)
        self.try_bezel.hide()
        footer.addWidget(self.try_bezel)
        layout.addLayout(footer)

    def show_packs(self):
        self.tabs.setCurrentWidget(self.packs)
        self.packs.setCurrentWidget(self.shelf)
        if self._pack_system:
            self._pack_system = ''
            self.title_label.setText('Included media')
            self.clear_filters(force=True)

    def show_included(self, *, system='', kind=''):
        if not self.has_retroarch:
            self.tabs.setCurrentWidget(self.bezels)
            if system in CONSOLES:
                self.bezels.reset_edition()
                self.bezels.console.setCurrentIndex(self.bezels.console.findData(system))
                self.bezels.mode.setCurrentIndex(self.bezels.mode.findData('classic'))
                self.bezels.mode.setFocus()
            return
        self.tabs.setCurrentWidget(self.packs)
        self.packs.setCurrentWidget(self.included)
        self._pack_system = system
        self.title_label.setText(system or 'Included media')
        self.clear_filters(force=True)
        if kind:
            self.type_filter.setCurrentIndex(self.type_filter.findData(kind))
        if self.statuses:
            ready = [i for i, status in enumerate(self.statuses)
                     if not isinstance(status, _UnavailableVisual)]
            frame = next((i for i in ready if self.statuses[i].asset.asset_type is VisualAssetType.OVERLAY), None)
            self.visual_list.setCurrentRow(frame if frame is not None else (ready or [0])[0])
        self.details_scroll.verticalScrollBar().setValue(0)
        self.visual_list.setFocus()

    def adapt(self, compact):
        if compact:
            self.preview.setMinimumSize(320, 200)
            self.visual_list.setMinimumWidth(226)
        else:
            self.preview.setMinimumSize(420, 300)
            self.visual_list.setMinimumWidth(280)

    def _try_desktop_frame(self):
        status = self._selected_status()
        if not status or isinstance(status, _UnavailableVisual):
            return
        platform = _DESKTOP_ORIGINALS.get(status.asset.id)
        if platform is not None:
            self.bezels.console.setCurrentIndex(self.bezels.console.findData(platform))
            self.bezels.mode.setCurrentIndex(self.bezels.mode.findData('classic'))
            self.tabs.setCurrentWidget(self.bezels)
            self.bezels.mode.setFocus()


    def _connect_signals(self):
        self.search_edit.textChanged.connect(
            self._apply_filters
        )

        self.type_filter.currentIndexChanged.connect(
            self._apply_filters
        )

        self.clear_filters_button.clicked.connect(
            self.clear_filters
        )

        self.visual_list.currentRowChanged.connect(
            self.show_visual
        )

        self.install_button.clicked.connect(
            self.install_selected_visual
        )

        self.refresh_button.clicked.connect(
            self.refresh_visuals
        )

        self.default_button.clicked.connect(
            self.assign_default_visual
        )

        self.system_button.clicked.connect(
            self.assign_system_visual
        )

        self.game_button.clicked.connect(
            self.assign_game_visual
        )

        self.clear_default_button.clicked.connect(
            self.clear_default_visual
        )

        self.clear_system_button.clicked.connect(
            self.clear_system_visual
        )

        self.clear_game_button.clicked.connect(
            self.clear_game_visual
        )

    @staticmethod
    def _status_display(
        status,
    ):
        if status is None:
            return "Unavailable"
        if (
            status
            is NativeVisualInstallStatus.CURRENT
        ):
            return "Installed"

        if (
            status
            is NativeVisualInstallStatus.OUTDATED
        ):
            return "Update available"

        return "Not installed"

    @staticmethod
    def _button_display(
        status,
    ):
        if status is None:
            return "Unavailable"
        if (
            status
            is NativeVisualInstallStatus.CURRENT
        ):
            return "Installed"

        if (
            status
            is NativeVisualInstallStatus.OUTDATED
        ):
            return "Update"

        return "Install"

    def _selected_asset_id(
        self,
    ):
        row = self.visual_list.currentRow()

        if (
            row < 0
            or row >= len(
                self.statuses
            )
        ):
            return ""

        return str(
            self.statuses[
                row
            ].asset.id
            or ""
        )

    def _selected_type_filter(
        self,
    ):
        value = str(
            self.type_filter.currentData()
            or ""
        ).strip()

        if not value:
            return None

        return VisualAssetType(
            value
        )

    def _filters_active(
        self,
    ):
        return bool(
            self.search_edit.text().strip()
            or self.type_filter.currentData()
        )

    def clear_filters(self, *, force=False):
        if not force and not self._filters_active():
            return

        preserve_asset_id = (
            self._selected_asset_id()
        )

        self.search_edit.blockSignals(
            True
        )
        self.type_filter.blockSignals(
            True
        )

        try:
            self.search_edit.clear()
            self.type_filter.setCurrentIndex(
                0
            )
        finally:
            self.search_edit.blockSignals(
                False
            )
            self.type_filter.blockSignals(
                False
            )

        self._apply_filters(
            preserve_asset_id=(
                preserve_asset_id
            ),
        )

    def _count_text(
        self,
        visible,
        total,
    ):
        if self._filters_active():
            return (
                f"{visible} of {total} "
                "RetroVault visuals"
            )

        return (
            "1 RetroVault visual"
            if visible == 1
            else (
                f"{visible} "
                "RetroVault visuals"
            )
        )

    def _populate_visual_list(
        self,
        *,
        preserve_asset_id="",
    ):
        self.visual_list.blockSignals(
            True
        )

        selected_row = -1

        try:
            self.visual_list.clear()

            for row, (
                asset,
                status,
            ) in enumerate(
                zip(
                    self.assets,
                    self.statuses,
                )
            ):
                label = (
                    f"{asset.display_name}  —  "
                    f"{self._status_display(status.status)}"
                )

                self.visual_list.addItem(label)
                item = self.visual_list.item(row)
                system = system_title(asset)
                is_frame = asset.asset_type is VisualAssetType.OVERLAY
                kind = 'Classic frame' if is_frame else 'TV filter' if asset.asset_type is VisualAssetType.SHADER else 'Art'
                item.setData(Qt.ItemDataRole.UserRole, (system, kind, self._status_display(status.status), _thumbnail(status)))
                hint = ('Adds a decorative border around the game.' if is_frame else
                        'Gives the picture the look of an older television.')
                item.setToolTip(status.reason if isinstance(status, _UnavailableVisual)
                                else label + "\n" + hint + " Included locally. No download.")
                if (self._show_first_frame and not preserve_asset_id and selected_row < 0
                        and not self._filters_active() and is_frame and not isinstance(status, _UnavailableVisual)):
                    selected_row = row

                if (
                    preserve_asset_id
                    and asset.id
                    == preserve_asset_id
                ):
                    selected_row = row

        finally:
            self.visual_list.blockSignals(
                False
            )

        visible = len(
            self.assets
        )

        total = sum(not self._pack_system or system_title(s.asset) == self._pack_system
                    for s in self._all_statuses)

        self.clear_filters_button.setEnabled(
            self._filters_active()
        )

        self.count_label.setText(
            self._count_text(
                visible,
                total,
            )
        )

        self.clear_details()

        if selected_row >= 0:
            self.visual_list.setCurrentRow(
                selected_row
            )

            self.show_visual(
                selected_row
            )

        if self._show_first_frame and selected_row >= 0:
            return
        if visible:
            if self._filters_active():
                self.status_label.setText(
                    f"Showing {visible} of {total} "
                    "RetroVault visuals. "
                    "Select one to preview and manage it."
                )
            else:
                self.status_label.setText(
                    "Select a RetroVault visual "
                    "to preview and manage it."
                )

        elif total:
            self.status_label.setText(
                f"No RetroVault visuals match "
                f"the current filters "
                f"(0 of {total})."
            )

        else:
            self.status_label.setText(
                "No RetroVault-native visuals "
                "are currently cataloged."
            )

    def _apply_filters(
        self,
        *_signal_args,
        preserve_asset_id=None,
    ):
        selected_id = (
            preserve_asset_id
            if preserve_asset_id is not None
            else self._selected_asset_id()
        )

        if not self._all_statuses:
            self.assets = []
            self.statuses = []

            self._populate_visual_list(
                preserve_asset_id="",
            )
            return

        discovery = VisualAssetDiscovery(
            tuple(
                status.asset
                for status
                in self._all_statuses
                if not self._pack_system or system_title(status.asset) == self._pack_system
            )
        )

        discovered = discovery.query(
            text=self.search_edit.text(),
            asset_type=(
                self._selected_type_filter()
            ),
        )

        status_by_id = {
            status.asset.id: status
            for status
            in self._all_statuses
        }

        self.assets = list(
            discovered
        )

        self.statuses = [
            status_by_id[
                asset.id
            ]
            for asset in discovered
        ]

        self._populate_visual_list(
            preserve_asset_id=(
                selected_id
            ),
        )

    def refresh_page(self):
        """Refresh native visuals when the page becomes active."""
        self.refresh_visuals()

    def refresh_visuals(self):
        if not self.has_retroarch:
            return  # The built-in managed bezels have no RetroArch deployment status.
        preserve_asset_id = (
            self._selected_asset_id()
        )

        try:
            assets = tuple(
                self.native_visual_service.native_assets()
            )

            statuses = []
            for asset in assets:
                try:
                    status = self.native_visual_service.status(asset.id)
                    if status.asset != asset:
                        raise ValueError("The catalog changed. Refresh to check this item again.")
                except (KeyError, OSError, TypeError, ValueError, RuntimeError) as exc:
                    # A missing shader dependency must not hide unrelated bezels.
                    status = _UnavailableVisual(asset, str(exc))
                statuses.append(status)

        except (
            KeyError,
            OSError,
            TypeError,
            ValueError,
            RuntimeError,
        ) as exc:
            self.assets = []
            self.statuses = []
            self._all_statuses = []
            self.shelf.refresh([], _thumbnail)

            self.visual_list.clear()
            self.clear_details()

            self.count_label.setText(
                "0 RetroVault visuals"
            )

            self.status_label.setText(
                "Unable to load RetroVault visuals: "
                f"{exc}"
            )

            return

        self._all_statuses = list(
            statuses
        )
        self.shelf.refresh(statuses, _thumbnail)

        self._apply_filters(
            preserve_asset_id=(
                preserve_asset_id
            ),
        )

    def clear_details(self):
        self.try_bezel.hide()
        self.name_value.setText(
            "Select a RetroVault visual"
        )

        self.source_value.setText("—")
        self.type_value.setText("—")
        self.author_value.setText("—")
        self.install_status_value.setText("—")
        self.reference_value.setText("—")
        self.attribution_value.setText("—")

        self.preview.clear()
        self.preview.setText(
            "RETROVAULT VISUALS\n"
            "Select a visual from the collection to begin."
        )

        self.install_button.setText(
            "Install"
        )

        self.install_button.setEnabled(
            False
        )

        self.default_button.setEnabled(
            False
        )

        self.system_button.setEnabled(
            False
        )

        self.game_button.setEnabled(
            False
        )

        self._refresh_assignment_state()

    def _selected_status(self):
        row = self.visual_list.currentRow()

        if (
            row < 0
            or row >= len(
                self.statuses
            )
        ):
            return None

        return self.statuses[row]

    def show_visual(
        self,
        row,
    ):
        if (
            row < 0
            or row >= len(
                self.statuses
            )
        ):
            self.clear_details()
            return

        status = self.statuses[row]
        asset = status.asset

        self.name_value.setText(
            asset.display_name
        )

        self.source_value.setText(
            "RetroVault Visuals"
        )

        self.type_value.setText(
            asset.asset_type.value.title()
        )

        self.author_value.setText(
            asset.author or "RetroVault"
        )

        self.install_status_value.setText(
            self._status_display(
                status.status
            )
        )

        self.reference_value.setText(
            asset.reference
        )

        self.attribution_value.setText(
            asset.attribution or "—"
        )

        self.install_button.setText(
            self._button_display(
                status.status
            )
        )

        self.install_button.setEnabled(
            status.status in (NativeVisualInstallStatus.NOT_INSTALLED, NativeVisualInstallStatus.OUTDATED)
        )

        assignable = (
            status.status
            is NativeVisualInstallStatus.CURRENT
            and self.presentation_store
            is not None
        )

        self.default_button.setEnabled(
            assignable
        )

        self.system_button.setEnabled(
            assignable
            and self.current_game_provider
            is not None
        )

        self.game_button.setEnabled(
            assignable
            and self.current_game_provider
            is not None
        )

        self._show_preview(status)
        self.details_scroll.verticalScrollBar().setValue(0)
        platform = _DESKTOP_ORIGINALS.get(asset.id)
        self.try_bezel.setVisible(bool(self._show_first_frame and platform and not isinstance(status, _UnavailableVisual)))
        if self._show_first_frame:
            if isinstance(status, _UnavailableVisual):
                message = 'This item is missing a required file. Other frames are still available.'
            elif platform:
                message = f'Install copies this {CONSOLES[platform]} frame to RetroArch. For Managed Libretro, try it in Bezels.'
            elif asset.asset_type is VisualAssetType.SHADER:
                message = 'This TV filter changes how the game looks in RetroArch. Install copies local files only.'
            else:
                message = 'This frame belongs to RetroArch. Install copies the picture and its setup file locally.'
            self.status_label.setText(message)

        self._refresh_assignment_state()

    def _show_preview(
        self,
        status,
    ):
        self.preview.clear()
        if isinstance(status, _UnavailableVisual):
            message = "This item needs another file before you can install it."
            if 'Mega_Bezel' in status.reason:
                message = "This TV filter needs the Mega Bezel shader pack for RetroArch."
            self.preview.setText(message + "\n\n" + status.reason)
            return
        if status.asset.asset_type is VisualAssetType.SHADER:
            self.preview.setText("TV filter  ·  Preview available in a running RetroArch game.\n\n"
                                 "This included preset changes the look of the screen. It does not download files.")
        else:
            self.preview.setText("Preview unavailable")

        image_extensions = {
            ".jpeg",
            ".jpg",
            ".png",
            ".webp",
        }

        for source in (
            status.deployment.source_files
        ):
            path = Path(
                source
            )

            if (
                path.suffix.casefold()
                not in image_extensions
            ):
                continue

            if not path.is_file():
                continue

            pixmap = QPixmap(
                str(path)
            )

            if pixmap.isNull():
                continue

            self.preview.setPixmap(pixmap)

            return

    def _assignment_service(self):
        return LibraryPresentationStudioService(
            self.presentation_store,
            getattr(self, 'presentation_resolver_provider', None))

    def _current_game(
        self,
    ):
        if self.current_game_provider is None:
            return None

        return self.current_game_provider()

    def _selected_assignable_status(
        self,
    ):
        selected = self._selected_status()

        if selected is None:
            return None

        if (
            selected.status
            is not NativeVisualInstallStatus.CURRENT
        ):
            return None

        if self.presentation_store is None:
            return None

        return selected

    @staticmethod
    def _assignment_display(
        value,
    ):
        value = str(
            value or ""
        )

        return value or "—"

    def _refresh_assignment_state(self):
        labels = (('default', self.default_assignment_value),
                  ('system', self.system_assignment_value),
                  ('game', self.game_assignment_value))
        if self.presentation_store is None or not callable(getattr(self.presentation_store, 'load', None)):
            for scope, label in labels:
                label.setText(scope.title() + ': —')
            self.effective_assignment_value.setText('Effective: —')
            return
        try:
            state = self._assignment_service().assignment_display_state(self._current_game())
        except (OSError, TypeError, ValueError, RuntimeError) as exc:
            for scope, label in labels:
                label.setText(scope.title() + ': unavailable')
            self.effective_assignment_value.setText('Effective: unavailable')
            self.status_label.setText(f'Unable to read RetroVault visual assignments: {exc}')
            return
        for scope, label in labels:
            label.setText(scope.title() + ': ' + self._assignment_display(state[scope].overlay))
        if state['error']:
            self.effective_assignment_value.setText('Active overlay unavailable. ' + state['error'])
            if not self._show_first_frame:
                self.status_label.setText('Unable to resolve RetroVault visual assignment: ' + state['error'])
        else:
            self.effective_assignment_value.setText(
                ('Launch: ' if state['launch'] else 'Saved: ')
                + self._assignment_display(state['effective'].overlay))

    def assign_default_visual(
        self,
    ):
        selected = (
            self._selected_assignable_status()
        )

        if selected is None:
            return

        try:
            self._assignment_service().assign('overlay', 'default', selected.asset.reference)
        except (
            OSError,
            TypeError,
            ValueError,
            RuntimeError,
        ) as exc:
            self.status_label.setText(
                "Unable to assign RetroVault visual: "
                f"{exc}"
            )
            return

        self._refresh_assignment_state()

        self.status_label.setText(
            "Saved preference: "
            f"{selected.asset.display_name} "
            "as RetroVault default."
        )

    def assign_system_visual(
        self,
    ):
        selected = (
            self._selected_assignable_status()
        )

        if selected is None:
            return

        game = self._current_game()

        if game is None:
            self.status_label.setText(
                "Select a game in the Library "
                "before assigning a system visual."
            )
            return

        try:
            platform_id = self._assignment_service().assignment_target('system', game)
        except ValueError as exc:
            self.status_label.setText(str(exc))
            return

        try:
            self._assignment_service().assign('overlay', 'system', selected.asset.reference, game)
        except (
            OSError,
            TypeError,
            ValueError,
            RuntimeError,
        ) as exc:
            self.status_label.setText(
                "Unable to assign RetroVault visual: "
                f"{exc}"
            )
            return

        self._refresh_assignment_state()

        self.status_label.setText(
            "Saved preference: "
            f"{selected.asset.display_name} "
            f"to system {platform_id}."
        )

    def assign_game_visual(
        self,
    ):
        selected = (
            self._selected_assignable_status()
        )

        if selected is None:
            return

        game = self._current_game()

        if game is None:
            self.status_label.setText(
                "Select a game in the Library "
                "before assigning a game visual."
            )
            return

        try:
            identity = self._assignment_service().assignment_target('game',
                game
            )
        except ValueError:
            self.status_label.setText(
                "The selected game does not have "
                "a stable RetroVault game identity."
            )
            return

        try:
            self._assignment_service().assign('overlay', 'game', selected.asset.reference, game)
        except (
            OSError,
            TypeError,
            ValueError,
            RuntimeError,
        ) as exc:
            self.status_label.setText(
                "Unable to assign RetroVault visual: "
                f"{exc}"
            )
            return

        self._refresh_assignment_state()

        self.status_label.setText(
            "Saved preference: "
            f"{selected.asset.display_name} "
            f'to game "{getattr(game, "name", identity)}".'
        )

    def clear_default_visual(
        self,
    ):
        if self.presentation_store is None:
            return

        try:
            self._assignment_service().clear_assignment('overlay', 'default')
        except (
            OSError,
            TypeError,
            ValueError,
            RuntimeError,
        ) as exc:
            self.status_label.setText(
                "Unable to clear RetroVault visual: "
                f"{exc}"
            )
            return

        self._refresh_assignment_state()

        self.status_label.setText(
            "Cleared RetroVault default visual."
        )

    def clear_system_visual(
        self,
    ):
        if self.presentation_store is None:
            return

        game = self._current_game()

        if game is None:
            self.status_label.setText(
                "Select a game in the Library "
                "before clearing a system visual."
            )
            return

        try:
            platform_id = self._assignment_service().assignment_target('system', game)
        except ValueError as exc:
            self.status_label.setText(str(exc))
            return

        try:
            self._assignment_service().clear_assignment('overlay', 'system', game)
        except (
            OSError,
            TypeError,
            ValueError,
            RuntimeError,
        ) as exc:
            self.status_label.setText(
                "Unable to clear RetroVault visual: "
                f"{exc}"
            )
            return

        self._refresh_assignment_state()

        self.status_label.setText(
            "Cleared RetroVault visual for "
            f"system {platform_id}."
        )

    def clear_game_visual(
        self,
    ):
        if self.presentation_store is None:
            return

        game = self._current_game()

        if game is None:
            self.status_label.setText(
                "Select a game in the Library "
                "before clearing a game visual."
            )
            return

        try:
            identity = self._assignment_service().assignment_target('game',
                game
            )
        except ValueError:
            self.status_label.setText(
                "The selected game does not have "
                "a stable RetroVault game identity."
            )
            return

        try:
            self._assignment_service().clear_assignment('overlay', 'game', game)
        except (
            OSError,
            TypeError,
            ValueError,
            RuntimeError,
        ) as exc:
            self.status_label.setText(
                "Unable to clear RetroVault visual: "
                f"{exc}"
            )
            return

        self._refresh_assignment_state()

        self.status_label.setText(
            "Cleared RetroVault visual for "
            f'"{getattr(game, "name", identity)}".'
        )

    def install_selected_visual(
        self,
    ):
        selected = self._selected_status()

        if selected is None or selected.status not in (
                NativeVisualInstallStatus.NOT_INSTALLED, NativeVisualInstallStatus.OUTDATED):
            return

        asset = selected.asset

        action = (
            "Update"
            if (
                selected.status
                is NativeVisualInstallStatus.OUTDATED
            )
            else "Install"
        )

        destination = "shader" if asset.asset_type is VisualAssetType.SHADER else "overlay"
        answer = QMessageBox.question(
            self,
            f"{action} RetroVault Visual",
            (
                f"{action} this RetroVault visual?\n\n"
                f"{asset.display_name}\n\n"
                "The visual will be installed into "
                f"the configured RetroArch {destination} "
                "directory."
            ),
            (
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No
            ),
            QMessageBox.StandardButton.No,
        )

        if (
            answer
            != QMessageBox.StandardButton.Yes
        ):
            self.status_label.setText(
                f"{action} cancelled."
            )
            return

        try:
            result = (
                self.native_visual_service.install(
                    asset.id
                )
            )

        except (
            KeyError,
            OSError,
            TypeError,
            ValueError,
            RuntimeError,
        ) as exc:
            self.status_label.setText(
                "Unable to install RetroVault visual: "
                f"{exc}"
            )

            return

        if (
            result.status
            is not NativeVisualInstallStatus.CURRENT
        ):
            self.status_label.setText(
                "RetroVault visual did not reach "
                "Installed state."
            )
            return

        selected_row = (
            self.visual_list.currentRow()
        )

        self.refresh_visuals()

        if (
            0 <= selected_row
            < self.visual_list.count()
        ):
            self.visual_list.setCurrentRow(
                selected_row
            )

        self.status_label.setText(
            f"Installed {asset.display_name}."
        )
