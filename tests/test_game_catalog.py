"""Offline game discovery. Static test pictures only, no game code or provider traffic."""
from dataclasses import replace
import io
import json
from pathlib import Path
import sqlite3
import zipfile
from zlib import crc32

import pytest
from PyQt6.QtCore import QBuffer, QIODevice
from PyQt6.QtGui import QImage

from services import file_guard
from services.artwork.catalog import Target, Stopped, published_png
from services.artwork.collection import Album, Options, Image, key_for
from services.artwork.download import ArtworkPass
from services.game_catalog import browse, store
from services.game_catalog.build import Builder
from services.game_catalog.library import LocalGame, SavedCovers, cover_scope, identity
from services.game_catalog.media import FRONT, ImageCache, Picture
from services.game_catalog.platforms import alternate_edition, match_name, title_family
from services.game_catalog.readers import archive, entries, blob_id
from services.game_catalog.sync import pinned_files
from services.library.models import Game
from services.media_paks import NES, SNES

PRIMARY = '2414cdc2-4240-4084-a3b9-ba5cdf2084c0.png'
OTHER = '16daaa0e-8cd5-4f7c-beb4-5264f059a5a9.png'


def pixels(color=0xabcdef):
    device = QBuffer()
    device.open(QIODevice.OpenModeFlag.WriteOnly)
    image = QImage(54, 72, QImage.Format.Format_RGB32)
    # Qt adopts the display DPI after QApplication starts. The provider
    # checksum must describe identical bytes before and after that switch.
    image.setDotsPerMeterX(3780)
    image.setDotsPerMeterY(3780)
    image.fill(color)
    assert image.save(device, 'png')
    return bytes(device.data())


def index(path, *, primary=PRIMARY):
    db = sqlite3.connect(path)
    writer = Builder(db, lambda _: None)
    def game(key, system, title, kind='Released'):
        return f'''<Game><DatabaseID>{key}</DatabaseID><Platform>{system}</Platform>
                        <Name>{title}</Name><ReleaseType>{kind}</ReleaseType></Game>'''
    def ref(key, role, region, filename, crc=crc32(pixels())):
        return f'''<GameImage><DatabaseID>{key}</DatabaseID><FileName>{filename}</FileName>
            <CRC32>{crc}</CRC32><Region>{region}</Region><Type>{role}</Type></GameImage>'''
    system = 'Nintendo Entertainment System'
    rows = [game(11, system, 'Mega Man'), game(12, 'Super Nintendo Entertainment System', 'Mega Man'),
            game(13, system, 'Mega Man 2'), game(14, system, 'Mega Man 3'),
            game(15, system, 'Edited', 'ROM Hack'), game(16, system, 'Fang​kuai'),
            game(17, system, 'Another game'), game(18, system, 'Twin'), game(19, system, 'Twin'),
            '<GameAlternateName><DatabaseID>11</DatabaseID><AlternateName>Rockman</AlternateName></GameAlternateName>',
            '<GameAlternateName><DatabaseID>17</DatabaseID><AlternateName>Twin</AlternateName></GameAlternateName>',
            ref(11, 'Box - Back', 'North America', OTHER), ref(11, FRONT, 'Japan', OTHER),
            ref(11, FRONT, 'North America', primary), ref(11, 'Box - 3D', 'Europe', OTHER),
            ref(12, 'Screenshot - Gameplay', 'North America', primary), ref(13, FRONT, 'USA', '../a.jpg'),
            # This fixture has one unambiguous cover. A hack claiming the same
            # file as a release is a separate rejection case below.
            ref(14, FRONT, 'USA', OTHER, 'unknown'), ref(15, FRONT, 'Japan', OTHER, 1729)]
    with zipfile.ZipFile(path.with_suffix('.zip'), 'x') as z:
        z.writestr('Metadata.xml', '<LaunchBox>' + ''.join(rows) + '</LaunchBox>')
    writer.metadata(path.with_suffix('.zip'))
    assert writer.merge(NES, 'Mega Man', 'Independent') == 11
    assert writer.merge(NES, 'Twin', 'Independent') is None
    writer.section('libretro.nintendo.super.game.boy', 17, 'Test facet')
    stats = writer.finish()['stats']
    assert stats['covers'] == 1 and stats['listings'] == 9
    db.close()
    return path


@pytest.fixture
def stage(tmp_path, monkeypatch):
    for key in ('HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME'):
        monkeypatch.setenv(key, str(tmp_path / key))
    monkeypatch.setattr('services.artwork.download.free_space', lambda _: None)
    monkeypatch.setattr(browse, 'free_space', lambda _: None)
    note = store.publish(index(tmp_path / 'first.sqlite'), None)
    rom = tmp_path / 'Mega Man (USA).nes'
    rom.write_bytes(b'local-game-marker')
    game = Game('Mega Man', 'NES', 1987, '', '', rom=str(rom), rvdb_platform_id=NES, local_file_id='ours')
    return tmp_path / 'pictures', note, game


def test_primary_only_no_alternatives_and_no_false_matches(stage):
    with store.open_catalog() as db:
        assert db.identify(NES, 'Mega Man (USA) (Rev 1)') == db.identify(NES, 'Rockman') == 11
        assert db.identify(SNES, 'Mega Man') == 12
        assert db.identify(NES, 'Mega Man 2') == 13
        assert db.identify(NES, 'Fangkuai') == 16
        for field in ('Twin', 'Mega Man 2 (Demo)', 'Mega Man [h1]', 'Mega', 'Mega Man (Random build)'):
            assert db.identify(NES, field) is None
        assert db.identify(NES, 'Mega Man', 'Mega Man 2') is None
        assert db.listing(11).picture.name == PRIMARY
        assert not any(db.listing(n).picture for n in range(12, 20))
        assert db.browse('Rockman')[0] == 1
        assert db.browse('Mega Man', NES)[1][0].ident == 11
        assert db.browse(system=SNES, view='missing')[0] == 1
        assert db.browse(system='libretro.nintendo.super.game.boy')[1][0].ident == 17
        assert db.browse(view='covered')[0] == 1
        assert len(db.browse('Mega', limit=2)[1]) == 2
        assert db.browse('" OR 1=1 --')[0] == 0
        assert db.browse('ゲーム')[0] == 0
        with pytest.raises(sqlite3.OperationalError):
            db.db.execute('DELETE FROM games')


def test_browsing_is_offline_and_owned_requires_real_local_file(stage):
    art, note, game = stage
    local = LocalGame.from_game(game)
    unowned = browse.page(art, [], view='unowned')
    assert unowned.count == 9 and not any(c.owners for c in unowned.cards)
    linked = browse.page(art, [local], view='linked')
    assert linked.note == note and linked.count == 1
    assert linked.cards[0].item.ident == 11 and linked.cards[0].downloadable
    assert browse.page(art, [local], view='unowned').count == 8
    assert not art.exists()
    Path(game.rom).unlink()
    assert browse.page(art, [local], view='linked').count == 0
    with pytest.raises(Stopped, match='local game changed'):
        browse.acquire(art, note, linked.cards, lambda *_: pytest.fail('no request for vanished media'))


