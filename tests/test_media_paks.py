"""Desktop media must be opt-in, recoverable, and independent from game settings."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from PyQt6.QtCore import QBuffer, QIODevice, QObject, Qt, QRect, QUrl, pyqtSignal
from PyQt6.QtNetwork import QNetworkReply, QNetworkRequest
from PyQt6.QtGui import QImage, QPainter, QColor, QDesktopServices
from PyQt6.QtWidgets import QApplication, QFileDialog

from config import ConfigLoader
from services.library.models import Game
from services.emulators.models import MASTER_SYSTEM, MSX
from services.media_paks import (
    BEZEL_SYSTEMS, CLASSIC, DISPLAY_SYSTEMS, MOVIE_SYSTEMS,
    CONSOLES, GENESIS, MAX_CLIP_BYTES, MediaPreferences, NES, SNES, PICTURES, Picture, SOURCES, THEMES,
    find_movie, frame_id, game_display, movie_folder, read_local_frame, start_fullscreen, theme_id,
)
from services.settings.service import SettingsService
from ui.pages.media_paks import bind_media
from ui.pages.visuals_page import NativeVisualsPage
from ui.theme import apply_theme
from ui.widgets.media_preview import Bezel


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    monkeypatch.setenv('XDG_DATA_HOME', str(tmp_path / 'data'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    app = QApplication.instance() or QApplication([])
    # Scope theme changes to this panel. Other modules can retain hundreds of
    # unrelated top-level windows in the same QApplication for an entire suite.
    runtime = tmp_path/'runtime.json'
    initial = {'note': 'keep me', 'media_paks': {'future': 42}, 'library': {'display': {'card_size': 'large'}},
               'emulation': {'other': 'original'}}
    runtime.write_text(json.dumps(initial))
    settings = SettingsService(config_loader=ConfigLoader(runtime_file=runtime))
    prefs = MediaPreferences(settings)
    browser = Mock(return_value=True)
    monkeypatch.setattr(QDesktopServices, 'openUrl', browser)
    yield SimpleNamespace(app=app, runtime=runtime, settings=settings, prefs=prefs, browser=browser)
    after = json.loads(runtime.read_text())
    assert after['media_paks'].pop('future') == 42
    assert {key: value for key, value in after.items() if key != 'media_paks'} == {
        key: value for key, value in initial.items() if key != 'media_paks'}


@pytest.fixture
def paks(profile, monkeypatch):
    service = Mock()
    service.native_assets.return_value = []
    page = NativeVisualsPage(native_visual_service=service)
    runtime = Mock()
    navigate = Mock()
    bind_media(page, profile.settings, runtime, navigate)
    monkeypatch.setattr("ui.pages.media_paks.apply_theme", lambda app, key: apply_theme(page, key))
    apply_theme(page)
    page.resize(870, 620)
    page.show()
    profile.app.processEvents()
    yield SimpleNamespace(ui=page, runtime=runtime, navigate=navigate)
    page.close()
    page.deleteLater()


def png(middle=True, visible=True):
    image = QImage(640, 360, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent if not visible else QColor('#ebc036'))
    with QPainter(image) as painter:
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        if middle:
            painter.fillRect(120, 30, 400, 300, Qt.GlobalColor.transparent)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, 'PNG')
    return bytes(buffer.data())


def game(console=NES):
    return Game('Moon Run', CONSOLES[console], 1993, 'Adventure', '', rom='/example/Moon Run (US).nes',
                rvdb_platform_id=console)


@pytest.mark.parametrize('key', THEMES)
def test_theme_preview_persistence_and_cancel(profile, paks, key):
    page, app = paks.ui, profile.app
    page.tabs.setCurrentWidget(page.themes)
    page.themes.tiles[key].click()
    app.processEvents()
    assert page.property('vaultTheme') == key
    assert 'theme' not in json.loads(profile.runtime.read_text())['media_paks']
    page.themes.apply.click()
    assert theme_id(profile.prefs.config()) == key
    page.themes.tiles['ember' if key != 'ember' else 'lagoon'].click()
    page.tabs.setCurrentWidget(page.creators)
    assert page.property('vaultTheme') == key
    assert theme_id(profile.prefs.config()) == key
    profile.browser.assert_not_called()


def test_theme_failure_reverts_and_keeps_config(profile, paks, monkeypatch):
    original = profile.runtime.read_bytes()
    monkeypatch.setattr(profile.settings.config_writer, 'update', Mock(side_effect=OSError('disk full')))
    page = paks.ui
    page.tabs.setCurrentWidget(page.themes)
    page.themes.tiles['ember'].click()
    page.themes.apply.click()
    assert 'disk full' in page.themes.status.text()
    assert page.property('vaultTheme') == 'midnight'
    assert profile.runtime.read_bytes() == original
    assert theme_id({'media_paks': {'theme': 'http://invalid'}}) == 'midnight'


def test_only_named_pages_open_by_explicit_click(profile, paks):
    page = paks.ui
    before = profile.runtime.read_bytes()
    assert [page.tabs.tabText(i) for i in range(page.tabs.count())] == [
        'Media Packs', 'Artwork', 'Themes', 'Bezels', 'Videos', 'Sounds', 'Creators']
    for i in range(page.tabs.count()):
        page.tabs.setCurrentIndex(i)
        profile.app.processEvents()
        assert page.tabs.tabToolTip(i)
    profile.browser.assert_not_called()
    assert set(page.creators.links) == {'orionsangel', 'duimon', 'duimon_frames', 'emumovies'}
    for key, button in page.creators.links.items():
        assert 'browser' in button.toolTip()
        button.click()
        assert profile.browser.call_args.args[0].toString() == SOURCES[key]
    for i, key in enumerate(CONSOLES):
        page.movies.console.setCurrentIndex(i)
        assert 'gameplay' in page.movies.link.toolTip()
        page.movies.link.click()
        assert profile.browser.call_args.args[0].toString() == SOURCES[key]
    page.creators.browse('https://invalid.example')
    assert profile.browser.call_count == len(SOURCES)
    assert profile.runtime.read_bytes() == before


@pytest.mark.parametrize('console,fmt', [(NES, (355, 100, 1206, 762)), (SNES, (438, 71, 1044, 783)),
                                         (GENESIS, (312, 80, 1296, 770))])
def test_classic_frame_geometry_follows_console_and_next_launch(profile, paks, console, fmt):
    ready = paks.ui.bezels
    ready.console.setCurrentIndex(ready.console.findData(console))
    ready.mode.setCurrentIndex(1)
    assert ready.preview.frame.opening.getRect() == fmt
    paks.runtime.set_desktop_frame.assert_not_called()
    ready.apply.click()
    assert frame_id(profile.prefs.config(), console) == 'classic'
    assert paks.runtime.set_desktop_frame.call_args.args[0] == console
    assert paks.runtime.set_desktop_frame.call_args.args[1].opening.getRect() == fmt
    assert frame_id(profile.prefs.config(), GENESIS if console == NES else NES) == ''
    ready.mode.setCurrentIndex(0)
    ready.apply.click()
    paks.runtime.set_desktop_frame.assert_called_with(console, None)
    assert not frame_id(profile.prefs.config(), console)


def test_system_frames_expose_only_the_artwork_actually_available(profile, paks):
    panel = paks.ui.bezels
    before = profile.runtime.read_bytes()
    assert set(DISPLAY_SYSTEMS) <= set(MOVIE_SYSTEMS)
    assert [panel.console.itemData(i) for i in range(panel.console.count())] == list(BEZEL_SYSTEMS)
    for platform in DISPLAY_SYSTEMS:
        panel.console.setCurrentIndex(panel.console.findData(platform))
        assert panel.mode.currentData() == ''
        assert panel.mode.findData('local') >= 0 and panel.mode.findData('theme.ember') >= 0
        assert (panel.mode.findData('classic') >= 0) == (platform in CLASSIC)
        for style in ('day', 'night', 'alt_day', 'alt_night', 'jp_day', 'jp_night'):
            assert (panel.mode.findData(style) >= 0) == (style in PICTURES.get(platform, {}))
        assert panel.pending is None and panel.download.isHidden()
    assert profile.runtime.read_bytes() == before
    profile.browser.assert_not_called()


@pytest.mark.parametrize('system', ['platform.arcade', 'libretro.snk.neo.geo'])
def test_system_bezels_preview_offline_and_save_only_a_system_choice(profile, paks, system):
    from services.presentation.system_bezels import ARCADE, SYSTEM_BEZELS
    panel = paks.ui.bezels
    paks.ui.tabs.setCurrentWidget(panel)
    start = profile.runtime.read_bytes()
    paks.runtime.reset_mock()
    panel.console.setCurrentIndex(panel.console.findData(system))
    assert system not in DISPLAY_SYSTEMS
    assert panel.title.text() == 'System Bezels'
    assert panel.mode.currentData() == 'classic' and not panel.apply.isEnabled()
    assert panel.preview.frame.opening.getRect() == SYSTEM_BEZELS[system].opening
    assert panel.fullscreen.isHidden() and panel.keys.isHidden()
    assert panel.download.isHidden() and panel.choose.isHidden() and panel.mode.count() == 2
    assert panel.vertical.isHidden() == (system != ARCADE)
    if system == ARCADE:
        panel.vertical.click()
        assert panel.preview.portrait
    panel.expand.click()
    profile.app.processEvents()
    modal = profile.app.activeModalWidget()
    assert modal.frame is panel.preview.frame and modal.portrait == (system == ARCADE)
    modal.reject()
    assert profile.runtime.read_bytes() == start
    with pytest.raises(ValueError):
        profile.prefs.choose_frame(system, 'classic', edition='local-file:a')
    with pytest.raises(ValueError):
        profile.prefs.choose_frame(system, png())
    panel.mode.setCurrentIndex(panel.mode.findData(''))
    panel.apply.click()
    assert frame_id(profile.prefs.config(), system) == ''
    assert all(frame_id(profile.prefs.config(), other) == 'classic' for other in SYSTEM_BEZELS if other != system)
    panel.load()
    assert panel.mode.currentData() == '' and panel.preview.frame is None
    panel.mode.setCurrentIndex(panel.mode.findData('classic'))
    panel.apply.click()
    assert frame_id(profile.prefs.config(), system) == 'classic'
    assert not paks.runtime.mock_calls
    panel.console.setCurrentIndex(panel.console.findData(NES))
    assert not panel.preview.portrait and panel.vertical.isHidden()
    assert not panel.fullscreen.isHidden() and not panel.keys.isHidden()
    profile.browser.assert_not_called()


@pytest.mark.parametrize('platform', ['platform.arcade', 'libretro.snk.neo.geo'])
def test_system_bezel_screen_matches_player_and_rejects_changed_assets(tmp_path, monkeypatch, platform):
    from services.presentation import system_bezels

    bezel = system_bezels.SYSTEM_BEZELS[platform]
    preset = bezel.preset
    settings = {key.strip(): value.strip().strip('"') for key, value in
                (line.split('=', 1) for line in preset.read_text().splitlines())}
    assert settings['shaders'] == '1' and settings['textures'] == 'Cabinet'
    canvas = preset.parent / settings['Cabinet']
    shader = (preset.parent / settings['shader0']).resolve()
    assert canvas == preset.with_suffix('.png')
    assert shader == system_bezels.APP_ROOT / 'retrovault' / system_bezels._RENDERER
    opening = tuple(float(settings['RV_' + name]) for name in ('Left', 'Top', 'Width', 'Height'))
    assert opening == Bezel.saved(platform, 'classic').opening.getRect()
    for source in (canvas, preset, shader):
        copy = tmp_path / source.relative_to(system_bezels.APP_ROOT)
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(source.read_bytes())
    original = system_bezels.APP_ROOT
    monkeypatch.setattr(system_bezels, 'APP_ROOT', tmp_path)
    assert system_bezels.session_bezel(platform, bezel.preset)
    for source in (canvas, preset, shader):
        copy = tmp_path / source.relative_to(original)
        copy.write_bytes(source.read_bytes() + b'changed')
        with pytest.raises(ValueError, match='changed'):
            Bezel.saved(platform, 'classic')
        with pytest.raises(ValueError, match='changed'):
            system_bezels.session_bezel(platform, bezel.preset)
        copy.write_bytes(source.read_bytes())


def test_installed_bezels_reject_swapped_game_or_image_and_preserve_earlier_selection(profile, paks):
    from services.media_paks import install_bezel, installed_bezel, _image_folder

    title = game()
    title.local_file_id = 'first'
    title.variants = [{'local_file_id': 'first', 'rom': '/games/first.nes'},
                      {'local_file_id': 'other', 'rom': '/games/other.nes'}]
    profile.prefs.choose_frame(NES, 'classic', edition='first')
    before = profile.runtime.read_bytes()
    data = png()
    digest = install_bezel(NES, 'first', data)
    folder = _image_folder()
    ref, = (folder / 'games').iterdir()
    record = ref.read_bytes()
    with pytest.raises(ValueError, match='different bezel'):
        install_bezel(NES, 'first', png(False))
    assert ref.read_bytes() == record
    panel = paks.ui.bezels
    assert panel.show_game(title)
    assert panel.mode.currentData() == 'classic'
    panel.editions.setCurrentIndex(1)
    assert panel.mode.findData('game') == -1
    panel.editions.setCurrentIndex(0)
    panel.mode.setCurrentIndex(panel.mode.findData('game'))
    assert panel.preview.frame and panel.apply.isEnabled()
    ref.write_bytes(b'0' * 64 + record[64:])
    with pytest.raises(ValueError, match='does not match'):
        installed_bezel(NES, 'first')
    panel.apply.click()
    assert profile.runtime.read_bytes() == before
    ref.write_bytes(record)
    (folder / (digest + '.png')).write_bytes(png(False))
    panel.apply.click()
    assert profile.runtime.read_bytes() == before
    assert 'changed' in panel.status.text()
    panel.render()
    assert panel.preview.frame is None and not panel.apply.isEnabled()


@pytest.mark.parametrize('console', [MASTER_SYSTEM, MSX])
def test_additional_systems_resolve_on_demand_and_honor_game_opt_out(profile, paks, console):
    profile.prefs.choose_frame(console, png())
    profile.prefs.choose_fullscreen(console, True)
    profile.prefs.choose_frame(console, '', edition='first')
    profile.prefs.choose_fullscreen(console, False, edition='first')
    runtime = Mock()
    bind_media(paks.ui, profile.settings, runtime, Mock())
    runtime.set_desktop_frame.assert_not_called()
    runtime.set_desktop_fullscreen.assert_any_call(console, True)
    provider = runtime.set_desktop_display_provider.call_args.args[0]
    assert provider(console, 'first', None, True) == (None, False)
    picture, fullscreen = provider(console, 'second', None, True)
    assert picture.opening == QRect(120, 30, 400, 300) and fullscreen
    assert provider(NES, 'second', None, False) == (None, False)


@pytest.mark.parametrize('console', [NES, SNES, GENESIS])
def test_fullscreen_does_not_apply_frame_preview_and_survives_restart(profile, paks, console):
    panel = paks.ui.bezels
    other = SNES if console == NES else NES
    panel.console.setCurrentIndex(panel.console.findData(console))
    panel.mode.setCurrentIndex(panel.mode.findData('theme.violet'))
    assert panel.preview.frame and not panel.fullscreen.isChecked()
    panel.fullscreen.click()
    assert start_fullscreen(profile.prefs.config(), console)
    assert not start_fullscreen(profile.prefs.config(), other)
    assert not frame_id(profile.prefs.config(), console)
    paks.runtime.set_desktop_frame.assert_not_called()
    paks.runtime.set_desktop_fullscreen.assert_called_with(console, True)
    panel.apply.click()
    assert frame_id(profile.prefs.config(), console) == 'theme.violet'
    panel.console.setCurrentIndex(panel.console.findData(other))
    assert not panel.fullscreen.isChecked() and not panel.preview.frame
    panel.console.setCurrentIndex(panel.console.findData(console))
    assert panel.fullscreen.isChecked() and panel.mode.currentData() == 'theme.violet'
    assert panel.preview.frame is not None and panel.download.isHidden()
    service, runtime = Mock(), Mock()
    service.native_assets.return_value = []
    fresh = NativeVisualsPage(native_visual_service=service)
    bind_media(fresh, profile.settings, runtime, Mock())
    runtime.set_desktop_fullscreen.assert_any_call(console, True)
    runtime.set_desktop_fullscreen.assert_any_call(other, False)
    assert runtime.set_desktop_frame.call_count == 1
    assert runtime.set_desktop_frame.call_args.args[0] == console
    assert runtime.set_desktop_frame.call_args.args[1].opening == panel.preview.frame.opening
    fresh.deleteLater()
    panel.fullscreen.click()
    assert not start_fullscreen(profile.prefs.config(), console)
    assert frame_id(profile.prefs.config(), console) == 'theme.violet'
    profile.browser.assert_not_called()


def test_full_size_comparison_has_no_launch_download_or_settings_effects(profile, paks):
    from PyQt6.QtTest import QTest
    from ui.widgets.media_preview import FullScreenPreview

    panel = paks.ui.bezels
    paks.ui.tabs.setCurrentWidget(panel)
    start = profile.runtime.read_bytes()
    paks.runtime.reset_mock()
    for key, exit_key in [('theme.lagoon', Qt.Key.Key_Escape), ('classic', Qt.Key.Key_F11), ('', None)]:
        panel.mode.setCurrentIndex(panel.mode.findData(key))
        panel.expand.click()
        profile.app.processEvents()
        modal = profile.app.activeModalWidget()
        assert isinstance(modal, FullScreenPreview) and modal.isFullScreen()
        assert modal.frame is panel.preview.frame
        initial = modal.grab().toImage()
        QTest.keyClick(modal, Qt.Key.Key_F10)
        assert (modal.grab().toImage() != initial) == bool(key)
        if exit_key:
            QTest.keyClick(modal, exit_key)
        else:
            QTest.mouseClick(modal, Qt.MouseButton.LeftButton)
        profile.app.processEvents()
        assert profile.app.activeModalWidget() is None
        assert panel.mode.currentData() == key and not panel.fullscreen.isChecked()
    for key in ('day', 'local'):
        panel.mode.setCurrentIndex(panel.mode.findData(key))
        assert not panel.expand.isEnabled() and panel.pending is None
    assert not paks.runtime.mock_calls
    assert profile.runtime.read_bytes() == start
    profile.browser.assert_not_called()


def test_fullscreen_rejects_malformed_switches_and_failed_save(profile, paks, monkeypatch):
    for value in ('true', '0', 1, [], None):
        assert not start_fullscreen({'media_paks': {'fullscreen': {NES: value}}}, NES)
    with pytest.raises(ValueError):
        profile.prefs.choose_fullscreen('platform.unknown', True)
    panel = paks.ui.bezels
    before = profile.runtime.read_bytes()
    paks.runtime.set_desktop_fullscreen.reset_mock()
    monkeypatch.setattr(panel.preferences.writer, 'update', Mock(side_effect=OSError('busy')))
    panel.fullscreen.click()
    assert not panel.fullscreen.isChecked() and 'busy' in panel.status.text()
    paks.runtime.set_desktop_fullscreen.assert_not_called()
    assert profile.runtime.read_bytes() == before


@pytest.mark.parametrize('console', [NES, SNES, GENESIS])
def test_game_display_is_per_file_with_inheritance_and_restart(profile, paks, console):
    other = SNES if console == NES else NES
    title = game(console)
    title.local_file_id = 'first'
    title.variants = [{'local_file_id': 'first', 'rom': '/local/title.7z'},
                      {'local_file_id': 'second', 'rom': '/local/another.7z'}]
    panel = paks.ui.bezels
    paks.ui.tabs.setCurrentWidget(panel)
    panel.console.setCurrentIndex(panel.console.findData(console))
    panel.fullscreen.click()
    panel.mode.setCurrentIndex(panel.mode.findData('classic'))
    panel.apply.click()
    original = paks.runtime.set_desktop_frame.call_args.args[1]
    assert original
    profile.prefs.choose_frame(other, 'theme.midnight')
    panel.show_game(title)
    assert panel.fullscreen.isChecked() and panel.saved == 'classic'
    assert not panel.use_defaults.isEnabled() and not panel.console.isEnabled()
    assert panel.edition == 'first' and 'archive' in panel.scope_note.text()
    panel.mode.setCurrentIndex(panel.mode.findData(''))
    panel.apply.click()
    panel.fullscreen.click()
    assert panel.use_defaults.isEnabled()
    panel.editions.setCurrentIndex(1)
    assert panel.fullscreen.isChecked() and panel.saved == 'classic'
    panel.mode.setCurrentIndex(panel.mode.findData('theme.ember'))
    panel.apply.click()
    preferences = profile.prefs.config()
    assert start_fullscreen(preferences, console) and frame_id(preferences, console) == 'classic'
    saved = game_display(preferences, console, 'first')
    assert saved.frame == '' and saved.fullscreen is False
    sibling = game_display(preferences, console, 'second')
    assert sibling.frame == 'theme.ember' and sibling.fullscreen is None
    assert not game_display(preferences, other, 'first').customized
    assert 'title.7z' not in profile.runtime.read_text()
    assert paks.runtime.set_desktop_frame.call_count == 1
    service, runtime = Mock(), Mock()
    service.native_assets.return_value = []
    fresh = NativeVisualsPage(native_visual_service=service)
    bind_media(fresh, profile.settings, runtime, Mock())
    resolve = runtime.set_desktop_display_provider.call_args.args[0]
    assert resolve(console, 'first', original, True) == (None, False)
    look, full = resolve(console, 'second', original, True)
    assert isinstance(look, Bezel) and look.opening != original.opening and full
    assert resolve(other, 'first', original, True) == (original, True)
    assert resolve(console, 'new', original, True) == (original, True)
    panel.use_defaults.click()
    assert resolve(console, 'second', original, True) == (original, True)
    assert resolve(console, 'first', original, True) == (None, False)
    paks.ui.tabs.setCurrentIndex(0)
    assert panel.edition is None and panel.console.isEnabled()
    assert panel.saved == 'classic' and panel.fullscreen.isChecked()
    fresh.deleteLater()


def test_invalid_edition_never_opens_console_wide_edits(profile, paks):
    panel = paks.ui.bezels
    initial = game()
    initial.local_file_id = 'known'
    assert panel.show_game(initial)
    unknown = game(SNES)
    unknown.variants = [None, {}, {'local_file_id': '  '}, {'local_file_id': 'x' * 257}]
    before = profile.prefs.config()
    assert not panel.show_game(unknown)
    assert panel.edition == 'known' and not panel.console.isEnabled()
    assert panel.console.currentData() == NES
    assert profile.prefs.config() == before


def test_damaged_game_frame_never_displaces_another_games_display(profile, paks, tmp_path):
    photo = profile.prefs.choose_frame(NES, png(), edition='a')
    profile.prefs.choose_fullscreen(NES, True, edition='a')
    display = paks.runtime.set_desktop_display_provider.call_args.args[0]
    path = tmp_path/'data/retrovault/media/frames'/(photo + '.png')
    path.write_bytes(png(False))
    default = object()
    assert display(NES, 'a', default, False) == (None, True)
    assert display(NES, 'b', default, False) == (default, False)
    before = profile.runtime.read_bytes()
    with pytest.raises(ValueError):
        profile.prefs.use_console_defaults(NES, '')
    assert profile.runtime.read_bytes() == before


def test_static_overlay_copy_is_private_and_pinned(profile, paks, tmp_path, monkeypatch):
    picture = tmp_path/'Console Overlay.png'
    picture.write_bytes(png())
    setup = tmp_path/'overlay.cfg'
    setup.write_text('overlays = 1\noverlay0_overlay = "Console Overlay.png"\noverlay0_descs = "0"\n')
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a: (str(setup), ''))
    selection = paks.ui.bezels
    selection.choose.click()
    assert selection.preview.frame.opening == QRect(120, 30, 400, 300)
    assert frame_id(profile.prefs.config(), NES) == ''
    selection.apply.click()
    choice = frame_id(profile.prefs.config(), NES)
    assert len(choice) == 64 and picture.exists() and setup.exists()
    picture.write_bytes(b'input changed')
    frame = Bezel.saved(NES, choice)
    surface = QImage(1280, 900, QImage.Format.Format_RGB32)
    surface.fill(Qt.GlobalColor.black)
    with QPainter(surface) as p:
        opening = frame.paint(p, surface.rect())
    assert opening == QRect(240, 150, 800, 600)
    assert surface.pixelColor(32, 110) == QColor('#ebc036')
    assert surface.pixelColor(640, 450) == QColor('black')
    cached = tmp_path/'data/retrovault/media/frames'/(choice + '.png')
    cached.write_bytes(png(middle=False))
    with pytest.raises(ValueError, match='changed'):
        Bezel.saved(NES, choice)
    runtime = Mock()
    bind_media(paks.ui, profile.settings, runtime, paks.navigate)
    runtime.set_desktop_frame.assert_called_once_with(NES, None)
    assert frame_id(profile.prefs.config(), NES) == choice
    profile.browser.assert_not_called()


@pytest.mark.parametrize('line', ['../image.png', '/tmp/frame.png', 'http://bad.org/f.png', 'setup.py',
                                 'a\\b.png', 'image.png"\noverlay0_overlay="image.png'])
def test_cfg_local_filename_only(profile, tmp_path, line):
    path = tmp_path/'pack.cfg'
    path.write_text(f'overlays=1\noverlay0_overlay="{line}"')
    with pytest.raises(ValueError):
        read_local_frame(path)


def test_invalid_frame_inputs_are_not_admitted(profile, tmp_path):
    for data in (png(False), png(visible=False), b'wrong', png() + b'extra',
                 png()[:16] + b'\xff\xff\xff\xff' + png()[20:]):
        with pytest.raises(ValueError):
            Bezel(data)
    (tmp_path/'ok.png').write_bytes(png())
    bad = tmp_path/'link.png'
    bad.symlink_to('ok.png')
    with pytest.raises((ValueError, OSError)):
        read_local_frame(bad)
    with pytest.raises(ValueError):
        profile.prefs.choose_frame(MASTER_SYSTEM, 'classic')
    with pytest.raises(ValueError):
        profile.prefs.choose_frame('platform.unknown', 'classic')


def test_clips_prefer_exact_rom_and_require_local_regular_file(profile, paks, tmp_path):
    folder = tmp_path / 'clips'
    folder.mkdir()
    fallback = folder / 'Moon Run.mp4'
    exact = folder / 'Moon Run (US).MP4'
    mock_clip = b'\0\0\0\x14ftypisom\0\0\0\0isom'
    fallback.write_bytes(mock_clip)
    assert find_movie(profile.prefs.config(), game()) is None
    paks.ui.movies.save(str(folder))
    assert movie_folder(profile.prefs.config(), NES) == str(folder)
    assert find_movie(profile.prefs.config(), game(SNES)) is None
    assert find_movie(profile.prefs.config(), game()).path == fallback
    exact.write_bytes(mock_clip)
    media = find_movie(profile.prefs.config(), game())
    assert media.path == exact and media.read() == mock_clip
    exact.write_bytes(b'not a movie file')
    with pytest.raises(ValueError, match='changed'):
        media.read()
    with pytest.raises(ValueError, match='MP4'):
        find_movie(profile.prefs.config(), game()).read()
    paks.ui.movies.remove.click()
    assert find_movie(profile.prefs.config(), game()) is None
    assert exact.is_file() and fallback.is_file()
    profile.browser.assert_not_called()


def test_movie_symlink_size_and_path_rejected(profile, tmp_path):
    folder = tmp_path/'media'
    folder.mkdir()
    profile.prefs.choose_folder(GENESIS, folder)
    cfg = profile.prefs.config()
    unsafe = game(GENESIS)
    target = tmp_path/'other.mp4'
    target.write_bytes(b'x' * 64)
    unsafe.name = '../other'
    assert find_movie(cfg, unsafe) is None
    link = folder / 'Moon Run (US).mp4'
    link.symlink_to(target)
    with pytest.raises((ValueError, OSError)):
        find_movie(cfg, unsafe)
    with (folder/'too_big.mp4').open('wb') as handle:
        handle.truncate(MAX_CLIP_BYTES + 1)
    unsafe.rom = '/foo/too_big.md'
    with pytest.raises(ValueError, match='128 MB'):
        find_movie(cfg, unsafe)


class Reply(QObject):
    readyRead = pyqtSignal()
    finished = pyqtSignal()

    def __init__(self, picture):
        super().__init__()
        self.location = QUrl(picture.url)
        self.content = b''
        self.status = 200
        self.mime = b'image/png'
        self.aborted = self.done = False

    def setReadBufferSize(self, limit):
        self.limit = limit

    def isFinished(self):
        return self.done or self.aborted

    def read(self, length):
        assert 0 <= length
        chunk, self.content = self.content[:length], self.content[length:]
        return chunk

    def abort(self):
        self.aborted = True
        self.finished.emit()

    def error(self):
        return QNetworkReply.NetworkError.NoError

    def attribute(self, key):
        assert key == QNetworkRequest.Attribute.HttpStatusCodeAttribute
        return self.status

    def url(self):
        return self.location

    def rawHeader(self, key):
        assert key == b'Content-Type'
        return self.mime

    def send(self, data, final=False):
        self.content += data
        if final:
            self.done = True
            self.finished.emit()
        else:
            self.readyRead.emit()


@pytest.fixture
def picture_offer(profile, paks, monkeypatch):
    from hashlib import sha256
    page = paks.ui
    tab = page.bezels
    page.tabs.setCurrentWidget(tab)
    data = png()
    picture = Picture('logo/NES.png', len(data), sha256(data).hexdigest())
    monkeypatch.setitem(PICTURES[NES], 'day', picture)
    reply = Reply(picture)
    manager = Mock()
    manager.get.return_value = reply
    factory = Mock(return_value=manager)
    monkeypatch.setattr('ui.widgets.frame_download.QNetworkAccessManager', factory)
    tab.mode.setCurrentIndex(tab.mode.findData('day'))
    profile.app.processEvents()
    factory.assert_not_called()
    assert tab.download.isVisible() and not tab.apply.isEnabled()
    assert 'Download' in tab.download.text() and picture.size_text in tab.download.text()
    assert 'GitHub' in tab.download.toolTip() and 'Duimon' in tab.download.toolTip()
    return SimpleNamespace(tab=tab, reply=reply, manager=manager, picture=picture, data=data)


def test_download_is_opt_in_verified_before_preview_then_saved_only_on_apply(profile, picture_offer, tmp_path):
    offer = picture_offer
    ui = offer.tab
    ui.download.click()
    request, = offer.manager.get.call_args.args
    assert request.url() == QUrl(offer.picture.url)
    assert request.transferTimeout() == 15000
    assert request.attribute(QNetworkRequest.Attribute.RedirectPolicyAttribute) == QNetworkRequest.RedirectPolicy.ManualRedirectPolicy
    assert request.attribute(QNetworkRequest.Attribute.CookieSaveControlAttribute) == QNetworkRequest.LoadControl.Manual
    assert offer.reply.limit <= 65536 and ui.transfer._timer.isActive()
    offer.reply.send(offer.data[:64])
    assert not ui.apply.isEnabled()
    offer.reply.send(offer.data[64:], True)
    assert ui.preview.frame.opening == QRect(120, 30, 400, 300)
    assert not ui.transfer._timer.isActive()
    assert not ui.download.isVisible() and ui.apply.isEnabled()
    assert frame_id(profile.prefs.config(), NES) == ''
    path = tmp_path / 'data/retrovault/media/frames' / (offer.picture.digest + '.png')
    assert not path.exists()
    ui.apply.click()
    assert frame_id(profile.prefs.config(), NES) == offer.picture.digest
    assert path.read_bytes() == offer.data
    ui.console.setCurrentIndex(1)
    assert not ui.apply.isEnabled() and ui.preview.frame is None
    ui.console.setCurrentIndex(0)
    assert ui.mode.currentData() == 'day' and ui.preview.frame is not None
    assert not ui.apply.isEnabled() and not ui.download.isVisible()
    offer.manager.get.assert_called_once()
    profile.browser.assert_not_called()


@pytest.mark.parametrize('fault', ['redirect', 'another_url', 'type', 'corrupt', 'short', 'too_long', 'timeout',
                                   'cancel', 'other_console', 'other_mode', 'hide'])
def test_no_download_can_replace_a_frame_without_verified_bytes_and_consent(
        fault, profile, paks, picture_offer, tmp_path):
    offer = picture_offer
    ui, reply = offer.tab, offer.reply
    before = profile.runtime.read_bytes()
    ui.download.click()
    if fault == 'redirect':
        reply.status = 302
    elif fault == 'another_url':
        reply.location = QUrl('https://example.com/NES.png')
    elif fault == 'type':
        reply.mime = b'text/html'
    elif fault == 'timeout':
        ui.transfer._timer.timeout.emit()
    elif fault == 'too_long':
        reply.send(offer.data + b'0')
    elif fault == 'cancel':
        ui.download.click()
    elif fault == 'other_console':
        ui.console.setCurrentIndex(1)
    elif fault == 'other_mode':
        ui.mode.setCurrentIndex(0)
    elif fault == 'hide':
        paks.ui.tabs.setCurrentWidget(paks.ui.movies)
    if fault in ('too_long', 'timeout', 'cancel', 'other_console', 'other_mode', 'hide'):
        assert reply.aborted
    data = {'short': offer.data[:-1], 'corrupt': b'X' + offer.data[1:]}.get(fault, offer.data)
    reply.send(data, True)
    assert not ui.apply.isEnabled() and ui.preview.frame is None
    assert not ui.transfer._timer.isActive()
    assert not (tmp_path/'data/retrovault/media/frames').exists()
    assert profile.runtime.read_bytes() == before
    offer.manager.get.assert_called_once()
    profile.browser.assert_not_called()


def test_per_game_movie_is_separate_from_same_name_games_and_reverts_to_folder(profile, tmp_path):
    rom = game()
    rom.local_file_id = 'local-file:game-a'
    same_name = game()
    same_name.local_file_id = 'local-file:game-b'
    clip = tmp_path / 'Someone Else Named This.mp4'
    regular = tmp_path / 'Moon Run.mp4'
    clip.write_bytes(b'\0\0\0\x10ftypisom\0\0\0\1')
    regular.write_bytes(b'\0\0\0\x10ftypisom\0\0\0\2')
    prefs = profile.prefs
    prefs.choose_folder(NES, tmp_path)
    prefs.choose_movie(rom, clip)
    assert find_movie(prefs.config(), rom).read() == clip.read_bytes()
    assert find_movie(prefs.config(), same_name).read() == regular.read_bytes()
    rom.rom = '/moved/renamed.nes'
    assert find_movie(prefs.config(), rom).path == clip
    prefs.choose_movie(rom, '')
    assert find_movie(prefs.config(), rom).path == regular
    assert clip.exists() and regular.exists()
    profile.browser.assert_not_called()


def test_refuse_malformed_or_foreign_movie_before_link(profile, tmp_path):
    before = profile.runtime.read_bytes()
    bad = tmp_path / 'no.mp4'
    bad.write_bytes(b'\0\0\0\x20ftypisom\0\0\0\1')
    for filename in (bad, 'https://example.com/movie.mp4', 'relative.mp4', '/tmp/other.m3u'):
        with pytest.raises(ValueError):
            profile.prefs.choose_movie(game(), filename)
    assert profile.runtime.read_bytes() == before


def test_missing_saved_duimon_frame_can_be_restored_without_modifying_settings_on_download(
        profile, picture_offer, tmp_path):
    offer = picture_offer
    profile.prefs.choose_frame(NES, offer.data)
    original = profile.runtime.read_bytes()
    path = tmp_path / 'data/retrovault/media/frames' / (offer.picture.digest + '.png')
    path.rename(path.with_suffix('.missing'))
    offer.tab.load()
    assert offer.tab.download.isVisible()
    offer.tab.download.click()
    offer.reply.send(offer.data, True)
    assert offer.tab.apply.isEnabled()
    assert not path.exists() and profile.runtime.read_bytes() == original
    offer.tab.apply.click()
    assert path.read_bytes() == offer.data
