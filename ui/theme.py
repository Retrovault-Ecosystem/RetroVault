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
            padding: 16px 11px 5px;
            color: #8ea9c2;
            font-size: 11px;
            letter-spacing: 1.3px;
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
    QPushButton:focus, QPushButton#PakButton:focus, QTabBar::tab:focus,
    QPushButton#LibraryWatchMovie:focus, QListWidget:focus, QPushButton#PakAction:focus {
        border-color: #94eaff;
    }
    """
