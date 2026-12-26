"""Curated Media Packs. Fake HTTP responses and isolated profiles only."""
from hashlib import sha1, sha256
import json
from time import monotonic
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import QBuffer, QIODevice, Qt
from PyQt6.QtGui import QDesktopServices, QImage, QColor, QPainter
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from config import ConfigWriter
from services import media_catalog as catalog
from services.artwork.catalog import Target, Stopped
from services.artwork.collection import key_for
from services.emulators.models import GAME_GEAR, GENESIS, MASTER_SYSTEM, SG1000
from services.library.models import Game
from services.media_paks import NES, SNES, SOURCES, PICTURES, frame_id, game_display, media_config
from ui.pages import media_downloads
from ui.widgets.media_download import Fetch


def frame():
    image = QImage(640, 360, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as painter:
        painter.fillRect(0, 0, 115, 360, QColor('#1660b1'))
        painter.fillRect(525, 0, 115, 360, QColor('#1660b1'))
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buf, 'PNG')
    return bytes(buf.data())


@pytest.fixture
def ui(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    for key in ('HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME'):
        monkeypatch.setenv(key, str(tmp_path / key))
    app = QApplication.instance() or QApplication([])
    from ui.main_window import MainWindow
    monkeypatch.setattr(catalog, 'free_space', lambda _: None)
    browser = Mock(return_value=True)
    monkeypatch.setattr(QDesktopServices, 'openUrl', browser)
    deny = Mock(side_effect=AssertionError('Unexpected request'))
    monkeypatch.setattr(Fetch, '__call__', deny)
    ConfigWriter().update({'library': {'sources': []}, 'media_paks': {'unknown': 123}})
    window = MainWindow()
    tab = window.pages.pages['RetroVault Visuals']
    window.resize(800, 560)
    window.show()
    window.pages.show_page('RetroVault Visuals')
    game = Game('Meteor', 'NES', 1990, '', 'test', rvdb_platform_id=NES,
                local_file_id='local-file:meteor', rom='/local/Meteor (USA).7z')
    window.artwork_jobs.library.set_games([game])
    tab.downloads_button.click()
    dialog = window.media_downloads
    app.processEvents()
    yield dialog, game, browser
    dialog.reject()
    wait(dialog)
    deny.assert_not_called()
    assert media_config(dialog.preferences.config())['unknown'] == 123
    window.close()
    window.deleteLater()
    app.processEvents()


def wait(dialog):
    deadline = monotonic() + 6
    while dialog.worker and monotonic() < deadline:
        QTest.qWait(10)
    assert not dialog.worker


def test_get_media_is_inert_until_chosen_and_uses_only_curated_links(ui):
    page, game, browser = ui
    assert page.isVisible()
    start = page.preferences.config()
    for label in page.GROUPS:
        page.buttons[label].click()
        assert page.stack.currentIndex() == page.GROUPS.index(label)
        assert [k for k, b in page.buttons.items() if b.isChecked()] == [label]
        assert page.buttons[label].toolTip()
        assert page.stack.currentWidget().horizontalScrollBar().maximum() == 0
    assert page.preferences.config() == start
    browser.assert_not_called()
    assert not catalog._directory().exists()
    page.select('Bezels')
    page._frame_source()
    assert browser.call_args.args[0].toString() == catalog.LICENSES[NES]
    page.select('Videos')
    page._link(page.system.currentData())
    assert browser.call_args.args[0].toString() == SOURCES[NES]
    page._link('https://arbitrary.invalid')
    assert browser.call_count == 2
    assert page.preferences.config() == start


def test_sound_pack_is_explicitly_enabled_and_separate_from_game_audio(ui, monkeypatch):
    page, game, browser = ui
    page.select('Sounds')
    assert not page.sound.key and not page.listen.isEnabled()
    calls = []

    def fetch(self, url, limit, validator):
        calls.append(url)
        return payload[url], ''
    payload = {}
    for name in catalog.SOUNDS:
        item = catalog.CUES[name]
        raw = b'cue-' + name.encode()
        payload[item.url] = raw
        monkeypatch.setitem(catalog.CUES, name,
                            catalog.Download(item.url, len(raw), sha256(raw).hexdigest()))
    play = Mock()
    monkeypatch.setattr(page.sound, 'play', play)
    monkeypatch.setattr(Fetch, '__call__', fetch)
    page.get_sound.click()
    wait(page)
    assert calls == list(payload) and not page.sound.key and page.get_sound.isEnabled() is False
    play.assert_not_called()
    page.cue.setCurrentIndex(page.cue.findData('up'))
    page.volume.setValue(30)
    page.listen.click()
    play.assert_called_once_with('up', 30)
    assert 'menu_sound' not in media_config(page.preferences.config())
    page.save.click()
    assert media_config(page.preferences.config())['menu_sound'] == {'key': 'up', 'volume': 30}
    page.sound.navigate(2)
    assert play.call_count == 2
    page.cue.setCurrentIndex(0)
    page.save.click()
    page.sound.navigate(3)
    assert not page.sound.key and play.call_count == 2
    assert page.sound.player is None
    browser.assert_not_called()


def test_partial_pack_does_not_activate_and_modified_files_remain_untouched(ui, monkeypatch):
    page, _, _ = ui
    good = b'example-audio'
    first = catalog.Download(catalog.VIRIX + 'ok.ogg', len(good), sha256(good).hexdigest())
    second = catalog.Download(catalog.VIRIX + 'up.ogg', 1, sha256(b'a').hexdigest())
    fetch = lambda *_: (good, '')
    with pytest.raises(ValueError):
        catalog.obtain((first, second), fetch)
    assert not catalog.installed((first,))
    with pytest.raises(Stopped):
        catalog.obtain((first,), fetch, lambda: True)
    assert not catalog.installed((first,))
    assert catalog.obtain((first,), fetch) == 1
    assert catalog.obtain((first,), Mock(side_effect=AssertionError)) == 0
    old = catalog._directory() / first.name
    old.write_bytes(b'existing-1234')
    assert not catalog.installed((first,))
    with pytest.raises(ValueError):
        catalog.obtain((first,), fetch)
    assert old.read_bytes() == b'existing-1234'
    monkeypatch.setattr(Fetch, '__call__', lambda *args: (b'not those colors', ''))
    page.themes.click()
    wait(page)
    assert 'verification' in page.notice.text() and page.isVisible()
    assert not catalog.extra_themes() and 'theme' not in media_config(page.preferences.config())


def test_theme_is_verified_before_preview_and_apply(ui, monkeypatch):
    from ui.themes import PALETTES
    page, _, _ = ui
    palette = {k: {'name': 'Teal', 'hex': '#81c8be'} for k in
               ('crust', 'base', 'surface1', 'teal', 'peach', 'mauve')}
    raw = json.dumps({name: dict(name=name, colors=palette) for name in catalog.FLAVORS}).encode()
    offer = catalog.Download(catalog.THEME.url, len(raw), sha256(raw).hexdigest())
    monkeypatch.setattr(catalog, 'THEME', offer)
    monkeypatch.setattr(media_downloads, 'THEME', offer)
    monkeypatch.setattr(Fetch, '__call__', lambda *args: (raw, ''))
    for key in catalog.FLAVORS:
        monkeypatch.setitem(PALETTES, 'cat.' + key, PALETTES['midnight'])
    monkeypatch.setattr('ui.pages.media_paks.apply_theme', Mock())
    page.themes.click()
    wait(page)
    themes = page.media.themes
    assert len(themes.tiles) == 7 and themes.saved == 'midnight' and themes.preview == 'midnight'
    assert not page.isVisible()
    themes.tiles['cat.mocha'].click()
    assert themes.preview == 'cat.mocha' and 'theme' not in media_config(page.preferences.config())
    themes.apply.click()
    assert media_config(page.preferences.config())['theme'] == 'cat.mocha'


def frame_source(monkeypatch, game, data, *, broken=False):
    name = 'Meteor (USA).png'
    blob = sha1(b'blob %d\0' % len(data) + data, usedforsecurity=False).hexdigest()
    tree = [dict(mode='100644', type='blob', path=name, sha=blob, size=len(data)),
            dict(mode='100644', type='blob', path='setup.cfg', sha='c'*40, size=32)]
    raw = json.dumps(dict(tree=tree, truncated=False, sha='a'*40)).encode()
    names = json.dumps([(name, blob, len(data))], separators=(',', ':')).encode()
    pin = 'c'*64 if broken else sha256(names).hexdigest()
    monkeypatch.setitem(catalog.FRAMES, game.rvdb_platform_id, ('NES', 'e'*40, 'a'*40, pin))
    calls = []

    def fetch(url, limit, validator):
        calls.append(url)
        if url.endswith('a'*40):
            return raw, ''
        assert url.endswith('Meteor%20%28USA%29.png')
        return data, ''
    return calls, fetch


def test_game_frame_preview_never_auto_applies_or_escapes_its_edition(ui, monkeypatch):
    page, game, _ = ui
    calls, fetch = frame_source(monkeypatch, game, frame())
    monkeypatch.setattr(Fetch, '__call__', lambda self, *args: fetch(*args))
    page.select('Bezels')
    page.frame.click()
    wait(page)
    assert len(calls) == 2 and page.media.bezels.preview.frame is not None
    assert page.media.bezels.edition == game.local_file_id
    assert not game_display(page.preferences.config(), NES, game.local_file_id).customized
    page.media.bezels.apply.click()
    result = page.preferences.config()
    assert game_display(result, NES, game.local_file_id).customized
    assert not game_display(result, NES, 'local-file:different').customized
    assert not frame_id(result, NES)
    assert not frame_id(result, SNES)


def test_changed_index_and_game_refuse_the_download(ui, monkeypatch):
    page, game, _ = ui
    calls, fetch = frame_source(monkeypatch, game, frame(), broken=True)
    with pytest.raises(ValueError, match='reviewed collection'):
        catalog.game_frame(Target.from_game(game), fetch)
    assert len(calls) == 1
    page.select('Bezels')
    page.bound_game = game, key_for(game)
    game.local_file_id = 'other'
    page._preview_frame(frame(), '')
    assert 'changed' in page.notice.text() and page.isVisible()


@pytest.mark.parametrize('system', [NES, SNES, GENESIS, MASTER_SYSTEM, GAME_GEAR, SG1000])
def test_installed_game_offers_preview_without_network_then_apply_only_to_this_file(ui, system):
    from services.media_paks import DISPLAY_SYSTEMS, install_bezel, installed_bezel
    page, game, browser = ui
    assert 'day' in PICTURES[system] and system in catalog.FRAMES
    assert catalog.LICENSES[system].endswith('/bezelproject-' + catalog.FRAMES[system][0])
    game.rvdb_platform_id = system
    data = frame()
    before = page.preferences.config()
    digest = install_bezel(system, game.local_file_id, data)
    assert digest == sha256(data).hexdigest()
    assert install_bezel(system, game.local_file_id, data) == digest
    assert installed_bezel(system, 'other') == ''
    assert installed_bezel(NES if system != NES else SNES, game.local_file_id) == ''
    page.select('Bezels')
    assert DISPLAY_SYSTEMS[system] in page.games.currentText()
    assert page.frame.text() == 'Preview game bezel'
    page.frame.click()
    panel = page.media.bezels
    assert not page.worker and panel.edition == game.local_file_id
    assert panel.mode.currentData() == 'game' and panel.preview.frame
    assert panel.download.isHidden() and page.preferences.config() == before
    panel.apply.click()
    result = page.preferences.config()
    assert game_display(result, system, game.local_file_id).frame == digest
    assert not game_display(result, system, 'other').customized and not frame_id(result, system)
    panel.load()
    assert panel.mode.currentData() == 'game' and not panel.apply.isEnabled()
    browser.assert_not_called()


def test_changed_downloaded_bezel_never_turns_preview_into_download(ui):
    from services.media_paks import install_bezel, _image_folder
    page, game, _ = ui
    before = page.preferences.config()
    install_bezel(NES, game.local_file_id, frame())
    page.select('Bezels')
    ref, = (_image_folder() / 'games').iterdir()
    ref.unlink()
    page.frame.click()
    assert not page.worker and 'changed' in page.notice.text()
    assert page.frame.text() == 'Get game bezel' and page.preferences.config() == before


def test_console_collection_opens_a_valid_preview_after_browsing_other_systems(ui):
    from services.emulators.models import GB
    page, game, browser = ui
    page.reject()
    media = page.media
    before = page.preferences.config()
    media.tabs.setCurrentWidget(media.bezels)
    console = media.bezels.console
    console.setCurrentIndex(console.findData(GB))
    assert media.bezels.mode.findData('day') < 0
    media.show_packs()
    media.shelf.cards['duimon'].click()
    assert console.currentData() in PICTURES and media.bezels.mode.currentData() == 'day'
    assert not media.bezels.pending and page.preferences.config() == before
    browser.assert_not_called()


@pytest.mark.parametrize('system', [NES, SNES])
def test_duimon_explicit_preview_choices_have_distinct_pins(ui, system):
    page, _, _ = ui
    panel = page.media.bezels
    panel.console.setCurrentIndex(panel.console.findData(system))
    pins = PICTURES[system]
    assert len(pins) == len({pic.digest for pic in pins.values()}) == 6
    for code, picture in pins.items():
        panel.mode.setCurrentIndex(panel.mode.findData(code))
        assert picture.url.startswith('https://raw.githubusercontent.com/Duimon/Retroarch-Overlays/')
        assert picture.size_text in panel.download.text()
        assert f'{picture.size:,} bytes' in panel.download.toolTip()
        assert panel.preview.frame is None and not panel.download.isHidden()


def test_cancel_after_worker_completion_before_result_does_not_open_preview(ui, monkeypatch):
    page, game, browser = ui
    page.select('Bezels')
    calls, fetch = frame_source(monkeypatch, game, frame())
    monkeypatch.setattr(Fetch, '__call__', lambda self, *args: fetch(*args))
    page.frame.click()
    assert page.worker.wait(3000) and len(calls) == 2
    page.cancel.click()
    wait(page)
    assert page.isVisible() and page.notice.text() == 'Cancelled.'
    assert page.media.bezels.local is None


def test_curation_links_and_explicit_folder_for_static_boxes(ui):
    from services.artwork.service import ArtworkService
    from services.media_paks import CONSOLES
    page, game, browser = ui
    page.select('Artwork')
    base = page.jobs.directory
    assert not base.exists()
    for i, system in enumerate(CONSOLES):
        page.pack.setCurrentIndex(i)
        assert not (base / CONSOLES[system]).exists()
        page.pack_site.click()
        assert browser.call_args.args[0].toString() == catalog.BOX_PACKS[system][1]
        assert not (base / CONSOLES[system]).exists()
        page.pack_folder.click()
        folder = base / CONSOLES[system] / '3D Boxes'
        assert folder.is_dir() and browser.call_args.args[0].toLocalFile() == str(folder)
    image = base / 'NES' / '3D Boxes' / 'Meteor (USA).png'
    image.write_bytes(frame())
    assert ArtworkService(base, card='render').get_artwork(game) == str(image)
    assert game.artwork_items[0].role == 'render' and game.artwork_style == ''
    assert not page.jobs.worker


def test_box_directory_does_not_traverse_redirected_storage(ui, tmp_path):
    page, _, browser = ui
    page.select('Artwork')
    base = page.jobs.directory
    base.mkdir(parents=True)
    other = tmp_path / 'personal'
    other.mkdir()
    (base / 'NES').symlink_to(other)
    page.pack_folder.click()
    browser.assert_not_called()
    assert not list(other.iterdir())


def _settle_import(dialog):
    end = monotonic() + 8
    while dialog.busy and monotonic() < end:
        QTest.qWait(10)
    assert not dialog.busy, dialog.notice.text()
    QApplication.processEvents()


def test_pack_shelf_opens_every_collection_without_implicit_transfers(ui):
    from ui.pages.media_hub import EXTRAS
    from ui.sidebar import MEDIA
    page, game, browser = ui
    page.reject()
    window = page.window_owner
    media, shelf = page.media, page.media.shelf
    start = page.preferences.config()
    assert window.workspaces.title.text() == 'Media'
    assert shelf.system_cards == {'local/platform.arcade', 'local/libretro.snk.neo.geo'}
    assert len(shelf.cards) == len(EXTRAS) + 6
    for index, expected in ((1, 6), (2, len(EXTRAS)), (0, len(shelf.cards))):
        shelf.filter.setCurrentIndex(index)
        assert sum(c.isVisible() for c in shelf.cards.values()) == expected
    shelf.search.setText('emuMOVIES')
    assert {k for k, c in shelf.cards.items() if c.isVisible()} == {
        'collection', 'boxes', 'clips', 'intro', 'overlays'}
    shelf.search.setText('no results here')
    assert shelf.empty.isVisible()
    shelf.search.clear()
    providers = {'boxes': 'art', 'clips': 'video', 'intro': 'theme', 'overlays': 'overlay', 'collection': 'art'}
    groups = {'art': 'Artwork', 'sounds': 'Sounds', 'themes': 'Themes', 'frames': 'Bezels'}
    for key, tile in shelf.cards.items():
        media.show_packs()
        assert tile.toolTip() and tile.isVisible()
        tile.click()
        QApplication.processEvents()
        if key in providers:
            dlg = page.emumovies
            assert dlg.isVisible() and dlg.kind == providers[key]
            assert dlg.process is None and not dlg.pack and not dlg.busy
            if key == 'boxes':
                assert dlg.role.currentData() == 'render'
            dlg.reject()
        elif key in groups:
            assert page.isVisible() and page.GROUPS[page.stack.currentIndex()] == groups[key]
            assert not page.worker
            page.reject()
        elif key in shelf.system_cards:
            assert media.bezels.isVisible() and media.bezels.console.currentData() == key[6:]
            assert media.bezels.mode.currentData() == 'classic' and media.bezels.preview.frame
            assert media.bezels.download.isHidden()
        elif key.startswith('local/'):
            assert media.title_label.text() == key[6:] and media.included.isVisible()
            assert len(media.visual_list) == 2
            media.back_to_packs.click()
            assert shelf.isVisible() and media.visual_list.count() == 8
        elif key == 'duimon':
            assert media.bezels.isVisible() and media.bezels.mode.currentData() == 'day'
        else:
            assert key in ('effect', 'orion') and media.creators.isVisible()
    for route, kind in (('Overlays', 'overlay'), ('Shaders', 'shader')):
        window.pages.show_page(route)
        window.pages.pages[route].included.click()
        assert media.included.isVisible() and media.type_filter.currentData() == kind
        assert all(s.asset.asset_type.value == kind for s in media.statuses)
        bar = window.workspaces.tabs[MEDIA]
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(0).center())
        assert media.shelf.isVisible()
    assert page.preferences.config() == start
    browser.assert_not_called()


