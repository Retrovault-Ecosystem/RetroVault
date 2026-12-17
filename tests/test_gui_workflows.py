"""Offscreen navigation and presentation. No emulation, core, browser or user files."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from PyQt6.QtCore import Qt, QEvent
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QAbstractScrollArea, QListWidget

from services.library.models import Game
from services.media_paks import NES, SNES
from ui.theme import apply_theme
from ui.widgets.browser_filter import BrowserFilter


def _flush(app):
    for _ in range(4):
        app.processEvents()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    for key in ('HOME', 'XDG_DATA_HOME', 'XDG_RUNTIME_DIR', 'XDG_CACHE_HOME', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME'):
        path = tmp_path / key
        path.mkdir(mode=0o700)
        monkeypatch.setenv(key, str(path))
    import app
    application = QApplication.instance() or QApplication([])
    browser = Mock()
    monkeypatch.setattr(QDesktopServices, 'openUrl', browser)
    window = app.create_window()
    apply_theme(window, window.initial_theme)
    window.resize(1024, 640)
    window.show()
    window.activateWindow()
    _flush(application)
    pages = window.pages
    library = pages.pages['Library']
    yield SimpleNamespace(window=window, pages=pages, library=library,
                          media=pages.pages['RetroVault Visuals'], sidebar=window.sidebar,
                          sync=lambda: _flush(application))
    window.close()
    window.deleteLater()
    _flush(application)
    browser.assert_not_called()


def titles(count):
    return [
        Game(f'Voyage {i:04d}', 'NES' if i % 2 else 'SNES', 1990 + i % 9,
             'Racing' if i % 3 else 'Puzzle', 'lr-fceumm' if i % 2 else 'lr-snes9x',
             rom=f'/mock/{i}.nes', favorite=i % 5 == 0, rvdb_platform_id=NES if i % 2 else SNES,
             local_file_id=f'local-file:demo-{i}')
        for i in range(count)
    ]


def assert_fits(desktop):
    desktop.sync()
    window = desktop.window
    assert (window.width(), window.height()) == (1024, 640)
    assert not [area.objectName() for area in window.findChildren(QAbstractScrollArea)
                if area.isVisible() and area.horizontalScrollBar().maximum() > 0]


def test_setup_navigation_and_both_original_frame_shortcuts(desktop):
    ui = desktop
    assert ui.pages.currentWidget() is ui.pages.pages['Settings']
    assert ui.sidebar.buttons['Settings'].isChecked()
    settings = ui.pages.currentWidget()
    assert settings.section_picker.count() >= 6
    settings.jump_to_section(settings.section_picker.count() - 1)
    settings.appearance_button.click()
    assert_fits(ui)
    assert ui.media is ui.pages.currentWidget()
    assert ui.sidebar.buttons['RetroVault Visuals'].isChecked()
    for key, platform in [('nes', NES), ('snes', SNES)]:
        ui.media.tabs.setCurrentIndex(0)
        rows = ui.media.statuses
        row = next(i for i, status in enumerate(rows) if status.asset.id == f'rvv.overlay.{key}.classic')
        ui.media.visual_list.setCurrentRow(row)
        assert ui.media.try_bezel.isVisible()
        ui.media.try_bezel.click()
        bezel = ui.media.bezels
        assert bezel.isVisible()
        assert bezel.console.currentData() == platform
        assert bezel.mode.currentData() == 'classic'
        assert bezel.saved == '' and bezel.preview.frame
        assert_fits(ui)
    for key, button in ui.sidebar.buttons.items():
        button.click()
        assert ui.pages.pages[key] is ui.pages.currentWidget()
        assert [k for k, b in ui.sidebar.buttons.items() if b.isChecked()] == [key]
        assert_fits(ui)


def test_library_keyboard_filters_and_inspector_never_launch_a_hidden_game(desktop, monkeypatch):
    ui = desktop
    lib = ui.library
    ui.pages.show_page('Library')
    lib.set_games(titles(80))
    launch = Mock()
    monkeypatch.setattr(lib.details.launch_controller, 'launch', launch)
    ui.sync()
    lib.grid.setFocus()
    ctrl = Qt.KeyboardModifier.ControlModifier
    QTest.keyClick(lib.grid, Qt.Key.Key_F, ctrl)
    assert lib.toolbar.search.hasFocus()
    QTest.keyClicks(lib.toolbar.search, '0027')
    QTest.keyClick(lib.toolbar.search, Qt.Key.Key_Return)
    assert lib.grid.hasFocus()
    assert lib.details.current_game.name == 'Voyage 0027'
    QTest.keyClick(lib.grid, Qt.Key.Key_Return)
    assert lib.details.isVisible()
    assert lib.play_bar.title.text() == 'Voyage 0027'
    QTest.keyClick(lib.grid, Qt.Key.Key_Escape)
    assert not lib.details.isVisible()
    lib.genre.setCurrentIndex(lib.genre.findText('Racing'))
    assert lib.empty.isVisible() and not lib.details.launch_button.isVisible()
    lib.empty_button.click()
    assert len(lib.grid.games) == 80 and not lib.reset_filters.isEnabled()
    lib.toolbar.favorites_only.click()
    assert all(game.favorite for game in lib.grid.games)
    assert lib.play_bar.filtered and not lib.details.launch_button.isVisible()
    lib.reset_filters.click()
    lib.grid.setFocus()
    QTest.keyClick(lib.grid, Qt.Key.Key_End)
    assert lib.grid._selection == lib.details_view.list.currentRow() == 79
    assert lib.compact_view.list.currentRow() == 79
    assert lib.grid.scroll.verticalScrollBar().value() > 0
    assert lib.details.current_game is lib.grid.games[-1]
    assert_fits(ui)
    launch.assert_not_called()


def test_busy_and_error_feedback_and_hidden_grid_reflow(desktop):
    ui = desktop
    lib = ui.library
    ui.pages.show_page('Library')
    lib.set_games(titles(1800))
    assert_fits(ui)
    assert len(lib.grid._cards) < 40
    lib._discovery_busy(True)
    lib.toolbar.refresh_status.setText('Scanning the selected folders. Please wait while we look for your games.')
    assert_fits(ui)
    assert lib.toolbar.cancel_discovery_button.isVisible()
    assert lib.toolbar.refresh_status.width() > 440
    lib._discovery_busy(False)
    lib._discovery_failed('Could not find ' + '/example/device/folder' * 9)
    assert_fits(ui)
    assert not lib.toolbar.cancel_discovery_button.isVisible()
    lib.toolbar.refresh_status.clear()
    lib.show_compact_view()
    lib.genre.setCurrentIndex(1)
    ui.sync()
    lib.show_gallery_view()
    assert_fits(ui)
    assert lib.grid.columns == 3
    lib.details.show_game(lib.grid.games[0])
    lib.play_bar.open_info()
    assert_fits(ui)
    assert 1 <= lib.grid.columns <= 2
    ui.window.resize(1560, 920)
    ui.sync()
    assert lib.grid.columns >= 4
    assert len(lib.grid._cards) < 40


def test_searching_local_resources_keeps_the_original_row_numbers(desktop):
    listing = QListWidget()
    listing.addItems(['Circular', 'Night', 'Blue Planet', 'Blue Sky'])
    form = BrowserFilter(listing, 'Find artwork')
    listing.setCurrentRow(1)
    form.edit.setText('blue')
    assert listing.currentRow() == -1
    assert [listing.isRowHidden(i) for i in range(4)] == [True, True, False, False]
    form.edit.returnPressed.emit()
    assert listing.currentRow() == 2
    form.edit.clear()
    assert listing.currentRow() == 2 and not listing.isRowHidden(1)
    listing.deleteLater()
    form.deleteLater()


def test_game_to_movie_options_and_back_uses_the_selected_console_and_only_links_with_consent(
        desktop, tmp_path, monkeypatch):
    ui = desktop
    ui.pages.show_page('Library')
    lib = ui.library
    lib.set_games(titles(7))
    lib.details.show_game(lib.grid.games[0])
    lib.play_bar.open_info()
    assert lib.details.movie_options.isVisible() and lib.details.movie_button.isHidden()
    assert lib.details.metadata.isHidden()
    lib.details.expand_profile.click()
    assert lib.details.metadata.isVisible() and lib.details.description.isVisible()
    lib.details.movie_options.click()
    assert_fits(ui)
    movies = ui.media.movies
    assert movies.isVisible() and movies.single.isVisible()
    assert movies.console.currentData() == SNES
    assert 'Voyage 0000' in movies.game_heading.text()
    assert 'Voyage 0000.mp4' in movies.game_path.text()
    path = tmp_path / 'My sample.mp4'
    path.write_bytes(b'\0\0\0\x10ftypisom\0\0\0\0')
    monkeypatch.setattr('ui.pages.media_paks.QFileDialog.getOpenFileName', lambda *a: (str(path), ''))
    movies.file.click()
    assert str(path) in movies.game_path.text()
    movies.back.click()
    assert ui.pages.currentWidget() is lib
    assert lib.details.movie_button.isVisible()
    assert lib.details.current_game is lib.grid.games[0]
    lib.details.movie_options.click()
    movies.forget.click()
    movies.back.click()
    assert lib.details.movie_button.isHidden() and path.is_file()
    lib.details.show_game(lib.grid.games[1])
    assert not lib.details.expand_profile.isChecked()
    lib.details.movie_options.click()
    assert movies.console.currentData() == NES
    movies.console.setCurrentIndex(movies.console.findData(SNES))
    assert not movies.single.isVisible()
    assert not movies.game
