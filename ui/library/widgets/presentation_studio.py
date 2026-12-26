from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from services.library.presentation_studio import (
    LibraryPresentationStudioService,
)


class TVAdjustments:
    """Shared, bounded controls for the approved RetroVault TV filters."""

    def _build_tuning_ui(self, root, *, scope=None):
        self.tuning_panel = QWidget()
        layout = QGridLayout(self.tuning_panel)
        heading = QLabel("Built-in TV filter  ·  Changes apply next time you play")
        heading.setWordWrap(True)
        layout.addWidget(heading, 0, 0, 1, 3)
        self.tuning_scope = QComboBox(self.tuning_panel)
        self.tuning_scope.setAccessibleName('Where to apply TV settings')
        self.tuning_scope.addItem("This game", "games")
        self.tuning_scope.addItem("This system", "systems")
        self.tuning_control = QComboBox()
        self.tuning_mode = QComboBox()
        self.tuning_control.setAccessibleName('TV picture setting')
        self.tuning_mode.setAccessibleName('How to set this value')
        for label, value in (("Use default", "inherit"), ("Built-in look", "approved"), ("Set a value", "custom")):
            self.tuning_mode.addItem(label, value)
        self.tuning_value = QDoubleSpinBox()
        self.tuning_value.setAccessibleName('Custom TV setting')
        self.tuning_value.setDecimals(2)
        self.tuning_value.setSingleStep(0.05)
        self.tuning_apply = QPushButton("Save adjustment")
        self.tuning_reset = QPushButton("Restore TV look")
        self.tuning_reset.setToolTip("Use the built-in picture settings for this entire selection. "
                                     "Other media choices stay as they are.")
        self.tuning_status = QLabel()
        self.tuning_status.setWordWrap(True)
        if scope is None:
            for col, widget in enumerate((self.tuning_scope, self.tuning_control, self.tuning_mode)):
                layout.addWidget(widget, 1, col)
            self.tuning_scope.currentIndexChanged.connect(self._scope_text)
        else:
            self.tuning_scope.setCurrentIndex(self.tuning_scope.findData(scope))
            self.tuning_scope.hide()
            layout.addWidget(self.tuning_control, 1, 0, 1, 2)
            layout.addWidget(self.tuning_mode, 1, 2)
        self._scope_text()
        layout.addWidget(self.tuning_value, 2, 0)
        layout.addWidget(self.tuning_apply, 2, 1)
        layout.addWidget(self.tuning_reset, 2, 2)
        layout.addWidget(self.tuning_status, 3, 0, 1, 3)
        root.addWidget(self.tuning_panel)
        self.tuning_control.currentIndexChanged.connect(self._load_tuning_control)
        self.tuning_scope.currentIndexChanged.connect(self._load_tuning_control)
        self.tuning_mode.currentIndexChanged.connect(
            lambda: self.tuning_value.setEnabled(self.tuning_mode.currentData() == 'custom'))
        self.tuning_apply.clicked.connect(self._save_tuning)
        self.tuning_reset.clicked.connect(self._reset_tuning)
        self.tuning_panel.setVisible(False)

    def _scope_text(self):
        self.tuning_mode.setItemText(0, 'Follow system' if self.tuning_scope.currentData() == 'games'
                                     else 'Use default')

    def _tuning_available(self):
        decision = getattr(self.current_state, 'launch_decision', None)
        return bool(self.current_game and decision and decision.available and decision.package)

    def _refresh_tuning(self):
        enabled = self._tuning_available()
        self.tuning_panel.setVisible(enabled)
        if not enabled:
            return
        try:
            state = self.service.visual_tuning_state(self.current_game)
            previous = self.tuning_control.currentData()
            self.tuning_control.blockSignals(True)
            self.tuning_control.clear()
            for control in state['controls']:
                self.tuning_control.addItem(control.label, control.key)
            index = self.tuning_control.findData(previous)
            self.tuning_control.setCurrentIndex(max(0, index))
            self.tuning_control.blockSignals(False)
            self._load_tuning_control()
        except (OSError, ValueError) as exc:
            self.tuning_panel.setEnabled(False)
            self.tuning_status.setText(str(exc))

    def _load_tuning_control(self):
        if self.current_game is None or self.tuning_control.currentData() is None:
            return
        try:
            state = self.service.visual_tuning_state(self.current_game)
            key = self.tuning_control.currentData()
            control = next(c for c in state['controls'] if c.key == key)
            values = state[self.tuning_scope.currentData()]
            mode = 'inherit' if key not in values else 'approved' if values[key] is None else 'custom'
            self.tuning_mode.setCurrentIndex(self.tuning_mode.findData(mode))
            self.tuning_value.setRange(control.minimum, control.maximum)
            self.tuning_value.setValue(values.get(key) if mode == 'custom' else control.suggested)
            self.tuning_value.setEnabled(mode == 'custom')
            value = state['effective'].get(key)
            source = 'game' if key in state['games'] else 'system' if key in state['systems'] else 'built-in'
            look = 'built-in look' if value is None else str(value)
            self.tuning_status.setText(f"{control.label}  ·  {look} ({source})")
            self.tuning_panel.setEnabled(True)
        except (OSError, ValueError, StopIteration) as exc:
            self.tuning_status.setText(str(exc))

    def _check_tuning(self):
        if not self._tuning_available():
            raise ValueError('This game does not use a supported TV filter.')

    def _save_tuning(self):
        try:
            self._check_tuning()
            self.service.set_visual_adjustment(self.current_game, self.tuning_scope.currentData(),
                self.tuning_control.currentData(), self.tuning_mode.currentData(), self.tuning_value.value())
            self.refresh()
        except (OSError, ValueError) as exc:
            self.tuning_status.setText(f"Adjustment not saved: {exc}")

    def _reset_tuning(self):
        try:
            self._check_tuning()
            self.service.restore_approved_visuals(self.current_game, self.tuning_scope.currentData())
            self.refresh()
        except (OSError, ValueError) as exc:
            self.tuning_status.setText(f"Reset not saved: {exc}")