def test_private_browser_handoff_then_apply_one_picture(ui, tmp_path, monkeypatch):
    from pathlib import Path
    from services.artwork.collection import Album
    from ui.widgets import emumovies_browser
    page, game, browser = ui
    album, key = Album(page.jobs.directory), key_for(game)
    pinned = album.add(key, 'back', frame())
    album.update(key, choice=pinned.choice)
    # Replace only the browser, preserving the real child process, temporary
    # handoff, file recognition, selection, check and publication.
    child = tmp_path / 'fake.py'
    child.write_text(
        'from pathlib import Path\nimport sys, os\nurl, folder = sys.argv[1:]\n'
        'assert url.startswith("https://emumovies.com/files/") and "TEST_SECRET" not in os.environ\n'
        'p = Path(folder)\nassert p.is_dir() and not p.stat().st_mode & 0o077\n'
        '(p / "name").write_text("Meteor.png")\n'
        f'(p / "media").write_bytes({frame()!r})\n')
    monkeypatch.setattr(emumovies_browser, '__file__', str(child))
    monkeypatch.setenv('TEST_SECRET', 'example')
    page.open_emumovies('Artwork', game, role='front')
    dlg = page.emumovies
    assert dlg.login.isEnabled() and not dlg.temporary and not dlg.pack
    dlg.login.click()
    _settle_import(dlg)
    assert dlg.pack and dlg.pack.name == 'Meteor.png', dlg.notice.text()
    path = Path(dlg.temporary.name)
    assert len(album.read(key).pictures) == 1 and not dlg.applied
    dlg.add.click()
    _settle_import(dlg)
    assert dlg.imported == 1 and dlg.applied == {'art'}, dlg.notice.text()
    record = album.read(key)
    assert record.choice == pinned.choice and {p.role for p in record.pictures} == {'front', 'back'}
    dlg.reject()
    assert page.emumovies is None and not path.exists()
    browser.assert_not_called()


