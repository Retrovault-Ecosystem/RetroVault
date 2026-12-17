import sys

from PyQt6.QtWidgets import QApplication, QMessageBox
from config import ConfigLoader
from services.startup import check_startup

from ui.main_window import MainWindow
from ui.theme import apply_theme


def create_window(*, managed_libretro=None, desktop_trial=False):
    """Share the per-game desktop worker without selecting it for any console."""
    if managed_libretro is None:
        from services.emulators.trial_runtime import TrialRuntime
        managed_libretro = TrialRuntime()
    elif desktop_trial:
        raise ValueError('Choose one managed Library authority.')

    window = MainWindow(managed_libretro=managed_libretro)
    if desktop_trial:
        window.setWindowTitle('RetroVault · Desktop Trial')
    return window


def main(*, managed_libretro=None, desktop_trial=False):

    app = QApplication(sys.argv)
    # Match each window to its own application-menu entry on Wayland.
    app.setDesktopFileName('retrovault-trial' if desktop_trial else 'retrovault')
    # Only the trial reads its separate console opt-ins. The regular app
    # continues to select backends from runtime.json, defaulting to RetroArch.
    ConfigLoader.desktop_trial = desktop_trial
    report = check_startup()
    if report.errors:
        QMessageBox.critical(None, "Startup configuration error",
                             "\n".join(report.errors) + "\nThe files have not been changed. Correct them and restart.")
        return 1
    try:
        window = create_window(managed_libretro=managed_libretro, desktop_trial=desktop_trial)
    except (OSError, ValueError) as exc:
        QMessageBox.critical(None, "Startup error", str(exc) + "\nUser settings have not been reset.")
        return 1
    if report.warnings:
        window.statusBar().showMessage(" | ".join(report.warnings))
    app.installEventFilter(window)
    app.aboutToQuit.connect(window.shutdown_runtime)

    # Style the completed widget tree once, before its first display.
    # Styling thousands of library widgets as they are reparented during
    # construction repeatedly recalculates the same stylesheet rules.
    apply_theme(app, window.initial_theme)

    # RetroVault is a desktop-first application whose primary
    # Library workspace benefits from the complete available
    # screen area. Ask the native window manager for a genuine
    # maximized window instead of merely constructing a large
    # normal-state window.
    window.showMaximized()

    sys.exit(
        app.exec()
    )


if __name__ == "__main__":
    raise SystemExit(main())
