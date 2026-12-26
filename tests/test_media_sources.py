"""Offline multi-source selection and installation in isolated Library profiles."""
from collections import Counter
from dataclasses import replace
from hashlib import sha1, sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile
from zlib import crc32

import pytest
from PyQt6.QtCore import QBuffer, QEvent, QIODevice, QObject, Qt, pyqtSignal
from PyQt6.QtGui import QImage, QPainter, QColor
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from config import ConfigWriter
from services import emumovies as em, media_catalog, media_sources as src, member_packs
from services.artwork.catalog import API, RAW, SCANS, Target, Stopped
from services.artwork.collection import Album, key_for
from services.artwork.provider_index import REVISIONS, SCANS_BY_TYPE, scans
from services.game_catalog import store, sync
from services.game_catalog.build import Builder
from services.library.models import Game
from services.media_paks import NES, SNES, NEO_GEO, find_movie, installed_bezel
from ui.widgets import emumovies_browser as web
from ui.widgets.media_download import Fetch
from ui.widgets.media_preview import Bezel
from ui.widgets.member_session import MemberSession


def image(color='#3167a0', *, bezel=False):
    pic = QImage(640, 360, QImage.Format.Format_ARGB32)
    pic.fill(Qt.GlobalColor.transparent)
    with QPainter(pic) as painter:
        width = 110 if bezel else 640
        painter.fillRect(0, 0, width, 360, QColor(color))
        if bezel:
            painter.fillRect(640-width, 0, width, 360, QColor(color))
    data = QBuffer()
    data.open(QIODevice.OpenModeFlag.WriteOnly)
    assert pic.save(data, 'PNG')
    return bytes(data.data())


def video():
    return b''.join((len(content)+8).to_bytes(4, 'big') + name + content for name, content in
                    ((b'ftyp', b'isom0000'), (b'moov', b'video'), (b'mdat', b'data')))


def pack(items):
    stream = BytesIO()
    with ZipFile(stream, 'w') as archive:
        for name, data in items.items():
            archive.writestr(name, data)
    return stream.getvalue()


def member_file(directory, data):
    directory.mkdir()
    (directory / 'name').write_bytes(b'pack.zip')
    (directory / 'media').write_bytes(data)
    return directory


def game(tmp, system=NES, name='Moon Run', market='USA'):
    rom = tmp / system / (name + (f' ({market})' if market else '') + '.zip')
    rom.parent.mkdir(parents=True, exist_ok=True)
    rom.write_bytes(b'inert marker')
    return Game(name, src.LABELS[system], 1987, '', 'test', rom=str(rom),
                rvdb_platform_id=system, local_file_id='local-file:' + system + '/' + name)


def worker():
    return SimpleNamespace(saved=Mock(), progress=Mock(), isInterruptionRequested=Mock(return_value=False))


@pytest.fixture
def profile(tmp_path, monkeypatch):
    for key in ('HOME', 'XDG_CACHE_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME'):
        monkeypatch.setenv(key, str(tmp_path / key))
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    monkeypatch.setattr(sync, '_metadata', Mock(side_effect=AssertionError('unrequested directory')))
    monkeypatch.setattr(Fetch, '__call__', Mock(side_effect=AssertionError('unrequested media')))
    return tmp_path


def download(profile, provider, titles, kinds, fetch, thread=None):
    rows = tuple(src.Game.snapshot(g) for g in titles)
    counts = Counter(row.target.platform for row in rows)
    choice = src.Selection.choose(provider, tuple(counts), kinds, counts)
    receipt = src.Receipt()
    src.download(choice, rows, profile / 'art', fetch, thread or worker(), receipt, Bezel)
    return receipt


def test_offer_matrix_only_joins_valid_sources_and_scopes(profile):
    all_systems = set()
    for name in src.SOURCES:
        available = src.offers(name)
        assert all(set(v) <= src.MEDIA.keys() for v in available.values())
        assert all(v and len(set(v)) == len(v) for v in available.values())
        all_systems.update(available)
    assert all_systems <= src.LABELS.keys()
    assert set(src.offers('libretro')[NEO_GEO]) == {'front', 'title', 'play'}
    assert 'render' in src.offers('launchbox')[NEO_GEO]
    assert set(SCANS_BY_TYPE.values()) <= src.ROLES.keys()
    n = Counter({NES: 1, NEO_GEO: 2})
    item = src.Selection.choose('libretro', [NES, NEO_GEO], ['logo', 'title'], n)
    assert set(item.pairs) == {(NES, 'logo'), (NES, 'title'), (NEO_GEO, 'title')}
    for bad in (replace(item, pairs=item.pairs * 2), replace(item, provider='private-url'),
                replace(item, pairs=((NEO_GEO, 'logo'),)), replace(item, pairs=())):
        with pytest.raises(ValueError):
            bad.check(n)
    with pytest.raises(ValueError):
        src.Selection.choose('libretro', [SNES], ['title'], n)
    assert src.available('github', Counter())[NES] == ('console',)
    assert not src.available('emumovies', Counter())
    assert all(k in src.paks.MOVIE_SYSTEMS for k, packs in em.MEMBER_PACKS.items() if 'video' in packs)
    assert all('day' in rows for rows in src.paks.PICTURES.values())


def thumbnail_tree(data, *, system=NES, folder='Named_Titles', leaf='Moon Run (USA).png'):
    repo = Target('', system, '', '', '', '', ()).system[1]
    revision = REVISIONS[repo]
    repo = 'libretro-thumbnails/' + repo
    tree_id = 'b' * 40
    blob = sha1(b'blob %d\0' % len(data) + data, usedforsecurity=False).hexdigest()
    return {
        API + repo + '/git/trees/' + revision: json.dumps(dict(truncated=False, tree=[
            dict(path=folder, type='tree', mode='040000', sha=tree_id)])).encode(),
        API + repo + '/git/trees/' + tree_id: json.dumps(dict(truncated=False, sha=tree_id, tree=[
            dict(path=leaf, type='blob', mode='100644', sha=blob, size=len(data))])).encode(),
        RAW + repo + '/' + revision + '/' + folder + '/Moon%20Run%20%28USA%29.png': data,
    }