def test_local_games_are_visible_without_borrowing_a_cover_or_a_catalog_identity(stage):
    art, note, game = stage
    foreign = Path(game.rom).with_name('Not in any list.nes')
    foreign.write_bytes(b'unlisted')
    chosen = foreign.with_suffix('.png')
    chosen.write_bytes(pixels())
    local = LocalGame.from_game(replace(game, name='Café Nocturne', rom=str(foreign), artwork=str(chosen)))
    original = LocalGame.from_game(game)
    games = [original, local]
    page = browse.page(art, games, view='linked')
    assert [row.item.title for row in page.cards] == ['Café Nocturne', 'Mega Man']
    card = page.cards[0]
    assert card.item.ident < 0 and card.path == str(chosen) and card.owners[0].present()
    assert not card.downloadable and card.item.picture is None
    assert card.item.system == NES and card.item.source == 'My Library'
    assert page.summary['stats']['listings'] == 9
    assert next(row for row in page.systems if row['key'] == NES)['games'] == 9
    assert browse.page(art, [], 'cafe', NES, 'saved', previous=page).cards == (card,)
    assert browse.page(art, [], 'cafe', NES, 'missing', previous=page).cards == (card,)
    assert browse.page(art, games, 'ca', NES).cards == (card,)
    assert browse.page(art, games, 'caf', SNES).count == 0
    assert browse.page(art, games, view='all').count == 10
    assert browse.page(art, games, view='unowned').count == 8
    assert browse.page(art, games, view='covered').count == 1
    assert card in browse.page(art, games, view='highlights').cards
    assert '0 saved' in browse.acquire(art, note, [card], lambda *_: pytest.fail('private listing'))
    assert store.snapshot() == note
    with store.open_catalog() as db:
        assert db.listing(card.item.ident) is None and not db.browse('cafe')[0]
    foreign.unlink()
    assert not browse.page(art, games, 'nocturne').count
    assert browse.page(art, games, view='linked').count == 1
    assert chosen.read_bytes() == pixels()


def test_unconfirmed_local_game_neither_claims_nor_enables_a_similarly_named_cover(stage):
    art, note, game = stage
    unknown = LocalGame.from_game(replace(game, name='Unexpected game', rvdb_game_id='unknown'))
    result = browse.page(art, [unknown], system=NES)
    possible = next(row for row in result.cards if row.item.ident == 11)
    private = next(row for row in result.cards if row.item.ident < 0)
    assert not possible.owners and not possible.downloadable and 'similar' in possible.status
    assert private.owners and not private.path and not private.downloadable
    assert not browse.page(art, [unknown], view='saved').count
    # Even a stale selection cannot manufacture a request for a private game.
    fake = replace(private, item=replace(private.item, picture=possible.item.picture),
                   status='Cover available')
    assert not fake.downloadable
    assert '0 saved' in browse.acquire(art, note, [possible, private, fake], lambda *_: pytest.fail('veto'))
    assert browse.page(art, [], 'Mega Man', NES).cards[0].downloadable


def test_acquire_rechecks_same_title_imports_even_for_previously_unowned_cards(stage):
    art, note, game = stage
    card, = browse.page(art, [], view='covered').cards
    assert card.downloadable
    local = LocalGame.from_game(game)
    unknown = replace(local, title='Unexpected title')
    def refuse(*_):
        pytest.fail('A previous offer may not override the new game or its artwork.')
    assert '1 skipped' in browse.acquire(art, note, [card], refuse, local_games=[unknown])
    with pytest.raises(Stopped, match='local game changed'):
        browse.acquire(art, note, [card], refuse, local_games=[local])
    linked = browse.page(art, [local], view='linked')
    with pytest.raises(Stopped, match='local game changed'):
        browse.acquire(art, note, linked.cards, refuse, local_games=[])
    assert '1 saved' in browse.acquire(art, note, linked.cards, lambda *_: (pixels(), ''),
                                       local_games=[local])


def test_unlisted_editions_custom_systems_and_pagination_never_hide_real_games(stage):
    art, _, game = stage
    games = [LocalGame.from_game(game)]
    for index in range(105):
        title = f'Game {104-index:03d}'
        rom = Path(game.rom).with_name(title + '.nes')
        rom.write_bytes(bytes([index]))
        games.append(LocalGame.from_game(replace(game, name=title, rom=str(rom),
                                                  local_file_id=f'import-{index}')))
    games.append(replace(games[-1], key='my-game', platform='', system_name='Local console',
                         display='My demo', title='My demo', stem='My demo (Demo)'))
    first = browse.page(art, games, view='linked')
    assert first.count == 107
    assert len(first.cards) == store.PAGE_SIZE
    custom = next(row for row in first.systems if row['name'] == 'Local console')
    assert custom['games'] == 1 and custom['covers'] == 0 and custom['kind'] == 'local'
    owned = browse.page(art, [], system=custom['key'], view='linked', previous=first)
    assert owned.count == 1 and not owned.cards[0].downloadable
    for view, expected in [('linked', 107), ('all', 115), ('missing', 114), ('unowned', 8)]:
        pages = [browse.page(art, [], view=view, offset=i, previous=first)
                 for i in range(0, expected, store.PAGE_SIZE)]
        rows = [card.item for page in pages for card in page.cards]
        assert all(page.count == expected for page in pages)
        assert len(rows) == len({r.ident for r in rows}) == expected
        assert [r.title for r in rows] == sorted(r.title for r in rows)
    assert browse.page(art, [], 'Game 00', NES, 'linked', previous=first).count == 10
    assert browse.page(art, [], 'Game 005', NES, 'all', previous=first).cards[0].item.title == 'Game 005'
    assert not browse.page(art, [], 'Game 00', NES, 'unowned', previous=first).count


def test_saved_covers_filter_never_downloads_a_missing_or_unrelated_picture(stage):
    art, note, game = stage
    assert browse.page(art, [], view='saved').count == 0
    cover, = browse.page(art, [], view='covered').cards
    assert '1 saved' in browse.acquire(art, note, (cover,), lambda *_: (pixels(), ''))
    page = browse.page(art, [], view='saved')
    assert page.count == len(page.cards) == 1 and not page.linked
    assert browse.page(art, [], 'Rockman', NES, 'saved', previous=page).count == 1
    assert browse.page(art, [], system=SNES, view='saved', previous=page).count == 0
    assert not page.cards[0].downloadable and not page.cards[0].owners
    assert browse.page(art, [LocalGame.from_game(game)], view='saved').count == 1
    Path(page.cards[0].path).unlink()
    stale, = browse.page(art, [], view='saved', previous=page).cards
    assert not stale.path and not stale.downloadable
    assert browse.page(art, [], view='saved').count == 0


def test_capture_rechecks_and_reuses_exact_cover_across_games_and_restarts(stage):
    art, note, game = stage
    page = browse.page(art, [], view='covered')
    requests = []
    def fetch(url, *_):
        requests.append(url)
        assert url.endswith(PRIMARY)
        return pixels(), ''
    def unexpected(*_):
        pytest.fail('duplicate or variant')
    assert '1 saved' in browse.acquire(art, note, page.cards*2, fetch)
    assert '0 saved' in browse.acquire(art, note, page.cards, unexpected)
    assert len(requests) == 1
    assert not Album(art).read(key_for(game)).pictures
    current = browse.page(art, [], search='Rockman').cards[0]
    assert Path(current.path).read_bytes() == pixels()
    assert not current.downloadable and not current.owners
    # Old settings enabling all regions and multiple roles must not leak into automatic work.
    opts = Options(missing=True, days=7, roles=('front', 'back', 'spine', 'cart', 'logo'), regions=True)
    totals = ArtworkPass(art, opts, 'auto', unexpected, primary=True).run([Target.from_game(game)])
    assert totals.saved == 1
    after = Album(art).read(key_for(game))
    assert [(p.role, p.path) for p in after.pictures] == [('front', current.path)]
    assert browse.page(art, [LocalGame.from_game(game)], view='linked').cards[0].owners
    assert ArtworkPass(art, opts, 'refresh', unexpected, primary=True).run([Target.from_game(game)]).saved == 0
    assert Album(art).read(key_for(game)) == after
    store.publish(index(art.parent / 'another.sqlite', primary=OTHER), note)
    # Replacing an index must not silently authorize a second cover.
    assert browse.page(art, [], view='covered').cards[0].path == current.path
    with pytest.raises(ValueError, match='changed'):
        browse.acquire(art, note, page.cards, unexpected)


