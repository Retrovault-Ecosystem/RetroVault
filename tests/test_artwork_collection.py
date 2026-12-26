"""Offline artwork behavior. Everything here is a generated fixture or a fake provider."""
from dataclasses import replace
from hashlib import sha1
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QBuffer, QIODevice
from PyQt6.QtGui import QColor, QImage

from services.artwork.catalog import (API, CATALOG, RAW, SCANS, Catalog, CatalogError, Index,
                                      MissingMedia, Stopped, Target, title_key, tree)
from services.artwork.collection import (Album, BOXES, LIBRETRO, Image, Options, face_set,
                                         key_for, image_type)
from services.artwork.download import ArtworkPass
from services.artwork.service import ArtworkService
from services.library.models import Game
from services.media_paks import NES, SNES
from ui.widgets.media_download import request_for

ONE = '2f174bf2-0000-4000-ab32-cc4577e53d1d.png'
TWO = 'r2_ee01c578-0000-4032-a188-d5ea117bc111.jpg'
THREE = '1dd155b8-ccc1-43cf-ba41-83c926ecaf15.png'
SLUG = 'nintendo-entertainment-system'
REPO = 'libretro-thumbnails/Nintendo_-_Nintendo_Entertainment_System/'
COVERS = CATALOG + 'covers/' + SLUG + '/m.json'
FACES = CATALOG + 'faces/' + SLUG + '/m.json'
SHA = 'a' * 40