def test_public_multi_system_single_click_validates_and_never_refetches(profile):
    items = [game(profile, system) for system in (NES, SNES)]
    responses = {**thumbnail_tree(image()), **thumbnail_tree(image('#aacccc'), system=SNES)}
    calls = []

    def fetch(url, limit, tag):
        assert url in responses and len(responses[url]) <= limit
        calls.append(url)
        return responses[url], ''

    receipt = download(profile, 'libretro', items, ['title'], fetch)
    assert receipt.counts == {'added': 2}
    assert set(calls) == set(responses) and len(calls) == 6
    for g in items:
        pic, = Album(profile / 'art').read(key_for(g)).pictures
        assert pic.role == 'title' and pic.region == 'North America'
    receipt = download(profile, 'libretro', items, ['title'], fetch)
    assert receipt.counts == {'existing': 2} and len(calls) == 6
    assert not any(str(profile) in u for u in calls)


@pytest.mark.parametrize('reason', ['changed', 'truncated', 'wrong_market', 'damaged', 'cancelled'])
def test_unsafe_or_incomplete_public_transfer_never_attaches(profile, reason):
    title = game(profile)
    blob = image()
    rows = thumbnail_tree(blob, leaf='Moon Run (Japan).png' if reason == 'wrong_market' else 'Moon Run (USA).png')
    job = worker()
    seen = []

    def fetch(url, limit, tag):
        data = rows[url]
        if reason == 'truncated':
            data = data.replace(b'false', b'true')
        if url.startswith(RAW):
            seen.append(url)
            if reason == 'damaged':
                data = data[:-2]
            if reason == 'changed':
                Path(title.rom).write_bytes(b'changing while in flight')
            if reason == 'cancelled':
                job.isInterruptionRequested.return_value = True
        return data, ''

    if reason == 'cancelled':
        with pytest.raises(Stopped):
            download(profile, 'libretro', [title], ['title'], fetch, job)
    else:
        result = download(profile, 'libretro', [title], ['title'], fetch)
        if reason in ('truncated', 'wrong_market'):
            assert not seen
        assert not result.counts['added']
    assert not Album(profile / 'art').read(key_for(title)).pictures


def uuid(i):
    return f'074803f8-1100-4231-a327-{i:012d}.png'


def directory(items, games=None):
    games = games or [(11, 'Nintendo Entertainment System', 'Moon Run')]
    xml = ''.join(f'<Game><DatabaseID>{i}</DatabaseID><Platform>{s}</Platform><Name>{t}</Name>'
                  f'<ReleaseType>Released</ReleaseType></Game>' for i, s, t in games)
    xml += ''.join(f'<GameImage><DatabaseID>{i}</DatabaseID><Type>{kind}</Type><Region>{region}</Region>'
                   f'<FileName>{uuid(n)}</FileName><CRC32>{crc32(data)}</CRC32></GameImage>'
                   for i, kind, n, region, data in items)
    return pack({'Metadata.xml': ('<LaunchBox>' + xml + '</LaunchBox>').encode()})


def test_launchbox_uses_official_id_crc_and_one_kind_per_selection(profile, monkeypatch):
    g = game(profile)
    data = image()
    other = image('#aceace')
    raw = directory([(11, 'Box - 3D', 1, 'North America', data), (11, 'Box - 3D', 2, 'Europe', other),
                     (11, 'Box - Back', 3, 'North America', other), (11, 'Box - Front', 4, 'USA', data),
                     (11, 'Fanart - Box - Front', 5, 'USA', data)])
    get = Mock(return_value=raw)
    monkeypatch.setattr(sync, '_metadata', get)
    fetch = Mock(return_value=(data, ''))
    receipt = download(profile, 'launchbox', [g], ['render'], fetch)
    assert receipt.counts == {'added': 1}
    assert get.call_count == 1 and get.call_args.args[0] == sync.METADATA
    assert fetch.call_count == 1 and fetch.call_args.args[0] == SCANS + uuid(1)
    pic, = Album(profile / 'art').read(key_for(g)).pictures
    assert pic.role == 'render'
    assert download(profile, 'launchbox', [g], ['back'], fetch).counts['errors'] == 1
    assert get.call_count == 1 and fetch.call_count == 2
    assert Album(profile / 'art').read(key_for(g)).pictures == (pic,)


def test_launchbox_rejects_tied_editions_foreign_ids_and_changed_catalog(profile, monkeypatch):
    g = game(profile)
    data = image()
    raw = directory([(11, 'Box - 3D', 1, 'USA', data), (11, 'Box - 3D', 2, 'North America', data),
                     (11, 'Box - Front', 3, 'USA', data)])
    monkeypatch.setattr(sync, '_metadata', Mock(return_value=raw))
    deny = Mock(side_effect=AssertionError)
    assert download(profile, 'launchbox', [g], ['render'], deny).counts == {'unmatched': 1}
    deny.assert_not_called()
    db = sqlite3.connect(profile / 'new.sqlite')
    builder = Builder(db, lambda *_: None)
    metadata = profile / 'new.zip'
    metadata.write_bytes(directory([(42, 'Box - Front', 3, 'USA', data)],
                                   [(42, 'Nintendo Entertainment System', 'Moon Run')]))
    builder.metadata(metadata)
    builder.finish()
    db.close()
    store.publish(profile / 'new.sqlite', None)
    assert download(profile, 'launchbox', [g], ['render'], deny).counts == {'unmatched': 1}
    deny.assert_not_called()