def test_front_fetched_before_catalog_setup_is_reused_only_after_exact_verification(stage):
    art, _, game = stage
    with store.open_catalog() as db:
        item = db.listing(11)
    cache = ImageCache(art)
    asset = item.picture.asset()
    first = cache.library_front(cover_scope(item), asset, lambda *_: (pixels(), ''))
    assert not cache.find(item.picture)
    def unexpected(*_):
        pytest.fail('the exact picture was already saved before setup')
    for view in ('covered', 'saved'):
        card, = browse.page(art, [], view=view).cards
        assert card.path == first.path and not card.downloadable
    assert not cache.find(item.picture)  # Browsing is read-only.
    incoming = Target.from_game(game)
    assert ArtworkPass(art, Options(missing=True), 'auto', unexpected).run([incoming]).saved == 1
    assert cache.find(item.picture, verify=True) == first.path
    assert Album(art).available(Album(art).read(incoming.key))[0].path == first.path
    assert len(list(cache.album.images.iterdir())) == 1


@pytest.mark.parametrize('problem', ['different', 'damaged', 'alias', 'pending'])
def test_pre_catalog_variants_and_aliases_cannot_supply_or_unlock_other_art(stage, problem):
    from services.game_catalog.library import primary_scope
    art, note, game = stage
    with store.open_catalog() as db:
        item = db.listing(11)
    cache = ImageCache(art)
    asset = item.picture.asset()
    previous = browse.page(art, [], view='covered')
    assert previous.cards[0].downloadable
    scope = cover_scope(item)
    if problem == 'alias':
        scope = primary_scope(NES, 'Rockman')
    if problem == 'different':
        asset = replace(asset, url=asset.url.replace(PRIMARY, OTHER))
    if problem == 'pending':
        def offline(*_):
            raise OSError('offline')
        with pytest.raises(OSError):
            cache.library_front(scope, asset, offline)
    else:
        # Check an unrelated but still decodable image in a correctly hashed album.
        data = pixels(0xaaaabb) if problem == 'damaged' else pixels()
        cache.library_front(scope, asset, lambda *_: (data, ''))
    assert not browse.page(art, [], view='saved').count
    card, = browse.page(art, [], view='covered').cards
    assert not card.path and not card.downloadable
    def refuse(*_):
        pytest.fail('A pre-catalog claim must not lead to a different front.')
    assert '0 saved' in browse.acquire(art, note, previous.cards, refuse)
    result = ArtworkPass(art, Options(missing=True), 'auto', refuse).run([Target.from_game(game)])
    assert result.saved == 0 and not Album(art).read(key_for(game)).pictures


@pytest.mark.parametrize('selection', ['artwork_explicit', 'artwork_choice'])
def test_unavailable_manual_artwork_is_not_an_empty_slot(stage, selection):
    art, note, game = stage
    game = replace(game, **{selection: 'offline/personal.png'})
    current = LocalGame.from_game(game)
    page = browse.page(art, [current], view='linked')
    assert not page.cards[0].downloadable and not page.cards[0].path
    def refuse(*_):
        pytest.fail('An unavailable manual selection is still protected.')
    assert '0 saved' in browse.acquire(art, note, page.cards, refuse, local_games=[current])
    target = Target.from_game(game)
    assert ArtworkPass(art, Options(missing=True), 'auto', refuse).run([target]).skipped == 1
    sibling = replace(target, key='b' * 64, pinned=False)
    request = ArtworkPass(art, Options(), 'refresh', refuse, primary=True)
    assert request.run([sibling], other_games=[target]).skipped == 1
    assert not art.exists()


def test_preexisting_manual_selection_and_cross_console_are_never_overwritten(stage):
    art, _, game = stage
    album = Album(art)
    path = album._store(pixels())
    cover = Image('cart', path, 'My artwork')
    before = album.update(key_for(game), pictures=[cover], choice=cover.choice)
    local = LocalGame.from_game(game)
    assert not browse.page(art, [local], view='linked').cards[0].downloadable
    opts = Options(missing=True, regions=True)
    def unexpected(*_):
        pytest.fail('selected artwork must stay local')
    targets = [Target.from_game(game), Target.from_game(replace(game, rvdb_platform_id=SNES))]
    ArtworkPass(art, opts, 'auto', unexpected, primary=True).run(targets)
    assert album.read(key_for(game)) == before
    with store.open_catalog() as catalog:
        SavedCovers(art).publish({identity(catalog.listing(11)): [key_for(game), cover.choice]})
    assert browse.page(art, [], view='covered').cards[0].path == path
    assert browse.page(art, [], view='saved').cards[0].path == path
    assert not browse.page(art, [], system=SNES).cards[0].path


def test_region_alias_and_grouped_copies_block_variant_transfers_in_both_views(stage):
    art, note, game = stage
    def refused(*_):
        pytest.fail('a duplicate or grouped copy must never start a transfer')
    work = ArtworkPass(art, Options(missing=True), 'auto', refused)
    other_file = Path(game.rom).with_name('Rockman (Japan).nes')
    other_file.write_bytes(b'another-local-marker')
    other = replace(game, name='Rockman', rom=str(other_file), local_file_id='jp', artwork='chosen.png')
    target, alias = Target.from_game(game), Target.from_game(other)
    assert work.run([target], other_games=[alias]).skipped == 1
    assert not Album(art).read(target.key).pictures
    for copies in ((alias, target), (target, alias)):
        result = ArtworkPass(art, Options(), 'missing', refused, primary=True).run(copies)
        assert result.skipped == 2 and result.examined == 2
    for field in ('artwork', 'artwork_choice', 'artwork_items', 'artwork_explicit'):
        family = replace(game, variants=[{'rom': game.rom}, {'rom': str(other_file), field: 'saved'}])
        one = Target.from_game(family)
        assert one.related_art
        assert ArtworkPass(art, Options(missing=True), 'auto', refused).run([one]).skipped == 1
        local = LocalGame.from_game(family)
        card, = browse.page(art, [local], view='linked').cards
        assert not card.path and not card.downloadable and 'another copy' in card.status.lower()
        assert '0 saved' in browse.acquire(art, note, [card], refused)


def test_ambiguous_local_copy_vetoes_matching_front_without_blocking_a_different_system(stage):
    art, _, game = stage
    marker = Path(game.rom).with_name('MegaMan.nes')
    marker.write_bytes(b'unresolved')
    alt = replace(game, name='MegaMan', rom=str(marker), local_file_id='another')
    first = Target.from_game(game)
    def refused(*_):
        pytest.fail('uncertain local copy must be checked first')
    for choices in ((first, Target.from_game(alt)), (Target.from_game(alt), first)):
        auto = ArtworkPass(art, Options(missing=True), 'auto', refused)
        assert auto.run(choices).skipped == 2
        view = browse.page(art, [LocalGame.from_game(g) for g in (game, alt)], view='linked')
        assert len(view.cards) == 2 and all(not c.downloadable for c in view.cards)
    # Two references to the same file, a sequel and a different system
    # cannot veto a legitimate request or receive that game's cover.
    sequel = replace(first, stem='Mega Man 2', name='Mega Man 2', title='Mega Man 2', key='s'*64)
    different = replace(Target.from_game(alt), platform=SNES)
    requests = []
    def one(url, *_):
        requests.append(url)
        return pixels(), ''
    auto = ArtworkPass(art, Options(missing=True), 'auto', one)
    result = auto.run([first, first], other_games=[sequel, different])
    assert result.examined == result.saved == len(requests) == 1
    assert requests[0].endswith(PRIMARY)


def test_album_change_during_transfer_preserves_the_local_picture(stage):
    art, note, game = stage
    page = browse.page(art, [LocalGame.from_game(game)], view='linked')
    def raced(*_):
        album = Album(art)
        album.update(key_for(game), pictures=[Image('cart', album._store(pixels()), 'My artwork')])
        return pixels(), ''
    with pytest.raises(file_guard.Changed):
        browse.acquire(art, note, page.cards, raced)
    assert [p.role for p in Album(art).read(key_for(game)).pictures] == ['cart']