def test_select_zip_items_for_art_video_bezel_and_overlay(ui, tmp_path):
    import zipfile
    from services.emumovies import overlay_root
    from services.media_paks import find_movie, frame_data
    from services.artwork.collection import Album
    page, game, browser = ui
    def atom(tag, body):
        return (8 + len(body)).to_bytes(4, 'big') + tag + body
    mp4 = atom(b'ftyp', b'isom0000') + atom(b'mdat', b'data') + atom(b'moov', b'metadata')
    path = tmp_path / 'Meteor.zip'
    image = frame()
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('pack/Meteor (USA).png', image)
        z.writestr('pack/Meteor.cfg', 'this is not a trusted preset')
        z.writestr('pack/Meteor.mp4', mp4)
        z.writestr('never-run.py', 'raise Exception')
    original = path.read_bytes()
    page.preferences.choose_fullscreen(NES, True, edition=game.local_file_id)
    page.open_emumovies('Artwork', game, role='back')
    dlg = page.emumovies
    dlg.review_file(path)
    _settle_import(dlg)
    for kind in ('art', 'bezel', 'overlay', 'video'):
        dlg.kind_box.setCurrentIndex(dlg.kind_box.findData(kind))
        assert dlg.listing.count() == 1 and dlg.add.isEnabled(), (kind, dlg.notice.text())
        dlg.add.click()
        _settle_import(dlg)
        assert dlg.imported == 1 and kind in dlg.applied, dlg.notice.text()
        assert not dlg.add.isEnabled()
    dlg.reject()
    current = page.preferences.config()
    picture, = Album(page.jobs.directory).read(key_for(game)).pictures
    assert picture.role == 'back'
    display = game_display(current, NES, game.local_file_id)
    assert display.fullscreen and frame_data(NES, display.frame)[0] == image
    assert not frame_id(current, NES) and not frame_id(current, SNES)
    assert find_movie(current, game).read() == mp4 and path.read_bytes() == original
    folder = overlay_root(current)
    cfg, = folder.glob('*.cfg')
    png, = folder.glob('*.png')
    assert png.read_bytes() == image and png.name in cfg.read_text()
    assert 'not a trusted preset' not in cfg.read_text() and len(list(folder.iterdir())) == 2
    overlays = page.window_owner.pages.pages['Overlays']
    assert len(overlays.overlays) == 1 and overlays.overlays[0].ready
    browser.assert_not_called()


