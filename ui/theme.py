from pathlib import Path

from PyQt6.QtCore import QDir

from ui.themes import PALETTES, themed
from ui.themes.visuals import visuals_stylesheet
from ui.themes.systems import systems_stylesheet
from ui.themes.playlists import playlists_stylesheet
from ui.themes.overlays import overlays_stylesheet
from ui.themes.shaders import shaders_stylesheet
from ui.themes.retroarch import retroarch_stylesheet
from ui.themes.settings import settings_stylesheet
from ui.themes.library import library_stylesheet


def apply_theme(app, key="midnight"):
    """Apply RetroVault's shared dark desktop theme."""

    QDir.setSearchPaths("vaulticons", [str(Path(__file__).parent / "themes")])
    selected = key if key in PALETTES else "midnight"
    app.setProperty("vaultTheme", selected)
    rules = (
        """
        QWidget {
            background-color: #0b1119;
            color: #e4eef9;
            font-size: 14px;
        }

        QMainWindow {
            background-color: #0b1119;
        }

        QLabel, QCheckBox, QRadioButton {
            background-color: transparent;
        }

        QToolTip {
            color: #edf6ff;
            background: #172a3e;
            border: 1px solid #395370;
            padding: 5px;
        }

        QFrame#GuideBody {
            background: #101b29; border: 1px solid #22384f; border-radius: 11px;
        }
        QLabel#GuideHeading { font-size: 23px; font-weight: 700; color: #f4f8ff; }
        QLabel#GuideTitle { font-size: 18px; font-weight: 700; color: #f4f8ff; }
        QLabel#GuideTip { color: #a7c4df; font-size: 13px; }
        QLabel#GuideNumber {
            border: 1px solid #287090; border-radius: 11px; background: #103451;
            font-weight: 700; color: #85e7ff;
        }
        QPushButton#GuideLink {
            color: #98e2ff; background: transparent;
            border: 1px solid transparent; padding: 5px;
        }
        QPushButton#GuideLink:hover, QPushButton#GuideLink:focus {
            background: #173451; border-color: #55c7e8;
        }
        QLabel#PageTitle {
            font-size: 28px;
            font-weight: 700;
        }

        QLabel#PageSubtitle {
            color: #9aa0a6;
            font-size: 15px;
        }

        QLabel#SectionTitle {
            font-size: 16px;
            font-weight: 700;
        }

        QPushButton {
            background-color: #162537;
            border: 1px solid #304761;
            border-radius: 6px;
            padding: 8px 12px;
        }

        QPushButton:hover {
            background-color: #1c344d;
            border-color: #55a7d2;
        }

        QPushButton:pressed {
            background-color: #244867;
        }

        QPushButton:disabled {
            color: #8194a8;
            background: #101b27;
            border-color: #223346;
        }

        QFrame#SetupNotice, QPushButton#ReviewSetup {
            border: 1px solid #765535;
            background: #2b231f;
            border-radius: 7px;
            color: #ffda9a;
        }
        QFrame#SetupNotice QLabel { color: #ffe4b9; font-size: 13px; }
        QPushButton#ReviewSetup { padding-right: 22px; }
        QPushButton#ReviewSetup:hover, QPushButton#ReviewSetup:focus {
            background: #443122;
            border-color: #ffd488;
        }
        QMenu {
            color: #e4eef9;
            background: #101b29;
            border: 1px solid #37516c;
            padding: 5px;
        }
        QMenu::item { padding: 9px 18px; border-radius: 4px; }
        QMenu::item:selected { background: #184365; color: #ffffff; }
        QMenu::separator { height: 1px; background: #37516c; margin: 5px; }

        QFrame#Sidebar {
            background: #101b29;
            border: none;
            border-right: 1px solid #22384e;
        }

        QFrame#Sidebar QWidget#NavigationItems,
        QFrame#Sidebar QScrollArea > QWidget {
            background: #101b29;
        }

        QLabel#VaultWordmark {
            color: #f2f9ff;
            font-size: 21px;
            font-weight: 700;
        }

        QLabel#NavHeading {
            padding: 18px 10px 3px;
            color: #8ea9c2;
            font-size: 11px;
            letter-spacing: 1.1px;
            font-weight: 700;
        }

        QPushButton#NavButton, QPushButton#ExitVault {
            min-height: 39px;
            padding: 0 9px;
            text-align: left;
            color: #d0deee;
            font-weight: 500;
            border: 1px solid transparent;
            border-radius: 7px;
            background-color: transparent;
        }
        QPushButton#QuickButton {
            text-align: left;
            background: #0b1522;
            border: 1px solid #354f67;
            color: #cbe0ee;
            padding: 8px 9px;
            font-size: 13px;
        }
        QPushButton#QuickButton:focus, QPushButton#QuickButton:hover {
            background: #17344b;
            border-color: #55c7e8;
        }
        QLineEdit#FindQuery {
            padding: 10px 12px;
            font-size: 16px;
        }

        QPushButton#NavButton:hover {
            color: #ffffff;
            background-color: #1b3046;
        }

        QPushButton#NavButton:checked {
            color: #f0fbff;
            background-color: #133955;
            border-color: #246185;
            border-left: 3px solid #55d7f2;
            padding-left: 7px;
            font-weight: 700;
        }

        QPushButton#NavButton:focus, QPushButton#ExitVault:focus {
            border-color: #7fe6ff;
        }

        QPushButton#ExitVault {
            border-color: #2a4056;
            background: #132131;
        }

        QPushButton#ExitVault:hover {
            background: #352232;
            color: #ffd6d9;
            border-color: #ba7080;
        }

        QLineEdit,
        QComboBox {
            background-color: #101b29;
            border: 1px solid #2c425b;
            border-radius: 6px;
            padding: 7px 9px;
            min-height: 22px;
        }

        QLineEdit:focus,
        QComboBox:focus {
            border-color: #55c7e8;
        }

        QComboBox::drop-down {
            border: none;
            width: 22px;
        }

        QComboBox::down-arrow {
            image: url(vaulticons:chevron.svg);
            width: 12px;
            height: 8px;
        }

        QComboBox QAbstractItemView {
            background: #132237;
            border: 1px solid #3d5a74;
            selection-background-color: #184767;
            selection-color: #ffffff;
            outline: none;
        }

        QListWidget {
            background-color: #101b29;
            alternate-background-color: #142337;
            border: 1px solid #263d57;
            border-radius: 7px;
            outline: none;
            padding: 4px;
        }

        QListWidget::item {
            border-radius: 5px;
            padding: 7px 8px;
            margin: 1px;
        }

        QListWidget::item:hover {
            background-color: #1b3047;
        }

        QListWidget::item:selected {
            background-color: #1a4f73;
            color: #ffffff;
        }

        QScrollArea {
            border: none;
            background-color: transparent;
        }

        QScrollBar:vertical {
            background: #0b1119;
            width: 12px;
            margin: 0;
        }

        QScrollBar::handle:vertical {
            background: #314960;
            min-height: 28px;
            border-radius: 5px;
        }

        QScrollBar::handle:vertical:hover {
            background: #527598;
        }

        QScrollBar::add-line:vertical,
        QScrollBar::sub-line:vertical {
            height: 0;
        }

        QScrollBar:horizontal {
            background: #0b1119;
            height: 12px;
            margin: 0;
        }

        QScrollBar::handle:horizontal {
            background: #314960;
            min-width: 28px;
            border-radius: 5px;
        }

        QScrollBar::add-line:horizontal,
        QScrollBar::sub-line:horizontal {
            width: 0;
        }
        """
        + visuals_stylesheet()
        + systems_stylesheet()
        + playlists_stylesheet()
        + overlays_stylesheet()
        + shaders_stylesheet()
        + retroarch_stylesheet()
        + settings_stylesheet()
        + library_stylesheet()
        + media_stylesheet()
        + workspace_stylesheet()
    )
    stylesheet = themed(rules, selected)
    if app.styleSheet() != stylesheet:
        app.setStyleSheet(stylesheet)


