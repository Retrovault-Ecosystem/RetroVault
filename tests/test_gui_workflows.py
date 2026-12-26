"""Offscreen navigation and presentation. No emulation, core, browser or user files."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from PyQt6.QtCore import Qt, QEvent
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication, QAbstractScrollArea, QListWidget

from services.library.models import Game
from services.media_paks import NES, SNES
from ui.theme import apply_theme
from ui.widgets.browser_filter import BrowserFilter
from services.emulators.play_setup import inspect_setup, target
from services.emulators.models import DIRECT, RETROARCH, SNES9X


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


def _wait_for_inventory(desktop):
    from PyQt6.QtCore import QThreadPool
    desktop.sync()
    assert QThreadPool.globalInstance().waitForDone(5000)
    desktop.sync()


def test_finder_searches_local_titles_and_metadata_without_searching_rom_paths():
    from services.library.query import find_games, search_entry
    snes, nes, also = titles(3)
    snes.name = 'The Sky Racers'
    nes.name = 'Ský-Race'
    nes.publisher = 'Northern Lights'
    nes.developer = 'Ember Studio'
    nes.rom = '/not-searchable/private.nes'
    also.name = 'Sky Race Two'
    entries = [search_entry(g) for g in (snes, also, nes)]
    assert find_games(entries, 'SKYRACE') == [nes, also, snes]
    assert find_games(entries, 'sky race 1991 stu lights') == [nes]
    assert find_games(entries, 'nes sky') == [nes]
    assert find_games(entries, 'nintendo puzzle snes') == [snes]
    assert find_games(entries, 'private') == []
    assert not find_games(entries, '!!!')


@pytest.mark.parametrize('view', ['gallery', 'details', 'compact'])
def test_quick_find_cancel_and_show_from_settings_in_each_view(desktop, monkeypatch, view):
    ui, lib, finder = desktop, desktop.library, desktop.window.finder
    games = titles(60)
    lib.set_games(games)
    ui.pages.show_page('Library')
    getattr(lib, 'show_' + view + '_view')()
    lib.toolbar.search.setText('0005')
    lib.toolbar.search.setFocus()
    ui.sync()
    launch = Mock()
    monkeypatch.setattr(lib.details.launch_controller, 'launch', launch)
    QTest.keyClick(lib.toolbar.search, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
    ui.sync()
    assert finder.isVisible() and finder.query.hasFocus()
    QTest.keyClicks(finder.query, '003')
    assert finder.results.model().games == games[3:4] + games[30:40]
    assert 'clear' in finder.hint.text()
    QTest.keyClick(finder.query, Qt.Key.Key_Escape)
    ui.sync()
    assert not finder.isVisible() and lib.toolbar.search.text() == '0005'
    ui.pages.show_page('Settings')
    ui.sidebar.quick.click()
    ui.sync()
    assert finder.query.text() == ''
    QTest.keyClicks(finder.query, '005')
    QTest.keyClick(finder.query, Qt.Key.Key_Down)
    QTest.keyClick(finder.query, Qt.Key.Key_Down)
    QTest.keyClick(finder.query, Qt.Key.Key_Return)
    ui.sync()
    assert lib.isVisible() and not lib.toolbar.search.text()
    assert lib.details.isVisible() and lib.details.current_game is games[51]
    assert lib.grid._selection == lib.compact_view.list.currentRow() == lib.details_view.list.currentRow() == 51
    assert_fits(ui)
    launch.assert_not_called()


def test_quick_find_requires_new_selection_after_catalog_refresh(desktop):
    ui, lib, finder = desktop, desktop.library, desktop.window.finder
    ui.pages.show_page('Library')
    games = titles(16)
    games[1].artwork = 'already-linked.png'
    games[1].variants = games[2:4]
    lib.set_games(games)
    _wait_for_inventory(ui)
    finder.begin()
    finder.scope.setCurrentIndex(finder.scope.findData('editions'))
    assert finder.results.model().games == [games[1]]
    finder.scope.setCurrentIndex(finder.scope.findData('artwork'))
    assert len(finder.results.model().games) == 15
    finder.scope.setCurrentIndex(finder.scope.findData('setup'))
    assert finder.results.model().games == games
    finder.scope.setCurrentIndex(finder.scope.findData('favorites'))
    assert finder.results.model().games == games[::5]
    finder.query.setText('0010')
    replacement = titles(16)
    lib.set_games(replacement)
    _wait_for_inventory(ui)
    assert not finder.inspect.isEnabled() and finder.results.currentRow() == -1
    QTest.keyClick(finder.query, Qt.Key.Key_Return)
    assert finder.isVisible()
    QTest.keyClick(finder.query, Qt.Key.Key_Down)
    finder.inspect.click()
    assert lib.details.current_game is replacement[10]
    assert not finder.isVisible()
    lib.toolbar.search.setText('0010')
    finder.begin()
    finder.query.setText('0010')
    finder.inspect.click()
    assert lib.toolbar.search.text() == '0010'


def test_quick_find_cancels_and_restarts_partial_index(desktop):
    lib, finder = desktop.library, desktop.window.finder
    lib.set_games(titles(2001))
    finder.begin()
    finder.query.setText('2000')
    assert finder._indexer.isActive() and not finder.inspect.isEnabled()
    finder._extend()
    assert len(finder._entries) == 1000
    finder.reject()
    assert not finder._indexer.isActive()
    lib.set_games([])
    finder.begin()
    assert not finder._entries and not finder.inspect.isEnabled()
    assert 'Add games' in finder.summary.text()


def test_local_setup_checks_only_the_requested_backend_and_matching_core(tmp_path):
    library = titles(2)
    snes, nes = map(target, library)
    config = {'retroarch': {'executable': str(tmp_path / 'absent'), 'cores': {'directory': str(tmp_path)}}}
    issues = inspect_setup([nes, snes, nes], config, {})
    assert len(issues) == 2 and all(i.backend == DIRECT and 'RetroArch' not in i.help for i in issues.values())
    config['emulation'] = {'preferred_player': RETROARCH}
    config['retroarch']['executable'] = '/usr/bin/true'
    (tmp_path / 'other_libretro.so').write_bytes(b'inert')
    (tmp_path / 'snes9x_libretro.so').write_bytes(b'inert')
    issues = inspect_setup([nes, snes], config, {})
    assert set(issues) == {nes} and 'FCEUmm' in issues[nes].summary
    (tmp_path / 'fceumm_libretro.so').write_bytes(b'')
    assert 'folder' in inspect_setup([nes], config, {})[nes].summary
    (tmp_path / 'fceumm_libretro.so').write_bytes(b'inert')
    assert not inspect_setup([nes, snes], config, {})
    (tmp_path / 'duplicate').mkdir()
    (tmp_path / 'duplicate/fceumm_libretro.so').write_bytes(b'other')
    assert 'Several' in inspect_setup([nes], config, {})[nes].summary
    config['emulation'] = {'libretro_direct_platforms': [NES], 'snes_backend': SNES9X}
    config['retroarch']['executable'] = ''
    issues = inspect_setup([nes, snes], config, {NES: (False, 'Core unavailable')})
    assert issues[nes].backend == DIRECT and 'FCEUmm' in issues[nes].summary
    assert issues[snes].backend == SNES9X and 'Snes9x' in issues[snes].summary
    assert all('RetroArch' not in i.help for i in issues.values())
    issues = inspect_setup([nes], config, {NES: (False, 'Manager unavailable')})
    assert 'needed' not in issues[nes].summary
    config['emulation']['snes9x_executable'] = '/usr/bin/true'
    assert not inspect_setup([nes, snes], config, {NES: (True, 'Available')})
    issues = inspect_setup([nes], config, {NES: (False, 'Installed desktop core has unsafe metadata')})
    assert 'verified' in issues[nes].help and 'needed' not in issues[nes].summary


def test_setup_cancel_drops_partial_catalog_matches(tmp_path):
    from services.retroarch.core_resolver import CoreResolver
    (tmp_path/'fceumm_libretro.so').write_bytes(b'inert')
    (tmp_path/'folder').mkdir()
    (tmp_path/'folder/fceumm_libretro.so').write_bytes(b'duplicate')
    resolver = CoreResolver({'retroarch': {'cores': {'directory': str(tmp_path)}}})
    canceled = Mock(side_effect=(False, False, True))
    result = resolver.resolve('lr-fceumm', NES, canceled=canceled)
    assert not result.path and 'canceled' in result.message
    assert resolver.resolve('lr-fceumm', NES).status == 'ambiguous'


def test_setup_notices_follow_imported_system_and_never_launch_or_download(desktop, monkeypatch):
    ui = desktop
    lib, setup = ui.library, ui.window.play_setup
    settings = ui.pages.pages['Settings']
    systems = ui.pages.pages['Systems']
    launch, download = Mock(), Mock()
    monkeypatch.setattr(lib.details.launch_controller, 'launch', launch)
    monkeypatch.setattr(settings, '_request_core', download)
    config = {'retroarch': {'executable': '/usr/bin/true', 'cores': {'directory': ''}},
              'emulation': {'preferred_player': RETROARCH}}
    monkeypatch.setattr(settings.config_loader, 'load', lambda: config)
    monkeypatch.setattr(lib.details.launch_controller.config_loader, 'load', lambda: config)
    ui.pages.show_page('Library')
    games = titles(4)
    lib.set_games(games)
    lib.details.show_game(games[1])
    _wait_for_inventory(ui)
    assert lib.setup_button.isHidden() and lib.setup_button.text() == 'Setup · 2'
    assert len(setup.issues) == 2 and lib.genre.isHidden()
    next(action for action in setup.menu.actions() if action.text() == 'Show affected games').trigger()
    ui.sync()
    assert ui.window.finder.isVisible() and ui.window.finder.scope.currentData() == 'setup'
    assert ui.window.finder.results.model().games == games
    ui.window.finder.reject()
    notice = lib.play_bar.notice
    assert notice.isVisible() and notice.issue.backend == RETROARCH
    assert 'FCEUmm' in notice.message.text()
    notice.open.click()
    assert settings.isVisible() and settings.runtime_group.visibleRegion().rectCount()
    ui.pages.show_page('Systems')
    systems.search_input.setText('Nintendo')
    for i in range(systems.system_list.count()):
        item = systems.system_list.item(i)
        if item.data(Qt.ItemDataRole.UserRole) == NES:
            assert not item.icon().isNull() and 'RetroArch' in item.toolTip()
            systems.system_list.setCurrentItem(item)
            break
    else:
        pytest.fail('NES was not found after filtering systems')
    assert systems.setup_notice.isVisible() and 'RetroArch' in systems.setup_notice.message.text()
    previous = setup._scan
    lib.set_games([])
    _wait_for_inventory(ui)
    setup._publish(previous, {target(games[0]): object()})
    assert not setup.issues and systems.setup_notice.isHidden()
    assert item.icon().isNull() and item.toolTip() == ''
    assert lib.setup_button.isHidden()
    config['emulation']['libretro_direct_platforms'] = [NES]
    settings.managed_checks[NES] = False, 'Core unavailable'
    lib.set_games([games[1]])
    ui.pages.show_page('Library')
    lib.details.show_game(games[1])
    _wait_for_inventory(ui)
    assert notice.isVisible() and 'FCEUmm' in notice.message.text()
    assert 'RetroArch' not in notice.message.text()
    notice.open.click()
    assert settings.isVisible() and settings.managed_group.visibleRegion().rectCount()
    assert settings.settings_scroll.verticalScrollBar().value() == max(0, settings.managed_group.y() - 10)
    settings.play_setup_changed.emit()
    assert 'Core unavailable' in lib.details.backend_note.text()
    settings.managed_checks[NES] = True, 'Available'
    settings.play_setup_changed.emit()
    _wait_for_inventory(ui)
    assert lib.setup_button.isHidden() and notice.isHidden()
    assert 'Core unavailable' not in lib.details.backend_note.text()
    ui.pages.show_page('Library')
    lib.play_bar.open_info()
    ui.sync()
    assert lib.details.display_button.isVisible()
    file_id = games[1].local_file_id
    games[1].local_file_id = ''
    lib.details.display_button.click()
    assert lib.isVisible() and not ui.media.bezels.isVisible()
    lib.details.refresh_backend()
    assert not lib.details.display_button.isEnabled()
    games[1].local_file_id = file_id
    lib.details.refresh_backend()
    lib.details.display_button.click()
    assert ui.media.bezels.isVisible() and ui.media.bezels.console.currentData() == NES
    assert ui.media.bezels.edition == games[1].local_file_id
    assert_fits(ui)
    ui.media.bezels.back.click()
    assert lib.isVisible() and lib.details.current_game is games[1]
    assert not ui.media.bezels.edition
    assert_fits(ui)
    launch.assert_not_called()
    download.assert_not_called()


def test_artwork_from_game_info_opens_the_local_folder_editor_without_writing(desktop):
    from pathlib import Path
    from ui.library.widgets.game_card import CoverPreview
    lib, ui = desktop.library, desktop
    ui.pages.show_page('Library')
    settings = ui.pages.pages['Settings']
    original = settings.config_loader.load()
    game = titles(1)[0]
    game.rom = '/mock/' + 'the long title ' * 10 + '(USA).7z'
    lib.set_games([game])
    lib.grid._pick(game)
    lib.play_bar.open_info()
    lib.details.art_button.click()
    ui.sync()
    preview = lib.details.findChild(CoverPreview)
    assert preview.isVisible() and preview.image.text() == '🎮'
    preview.filename.selectAll()
    assert preview.filename.isReadOnly() and preview.filename.selectedText() == Path(game.rom).stem + '.png'
    preview.settings.click()
    ui.sync()
    assert settings.isVisible() and settings.artwork_directory_edit.visibleRegion().rectCount()
    assert settings.config_loader.load() == original


def test_compact_window_keeps_the_selected_cover_in_view_and_all_routes_accessible(desktop):
    ui, lib = desktop, desktop.library
    ui.window.resize(800, 600)
    lib.set_games(titles(50))
    _wait_for_inventory(ui)
    assert ui.sidebar.width() < 90
    for name, button in ui.sidebar.buttons.items():
        assert button.accessibleName() and not button.shortcut().isEmpty()
        button.click()
        ui.sync()
        assert ui.pages.pages[name].isVisible()
        tabs = ui.window.workspaces.tabs[name]
        for index in range(tabs.count()):
            assert tabs.rect().contains(tabs.tabRect(index))
            QTest.mouseClick(tabs, Qt.MouseButton.LeftButton, pos=tabs.tabRect(index).center())
            ui.sync()
            assert tabs.currentIndex() == index and button.isChecked()
            assert ui.window.width() == 800 and ui.window.height() == 600
            assert not [area.objectName() for area in ui.window.findChildren(QAbstractScrollArea)
                        if area.isVisible() and area.horizontalScrollBar().maximum() > 0]
    ui.pages.show_page('Library')
    ui.sync()
    wanted = lib.grid.games[1]
    lib.grid._pick(wanted)
    lib.play_bar.open_info()
    ui.sync()
    assert lib.grid.columns == 1
    assert lib.grid._cards[id(wanted)].visibleRegion().rectCount()
    ui.window.resize(1280, 800)
    ui.sync()
    assert ui.sidebar.buttons['Library'].text() == 'Game Library'
    assert ui.sidebar.buttons['Settings'].shortcut().toString() == 'Ctrl+,'
    assert lib.toolbar.search.minimumWidth() == 180
    assert lib.grid._cards[id(wanted)].visibleRegion().rectCount()


def test_each_workspace_opens_complete_views_with_one_centered_help_button(desktop):
    ui, shell = desktop, desktop.window.workspaces
    window, lib = ui.window, ui.library
    lib.set_games(titles(12))
    _wait_for_inventory(ui)
    settings = ui.pages.pages['Settings']
    before = settings.config_loader.load()
    packs = 'RetroVault Visuals'
    views = {
        'Library': [('Games', lib), ('Systems', ui.pages.pages['Systems']),
                    ('Playlists', ui.pages.pages['Playlists']), ('Catalog', ui.pages.pages['Catalog'])],
        packs: [('Media Packs', ui.media.packs), ('Artwork', ui.media.artwork), ('Themes', ui.media.themes),
                ('Bezels', ui.media.bezels), ('Overlays', ui.pages.pages['Overlays']),
                ('Filters', ui.pages.pages['Shaders']), ('Videos', ui.media.movies),
                ('Sounds', ui.media.sounds), ('Creators', ui.media.creators)],
        'Settings': [('Settings', settings), ('Core Manager', ui.pages.pages['Core Manager']),
                     ('RetroArch Cores', ui.pages.pages['RetroArch'])],
    }
    assert list(shell.tabs) == list(ui.sidebar.buttons) == list(views)
    assert shell.help.accessibleName() == 'How do I…?' and not ui.sidebar.isAncestorOf(shell.help)
    for width in (1280, 800):
        window.resize(width, 660)
        for workspace, choices in views.items():
            ui.sidebar.buttons[workspace].click()
            ui.sync()
            tabs = shell.tabs[workspace]
            assert [k for k, t in shell.tabs.items() if t.isVisible()] == [workspace]
            assert tabs.count() == len(choices)
            for index, (title, panel) in enumerate(choices):
                assert tabs.accessibleTabName(index) == title and tabs.tabToolTip(index)
                assert tabs.rect().contains(tabs.tabRect(index))
                QTest.mouseClick(tabs, Qt.MouseButton.LeftButton, pos=tabs.tabRect(index).center())
                ui.sync()
                assert [w for _, w in choices if w.isVisible()] == [panel]
                assert window.width() == width and shell.help.isVisible()
                assert abs(shell.help.mapTo(window, shell.help.rect().center()).x() - width / 2) <= 1
                assert not ui.media.tabs.tabBar().isVisible()
                assert settings.section_picker.isVisible() == (panel is settings)
                assert lib.reset_filters.isVisible() == (panel is lib)
                assert lib.toolbar.bulk_import_button.isVisible() == (panel is lib)
                assert lib.genre.isHidden() and lib.setup_button.isHidden()
                if workspace == packs:
                    action = ui.pages.currentWidget().studio_button
                    assert [b for b in shell.studio.values() if b.isVisible()] == [action]
                    assert ui.media.artwork_button.isVisible() and ui.media.downloads_button.isVisible()
    assert settings.config_loader.load() == before


def test_live_tabs_keep_search_and_selection_and_follow_existing_shortcuts(desktop, monkeypatch):
    ui, lib = desktop, desktop.library
    systems = ui.pages.pages['Systems']
    lists = ui.pages.pages['Playlists']
    packs = 'RetroVault Visuals'
    shell = ui.window.workspaces
    ui.window.resize(1280, 760)
    lib.set_games(titles(30))
    _wait_for_inventory(ui)
    lib.toolbar.search.setText('Voyage 002')
    game = lib.grid.games[2]
    lib.grid._pick(game)
    family = [lib.grid.games[0], game]
    monkeypatch.setattr(lists.controller, 'collection_names', lambda: ['Arcade', 'Family'])
    monkeypatch.setattr(lists.controller, 'collection_games', lambda name: family if name == 'Family' else [])
    lib.toolbar.search.setFocus()

    def press(key, modifier=Qt.KeyboardModifier.ControlModifier):
        QTest.keyClick(QApplication.focusWidget() or ui.window, key, modifier)
        # A button shortcut animates before emitting clicked. The tabs use
        # QShortcut directly and settle without that animation.
        for button in ui.sidebar.buttons.values():
            if button.isDown():
                assert QSignalSpy(button.clicked).wait(1000)
        ui.sync()

    press(Qt.Key.Key_PageDown)
    assert systems.isVisible() and systems.system_list.isVisible()
    systems.search_input.setText('Atari')
    press(Qt.Key.Key_PageDown)
    assert lists.isVisible() and lists.create_button.isVisible()
    lists.collection_list.setCurrentRow(1)
    lists.list_filter.edit.setText('Voyage')
    lists.game_list.setCurrentRow(1)
    assert lists.details.current_game is game
    press(Qt.Key.Key_PageUp)
    assert systems.search_input.text() == 'Atari'
    press(Qt.Key.Key_PageUp)
    assert lib.isVisible() and lib.toolbar.search.text() == 'Voyage 002' and lib.details.current_game is game
    assert lib.reset_filters.isEnabled() and lib.caption.text() == '10 of 30 games'
    lib.reset_filters.click()
    assert len(lib.grid.games) == 30 and not lib.reset_filters.isEnabled()
    family.reverse()
    for number, route in enumerate(('Library', 'Systems', 'Playlists', 'Overlays', packs, 'Shaders', 'RetroArch'), 1):
        press(getattr(Qt.Key, f'Key_{number}'), Qt.KeyboardModifier.AltModifier)
        assert ui.pages.currentWidget() is ui.pages.pages[route]
        tabs = shell.tabs[shell.current]
        assert tabs.tabData(tabs.currentIndex()) == route
        assert ui.sidebar.buttons[shell.current].isChecked()
    press(Qt.Key.Key_Comma)
    assert shell.current == 'Settings' and ui.pages.pages['Settings'].section_picker.isVisible()
    assert lists.list_filter.edit.text() == 'Voyage' and lists.selected_collection() == 'Family'
    assert lists.game_list.currentRow() == 0 and lists.details.current_game is game
    family.remove(game)
    ui.pages.show_page('Playlists')
    assert lists.game_list.currentRow() == -1 and lists.details.current_game is None
    ui.pages.show_page('Shaders')
    ui.pages.pages['Shaders'].media_button.click()
    assert ui.media.creators.isVisible()
    tabs = shell.tabs[packs]
    assert tabs.tabData(tabs.currentIndex()) == 'Creators'
    ui.media.tabs.setCurrentWidget(ui.media.bezels)
    assert tabs.tabData(tabs.currentIndex()) == 'Bezels'


def test_try_existing_overlay_is_preview_only_and_rechecks_the_file(desktop, tmp_path):
    from PyQt6.QtGui import QImage, QPainter
    ui, lib = desktop, desktop.library
    overlays, bezel = ui.pages.pages['Overlays'], ui.media.bezels
    ui.pages.show_page('Library')
    games = titles(2)
    lib.set_games(games)
    lib.details.show_game(games[0])
    picture = QImage(640, 360, QImage.Format.Format_ARGB32)
    picture.fill(Qt.GlobalColor.transparent)
    with QPainter(picture) as painter:
        painter.fillRect(0, 0, 80, 360, Qt.GlobalColor.blue)
        painter.fillRect(560, 0, 80, 360, Qt.GlobalColor.red)
    assert picture.save(str(tmp_path/'picture.png'))
    setup = tmp_path/'Fixture.cfg'
    setup.write_text('overlays=1\noverlay0_overlay="picture.png"\noverlay0_descs="0"\n')
    ui.pages.show_page('Overlays')
    overlays.set_directory(tmp_path)
    overlays.overlay_list.setCurrentRow(0)
    assert overlays.try_bezel.isVisible()
    before = bezel.preferences.config()
    overlays.try_bezel.click()
    assert bezel.isVisible() and bezel.console.currentData() == SNES
    assert bezel.edition is None and bezel.preview.frame.opening.width() == 480
    assert bezel.preferences.config() == before and bezel.apply.isEnabled()
    ui.pages.show_page('Overlays')
    setup.write_text('overlays=1\noverlay0_overlay="picture.png"\noverlay0_descs="2"\n')
    overlays.try_bezel.click()
    assert bezel.isVisible() and bezel.preview.frame is None
    assert not bezel.apply.isEnabled() and 'Could not use' in bezel.status.text()
    assert bezel.preferences.config() == before


def test_setup_navigation_and_both_original_frame_shortcuts(desktop):
    ui = desktop
    assert ui.pages.currentWidget() is ui.library
    assert ui.sidebar.buttons['Library'].isChecked() and ui.library.empty_button.isVisible()
    ui.sidebar.buttons['Settings'].click()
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
        ui.media.show_packs()
        ui.media.shelf.cards['local/Nintendo ' + key.upper()].click()
        assert ui.media.included.isVisible()
        rows = ui.media.statuses
        assert len(rows) == 2 and all(f'.{key}.' in s.asset.id for s in rows)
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


def test_first_visit_offers_a_single_folder_and_reuses_discovery(desktop, monkeypatch, tmp_path):
    from PyQt6.QtWidgets import QFileDialog
    ui, lib = desktop, desktop.library
    assert ui.pages.currentWidget() is lib
    assert lib.empty_button.isVisible() and lib.toolbar.isHidden()
    assert lib.genre.isHidden() and lib.reset_filters.isHidden()
    assert lib.welcome_icon.pixmap() and not lib.welcome_icon.pixmap().isNull()
    choose = Mock(side_effect=['', str(tmp_path / 'My games')])
    begin = Mock()
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', choose)
    monkeypatch.setattr(lib.discovery_jobs, 'request', begin)
    lib.empty_button.click()
    begin.assert_not_called()
    assert lib.empty_button.isVisible()
    lib.welcome_help.click()
    ui.sync()
    assert ui.window.guide.current == 'add'
    ui.window.guide.go.click()
    begin.assert_called_once_with('import', str(tmp_path / 'My games'))
    lib._discovery_busy(True)
    assert lib.toolbar.cancel_discovery_button.isVisible() and lib.empty_button.isHidden()
    lib._discovery_failed('This folder is offline.')
    lib._discovery_busy(False)
    assert lib.toolbar.refresh_status.isVisible()
    lib.set_games(titles(4))
    ui.sync()
    assert lib.toolbar.isVisible() and lib.reset_filters.isVisible()
    assert lib.genre.isHidden() and lib.setup_button.isHidden()
    assert lib.toolbar.bulk_import_button.isVisible()
    assert lib.empty.isHidden()


def test_guide_shortcuts_and_search_dont_play_or_change_settings(desktop, monkeypatch):
    ui, lib, guide = desktop, desktop.library, desktop.window.guide
    launch = Mock()
    monkeypatch.setattr(lib.details.launch_controller, 'launch', launch)
    settings = ui.pages.pages['Settings']
    before = settings.config_loader.load()
    QTest.keyClick(ui.window, Qt.Key.Key_F1)
    ui.sync()
    assert guide.isVisible() and guide.current == 'add'
    for query in ('F5', 'F8', 'save states', 'slots'):
        guide.search.setText(query)
        assert guide.current == 'state'
        steps = ' '.join(line.text() for _, line in guide.lines)
        assert all(term in steps for term in ('replaces', 'F5', 'F6', 'F7', 'F8'))
    for term, topic in [('gamepad', 'buttons'), ('box art', 'covers'),
                        ('resume', 'state'), ('install', 'setup'), ('game pad', 'buttons')]:
        guide.search.setText(term)
        assert guide.current == topic, term
    guide.search.setText('no-such-help-text')
    assert guide.go.isHidden() and guide.current is None
    guide.search.clear()
    QTest.keyClick(guide, Qt.Key.Key_Escape)
    assert not guide.isVisible() and ui.pages.currentWidget() is lib
    ui.pages.show_page('Systems')
    ui.window.workspaces.help.click()
    assert guide.current == 'systems'
    guide.reject()
    assert settings.config_loader.load() == before
    launch.assert_not_called()


def test_all_help_topics_navigate_without_side_effects(desktop, monkeypatch):
    from ui.widgets.play_guide import TOPICS
    from ui.pages.artwork import ArtworkDialog
    from PyQt6.QtWidgets import QFileDialog
    ui = desktop
    ui.window.resize(800, 560)
    ui.sync()
    assert ui.sidebar.navigation.verticalScrollBar().maximum() == 0
    help_button = ui.window.workspaces.help
    assert help_button.visibleRegion().boundingRect().height() == help_button.height()
    guide = ui.window.guide
    settings = ui.pages.pages['Settings']
    before = settings.config_loader.load()
    pick = Mock(return_value='')
    launch = Mock()
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', pick)
    monkeypatch.setattr(ui.library.details.launch_controller, 'launch', launch)
    destinations = {'play': 'Library', 'add': 'Library', 'save': 'Library', 'state': 'Library', 'disks': 'Library',
                    'setup': 'Settings', 'buttons': 'Settings', 'folders': 'Settings', 'cores': 'Core Manager',
                    'covers': 'Library', 'systems': 'Systems', 'lists': 'Playlists', 'catalog': 'Catalog',
                    'media': 'RetroVault Visuals', 'frame': 'RetroVault Visuals', 'studio': 'RetroVault Visuals'}
    assert set(TOPICS) == set(destinations)
    for topic, page in destinations.items():
        guide.show_topic(topic)
        ui.sync()
        assert guide.go.isVisible() and guide.current == topic
        assert guide.scroll.horizontalScrollBar().maximum() == 0
        assert all(label.isVisible() and label.text() for badge, label in guide.lines)
        guide.go.click()
        ui.sync()
        assert ui.pages.currentWidget() is ui.pages.pages[page], topic
        if topic == 'covers':
            art = QApplication.activeModalWidget()
            assert isinstance(art, ArtworkDialog)
            art.reject()
        if topic == 'studio':
            studio = ui.window.media_studio.dialog
            assert studio is QApplication.activeModalWidget()
            studio.reject()
        if topic == 'frame':
            assert ui.media.tabs.currentWidget() is ui.media.bezels
        if page == 'Settings':
            group = {'setup': settings.managed_group, 'folders': settings.library_group,
                     'buttons': settings.controller_settings}[topic]
            assert group.visibleRegion().rectCount() > 0, topic
    assert not ui.window.artwork_jobs.worker and not ui.library.discovery_jobs.busy
    assert settings.config_loader.load() == before
    pick.assert_called_once()
    launch.assert_not_called()


def test_full_offline_system_menu_covers_sources_and_preserves_platform_ids(desktop):
    from services.retroarch.system_index import FAMILIES, CORE_NAMES
    menu = desktop.pages.pages['Systems'].system_list
    rows = list(menu.entries.values())
    sources = [collection for row in rows for collection in row.collections]
    keys = {k for row in rows for k in row.cores}
    assert len(rows) == len(menu.rows) == 224
    assert len(sources) == len(set(sources)) == 194
    assert keys == set(CORE_NAMES) and len(keys) == 351
    assert {entry.key for entry in rows if entry.key.startswith('platform.')} == set(
        desktop.pages.pages['Systems']._local_platforms)
    assert len(menu.headers) == len(FAMILIES) == 28
    assert sum(not menu.item(i).isHidden() for i in range(menu.count())) == len(FAMILIES)
    assert list(row[0] for row in FAMILIES['Atari'][:3]) == ['Atari 2600', 'Atari 5200', 'Atari 7800']


def test_families_collapse_search_and_restore_the_selected_console(desktop):
    ui = desktop
    ui.pages.show_page('Systems')
    page = ui.pages.currentWidget()
    menu = page.system_list
    header = menu.headers['Atari']
    menu.scrollToItem(header)
    ui.sync()
    QTest.mouseClick(menu.viewport(), Qt.MouseButton.LeftButton,
                     pos=menu.visualItemRect(header).center())
    assert page.name_label.text() == 'Atari 2600'
    assert not menu.rows['platform.atari.7800'].isHidden()
    assert menu.rows[NES].isHidden()
    menu.setCurrentItem(menu.rows['platform.atari.7800'])
    for text, key in [('NES', NES), ('Super Famicom', SNES), ('Megadrive', 'platform.sega.genesis'),
                      ('FCEUmm', NES), ('Atari 5200', 'platform.atari.5200'),
                      ('PS1', 'libretro.sony.playstation')]:
        page.search_input.setText(text)
        assert menu.currentItem() is menu.rows[key], text
        assert not menu.rows[key].isHidden()
    page.search_input.setText('no console has this name')
    assert menu.currentItem() is None and page.name_label.text() == 'No systems found'
    page.reset_filter.click()
    assert page.name_label.text() == 'Atari 7800'
    QTest.keyClick(menu, Qt.Key.Key_Left)
    assert menu.currentItem() is header
    assert menu.rows['platform.atari.7800'].isHidden()
    QTest.keyClick(menu, Qt.Key.Key_Right)
    assert page.name_label.text() == 'Atari 2600'
    menu.setCurrentItem(menu.headers['Nintendo'])
    QTest.keyClick(menu, Qt.Key.Key_Return)
    assert menu.currentItem() is menu.rows[NES]
    assert menu.rows['platform.atari.2600'].isHidden()
    assert_fits(ui)


def test_system_reference_entries_cannot_launch_or_reuse_library_actions(desktop, monkeypatch):
    ui = desktop
    ui.pages.show_page('Systems')
    page = ui.pages.currentWidget()
    games = titles(3)
    monkeypatch.setattr(page, 'games_provider', lambda: games)
    monkeypatch.setattr(page, 'statistics_provider',
                        lambda key: dict(games=1, favorites=1, recent=1, collections=1))
    page.refresh_page()
    page.category_filter.setCurrentIndex(page.category_filter.findData('local'))
    assert {key for key, item in page.system_list.rows.items() if not item.isHidden()} == {NES, SNES}
    assert page.view_library_button.isEnabled()
    messages = []
    for signal in (page.library_requested, page.library_favorites_requested,
                   page.library_recent_requested, page.library_collections_requested):
        signal.connect(messages.append)
    page.reset_filter.click()
    for search in ('PlayStation 2', 'Nintendo Switch'):
        page.search_input.setText(search)
        assert page.library_panel.isHidden() and page.add_games.isHidden()
        assert page.library_collections_value.text() == '—'
        assert 'can’t start' in page.id_label.text()
        assert page.modules.isVisible() == (search != 'Nintendo Switch')
        if search == 'Nintendo Switch':
            assert 'No matching core' in page.retroarch_value.text()
        for request in (page._request_library, page._request_library_collections,
                        page._request_library_favorites, page._request_library_recent):
            request()
    assert messages == []
    page.reset_filter.click()
    assert_fits(ui)