def test_system_import_filter_skip_conflicts_and_reject_partial_corruption(ui, tmp_path):
    import zipfile
    from services.artwork.collection import Album
    page, game, browser = ui
    second = Game('Comet', 'NES', 1991, '', 'test', rvdb_platform_id=NES, local_file_id='comet', rom='/mock/C.nes')
    other = Game('Nova', 'NES', 1991, '', 'test', rvdb_platform_id=NES, local_file_id='nova', rom='/mock/N.nes')
    page.jobs.library.set_games([game, second, other])
    page.open_emumovies('Artwork', platform=NES)
    dlg = page.emumovies
    path = tmp_path / 'pack.zip'
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('Meteor.png', frame())
        z.writestr('Comet.png', b'not an image' * 40)
        z.writestr('Nova (Japan).png', frame())
        z.writestr('Nova (Europe).png', frame())
    dlg.review_file(path)
    _settle_import(dlg)
    assert dlg.batch and dlg.listing.count() == 2
    assert not dlg._selected()
    dlg.mark.click()
    assert dlg._selected() == (0, 1)
    dlg.add.click()
    _settle_import(dlg)
    album = Album(page.jobs.directory)
    assert not dlg.applied and not album.read(key_for(game)).pictures
    dlg.search.setText('meteor')
    assert dlg._selected() == (0,)
    dlg.add.click()
    _settle_import(dlg)
    assert dlg.imported == 1 and album.read(key_for(game)).pictures
    assert not any(album.read(key_for(g)).pictures for g in (other, second))
    dlg.reject()
    browser.assert_not_called()