def test_official_metadata_refuses_dtd_and_mixed_payload():
    for raw in [pack({'Metadata.xml': b'<!DOCTYPE x><x/>'}),
                pack({'Metadata.xml': b'<x></x>', 'extra.exe': b'x'}), b'corrupt']:
        with pytest.raises(ValueError):
            scans(raw, {}, lambda: None, lambda _: None)


def test_no_duplicate_lookup_after_bad_metadata_or_overwrite_of_previous_cache(profile, monkeypatch):
    cache = Path(profile, 'XDG_CACHE_HOME/retrovault/media-directory')
    cache.mkdir(parents=True)
    (cache / 'launchbox.zip').write_bytes(b'incomplete')
    broken = pack({'Metadata.xml': b'<!DOCTYPE x><x/>'})
    lookup = Mock(return_value=broken)
    monkeypatch.setattr(sync, '_metadata', lookup)
    fetch = Mock(side_effect=AssertionError)
    titles = [game(profile, name=s) for s in ('Alpha', 'Beta', 'Gamma', 'Delta')]
    with pytest.raises(Stopped, match='LaunchBox list'):
        download(profile, 'launchbox', titles, ['render'], fetch)
    assert lookup.call_count == 1 and (cache / 'launchbox.zip').read_bytes() == b'incomplete'
    fetch.assert_not_called()


def test_no_cross_assignment_of_shared_remote_file(profile, monkeypatch):
    names = [(11, 'Nintendo Entertainment System', 'Moon Run'),
             (12, 'Nintendo Entertainment System', 'Moon Run 2')]
    raw = directory([(n, 'Box - 3D', 1, 'USA', image()) for n in (11, 12)], names)
    monkeypatch.setattr(sync, '_metadata', Mock(return_value=raw))
    fetch = Mock(side_effect=AssertionError)
    items = [game(profile), game(profile, name='Moon Run 2')]
    actual = download(profile, 'launchbox', items, ['render'], fetch)
    assert actual.rows == {(NES, 'render'): {'unmatched': 2}}
    fetch.assert_not_called()


def test_front_reuse_and_each_selected_type_accounted_for_on_error(profile, monkeypatch):
    g = game(profile)
    cover = Album(profile / 'art').add(key_for(g), 'front', image())
    data = image('#ecdabc')
    raw = directory([(11, 'Box - 3D', 1, 'USA', data), (11, 'Box - Back', 2, 'USA', data)])
    monkeypatch.setattr(sync, '_metadata', Mock(return_value=raw))
    fetch = Mock(return_value=(b'invalid content', ''))
    actual = download(profile, 'launchbox', [g], ['front', 'back', 'render'], fetch)
    assert actual.counts == {'existing': 1, 'errors': 1, 'skipped': 1}
    assert actual.rows[NES, 'front'] == {'existing': 1}
    assert len(actual.rows) == 3
    assert Album(profile / 'art').read(key_for(g)).pictures == (cover,)


def test_duplicate_library_games_skipped_per_kind_before_any_transfer(profile):
    original = game(profile)
    alternate = game(profile, market='Japan')
    alternate.local_file_id += '-other'
    fetch = Mock(side_effect=AssertionError)
    receipt = download(profile, 'libretro', [original, alternate], ['title', 'logo'], fetch)
    assert receipt.rows == {(NES, 'title'): {'skipped': 2}, (NES, 'logo'): {'skipped': 2}}
    fetch.assert_not_called()


def test_frames_follow_exact_game_and_console_without_switching_preferences(profile, monkeypatch):
    g = game(profile)
    data = image(bezel=True)
    item = replace(src.paks.PICTURES[NES]['day'], size=len(data), digest=sha256(data).hexdigest())
    monkeypatch.setitem(src.paks.PICTURES[NES], 'day', item)
    blob = sha1(b'blob %d\0' % len(data) + data, usedforsecurity=False).hexdigest()
    index = {'moon run (usa)': [('Moon Run (USA).png', blob, len(data))]}
    listing = Mock(return_value=(index, 'https://raw.githubusercontent.com/'))
    monkeypatch.setattr(media_catalog, 'frame_index', listing)
    fetch = Mock(return_value=(data, ''))
    assert download(profile, 'github', [g], ['console', 'game'], fetch).counts == {'added': 2}
    assert installed_bezel(NES, g.local_file_id) == item.digest
    assert download(profile, 'github', [g], ['console', 'game'], fetch).counts == {'existing': 2}
    # These two deliberately identical pictures need only one transfer.
    assert fetch.call_count == 1 and listing.call_count == 1


def border_sources(monkeypatch):
    system = image('#c84662', bezel=True)
    data = image('#4656be', bezel=True)
    pin = replace(src.paks.PICTURES[NES]['day'], size=len(system), digest=sha256(system).hexdigest())
    monkeypatch.setitem(src.paks.PICTURES[NES], 'day', pin)
    blob = sha1(b'blob %d\0' % len(data) + data, usedforsecurity=False).hexdigest()
    index = {'moon run (usa)': [('Moon Run (USA).png', blob, len(data))]}
    listing = Mock(return_value=(index, 'https://raw.githubusercontent.com/'))
    monkeypatch.setattr(media_catalog, 'frame_index', listing)
    fetch = Mock(side_effect=lambda url, *_: (system if url == pin.url else data, ''))
    return system, data, listing, fetch


def get_borders(profile, g, kinds, fetch, *, config=None):
    choice = src.Selection.choose('github', [NES], kinds, Counter({NES: 1}), overlays=True)
    receipt = src.Receipt()
    settings = config or {'paths': {'overlays': {'directory': str(profile / 'user')}}}
    src.download(choice, (src.Game.snapshot(g),), profile / 'art', fetch, worker(), receipt, Bezel,
                 overlay_config=lambda: settings)
    return receipt