def test_explicit_box_editor_shares_the_catalog_front_and_rejects_foreign_game_ids(stage, monkeypatch):
    from services.artwork.catalog import Catalog, SCANS
    art, note, game = stage
    target = Target.from_game(game)
    options = Options(roles=('front', 'back'), thumbnails=False)
    calls = []
    def fetch(url, *_):
        calls.append(url)
        assert url == SCANS + PRIMARY
        return pixels(), ''
    def section(self, kind, *_):
        assert kind == 'covers'
        return {'megaman': [[4000, 'Mega Man', [['North America', OTHER]]]]}
    monkeypatch.setattr(Catalog, '_section', section)
    assert ArtworkPass(art, options, 'refresh', fetch, individual=True).run([target]).saved == 1
    assert calls == [SCANS + PRIMARY]
    assert ArtworkPass(art, options, 'refresh', fetch, individual=True).run([target]).saved == 0
    page = browse.page(art, [], view='covered')
    assert not page.cards[0].downloadable and page.cards[0].path
    assert '0 saved' in browse.acquire(art, note, page.cards, fetch)
    assert calls == [SCANS + PRIMARY]


def test_untrusted_owner_and_edition_cannot_start_a_request(stage):
    art, note, game = stage
    local = LocalGame.from_game(game)
    card, = browse.page(art, [local], view='linked').cards
    with pytest.raises(ValueError, match='no longer matches'):
        browse.acquire(art, note, (replace(card, owners=(replace(local, platform=SNES),)),),
                       lambda *_: pytest.fail('foreign platform'))
    wrong_market = replace(local, stem='Mega Man (Japan)')
    assert not browse.page(art, [wrong_market], view='linked').cards[0].downloadable
    assert not browse.page(art, [local, local], view='linked').cards[0].downloadable


@pytest.mark.parametrize('payload', [
    b'<!DOCTYPE foo [<!ENTITY foo "x">]><LaunchBox></LaunchBox>',
    b'<Unknown/>',
    b'<LaunchBox><Game><Name>A</Name><Name>B</Name></Game></LaunchBox>',
    b'<LaunchBox><Game><Name><Text>Hi</Text></Name></Game></LaunchBox>',
])
def test_xml_never_expands_entities_or_accepts_wrong_shape(payload):
    with pytest.raises(ValueError):
        list(entries(io.BytesIO(payload)))


def test_archive_rejects_paths_and_nonmetadata(tmp_path):
    with zipfile.ZipFile(tmp_path / 'bad.zip', 'w') as z:
        z.writestr('Metadata.xml', '<LaunchBox/>')
        z.writestr('../other.png', 'not a picture')
    with pytest.raises(ValueError):
        with archive(tmp_path / 'bad.zip'):
            pytest.fail('untrusted member')
    jobs = list(pinned_files())
    assert len(jobs) >= 175
    assert all(size > 0 and len(blob) == 40 and url.startswith('https://raw.githubusercontent.com/')
               and name.endswith(('.rdb', '.dat', '.xml')) for _, name, size, blob, url in jobs)


def test_only_pinned_front_bytes_and_legacy_padding_are_accepted(stage):
    art, *_ = stage
    pic = Picture(FRONT, 'North America', PRIMARY, crc=crc32(pixels()))
    assert pic.check(pixels()) == pixels()
    for altered in (replace(pic, kind='Box - Back'), replace(pic, name='../' + PRIMARY),
                    replace(pic, crc=None), replace(pic, crc=123)):
        with pytest.raises(ValueError):
            altered.check(pixels())
    data = pixels()
    for tail in (b'1', b'\0' * (7 - len(data) % 8) + bytes([len(data) % 8])):
        assert published_png(data + tail) == data
    for bad in (data + b'junk', data[:16] + b'!' + data[17:] + b'1'):
        with pytest.raises(ValueError):
            published_png(bad)
    lib = Picture(FRONT, 'Japan', 'Example (Japan).png', 'Named_Boxarts',
                  'Nintendo - Nintendo Entertainment System', blob_id(data), 0)
    assert lib.check(data) == data
    with pytest.raises(ValueError):
        lib.check(data + b'1')
    store_path = Path(ImageCache(art).get(pic, lambda *_: (data, '')))
    assert store_path.is_file() and store_path.read_bytes() == data


def test_failure_and_corruption_never_switch_an_active_index(stage):
    art, note, _ = stage
    candidate = index(art.parent / 'update.sqlite')
    with pytest.raises(file_guard.Changed):
        store.publish(candidate, None)
    def cancel():
        raise Stopped('cancelled')
    with pytest.raises(Stopped):
        store.publish(candidate, note, check=cancel)
    assert store.snapshot() == note
    real = store.home() / (json.loads(note)['sha256'] + '.sqlite')
    with real.open('r+b') as stream:
        stream.seek(45)
        stream.write(b'bad')
    with pytest.raises(ValueError, match='integrity'):
        with store.open_catalog():
            pytest.fail('unverified database')


def test_moving_to_primary_only_requires_proof_for_every_lost_offer(stage):
    art, _, game = stage
    with sqlite3.connect(':memory:') as old, sqlite3.connect(':memory:') as new:
        for conn in (old, new):
            source = Builder(conn, lambda _: None)
            source.sources['LaunchBox'] = 'd' * 64
            for num in range(1, 4):
                source._title(NES, f'Game {num}', 'LaunchBox', game=num)
                source._cover(num, Picture(FRONT, 'USA', PRIMARY, crc=num), 0)
            if conn is new:
                source._cover(1, Picture(FRONT, 'USA', OTHER, crc=77), 0)
            source.finish()
            conn.row_factory = sqlite3.Row
            # Normal builders discard scratch databases. This test deliberately
            # rolls back changes to the same in-memory fixture between checks.
            conn.execute('PRAGMA journal_mode=MEMORY')
        old.execute('DROP TABLE withheld')
        mostly, exact = store.Catalog(old), store.Catalog(new)
        def equivalent():
            return store._only_stricter_fronts(mostly, exact, lambda: None)
        assert equivalent() and not store._only_stricter_fronts(exact, exact, lambda: None)
        assert not browse._card(mostly, mostly.listing(1), (), ImageCache(art),
                                SavedCovers(art)).downloadable
        for invalid in ("UPDATE games SET title='Other' WHERE id=1",
                        "DELETE FROM withheld WHERE game=1",
                        "UPDATE covers SET crc=9 WHERE game=2",
                        "UPDATE info SET value='{}' WHERE key='sources'",
                        "DELETE FROM games WHERE id=1"):
            new.execute('SAVEPOINT modify')
            new.execute('PRAGMA defer_foreign_keys=1')
            new.execute(invalid)
            assert not equivalent()
            new.execute('ROLLBACK TO modify')
            new.execute('RELEASE modify')
        assert equivalent()


def test_title_boundaries_and_exact_names():
    assert title_family('Moon (USA) (Rev 1)', 'NES') == 'Moon'
    assert match_name('Island, The') == match_name('The Island')
    assert match_name('Game 2') != match_name('Game 3')
    assert alternate_edition('Moon (Prototype 1)')
    assert alternate_edition('Moon [h1]')
    assert not alternate_edition('Moon (USA)')


def test_ambiguous_cover_index_blocks_requests_without_losing_games(stage):
    art, note, game = stage
    old = browse.page(art, [LocalGame.from_game(game)], view='linked')
    saved = SavedCovers(art)
    saved.root.mkdir(parents=True)
    damaged = saved.root / 'catalog-covers.json'
    key = identity(old.cards[0].item)
    record = json.dumps({key: ['a' * 64, 'b' * 64]})
    duplicate = record[:-1] + ',' + record[1:]
    damaged.write_text(duplicate)
    saved = SavedCovers(art)
    assert saved.damaged
    def reject(*_):
        pytest.fail('damaged list allowed a request')
    page = browse.page(art, [LocalGame.from_game(game)], view='linked')
    assert page.count == 1 and not page.cards[0].downloadable
    assert '0 saved' in browse.acquire(art, note, old.cards, reject)
    assert ArtworkPass(art, Options(missing=True), 'auto', reject).run([Target.from_game(game)]).errors == 1
    with pytest.raises(ValueError):
        saved.publish({key: ['a' * 64, 'c' * 64]})
    assert damaged.read_text() == duplicate