def test_rejected_changed_pack_and_library_invalidation(ui, tmp_path):
    page, game, _ = ui
    page.open_emumovies('Artwork', game)
    dlg = page.emumovies
    path = tmp_path / 'Meteor.png'
    path.write_bytes(frame())
    dlg.review_file(path)
    _settle_import(dlg)
    assert dlg.add.isEnabled()
    path.write_bytes(b'changed')
    dlg.add.click()
    _settle_import(dlg)
    assert not dlg.applied and 'changed' in dlg.notice.text()
    page.jobs.library.catalog_changed.emit()
    assert dlg.stale and not dlg.add.isEnabled() and not dlg.scroll.isEnabled()
    dlg.reject()


def test_bezel_changed_during_media_validation_is_preserved(ui, tmp_path):
    page, game, _ = ui
    path = tmp_path / 'Frame.png'
    data = frame()
    path.write_bytes(data)
    page.open_emumovies('Bezels', game)
    dlg = page.emumovies
    dlg.review_file(path)
    _settle_import(dlg)
    assert dlg.add.isEnabled() and dlg.picker.game == game
    dlg.add.click()
    # Simulate another window changing this edition before the queued result.
    page.preferences.choose_frame(NES, 'classic', edition=game.local_file_id)
    _settle_import(dlg)
    assert 'bezel changed' in dlg.notice.text() and not dlg.applied
    assert game_display(page.preferences.config(), NES, game.local_file_id).frame == 'classic'
    dlg.picker.scope.setCurrentIndex(dlg.picker.scope.findData('system'))
    dlg.listing.setCurrentRow(0)
    assert dlg.add.isEnabled() and not dlg.picker.game
    dlg.add.click()
    _settle_import(dlg)
    config = page.preferences.config()
    assert dlg.applied == {'bezel'} and frame_id(config, NES) == sha256(data).hexdigest()
    assert not frame_id(config, SNES) and game_display(config, NES, game.local_file_id).frame == 'classic'
    dlg.reject()