@pytest.mark.parametrize('first', [('console', 'game'), ('overlay', 'game_overlay'),
                                   ('game', 'overlay', 'game_overlay', 'console')])
def test_border_types_share_downloads_even_on_separate_visits(profile, monkeypatch, first):
    g = game(profile)
    system, data, listing, fetch = border_sources(monkeypatch)
    kinds = {'console', 'game', 'overlay', 'game_overlay'}
    assert set(src.offers('github', overlays=True)[NES]) == kinds
    assert set(src.available('github', Counter(), overlays=True)[NES]) == {'console', 'overlay'}
    assert set(src.offers('github')[NES]) == {'console', 'game'}
    assert get_borders(profile, g, first, fetch).counts == {'added': len(first)}
    assert listing.call_count == 1 and fetch.call_count == 2
    assert bool(installed_bezel(NES, g.local_file_id)) == ('game' in first)
    assert bool(src.paks.overlay_picture(NES, g.local_file_id)) == ('game_overlay' in first)
    assert (profile / 'user').exists() == ('overlay' in first)
    listing.side_effect = fetch.side_effect = AssertionError('This visit must work offline.')
    if len(first) < len(kinds):
        assert get_borders(profile, g, kinds.difference(first), fetch).counts == {'added': 2}
    cfg, = (profile / 'user/The Bezel Project').rglob('*.cfg')
    console, = (profile / 'user/Duimon').glob('*.cfg')
    assert cfg.parent.name == src.paks.DISPLAY_SYSTEMS[NES]
    assert cfg.name.startswith('Moon Run USA') and cfg.with_suffix('.png').read_bytes() == data
    assert console.with_suffix('.png').read_bytes() == system
    assert installed_bezel(NES, g.local_file_id) == sha256(data).hexdigest()
    assert src.paks.overlay_picture(NES, g.local_file_id) == sha256(data).hexdigest()
    assert not installed_bezel(SNES, g.local_file_id)
    assert not src.paks.overlay_picture(NES, 'other-file')
    assert f'overlay0_overlay = "{cfg.stem}.png"' in cfg.read_text()
    before = {p: p.stat().st_mtime_ns for p in profile.rglob('*') if p.is_file()}
    assert get_borders(profile, g, kinds, fetch).counts == {'existing': 4}
    assert all(p.stat().st_mtime_ns == when for p, when in before.items())
    cfg.unlink()
    assert get_borders(profile, g, kinds, fetch).counts == {'existing': 3, 'added': 1}
    cfg.write_bytes(b'hand edited')
    with pytest.raises(ValueError, match='edited'):
        get_borders(profile, g, ['game_overlay'], fetch)
    assert cfg.read_bytes() == b'hand edited'


def test_game_overlay_reuses_unindexed_picture_and_never_matches_by_size(profile, monkeypatch):
    g = game(profile)
    _, data, _, fetch = border_sources(monkeypatch)
    root = profile / 'user' / 'custom' / 'NES'
    root.mkdir(parents=True)
    (root / 'saved.png').write_bytes(data)
    (profile / 'user/wrong.png').write_bytes(b'X' * len(data))
    fetch.side_effect = AssertionError('This image already exists under another name.')
    assert get_borders(profile, g, ['game_overlay'], fetch).counts == {'added': 1}
    assert (root / 'saved.png').read_bytes() == data
    assert src.paks.overlay_picture(NES, g.local_file_id) == sha256(data).hexdigest()
    assert not installed_bezel(NES, g.local_file_id)
    assert not (profile / 'user/Duimon').exists()


def test_game_overlay_skips_wrong_region_and_hidden_variant(profile, monkeypatch):
    _, _, listing, fetch = border_sources(monkeypatch)
    assert get_borders(profile, game(profile, market='Japan'), ['game_overlay'], fetch).counts == {'unmatched': 1}
    assert get_borders(profile, game(profile, name='Moon Run (Beta)'), ['game_overlay'], fetch).counts == {'skipped': 1}
    assert listing.call_count == 1 and not fetch.called and not (profile / 'user').exists()


def test_overlay_is_opt_in_and_reuses_verified_border(profile, monkeypatch):
    data = image(bezel=True)
    pin = replace(src.paks.PICTURES[NES]['day'], size=len(data), digest=sha256(data).hexdigest())
    monkeypatch.setitem(src.paks.PICTURES[NES], 'day', pin)
    choice = src.Selection.choose('github', [NES], ['overlay', 'console'], Counter(), overlays=True)
    with pytest.raises(ValueError):
        choice.check(Counter())
    assert 'overlay' not in src.offers('github')[NES]
    fetch = Mock(return_value=(data, ''))
    settings = {'paths': {'overlays': {'directory': str(profile / 'user')}}}
    for expected in ('added', 'existing'):
        receipt = src.Receipt()
        src.download(choice, (), profile / 'art', fetch, worker(), receipt, Bezel,
                     overlay_config=lambda: settings)
        assert receipt.counts == {expected: 2}
    assert fetch.call_count == 1
    cfg, = (profile / 'user/Duimon').glob('*.cfg')
    assert cfg.with_suffix('.png').read_bytes() == data
    assert f'overlay0_overlay = "{cfg.stem}.png"' in cfg.read_text()
    assert not (profile / 'user/EmuMovies').exists()
    cfg.write_bytes(b'changed by user')
    with pytest.raises(ValueError):
        src.download(choice, (), profile / 'art', fetch, worker(), src.Receipt(), Bezel,
                     overlay_config=lambda: settings)
    assert cfg.read_bytes() == b'changed by user'
    assert fetch.call_count == 1


