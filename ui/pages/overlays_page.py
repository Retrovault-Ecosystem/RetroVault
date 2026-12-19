from ui.widgets.browser_filter import BrowserFilter
from ui.pages.media_hub import SelectionPanel, file_info
from services.library.presentation_studio import LibraryPresentationStudioService
from pathlib import Path

from PyQt6.QtCore import (
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QFileDialog,
    QFrame,
    QScrollArea,
    QSizePolicy,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from config import ConfigLoader
from services.assets import (
    AssetOrganizer,
)
from services.overlays import (
    OverlayService,
)


class OverlaysPage(QWidget):
    """Browse and organize RetroArch visual assets."""

    assets_organized = pyqtSignal()
    frame_requested = pyqtSignal(str)

    def __init__(
        self,
        config_loader=None,
        overlay_service=None,
        asset_organizer=None,
        presentation_store=None,
        current_game_provider=None,
    ):
        super().__init__()

        self.config_loader = (
            config_loader
            or ConfigLoader()
        )

        self.config = (
            self.config_loader.load()
        )

        configured = (
            self.config
            .get("paths", {})
            .get("overlays", {})
            .get("directory", "")
        )

        self.overlay_directory = Path(
            configured
        ).expanduser()

        shader_configured = (
            self.config
            .get("paths", {})
            .get("shaders", {})
            .get("directory", "")
        )

        self.shader_directory = Path(
            shader_configured
        ).expanduser()

        self.asset_organizer = (
            asset_organizer
            or AssetOrganizer()
        )

        self.overlay_service = (
            overlay_service
            or OverlayService(
                self.overlay_directory
            )
        )

        self.overlays = []

        self.presentation_store = (
            presentation_store
        )

        self.current_game_provider = (
            current_game_provider
        )

        self.title_label = QLabel(
            "Overlays"
        )
        self.title_label.setObjectName(
            "OverlaysTitle"
        )

        self.subtitle_label = QLabel(
            "Overlays put artwork around a RetroArch game. Choose a border below to preview it."
        )
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setObjectName(
            "OverlaysSubtitle"
        )

        self.path_label = QLabel(
            str(
                self.overlay_directory
            )
        )
        self.path_label.setObjectName(
            "OverlaysDirectoryValue"
        )
        self.path_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.path_label.setTextFormat(Qt.TextFormat.PlainText)
        self.path_label.setWordWrap(True)
        self.path_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        self.count_label = QLabel()
        self.count_label.setObjectName(
            "OverlaysCount"
        )

        self.status_label = QLabel()
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status_label.setObjectName(
            "OverlaysStatus"
        )

        self.organize_button = QPushButton(
            "Organize Assets…"
        )
        self.organize_button.setToolTip(
            "Review the files in a local folder before moving them into RetroArch. No download.")
        self.organize_button.setObjectName(
            "OverlaysPrimaryAction"
        )

        self.refresh_button = QPushButton(
            "Refresh"
        )
        self.refresh_button.setObjectName(
            "OverlaysSecondaryAction"
        )

        self.default_button = QPushButton(
            "Set as Default"
        )
        self.default_button.setObjectName(
            "OverlaysAssignmentAction"
        )
        self.system_button = QPushButton(
            "Set for System"
        )
        self.system_button.setObjectName(
            "OverlaysAssignmentAction"
        )
        self.game_button = QPushButton(
            "Set for Game"
        )
        self.game_button.setObjectName(
            "OverlaysAssignmentAction"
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

        self.overlay_list = QListWidget()
        self.overlay_list.setObjectName(
            "OverlaysAssetList"
        )

        self.preview = QLabel(
            "No preview"
        )
        self.preview.setObjectName(
            "OverlaysPreview"
        )
        self.preview.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )
        self.preview.setMinimumSize(
            320,
            240,
        )

        self.name_value = QLabel(
            "Select an overlay"
        )
        self.name_value.setObjectName(
            "OverlaysAssetName"
        )

        self.config_value = QLabel("—")
        self.config_value.setObjectName(
            "OverlaysFieldValue"
        )
        self.config_value.setWordWrap(
            True
        )
        self.config_value.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        self.images_value = QLabel("—")
        self.images_value.setObjectName(
            "OverlaysFieldValue"
        )

        self.missing_value = QLabel("—")
        self.missing_value.setObjectName(
            "OverlaysFieldValue"
        )

        self.readiness_value = QLabel("—")
        self.readiness_value.setObjectName(
            "OverlaysReadiness"
        )

        self._build_ui()
        self._connect_signals()
        self.refresh_overlays()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            32,
            28,
            32,
            28,
        )
        layout.setSpacing(14)

        header = QHBoxLayout()
        header.addWidget(self.title_label)
        self.media_title = QLabel('Screen overlays')
        self.media_title.setObjectName('PakTitle')
        self.media_title.hide()
        header.addWidget(self.media_title, 1)
        self.included = QPushButton('Included overlays…')
        self.included.setObjectName('PakButton')
        self.included.setToolTip('See the borders included with RetroVault. No download.')
        self.get_overlay = QPushButton('EmuMovies…')
        self.get_overlay.setObjectName('PakButton')
        self.get_overlay.setToolTip('Choose still overlay pictures to add from EmuMovies.')
        for button in (self.included, self.get_overlay):
            button.hide()
            header.addWidget(button)
        layout.addLayout(header)
        layout.addWidget(
            self.subtitle_label
        )

        path_row = QHBoxLayout()
        path_row.setSpacing(10)

        directory_label = QLabel(
            "Overlay folder"
        )
        directory_label.setObjectName(
            "OverlaysDirectoryLabel"
        )

        path_row.addWidget(
            directory_label
        )
        path_row.addWidget(
            self.path_label,
            1,
        )
        path_row.addWidget(
            self.organize_button
        )
        path_row.addWidget(
            self.refresh_button
        )

        layout.addLayout(
            path_row
        )
        self.list_filter = BrowserFilter(
            self.overlay_list, "Find an overlay",
            "No borders here yet. Try Included overlays or choose your overlay folder in Settings.")
        filter_row = QHBoxLayout()
        filter_row.setSpacing(14)
        filter_row.addWidget(self.list_filter, 1)
        filter_row.addWidget(self.count_label)
        self.media_button = QPushButton("Browse Creators")
        self.media_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.media_button.setToolTip("See selected creators and read what each collection includes.")
        self.media_button.hide()
        filter_row.addWidget(self.media_button)
        layout.addLayout(filter_row)

        content = QHBoxLayout()
        content.setSpacing(20)

        self.overlay_list.setMinimumWidth(
            300
        )
        content.addWidget(
            self.overlay_list,
            1,
        )

        details_frame = QFrame()
        details_frame.setObjectName(
            "OverlaysDetailsPanel"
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

        details.addWidget(
            self.name_value
        )
        self.studio_button = QPushButton('Open in Media Studio…')
        self.studio_button.setToolTip('Start with the selected overlay, then choose a game or system.')
        self.studio_button.setObjectName('PakAction')
        self.studio_button.hide()
        details.addWidget(self.studio_button)
        details.addWidget(
            self.preview,
            1,
        )
        self.try_bezel = QPushButton("Try in Bezels")
        self.try_bezel.setObjectName("OverlaysSecondaryAction")
        self.try_bezel.setToolTip(
            "Preview one local PNG as a Managed Libretro frame for NES or SNES. "
            "No controls or filters are imported. Choose Use this frame to keep it.")
        self.try_bezel.clicked.connect(self._preview_frame)
        self.try_bezel.hide()
        details.addWidget(self.try_bezel)
        readiness_label = QLabel(
            "Status"
        )
        readiness_label.setObjectName(
            "OverlaysFieldLabel"
        )
        details.addWidget(
            readiness_label
        )
        details.addWidget(
            self.readiness_value
        )

        details.addSpacing(8)

        assignment_label = QLabel(
            "Choose where RetroArch will use this overlay. Built-in sets take priority."
        )
        assignment_label.setObjectName(
            "OverlaysAssignmentTitle"
        )

        assignment_label.setWordWrap(True)
        details.addWidget(assignment_label)
        details.addWidget(
            self.default_button
        )
        details.addWidget(
            self.system_button
        )
        details.addWidget(
            self.game_button
        )

        self.file_details = file_info(details, 'Overlays', (
            ('Configuration file', self.config_value),
            ('Images', self.images_value),
            ('Missing images', self.missing_value),
        ))
        details.addStretch(1)

        # Long asset details must not set the minimum size of every page.
        self.details_scroll = QScrollArea()
        self.details_scroll.setObjectName("OverlaysDetailsScroll")
        self.details_scroll.setWidgetResizable(True)
        self.details_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.details_scroll.setWidget(details_frame)
        self.selection = SelectionPanel(self.details_scroll, 'overlay')
        content.addWidget(self.selection, 2)

        layout.addLayout(
            content,
            1,
        )
        layout.addWidget(
            self.status_label
        )


    def _connect_signals(self):
        self.organize_button.clicked.connect(
            self.choose_organizer_source
        )
        self.refresh_button.clicked.connect(
            self.refresh_overlays
        )
        self.overlay_list.currentRowChanged.connect(
            self.show_overlay
        )
        self.default_button.clicked.connect(
            self.assign_default_overlay
        )
        self.system_button.clicked.connect(
            self.assign_system_overlay
        )
        self.game_button.clicked.connect(
            self.assign_game_overlay
        )

    def choose_organizer_source(
        self,
    ):
        selected = (
            QFileDialog.getExistingDirectory(
                self,
                "Choose asset package or import folder",
                str(
                    self.overlay_directory.parent
                ),
                options=(
                    QFileDialog.Option.ShowDirsOnly
                    |
                    QFileDialog.Option
                    .DontUseNativeDialog
                ),
            )
        )

        if not selected:
            return

        self.organize_directory(
            selected
        )

    def organize_directory(
        self,
        directory,
    ):
        source = Path(
            directory
        ).expanduser()

        layout_plan = (
            self.asset_organizer
            .plan_mega_bezel_layout(
                source,
                self.shader_directory,
            )
        )

        if layout_plan.ready:
            return self._confirm_layout(
                layout_plan
            )

        package_plan = (
            self.asset_organizer
            .plan_shader_package(
                source,
                self.shader_directory,
            )
        )

        if package_plan.ready:
            return self._confirm_shader_package(
                package_plan
            )

        asset_plan = self.asset_organizer.plan(
            source,
            self.overlay_directory,
            self.shader_directory,
        )

        if asset_plan.ready:
            return self._confirm_asset_plan(
                asset_plan
            )

        errors = tuple(
            dict.fromkeys(
                layout_plan.errors
                + package_plan.errors
                + asset_plan.errors
            )
        )

        message = (
            "\n".join(errors)
            if errors
            else (
                "No supported overlays or shaders "
                "were found."
            )
        )

        QMessageBox.warning(
            self,
            "Cannot Organize Assets",
            message,
        )

        return None

    def _confirm_layout(
        self,
        plan,
    ):
        size_mib = (
            plan.total_bytes
            / (1024 * 1024)
        )

        mappings = "\n\n".join(
            (
                f"{move.component}:\n"
                f"{move.source}\n"
                "→\n"
                f"{move.destination}"
            )
            for move in plan.moves
        )

        message = (
            "RetroVault identified a documented "
            "Mega Bezel package layout.\n\n"
            f"{mappings}\n\n"
            f"Components: {len(plan.moves)}\n"
            f"Files: {plan.file_count}\n"
            f"Size: {size_mib:.1f} MiB\n\n"
            "Move these components into their "
            "canonical RetroArch locations?"
        )

        answer = QMessageBox.question(
            self,
            "Install Mega Bezel Layout",
            message,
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
                "Asset organization cancelled."
            )
            return None

        try:
            result = (
                self.asset_organizer
                .execute_layout(plan)
            )
        except (
            OSError,
            TypeError,
            ValueError,
            RuntimeError,
        ) as exc:
            QMessageBox.warning(
                self,
                "Asset Organization Failed",
                str(exc),
            )
            return None

        self.refresh_overlays()
        self.assets_organized.emit()

        self.status_label.setText(
            (
                "Installed canonical Mega Bezel "
                f"layout: {result.file_count} files."
            )
        )

        QMessageBox.information(
            self,
            "Mega Bezel Organized",
            (
                "The Mega Bezel components were "
                "installed in their documented "
                "RetroArch locations."
            ),
        )

        return result

    def _confirm_shader_package(
        self,
        plan,
    ):
        size_mib = (
            plan.total_bytes
            / (1024 * 1024)
        )

        message = (
            "RetroVault identified a complete "
            "shader package.\n\n"
            f"Source:\n{plan.source}\n\n"
            f"Destination:\n{plan.destination}\n\n"
            f"Files: {plan.file_count}\n"
            f"Size: {size_mib:.1f} MiB\n\n"
            "Move this complete package?"
        )

        answer = QMessageBox.question(
            self,
            "Move Shader Package",
            message,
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
                "Asset organization cancelled."
            )
            return None

        try:
            result = (
                self.asset_organizer
                .execute_package(plan)
            )
        except (
            OSError,
            TypeError,
            ValueError,
            RuntimeError,
        ) as exc:
            QMessageBox.warning(
                self,
                "Asset Organization Failed",
                str(exc),
            )
            return None

        self.refresh_overlays()
        self.assets_organized.emit()

        self.status_label.setText(
            (
                "Moved shader package: "
                f"{result.file_count} files."
            )
        )

        QMessageBox.information(
            self,
            "Assets Organized",
            (
                "The shader package was moved "
                "successfully.\n\n"
                f"{result.destination}"
            ),
        )

        return result

    def _confirm_asset_plan(
        self,
        plan,
    ):
        message = (
            "RetroVault identified supported "
            "assets.\n\n"
            f"Source:\n{plan.source_root}\n\n"
            f"Overlay files: "
            f"{plan.overlay_count}\n"
            f"Shader files: "
            f"{plan.shader_count}\n"
            f"Skipped files: "
            f"{len(plan.skipped)}\n\n"
            "Move these recognized files?"
        )

        answer = QMessageBox.question(
            self,
            "Move Recognized Assets",
            message,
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
                "Asset organization cancelled."
            )
            return None

        try:
            result = self.asset_organizer.execute(
                plan
            )
        except (
            OSError,
            TypeError,
            ValueError,
            RuntimeError,
        ) as exc:
            QMessageBox.warning(
                self,
                "Asset Organization Failed",
                str(exc),
            )
            return None

        self.refresh_overlays()
        self.assets_organized.emit()

        self.status_label.setText(
            (
                "Moved recognized assets: "
                f"{result.moved_count} files."
            )
        )

        QMessageBox.information(
            self,
            "Assets Organized",
            (
                f"Moved {result.moved_count} "
                "recognized files."
            ),
        )

        return result

    def set_directory(
        self,
        directory,
    ):
        self.overlay_directory = Path(
            directory
        ).expanduser()

        self.overlay_service = OverlayService(
            self.overlay_directory
        )

        self.path_label.setText(
            str(
                self.overlay_directory
            )
        )

        self.refresh_overlays()

    def refresh_overlays(self):
        self.overlays = list(
            self.overlay_service.scan()
        )

        self.overlay_list.blockSignals(
            True
        )

        try:
            self.overlay_list.clear()

            for overlay in self.overlays:
                self.overlay_list.addItem(
                    overlay.name
                )
        finally:
            self.overlay_list.blockSignals(
                False
            )

        count = len(
            self.overlays
        )

        self.count_label.setText(
            (
                "1 installed overlay"
                if count == 1
                else (
                    f"{count} installed overlays"
                )
            )
        )

        self.list_filter.refresh()
        self.overlay_list.setVisible(bool(count))
        self.list_filter.setVisible(bool(count) or bool(self.list_filter.edit.text()))
        self.clear_details()

        if count:
            self.status_label.setText(
                "Select an overlay to inspect it."
            )
        elif self.overlay_directory.is_dir():
            self.status_label.setText(
                (
                    "No installed overlay descriptors "
                    "were found in this directory."
                )
            )
        else:
            self.status_label.setText(
                (
                    "The configured overlay directory "
                    "does not exist."
                )
            )

    def clear_details(self):
        self.selection.explain(bool(self.overlays))
        self.try_bezel.hide()
        self.name_value.setText(
            "Select an overlay"
        )
        self.config_value.setText("—")
        self.images_value.setText("—")
        self.missing_value.setText("—")
        self.readiness_value.setText("—")

        self.default_button.setEnabled(
            False
        )
        self.system_button.setEnabled(
            False
        )
        self.game_button.setEnabled(
            False
        )

        self.preview.clear()
        self.preview.setText(
            "No preview"
        )

    def show_overlay(
        self,
        row,
    ):
        if (
            row < 0
            or row >= len(
                self.overlays
            )
        ):
            self.clear_details()
            return

        overlay = self.overlays[row]
        self.selection.show_details()

        self.try_bezel.setVisible(bool(overlay.ready and overlay.image_count == 1
                                       and self.receivers(self.frame_requested)))
        assignable = (
            overlay.ready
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

        self.name_value.setText(
            overlay.name
        )
        self.config_value.setText(
            str(
                overlay.relative_config
            )
        )
        self.images_value.setText(
            str(
                overlay.image_count
            )
        )
        self.missing_value.setText(
            str(
                len(
                    overlay.missing_images
                )
            )
        )
        self.readiness_value.setText(
            (
                "Ready"
                if overlay.ready
                else "Missing assets"
            )
        )

        self.preview.clear()
        self.preview.setText(
            "No preview"
        )

        for image in overlay.image_paths:
            if not image.is_file():
                continue

            pixmap = QPixmap(
                str(image)
            )

            if pixmap.isNull():
                continue

            self.preview.setPixmap(
                pixmap.scaled(
                    self.preview.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            break

    def _preview_frame(self):
        selected = self._selected_assignable_overlay()
        if selected and selected.image_count == 1:
            self.frame_requested.emit(str(selected.config_path))

    def _selected_assignable_overlay(
        self,
    ):
        row = self.overlay_list.currentRow()

        if (
            row < 0
            or row >= len(self.overlays)
        ):
            return None

        overlay = self.overlays[row]

        if not overlay.ready:
            return None

        return overlay

    def _selected_overlay_path(
        self,
    ):
        overlay = (
            self._selected_assignable_overlay()
        )

        if overlay is None:
            return ""

        return str(
            overlay.config_path.expanduser().resolve(
                strict=False
            )
        )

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

    def assign_default_overlay(
        self,
    ):
        if self.presentation_store is None:
            return

        overlay = self._selected_overlay_path()

        if not overlay:
            return

        try:
            self._assignment_service().assign('overlay', 'default', overlay)
        except (
            OSError,
            ValueError,
        ) as exc:
            self.status_label.setText(
                "Unable to assign overlay: "
                f"{exc}"
            )
            return

        self.status_label.setText(
            "Saved selected overlay preference as "
            "RetroVault default."
        )

    def assign_system_overlay(
        self,
    ):
        if self.presentation_store is None:
            return

        overlay = self._selected_overlay_path()

        if not overlay:
            return

        game = self._current_game()

        if game is None:
            self.status_label.setText(
                "Select a game in the Library "
                "before assigning a system overlay."
            )
            return

        try:
            platform_id = self._assignment_service().assignment_target('system', game)
        except ValueError as exc:
            self.status_label.setText(str(exc))
            return

        try:
            self._assignment_service().assign('overlay', 'system', overlay, game)
        except (
            OSError,
            ValueError,
        ) as exc:
            self.status_label.setText(
                "Unable to assign overlay: "
                f"{exc}"
            )
            return

        self.status_label.setText(
            "Saved selected overlay preference to "
            f"system {platform_id}."
        )

    def assign_game_overlay(
        self,
    ):
        if self.presentation_store is None:
            return

        overlay = self._selected_overlay_path()

        if not overlay:
            return

        game = self._current_game()

        if game is None:
            self.status_label.setText(
                "Select a game in the Library "
                "before assigning a game overlay."
            )
            return

        try:
            identity = self._assignment_service().assignment_target('game',
                game
            )

            self._assignment_service().assign('overlay', 'game', overlay, game)
        except (
            OSError,
            ValueError,
        ) as exc:
            self.status_label.setText(
                "Unable to assign overlay: "
                f"{exc}"
            )
            return

        self.status_label.setText(
            "Saved selected overlay preference to "
            f"{game.name}."
        )
