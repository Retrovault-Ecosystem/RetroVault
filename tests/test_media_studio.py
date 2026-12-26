"""Media choices in a disposable profile. No emulators, network, audio devices or user files."""
from copy import copy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import QEvent, Qt, QTimer
from PyQt6.QtGui import QColor, QDesktopServices, QImage, QPainter
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QAbstractScrollArea

from services.artwork.collection import CARDS, ROLES, Options, card_styles
from services.artwork.service import ArtworkService
from services.library.models import Game
from services.media_paks import (NES, SNES, DISPLAY_SYSTEMS, MOVIE_SYSTEMS, media_config, movie_override, movie_folder,
                                 game_display, frame_id, start_fullscreen, theme_id)
from ui.library.widgets.artwork_viewer import StudioGallery
from ui.library.widgets.game_edition_launcher import GameEditionLauncher
from ui.library.widgets.media_studio import SECTIONS
from ui.library.widgets.studio_editors import Frames, Pictures, Clips, Sounds, Appearance, Hint
from ui.library.widgets.studio_targets import current_card, edition_for
from ui.pages.artwork import ArtworkDialog
from ui.theme import apply_theme


def settle():
    for _ in range(4):
        QApplication.processEvents()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def select(combo, key):
    index = combo.findData(key)
    assert index != -1, key
    combo.setCurrentIndex(index)
    settle()


def tile(name, number, system=NES):
    return Game(name, 'NES' if system == NES else 'SNES', 1989, 'Puzzle', 'lr-fceumm',
                rvdb_platform_id=system, rom=f'/mock/{number}/{name}.nes', local_file_id=f'local-file:{number}')