def test_private_sign_in_failure_and_cancel_keep_import_idle(ui, tmp_path, monkeypatch):
    from pathlib import Path
    from ui.widgets import emumovies_browser
    page, game, browser = ui
    child = tmp_path / 'browser.py'
    child.write_text('raise SystemExit(4)\n')
    monkeypatch.setattr(emumovies_browser, '__file__', str(child))
    page.open_emumovies('Videos', game)
    dlg = page.emumovies
    dlg.login.click()
    _settle_import(dlg)
    assert 'Use my browser' in dlg.notice.text() and not dlg.temporary
    assert not dlg.pack and not dlg.applied
    child.write_text(
        'import signal, sys, time\nfrom pathlib import Path\n'
        'signal.signal(signal.SIGTERM, signal.SIG_IGN)\n'
        '(Path(sys.argv[2]) / "ready").touch()\ntime.sleep(8)\n')
    dlg.login.click()
    folder = Path(dlg.temporary.name)
    deadline = monotonic() + 4
    while not (folder / 'ready').exists() and monotonic() < deadline:
        QTest.qWait(10)
    assert (folder / 'ready').exists()
    dlg.reject()
    deadline = monotonic() + 5
    while page.emumovies is not None and monotonic() < deadline:
        QTest.qWait(10)
    assert not folder.exists() and page.emumovies is None
    browser.assert_not_called()