def test_changed_overlay_folder_is_not_a_new_destination(profile, monkeypatch):
    data = image(bezel=True)
    pin = replace(src.paks.PICTURES[NES]['day'], size=len(data), digest=sha256(data).hexdigest())
    monkeypatch.setitem(src.paks.PICTURES[NES], 'day', pin)
    choice = src.Selection.choose('github', [NES], ['overlay'], Counter(), overlays=True)
    loader = Mock(side_effect=[{'paths': {'overlays': {'directory': str(profile / name)}}}
                               for name in ('before', 'after')])
    with pytest.raises(Stopped, match='folder changed'):
        src.download(choice, (), profile / 'art', Mock(return_value=(data, '')), worker(),
                     src.Receipt(), Bezel, overlay_config=loader)
    assert not (profile / 'before').exists() and not (profile / 'after').exists()


def test_chosen_picture_protects_card_without_claiming_a_matching_front_cover(profile):
    g = game(profile)
    g.artwork = '/disconnected-drive/screenshot.png'
    deny = Mock(side_effect=AssertionError('Protected picture should not request a cover.'))
    assert download(profile, 'libretro', [g], ['front'], deny).counts == {'skipped': 1}
    deny.assert_not_called()
    protected = src.Game.snapshot(g)
    prefs = SimpleNamespace(config=lambda: {})
    choice = src.Selection.choose('emumovies', [NES], ['front'], Counter({NES: 1}))
    receipt = src.Receipt()
    assert not member_packs.pending(choice, [protected], profile / 'art', prefs, worker(), receipt)
    assert receipt.counts == {'skipped': 1}
    second = src.Game.snapshot(game(profile, name='Sky Test'))
    receipt = src.Receipt()
    folder = member_file(profile / 'incoming', pack({
        'Moon Run (USA).png': image(), 'Sky Test (USA).png': image('#ff0000')}))
    member_packs.install(folder, NES, 'front', [protected, second], profile / 'art', prefs, worker(), receipt)
    assert receipt.counts == {'skipped': 1, 'added': 1}
    assert not Album(profile / 'art').read(key_for(g)).pictures


@pytest.mark.parametrize('system,code,title,variant,role', [
    (NEO_GEO, 'mslug', 'Metal Slug', 'mslug5b', 'play'),
    ('platform.arcade', 'sf2', 'Street Fighter II: The World Warrior', '1942a', 'cabinet'),
])
def test_arcade_packs_accept_indexed_original_set_only(profile, system, code, title, variant, role):
    original, alternate = (src.Game.snapshot(game(profile, system, name, ''))
                           for name in (code, variant))
    assert original.target.title == title and not alternate.target.title
    games = [original, alternate]
    prefs = SimpleNamespace(config=lambda: {})
    receipt = src.Receipt()
    choice = src.Selection.choose('emumovies', [system], [role], Counter({system: 2}))
    assert member_packs.pending(choice, games, profile / 'art', prefs, worker(), receipt) == [(system, role)]
    folder = member_file(profile / 'incoming', pack({
        f'images/{code.upper()}.png': image(), f'{variant}.png': image('#ff0000'),
        f'{code} (Rev 1).png': image('#ffaabb'), f'{code}2.png': image('#123456')}))
    member_packs.install(folder, system, role, games, profile / 'art', prefs, worker(), receipt)
    assert receipt.counts == {'added': 1, 'unmatched': 1}
    album = Album(profile / 'art')
    item, = album.read(original.target.key).pictures
    assert item.role == role and Path(item.path).read_bytes() == image()
    assert not album.read(alternate.target.key).pictures
    rows = [em.Member(i, f'{s}.png', 2048) for i, s in enumerate((code, title))]
    assert not member_packs.exact_rows(rows, games, system, 'art')
    clip = em.Member(4, code + '.mp4', 2048)
    assert member_packs.exact_rows([clip], games, system, 'video') == {4: original}


def test_member_only_selected_matches_no_variants_and_skip_existing(profile):
    g = game(profile)
    duplicate = game(profile, SNES)
    second = game(profile, name='Aux')
    rows = [src.Game.snapshot(item) for item in (g, second, duplicate)]
    folder = member_file(profile / 'incoming', pack({
        'box/Moon Run (USA).png': image(), 'box/Moon Run (Europe).png': image('#ffffff'),
        'Moon Run (USA) (Rev A).png': image('#badbad'), 'Moon Run 2 (USA).png': image('#ff0000'),
        'a/Aux (USA).png': image(), 'b/Aux (USA).png': image('#ffeedd'),
        'unrelated.txt': b'do not unpack', 'Aux (Japan).png': image()}))
    prefs = SimpleNamespace(config=lambda: {})
    job = worker()
    for status in ('added', 'existing'):
        receipt = src.Receipt()
        member_packs.install(folder, NES, 'render', rows, profile / 'art', prefs, job, receipt)
        assert receipt.counts == {status: 1, 'unmatched': 1}
    album = Album(profile / 'art')
    item, = album.read(key_for(g)).pictures
    assert item.role == 'render' and Path(item.path).read_bytes() == image()
    assert not album.read(key_for(duplicate)).pictures and not album.read(key_for(second)).pictures
    assert job.saved.emit.call_count == 1


def test_member_malformed_batch_never_publishes_the_first_picture(profile):
    games = [game(profile), game(profile, name='Zephyr')]
    rows = [src.Game.snapshot(g) for g in games]
    folder = member_file(profile / 'incoming', pack({'Moon Run (USA).png': image(),
                                                     'Zephyr (USA).png': b'bad image'*40}))
    with pytest.raises(ValueError):
        member_packs.install(folder, NES, 'render', rows, profile / 'art', SimpleNamespace(config=lambda: {}),
                             worker(), src.Receipt())
    assert not any(Album(profile / 'art').read(key_for(g)).pictures for g in games)