def image(where, color='#2351cc', *, border=False):
    art = QImage(640, 360, QImage.Format.Format_ARGB32)
    if border:
        art.fill(Qt.GlobalColor.transparent)
        with QPainter(art) as painter:
            for x in (0, 520):
                painter.fillRect(x, 0, 120, 360, QColor(color))
    else:
        art.fill(QColor(color))
    assert art.save(str(where))
    return where


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    for var in ('HOME', 'XDG_DATA_HOME', 'XDG_RUNTIME_DIR', 'XDG_CACHE_HOME', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME'):
        path = tmp_path / var
        path.mkdir(mode=0o700)
        monkeypatch.setenv(var, str(path))
    import app
    qt = QApplication.instance() or QApplication([])
    browser, fetch = Mock(), Mock()
    monkeypatch.setattr(QDesktopServices, 'openUrl', browser)
    monkeypatch.setattr('ui.widgets.media_download.MediaThread.start', fetch)
    window = app.create_window()
    apply_theme(qt, window.initial_theme)
    window.resize(1024, 650)
    window.show()
    window.pages.show_page('Library')
    hub = window.media_studio
    hub.preferences.writer.update({'emulation': {'libretro_direct_platforms': [NES, SNES]}})
    library = window.pages.pages['Library']
    game, second, twin = tile('Night sky', 1), tile('Wave', 2, SNES), tile('Night sky', 3)
    game.variants = [dict(local_file_id=game.local_file_id, rom=game.rom, preferred=True),
                     dict(local_file_id='local-file:jp', rom='/mock/1/Night sky (Japan).nes')]
    library.set_games([game, second, twin])
    library.grid._pick(game)
    settle()
    yield SimpleNamespace(window=window, hub=hub, prefs=hub.preferences, jobs=hub.jobs, lib=library,
                          game=game, second=second, twin=twin, media=hub.media)
    if hub.dialog:
        hub.dialog.reject()
    window.close()
    window.deleteLater()
    settle()
    browser.assert_not_called()
    fetch.assert_not_called()


def studio(home):
    assert home.lib.play_bar.media.isVisible()
    home.lib.play_bar.media.click()
    settle()
    editor = home.hub.dialog
    assert editor is QApplication.activeModalWidget()
    return editor


def test_file_scope_pins_archive_and_rejects_stale_or_ambiguous_targets():
    a, b = tile('Same', 1), tile('Same', 2)
    assert current_card([a, b], copy(b)) is b
    with pytest.raises(ValueError):
        current_card([a, copy(a)], a)
    a.variants = [dict(local_file_id='edition', rom='/mock/game.7z')]
    target = edition_for(a, a.variants[0])
    assert target.local_file_id == 'edition' and target.rom.endswith('.7z') and not target.variants
    assert target is not a and a.local_file_id == 'local-file:1'
    with pytest.raises(ValueError):
        edition_for(a, dict(rom='/changed.7z', local_file_id='edition'))
    a.variants.append(dict(local_file_id='edition', rom='/mock/other.7z'))
    with pytest.raises(ValueError):
        edition_for(a, a.variants[0])


def test_studio_uses_the_chosen_edition_and_preserves_other_files_and_systems(home):
    dlg, prefs = studio(home), home.prefs
    assert isinstance(dlg.panel, Frames)
    assert not dlg.before.isChecked() and 'show_before_play' not in media_config(prefs.config())
    assert dlg.picker.game is home.game and dlg.panel.edition == home.game.local_file_id
    assert dlg.picker.files.isVisible()
    dlg.picker.files.setCurrentIndex(1)
    assert dlg.panel.edition == 'local-file:jp'
    select(dlg.panel.mode, 'classic')
    assert not game_display(prefs.config(), NES, 'local-file:jp').customized
    dlg.panel.apply.click()
    dlg.panel.fullscreen.click()
    dlg.select('movie')
    dlg.select('frame')
    assert dlg.panel.fullscreen.isChecked() and dlg.panel.saved == 'classic'
    assert game_display(prefs.config(), NES, 'local-file:jp').fullscreen is True
    assert not game_display(prefs.config(), NES, home.game.local_file_id).customized
    assert not game_display(prefs.config(), NES, home.twin.local_file_id).customized
    assert not frame_id(prefs.config(), NES) and not start_fullscreen(prefs.config(), NES)
    select(dlg.picker.scope, 'system')
    assert dlg.panel.edition is None
    select(dlg.panel.mode, 'classic')
    dlg.panel.apply.click()
    assert frame_id(prefs.config(), NES) == 'classic' and not frame_id(prefs.config(), SNES)
    select(dlg.picker.scope, 'game')
    dlg.panel.use_defaults.click()
    assert not game_display(prefs.config(), NES, 'local-file:jp').customized
    assert dlg.panel.saved == 'classic' and not dlg.panel.fullscreen.isChecked()
    dlg.done_button.click()
    settle()
    assert home.hub.dialog is None and home.lib.details.current_game is home.game


def test_game_search_does_not_retarget_or_reset_editions_while_typing(home):
    dlg = studio(home)
    p = dlg.picker
    p.files.setCurrentIndex(1)
    p.search.setText('sky')
    assert p.games.count() == 3 and p.games.itemText(1) != p.games.itemText(2)
    assert p.target().local_file_id == 'local-file:jp'
    p.search.setText('missing')
    assert p.game is None and isinstance(dlg.panel, Hint)
    p.search.clear()
    assert p.game is None
    p.games.setCurrentIndex(2)
    assert p.game is home.twin
    select(p.system, SNES)
    assert p.game is None and p.files.isHidden() and isinstance(dlg.panel, Hint)
    p.search.setText('wave')
    QTest.keyClick(p.search, Qt.Key.Key_Return)
    assert p.game is home.second and dlg.panel.edition == home.second.local_file_id
    assert dlg.isVisible() and home.lib.details.current_game is home.game


def test_edition_search_changes_file_only_upon_explicit_selection(home):
    dialog = studio(home)
    picker = dialog.picker
    picker.search.setText('japan')
    assert picker.games.count() == 2
    assert dialog.panel.edition == home.game.local_file_id
    QTest.keyClick(picker.search, Qt.Key.Key_Return)
    assert dialog.panel.edition == 'local-file:jp'
    picker.search.clear()
    assert dialog.panel.edition == 'local-file:jp'


def test_filters_open_included_effects_without_opening_overlay_downloads(home):
    dialog = studio(home)
    dialog.select('shader')
    assert dialog.more.text() == 'Included filters…'
    dialog.more.click()
    settle()
    assert home.hub.dialog is None
    assert home.media.isVisible() and home.media.tabs.currentIndex() == 0
    assert home.media.type_filter.currentData() == 'shader'


def test_missing_file_id_never_becomes_a_system_bezel_edit(home):
    home.twin.local_file_id = ''
    dlg = home.hub.open(home.twin)
    assert isinstance(dlg.panel, Hint) and dlg.picker.key == 'game'
    dlg.select('art')
    assert isinstance(dlg.panel, StudioGallery)
    assert not frame_id(home.prefs.config(), NES)


def test_play_opens_only_if_requested_and_only_for_that_edition(home, monkeypatch):
    details = home.lib.details
    file = home.game.variants[1]
    monkeypatch.setattr(GameEditionLauncher, 'choose', Mock(return_value=file))
    assert details._choose_for_play() is file and not home.hub.dialog
    dlg = studio(home)
    dlg.before.click()
    dlg.done_button.click()
    settle()
    assert media_config(home.prefs.config())['show_before_play'] is True
    assert details._select_game_edition() is file and not home.hub.dialog  # Save management.
    seen = []

    def respond():
        prompt = home.hub.dialog
        seen.append((prompt.panel.edition, prompt.picker.system.isEnabled(), prompt.picker.games.isEnabled(),
                     prompt.picker.files.isEnabled(), prompt.more.isVisible()))
        prompt.done_button.click()

    QTimer.singleShot(0, respond)
    assert details._choose_for_play() is file
    assert seen == [('local-file:jp', False, False, False, False)]
    QTimer.singleShot(0, lambda: QTest.keyClick(home.hub.dialog, Qt.Key.Key_Escape))
    assert details._choose_for_play() is None
    QTimer.singleShot(0, lambda: home.hub.dialog.accept())
    assert details._choose_for_play() is None  # A generic dialog accept cannot authorize play.
    QTimer.singleShot(0, lambda: home.hub.dialog.cancel.click())
    details.launch_game()
    assert not details.launch_controller.last_result['success']
    assert not home.hub.dialog


def test_studio_closes_on_library_change_and_returning_to_another_card_cancels_play(home, monkeypatch):
    home.prefs.show_studio_before_play(True)
    details = home.lib.details
    monkeypatch.setattr(GameEditionLauncher, 'choose', Mock(return_value=home.game.variants[0]))
    QTimer.singleShot(0, home.lib.catalog_changed.emit)
    assert details._choose_for_play() is None
    assert home.hub.dialog is None
    dlg = studio(home)
    home.lib.catalog_changed.emit()
    assert dlg.stale and home.hub.dialog is None


def test_all_sections_navigate_at_small_size_without_writing_or_downloading(home):
    before = home.prefs.config()
    home.media.studio_button.click()
    dlg = home.hub.dialog
    dlg.resize(730, 530)
    for section in SECTIONS:
        dlg.select(section)
        settle()
        assert not isinstance(dlg.panel, Hint), section
        assert dlg.done_button.isVisible()
        assert dlg.picker.isVisible() == (section not in ('theme', 'sound'))
        for area in dlg.findChildren(QAbstractScrollArea):
            if area.isVisible():
                assert area.horizontalScrollBar().maximum() == 0, (section, area)
    dlg.done_button.click()
    assert home.prefs.config() == before


def test_studio_theme_preview_can_be_reverted_or_saved_without_affecting_play(home):
    dlg = studio(home)
    dlg.select('theme')
    assert isinstance(dlg.panel, Appearance)
    initial = theme_id(home.prefs.config())
    key = next(k for k in dlg.panel.tiles if k != initial)
    dlg.panel.tiles[key].click()
    assert dlg.panel.preview == key and theme_id(home.prefs.config()) == initial
    dlg.select('sound')
    assert isinstance(dlg.panel, Sounds)
    assert not dlg.panel.try_sound.isEnabled()
    dlg.select('theme')
    assert dlg.panel.preview == initial
    dlg.panel.tiles[key].click()
    dlg.panel.apply.click()
    assert theme_id(home.prefs.config()) == home.media.themes.saved == key
    assert home.prefs.config()['emulation']['libretro_direct_platforms'] == [NES, SNES]


def test_scope_specific_cover_styles_survive_restart_and_previews_without_affecting_pins(home, tmp_path):
    from services.artwork import shelf
    for game in (home.game, home.twin, home.second):
        for face, color in (('front', 'red'), ('back', 'green'), ('spine', 'blue')):
            home.jobs.edit(game, path=image(tmp_path / f'{face}.png', color), role=face)
    first = home.game
    initial_image = first.artwork
    dlg = studio(home)
    dlg.select('art')
    gallery = dlg.panel
    assert isinstance(gallery, StudioGallery)
    select(gallery.mode, '3d')
    gallery.view.turn(180)
    gallery.switch.click()
    assert gallery.mode.currentData() == 'back'
    back = gallery.selected
    gallery.card.click()
    assert first.artwork == back.path and first.artwork_choice == back.choice
    select(dlg.picker.scope, 'system')
    assert isinstance(dlg.panel, Pictures)
    select(dlg.panel.style, '3d')
    assert not home.twin.artwork_style  # the preview is private until saved
    dlg.panel.apply.click()
    assert home.twin.artwork_style == '3d'
    assert first.artwork == back.path and not first.artwork_style
    assert not home.second.artwork_style
    select(dlg.picker.scope, 'default')
    select(dlg.panel.style, 'spine')
    dlg.panel.apply.click()
    cards = card_styles(home.prefs.config())
    assert cards == {'': 'spine', NES: '3d'}
    assert first.artwork == back.path and not first.artwork_style
    assert home.twin.artwork_style == '3d' and home.second.artwork != initial_image
    dlg.done_button.click()
    # Global preference changes must preserve the system override.
    home.jobs.configure(Options(card='front'))
    assert card_styles(home.prefs.config()) == {'': 'front', NES: '3d'}
    config = home.prefs.config()
    shelf.remember(config, [home.game, home.twin, home.second])
    preview = shelf.preview(config)
    assert [r.artwork_style for r in preview] == ['', '3d', '']
    assert preview[0].artwork == back.path and preview[-1].artwork == initial_image
    service = ArtworkService(home.jobs.directory, card=card_styles(config))
    for index, game in enumerate((home.game, home.twin, home.second)):
        restored = copy(game)
        assert service.get_artwork(restored) == preview[index].artwork
        assert restored.artwork_style == preview[index].artwork_style
    dlg = home.hub.open(first, section='art')
    dlg.panel.reset.click()
    assert first.artwork_style == '3d'
    select(dlg.picker.scope, 'system')
    select(dlg.panel.style, '')
    dlg.panel.apply.click()
    assert card_styles(home.prefs.config()) == {'': 'front'}
    assert first.artwork == initial_image and not first.artwork_style
    assert len(ROLES) == 31 and set(CARDS) == set(ROLES) | {'3d'}


def test_targeted_artwork_requests_cannot_expand_and_never_start_on_open(home, monkeypatch):
    dlg = studio(home)
    dlg.select('art')
    job = Mock()
    monkeypatch.setattr(home.jobs, 'start', job)
    for scope, target, count in (('game', 'selected', 1), ('system', NES, 2), ('default', 'all', 3)):
        select(dlg.picker.scope, scope)
        if scope == 'game':
            dlg.panel.online.click()
        else:
            dlg.panel.look.click()
        settle()
        request = QApplication.activeModalWidget()
        assert isinstance(request, ArtworkDialog)
        assert request.scope.currentData() == target
        assert not request.scope.isEnabled() and not request.save.isVisible()
        assert len(request._games()) == count
        if target == 'selected':
            assert request._games()[0] is home.game
        request._busy(False)
        assert not request.scope.isEnabled()
        select(request.scope, 'selected' if target == 'all' else 'all')
        assert request._games() == ()
        request.reject()
        settle()
    job.assert_not_called()


def test_video_links_and_previews_for_another_library_system_do_not_move_files(home, tmp_path, monkeypatch):
    from ui.library.widgets import studio_editors
    assert len([key for key in MOVIE_SYSTEMS if key.startswith('platform.')]) == 26
    assert set(DISPLAY_SYSTEMS) <= set(MOVIE_SYSTEMS)
    key = 'platform.atari.7800'
    select(home.media.movies.console, key)
    assert home.media.movies.collection_note.isHidden() and home.media.movies.link.isHidden()
    select(home.media.movies.console, SNES)
    assert not home.media.movies.collection_note.isHidden() and not home.media.movies.link.isHidden()
    game = tile('Atari example', 7, key)
    home.lib.set_games([game, home.game])
    home.lib.grid._pick(game)
    home.lib.play_bar.open_info()
    dlg = studio(home)
    dlg.select('movie')
    assert isinstance(dlg.panel, Clips) and not dlg.panel.watch.isEnabled()
    root = tmp_path / 'movies'
    root.mkdir()
    for name in ('My clip', game.name):
        (root / (name + '.mp4')).write_bytes(b'\0\0\0\x10ftypisom\0\0\0\0')
    select(dlg.picker.scope, 'system')
    dlg.panel.set_path(str(root))
    select(dlg.picker.scope, 'game')
    assert dlg.panel.watch.isEnabled()
    other = root / 'My clip.mp4'
    dlg.panel.set_path(str(other))
    assert movie_override(home.prefs.config(), game) == str(other)
    assert movie_folder(home.prefs.config(), key) == str(root)
    assert not movie_folder(home.prefs.config(), NES)
    assert home.lib.details._movie.path == other
    show = Mock()
    monkeypatch.setattr(studio_editors, 'MoviePreview', show)
    dlg.panel.watch.click()
    show.return_value.play.assert_called_once()
    assert show.call_args.args[-1].path == other
    dlg.panel.remove.click()
    assert not movie_override(home.prefs.config(), game) and other.exists()
    assert home.lib.details._movie.path.name == game.name + '.mp4'
    dlg.reject()
    home.lib.details.movie_options.click()
    assert home.media.movies.console.currentData() == key and home.media.movies.link.isHidden()


@pytest.fixture
def effects(home, tmp_path):
    root = tmp_path / 'installed'
    root.mkdir()
    overlay = root / 'Blue.cfg'
    overlay.write_text('overlays = 1\noverlay0_overlay = "Blue.png"\noverlay0_descs = 0\n')
    picture = image(root / 'Blue.png', border=True)
    (root / 'Broken.cfg').write_text('overlays = 1\noverlay0_overlay = "Missing.png"\n')
    preset = root / 'Tube.slangp'
    preset.write_text('shaders = 1\nshader0 = "Tube.slang"\n')
    (root / 'Tube.slang').write_text('// display-only fixture')
    for source in home.hub.galleries.values():
        source.directory = root
    return SimpleNamespace(overlay=overlay, picture=picture, shader=preset, studio=studio(home))


def test_overlay_and_filter_apply_and_reset_independently_across_scopes(home, effects):
    dlg, store = effects.studio, home.hub.presentation.presentation_store
    dlg.picker.files.setCurrentIndex(1)
    for scope in ('default', 'system', 'game'):
        select(dlg.picker.scope, scope)
        for key in ('overlay', 'shader'):
            dlg.select(key)
            area = dlg.panel
            area.listing.setCurrentRow(0)
            assert area.apply.isEnabled(), (key, area.caption.text())
            area.apply.click()
            assert area.saved == str(getattr(effects, key)), area.status.text()
            assert not area.apply.isEnabled()
    saved = store.load()
    for entry in (saved['default'], saved['systems'][NES], saved['games']['local-file:jp']):
        assert entry.shader == str(effects.shader)
        assert entry.overlay == str(effects.overlay)
    assert len(saved['games']) == len(saved['systems']) == 1
    for scope in ('game', 'system', 'default'):
        select(dlg.picker.scope, scope)
        dlg.select('shader')
        assert dlg.panel.reset.isEnabled()
        dlg.panel.reset.click()
        state = home.hub.presentation.assignment_display_state(dlg.picker.target())
        assert not state[scope].shader and state[scope].overlay
        dlg.select('overlay')
        dlg.panel.reset.click()
        assert not dlg.panel.saved
    saved = store.load()
    assert not saved['games'] and not saved['systems']
    assert effects.overlay.exists() and effects.shader.exists()


def test_overlay_try_as_frame_is_a_local_preview_for_the_selected_edition(home, effects):
    dlg = effects.studio
    dlg.picker.files.setCurrentIndex(1)
    dlg.select('overlay')
    dlg.panel.listing.setCurrentRow(0)
    settle()
    assert dlg.panel.as_frame.isVisible() and dlg.panel.preview.pixmap()
    assert 'Managed Libretro' in dlg.panel.current.text()
    dlg.panel.as_frame.click()
    assert isinstance(dlg.panel, Frames)
    assert dlg.panel.mode.currentData() == 'local' and dlg.panel.apply.isEnabled()
    assert not game_display(home.prefs.config(), NES, 'local-file:jp').customized
    dlg.panel.apply.click()
    display = game_display(home.prefs.config(), NES, 'local-file:jp')
    assert len(display.frame) == 64
    assert not frame_id(home.prefs.config(), NES)
    assert not game_display(home.prefs.config(), NES, home.game.local_file_id).customized
    assert not home.hub.presentation.presentation_store.load()['games']


@pytest.mark.parametrize('drift', ['config', 'image', 'missing', 'selection', 'other edit'])
def test_changing_installed_inputs_or_preferences_cannot_publish_a_stale_preview(home, effects, drift):
    store = home.hub.presentation.presentation_store
    dlg = effects.studio
    dlg.select('overlay')
    dlg.panel.listing.setCurrentRow(0)
    assert dlg.panel.apply.isEnabled()
    if drift == 'config':
        effects.overlay.write_text(effects.overlay.read_text() + '# different\n')
    elif drift == 'image':
        image(effects.picture, 'red', border=True)
    elif drift == 'missing':
        effects.picture.unlink()
    elif drift == 'selection':
        dlg.panel.search.edit.setText('broken')
        assert not dlg.panel.apply.isEnabled()
    else:
        store.assign_game_overlay(home.game.local_file_id, 'old.cfg')
    dlg.panel.save()
    assert 'saved' not in dlg.panel.status.text().lower() or 'changed' in dlg.panel.status.text()
    data = store.load()
    if drift == 'other edit':
        assert data['games'][home.game.local_file_id].overlay == 'old.cfg'
    else:
        assert not data['games']


def test_systems_action_uses_real_library_id_and_cannot_assign_a_catalog_only_system(home):
    home.window.pages.show_page('Systems')
    page = home.window.pages.pages['Systems']
    page.search_input.setText('Atari 7800')
    settle()
    assert page._platform_key() == 'platform.atari.7800' and page.studio_button.isVisible()
    page.studio_button.click()
    dlg = home.hub.dialog
    assert dlg.picker.platform == 'platform.atari.7800' and dlg.picker.key == 'system'
    dlg.reject()
    page.search_input.setText('Atari Jaguar CD')
    settle()
    assert not page._platform_key() and not page.studio_button.isVisible()


def test_download_preview_preserves_the_specific_file_and_rejects_renamed_edition(home, tmp_path, monkeypatch):
    dlg = studio(home)
    dlg.picker.files.setCurrentIndex(1)
    dlg.more.click()
    settle()
    page = home.hub.downloads
    assert page.isVisible() and page.games.currentData() is home.game
    assert 'Japan' in page.games.currentText()
    transfer = Mock()
    monkeypatch.setattr(page, '_run', transfer)
    page.frame.click()
    transfer.assert_called_once()
    payload = image(tmp_path / 'picture.png', border=True).read_bytes()
    page._preview_frame(payload, 'Japan')
    assert home.media.bezels.edition == 'local-file:jp'
    assert not game_display(home.prefs.config(), NES, 'local-file:jp').customized
    home.media.bezels.apply.click()
    assert game_display(home.prefs.config(), NES, 'local-file:jp').customized
    assert not game_display(home.prefs.config(), NES, home.game.local_file_id).customized
    page.show_section('Bezels', active=home.game, file=home.game.variants[1])
    page.frame.click()
    home.game.variants[1]['rom'] = '/replaced.nes'
    page._preview_frame(payload, '')
    assert 'changed' in page.notice.text() and page.isVisible()
    page.reject()


@pytest.mark.parametrize('page_name,field,listing', [('Overlays', 'overlay', 'overlay_list'),
                                                      ('Shaders', 'shader', 'shader_list')])
def test_installed_selection_is_held_across_scope_or_game_changes_until_saved(home, effects, page_name,
                                                                           field, listing):
    effects.studio.reject()
    settle()
    home.window.pages.show_page(page_name)
    page = home.window.pages.pages[page_name]
    getattr(page, 'refresh_' + field + 's')()
    getattr(page, listing).setCurrentRow(0)
    page.studio_button.click()
    settle()
    dlg = home.hub.dialog
    assert dlg.section == field and dlg.panel.stamp[0] == str(getattr(effects, field))
    select(dlg.picker.scope, 'system')
    select(dlg.picker.system, SNES)
    assert dlg.panel.stamp[0] == str(getattr(effects, field))
    store = home.hub.presentation.presentation_store
    assert not store.load()['systems']
    dlg.panel.apply.click()
    assert getattr(store.load()['systems'][SNES], field) == str(getattr(effects, field))
    assert NES not in store.load()['systems'] and not store.load()['games']


def test_in_place_change_cannot_redirect_display_or_movie_choice(home, tmp_path):
    dlg = studio(home)
    select(dlg.panel.mode, 'classic')
    home.game.variants[0]['local_file_id'] = 'local-file:moved'
    dlg.panel.apply.click()
    assert 'changed' in dlg.panel.status.text()
    assert not media_config(home.prefs.config()).get('game_display')
    dlg.select('movie')
    clip = tmp_path / 'local.mp4'
    clip.write_bytes(b'\0\0\0\x10ftypisom\0\0\0\0')
    home.game.rom = '/replaced.different'
    dlg.panel.set_path(str(clip))
    assert 'changed' in dlg.panel.status.text() and not movie_override(home.prefs.config(), home.game)


def test_tv_adjustments_reuse_existing_scope_limits_and_defaults(home, monkeypatch):
    from services.presentation.launch_resolver import LaunchPresentationResolver
    from services.presentation.models import LaunchPresentation, PresentationProfile
    home.prefs.writer.update({'emulation': {'libretro_direct_platforms': [], 'preferred_player': 'retroarch'},
                              'retroarch': {'executable': '/usr/bin/true'}})
    resolver = LaunchPresentationResolver()
    decision = LaunchPresentation(PresentationProfile(), PresentationProfile(), authority='production package',
                                  package=SimpleNamespace())
    resolver.describe = lambda g: decision
    monkeypatch.setattr(home.hub.presentation, 'presentation_resolver_provider', lambda: resolver)
    dlg = studio(home)
    dlg.select('shader')
    dlg.picker.files.setCurrentIndex(1)
    panel = dlg.panel
    assert panel.tuning_scope.isHidden() and panel.tuning_scope.currentData() == 'games'
    select(panel.tuning_mode, 'custom')
    panel.tuning_value.setValue(4.5)
    assert panel.tuning_value.value() == 3.0
    panel.tuning_apply.click()
    store = home.hub.presentation.presentation_store
    assert store.load()['visual_tuning']['games']['local-file:jp']['values']['brightness'] == 3.0
    select(dlg.picker.scope, 'system')
    panel = dlg.panel
    assert panel.tuning_scope.currentData() == 'systems'
    select(panel.tuning_mode, 'custom')
    panel.tuning_value.setValue(1.2)
    panel.tuning_apply.click()
    assert store.load()['visual_tuning']['systems'][NES]['brightness'] == 1.2
    select(dlg.picker.scope, 'game')
    select(dlg.panel.tuning_mode, 'inherit')
    dlg.panel.tuning_apply.click()
    assert '1.2' in dlg.panel.tuning_status.text()
    home.prefs.writer.update({'emulation': {'libretro_direct_platforms': [NES]}})
    dlg.panel.tuning_reset.click()
    assert 'changed' in dlg.panel.tuning_status.text()
    dlg.select('overlay')
    dlg.select('shader')
    assert not hasattr(dlg.panel, 'tuning_panel')


@pytest.mark.parametrize('platform, player', [('platform.arcade', 'mame'), ('libretro.snk.neo.geo', 'fbneo')])
def test_media_studio_opens_system_bezel_as_preview_from_a_game(home, platform, player):
    game = Game('Cabinet', 'Arcade', 1993, 'Puzzle', player, rom='/mock/example.zip',
                local_file_id='local-file:example', rvdb_platform_id=platform)
    home.lib.set_games([game])
    home.lib.grid._pick(game)
    before = home.prefs.config()
    home.media.bezels.console.setCurrentIndex(home.media.bezels.console.findData(platform))
    dlg = home.hub.open(game)
    settle()
    assert dlg.section == 'frame' and dlg.picker.key == 'game'
    assert dlg.panel.preview.frame and not dlg.panel.mode.isEnabled()
    assert dlg.panel.apply.isHidden()
    dlg.panel.edit_system.click()
    settle()
    assert dlg.picker.key == 'system' and dlg.picker.platform == platform
    assert dlg.panel.mode.isEnabled() and dlg.panel.mode.currentData() == 'classic'
    select(dlg.panel.mode, '')
    assert home.prefs.config() == before
    dlg.panel.apply.click()
    assert frame_id(home.prefs.config(), platform) == ''
    assert home.media.bezels.mode.currentData() == ''
    assert 'game_display' not in media_config(home.prefs.config())
    select(dlg.panel.mode, 'classic')
    dlg.panel.apply.click()
    assert home.media.bezels.mode.currentData() == 'classic'


def test_neo_geo_play_pins_the_arcade_set_and_rejects_a_changed_file(home, tmp_path):
    from services.emulators.models import NEO_GEO
    from services.library.scanner import RomScanner
    from ui.library.widgets.studio_targets import TargetPicker, file_key
    from zipfile import ZipFile

    cartridge = tmp_path / 'NeoGeo' / 'mslug.zip'
    cartridge.parent.mkdir()
    with ZipFile(cartridge, 'x') as zipfile:
        zipfile.writestr('201-p1.p1', b'inert')
    game, = RomScanner().scan(SimpleNamespace(name='Arcade', path=str(cartridge.parent)))
    game.local_file_id = 'local-file:mslug'
    assert game.rvdb_platform_id == NEO_GEO
    home.lib.set_games([game])
    home.lib.grid._pick(game)
    home.prefs.show_studio_before_play(True)
    home.jobs.set_card_style(NEO_GEO, '3d')
    assert card_styles(home.prefs.config())[NEO_GEO] == '3d'
    accepted = []

    def play():
        dialog = home.hub.dialog
        accepted.append((dialog.picker.platform, file_key(dialog.picker.target())))
        dialog.done_button.click()
    QTimer.singleShot(0, play)
    selection = home.lib.details._choose_for_play()
    assert accepted == [(NEO_GEO, file_key(game))]
    assert file_key(selection) == (game.local_file_id, str(cartridge))
    with pytest.raises(ValueError, match='edition changed'):
        TargetPicker([game], game, playing=dict(local_file_id='wrong', rom=game.rom))
    unknown = copy(game)
    unknown.rvdb_platform_id = ''
    with pytest.raises(ValueError, match='identify the system'):
        TargetPicker([unknown], unknown, playing=unknown)