def media_stylesheet():
    return """
    QFrame#SettingsHeader { border-bottom: 1px solid #263d57; }
    QWidget#SettingsScrollContent QGroupBox#SettingsControllerGroup {
        border: 1px solid #305478;
        border-radius: 10px;
        background: #101b29;
        margin-top: 14px;
        padding: 21px 14px 14px 14px;
    }
    QGroupBox#SettingsControllerGroup::title {
        color: #8ce9ff;
        subcontrol-origin: margin;
        subcontrol-position: top left;
        left: 14px;
        padding: 4px 8px;
        background: #101b29;
        font-weight: 700;
    }
    QGroupBox#SettingsControllerGroup QGroupBox {
        border: 1px solid #305478;
        margin-top: 14px;
        padding: 15px 10px 12px;
        border-radius: 7px;
    }
    QGroupBox#SettingsControllerGroup QGroupBox::title {
        subcontrol-origin: margin;
        subcontrol-position: top left;
        left: 10px;
        padding: 2px 6px;
        background: #101b29;
    }
    QTabWidget#ControllerTabs::pane { border: 1px solid #354967; border-radius: 7px; }
    QTabWidget#ControllerTabs QTabBar::tab {
        background-color: #162537;
        border: 1px solid #305478;
        border-bottom: 0;
        padding: 8px 15px;
    }
    QTabWidget#ControllerTabs QTabBar::tab:selected { background: #1a4f73; }
    QTabWidget#PakTabs::pane {
        border: none;
        border-top: 1px solid #2c425b;
        margin-top: 0;
    }
    QCheckBox#MediaCheck { spacing: 8px; padding: 4px; font-weight: 600; }
    QCheckBox#MediaCheck::indicator {
        width: 16px; height: 16px;
        border: 2px solid #7592ac;
        border-radius: 5px;
        background-color: #0b1119;
    }
    QCheckBox#MediaCheck::indicator:checked {
        background-color: #55c7e8;
        border-color: #baf4ff;
    }
    QCheckBox#MediaCheck::indicator:focus, QCheckBox#MediaCheck::indicator:hover {
        border-color: #e9fbff;
    }
    QTabWidget#PakTabs QTabBar::tab {
        background: transparent;
        border: none;
        border-bottom: 3px solid transparent;
        padding: 12px 15px;
        color: #abc1d6;
        font-weight: 600;
    }
    QTabWidget#PakTabs QTabBar::tab:hover {
        background: #152639;
        color: #edf6ff;
    }
    QTabWidget#PakTabs QTabBar::tab:selected {
        border-bottom: 3px solid #55c7e8;
        color: #e9f8ff;
        background: #102236;
        border-top-left-radius: 6px;
        border-top-right-radius: 6px;
    }
    QTabWidget#PakTabs QLabel#PageTitle, QLabel#PakTitle {
        font-size: 21px;
        font-weight: 700;
    }
    QTabWidget#PakTabs QLabel#PageSubtitle, QLabel#PakBody {
        font-size: 14px;
        color: #b6c9df;
    }
    QFrame#PakPanel {
        background: #101b29;
        border: 1px solid #263d57;
        border-radius: 12px;
    }
    QSlider#MenuVolume::groove:horizontal { height: 6px; border-radius: 3px; background: #263d57; }
    QSlider#MenuVolume::sub-page:horizontal { background: #55c7e8; border-radius: 3px; }
    QSlider#MenuVolume::handle:horizontal {
        width: 16px; margin: -5px 0; background: #ecfaff; border-radius: 8px;
    }
    QSlider#MenuVolume::handle:horizontal:disabled, QSlider#MenuVolume::sub-page:horizontal:disabled {
        background: #557084;
    }
    QLabel#PakKicker, QLabel#PakNotice {
        font-size: 13px;
        color: #7fdbec;
        background: #102737;
        border-radius: 6px;
        padding: 7px 12px;
    }
    QLabel#PakNotice[warning="true"] {
        background: #39281e;
        color: #ffc99c;
    }
    QLabel#PakPath {
        background: #0b1119;
        border-radius: 6px;
        padding: 8px;
        color: #c8daee;
    }
    QPushButton#PakAction:enabled, QPushButton#LibraryWatchMovie:enabled {
        background-color: #55c7e8;
        color: #06131c;
        border: 1px solid #55c7e8;
        font-weight: 700;
    }
    QPushButton#PakAction:hover:enabled, QPushButton#LibraryWatchMovie:hover:enabled {
        background: #91e0f6;
    }
    QPushButton#DownloadCategory:checked {
        color: #06131c;
        background: #55c7e8;
        border: 1px solid #8ce1f6;
        font-weight: 700;
    }
    QPushButton#DownloadCategory:focus {
        border: 1px solid #ecfaff;
    }
    QDialog#MediaSources QLabel#SourceHeading {
        color: #e9f8ff;
        font-weight: 700;
        font-size: 16px;
        padding: 2px 2px 5px;
    }
    QScrollArea#SourceChoices, QScrollArea#SourceChoices > QWidget > QWidget {
        background-color: #101b29;
        border: none;
    }
    QScrollArea#SourceChoices QCheckBox#MediaCheck {
        padding: 7px 8px;
        border-radius: 7px;
        color: #e4eef9;
    }
    QScrollArea#SourceChoices QCheckBox#MediaCheck:hover { background: #112b40; }
    QScrollArea#SourceChoices QCheckBox#MediaCheck:checked {
        color: #d4f8ff;
        background: #16435d;
    }
    QScrollArea#SourceChoices QCheckBox#MediaCheck:disabled { color: #8a9cb1; }
    QListWidget#EmuMoviesFiles {
        background-color: #101b29;
        border: 1px solid #263d57;
        border-radius: 10px;
        padding: 4px;
    }
    QListWidget#EmuMoviesFiles::item {
        color: #d9e8f5;
        padding: 7px 9px;
        border-radius: 6px;
        border: 1px solid transparent;
    }
    QListWidget#EmuMoviesFiles::item:hover { background: #112b40; }
    QListWidget#EmuMoviesFiles::item:selected {
        background: #16435d;
        color: #ffffff;
        border: 1px solid #55c7e8;
    }
    QListWidget#EmuMoviesFiles::indicator {
        width: 15px;
        height: 15px;
        border-radius: 4px;
        border: 1px solid #8fa7c4;
        background: #0b1119;
    }
    QListWidget#EmuMoviesFiles::indicator:checked {
        background: #55c7e8;
        border: 1px solid #8ce1f6;
    }
    QPushButton:focus, QPushButton#PakButton:focus, QTabBar::tab:focus,
    QPushButton#LibraryWatchMovie:focus, QListWidget:focus, QPushButton#PakAction:focus {
        border-color: #94eaff;
    }
    """