def test_member_urls_never_become_custom_targets_or_credentials(profile):
    for packs in em.MEMBER_PACKS.values():
        for url in packs.values():
            assert web.is_collection(url, url)
            assert not web.is_collection(web.LOGIN, url)
            assert not web.is_collection(url.replace('emumovies.com', 'emumovies.com.example'), url)
            assert not web.is_collection(url.replace('https://', 'http://'), url)
            assert not web.is_collection(url + 'other/', url)
    assert not web.is_collection(em.MEMBER_PACKS[NES]['render'], em.MEMBER_PACKS[SNES]['render'])
    assert not web.is_collection(em.MEMBER_PACKS[NES]['render'], web.LOGIN)


def test_member_transfer_requires_committed_pack_and_exact_web_view(monkeypatch):
    # WebKit can restore the pack URI before or after download-started.
    policy_types = SimpleNamespace(RESPONSE=1)
    kit = SimpleNamespace(LoadEvent=SimpleNamespace(COMMITTED=3), PolicyDecisionType=policy_types)
    monkeypatch.setattr(web, 'WebKit2', kit, raising=False)
    page = web.Collections.__new__(web.Collections)
    expected = em.MEMBER_PACKS[NES]['render']
    other = em.MEMBER_PACKS[SNES]['render']
    file_url = 'https://emumovies.com/download/one'
    page.category, page.state, page.sequence = expected, 'pack', 1
    page.document = page.transfer = None
    page.view = Mock()
    page.view.get_uri.return_value = expected
    download, decision = Mock(), Mock()
    download.get_web_view.return_value = page.view
    download.get_request().get_uri.return_value = file_url
    decision.get_response().get_uri.return_value = file_url
    page.page_changed(page.view, 0)
    assert not page._requested(download)  # provisional page alone
    page.page_changed(page.view, kit.LoadEvent.COMMITTED)
    page.view.get_uri.return_value = file_url
    decision.is_main_frame_main_resource.return_value = False
    page.policy(page.view, decision, policy_types.RESPONSE)
    assert not page._requested(download)
    decision.is_main_frame_main_resource.return_value = True
    page.policy(page.view, decision, policy_types.RESPONSE)
    assert page._requested(download)
    page.view.get_uri.return_value = file_url + '-other'
    assert not page._requested(download)
    page.view.get_uri.return_value = expected
    assert page._requested(download)
    download.get_web_view.return_value = Mock()
    assert not page._requested(download)
    download.get_web_view.return_value = page.view
    for request in (other, 'https://elsewhere.example/download/one'):
        download.get_request().get_uri.return_value = request
        assert not page._requested(download)
    download.get_request().get_uri.return_value = file_url
    page.sequence += 1
    assert not page._requested(download)  # stale request from the previous pack
    page.view.get_uri.return_value = other
    page.page_changed(page.view, kit.LoadEvent.COMMITTED)
    page.view.get_uri.return_value = expected
    assert not page._requested(download)


@pytest.fixture
def picker(profile, artwork_app):
    app = artwork_app
    from ui.main_window import MainWindow
    from ui.theme import apply_theme
    apply_theme(app)
    ConfigWriter().update({'library': {'sources': []}, 'media_paks': {'unrelated': True}})
    window = MainWindow()
    window.resize(960, 700)
    window.show()
    games = [game(profile, system) for system in (NES, SNES, NEO_GEO)]
    window.artwork_jobs.library.set_games(games)
    window.artwork_jobs.library.grid._pick(games[0])
    editor = window.media_studio.open(games[0], section='art')
    editor.sources.click()
    app.processEvents()
    dialog = window.media_downloads.sources
    assert app.activeModalWidget() is dialog
    yield dialog, games
    if window.media_downloads.sources is not None:
        window.media_downloads.sources.reject()
    if window.media_studio.dialog is not None:
        window.media_studio.dialog.reject()
    QTest.qWait(25)
    window.close()
    window.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def wait_until(check):
    for _ in range(600):
        if check():
            QApplication.processEvents()
            return
        QTest.qWait(10)
    raise AssertionError('Background operation did not settle.')


def test_picker_only_downloads_requested_systems_and_types_and_updates_library(picker, monkeypatch):
    dialog, games = picker
    assert dialog.provider == 'libretro'
    assert not dialog.download.isEnabled() and dialog.systems[NES].isChecked()
    config = dialog.downloads.preferences.config()
    dialog.systems[SNES].click()
    dialog.types['title'].click()
    dialog.types['logo'].click()
    dialog.providers['launchbox'].click()
    assert not dialog.download.isEnabled()
    assert 'render' in dialog.types
    dialog.providers['libretro'].click()
    dialog.search.setText('snes')
    dialog.all_systems.click()
    dialog.types['title'].click()
    assert dialog.download.isEnabled()
    results = {**thumbnail_tree(image()), **thumbnail_tree(image(), system=SNES)}
    calls = []
    def fetch(_, url, limit, validator):
        calls.append(url)
        return results[url], ''
    monkeypatch.setattr(Fetch, '__call__', fetch)
    dialog.download.click()
    wait_until(lambda: not dialog.busy)
    assert dialog.receipt.counts == {'added': 2}, dialog.message.text()
    assert dialog.downloads.preferences.config() == config
    assert len(calls) == 6
    assert all(g.artwork_items[0].role == 'title' for g in games[:2]) and not games[2].artwork_items
    dialog.download.click()
    wait_until(lambda: not dialog.busy)
    assert dialog.receipt.counts == {'existing': 2}
    assert len(calls) == 6 and dialog.details.isVisible()