def test_wrong_stored_image_and_partial_index_never_trigger_a_replacement(stage):
    art, note, _ = stage
    card, = browse.page(art, [], view='covered').cards
    cache = ImageCache(art)
    key = card.item.picture.key
    lookup = cache.directory / key[:8] / (key + '.json')
    lookup.parent.mkdir(parents=True)
    def reject(*_):
        pytest.fail('attempted to download a variant')
    from PyQt6.QtGui import QColor
    different = QImage(55, 72, QImage.Format.Format_RGB32)
    different.fill(QColor('green'))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert different.save(buffer, 'png')
    other = Path(cache.album._store(bytes(buffer.data())))
    for raw in ('{}', json.dumps(dict(key=key, file=other.name))):
        lookup.write_text(raw)
        present, = browse.page(art, [], view='covered').cards
        assert not present.downloadable and not present.path
        assert '0 saved' in browse.acquire(art, note, (card,), reject)
        with pytest.raises(ValueError):
            cache.get(card.item.picture, reject)
        assert lookup.read_text() == raw


def test_failed_first_transfer_never_becomes_an_alternate_request(stage):
    art, note, game = stage
    old = browse.page(art, [LocalGame.from_game(game)], view='linked')
    urls = []
    def failed(url, *_):
        urls.append(url)
        key = cover_scope(old.cards[0].item)
        assert json.loads(ImageCache(art)._title_file(key).read_bytes())['pending'] is True
        return b'wrong data', ''
    assert '1 unavailable' in browse.acquire(art, note, old.cards, failed)
    assert len(urls) == 1 and urls[0].endswith(PRIMARY)
    assert not Album(art).read(key_for(game)).pictures
    assert browse.page(art, [], view='saved').count == 0
    newer = store.publish(index(art.parent / 'changed.sqlite', primary=OTHER), note)
    changed = browse.page(art, [LocalGame.from_game(game)], view='linked')
    assert changed.cards[0].item.picture.name == OTHER
    assert not changed.cards[0].downloadable and not changed.cards[0].path
    def reject(*_):
        pytest.fail('alternate request after failed download')
    assert '0 saved' in browse.acquire(art, newer, changed.cards, reject)
    stats = ArtworkPass(art, Options(missing=True), 'auto', reject).run([Target.from_game(game)])
    assert not stats.saved
    # Only the original reference can complete the interrupted job.
    current = store.publish(index(art.parent / 'same.sqlite'), newer)
    page = browse.page(art, [], view='covered')
    assert '1 saved' in browse.acquire(art, current, page.cards, lambda *_: (pixels(), ''))
    assert browse.page(art, [], view='saved').count == 1


@pytest.mark.parametrize('first_ok', [False, True])
def test_retitled_or_renumbered_entry_cannot_unlock_a_variant(stage, first_ok):
    art, note, game = stage
    page = browse.page(art, [], view='covered')
    raw = pixels() if first_ok else b'not an image'
    browse.acquire(art, note, page.cards, lambda *_: (raw, ''))
    card = page.cards[0]
    first = card.item
    assert cover_scope(first) != cover_scope(replace(first, system=SNES))
    assert cover_scope(first) != cover_scope(replace(first, title='Mega Man 2'))
    for item in (replace(first, title='Megaman'), replace(first, ident=426),
                 replace(first, source='Libretro'), replace(first, title='Mega Man (1987)')):
        assert cover_scope(item) == cover_scope(first) and identity(item) != identity(first)
        with pytest.raises(ValueError):
            ImageCache(art).one_cover(identity(item), replace(item.picture, name=OTHER),
                                     lambda *_: pytest.fail('alternate image'), scope=cover_scope(item))
    changed = index(art.parent / 'changed.sqlite', primary=OTHER)
    with sqlite3.connect(changed) as db:
        db.execute("UPDATE games SET source='Libretro' WHERE id=11")
    store.publish(changed, note)
    result, = browse.page(art, [], view='covered').cards
    assert not result.path and not result.downloadable
    engine = ArtworkPass(art, Options(missing=True), 'auto', lambda *_: pytest.fail('unexpected request'))
    assert not engine.run([Target.from_game(game)]).saved


def test_old_spelling_vetoes_download_but_never_lends_its_image(stage):
    art, note, game = stage
    changed = index(art.parent / 'spelling.sqlite')
    with sqlite3.connect(changed) as db:
        db.execute('INSERT INTO games(id,system,title,source,sort) VALUES(38,?,?,?,?)',
                   (NES, 'MegaMan', 'Libretro', 'megaman'))
    note = store.publish(changed, note)
    offered = browse.page(art, [], view='covered')
    assert offered.cards[0].downloadable
    album = Album(art)
    name = 'c' * 64
    image = Image('front', album._store(pixels()), 'My artwork', 'North America')
    album.update(name, pictures=(image,))
    with store.open_catalog() as directory:
        saved = SavedCovers(art)
        saved.publish({identity(directory.listing(38)): [name, image.choice]})
        assert saved.another_spelling(directory, directory.listing(11))
        assert not saved.another_spelling(directory, directory.listing(12))
        assert not saved.another_spelling(directory, directory.listing(13))
    current, = browse.page(art, [], view='covered').cards
    assert not current.path and not current.downloadable
    def reject(*_):
        pytest.fail('another spelling already has artwork')
    assert '0 saved' in browse.acquire(art, note, offered.cards, reject)
    assert ArtworkPass(art, Options(missing=True), 'auto', reject).run([Target.from_game(game)]).skipped == 1
    assert not Album(art).read(key_for(game)).pictures
    assert browse.page(art, [], view='saved').cards[0].item.ident == 38


def test_a_new_catalog_published_during_import_blocks_the_old_image(stage):
    art, note, game = stage
    new = index(art.parent / 'changed.sqlite', primary=OTHER)
    def update(*_):
        store.publish(new, note)
    with pytest.raises(Stopped, match='catalog changed'):
        ArtworkPass(art, Options(missing=True), 'auto', lambda *_: pytest.fail('retired image'),
                    progress=update).run([Target.from_game(game)])
    assert not Album(art).read(key_for(game)).pictures


def test_market_and_empty_title_must_not_enable_a_variant(stage):
    from services.artwork.catalog import region_of
    from services.game_catalog.library import compatible_market
    art, _, game = stage
    local = LocalGame.from_game(game)
    for market in ('Korea', 'United Kingdom', 'Netherlands', 'Asia', 'Brazil', 'Mexico', 'Sweden'):
        assert region_of(f'Mega Man ({market}) (En,Fr)') == market
        assert not compatible_market(market, '')
        assert compatible_market(market, 'World')
        card, = browse.page(art, [replace(local, stem=f'Mega Man ({market})')], view='linked').cards
        assert not card.path and not card.downloadable
    assert compatible_market('Netherlands', 'The Netherlands')
    assert compatible_market('USA', 'United States')
    with store.open_catalog() as directory:
        assert directory.identify(NES, 'Mega Man', '!!!') is None
        assert directory.identify(NES, '!!!!', 'Mega Man') is None


def test_changed_or_vanished_game_cannot_acquire_a_picture(stage):
    art, _, game = stage
    target = Target.from_game(game)
    def changed(*_):
        Path(game.rom).write_bytes(b'new file at the same path')
        return pixels(), ''
    def reject(*_):
        pytest.fail('requested a cover for a missing game')
    auto = Options(missing=True)
    assert ArtworkPass(art, auto, 'auto', changed).run([target]).errors == 1
    assert not Album(art).read(target.key).pictures
    Path(game.rom).unlink()
    assert ArtworkPass(art, auto, 'auto', reject).run([target]).skipped == 1