def workspace_stylesheet():
    return """
    QFrame#WorkspaceTop {
        background-color: #101b29; border: none; border-bottom: 1px solid #22384e;
        min-height: 60px; max-height: 60px;
    }
    QWidget#WorkspaceIdentity, QWidget#WorkspaceActions, QWidget#ActionGroup,
    QWidget#LibraryActions { background-color: transparent; border: none; }
    QFrame#VaultBrand {
        background-color: transparent; border: none; border-right: 1px solid #22384e;
    }
    QLabel#WorkspaceTitle { color: #f2f9ff; font-size: 23px; font-weight: 700; }
    QPushButton#WorkspaceHelp {
        border: 1px solid #35526c; border-radius: 17px; background-color: #142638;
        padding: 0 14px; min-height: 33px; color: #d2e8fa; font-size: 13px;
        font-weight: 600;
    }
    QPushButton#WorkspaceHelp:hover, QPushButton#WorkspaceHelp:focus {
        border-color: #55c7e8; color: #f9fcff; background-color: #133955;
    }
    QFrame#WorkspaceStrip {
        background-color: #0e1824; border: none; border-bottom: 1px solid #22384e;
        min-height: 48px; max-height: 48px;
    }
    QTabBar#WorkspaceTabs { background: transparent; border: none; }
    QTabBar#WorkspaceTabs::tab {
        color: #adc4db; border: none; background: transparent;
        border-top: 2px solid transparent; border-bottom: 3px solid transparent;
        min-height: 43px; padding: 0 13px; font-size: 14px; font-weight: 600;
    }
    QTabBar#WorkspaceTabs[media="true"]::tab { padding: 0 8px; font-size: 13px; }
    QTabBar#WorkspaceTabs::tab:hover { background: #172a3e; color: #e9f8ff; }
    QTabBar#WorkspaceTabs::tab:selected {
        color: #eafaff; background: #133047; border-bottom-color: #55c7e8;
    }
    QTabBar#WorkspaceTabs:focus::tab:selected { border-top-color: #7fe6ff; }
    QFrame#Sidebar[narrow="true"] QPushButton {
        text-align: center; padding-right: 0; padding-left: 0;
    }
    QFrame#Sidebar[narrow="true"] QPushButton#NavButton:checked {
        border: 1px solid #55c7e8;
    }
    QWidget#WorkspaceActions QPushButton {
        font-size: 13px; min-height: 32px; padding: 0 10px; font-weight: 600;
    }
    QWidget#WorkspaceActions QPushButton#AddGames:enabled {
        background: #165a7c; border-color: #358bb4; color: #f5fbff;
    }
    QWidget#WorkspaceActions QPushButton#AddGames:enabled:hover {
        background: #1d7396; border-color: #72e6ff;
    }
    QWidget#WorkspaceActions QPushButton:focus { border-color: #83e4ff; }
    QWidget#WorkspaceActions QLabel#LibrarySubtitle { color: #a6bdd5; padding-right: 6px; }
    QTabWidget#PakTabs[merged="true"]::pane { border: none; }
    QWidget#LibraryToolbar QPushButton { padding: 0 7px; }
    QWidget#CoreCenter { background-color: #0b131e; }
    QScrollArea#CoreScroll, QScrollArea#CoreScroll > QWidget > QWidget {
        background-color: #0b131e; border: 0;
    }
    QLabel#CoreTitle { font-size: 22px; font-weight: 700; color: #edf6ff; }
    QLabel#CoreName { font-size: 19px; font-weight: 700; color: #edf6ff; }
    QLabel#CoreHeading { font-size: 16px; font-weight: 700; color: #eaf6ff; }
    QLabel#CoreStrong { font-size: 14px; font-weight: 600; color: #d5f5ff; }
    QLabel#CoreText, QLabel#CorePin, QLabel#CoreCount {
        font-size: 13px; color: #b5cbe0; background-color: transparent;
    }
    QLabel#CorePin { font-size: 12px; }
    QFrame#CorePanel, QListWidget#CoreList {
        background-color: #101d2b; border: 1px solid #243e56; border-radius: 10px;
    }
    QListWidget#CoreList {
        padding: 5px; color: #cddef1; font-size: 14px; outline: 0;
    }
    QListWidget#CoreList::item { padding: 9px 10px; border-radius: 6px; margin: 1px; }
    QListWidget#CoreList::item:hover { background: #1a3046; color: #f3faff; }
    QListWidget#CoreList::item:selected { background: #16415c; color: #f3fdff; }
    QListWidget#CoreList:focus { border-color: #52c5df; }
    QPushButton#CoreAction, QPushButton#CorePrimary {
        min-height: 32px; padding: 0 12px; font-size: 13px; font-weight: 600;
        border-radius: 7px; color: #ddedf9; background: #192c40; border: 1px solid #335574;
    }
    QPushButton#CorePrimary:enabled { background: #155678; color: #f3faff; border-color: #3489ad; }
    QPushButton#CorePrimary:disabled { color: #90a5bb; background: #172535; border-color: #2e4357; }
    QPushButton#CoreAction:focus, QPushButton#CoreAction:hover,
    QPushButton#CorePrimary:enabled:focus, QPushButton#CorePrimary:enabled:hover {
        background: #19698b; border-color: #73defa; color: white;
    }
    QLabel#CoreFeedback {
        font-size: 14px; background: #102e43; border-radius: 7px; padding: 10px; color: #cdf3ff;
    }
    """