class PresentationStudio(QWidget, TVAdjustments):
    """
    Compact Library-native view of the effective RVV presentation.

    This surface intentionally edits no filesystem assets and performs
    no manual shader/overlay composition.  It reflects the authoritative
    Presentation Composition result used by launch.
    """

    def __init__(
        self,
        presentation_store=None,
        presentation_resolver_provider=None,
        parent=None,
    ):
        super().__init__(
            parent
        )

        self.setObjectName(
            "LibraryPresentationStudio"
        )

        self.setMinimumWidth(
            0
        )

        self.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Preferred,
        )

        self.service = LibraryPresentationStudioService(
            presentation_store=presentation_store,
            presentation_resolver_provider=(
                presentation_resolver_provider
            ),
        )

        self.current_game = None
        self.current_state = None

        self.eyebrow = QLabel(
            "RVV PRESENTATION"
        )
        self.eyebrow.setObjectName(
            "LibraryPresentationEyebrow"
        )

        self.title = QLabel(
            "Presentation Studio"
        )
        self.title.setObjectName(
            "LibraryPresentationTitle"
        )

        self.status = QLabel(
            "Select a game to inspect its visual presentation."
        )
        self.status.setObjectName(
            "LibraryPresentationStatus"
        )
        self.status.setWordWrap(
            True
        )

        self.source_caption = QLabel(
            "Effective source"
        )
        self.source_caption.setObjectName(
            "LibraryPresentationCaption"
        )

        self.source_value = QLabel(
            "—"
        )
        self.source_value.setObjectName(
            "LibraryPresentationValue"
        )

        self.overlay_caption = QLabel(
            "Overlay / Bezel"
        )
        self.overlay_caption.setObjectName(
            "LibraryPresentationCaption"
        )

        self.overlay_value = QLabel(
            "RetroArch Default"
        )
        self.overlay_value.setObjectName(
            "LibraryPresentationValue"
        )
        self.overlay_value.setWordWrap(
            True
        )
        self.overlay_value.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        self.shader_caption = QLabel(
            "Shader / Filter"
        )
        self.shader_caption.setObjectName(
            "LibraryPresentationCaption"
        )

        self.shader_value = QLabel(
            "RetroArch Default"
        )
        self.shader_value.setObjectName(
            "LibraryPresentationValue"
        )
        self.shader_value.setWordWrap(
            True
        )
        self.shader_value.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        self.assets_label = QLabel(
            "EFFECTIVE VISUAL STACK"
        )
        self.assets_label.setObjectName(
            "LibraryPresentationSection"
        )

        self.actions_label = QLabel(
            "GAME OVERRIDES"
        )
        self.actions_label.setObjectName(
            "LibraryPresentationSection"
        )

        self.game_override = QLabel(
            "No game-specific visual override"
        )
        self.game_override.setObjectName(
            "LibraryPresentationOverride"
        )

        self.use_overlay_button = QPushButton(
            "Use Current Overlay for Game"
        )
        self.use_overlay_button.setObjectName(
            "LibraryPresentationAssignOverlay"
        )
        self.use_overlay_button.clicked.connect(
            self.assign_current_overlay
        )

        self.clear_overlay_button = QPushButton(
            "Clear Game Overlay"
        )
        self.clear_overlay_button.setObjectName(
            "LibraryPresentationClearOverlay"
        )
        self.clear_overlay_button.clicked.connect(
            self.clear_game_overlay
        )

        self.use_shader_button = QPushButton(
            "Use Current Shader for Game"
        )
        self.use_shader_button.setObjectName(
            "LibraryPresentationAssignShader"
        )
        self.use_shader_button.clicked.connect(
            self.assign_current_shader
        )

        self.clear_shader_button = QPushButton(
            "Clear Game Shader"
        )
        self.clear_shader_button.setObjectName(
            "LibraryPresentationClearShader"
        )
        self.clear_shader_button.clicked.connect(
            self.clear_game_shader
        )

        self.action_hint = QLabel(
            "Pin the effective visual stack to this game, "
            "or clear an existing game override."
        )
        self.action_hint.setObjectName(
            "LibraryPresentationHint"
        )
        self.action_hint.setWordWrap(
            True
        )

        self.refresh_button = QPushButton(
            "Refresh Presentation"
        )
        self.refresh_button.setObjectName(
            "LibraryPresentationRefresh"
        )
        self.refresh_button.clicked.connect(
            self.refresh
        )

        for button in (
            self.use_overlay_button,
            self.clear_overlay_button,
            self.use_shader_button,
            self.clear_shader_button,
            self.refresh_button,
        ):
            button.setMinimumHeight(
                32
            )
            button.setSizePolicy(
                QSizePolicy.Policy.Preferred,
                QSizePolicy.Policy.Fixed,
            )

        self._build_ui()
        self.set_game(
            None
        )

    def _build_ui(self):
        root = QVBoxLayout(
            self
        )

        root.setContentsMargins(
            14,
            14,
            14,
            14,
        )
        root.setSpacing(
            8
        )

        root.addWidget(
            self.eyebrow
        )
        root.addWidget(
            self.title
        )
        root.addWidget(
            self.status
        )

        root.addWidget(
            self.assets_label
        )

        panel = QFrame()
        panel.setObjectName(
            "LibraryPresentationPanel"
        )

        grid = QGridLayout(
            panel
        )
        grid.setContentsMargins(
            12,
            12,
            12,
            12,
        )
        grid.setHorizontalSpacing(
            12
        )
        grid.setVerticalSpacing(
            8
        )

        grid.addWidget(
            self.source_caption,
            0,
            0,
        )
        grid.addWidget(
            self.source_value,
            0,
            1,
        )

        grid.addWidget(
            self.overlay_caption,
            1,
            0,
        )
        grid.addWidget(
            self.overlay_value,
            1,
            1,
        )

        grid.addWidget(
            self.shader_caption,
            2,
            0,
        )
        grid.addWidget(
            self.shader_value,
            2,
            1,
        )

        grid.setColumnStretch(
            1,
            1,
        )

        root.addWidget(
            panel
        )

        root.addWidget(
            self.actions_label
        )

        root.addWidget(
            self.game_override
        )

        root.addWidget(
            self.action_hint
        )

        # The Game Details inspector is intentionally narrow.
        # Keep each presentation action on its own row so the
        # complete label remains readable without forcing the
        # inspector wider than its viewport.
        overlay_actions = QVBoxLayout()
        overlay_actions.setSpacing(
            6
        )
        overlay_actions.addWidget(
            self.use_overlay_button
        )
        overlay_actions.addWidget(
            self.clear_overlay_button
        )

        shader_actions = QVBoxLayout()
        shader_actions.setSpacing(
            6
        )
        shader_actions.addWidget(
            self.use_shader_button
        )
        shader_actions.addWidget(
            self.clear_shader_button
        )

        utility_actions = QHBoxLayout()
        utility_actions.addStretch(
            1
        )
        utility_actions.addWidget(
            self.refresh_button
        )
        utility_actions.addStretch(
            1
        )

        root.addLayout(
            overlay_actions
        )
        root.addLayout(
            shader_actions
        )
        root.addLayout(
            utility_actions
        )

        self._build_tuning_ui(root)

    @staticmethod
    def _display_asset(value):
        if not value:
            return "RetroArch Default"

        text = str(value)

        if text.startswith(
            "retro-vault://"
        ):
            return text

        try:
            path = Path(
                text
            )

            if path.name:
                return path.name
        except (
            TypeError,
            ValueError,
        ):
            pass

        return text

    def _sync_action_state(self):
        self._refresh_tuning()
        has_game = (
            self.current_game is not None
        )

        state = self.current_state

        has_effective_overlay = bool(
            state is not None
            and state.overlay
        )

        has_effective_shader = bool(
            state is not None
            and state.shader
        )

        has_game_overlay = bool(
            state is not None
            and state.game_profile.overlay
        )

        has_game_shader = bool(
            state is not None
            and state.game_profile.shader
        )

        self.use_overlay_button.setEnabled(
            has_game
            and has_effective_overlay
        )

        self.use_shader_button.setEnabled(
            has_game
            and has_effective_shader
        )

        self.clear_overlay_button.setEnabled(
            has_game
            and has_game_overlay
        )

        self.clear_shader_button.setEnabled(
            has_game
            and has_game_shader
        )

        self.refresh_button.setEnabled(
            has_game
        )

    def clear(self):
        self.current_game = None
        self.current_state = None

        self.source_value.setText(
            "—"
        )
        self.overlay_value.setText(
            "RetroArch Default"
        )
        self.shader_value.setText(
            "RetroArch Default"
        )
        self.game_override.setText(
            "No game-specific visual override"
        )
        self.status.setText(
            "Select a game to inspect its visual presentation."
        )
        self._sync_action_state()

    def set_game(
        self,
        game,
    ):
        self.current_game = game

        if game is None:
            self.clear()
            return

        self.refresh()

    def _action_error(
        self,
        action,
        exc,
    ):
        self.status.setText(
            f"{action}: {exc}"
        )

    def assign_current_overlay(self):
        game = self.current_game
        state = self.current_state

        if game is None or state is None:
            return

        overlay = state.overlay

        if not overlay:
            self.status.setText(
                "No effective overlay is available to assign."
            )
            return

        try:
            self.service.assign_game_overlay(
                game,
                overlay,
            )
        except (
            OSError,
            TypeError,
            ValueError,
            RuntimeError,
        ) as exc:
            self._action_error(
                "Unable to assign game overlay",
                exc,
            )
            return

        self.refresh()

        self.status.setText(
            "Current effective overlay assigned "
            "as this game's override."
        )

    def assign_current_shader(self):
        game = self.current_game
        state = self.current_state

        if game is None or state is None:
            return

        shader = state.shader

        if not shader:
            self.status.setText(
                "No effective shader is available to assign."
            )
            return

        try:
            self.service.assign_game_shader(
                game,
                shader,
            )
        except (
            OSError,
            TypeError,
            ValueError,
            RuntimeError,
        ) as exc:
            self._action_error(
                "Unable to assign game shader",
                exc,
            )
            return

        self.refresh()

        self.status.setText(
            "Current effective shader assigned "
            "as this game's override."
        )

    def clear_game_overlay(self):
        game = self.current_game

        if game is None:
            return

        try:
            self.service.clear_game_overlay(
                game
            )
        except (
            OSError,
            TypeError,
            ValueError,
            RuntimeError,
        ) as exc:
            self._action_error(
                "Unable to clear game overlay",
                exc,
            )
            return

        self.refresh()

        self.status.setText(
            "Game overlay override cleared."
        )

    def clear_game_shader(self):
        game = self.current_game

        if game is None:
            return

        try:
            self.service.clear_game_shader(
                game
            )
        except (
            OSError,
            TypeError,
            ValueError,
            RuntimeError,
        ) as exc:
            self._action_error(
                "Unable to clear game shader",
                exc,
            )
            return

        self.refresh()

        self.status.setText(
            "Game shader override cleared."
        )

    def refresh(self):
        game = self.current_game

        if game is None:
            self.clear()
            return

        try:
            state = self.service.state_for(
                game
            )
        except Exception as exc:
            self.current_state = None

            self.source_value.setText(
                "Unavailable"
            )
            self.overlay_value.setText(
                "Unavailable"
            )
            self.shader_value.setText(
                "Unavailable"
            )
            self.game_override.setText(
                "Presentation state could not be resolved."
            )
            self.status.setText(
                f"Presentation unavailable: {exc}"
            )
            return

        self.current_state = state

        if state.backend == 'snes9x':
            from services.emulators.models import STANDALONE_NOTICE
            self.source_value.setText(state.source_label)
            self.overlay_value.setText('Not applied by this backend')
            self.shader_value.setText('Not applied by this backend')
            self.game_override.setText('Saved RetroArch preferences retained.')
            self.status.setText(STANDALONE_NOTICE)
            self._sync_action_state()
            for button in (self.use_overlay_button, self.use_shader_button,
                           self.clear_overlay_button, self.clear_shader_button):
                button.setEnabled(False)
            return

        self.source_value.setText(
            state.source_label
        )

        self.overlay_value.setText(
            self._display_asset(
                state.overlay
            )
        )

        self.shader_value.setText(
            self._display_asset(
                state.shader
            )
        )

        if state.launch_decision is not None:
            decision = state.launch_decision
            origin = "; ".join(f"{field.title()}: {source}" for field, source in decision.sources)
            if not decision.available:
                self.game_override.setText("Saved preferences retained. " + origin)
                self.status.setText("Launch presentation unavailable: " + decision.error)
            elif decision.authority == "system bezel":
                self.game_override.setText("Using the RetroVault system bezel. Your other choices stay saved.")
                self.status.setText("Preview or turn it off in Media → Bezels.")
            elif decision.authority == "production package":
                self.game_override.setText("The qualified platform package controls launch visuals. "
                                           "Saved preferences are retained. " + origin)
                self.status.setText("Showing the overlay and shader selected for launch.")
            else:
                self.game_override.setText(origin)
                self.status.setText("Showing the presentation selected for launch.")
            self._sync_action_state()
            if decision.authority == "production package":
                self.use_overlay_button.setEnabled(False)
                self.use_shader_button.setEnabled(False)
            return

        if state.has_game_override:
            self.game_override.setText(
                "Game-specific presentation override active"
            )
        elif state.has_system_override:
            self.game_override.setText(
                "Using the system presentation assignment"
            )
        else:
            self.game_override.setText(
                "No game-specific visual override"
            )

        self._sync_action_state()

        name = str(
            getattr(
                game,
                "name",
                "",
            )
            or getattr(
                game,
                "title",
                "",
            )
            or "Selected game"
        )

        self.status.setText(
            f"{name} is using the authoritative "
            "RetroVault presentation composition."
        )