def test_album_or_displayed_art_and_legacy_options_cannot_trigger_another_download(stage):
    art, note, game = stage
    opts = Options(missing=True, days=7, roles=('front', 'back', 'play', 'logo'), regions=True)
    pinned = art.parent / 'personal.png'
    pinned.write_bytes(pixels())
    requests = []
    def fetch(url, *_):
        requests.append(url)
        return pixels(), ''
    shown = Target.from_game(replace(game, artwork=str(pinned)))
    assert ArtworkPass(art, opts, 'auto', fetch).run([shown]).skipped == 1
    assert not requests
    assert ArtworkPass(art, opts, 'auto', fetch).run([Target.from_game(game)]).saved == 1
    assert len(requests) == 1 and requests[0].endswith(PRIMARY)
    assert ArtworkPass(art, opts, 'auto', fetch, now=2**31).run([Target.from_game(game)]).saved == 0
    assert len(requests) == 1 and pinned.read_bytes() == pixels()
    assert not browse.page(art, [LocalGame.from_game(game)], view='linked').cards[0].downloadable


def test_match_requires_the_whole_observed_name_and_the_same_file(stage):
    art, note, game = stage
    with store.open_catalog() as db:
        assert db.identify(NES, 'Mega Man', 'Rockman (Japan)') == 11
        assert db.identify(NES, 'Mega Man', 'Unrecognized (USA)') is None
        assert db.identify(NES, 'Mega Man', 'Mega Man (Promo)') is None
    page = browse.page(art, [LocalGame.from_game(game)], view='linked')
    Path(game.rom).write_bytes(b'different-game-at-the-same-path')
    with pytest.raises(Stopped, match='local game changed'):
        browse.acquire(art, note, page.cards, lambda *_: pytest.fail('stale file'))
    assert not art.exists()


def test_saved_art_reappears_after_import_even_when_automatic_downloads_are_off(stage):
    from services.game_catalog.library import fill_local_covers
    art, note, game = stage
    page = browse.page(art, [], view='covered')
    browse.acquire(art, note, page.cards, lambda *_: (pixels(), ''))
    jp = art.parent / 'Rockman (Japan).nes'
    jp.write_bytes(b'read-only-file')
    foreign = replace(game, rom=str(jp), name='Rockman', local_file_id='jp')
    other = replace(game, rvdb_platform_id=SNES, local_file_id='snes')
    games = [game, foreign, other]
    fill_local_covers(games, art, {'': 'front'}, lambda: None)
    assert Path(game.artwork).read_bytes() == pixels()
    assert not foreign.artwork and not other.artwork
    assert not Album(art).index.exists()
    foreign_card, = browse.page(art, [LocalGame.from_game(foreign)], view='linked').cards
    assert not foreign_card.path and not foreign_card.downloadable
    # Missing artwork files never cause an automatic switch to the next scan.
    Path(game.artwork).write_bytes(b'invalid')
    broken, = browse.page(art, [], view='covered').cards
    assert not broken.downloadable and not broken.path


def test_local_album_on_another_copy_can_supply_only_matching_market_and_game(stage):
    from services.game_catalog.library import fill_local_covers
    art, _, game = stage
    album = Album(art)
    path = album._store(pixels())
    front = Image('front', path, 'My artwork', 'North America')
    key = 'b' * 64
    album.update(key, pictures=[front], choice=front.choice)
    with store.open_catalog() as db:
        ident = identity(db.listing(11))
        saved = SavedCovers(art)
        saved.publish({ident: [key, front.choice]})
        saved.publish({ident: ['a'*64, 'd'*64]})
        assert saved.keys[ident] == [key, front.choice]
    other = replace(game, rom=str(art.parent / 'Rockman (Japan).nes'), local_file_id='b')
    Path(other.rom).write_bytes(b'jp')
    fill_local_covers([game, other], art, {'': 'front'}, lambda: None)
    assert game.artwork == path and not other.artwork
    assert not album.read(key_for(game)).pictures


def test_one_per_title_digest_and_arcade_revision_identity(tmp_path):
    from services.game_catalog.platforms import primary_label
    assert primary_label('Game (USA) (Rev 1)', 'NES') == 'Game'
    for title in ('Game (Demo)', 'Game (World, bootleg)', 'Game (USA) - Bonus Edition', 'Game (Alt 2)',
                  'Game (prototype_)', 'Game (USA 940601)', 'Game (World, set 2)', 'Game (bootleg?)',
                  'Game (Japan, rev. B)', 'Game Demo Disc', 'Game (rev P4 (Europe))'):
        assert not primary_label(title, 'NES')
    with sqlite3.connect(':memory:') as db:
        writer = Builder(db, lambda _: None)
        writer.arcade_sets['arc'] = 'Space Battle'
        writer.arcade_names[match_name('Space Battle')] = 'Space Battle'
        assert writer.arcade_title('Space Battle (World 910411)', 'arc.zip') == 'Space Battle'
        assert writer.arcade_title('Space Battle (World 910411)', 'IC2.1') == 'Space Battle'
        assert writer.arcade_title('Space Battle 2 (Japan)', 'arc.zip') == 'Space Battle 2 (Japan)'
        for number, title in enumerate(('Snow', 'Rain', 'Long Name', 'Longname'), 1):
            writer._title(NES, title, 'LaunchBox', game=number)
            writer._cover(number, Picture(FRONT, 'USA', PRIMARY, crc=max(2, number)), 0)
        stats = writer.finish()['stats']
        assert stats['shared covers excluded'] == 2
        assert stats['ambiguous covers excluded'] == 2
        assert stats['covers'] == 0


def test_extras_never_offer_a_cover_even_in_an_older_index(stage):
    from services.game_catalog.library import primary_for
    from services.game_catalog.platforms import extra_media, cover_variant
    art, note, game = stage
    for title in ('Official Xbox Magazine: Volume 10', '3DO Magazine: Interactive Sampler No 06',
                  'Gran Turismo 4 First Preview', 'Some Game: Bonus Disc', 'Euro Demo 22 (Europe)',
                  'Spare Parts: Demo CD-ROM', 'A Game (Promotion-ban)', 'Service Disc',
                  'Game Preview Trailer', 'Kids Demo 07', 'Disc【Demo】'):
        assert extra_media(title) and cover_variant(title)
    for title in ('Doko Demo Issho', 'Trial by Fire', 'Golf Magazine Presents', 'Idol Promotion',
                  'Star Wars: Demolition', 'Magazine Mogul', 'Prototype Racing', 'Demoiselle'):
        assert not extra_media(title)
    # Simulate a catalog installed before this release, with all the same
    # keys and a plausible Box - Front reference. No network call is allowed.
    old = index(art.parent / 'extras-before.sqlite')
    with sqlite3.connect(old) as db:
        db.execute("UPDATE games SET title='Special Demo CD' WHERE id=11")
    new_note = store.publish(old, note)
    card, = browse.page(art, [], view='covered').cards
    assert 'skipped' in card.status and not card.downloadable
    assert not replace(card, status='Cover available').downloadable
    def unexpected(*_):
        pytest.fail('a demo disc cannot authorize a game cover')
    assert '0 saved' in browse.acquire(art, new_note, [card], unexpected)
    with store.open_catalog() as directory:
        assert not primary_for(directory, Target.from_game(game), Options().sources('front'))
    result = ArtworkPass(art, Options(missing=True), 'auto', unexpected).run([Target.from_game(game)])
    assert result.unavailable == 1


def test_related_album_can_veto_a_selected_game_but_cannot_lend_its_picture(stage):
    art, _, game = stage
    second = replace(game, name='Rockman', local_file_id='two',
                     rom=str(Path(game.rom).with_name('Rockman (Japan).nes')))
    Path(second.rom).write_bytes(b'copy')
    album = Album(art)
    path = album._store(pixels())
    cover = Image('front', path, 'My artwork', 'Japan')
    prior = album.update(key_for(second), pictures=[cover], choice=cover.choice)
    def unexpected(*_):
        pytest.fail('a second copy has artwork')
    def run():
        return ArtworkPass(art, Options(), 'refresh', unexpected, primary=True).run(
            [Target.from_game(game)], other_games=[Target.from_game(second)])
    assert run().skipped == 1
    assert album.read(key_for(second)) == prior and not album.read(key_for(game)).pictures
    (album.index / (key_for(second) + '.json')).write_bytes(b'fault injection')
    assert run().skipped == 1 and not album.read(key_for(game)).pictures