@pytest.mark.parametrize('section', ['frame', 'overlay'])
def test_studio_borders_offer_one_file_or_system_and_preview_without_applying(picker, monkeypatch, section):
    dialog, games = picker
    owner = dialog.downloads
    if section == 'overlay' and 'Overlays' not in owner.GROUPS:
        pytest.skip('RetroArch is absent.')
    dialog.reject()
    editor = owner.window_owner.media_studio.dialog
    editor.select(section)
    editor.sources.click()
    QApplication.processEvents()
    dialog = owner.sources
    assert dialog.provider == 'github' and dialog.one_game.isVisible() and dialog.single
    assert not dialog.download.isEnabled() and 'Moon Run (USA).zip' in dialog.file_note.toolTip()
    assert list(dialog.systems) == [NES] and dialog.systems[NES].isChecked()
    assert not dialog.systems[NES].isEnabled()
    assert set(dialog.types) == ({'game', 'game_overlay'} if dialog.overlays else {'game'})
    dialog.one_game.click()
    assert SNES in dialog.systems and not dialog.single and dialog.systems[NES].isEnabled()
    assert set(dialog.types) == set(src.offers('github', overlays=dialog.overlays)[NES])
    dialog.types['console'].click()
    dialog.one_game.click()
    assert not dialog.download.isEnabled() and 'console' not in dialog.types
    role = 'game_overlay' if section == 'overlay' else 'game'
    dialog.types[role].click()
    assert dialog._selection().pairs == ((NES, role),)
    config = owner.preferences.config()
    _, data, listing, fetch = border_sources(monkeypatch)
    monkeypatch.setattr(Fetch, '__call__', fetch)
    dialog.download.click()
    wait_until(lambda: not dialog.busy)
    assert dialog.receipt.counts == {'added': 1}, dialog.message.text()
    assert dialog.ready == {(NES, role)}
    dialog.download.click()
    wait_until(lambda: not dialog.busy)
    assert dialog.receipt.counts == {'existing': 1}
    assert fetch.call_count == listing.call_count == 1
    dialog.reject()
    QApplication.processEvents()
    if section == 'overlay':
        assert editor.panel.stamp and 'The Bezel Project' in editor.panel.caption.text()
        assert not installed_bezel(NES, games[0].local_file_id)
    else:
        assert editor.panel.mode.currentData() == 'game' and editor.panel.preview.frame
        assert installed_bezel(NES, games[0].local_file_id) == sha256(data).hexdigest()
    assert owner.preferences.config() == config
    assert not installed_bezel(SNES, games[1].local_file_id)


def test_stop_keeps_finished_work_and_close_waits_for_active_writer(picker, monkeypatch, profile):
    dialog, games = picker
    dialog.systems[SNES].click()
    dialog.types['title'].click()
    results = {**thumbnail_tree(image()), **thumbnail_tree(image(), system=SNES)}
    arrived, unblock = Event(), Event()
    requested = []

    def fetch(_, url, limit, tag):
        if url.startswith(RAW):
            requested.append(url)
            if len(requested) == 2:
                arrived.set()
                assert unblock.wait(9)
        return results[url], ''

    monkeypatch.setattr(Fetch, '__call__', fetch)
    owner, jobs = dialog.downloads, dialog.jobs
    dialog.download.click()
    try:
        wait_until(arrived.is_set)
        assert dialog.busy and len(requested) == 2
        assert not owner.shutdown()
        assert jobs.worker.isInterruptionRequested()
    finally:
        unblock.set()
    wait_until(lambda: owner.sources is None and not jobs.worker)
    assert owner.shutdown()
    assert sum(bool(Album(jobs.directory).read(key_for(g)).pictures) for g in games) == 1


def test_changed_library_requires_new_selection_and_never_starts_session(picker, monkeypatch):
    dialog, games = picker
    login = Mock(side_effect=AssertionError)
    monkeypatch.setattr('ui.pages.media_sources.MemberSession', login)
    dialog.providers['emumovies'].click()
    dialog.types['render'].click()
    assert dialog.download.isEnabled()
    dialog.jobs.library.catalog_changed.emit()
    QApplication.processEvents()
    assert dialog.stale and not dialog.download.isEnabled()
    dialog.download.click()
    assert not login.called


def test_downloads_page_follows_section_and_keeps_browsing_offline(picker, monkeypatch):
    dialog, games = picker
    owner = dialog.downloads
    start = Mock(side_effect=AssertionError)
    monkeypatch.setattr(MemberSession, 'start', start)
    dialog.reject()
    owner.window_owner.media_studio.dialog.reject()
    owner.show_section('Videos', platform=SNES)
    for section, provider, system in [('Videos', 'emumovies', SNES), ('Artwork', 'libretro', SNES),
                                      ('Themes', 'github', src.APP), ('Bezels', 'github', SNES)]:
        owner.select(section)
        owner.sources_button.click()
        QApplication.processEvents()
        opened = owner.sources
        assert opened and opened.provider == provider and not opened.download.isEnabled()
        assert QApplication.activeModalWidget() is opened and opened.systems[system].isChecked()
        if section == 'Bezels':
            assert ('overlay' in opened.types) == ('Overlays' in owner.GROUPS)
        opened.reject()
        QApplication.processEvents()
        assert owner.sources is None
    assert not start.called and not Fetch.__call__.called and not sync._metadata.called
    owner.reject()