def picture(color='#ae552b', fmt='png'):
    image = QImage(42, 64, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    stream = QBuffer()
    stream.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(stream, fmt)
    return bytes(stream.data())


def game(name='Moon Run (USA)', system=NES, key='alpha'):
    return Game(name, 'NES', 1992, 'Arcade', 'test', rom='/library/' + name + '.nes',
                local_file_id=key, rvdb_platform_id=system)


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_DATA_HOME', str(tmp_path / 'data'))
    monkeypatch.setenv('XDG_CACHE_HOME', str(tmp_path / 'cache'))
    monkeypatch.setattr('services.artwork.download.free_space', lambda path: None)
    front, back, alt = picture(), picture('blue'), picture('yellow', 'jpg')
    snap = picture('teal')
    oid = sha1(b'blob %d\0' % len(snap) + snap, usedforsecurity=False).hexdigest()
    rows = {
        CATALOG + 'manifest.json': dict(format=1, version='2026-01-01', images=SCANS,
            platforms={'NES': dict(dir=SLUG, buckets=['m'], faces=['m'])}),
        COVERS: {'moonrun': [[41, 'Moon Run', [['Europe', TWO], ['North America', ONE]]]]},
        FACES: {'41': {'back': [['North America', THREE]]}},
        SCANS + ONE: front, SCANS + TWO: alt, SCANS + THREE: back,
        API + REPO + 'git/trees/master': dict(truncated=False, tree=[
            dict(mode='040000', type='tree', path='Named_Snaps', sha=SHA)]),
        API + REPO + 'git/trees/' + SHA: dict(sha=SHA, truncated=False, tree=[
            dict(mode='100644', type='blob', path='Moon Run (USA).png', sha=oid, size=len(snap))]),
        RAW + REPO + 'master/Named_Snaps/Moon%20Run%20%28USA%29.png': snap,
    }
    calls = []

    def fetch(url, limit, validator):
        calls.append((url, validator))
        value = rows[url]
        if isinstance(value, Exception):
            raise value
        raw = json.dumps(value).encode() if isinstance(value, dict) else value
        return raw, '"revision1"'

    current = game()
    path = tmp_path / Path(current.rom).name
    path.write_bytes(b'offline game fixture')
    current.rom = str(path)
    return SimpleNamespace(folder=tmp_path / 'pictures', rows=rows, calls=calls, fetch=fetch,
                           game=current, options=Options(missing=True, thumbnails=False))


def job(p, mode='auto', *, games=None, now=1000000, **kw):
    engine = ArtworkPass(p.folder, replace(p.options, **kw), mode, p.fetch, now=now)
    return engine.run([Target.from_game(g) for g in (games or [p.game])])


def show(p, card='front'):
    return ArtworkService(p.folder, card=card).get_artwork(p.game)


def test_local_first_automatic_only_after_opt_in_and_fresh_process(profile):
    p = profile
    assert Options.read({}) == Options() and Options.read({'library_artwork': {'missing': '1'}}) == Options()
    assert job(p, missing=False).saved == 0
    assert not p.calls and not p.folder.exists()
    assert job(p, games=[p.game, p.game]).saved == 1
    assert p.calls[-1] == (SCANS + ONE, '')
    p.calls.clear()
    p.game = replace(game(), rom=p.game.rom)
    saved = Path(show(p))
    assert saved.read_bytes() == p.rows[SCANS + ONE]
    assert job(p).saved == 0 and not p.calls
    assert job(p, 'missing').saved == 0 and not p.calls
    saved.unlink()
    assert show(p) is None
    assert job(p).saved == 1 and Path(show(p)).is_file()
    p.calls.clear()
    p.game = game('Renamed', key='alpha')
    assert show(p) == str(saved) and not p.calls
    p.game = game(system=SNES)
    assert not show(p)


def test_typed_folder_never_uses_back_as_front_and_local_precedes_download(profile):
    p = profile
    root = p.folder / 'NES'
    back = root / 'Box - Back' / (p.game.name + '.png')
    back.parent.mkdir(parents=True)
    back.write_bytes(picture('orange'))
    assert not show(p)
    assert [i.role for i in p.game.artwork_items] == ['back']
    assert show(p, 'back') == str(back)
    front = root / (p.game.name + ' - front.png')
    front.write_bytes(picture('green'))
    assert show(p) == str(front)
    assert job(p, roles=('front', 'back')).saved == 0 and not p.calls
    assert job(p, 'refresh').saved == 1
    assert show(p) == str(front)
    assert front.read_bytes() == picture('green')


def test_alternatives_and_regional_faces(profile):
    p = profile
    assert job(p, 'missing', roles=('front', 'back'), regions=True).saved == 3
    assert Path(show(p, '3d')).read_bytes() == picture() and p.game.artwork_style == '3d'
    pictures = p.game.artwork_items
    assert face_set(pictures)['back'].path.endswith('.png')
    eu = next(i for i in pictures if i.region == 'Europe')
    assert face_set(pictures, eu)['back'] is None
    album = Album(p.folder)
    album.update(key_for(p.game), choice=eu.choice)
    assert show(p, '3d') == eu.path and not p.game.artwork_style
    p.rows[SCANS + TWO] = picture('red')
    assert job(p, 'refresh', regions=True).saved == 1
    assert show(p) == eu.path and Path(eu.path).read_bytes() == picture('yellow', 'jpg')


def test_explicit_faces_cannot_bypass_the_front_claim_or_replace_an_existing_face(profile):
    p = profile
    target = Target.from_game(p.game)
    selected = replace(p.options, roles=('back', 'front', 'front'), regions=True)

    def choose():
        return ArtworkPass(p.folder, selected, 'refresh', p.fetch, individual=True).run([target])

    # Simulated change of provider picture after a failed transfer. Even
    # the individual box editor must not switch to the other front.
    p.rows[SCANS + ONE] = ValueError('bad scan')
    assert choose().errors == 1
    assert [u for u, _ in p.calls if u.startswith(SCANS)] == [SCANS + ONE]
    p.calls.clear()
    p.rows[COVERS]['moonrun'][0][2] = [['North America', TWO]]
    p.rows[CATALOG + 'manifest.json']['version'] = '2026-02-01'
    assert choose().errors == 1
    assert any(u == COVERS for u, _ in p.calls)
    assert not any(u.startswith(SCANS) for u, _ in p.calls)
    p.rows[COVERS]['moonrun'][0][2] = [['North America', ONE]]
    p.rows[CATALOG + 'manifest.json']['version'] = '2026-03-01'
    p.rows[SCANS + ONE] = picture()
    assert choose().saved == 2
    assert [u for u, _ in p.calls if u.startswith(SCANS)] == [SCANS + ONE, SCANS + THREE]
    p.calls.clear()
    assert choose().saved == 0 and not p.calls
    assert len(Album(p.folder).read(target.key).pictures) == 2
    with pytest.raises(ValueError, match='one game'):
        ArtworkPass(p.folder, selected, 'missing', p.fetch, individual=True).run([target, target])


def test_old_automatic_choices_only_request_one_matching_front(profile):
    p = profile
    old = dict(roles=('front', 'back', 'cart', 'play'), regions=True)
    other = game('Moon Run (Europe)', key='european')
    assert job(p, games=[p.game, other], **old).skipped == 2 and not p.calls
    assert job(p, missing=False, days=30, **old).saved == 1
    assert [url for url, _ in p.calls if url.startswith(SCANS)] == [SCANS + ONE]
    p.calls.clear()
    assert job(p, now=9_000_000, **old).saved == 0 and not p.calls


def test_primary_lookup_without_catalog_skips_revision_pictures_and_ties(profile):
    from services.artwork.catalog import find_png
    p = profile
    target = replace(Target.from_game(p.game), stem='Moon Run (USA) (Rev 2)')
    index = {key.casefold(): [(key + '.png', SHA, 100)] for key in [target.stem, 'Moon Run (USA)']}
    result, = find_png(index, target, 'front', LIBRETRO, RAW, exact=True)
    assert 'Rev' not in result.url and 'USA' in result.url
    p.rows[COVERS]['moonrun'][0][2].append(['North America', THREE])
    assert job(p).unavailable == 1 and not any(u.startswith(SCANS) for u, _ in p.calls)


def test_without_catalog_failed_front_rejects_alternate_even_on_a_second_import(profile):
    p = profile
    p.rows[SCANS + ONE] = b'broken'
    assert job(p).errors == 1
    p.calls.clear()
    p.game = replace(p.game, local_file_id='second-copy')
    p.rows[COVERS]['moonrun'][0][2] = [['North America', THREE]]
    p.rows[CATALOG + 'manifest.json']['version'] = '2026-04-01'
    engine = ArtworkPass(p.folder, p.options, 'refresh', p.fetch, primary=True)
    assert not engine.run([Target.from_game(p.game)]).saved
    assert not any(url.startswith(SCANS) for url, _ in p.calls)
    assert not show(p)


def test_missing_picture_is_not_replaced_by_another_scan(profile):
    p = profile
    assert job(p).saved == 1
    original = Album(p.folder).read(key_for(p.game))
    Path(show(p)).unlink()
    p.calls.clear()
    p.rows[COVERS]['moonrun'][0][2] = [['North America', THREE]]
    p.rows[CATALOG + 'manifest.json']['version'] = '2026-02-01'
    engine = ArtworkPass(p.folder, p.options, 'refresh', p.fetch, primary=True)
    assert engine.run([Target.from_game(p.game)]).saved == 0
    assert not any(url.startswith(SCANS) for url, _ in p.calls)
    assert original.pictures == Album(p.folder).read(key_for(p.game)).pictures


def test_manual_alternatives_are_independent_of_user_files_and_foreign_apps(profile):
    p = profile
    album = Album(p.folder)
    key = key_for(p.game)
    image = album.add(key, 'flyer', picture())
    old = album.read(key)
    album.add(key, 'flyer', picture('pink'))
    with pytest.raises(ValueError, match='changed'):
        album.update(key, expected=old, choice='3d')
    album.update(key, choice=image.choice)
    assert show(p) == image.path
    assert len(p.game.artwork_items) == 2
    p.game = game(key='beta')
    assert not show(p)
    assert all(not i.path.endswith('.png') for i in p.game.artwork_items)


def test_explicit_refresh_and_optional_updates_use_validation_and_keep_last_good(profile):
    p = profile
    job(p)
    old = Path(show(p))
    p.calls.clear()
    assert job(p, days=7, now=1000001).saved == 0 and not p.calls
    p.rows[SCANS + ONE] = None
    assert job(p, days=7, now=2000000, missing=False).skipped == 1 and not p.calls
    assert job(p, 'refresh', now=2000000, missing=False).unchanged == 1
    assert p.calls[-1] == (SCANS + ONE, '"revision1"')
    p.rows[SCANS + ONE] = picture('red')[:-16]
    assert job(p, 'refresh').errors == 1
    assert show(p) == str(old) and old.read_bytes() == picture()
    p.rows[SCANS + ONE] = picture('green')
    assert job(p, 'refresh').saved == 1
    assert Path(show(p)).read_bytes() == picture('green')
    assert old.read_bytes() == picture()


def test_libretro_scoped_name_hash_verification_and_cache(profile):
    p = profile
    p.options = Options(scans=False, roles=('play',), missing=True)
    url = next(k for k in p.rows if k.startswith(RAW + REPO))
    good, p.rows[url] = p.rows[url], picture('red')
    assert job(p, 'missing').errors == 1 and not show(p)
    p.rows[url] = good
    assert job(p, 'missing').saved == 1 and Path(show(p, 'play')).read_bytes() == good
    p.calls.clear()
    assert job(p, 'refresh').unchanged == 1
    assert p.calls == [(API + REPO + 'git/trees/master', '')]
    assert all('library/' not in address and 'alpha' not in address for address in p.rows)


def test_ambiguous_and_nonretail_names_never_borrow_another_cover(profile):
    p = profile
    p.rows[COVERS]['moonrun'].append([42, 'Moon Run', [['', THREE]]])
    assert job(p).unavailable == 1 and not show(p)
    before = list(p.calls)
    assert job(p).skipped == 1 and p.calls == before
    p.game = game('Moon Run (Hack)', key='hack')
    assert job(p).unavailable == 1 and not show(p)
    assert not any(k.startswith(SCANS) for k, _ in p.calls)
    assert title_key('The Moon & Stars') == title_key('Moon and Stars, The')
    assert not title_key('世界 2')


@pytest.mark.parametrize('url', ['file:///tmp/x', 'https://elsewhere.test/file', 'https://x@api.github.com/y',
                                 'https://raw.githubusercontent.com/../evil', 'http://api.github.com/x'])
def test_unsafe_request_refused(url):
    with pytest.raises(ValueError):
        request_for(url)
    with pytest.raises(ValueError):
        request_for(API + 'x', 'bad\nX: 1')
    assert request_for(SCANS + ONE, '"safe"').url().host() == 'images.launchbox-app.com'


def test_catalog_never_takes_an_address_from_remote_data(profile):
    p = profile
    p.rows[CATALOG + 'manifest.json']['images'] = 'http://files.invalid/'
    assert job(p).errors == 1
    assert len(p.calls) == 1
    p.rows[CATALOG + 'manifest.json']['images'] = SCANS
    p.rows[COVERS]['moonrun'][0][2] = [['Europe', '../file.png']]
    assert job(p, 'refresh').errors == 1
    assert len(p.calls) == 3
    with pytest.raises(CatalogError):
        tree(dict(tree=[], truncated=True))


def test_partial_download_and_cancellation_do_not_publish_a_false_complete_record(profile):
    p = profile
    p.rows[SCANS + THREE] = Stopped('offline')
    with pytest.raises(Stopped):
        job(p, 'missing', roles=('front', 'back'))
    assert Path(show(p)).read_bytes() == picture()
    assert set(Album(p.folder).read(key_for(p.game)).checked) == {'front'}
    cancelled = ArtworkPass(p.folder, p.options, 'refresh', p.fetch, cancelled=lambda: True)
    p.calls.clear()
    with pytest.raises(Stopped):
        cancelled.run([Target.from_game(p.game)])
    assert not p.calls


def test_redirected_storage_and_untrusted_record_are_not_accepted(profile, tmp_path):
    p = profile
    outside = tmp_path / 'elsewhere'
    outside.mkdir()
    p.folder.mkdir()
    (p.folder / '.retrovault').symlink_to(outside)
    assert job(p).errors == 1 and not list(outside.iterdir())
    p.folder = tmp_path / 'clean'
    assert job(p).saved == 1
    record = Album(p.folder).index / (key_for(p.game) + '.json')
    doc = json.loads(record.read_text())
    doc['pictures'][0]['path'] = '/etc/passwd'
    record.write_text(json.dumps(doc))
    assert not show(p)
    assert job(p).errors == 1 and json.loads(record.read_text()) == doc


@pytest.mark.parametrize('fmt', ['png', 'jpeg', 'webp'])
def test_static_image_decoder(fmt):
    assert image_type(picture(fmt=fmt)) == ('jpg' if fmt == 'jpeg' else fmt)
    with pytest.raises(ValueError):
        image_type(b'<html>' + picture())


def settle(app, condition=lambda: True):
    from PyQt6.QtCore import QEvent
    from PyQt6.QtTest import QTest
    from time import monotonic
    until = monotonic() + 8
    app.processEvents()  # First deliver any queued scan/publication callbacks.
    while not condition() and monotonic() < until:
        QTest.qWait(10)
    app.processEvents()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert condition()


@pytest.fixture
def desktop(profile, monkeypatch, tmp_path, artwork_app):
    from ui.widgets.media_download import Fetch
    from config import ConfigWriter
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    monkeypatch.setenv('XDG_STATE_HOME', str(tmp_path / 'state'))
    monkeypatch.setattr(Fetch, '__call__', lambda self, *args: profile.fetch(*args))
    app = artwork_app
    from ui.main_window import MainWindow
    ConfigWriter().update({'library': {'sources': []}, 'paths': {'artwork': {'directory': str(profile.folder)}}})
    windows = []

    def open_window():
        win = MainWindow()
        windows.append(win)
        win.show()
        win.pages.show_page('Library')
        return win

    win = open_window()
    settle(app)
    yield SimpleNamespace(window=win, app=app, library=win.pages.pages['Library'], open=open_window,
                          media=win.pages.pages['RetroVault Visuals'], jobs=win.artwork_jobs)
    for win in windows:
        win.close()
        settle(app, lambda: not (win.discovery_jobs.busy or win.artwork_jobs.worker or win.media_downloads.worker))
        win.deleteLater()
    settle(app)


def test_bulk_import_then_offline_startup_and_partial_shelf(desktop, profile, tmp_path):
    from services.artwork import shelf
    p, ui = profile, desktop
    folder = tmp_path / 'nes'
    folder.mkdir()
    (folder / 'Moon Run (USA).nes').write_bytes(b'fictional game')
    (folder / 'Moon Rise.nes').write_bytes(b'second game')
    p.folder.mkdir()
    original = p.folder / 'Moon Rise.png'
    original.write_bytes(picture('purple'))
    p.options.save(ui.jobs.settings)
    ui.window.discovery_jobs.request('import', str(folder))
    settle(ui.app, lambda: not ui.window.discovery_jobs.busy and ui.jobs.worker is None
           and len(ui.library.all_games) == 2 and all(g.artwork for g in ui.library.all_games))
    assert [u for u, _ in p.calls if u.startswith(SCANS)] == [SCANS + ONE]
    assert original.read_bytes() == picture('purple')
    cached = shelf.preview(ui.jobs.config())
    assert len(cached) == 2 and all(g.artwork for g in cached)
    assert all(not hasattr(g, 'rom') for g in cached)
    assert not shelf.preview({'library': {'sources': []}})
    p.calls.clear()
    ui.window.close()
    fresh = ui.open()
    page = fresh.pages.pages['Library']
    assert not page.all_games
    settle(ui.app, lambda: len(page.all_games) == 2 and not fresh.discovery_jobs.busy)
    settle(ui.app, lambda: fresh.artwork_jobs.worker is None)
    assert all(g.artwork and Path(g.artwork).is_file() for g in page.all_games)
    assert fresh.artwork_jobs.preview is None and p.calls == []


def test_individual_system_and_all_refresh_are_scoped(desktop, profile):
    from ui.pages.artwork import ArtworkDialog
    ui, p = desktop, profile
    items = [p.game, game('Moon Run (Europe)', key='beta'), game(system=SNES, key='gamma')]
    ui.library.set_games(items)
    ui.library.grid._pick(items[0])
    ui.window.pages.show_page('RetroVault Visuals')
    ui.media.artwork_button.click()
    settle(ui.app)
    dialog = ui.window.findChild(ArtworkDialog)
    assert dialog.isVisible() and not dialog.auto.isChecked() and not dialog.period.currentData()
    assert p.calls == []
    dialog.thumbnails.setChecked(False)
    for scope, expected in [('selected', 1), (NES, 2), ('all', 3)]:
        dialog.scope.setCurrentIndex(dialog.scope.findData(scope))
        assert len(dialog._games()) == expected
        dialog.refresh.click()
        settle(ui.app, lambda: not ui.jobs.worker)
        assert ui.jobs.total == expected and '0 errors' in ui.jobs.status, ui.jobs.status
        if expected == 1:
            assert items[0].artwork and not items[1].artwork
    assert items[0].artwork != items[1].artwork and not items[2].artwork
    assert not Options.read(ui.jobs.config()).missing
    assert dialog.one_cover.isVisible() and not dialog.all_types.isVisible()
    dialog.scope.setCurrentIndex(dialog.scope.findData('selected'))
    assert dialog.covers.isVisible() and not dialog.one_cover.isVisible()
    dialog.covers.click()
    assert dialog._options().roles == ('front', 'back', 'spine')
    dialog.all_types.click()
    assert dialog.all_types.text() == 'Clear all' and len(dialog._options().roles) == 9
    dialog.all_types.click()
    assert not dialog._options().roles
    dialog.scope.setCurrentIndex(dialog.scope.findData(NES))
    assert dialog.one_cover.isVisible() and dialog._options().roles == ('front',)
    dialog.card.setCurrentIndex(dialog.card.findData('3d'))
    dialog.period.setCurrentIndex(dialog.period.findData(30))
    dialog.save.click()
    settle(ui.app, lambda: not ui.jobs.worker)
    assert Options.read(ui.jobs.config()).days == 30 and items[0].artwork_style == '3d'
    assert not Options.read(ui.jobs.config()).missing


def test_viewer_rotates_real_faces_and_remembers_the_selected_region(desktop, profile):
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    from ui.library.widgets.game_card import CoverPreview
    p, ui = profile, desktop
    job(p, 'missing', roles=('front', 'back'), regions=True)
    p.game.artwork = show(p, '3d')
    ui.library.set_games([p.game])
    ui.library.grid._pick(p.game)
    ui.library.play_bar.open_info()
    ui.library.details.art_button.click()
    settle(ui.app)
    dialog = ui.library.details.findChild(CoverPreview)
    assert dialog.isVisible() and dialog.view.box
    view = dialog.view
    QTest.keyClick(view, Qt.Key.Key_Home)
    front = view.grab().toImage()
    assert view.angle == 0 and front.pixelColor(front.rect().center()).red() > 125
    QTest.keyClick(view, Qt.Key.Key_End)
    back = view.grab().toImage()
    assert view.angle == 180 and back.pixelColor(back.rect().center()).blue() > 200
    assert front != back
    dialog.switch.click()
    assert dialog.mode.currentData() == 'back' and not view.box
    assert dialog.selected.region == 'North America'
    dialog.switch.click()
    assert view.box and view.angle == 180
    dialog.variants.setCurrentIndex(1)
    assert 'back' in view.box.missing and dialog.selected.region == 'Europe'
    view.turn(180)
    assert not dialog.switch.isEnabled()
    dialog.card.click()
    assert p.game.artwork_style == '3d'
    reload_game = game()
    assert ArtworkService(p.folder, card='front').get_artwork(reload_game) == dialog.selected.path
    assert reload_game.artwork_style == '3d'
    dialog.mode.setCurrentIndex(dialog.mode.findData('back'))
    assert not view.box
    QTest.keyClick(view, Qt.Key.Key_Plus)
    assert view.zoom > 1
    dialog.card.click()
    assert p.game.artwork == dialog.selected.path and not p.game.artwork_style
    dialog.reset.click()
    assert p.game.artwork == next(i.path for i in p.game.artwork_items if i.role == 'front')
    dialog.close()


def test_cancelling_an_active_transfer_on_exit_does_not_publish(desktop, profile, monkeypatch):
    from threading import Event
    from ui.widgets.media_download import Fetch
    p, ui = profile, desktop
    ui.library.set_games([p.game])
    entered, leave = Event(), Event()

    def wait_for_cancel(self, url, limit, etag):
        entered.set()
        leave.wait(4)
        return p.fetch(url, limit, etag)
    monkeypatch.setattr(Fetch, '__call__', wait_for_cancel)
    assert ui.jobs.start('missing', [p.game])
    try:
        settle(ui.app, entered.is_set)
        assert not ui.window.close()
    finally:
        leave.set()
    settle(ui.app, lambda: not ui.jobs.worker and not ui.window.isVisible())
    assert not Album(p.folder).read(key_for(p.game)).pictures
    assert 'Cancelled' in ui.jobs.status


def test_missing_alternates_expand_once_and_repair_a_deleted_face(profile):
    p = profile
    assert job(p).saved == 1
    original = show(p)
    p.calls.clear()
    assert job(p, 'missing', regions=True).saved == 1
    assert p.calls == [(SCANS + TWO, '')] and show(p) == original
    p.calls.clear()
    assert job(p, regions=True).saved == 0 and not p.calls
    assert job(p, 'missing', regions=True).saved == 0 and not p.calls
    other, = [i for i in p.game.artwork_items if i.region == 'Europe']
    Path(other.path).unlink()
    assert job(p, regions=True).saved == 0 and not p.calls
    assert job(p, 'missing', regions=True).saved == 1 and show(p) == original
    assert p.calls == [(SCANS + TWO, '')] and Path(other.path).is_file()


def test_two_scans_for_a_single_region_and_mixed_unmarked_faces(profile):
    p = profile
    p.rows[COVERS]['moonrun'][0][2][0][0] = 'North America'
    assert job(p, 'missing', regions=True).saved == 2 and show(p)
    assert len(p.game.artwork_items) == 2
    folder = Image('front', '/file.png')
    back = Image('back', 'a', BOXES, 'Europe')
    spine = Image('spine', 'b', BOXES, 'Japan')
    assert face_set([folder, spine, back], folder) == {'front': folder, 'back': back, 'spine': None}


def test_hyphenated_filename_numbered_alternatives_and_unrelated_folders(profile):
    p = profile
    p.game = game('R-Type')
    p.folder.mkdir()
    for i in (1, 2):
        name = p.folder / f'R-Type - Box - Back-0{i}.png'
        name.write_bytes(picture())
    assert show(p, 'back') and [i.role for i in p.game.artwork_items] == ['back', 'back']
    p.game = game('Other title')
    for sub in ('unknown1', 'unknown2'):
        folder = p.folder / sub
        folder.mkdir()
        (folder / 'Other title.jpg').write_bytes(picture(fmt='jpg'))
    assert not show(p)


def test_cache_substitution_never_displays_unverified_images(profile):
    from PyQt6.QtCore import QSize
    from ui.library.widgets.box_art import picture as render
    p = profile
    assert job(p).saved == 1
    file = Path(show(p))
    assert not render(file, QSize(140, 140)).isNull()
    file.write_bytes(picture('magenta'))
    assert render(file, QSize(140, 140)).isNull()
    assert job(p, 'refresh').errors == 1
    assert file.read_bytes() == picture('magenta')


def test_all_local_art_kinds_are_discoverable_and_can_be_pinned(profile):
    from services.artwork.collection import CARDS, ROLES
    p = profile
    files = {}
    for role, caption in ROLES.items():
        folder = p.folder / 'NES' / caption
        folder.mkdir(parents=True)
        path = folder / (p.game.name + '.png')
        path.write_bytes(picture())
        files[role] = str(path)
    assert show(p) == files['front']
    assert {i.role: i.path for i in p.game.artwork_items} == files
    assert set(ROLES) == set(CARDS) - {'3d'}
    for role, expected in files.items():
        assert show(p, role) == expected
    assert not p.calls


def test_library_toolbar_download_then_update_visible_missing_filter(desktop, profile):
    from ui.pages.artwork import ArtworkDialog
    ui, p = desktop, profile
    ui.library.set_games([p.game])
    ui.library.toolbar.artwork_button.click()
    settle(ui.app)
    popup = ui.window.findChild(ArtworkDialog)
    assert popup.isVisible() and popup.scope.currentData() == 'all'
    assert not popup.all_types.isVisible() and not popup.covers.isVisible()
    assert popup.one_cover.isVisible() and popup._options().roles == ('front',)
    assert not p.calls
    popup.find.click()
    popup.close()
    finder = ui.window.finder
    finder.begin(scope='artwork')
    settle(ui.app, lambda: not ui.jobs.worker)
    assert p.game.artwork and Path(p.game.artwork).is_file()
    assert not finder.results.model().rowCount() and not finder.inspect.isEnabled()
    assert ui.library.toolbar.artwork_button.text() == 'Artwork…'
    finder.close()


def test_neo_geo_added_after_another_system_gets_its_own_front_and_reuses_it(desktop, profile, tmp_path):
    from zipfile import ZipFile
    from services.emulators.models import NEO_GEO

    p, ui = profile, desktop
    slug = 'snk-neo-geo-aes'
    p.rows[CATALOG + 'manifest.json']['platforms']['SNK Neo Geo AES'] = dict(dir=slug, buckets=['m'])
    p.rows[CATALOG + 'covers/' + slug + '/m.json'] = {
        'metalslug': [[5, 'Metal Slug', [['World', THREE]]]]}
    # An unrelated game on another console must not supply the picture.
    p.rows[COVERS]['metalslug'] = [[8, 'Metal Slug', [['World', TWO]]]]
    p.options.save(ui.jobs.settings)
    nes = tmp_path / 'NES'
    nes.mkdir()
    (nes / 'Moon Run (USA).nes').write_bytes(b'fixture')
    ui.window.discovery_jobs.request('import', str(nes))
    settle(ui.app, lambda: len(ui.library.all_games) == 1 and ui.library.all_games[0].artwork
           and not ui.window.discovery_jobs.busy and ui.jobs.worker is None)
    original = Path(ui.library.all_games[0].artwork)
    assert original.read_bytes() == p.rows[SCANS + ONE]
    neo = tmp_path / 'NeoGeo'
    neo.mkdir()
    for filename, member in [('mslug.zip', '201-p1.p1'), ('neogeo.zip', 'sp-s2.sp1')]:
        with ZipFile(neo / filename, 'x') as z:
            z.writestr(member, b'fixture')
    ui.window.discovery_jobs.request('import', str(neo))
    scan = ui.window.discovery_jobs
    settle(ui.app, lambda: not scan.busy or scan.review_dialog is not None)
    if scan.review_dialog:
        scan.review_dialog.accept()
    settle(ui.app, lambda: len(ui.library.all_games) == 2 and not scan.busy and ui.jobs.worker is None
           and all(g.artwork for g in ui.library.all_games))
    other, = [g for g in ui.library.all_games if g.rvdb_platform_id == NEO_GEO]
    assert Path(other.rom).name == 'mslug.zip'
    assert Target.from_game(other).stem == 'Metal Slug'
    assert Path(other.artwork).read_bytes() == p.rows[SCANS + THREE]
    assert original.read_bytes() == p.rows[SCANS + ONE]
    assert '2 with artwork' in ui.jobs.status and '1 new' in ui.jobs.status
    assert [u for u, _ in p.calls if u.startswith(SCANS)] == [SCANS + ONE, SCANS + THREE]
    p.calls.clear()
    ui.window.close()
    fresh = ui.open()
    library = fresh.pages.pages['Library']
    settle(ui.app, lambda: len(library.all_games) == 2 and not fresh.discovery_jobs.busy)
    settle(ui.app, lambda: '2 with artwork' in fresh.artwork_jobs.status)
    assert '0 new' in fresh.artwork_jobs.status and '0 title cards' in fresh.artwork_jobs.status
    assert all(g.artwork for g in library.all_games) and not p.calls


@pytest.mark.parametrize('folder', ['SNK_-_Neo_Geo', 'NeoGeo', 'Neo Geo', 'SNK Neo Geo AES'])
def test_scoped_local_covers_work_for_same_title_on_different_systems(profile, folder):
    from services.emulators.models import NEO_GEO, PSX
    p = profile
    service = ArtworkService(p.folder)
    for name, color in [(folder, 'blue'), ('NES', 'red'), ('PS1', 'green')]:
        dest = p.folder / name / 'Named_Boxarts'
        dest.mkdir(parents=True)
        (dest / 'Metal Slug.png').write_bytes(picture(color))
    for system, platform, stem, color in [(NES, 'NES', 'Metal Slug.nes', 'red'),
                                          (NEO_GEO, 'Neo Geo', 'mslug.zip', 'blue'),
                                          (PSX, 'PlayStation', 'Metal Slug.chd', 'green')]:
        current = replace(game(system=system), platform=platform, rom=str(p.folder.parent / stem))
        assert Path(service.get_artwork(current)).read_bytes() == picture(color)
    assert not service.get_artwork(replace(game(system=SNES), platform='SNES', rom='/other/Metal Slug.sfc'))


def test_all_local_systems_have_independent_folder_scopes(profile):
    from services.game_catalog.platforms import SYSTEMS
    p = profile
    for n, key in enumerate(SYSTEMS):
        dest = p.folder / key / 'Covers'
        dest.mkdir(parents=True)
        (dest / 'New Game.png').write_bytes(picture(QColor.fromRgb(n, 135, 64)))
    service = ArtworkService(p.folder)
    for key, (name, _, _) in SYSTEMS.items():
        current = replace(game('New Game', key), platform=name)
        assert Path(service.get_artwork(current)) == p.folder / key / 'Covers' / 'New Game.png'


def test_arcade_mod_and_location_test_do_not_request_the_retail_game(profile):
    from services.emulators.models import NEO_GEO
    p = profile
    for name in ('crswd2bl', 'samsh5fe'):
        game_file = p.folder.parent / (name + '.zip')
        game_file.write_bytes(b'edition')
        target = replace(game(name, NEO_GEO, name), rom=str(game_file))
        assert not Target.from_game(target).stem
        assert not job(p, games=[target]).saved and not p.calls


@pytest.mark.parametrize('fault', ['checksum', 'removed', 'unreadable'])
def test_unavailable_covers_do_not_starve_later_games(profile, fault):
    p = profile
    repo = API + REPO + 'git/trees/'
    p.rows[repo + 'master']['tree'][0]['path'] = 'Named_Boxarts'
    p.rows[repo + SHA]['tree'] = []
    games = []
    for n, title in enumerate(('Ants', 'Bats', 'Cats', 'Dogs')):
        data = picture(['blue', 'red', 'orange', 'green'][n])
        if n < 3 and fault == 'unreadable':
            data = b'broken picture' * 8  # correct provider hash, invalid image
        blob = sha1(b'blob %d\0' % len(data) + data, usedforsecurity=False).hexdigest()
        p.rows[repo + SHA]['tree'].append(dict(mode='100644', type='blob', path=title + '.png',
                                               sha=blob, size=len(data)))
        if n < 3 and fault == 'removed':
            data = MissingMedia('Removed.')
        elif n < 3 and fault == 'checksum':
            data = b'incorrect'
        p.rows[RAW + REPO + 'master/Named_Boxarts/' + title + '.png'] = data
        path = p.folder.parent / (title + '.nes')
        path.write_bytes(b'rom fixture')
        games.append(replace(game(title, NES, title), rom=str(path)))
    stats = job(p, games=games, scans=False, thumbnails=True)
    assert (stats.examined, stats.errors, stats.saved) == (4, 3, 1)
    assert [bool(ArtworkService(p.folder).get_artwork(g)) for g in games] == [False] * 3 + [True]
    p.calls.clear()
    assert job(p, games=games, scans=False, thumbnails=True).unavailable == 3
    assert p.calls == []


def test_imported_archive_uses_selected_retail_member_only(profile):
    from services.library.scanner import RomScanner
    from services.library.models import Game
    p = profile
    path = p.folder.parent / 'Moon Run.7z'
    path.write_bytes(b'fixture')
    clean = RomScanner().game_for_file(SimpleNamespace(name='test'), str(path), 'set/Moon Run (USA) [!].nes', False)
    assert isinstance(clean, Game) and clean.artwork_member == 'Moon Run (USA) [!].nes'
    clean.rvdb_platform_id = NES
    clean.local_file_id = 'archive'
    assert Target.from_game(clean).region == 'North America'
    for member in ('Moon Run (USA) [h1].nes', 'Moon Run (Prototype).nes', 'Moon Run 2 (USA).nes'):
        test = replace(clean, artwork_member=member)
        assert not job(p, games=[test]).saved and not p.calls
    assert job(p, games=[clean]).saved == 1
    assert [url for url, _ in p.calls if url.startswith(SCANS)] == [SCANS + ONE]


def test_preferred_render_shows_downloaded_front_in_3d_without_another_download(profile, artwork_app):
    from services.artwork.collection import paint_choice
    from ui.library.widgets.game_card import CoverLabel
    p = profile
    assert job(p, card='render').saved == 1
    p.game.artwork = show(p, 'render')
    assert p.game.artwork and p.game.artwork_style == '3d'
    label = CoverLabel()
    label.setFixedSize(160, 200)
    label.show_cover(p.game)
    assert not label.pixmap().isNull()
    front, = p.game.artwork_items
    assert paint_choice(p.game, (front,), front.choice, 'render') == front.path and not p.game.artwork_style
    real = Image('render', str(p.folder / 'render.png'))
    assert paint_choice(p.game, (front, real), '', 'render') == real.path and not p.game.artwork_style
    assert [url for url, _ in p.calls if url.startswith(SCANS)] == [SCANS + ONE]


def test_every_registered_provider_uses_the_shared_system_key_and_no_user_supplied_paths():
    from services.artwork.catalog import system_sources
    from services.game_catalog.platforms import PLATFORMS, REPOSITORIES, SYSTEMS, DISCOVERY_ONLY
    from services.game_catalog.thumbnail_pins import THUMBNAILS
    sources = system_sources()
    assert set(PLATFORMS.values()) <= sources.keys() <= SYSTEMS.keys()
    assert not DISCOVERY_ONLY.intersection(sources)
    assert sources['libretro.snk.neo.geo'] == ('snk-neo-geo-aes', 'SNK_-_Neo_Geo')
    assert sources['libretro.snk.neo.geo.cd'] != sources['libretro.snk.neo.geo']
    for label, (repository, *_) in THUMBNAILS.items():
        if label in REPOSITORIES:
            console = REPOSITORIES[label]
            if console != 'platform.arcade':
                assert sources[console][1] == repository
    assert not any(Target.from_game(game(system='../another-system')).system)


def test_current_import_is_checked_first_but_cannot_override_another_copy(profile):
    p = profile
    new = p.folder.parent / 'Moon View.nes'
    new.write_bytes(b'disposable test')
    second = replace(game('Moon View', key='second'), rom=str(new))
    p.rows[COVERS]['moonview'] = [[9, 'Moon View', [['World', THREE]]]]
    old, fresh = (Target.from_game(g) for g in (p.game, second))
    calls = []
    work = ArtworkPass(p.folder, p.options, 'auto', p.fetch, saved=lambda key, *_: calls.append(key))
    assert work.run((old, fresh), first={fresh.rom}).saved == 2
    assert calls == [fresh.key, old.key]
    assert [url for url, _ in p.calls if url.startswith(SCANS)] == [SCANS + THREE, SCANS + ONE]

    other = replace(fresh, key='9'*64, rom=str(p.game.rom))
    p.calls.clear()
    new_work = ArtworkPass(p.folder, p.options, 'auto', p.fetch)
    assert new_work.run((fresh, other), first={other.rom}).skipped == 2 and not p.calls


@pytest.mark.parametrize('error', [OSError('offline'), MissingMedia('The whole manifest is gone.')])
def test_automatic_failure_still_reports_network_outage_after_three_games(profile, error):
    p = profile
    items = []
    for name in ('A', 'B', 'C', 'D'):
        path = p.folder.parent / (name + '.nes')
        path.write_bytes(b'inert')
        items.append(replace(game(name, key=name), rom=str(path)))
    p.rows[CATALOG + 'manifest.json'] = error
    with pytest.raises(Stopped, match='Three consecutive'):
        job(p, games=items)
    assert len(p.calls) == 3


@pytest.mark.parametrize('status', [404, 410, 403, 429, 503])
def test_missing_picture_is_distinct_from_a_provider_outage_or_limit(artwork_app, status):
    from unittest.mock import Mock
    from ui.widgets.media_download import Fetch
    client = Fetch(lambda: False)
    client.manager = Mock()
    reply = client.manager.get.return_value
    reply.isFinished.return_value = True
    reply.bytesAvailable.return_value = 0
    reply.attribute.return_value = status
    reply.url.return_value = request_for(SCANS + ONE).url()
    with pytest.raises(MissingMedia if status in (404, 410) else Stopped):
        client(SCANS + ONE, 4096)
    client.manager.get.assert_called_once()
    reply.deleteLater.assert_called_once()


def test_new_files_in_registered_folder_get_covers_on_refresh_and_startup(desktop, profile, tmp_path):
    ui, p = desktop, profile
    folder = tmp_path / 'NES'
    folder.mkdir()
    p.options.save(ui.jobs.settings)
    p.rows[COVERS].update({'moonrise': [[42, 'Moon Rise', [['World', TWO]]]],
                           'moonview': [[43, 'Moon View', [['World', THREE]]]]})
    (folder / 'Moon Run.nes').write_bytes(b'first import')
    p.folder.mkdir()
    local = p.folder / 'Moon Run.png'
    local.write_bytes(picture('orange'))

    def watch(window, count):
        page, jobs = window.pages.pages['Library'], window.artwork_jobs
        settle(ui.app, lambda: not window.discovery_jobs.busy and jobs.worker is None
               and f'{count} with artwork' in jobs.status)
        assert len(page.all_games) == count
        assert all(g.artwork for g in page.all_games)
        return {Path(g.rom).stem: Path(g.artwork) for g in page.all_games}

    ui.window.discovery_jobs.request('import', str(folder))
    assert watch(ui.window, 1) == {'Moon Run': local}
    assert not p.calls
    (folder / 'Moon Rise.nes').write_bytes(b'after add games')
    ui.window.discovery_jobs.request('refresh')
    before = watch(ui.window, 2)
    assert before['Moon Rise'].read_bytes() == p.rows[SCANS + TWO]
    assert [url for url, _ in p.calls if url.startswith(SCANS)] == [SCANS + TWO]
    ui.window.close()
    p.calls.clear()
    (folder / 'Moon View.nes').write_bytes(b'while closed')
    after = watch(ui.open(), 3)
    assert after.pop('Moon View').read_bytes() == p.rows[SCANS + THREE]
    assert after == before and local.read_bytes() == picture('orange')
    assert [url for url, _ in p.calls if url.startswith(SCANS)] == [SCANS + THREE]