def test_repeated_console_and_mobile_dump_names_have_one_record(tmp_path):
    from services.game_catalog.platforms import external_key
    short, long = 'GameWave', 'Game Wave Family Entertainment System'
    assert external_key(short) == external_key(long)
    doc = '<LaunchBox>'
    for key, platform, title in [(1, short, 'Title'), (2, long, 'Title'), (3, long, 'Title 2')]:
        doc += (f'<Game><DatabaseID>{key}</DatabaseID><Platform>{platform}</Platform>'
                f'<Developer>Studio</Developer><Name>{title}</Name></Game>')
    for key, filename in [(1, PRIMARY), (2, OTHER)]:
        doc += (f'<GameImage><DatabaseID>{key}</DatabaseID><Type>{FRONT}</Type>'
                f'<FileName>{filename}</FileName><CRC32>{key}</CRC32></GameImage>')
    with zipfile.ZipFile(tmp_path / 'meta.zip', 'x') as z:
        z.writestr('Metadata.xml', doc + '</LaunchBox>')
    with sqlite3.connect(':memory:') as db:
        writer = Builder(db, lambda _: None)
        writer.metadata(tmp_path / 'meta.zip')
        stats = writer.finish()['stats']
        assert stats['duplicate platform entries skipped'] == 1
        assert stats['listings'] == 2 and stats['covers'] == 1
        assert db.execute('select game, name from covers').fetchall() == [(1, PRIMARY)]
    name = 'My game (Chapter 2)'
    for suffix in (' (Author (Ltd)) (1.0) (CLDC-1.0, MIDP-2.0) (A0EEF118).jar',
                   ' (Author) (1.0) (89af5413).jar'):
        assert title_family(name + suffix, 'Mobile - J2ME') == name
        assert title_family(name + suffix, 'Other') == name + suffix
    assert title_family(name, 'Mobile - J2ME') == name


def test_short_exact_aliases_rank_after_literal_names_and_never_authorize_matches():
    with sqlite3.connect(':memory:') as db:
        writer = Builder(db, lambda _: None)
        exact = writer.merge(NES, 'PM', 'Test')
        main = writer.merge(NES, 'Puzzle Moon', 'Test')
        writer.alias(NES, main, 'PM')
        writer.alias(NES, main, '月')
        writer.alias(NES, main, '拼图')
        other = writer.merge(SNES, 'Puzzle Magic', 'Test')
        writer.alias(SNES, other, 'PM')
        prefix = writer.merge(NES, 'PM Racing', 'Test')
        writer.finish()
        db.row_factory = sqlite3.Row
        catalog = store.Catalog(db)
        assert [g.ident for g in catalog.browse('pm', system=NES)[1]] == [exact, main, prefix]
        assert catalog.browse('PM', system=SNES)[1][0].ident == other
        assert catalog.browse('PM', view='linked', linked=[main])[0] == 1
        assert catalog.browse('PM', view='unowned', linked=[main])[0] == 3
        for alias in ('月', '拼图'):
            count, rows = catalog.browse(alias)
            assert count == 1 and rows[0].ident == main and not rows[0].picture
        assert catalog.identify(NES, 'PM') is None


def test_guest_and_standalone_entries_never_claim_a_disk_or_core(tmp_path, monkeypatch):
    from services.game_catalog import build
    from services.game_catalog.platforms import MCSOFTSERVE, OBERON, RVVM, external_key
    from ui.pages.game_catalog import _scope
    monkeypatch.setattr(build, 'MOBILE', {})
    linux = external_key('Linux')
    chip = 'libretro.virtual.consoles.chip.8'
    with sqlite3.connect(':memory:') as db:
        writer = Builder(db, lambda _: None)
        key = writer._system('Linux')
        existing = writer.merge(key, 'SuperTux', 'LaunchBox')
        writer.supplemental_titles(tmp_path)
        writer.finish()
        db.row_factory = sqlite3.Row
        catalog = store.Catalog(db)
        assert key == linux
        count, rows = catalog.browse('SuperTux', system=RVVM)
        # A prefix search includes Super Tux Kart. The exact game remains
        # one shared row, ranked above the related title in both views.
        assert count == 2 and rows[0].ident == existing and rows[0].system == linux
        assert [r.title for r in rows] == ['SuperTux', 'Super Tux Kart']
        assert catalog.browse('SuperTux', system=linux)[1] == rows
        assert db.execute('SELECT count(*) FROM games WHERE title=?', ('SuperTux',)).fetchone()[0] == 1
        assert catalog.browse(system=RVVM)[0] > 250
        assert not db.execute('SELECT 1 FROM games WHERE system=?', (RVVM,)).fetchone()
        assert catalog.browse(system=chip)[0] > 300
        assert catalog.identify(chip, 'Blitz')
        assert not catalog.browse('test suite', system=chip)[0]
        assert not catalog.browse('PrintMaster', system='libretro.coleco.adam')[0]
        for system, name, tip in ((MCSOFTSERVE, 'McSoftServe', 'standalone'),
                                  (OBERON, 'ObTris', 'Oberon'),
                                  (RVVM, 'SuperTux', 'Debian')):
            total, rows = catalog.browse(name, system)
            assert total and rows[0].title == name
            assert catalog.identify(system, name) is None
            assert catalog.browse(name, system, view='linked')[0] == 0
            card = browse.Card(rows[0], (), '', 'No verified cover')
            assert not card.downloadable and tip in _scope(card, system)


def test_supplement_rows_pin_clean_source_identities_and_reject_tampering(tmp_path, monkeypatch):
    from services.game_catalog import supplement
    groups = list(supplement.software_names())
    assert len(groups) == len({name for _, name, _ in groups})
    assert all(games for _, _, games in groups)
    assert len(groups) >= 90
    assert sum(len(games) for _, _, games in groups) >= 2000
    monkeypatch.setattr(supplement, '__file__', str(tmp_path / 'supplement.py'))
    (tmp_path / 'platform_names.json').write_text('{"MAME game lists": {}}')
    with pytest.raises(ValueError, match='game lists changed'):
        list(supplement.software_names())


def test_single_cover_family_never_fills_an_edition_or_sequel_with_other_art():
    from services.game_catalog.platforms import cover_family, cover_variant
    assert cover_variant('Test (Rev 2)')
    assert cover_variant('Test (Older Version)')
    assert cover_variant('Snow (Collector’s Edition)')
    assert cover_variant('Rain: Definitive Edition (USA)')
    assert cover_variant('Rain: Gold Edition')
    assert cover_variant('Rain Rev PRG0')
    assert cover_family('Rain 3 Rev PRG0') == cover_family('Rain 3')
    assert not cover_variant('The Gold Medal Challenge')
    assert not cover_variant('Super Adventure 3')
    assert cover_family('Star (1992) (Studio (US))') == cover_family('Star')
    assert cover_family('Star II') != cover_family('Star')
    with sqlite3.connect(':memory:') as db:
        writer = Builder(db, lambda _: None)
        for gid, title in enumerate(('Snow', 'Snow (1987)', 'Snow (1990)', 'Snow II',
                                     'Rain (Pub A)', 'Rain (Pub B)'), 1):
            writer._title(NES, title, 'LaunchBox', game=gid)
            writer._cover(gid, Picture(FRONT, 'USA', PRIMARY, crc=gid), 0)
        stats = writer.finish()['stats']
        assert stats['edition covers excluded'] == 4
        assert db.execute('SELECT game FROM covers ORDER BY game').fetchall() == [(1,), (4,)]
        assert stats['listings'] == 6