def test_artwork_editor_keeps_target_through_tabs_and_emumovies(ui):
    page, first, browser = ui
    page.reject()
    library, media = page.jobs.library, page.media
    second = Game('Nova', 'SNES', 1992, '', 'test', rvdb_platform_id=SNES,
                  local_file_id='local-file:nova', rom='/local/Nova.sfc')
    library.set_games([first, second])
    library.details.show_game(first)
    media.tabs.setCurrentWidget(media.artwork)
    QApplication.processEvents()
    picker = media.artwork.picker
    assert picker.game is first
    picker.system.setCurrentIndex(picker.system.findData(SNES))
    picker.games.setCurrentIndex(1)
    assert picker.game is second
    media.tabs.setCurrentWidget(media.themes)
    media.tabs.setCurrentWidget(media.artwork)
    assert media.artwork.picker.game is second
    media.downloads_button.click()
    assert page.pack.currentData() == SNES
    page.emumovies_button.click()
    dlg = page.emumovies
    assert dlg.picker.game is second and dlg.kind == 'art'
    dlg.reject()
    page.pack.setCurrentIndex(page.pack.findData(NES))
    page.emumovies_button.click()
    dlg = page.emumovies
    assert dlg.picker.game is None and dlg.picker.platform == NES
    dlg.reject()
    page.reject()
    picker.system.setCurrentIndex(picker.system.findData(NES))
    picker.games.setCurrentIndex(1)
    assert picker.game is first
    window = page.window_owner
    window.pages.show_page('Library')
    library.details.show_game(second)
    window.pages.show_page('RetroVault Visuals')
    media.tabs.setCurrentWidget(media.artwork)
    assert media.artwork.picker.game is second
    media.studio_button.click()
    studio = window.media_studio.dialog
    assert studio.section == 'art' and studio.picker.game is second
    studio.reject()
    browser.assert_not_called()