@pytest.mark.parametrize('bad', [False, True])
def test_private_session_uses_one_process_and_rejects_unbound_delivery(picker, monkeypatch, profile, bad):
    dialog, games = picker
    helper = profile / 'fake-member.py'
    helper.write_text(
        'import os, sys, pathlib\n'
        'assert "SYNTHETIC_SECRET" not in os.environ\n'
        'entry, root, mode = sys.argv[1:]\n'
        'assert entry == "https://emumovies.com/files/" and mode == "collections"\n'
        'print("READY",flush=True)\n'
        'for i,url in enumerate(sys.stdin,1):\n'
        ' assert url.strip() in ' + repr([em.MEMBER_PACKS[s]['render'] for s in (NES, SNES)]) + '\n'
        ' p = pathlib.Path(root)/str(i)\n'
        ' p.mkdir()\n'
        ' (p/"name").write_bytes(b"example.zip")\n'
        ' print("FILE",i+' + str(int(bad)) + ',flush=True)\n')
    monkeypatch.setenv('SYNTHETIC_SECRET', 'do-not-pass')
    monkeypatch.setattr(web, '__file__', str(helper))
    account = MemberSession(dialog)
    root = Path(account.temporary.name)
    received, closed = [], []
    account.completed.connect(received.append)
    account.closed.connect(closed.append)
    account.start()
    try:
        wait_until(lambda: account.state in ('idle', 'closed'))
        assert account.state == 'idle'
        pid = account.process.processId()
        with pytest.raises(ValueError):
            account.request(NES, 'unsupported')
        account.request(NES, 'render')
        if bad:
            wait_until(lambda: bool(closed))
            assert not received and 'did not confirm' in closed[0]
        else:
            wait_until(lambda: len(received) == 1)
            assert received[0] == root / '1' and (received[0] / 'name').exists()
            with pytest.raises(ValueError):
                account.request(SNES, 'render')
            account.release()
            assert not received[0].exists()
            account.request(SNES, 'render')
            wait_until(lambda: len(received) == 2)
            assert account.process.processId() == pid
            assert received[1] == root / '2'
            account.release()
    finally:
        account.stop()
        wait_until(lambda: bool(closed))
    assert not root.exists()


class FakeSession(QObject):
    ready = pyqtSignal()
    completed = pyqtSignal(object)
    closed = pyqtSignal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.opened = []
        self.state = 'new'

    def start(self):
        self.state = 'idle'
        self.ready.emit()

    def request(self, system, kind):
        self.opened.append((system, kind))
        self.state = 'waiting'

    def release(self):
        self.state = 'idle'

    def stop(self):
        self.state = 'closed'
        self.closed.emit('')


def test_sign_in_again_after_ending_session_from_public_source(picker, monkeypatch):
    dialog, _ = picker
    monkeypatch.setattr('ui.pages.media_sources.MemberSession', FakeSession)
    dialog.providers['emumovies'].click()
    dialog.private.click()
    member = dialog.member
    dialog.providers['libretro'].click()
    dialog.types['title'].click()
    assert dialog.download.isEnabled()
    member.stop = lambda: setattr(member, 'state', 'stopping')
    dialog.private.click()
    assert not dialog.picker.isEnabled() and not dialog.download.isEnabled()
    FakeSession.stop(member)
    assert dialog.member is None and dialog.provider == 'libretro'
    assert dialog.download.isEnabled() and dialog.types['title'].isChecked()
    dialog.providers['emumovies'].click()
    assert dialog.private.isEnabled()
    dialog.private.click()
    assert dialog.member and dialog.member is not member
    dialog.private.click()


def test_one_private_session_handles_two_packs_and_binds_videos(picker, monkeypatch, profile):
    dialog, games = picker
    monkeypatch.setattr('ui.pages.media_sources.MemberSession', FakeSession)
    dialog.providers['emumovies'].click()
    dialog.private.click()
    member = dialog.member
    assert member and not dialog.busy and not member.opened
    dialog.systems[SNES].click()
    dialog.types['video'].click()
    dialog.download.click()
    wait_until(lambda: member.opened)
    assert member.opened == [(NES, 'video')]
    for i, g in enumerate(games[:2]):
        folder = member_file(profile / f'pack-{i}', pack({'Moon Run (USA).mp4': video()}))
        member.completed.emit(folder)
        wait_until(lambda: dialog.worker is None)
        assert member.opened[i] == (g.rvdb_platform_id, 'video')
        assert find_movie(dialog.downloads.preferences.config(), g).read() == video()
    assert dialog.receipt.counts == {'added': 2}
    assert dialog.downloads.preferences.config()['media_paks']['unrelated'] is True
    assert dialog.member is member and not dialog.busy
    dialog.private.click()
    assert dialog.member is None
    dialog.download.click()
    wait_until(lambda: not dialog.busy)
    assert dialog.receipt.counts == {'existing': 2}
    assert dialog.member is None and len(member.opened) == 2


def test_only_missing_member_packs_open_and_skipping_does_not_attach(picker, monkeypatch):
    dialog, games = picker
    monkeypatch.setattr('ui.pages.media_sources.MemberSession', FakeSession)
    dialog.providers['emumovies'].click()
    dialog.systems[SNES].click()
    dialog.types['render'].click()
    album = Album(dialog.jobs.directory)
    saved = album.add(key_for(games[0]), 'render', image())
    dialog.download.click()
    wait_until(lambda: dialog.member and dialog.member.opened)
    assert dialog.member.opened == [(SNES, 'render')]
    dialog.member.completed.emit(None)
    assert not dialog.busy and dialog.receipt.counts == {'existing': 1, 'skipped': 1}
    assert album.read(key_for(games[0])).pictures == (saved,)
    assert not album.read(key_for(games[1])).pictures
    finished = []
    dialog.finished.connect(finished.append)
    dialog.reject()
    dialog.reject()
    assert len(finished) == 1 and dialog.downloads.sources is None


def test_unavailable_member_helper_unlocks_controls(picker, monkeypatch, profile):
    dialog, games = picker
    child = profile / 'unavailable.py'
    child.write_text('raise SystemExit(4)\n')
    monkeypatch.setattr(web, '__file__', str(child))
    dialog.providers['emumovies'].click()
    dialog.types['render'].click()
    dialog.download.click()
    wait_until(lambda: dialog.member is None and dialog.worker is None)
    assert 'WebKitGTK' in dialog.message.text() and dialog.download.isEnabled()
    assert dialog.private.isEnabled() and not dialog.receipt.counts['added']