@pytest.mark.parametrize('reverse', [False, True])
def test_conflicting_primary_images_are_withheld_in_both_source_orders(reverse):
    with sqlite3.connect(':memory:') as db:
        writer = Builder(db, lambda _: None)
        for gid, name in enumerate(('Two fronts', 'Same reference', 'Higher priority', 'Competing labels',
                                    'Original', 'Original (Hack)', 'Reissued', 'Reissued: Gold Edition'), 1):
            writer._title(NES, name, 'LaunchBox', game=gid)
        # 1 has two different preferred images, 2 repeats an identical exact
        # reference, 3 has a unique original ahead of two lower-priority scans.
        rows = [(1, PRIMARY, 1, 0), (1, OTHER, 2, 0), (1, OTHER, 3, 5),
                (2, PRIMARY, 4, 0), (2, PRIMARY, 4, 0), (3, PRIMARY, 5, 1),
                (3, PRIMARY, 6, 6), (3, OTHER, 7, 6)]
        for gid, name, crc, priority in reversed(rows) if reverse else rows:
            writer._cover(gid, Picture(FRONT, 'USA', name, crc=crc), priority)
        writer._cover(4, Picture(FRONT, 'USA', PRIMARY, crc=8), 0, contested=True)
        for gid in range(5, 9):
            writer._cover(gid, Picture(FRONT, 'USA', OTHER, crc=9 if gid < 7 else 10), 0)
        stats = writer.finish()['stats']
        assert stats['competing fronts withheld'] == 2
        assert stats['shared covers excluded'] == 4
        assert db.execute('SELECT game,crc FROM covers ORDER BY 1').fetchall() == [(2, 4), (3, 5)]
        assert db.execute('SELECT COUNT(*) FROM games').fetchone() == (8,)


def test_catalog_seed_checks_input_hash_and_reads_once(tmp_path):
    from services.game_catalog.sync import _pinned
    data = b'catalog facts'
    args = (tmp_path, 'rdb', 'one.rdb', len(data), blob_id(data))
    _pinned(*args, lambda: data, lambda: None)
    fail = lambda: pytest.fail('must use the saved file')
    _pinned(*args, fail, lambda: None)
    (tmp_path / 'rdb' / 'one.rdb').write_bytes(b'X'*len(data))
    with pytest.raises(ValueError, match='trusted system list'):
        _pinned(*args, fail, lambda: None)


def test_catalog_opt_in_visible_rows_and_cold_reopen_skip_all_network(stage, monkeypatch, artwork_app):
    from PyQt6.QtCore import QEvent
    from PyQt6.QtTest import QTest
    from time import monotonic
    from ui.widgets.media_download import Fetch
    from ui.main_window import MainWindow

    art, _, game = stage
    monkeypatch.setenv('XDG_STATE_HOME', str(art.parent / 'state'))
    app = artwork_app
    calls = []
    def fetch(self, url, limit, etag):
        calls.append(url)
        return pixels(), ''
    monkeypatch.setattr(Fetch, '__call__', fetch)
    window = MainWindow()
    panel = window.game_catalog
    def wait():
        until = monotonic() + 8
        QTest.qWait(90)
        while (panel.worker or panel.pending or panel.timer.isActive() or panel.visible_timer.isActive()
               or window.discovery_jobs.busy or window.artwork_jobs.worker):
            assert monotonic() < until
            QTest.qWait(30)
        QTest.qWait(30)
    try:
        window.resize(1160, 790)
        window.show()
        window.pages.show_page('Catalog')
        panel.search.setText('Mega Man')
        wait()
        assert not calls and not panel.on_demand.isChecked()
        assert panel.grid.count() and panel.grid.item(0).card.downloadable
        panel.on_demand.click()
        wait()
        assert len(calls) == 1 and calls[0].endswith(PRIMARY)
        assert panel.grid.item(0).real
        window.pages.show_page('Library')
        assert not panel.on_demand.isChecked()
        window.pages.show_page('Catalog')
        wait()
        assert panel.grid.item(0).real and len(calls) == 1
        target = panel.grid.item(0).card
        assert not target.owners and not panel.open_game.isVisible()
        window.pages.pages['Library'].set_games([game])
        panel.refresh_page()
        wait()
        assert panel.grid.item(0).card.owners and panel.open_game.isVisible()
        panel.open_game.click()
        wait()
        assert window.pages.pages['Library'].isVisible()
        assert len(calls) == 1
    finally:
        window.close()
        wait()
        window.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


def test_one_auto_pass_across_the_systems_menu_never_crosses_consoles(tmp_path, monkeypatch):
    """Same name on every system. Only the system's own exact entry may supply a picture."""
    from xml.sax.saxutils import escape
    from services.game_catalog.platforms import PLATFORMS, SYSTEMS
    from services.artwork.service import ArtworkService

    for key in ('HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME'):
        monkeypatch.setenv(key, str(tmp_path / key))
    monkeypatch.setattr('services.artwork.download.free_space', lambda _: None)
    art = tmp_path / 'Pictures'
    dbfile = tmp_path / 'fixture.sqlite'
    rows, references = [], {}
    for n, (label, key) in enumerate(PLATFORMS.items(), 1):
        filename = f'{n:08x}-0000-4000-8022-cc4577e53d1d.png'
        sample = pixels(0x531001 + n)
        references[key] = (filename, sample)
        rows.append(f'<Game><DatabaseID>{n}</DatabaseID><Platform>{escape(label)}</Platform>'
                    '<Name>Quantum Plaza</Name><ReleaseType>Released</ReleaseType></Game>'
                    f'<GameImage><DatabaseID>{n}</DatabaseID><FileName>{filename}</FileName>'
                    f'<Type>{FRONT}</Type><Region>World</Region><CRC32>{crc32(sample)}</CRC32></GameImage>')
    with zipfile.ZipFile(tmp_path / 'data.zip', 'x') as z:
        z.writestr('Metadata.xml', '<LaunchBox>' + ''.join(rows) + '</LaunchBox>')
    with sqlite3.connect(dbfile) as db:
        writer = Builder(db, lambda *_: None)
        writer.metadata(tmp_path / 'data.zip')
        writer.finish()
    db.close()
    store.publish(dbfile, None)
    games = {}
    for n, (key, (title, _, _)) in enumerate(SYSTEMS.items()):
        path = tmp_path / key / 'Quantum Plaza.rom'
        path.parent.mkdir()
        path.write_bytes(b'offline fixture')
        games[key] = Game('Quantum Plaza', title, 0, '', '', rom=str(path),
                          rvdb_platform_id=key, local_file_id=f'copy-{n}')
    transfers = dict(references.values())
    calls = []

    def fetch(url, *_):
        name = url.rsplit('/', 1)[-1]
        calls.append(name)
        return transfers[name], ''

    assert references.keys() <= games.keys()
    options = Options(missing=True, regions=True, roles=('front', 'back', 'logo'))
    targets = [Target.from_game(g) for g in games.values()]
    stats = ArtworkPass(art, options, 'auto', fetch).run(targets)
    assert stats.examined == len(SYSTEMS)
    assert stats.errors == 0
    assert len(calls) == len(set(calls)) == stats.saved == len(references)
    service = ArtworkService(art)
    for key, game in games.items():
        cover = service.get_artwork(game)
        if key not in references:
            assert not cover
        else:
            assert Path(cover).read_bytes() == references[key][1]
    calls.clear()
    assert not ArtworkPass(art, options, 'auto', fetch).run(targets).saved
    assert not calls


def test_bad_primary_is_deferred_without_hiding_imports_or_inviting_variants(stage):
    from services.artwork.catalog import SCANS
    art, _, game = stage
    target = Target.from_game(game)
    options = Options(missing=True)
    calls = []

    def bad(url, *_):
        calls.append(url)
        return b'unrelated data', ''

    def run(clock, fetch, mode='auto'):
        return ArtworkPass(art, options, mode, fetch, now=clock, primary=True).run([target])

    assert run(1, bad).errors == 1
    assert not Album(art).read(target.key).pictures
    assert run(86400, bad).unavailable == 1
    assert calls == [SCANS + PRIMARY]
    assert run(86401, bad).errors == 1
    assert calls == [SCANS + PRIMARY] * 2

    def repaired(url, *_):
        calls.append(url)
        return pixels(), ''

    assert run(86402, repaired, 'missing').saved == 1
    assert calls == [SCANS + PRIMARY] * 3
    assert not run(86403, bad).saved and len(calls) == 3
    assert Path(Album(art).read(target.key).pictures[0].path).read_bytes() == pixels()
