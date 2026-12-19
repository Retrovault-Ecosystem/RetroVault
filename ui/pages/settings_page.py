from config.library_preferences import LibraryPreferences, CHOICES
from services.settings.service import SettingsService
from services.emulators.models import NES, SNES, STANDALONE_NOTICE
from services.libretro_runtime.core_profiles import core_profile_for
from services.emulators.play_setup import availability_message

from pathlib import Path

from PyQt6.QtCore import (
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QPainter,
)
from PyQt6.QtWidgets import (
    QFileDialog,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from config import (
    ConfigLoader,
    ConfigWriter,
)



class ReadyCheckButton(QPushButton):
    """Status button with a green Ready check mark."""

    READY_TEXT = "Ready ✓"
    READY_LABEL = "Ready"
    READY_CHECK = "✓"

    def __init__(
        self,
        text="",
        parent=None,
    ):
        super().__init__(
            text,
            parent,
        )

        self._ready_check_color = QColor(
            46,
            204,
            113,
        )

    def ready_check_visible(self):
        return (
            self.text()
            == self.READY_TEXT
        )

    def ready_check_color(self):
        return QColor(
            self._ready_check_color
        )

    def paintEvent(self, event):
        if not self.ready_check_visible():
            super().paintEvent(
                event
            )
            return

        original_text = self.text()

        self.setText(
            ""
        )

        try:
            super().paintEvent(
                event
            )
        finally:
            self.setText(
                original_text
            )

        painter = QPainter(
            self
        )

        painter.setRenderHint(
            QPainter.RenderHint.TextAntialiasing,
            True,
        )

        font = self.font()

        painter.setFont(
            font
        )

        metrics = painter.fontMetrics()

        spacing = metrics.horizontalAdvance(
            " "
        )

        ready_width = metrics.horizontalAdvance(
            self.READY_LABEL
        )

        check_width = metrics.horizontalAdvance(
            self.READY_CHECK
        )

        total_width = (
            ready_width
            + spacing
            + check_width
        )

        start_x = (
            self.rect().center().x()
            - total_width // 2
        )

        text_rect = self.rect()

        normal_color = (
            self.palette()
            .buttonText()
            .color()
        )

        if not self.isEnabled():
            normal_color = (
                self.palette()
                .color(
                    self.palette()
                    .ColorGroup.Disabled,
                    self.palette()
                    .ColorRole.ButtonText,
                )
            )

        painter.setPen(
            normal_color
        )

        ready_rect = text_rect.adjusted(
            start_x - text_rect.left(),
            0,
            0,
            0,
        )

        ready_rect.setWidth(
            ready_width
        )

        painter.drawText(
            ready_rect,
            int(
                Qt.AlignmentFlag.AlignVCenter
                | Qt.AlignmentFlag.AlignLeft
            ),
            self.READY_LABEL,
        )

        check_rect = text_rect.adjusted(
            (
                start_x
                + ready_width
                + spacing
                - text_rect.left()
            ),
            0,
            0,
            0,
        )

        check_rect.setWidth(
            check_width
        )

        painter.setPen(
            self._ready_check_color
        )

        painter.drawText(
            check_rect,
            int(
                Qt.AlignmentFlag.AlignVCenter
                | Qt.AlignmentFlag.AlignLeft
            ),
            self.READY_CHECK,
        )


class SettingsPage(QWidget):

    """View and manage RetroVault\'s effective runtime configuration."""

    library_preferences_previewed = pyqtSignal(object)
    library_preferences_applied = pyqtSignal(object)
    library_sources_changed = pyqtSignal()
    managed_backend_changed = pyqtSignal()
    play_setup_changed = pyqtSignal()


    artwork_directory_saved = pyqtSignal(str)
    overlay_directory_saved = pyqtSignal(str)


    READY = "Ready"
    MISSING = "Missing"

    STATUS_READY_TEXT = "Ready ✓"
    STATUS_MISSING_TEXT = "Missing !"
    STATUS_CHECK_TEXT = "Check"

    PATH_EDITOR_MIN_WIDTH = 240
    PATH_EDITOR_MAX_WIDTH = 760
    PATH_EDITOR_PADDING = 34

    def __init__(
        self,
        config_loader=None,
        config_writer=None,
    ):
        super().__init__()

        self.config_loader = (
            config_loader
            or ConfigLoader()
        )

        self.config_writer = (
            config_writer
            or ConfigWriter(
                runtime_file=(
                    self.config_loader.runtime_file
                )
            )
        )

        self.config = (
            self.config_loader.load()
        )

        self.settings_service = SettingsService(self.config_loader, self.config_writer)
        self.library_source_store = self.settings_service.sources

        self.applied_library_preferences = LibraryPreferences.from_config(self.config)
        self._build_ui()
        self._populate()

    def _build_ui(self):
        shell_layout = QVBoxLayout(
            self
        )

        shell_layout.setContentsMargins(
            0,
            0,
            0,
            0,
        )

        shell_layout.setSpacing(
            0
        )

        self.settings_scroll = QScrollArea(
            self
        )

        self.settings_scroll.setObjectName(
            "SettingsScrollArea"
        )

        self.settings_scroll.setWidgetResizable(
            True
        )

        self.settings_scroll.setFrameShape(
            QFrame.Shape.NoFrame
        )

        self.settings_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        self.settings_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )

        self.settings_content = QWidget()

        self.settings_content.setObjectName(
            "SettingsScrollContent"
        )

        self.settings_content.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )

        layout = QVBoxLayout(
            self.settings_content
        )

        layout.setContentsMargins(
            32,
            28,
            32,
            28,
        )

        layout.setSpacing(
            14
        )

        self.title_label = QLabel(
            "Settings"
        )

        self.title_label.setObjectName(
            "SettingsTitle"
        )

        self.subtitle_label = QLabel(
            "Choose how to play, manage game folders and set up your controls."
        )

        self.subtitle_label.setObjectName(
            "SettingsSubtitle"
        )

        self.subtitle_label.setWordWrap(
            True
        )


        layout.addWidget(
            self.subtitle_label
        )

        layout.addSpacing(
            4
        )

        layout.addWidget(self._build_managed_settings())

        runtime_group = QGroupBox(
            "RetroArch Runtime"
        )
        self.runtime_group = runtime_group
        runtime_group.setObjectName(
            "SettingsRuntimeGroup"
        )

        runtime_layout = QVBoxLayout(
            runtime_group
        )

        runtime_hint = QLabel(
            'RetroArch needs a small plug-in called a core for each system you play. '
            'If you already have the cores, choose their folder below. '
            'Managed Libretro uses its own cores.'
        )
        runtime_hint.setWordWrap(True)
        runtime_layout.addWidget(runtime_hint)

        self.retroarch_status = ReadyCheckButton(
            self.STATUS_CHECK_TEXT
        )

        self.retroarch_status.setObjectName(
            "SettingsValidationStatus"
        )

        self.retroarch_status.setToolTip(
            "Validate the RetroArch executable path"
        )

        self.retroarch_status.clicked.connect(
            self._validate_retroarch_path
        )

        self.retroarch_edit = QLineEdit()

        self.retroarch_edit.setPlaceholderText(
            "RetroArch executable"
        )

        self.retroarch_browse_button = QPushButton(
            "Browse…"
        )

        self.retroarch_browse_button.setObjectName(
            "SettingsBrowseAction"
        )

        self.retroarch_browse_button.clicked.connect(
            self._browse_retroarch
        )

        self.retroarch_edit.setObjectName(
            "SettingsPathEditor"
        )

        self._configure_path_editor(
            self.retroarch_edit
        )

        self.retroarch_edit.textEdited.connect(
            lambda _text:
                self._mark_status_unchecked(
                    self.retroarch_status,
                    "Validate the RetroArch executable path",
                )
        )

        runtime_layout.addLayout(
            self._path_editor_row(
                self.retroarch_edit,
                self.retroarch_browse_button,
                self.retroarch_status,
            )
        )

        self.primary_config_edit = QLineEdit()
        self.primary_config_edit.setPlaceholderText("Automatic discovery (Flatpak, XDG, native)")
        self._configure_path_editor(self.primary_config_edit)
        runtime_layout.addWidget(QLabel("RetroArch primary configuration (optional)"))
        runtime_layout.addWidget(self.primary_config_edit)
        self.primary_config_status = QLabel()
        self.primary_config_status.setWordWrap(True)
        runtime_layout.addWidget(self.primary_config_status)

        self.core_directory_status = ReadyCheckButton(
            self.STATUS_CHECK_TEXT
        )

        self.core_directory_status.setObjectName(
            "SettingsValidationStatus"
        )

        self.core_directory_status.setToolTip(
            "Validate the RetroArch core directory"
        )

        self.core_directory_status.clicked.connect(
            self._validate_core_directory
        )

        self.core_directory_edit = QLineEdit()

        self.core_directory_edit.setPlaceholderText(
            "Core directory"
        )

        self.core_directory_browse_button = QPushButton(
            "Browse…"
        )

        self.core_directory_browse_button.setObjectName(
            "SettingsBrowseAction"
        )

        self.core_directory_browse_button.clicked.connect(
            self._browse_core_directory
        )

        self.core_directory_edit.setObjectName(
            "SettingsPathEditor"
        )

        self._configure_path_editor(
            self.core_directory_edit
        )

        self.core_directory_edit.textEdited.connect(
            lambda _text:
                self._mark_status_unchecked(
                    self.core_directory_status,
                    "Validate the RetroArch core directory",
                )
        )

        runtime_layout.addLayout(
            self._path_editor_row(
                self.core_directory_edit,
                self.core_directory_browse_button,
                self.core_directory_status,
            )
        )

        runtime_layout.addSpacing(
            10
        )

        save_layout = QHBoxLayout()

        save_layout.setSpacing(
            8
        )

        self.save_button = QPushButton(
            "Save Runtime Settings"
        )

        self.save_button.setObjectName(
            "SettingsPrimaryAction"
        )

        self.save_button.clicked.connect(
            self.save_runtime_settings
        )

        self.restore_defaults_button = QPushButton(
            "Restore Default Paths"
        )

        self.restore_defaults_button.setObjectName(
            "SettingsSecondaryAction"
        )

        self.restore_defaults_button.clicked.connect(
            self.restore_default_paths
        )

        self.save_status = QLabel()
        self.save_status.setAccessibleName("Settings feedback")
        self.save_status.setObjectName(
            "SettingsSaveStatus"
        )

        save_layout.addWidget(
            self.save_button
        )

        save_layout.addWidget(
            self.restore_defaults_button
        )



        save_layout.addStretch(
            1
        )

        runtime_layout.addLayout(
            save_layout
        )

        layout.addWidget(
            runtime_group
        )

        library_group = QGroupBox(
            "Library"
        )
        self.library_group = library_group
        library_group.setObjectName(
            "SettingsLibraryGroup"
        )

        library_layout = QVBoxLayout(
            library_group
        )

        # The Library group contains substantially more vertical
        # content than the other Settings groups: source selector,
        # source-name editor, source actions, library path, and
        # artwork path. Give the group a real minimum-size contract
        # so the parent Settings layout cannot compress those rows
        # until they paint on top of one another.
        library_layout.setSizeConstraint(
            QVBoxLayout.SizeConstraint.SetMinimumSize
        )

        library_group.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Minimum,
        )

        self.library_sources_value = QLabel()
        self.library_sources_value.setObjectName(
            "SettingsSummaryValue"
        )
        self.library_sources_value.setWordWrap(
            True
        )

        self.library_source_list = QListWidget()
        self.library_source_list.setObjectName(
            "SettingsSourceList"
        )
        self.library_source_list.setMinimumHeight(
            72
        )
        self.library_source_list.setMaximumHeight(
            132
        )
        self.library_source_list.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )

        self.library_source_list.currentItemChanged.connect(
            self._library_source_selection_changed
        )

        self.library_source_name_edit = QLineEdit()
        self.library_source_name_edit.setObjectName(
            "SettingsSourceNameEditor"
        )
        self.library_source_name_edit.setMinimumHeight(
            34
        )
        self.library_source_name_edit.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )
        self.library_source_name_edit.setPlaceholderText(
            "Source name"
        )

        self.library_source_rename_button = QPushButton(
            "Rename"
        )

        self.library_source_rename_button.setObjectName(
            "SettingsSecondaryAction"
        )

        self.library_source_rename_button.clicked.connect(
            self._rename_library_source
        )

        self.library_source_toggle_button = QPushButton(
            "Disable"
        )

        self.library_source_toggle_button.setObjectName(
            "SettingsSecondaryAction"
        )

        self.library_source_toggle_button.clicked.connect(
            self._toggle_library_source
        )

        self.library_source_remove_button = QPushButton(
            "Remove"
        )

        self.library_source_remove_button.setObjectName(
            "SettingsDangerAction"
        )

        self.library_source_remove_button.clicked.connect(
            self._remove_library_source
        )

        source_name_row = QHBoxLayout()
        source_name_row.addWidget(
            self.library_source_name_edit,
            1,
        )
        source_name_row.addWidget(
            self.library_source_rename_button
        )

        source_action_row = QHBoxLayout()
        source_action_row.addWidget(
            self.library_source_toggle_button
        )
        source_action_row.addWidget(
            self.library_source_remove_button
        )
        source_action_row.addStretch(
            1
        )

        library_layout.addWidget(
            self.library_source_list
        )
        library_layout.addLayout(
            source_name_row
        )
        library_layout.addLayout(
            source_action_row
        )

        self.library_sources_status = ReadyCheckButton(
            self.STATUS_CHECK_TEXT
        )

        self.library_sources_status.setObjectName(
            "SettingsValidationStatus"
        )

        self.library_sources_status.setToolTip(
            "Validate the library directory"
        )

        self.library_sources_status.clicked.connect(
            self._validate_library_directory
        )

        self.library_path_edit = QLineEdit()

        self.library_path_edit.setPlaceholderText(
            "Library path"
        )

        self.library_browse_button = QPushButton(
            "Browse…"
        )

        self.library_browse_button.setObjectName(
            "SettingsBrowseAction"
        )

        self.library_browse_button.clicked.connect(
            self._browse_library
        )

        self.library_path_edit.setObjectName(
            "SettingsPathEditor"
        )

        self._configure_path_editor(
            self.library_path_edit
        )

        self.library_path_edit.textEdited.connect(
            lambda _text:
                self._mark_status_unchecked(
                    self.library_sources_status,
                    "Validate the library directory",
                )
        )

        library_layout.addLayout(
            self._path_editor_row(
                self.library_path_edit,
                self.library_browse_button,
                self.library_sources_status,
            )
        )

        self.artwork_directory_status = ReadyCheckButton(
            self.STATUS_CHECK_TEXT
        )

        self.artwork_directory_status.setObjectName(
            "SettingsValidationStatus"
        )

        self.artwork_directory_status.setToolTip(
            "Validate the artwork directory"
        )

        self.artwork_directory_status.clicked.connect(
            self._validate_artwork_directory
        )

        self.artwork_directory_edit = QLineEdit()
        cover_hint = QLabel(
            "Cover art  ·  Choose a local folder. Match the game filename with a PNG, JPG or WebP picture. "
            "Keep different systems in separate subfolders when names overlap.")
        cover_hint.setWordWrap(True)
        cover_hint.setObjectName("SettingsNote")
        library_layout.addWidget(cover_hint)

        self.artwork_directory_edit.setPlaceholderText(
            "Artwork directory"
        )

        self.artwork_directory_browse_button = QPushButton(
            "Browse…"
        )

        self.artwork_directory_browse_button.setObjectName(
            "SettingsBrowseAction"
        )

        self.artwork_directory_browse_button.clicked.connect(
            self._browse_artwork_directory
        )

        self.artwork_directory_edit.setObjectName(
            "SettingsPathEditor"
        )

        self._configure_path_editor(
            self.artwork_directory_edit
        )

        self.artwork_directory_edit.textEdited.connect(
            lambda _text:
                self._mark_status_unchecked(
                    self.artwork_directory_status,
                    "Validate the artwork directory",
                )
        )

        library_layout.addLayout(
            self._path_editor_row(
                self.artwork_directory_edit,
                self.artwork_directory_browse_button,
                self.artwork_directory_status,
            )
        )

        self.artwork_options_button = QPushButton('Library artwork and downloads…')
        self.artwork_options_button.setToolTip('Choose card images, picture sources and optional automatic updates.')
        self.artwork_options_button.hide()
        library_layout.addWidget(self.artwork_options_button)
        layout.addWidget(
            library_group
        )

        assets_group = QGroupBox(
            "RetroArch Assets"
        )
        assets_group.setObjectName(
            "SettingsAssetsGroup"
        )

        assets_layout = QVBoxLayout(
            assets_group
        )

        self.overlay_directory_status = (
            ReadyCheckButton(
                self.STATUS_CHECK_TEXT
            )
        )

        self.overlay_directory_status.setObjectName(
            "SettingsValidationStatus"
        )

        self.overlay_directory_status.setToolTip(
            "Validate the overlay directory"
        )

        self.overlay_directory_status.clicked.connect(
            self._validate_overlay_directory
        )

        self.overlay_directory_edit = QLineEdit()

        self.overlay_directory_edit.setPlaceholderText(
            "Overlay directory"
        )

        self.overlay_directory_browse_button = (
            QPushButton(
                "Browse…"
            )
        )

        self.overlay_directory_browse_button.setObjectName(
            "SettingsBrowseAction"
        )

        (
            self.overlay_directory_browse_button
            .clicked.connect(
                self._browse_overlay_directory
            )
        )

        self.overlay_directory_edit.setObjectName(
            "SettingsPathEditor"
        )

        self._configure_path_editor(
            self.overlay_directory_edit
        )

        self.overlay_directory_edit.textEdited.connect(
            lambda _text:
                self._mark_status_unchecked(
                    self.overlay_directory_status,
                    "Validate the overlay directory",
                )
        )

        assets_layout.addLayout(
            self._path_editor_row(
                self.overlay_directory_edit,
                self.overlay_directory_browse_button,
                self.overlay_directory_status,
            )
        )

        # Compatibility inspection values retained
        # outside the visible layout.
        self.overlays_value = QLabel()
        self.overlays_value.setObjectName(
            "SettingsFieldValue"
        )
        self.overlays_status = QLabel()
        self.overlays_status.setObjectName(
            "SettingsFieldStatus"
        )

        self.shaders_value = QLabel()
        self.shaders_value.setObjectName(
            "SettingsFieldValue"
        )
        self.shaders_status = QLabel()
        self.shaders_status.setObjectName(
            "SettingsFieldStatus"
        )

        assets_layout.addLayout(
            self._setting_row(
                "Shaders",
                self.shaders_value,
                self.shaders_status,
            )
        )

        layout.addWidget(
            assets_group
        )

        config_group = QGroupBox(
            "User Configuration"
        )
        config_group.setObjectName(
            "SettingsConfigGroup"
        )

        config_layout = QVBoxLayout(
            config_group
        )

        self.runtime_config_value = QLabel()
        self.runtime_config_value.setObjectName(
            "SettingsFieldValue"
        )
        self.runtime_config_value.setWordWrap(
            True
        )

        self.runtime_config_status = QLabel()
        self.runtime_config_status.setObjectName(
            "SettingsFieldStatus"
        )

        config_layout.addLayout(
            self._setting_row(
                "Runtime override",
                self.runtime_config_value,
                self.runtime_config_status,
            )
        )

        note = QLabel(
            "Runtime overrides are written only when "
            "Save Runtime Settings is selected."
        )

        note.setWordWrap(
            True
        )

        note.setObjectName(
            "SettingsNote"
        )

        config_layout.addWidget(
            note
        )

        layout.addWidget(
            config_group
        )

        standalone_group = QGroupBox('SNES backend when Managed Libretro is off')
        self.standalone_group = standalone_group
        standalone_group.setObjectName("SettingsRuntimeGroup")
        standalone_layout = QFormLayout(standalone_group)
        self.snes_backend = QComboBox()
        self.snes_backend.addItem('RetroArch (default)', 'retroarch')
        self.snes_backend.addItem('Snes9x GTK standalone — Linux', 'snes9x')
        self.snes9x_executable = QLineEdit()
        self.snes9x_executable.setPlaceholderText('Absolute path to snes9x-gtk, or command on PATH')
        browse_snes9x = QPushButton('Browse…')
        browse_snes9x.clicked.connect(self._browse_snes9x)
        native_path = QHBoxLayout()
        native_path.addWidget(self.snes9x_executable)
        native_path.addWidget(browse_snes9x)
        standalone_layout.addRow('SNES backend', self.snes_backend)
        standalone_layout.addRow('Snes9x executable', native_path)
        native_note = QLabel(STANDALONE_NOTICE + ' Loose .sfc/.smc files only. '
                             'Each physical edition has separate native saves; RetroArch saves are not imported.')
        native_note.setWordWrap(True)
        standalone_layout.addRow(native_note)
        save_native = QPushButton('Save SNES Backend')
        save_native.clicked.connect(self.save_standalone_settings)
        standalone_layout.addRow(save_native)
        self.standalone_status = QLabel()
        self.standalone_status.setWordWrap(True)
        standalone_layout.addRow(self.standalone_status)
        layout.addWidget(standalone_group)
        layout.addWidget(self._build_library_preferences())
        from ui.widgets.controller_settings import ControllerSettings
        self.controller_settings = ControllerSettings(self.settings_service)
        self.controller_settings.setObjectName("SettingsControllerGroup")
        layout.addWidget(self.controller_settings)

        layout.addStretch(
            1
        )

        self.settings_scroll.setWidget(
            self.settings_content
        )

        self.settings_header = header = QFrame()
        header.setObjectName("SettingsHeader")
        toolbar = QHBoxLayout(header)
        toolbar.setContentsMargins(23, 17, 23, 12)
        toolbar.setSpacing(10)
        toolbar.addWidget(self.title_label)
        toolbar.addStretch()
        self.section_picker = QComboBox()
        self.section_picker.setObjectName("SettingsSections")
        self.section_picker.setAccessibleName("Jump to a settings section")
        self.section_picker.setToolTip("Go to a section without saving or losing your changes.")
        self.section_picker.setMinimumWidth(215)
        self.section_picker.setMaximumWidth(290)
        self.section_picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.section_picker.addItem("Jump to a section…")
        self._sections = {}
        # The controls keep their original groups, drafts and save boundaries.
        for index in range(layout.count()):
            group = layout.itemAt(index).widget()
            if isinstance(group, QGroupBox):
                self._sections[self.section_picker.count()] = group
                self.section_picker.addItem(group.title())
        self.section_picker.activated.connect(self.jump_to_section)
        self.appearance_button = QPushButton("Media")
        self.appearance_button.setToolTip("Choose a theme, browse bezels and overlays, or link movie previews.")
        self.appearance_button.hide()
        toolbar.addWidget(self.section_picker)
        toolbar.addWidget(self.appearance_button)
        shell_layout.addWidget(header)
        shell_layout.addWidget(self.settings_scroll, 1)
        self.save_status.setTextFormat(Qt.TextFormat.PlainText)
        self.save_status.setWordWrap(True)
        self.save_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        shell_layout.addWidget(self.save_status)

    def jump_to_section(self, index):
        group = self._sections.get(index)
        if group is not None:
            self.settings_content.layout().activate()
            self.settings_scroll.verticalScrollBar().setValue(max(0, group.y() - 10))
            self.section_picker.setCurrentIndex(0)
        else:
            self.settings_scroll.verticalScrollBar().setValue(0)


    def _browse_snes9x(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Select Snes9x GTK executable')
        if path:
            self.snes9x_executable.setText(path)

    def _build_managed_settings(self):
        group = QGroupBox('Managed Libretro')
        self.managed_group = group
        self.managed_checks = {}
        group.setObjectName('SettingsLibraryGroup')
        group.setStyleSheet("""
            QCheckBox, QLabel { background: transparent; }
            QCheckBox { spacing: 9px; font-weight: 600; padding: 6px 8px 6px 0; }
            QCheckBox:disabled { color: #9db5cc; }
            QCheckBox::indicator { width: 16px; height: 16px; }
            QCheckBox::indicator:unchecked {
                border: 1px solid #8fa8c7; border-radius: 3px; background: #080d14;
            }
            QCheckBox::indicator:disabled { border-color: #4e627d; }
        """)
        layout = QVBoxLayout(group)
        note = QLabel(
            'Want to play NES or SNES without RetroArch? Check a console below and save. '
            'Use individual game files or 7z archives. Saves are shared with the Desktop Trial. '
            'Your RetroArch saves stay separate. Uncheck a console and save to use your previous player.'
        )
        note.setObjectName('SettingsNote')
        note.setWordWrap(True)
        layout.addWidget(note)

        self._managed_status_provider = None
        self._request_core = self._can_request_core = None
        self.direct_platforms = {}
        self.direct_availability = {}
        self.core_download_buttons = {}
        consoles = QGridLayout()
        consoles.setColumnStretch(1, 1)
        for row, (platform, name) in enumerate(((NES, 'NES'), (SNES, 'SNES'))):
            profile = core_profile_for(platform)
            checkbox = QCheckBox(f'{name} · {profile.library_name}')
            checkbox.setToolTip('Supported files: ' + ', '.join(sorted(profile.content_suffixes)))
            availability = QLabel()
            availability.setWordWrap(True)
            availability.setTextFormat(Qt.TextFormat.PlainText)
            download = QPushButton(f'Download {profile.library_name}')
            download.setObjectName('SettingsSecondaryAction')
            download.setToolTip(f'Download {profile.library_name}, the software that plays {name} games. '
                                'Games and artwork are not included. The current player stays selected.')
            download.clicked.connect(lambda checked=False, key=platform: self._download_managed_core(key))
            self.direct_platforms[platform] = checkbox
            self.direct_availability[platform] = availability
            self.core_download_buttons[platform] = download
            consoles.addWidget(checkbox, row, 0)
            consoles.addWidget(availability, row, 1)
            consoles.addWidget(download, row, 2)
        layout.addLayout(consoles)

        actions = QHBoxLayout()
        self.save_direct_button = QPushButton('Save Managed Libretro Selection')
        self.save_direct_button.setObjectName('SettingsPrimaryAction')
        self.save_direct_button.setToolTip(
            'Remember only the checked consoles for direct play. No games, cores or saves are downloaded.')
        self.save_direct_button.clicked.connect(self.save_direct_settings)
        actions.addWidget(self.save_direct_button)
        self.check_direct_button = QPushButton('Check availability')
        self.check_direct_button.setObjectName('SettingsSecondaryAction')
        self.check_direct_button.clicked.connect(self.refresh_managed_libretro_status)
        actions.addWidget(self.check_direct_button)
        actions.addStretch()
        layout.addLayout(actions)
        self.direct_status = QLabel()
        self.direct_status.setObjectName('SettingsSaveStatus')
        self.direct_status.setTextFormat(Qt.TextFormat.PlainText)
        self.direct_status.setWordWrap(True)
        self.direct_status.hide()
        layout.addWidget(self.direct_status)
        return group

    def set_managed_libretro_status_provider(self, provider):
        self._managed_status_provider = provider
        self.refresh_managed_libretro_status()

    def set_managed_core_request_handler(self, handler, can_request):
        self._request_core = handler
        self._can_request_core = can_request
        self.refresh_managed_libretro_status()

    def refresh_managed_libretro_status(self):
        """Check availability only. Neither a refresh nor a selection requests a core."""
        available = set()
        for platform, checkbox in self.direct_platforms.items():
            ready, detail = False, 'Connect a managed runtime and check again.'
            offered = False
            try:
                if self._managed_status_provider is not None:
                    ready, detail = self._managed_status_provider(platform)
                    if type(ready) is not bool or not isinstance(detail, str):
                        raise ValueError('Invalid runtime status. Check again.')
                    if not ready and self._request_core is not None:
                        offered = self._can_request_core(platform) is True
            except (ValueError, OSError, RuntimeError, TypeError) as exc:
                ready, detail = False, str(exc)
            self.managed_checks[platform] = ready, detail
            if ready:
                available.add(platform)
            status = 'Available' if ready else 'Unavailable'
            message = availability_message(detail)
            label = self.direct_availability[platform]
            label.setText(f'{status} · {message}' if message else status)
            label.setToolTip(detail if detail != message else '')
            checkbox.setAccessibleDescription(message)
            # A disconnected manager must never prevent the user from opting out.
            checkbox.setEnabled(ready or checkbox.isChecked())
            download = self.core_download_buttons[platform]
            download.setVisible(offered)
            download.setEnabled(offered)
        self.play_setup_changed.emit()
        return available

    def _download_managed_core(self, platform):
        button = self.core_download_buttons[platform]
        if not button.isEnabled():
            return
        button.setEnabled(False)
        try:
            if self._can_request_core(platform) is not True:
                raise ValueError('This download is no longer offered. Check availability again.')
            message = self._request_core(platform)
        except (ValueError, OSError, RuntimeError) as exc:
            message = f'Unable to request the core. {exc}'
        self.direct_status.setText(message)
        self.direct_status.show()
        self.refresh_managed_libretro_status()

    def save_standalone_settings(self):
        try:
            result = self.settings_service.save_standalone(
                self.snes_backend.currentData(), self.snes9x_executable.text())
        except (OSError, ValueError) as exc:
            self.standalone_status.setText(f'Unable to save: {exc}')
            return
        self.config = result.config
        if SNES in self.config.get('emulation', {}).get('libretro_direct_platforms', ()):
            message = 'SNES backend saved. Turn off Managed Libretro for SNES to use this selection.'
        else:
            message = 'SNES backend saved. Applies on the next launch.'
        if result.refresh_error:
            message += f' Unable to refresh saved settings: {result.refresh_error}'
        self.standalone_status.setText(message)
        if hasattr(self, 'managed_backend_changed'):
            self.managed_backend_changed.emit()

    def save_direct_settings(self):
        self.direct_status.show()
        selected = [platform for platform, checkbox in self.direct_platforms.items() if checkbox.isChecked()]
        available = self.refresh_managed_libretro_status()
        try:
            current = self.config_loader.load().get('emulation', {}).get('libretro_direct_platforms', ())
            if any(p not in available and p not in current for p in selected):
                self.direct_status.setText('Selection not saved. Check availability or uncheck unavailable consoles.')
                return
            # Preserve opt-ins outside the consoles managed by this page.
            selected.extend(p for p in current if p not in self.direct_platforms)
            result = self.settings_service.save_direct_libretro(selected)
        except (OSError, ValueError) as exc:
            self.direct_status.setText(f'Unable to save: {exc}')
            return
        self.config = result.config
        message = 'Backend selection saved. Applies on the next launch.'
        if result.refresh_error:
            message += f' Unable to refresh saved settings: {result.refresh_error}'
        self.direct_status.setText(message)
        self.managed_backend_changed.emit()

    @staticmethod
    def _path_editor_row(
        edit,
        browse_button,
        status_label,
    ):
        row = QHBoxLayout()

        row.setContentsMargins(
            0,
            0,
            0,
            0,
        )

        row.setSpacing(
            8
        )

        row.addWidget(
            edit
        )

        row.addWidget(
            browse_button
        )

        status_label.setMinimumWidth(
            70
        )

        row.addWidget(
            status_label
        )

        row.addStretch(
            1
        )

        return row

    def _configure_path_editor(
        self,
        edit,
    ):
        edit.setSizePolicy(
            QSizePolicy.Policy.Fixed,
            QSizePolicy.Policy.Fixed,
        )

        edit.textChanged.connect(
            lambda _text, field=edit:
                self._resize_path_editor(
                    field
                )
        )

        self._resize_path_editor(
            edit
        )

    def _resize_path_editor(
        self,
        edit,
    ):
        content = (
            edit.text()
            or edit.placeholderText()
        )

        measured = (
            edit.fontMetrics()
            .horizontalAdvance(
                content
            )
            + self.PATH_EDITOR_PADDING
        )

        width = max(
            self.PATH_EDITOR_MIN_WIDTH,
            min(
                measured,
                self.PATH_EDITOR_MAX_WIDTH,
            ),
        )

        edit.setFixedWidth(
            width
        )

    @staticmethod
    def _setting_row(
        title,
        value_label,
        status_label,
    ):
        frame = QFrame()

        frame_layout = QFormLayout(
            frame
        )

        title_label = QLabel(
            title
        )
        title_label.setObjectName(
            "SettingsFieldLabel"
        )

        value_label.setTextInteractionFlags(
            value_label.textInteractionFlags()
        )

        status_label.setMinimumWidth(
            120
        )

        frame_layout.addRow(
            title_label,
            value_label,
        )

        status_title_label = QLabel(
            "Status"
        )
        status_title_label.setObjectName(
            "SettingsFieldLabel"
        )

        frame_layout.addRow(
            status_title_label,
            status_label,
        )

        wrapper = QVBoxLayout()

        wrapper.addWidget(
            frame
        )

        return wrapper

    @staticmethod
    def _expanded_path(
        value,
    ):
        if not value:
            return None

        return Path(
            value
        ).expanduser()

    @classmethod
    def _file_status(
        cls,
        value,
    ):
        path = cls._expanded_path(
            value
        )

        if (
            path is not None
            and path.is_file()
        ):
            return cls.READY

        return cls.MISSING

    @classmethod
    def _directory_status(
        cls,
        value,
    ):
        path = cls._expanded_path(
            value
        )

        if (
            path is not None
            and path.is_dir()
        ):
            return cls.READY

        return cls.MISSING

    def _mark_status_unchecked(
        self,
        button,
        tooltip,
    ):
        button.setText(
            self.STATUS_CHECK_TEXT
        )

        button.setToolTip(
            tooltip
        )

    def _set_path_validation_result(
        self,
        button,
        *,
        ready,
        path_value,
        description,
    ):
        path_text = (
            str(path_value)
            if path_value
            else "(not configured)"
        )

        if ready:
            button.setText(
                self.STATUS_READY_TEXT
            )

            button.setToolTip(
                (
                    f"{description} is valid.\n"
                    f"{path_text}\n"
                    "Click to check again."
                )
            )
        else:
            button.setText(
                self.STATUS_MISSING_TEXT
            )

            button.setToolTip(
                (
                    f"{description} is missing, "
                    "invalid, or unreadable.\n"
                    f"{path_text}\n"
                    "Choose another path or click "
                    "to check again."
                )
            )

    @classmethod
    def _is_retroarch_executable(cls, value):
        return SettingsService.is_retroarch_executable(value)

    def _validate_retroarch_path(self):
        value = (
            self.retroarch_edit
            .text()
            .strip()
        )

        ready = (
            self._is_retroarch_executable(
                value
            )
        )

        self._set_path_validation_result(
            self.retroarch_status,
            ready=ready,
            path_value=value,
            description="RetroArch executable",
        )

        return ready

    @classmethod
    def _contains_libretro_core(cls, value):
        return SettingsService.contains_core(value)

    def _validate_directory_control(
        self,
        edit,
        button,
        description,
    ):
        value = (
            edit
            .text()
            .strip()
        )

        ready = SettingsService.readable_directory(value)

        self._set_path_validation_result(
            button,
            ready=ready,
            path_value=value,
            description=description,
        )

        return ready

    def _validate_core_directory(self):
        value = (
            self.core_directory_edit
            .text()
            .strip()
        )

        ready = (
            self._contains_libretro_core(
                value
            )
        )

        self._set_path_validation_result(
            self.core_directory_status,
            ready=ready,
            path_value=value,
            description=(
                "RetroArch core directory"
            ),
        )

        return ready

    def _validate_library_directory(self):
        return self._validate_directory_control(
            self.library_path_edit,
            self.library_sources_status,
            "Library directory",
        )

    def _validate_artwork_directory(self):
        return self._validate_directory_control(
            self.artwork_directory_edit,
            self.artwork_directory_status,
            "Artwork directory",
        )

    def _validate_overlay_directory(self):
        return self._validate_directory_control(
            self.overlay_directory_edit,
            self.overlay_directory_status,
            "Overlay directory",
        )

    def _selected_library_source(self):
        item = (
            self.library_source_list
            .currentItem()
        )

        if item is None:
            return None

        source_id = item.data(
            Qt.ItemDataRole.UserRole
        )

        for source in (
            self.config
            .get(
                "library",
                {},
            )
            .get(
                "sources",
                [],
            )
        ):
            if str(
                source.get(
                    "id",
                    "",
                )
            ) == str(
                source_id
            ):
                return source

        return None

    def _library_source_selection_changed(
        self,
        current,
        _previous,
    ):
        source = (
            self._selected_library_source()
        )

        selected = (
            source is not None
        )

        self.library_source_name_edit.setEnabled(
            selected
        )
        self.library_source_rename_button.setEnabled(
            selected
        )
        self.library_source_toggle_button.setEnabled(
            selected
        )
        self.library_source_remove_button.setEnabled(
            selected
        )

        if source is None:
            self.library_source_name_edit.clear()
            self.library_source_toggle_button.setText(
                "Disable"
            )
            return

        self.library_source_name_edit.setText(
            str(
                source.get(
                    "name",
                    source.get(
                        "id",
                        "",
                    ),
                )
            )
        )

        self.library_source_toggle_button.setText(
            (
                "Disable"
                if source.get(
                    "enabled",
                    False,
                )
                else "Enable"
            )
        )

    def _refresh_library_source_management(
        self,
        selected_source_id=None,
    ):
        self.library_source_list.blockSignals(
            True
        )

        self.library_source_list.clear()

        selected_row = -1

        sources = (
            self.config
            .get(
                "library",
                {},
            )
            .get(
                "sources",
                [],
            )
        )

        for row, source in enumerate(
            sources
        ):
            source_id = str(
                source.get(
                    "id",
                    "",
                )
            )

            name = str(
                source.get(
                    "name",
                    source_id or "Library",
                )
            )

            state = (
                "Enabled"
                if source.get(
                    "enabled",
                    False,
                )
                else "Disabled"
            )

            path_value = str(
                source.get(
                    "path",
                    "",
                )
            )

            label = (
                f"{name}  •  {state}"
            )

            if path_value:
                label += (
                    f"  •  {path_value}"
                )

            item = QListWidgetItem(
                label
            )

            item.setData(
                Qt.ItemDataRole.UserRole,
                source_id,
            )

            self.library_source_list.addItem(
                item
            )

            if (
                selected_source_id is not None
                and source_id
                == str(
                    selected_source_id
                )
            ):
                selected_row = row

        self.library_source_list.blockSignals(
            False
        )

        if (
            selected_row < 0
            and sources
        ):
            selected_row = 0

        if selected_row >= 0:
            self.library_source_list.setCurrentRow(
                selected_row
            )
        else:
            self._library_source_selection_changed(
                None,
                None,
            )

    def _reload_library_sources(
        self,
        selected_source_id=None,
    ):
        self.config = (
            self.config_loader.load()
        )

        self._populate(
            selected_source_id=(
                selected_source_id
            )
        )

    def _rename_library_source(self):
        source = (
            self._selected_library_source()
        )

        if source is None:
            self.save_status.setText(
                "Select a library source"
            )
            return

        source_id = str(
            source.get(
                "id",
                "",
            )
        )

        try:
            self.library_source_store.rename_source(
                source_id,
                (
                    self.library_source_name_edit
                    .text()
                ),
            )
        except (
            OSError,
            ValueError,
        ) as exc:
            self.save_status.setText(
                str(exc)
            )
            return

        self._reload_library_sources(
            source_id
        )

        self.save_status.setText(
            "Library source renamed"
        )

        self.library_sources_changed.emit()

    def _toggle_library_source(self):
        source = (
            self._selected_library_source()
        )

        if source is None:
            self.save_status.setText(
                "Select a library source"
            )
            return

        source_id = str(
            source.get(
                "id",
                "",
            )
        )

        enabled = not bool(
            source.get(
                "enabled",
                False,
            )
        )

        try:
            self.library_source_store.set_source_enabled(
                source_id,
                enabled,
            )
        except (
            OSError,
            ValueError,
        ) as exc:
            self.save_status.setText(
                str(exc)
            )
            return

        self._reload_library_sources(
            source_id
        )

        self.save_status.setText(
            (
                "Library source enabled"
                if enabled
                else "Library source disabled"
            )
        )

        self.library_sources_changed.emit()

    def _remove_library_source(self):
        source = (
            self._selected_library_source()
        )

        if source is None:
            self.save_status.setText(
                "Select a library source"
            )
            return

        source_id = str(
            source.get(
                "id",
                "",
            )
        )

        try:
            self.library_source_store.remove_source(
                source_id
            )
        except (
            OSError,
            ValueError,
        ) as exc:
            self.save_status.setText(
                str(exc)
            )
            return

        self._reload_library_sources()

        self.save_status.setText(
            "Library source removed"
        )

        self.library_sources_changed.emit()

    def _populate(
        self,
        selected_source_id=None,
    ):
        native = self.config.get('emulation', {})
        self.snes_backend.setCurrentIndex(max(0, self.snes_backend.findData(native.get('snes_backend', 'retroarch'))))
        self.snes9x_executable.setText(native.get('snes9x_executable', ''))
        for platform, checkbox in self.direct_platforms.items():
            checkbox.setChecked(platform in native.get('libretro_direct_platforms', ()))
        self.refresh_managed_libretro_status()
        retroarch = (
            self.config
            .get(
                "retroarch",
                {},
            )
        )

        executable = retroarch.get(
            "executable",
            "",
        )

        core_directory = (
            retroarch
            .get(
                "cores",
                {},
            )
            .get(
                "directory",
                "",
            )
        )

        primary = retroarch.get("primary_config", "")
        self.primary_config_edit.setText(primary)
        from services.retroarch.primary_config_runtime import PrimaryConfigRuntime
        try:
            selected = PrimaryConfigRuntime().discover_source(primary or None)
            self.primary_config_status.setText("Selected: " + (str(selected) if selected else "No configuration found"))
        except (OSError, ValueError) as exc:
            self.primary_config_status.setText(str(exc))

        self.retroarch_edit.setText(
            executable
        )

        self._validate_retroarch_path()

        self.core_directory_edit.setText(
            core_directory
        )

        self._validate_core_directory()

        sources = (
            self.config
            .get(
                "library",
                {},
            )
            .get(
                "sources",
                [],
            )
        )

        enabled_sources = [
            source
            for source in sources
            if source.get(
                "enabled",
                False,
            )
        ]

        source_lines = []

        source_ready = (
            bool(
                enabled_sources
            )
        )

        for source in enabled_sources:
            name = source.get(
                "name",
                source.get(
                    "id",
                    "Library",
                ),
            )

            path_value = source.get(
                "path",
                "",
            )

            source_lines.append(
                (
                    f"{name} — {path_value}"
                    if path_value
                    else str(name)
                )
            )

            if (
                self._directory_status(
                    path_value
                )
                != self.READY
            ):
                source_ready = False

        if source_lines:
            source_text = "\n".join(
                source_lines
            )
        else:
            source_text = (
                "No enabled library sources"
            )

        self.library_sources_value.setText(
            source_text
        )

        self._refresh_library_source_management(
            selected_source_id
        )

        if enabled_sources:
            self.library_path_edit.setText(
                str(
                    enabled_sources[0]
                    .get(
                        "path",
                        "",
                    )
                )
            )
        else:
            self.library_path_edit.setText(
                ""
            )

        self._validate_library_directory()

        paths = self.config.get(
            "paths",
            {},
        )

        artwork_directory = (
            paths
            .get(
                "artwork",
                {},
            )
            .get(
                "directory",
                "",
            )
        )

        self.artwork_directory_edit.setText(
            str(
                artwork_directory
                or ""
            )
        )

        self._validate_artwork_directory()

        overlays = (
            paths
            .get(
                "overlays",
                {},
            )
            .get(
                "directory",
                "",
            )
        )

        shaders = (
            paths
            .get(
                "shaders",
                {},
            )
            .get(
                "directory",
                "",
            )
        )

        self.overlay_directory_edit.setText(
            str(
                overlays
                or ""
            )
        )

        self._validate_overlay_directory()

        self.overlays_value.setText(
            overlays
            or "Not configured"
        )

        self.overlays_status.setText(
            self._directory_status(
                overlays
            )
        )

        self.shaders_value.setText(
            shaders
            or "Not configured"
        )

        self.shaders_status.setText(
            self._directory_status(
                shaders
            )
        )

        runtime_file = (
            self.config_loader.runtime_file
        )

        self.runtime_config_value.setText(
            str(runtime_file)
        )

        self.runtime_config_status.setText(
            (
                "User overrides active"
                if runtime_file.is_file()
                else "Defaults active"
            )
        )

    def restore_default_paths(self):
        defaults = (
            self.config_loader
            ._load_defaults()
        )

        retroarch = (
            defaults
            .get(
                "retroarch",
                {},
            )
        )

        executable = retroarch.get(
            "executable",
            "",
        )

        core_directory = (
            retroarch
            .get(
                "cores",
                {},
            )
            .get(
                "directory",
                "",
            )
        )

        sources = (
            defaults
            .get(
                "library",
                {},
            )
            .get(
                "sources",
                [],
            )
        )

        library_path = ""

        enabled_sources = [
            source
            for source in sources
            if source.get(
                "enabled",
                False,
            )
        ]

        if enabled_sources:
            library_path = str(
                enabled_sources[0]
                .get(
                    "path",
                    "",
                )
            )
        elif sources:
            library_path = str(
                sources[0]
                .get(
                    "path",
                    "",
                )
            )

        self.primary_config_edit.setText(retroarch.get("primary_config", ""))

        self.retroarch_edit.setText(
            str(
                executable
                or ""
            )
        )

        self.core_directory_edit.setText(
            str(
                core_directory
                or ""
            )
        )

        self.library_path_edit.setText(
            library_path
        )

        default_paths = defaults.get(
            "paths",
            {},
        )

        artwork_directory = (
            default_paths
            .get(
                "artwork",
                {},
            )
            .get(
                "directory",
                "",
            )
        )

        overlay_directory = (
            default_paths
            .get(
                "overlays",
                {},
            )
            .get(
                "directory",
                "",
            )
        )

        self.artwork_directory_edit.setText(
            str(
                artwork_directory
                or ""
            )
        )

        self.overlay_directory_edit.setText(
            str(
                overlay_directory
                or ""
            )
        )

        self._resize_path_editor(
            self.retroarch_edit
        )

        self._resize_path_editor(
            self.core_directory_edit
        )

        self._resize_path_editor(
            self.library_path_edit
        )

        self._resize_path_editor(
            self.artwork_directory_edit
        )

        self._resize_path_editor(
            self.overlay_directory_edit
        )

        self._validate_retroarch_path()

        self._validate_core_directory()

        self._validate_library_directory()

        self._validate_artwork_directory()

        self._validate_overlay_directory()

        self.save_status.setText(
            "Default paths restored — save to apply"
        )

    @staticmethod
    def _browse_start_path(
        value,
    ):
        if not value:
            return str(
                Path.home()
            )

        expanded = Path(
            value
        ).expanduser()

        if expanded.is_dir():
            return str(
                expanded
            )

        if expanded.parent.exists():
            return str(
                expanded.parent
            )

        return str(
            Path.home()
        )

    def _browse_retroarch(self):
        selected, _filter = (
            QFileDialog.getOpenFileName(
                self,
                "Choose RetroArch executable",
                self._browse_start_path(
                    self.retroarch_edit.text()
                ),
                options=(
                    QFileDialog.Option
                    .DontUseNativeDialog
                ),
            )
        )

        if selected:
            self.retroarch_edit.setText(
                selected
            )

            self._validate_retroarch_path()

    def _browse_core_directory(self):
        selected = (
            QFileDialog.getExistingDirectory(
                self,
                "Choose RetroArch core directory",
                self._browse_start_path(
                    self.core_directory_edit.text()
                ),
                options=(
                    QFileDialog.Option.ShowDirsOnly
                    |
                    QFileDialog.Option
                    .DontUseNativeDialog
                ),
            )
        )

        if selected:
            self.core_directory_edit.setText(
                selected
            )

            self._validate_core_directory()

    def _browse_library(self):
        selected = (
            QFileDialog.getExistingDirectory(
                self,
                "Choose library directory",
                self._browse_start_path(
                    self.library_path_edit.text()
                ),
                options=(
                    QFileDialog.Option.ShowDirsOnly
                    |
                    QFileDialog.Option
                    .DontUseNativeDialog
                ),
            )
        )

        if selected:
            self.library_path_edit.setText(
                selected
            )

            self._validate_library_directory()

    def _browse_artwork_directory(self):
        selected = (
            QFileDialog.getExistingDirectory(
                self,
                "Choose artwork directory",
                self._browse_start_path(
                    self.artwork_directory_edit.text()
                ),
                options=(
                    QFileDialog.Option.ShowDirsOnly
                    |
                    QFileDialog.Option
                    .DontUseNativeDialog
                ),
            )
        )

        if selected:
            self.artwork_directory_edit.setText(
                selected
            )

            self._validate_artwork_directory()

    def _browse_overlay_directory(self):
        selected = (
            QFileDialog.getExistingDirectory(
                self,
                "Choose overlay directory",
                self._browse_start_path(
                    self.overlay_directory_edit.text()
                ),
                options=(
                    QFileDialog.Option.ShowDirsOnly
                    |
                    QFileDialog.Option
                    .DontUseNativeDialog
                ),
            )
        )

        if selected:
            self.overlay_directory_edit.setText(
                selected
            )

            self._validate_overlay_directory()

    def save_runtime_settings(self):
        values = {name: edit.text().strip() for name, edit in (
            ('executable', self.retroarch_edit),
            ('primary_config', self.primary_config_edit),
            ('core_directory', self.core_directory_edit),
            ('library_path', self.library_path_edit),
            ('artwork_directory', self.artwork_directory_edit),
            ('overlay_directory', self.overlay_directory_edit))}
        try:
            result = self.settings_service.save(values)
        except (OSError, ValueError) as exc:
            self.save_status.setText(str(exc))
            return
        self.config = result.config
        self._populate()
        self.artwork_directory_saved.emit(str(self.config.get('paths', {}).get('artwork', {}).get('directory', '') or ''))
        self.overlay_directory_saved.emit(str(self.config.get('paths', {}).get('overlays', {}).get('directory', '') or ''))
        self.save_status.setText(result.message)
        self.play_setup_changed.emit()
        if result.sources_changed:
            self.library_sources_changed.emit()

    def _build_library_preferences(self):
        group = QGroupBox('Library browsing')
        group.setObjectName('SettingsLibraryGroup')
        self.library_preferences_group = group
        layout = QFormLayout(group)
        self.library_preference_controls = {}
        labels = {'opening_view': 'Opening Library view', 'card_size': 'Gallery card size',
                  'normal_sort': 'Normal browsing sort'}
        applied = self.applied_library_preferences.to_dict()
        for field, choices in CHOICES.items():
            control = QComboBox()
            control.setObjectName('LibraryPreference_' + field)
            for choice in choices:
                control.addItem(choice.title(), choice)
            control.setCurrentIndex(control.findData(applied[field]))
            label = QLabel(labels[field])
            label.setBuddy(control)
            layout.addRow(label, control)
            self.library_preference_controls[field] = control
            control.currentIndexChanged.connect(self.preview_library_preferences)
        hint = QLabel('Changes preview in Library without saving. Visit Library to inspect them, '
                      'then return here to Apply or Cancel. Recently Played keeps history order.')
        hint.setWordWrap(True)
        layout.addRow(hint)
        buttons = QHBoxLayout()
        for label, method in [('Apply', self.apply_library_preferences),
                              ('Cancel preview', self.cancel_library_preferences),
                              ('Reset to approved defaults', self.reset_library_preferences)]:
            button = QPushButton(label)
            button.setObjectName('SettingsPrimaryAction' if label == 'Apply' else 'SettingsSecondaryAction')
            button.clicked.connect(method)
            buttons.addWidget(button)
        layout.addRow(buttons)
        self.library_preferences_status = QLabel('Using the last applied Library browsing preferences.')
        self.library_preferences_status.setObjectName('SettingsSaveStatus')
        self.library_preferences_status.setWordWrap(True)
        layout.addRow(self.library_preferences_status)
        return group

    def _library_preference_values(self):
        return {field: control.currentData() for field, control in self.library_preference_controls.items()}

    def _set_library_preference_controls(self, preferences):
        for field, value in preferences.to_dict().items():
            control = self.library_preference_controls[field]
            previous = control.blockSignals(True)
            control.setCurrentIndex(control.findData(value))
            control.blockSignals(previous)

    def preview_library_preferences(self):
        preferences = LibraryPreferences.from_values(self._library_preference_values())
        self.library_preferences_previewed.emit(preferences)
        self.library_preferences_status.setText(
            'Preview — not saved. Apply to keep these choices.' if preferences != self.applied_library_preferences
            else 'Preview matches the last applied preferences.')

    def apply_library_preferences(self):
        try:
            preferences = LibraryPreferences.from_values(self._library_preference_values())
            result = self.settings_service.save_library_preferences(preferences.to_dict())
        except (OSError, ValueError) as exc:
            self.library_preferences_status.setText(f'Preferences not saved. Preview remains active: {exc}')
            return
        self.config = result.config
        self.applied_library_preferences = preferences
        self.library_preferences_applied.emit(preferences)
        message = 'Library browsing preferences saved.'
        if result.refresh_error:
            message += f' Unable to refresh saved settings: {result.refresh_error}'
        self.library_preferences_status.setText(message)

    def cancel_library_preferences(self):
        self._set_library_preference_controls(self.applied_library_preferences)
        self.library_preferences_previewed.emit(self.applied_library_preferences)
        self.library_preferences_status.setText('Preview cancelled. Last applied preferences restored.')

    def reset_library_preferences(self):
        self._set_library_preference_controls(LibraryPreferences())
        self.preview_library_preferences()
        self.library_preferences_status.setText('Approved defaults previewed. Apply to save; Cancel to restore.')
