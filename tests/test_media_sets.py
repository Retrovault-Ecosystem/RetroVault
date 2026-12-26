"""Play the scanned set to an inert launcher with synthetic, non-game files."""
from dataclasses import replace
import os
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from config import ConfigWriter
from config.paths import data_home
from controllers.game_launch_controller import GameLaunchController
from controllers.library_controller import LibraryController
from services.emulators import disk_player, play_setup
from services.emulators.models import DIRECT, RETROARCH, selected_backend
from services.library.canonicalization import LibraryCanonicalizer
from services.library.discovery import DiscoveryControl
from services.library.media_formats import SYSTEMS
from services.library.media_sets import collect_media, playlist, track_names
from services.library.scanner import RomScanner
from services.retroarch.core_resolver import CoreResolver


@pytest.fixture
def games(tmp_path, monkeypatch):
    for env in ('XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME'):
        monkeypatch.setenv(env, str(tmp_path / env))
    root = tmp_path / 'Games'
    root.mkdir()
    ConfigWriter().update({'library': {'sources': []}})
    return root


def make(root, *names):
    paths = []
    for name in names:
        path = root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text('fixture for ' + path.name)
        paths.append(path)
    return paths


def scan(root):
    return RomScanner().scan(SimpleNamespace(path=str(root), name='Test Library'))


def review(root, choose):
    controller = LibraryController(load_on_start=False)
    result = controller.prepare_discovery(controller.discovery_request('import', str(root)),
                                         DiscoveryControl(choose_import=choose))
    return controller, result


def launch(game, games, selected=None, choose=None, *, mutate=None, choose_archive=None, wait_for_disks=None):
    # No emulator, live configuration, permission changes, download or real saves.
    core_folder = games.parent / 'fake-cores'
    core_folder.mkdir(exist_ok=True)
    for system in SYSTEMS.values():
        for core, _ in system.players:
            (core_folder / (core + '_libretro.so')).write_bytes(b'not executable')
    config = {'retroarch': {'executable': '/usr/bin/true', 'cores': {'directory': str(core_folder)}}}
    launcher = Mock(command='/usr/bin/true')
    launcher.process_running.return_value = False
    launcher.launch.return_value = {'success': True}
    controller = GameLaunchController(launcher=launcher, config_loader=Mock(load=Mock(return_value=config)))
    callbacks = dict(choose_edition=lambda: selected or game.variants[0],
                     choose_archive=choose_archive or Mock(side_effect=AssertionError('No archive selection')),
                     choose_cheats=lambda *_: (mutate() if mutate else []) or [],
                     acquire_core=Mock(side_effect=AssertionError('No downloads')),
                     choose_disk_system=choose, warning=Mock(), status=Mock(), played=Mock(),
                     wait_for_disks=wait_for_disks)
    launched = controller.launch(game, **callbacks)
    assert launcher.launch.call_count == int(launched), callbacks['status'].call_args_list
    if not launched:
        return None, callbacks
    return launcher.launch.call_args.args[0], callbacks


@pytest.mark.parametrize('folder,ext,key,core', [
    ('PS1', 'chd', 'ps1', 'mednafen_psx_hw'), ('PS2', 'iso', 'ps2', 'pcsx2'),
    ('Sega Saturn', 'chd', 'saturn', 'mednafen_saturn'), ('GameCube', 'rvz', 'gc', 'dolphin'),
    ('Wii', 'wbfs', 'wii', 'dolphin'), ('Dreamcast', 'cdi', 'dreamcast', 'flycast'),
    ('Sega CD', 'chd', 'segacd', 'genesis_plus_gx'), ('PCECD', 'chd', 'pcecd', 'mednafen_pce_fast'),
    ('Commodore Amiga', 'adf', 'amiga', 'puae'), ('Atari ST', 'st', 'atarist', 'hatari'),
    ('Atari 800', 'atr', 'atari8', 'atari800'), ('C64', 'd64', 'c64', 'vice_x64'),
    ('Amstrad CPC', 'dsk', 'cpc', 'cap32'), ('ZX Spectrum', 'dsk', 'spectrum', 'fuse'),
    ('MSX', 'dsk', 'msx', 'fmsx'), ('Apple II', 'woz', 'appleii', 'applewin'),
    ('X68000', 'xdf', 'x68k', 'px68k'), ('C128', 'd71', 'c128', 'vice_x128'),
    ('DOS', 'ima', 'dos', 'dosbox_pure'), ('Amiga CD32', 'iso', 'cd32', 'puae'),
])
def test_two_disks_one_playable_game(games, folder, ext, key, core):
    b, a = make(games / folder, *(f'A Game (USA) (Disc {n} of 2).{ext}' for n in (2, 1)))
    before = {x:x.read_bytes() for x in (a, b)}
    item, = scan(games)
    media = item.media_set
    assert item.name == 'A Game (USA)' and item.rom == str(a)
    assert media.system == key and media.paths == (a, b) and not media.problem
    assert item.core == core and play_setup.target(item) == (media.route, core)
    assert selected_backend({}, media.route, installed=True) == RETROARCH
    assert CoreResolver.selection(core, media.route).status == 'selected'
    assert CoreResolver.selection('fceumm', media.route).status == 'incompatible'
    assert CoreResolver.selection(core, media.route + '.extra').status == 'no_policy'
    from services.retroarch.core_options_runtime import CoreOptionsRuntimeConfig
    assert CoreOptionsRuntimeConfig.policy_for(core, media.route) == {}
    with pytest.raises(ValueError):
        CoreOptionsRuntimeConfig.policy_for('fceumm', media.route)
    canonical, = LibraryCanonicalizer().canonicalize([item])
    assert len(canonical.variants) == 1
    profile, calls = launch(canonical, games)
    assert profile is not None, calls['status'].call_args_list
    assert profile.source_rom == str(a) and profile.platform_id == media.route
    assert profile.core.endswith(core+'_libretro.so')
    m3u = Path(profile.rom)
    assert m3u.suffix == '.m3u' and not m3u.is_relative_to(games)
    assert [(m3u.parent / line).read_bytes() for line in m3u.read_text().splitlines()] == [before[a], before[b]]
    assert len(tuple(games.rglob('*.*'))) == 2
    assert before == {x:x.read_bytes() for x in (a,b)}
    assert calls['played'].call_args.args[0].rom == str(a)
    assert calls['played'].call_args.args[0].rvdb_platform_id == item.rvdb_platform_id


@pytest.mark.parametrize('names', [
    ('Trip CD1.chd', 'Trip CD2.chd'), ('Trip - DVD 01.iso', 'Trip - DVD 02.iso'),
    ('Trip [Disk A].d64', 'Trip [Disk B].d64'), ('Trip (Side A).d64', 'Trip (Side B).d64'),
    ('Trip (Disk 1 of 2).adf', 'Trip (Disk 2 of 2).adf'),
    ('Trip (Disk 1)(Side A).d64', 'Trip (Disk 1)(Side B).d64',
     'Trip (Disk 2)(Side A).d64', 'Trip (Disk 2)(Side B).d64'),
    ('Disc 1/Trip.chd', 'Disc 2/Trip.chd'), ('Trip/Disc 1.chd', 'Trip/Disc 2.chd'),
    ('Trip.Disk01.d64', 'Trip.Disk02.d64'),
])
def test_natural_parts(games, names):
    paths = make(games, *names)
    game, = scan(games)
    assert game.name == 'Trip' and game.media_set.paths == tuple(paths)


def test_separate_releases_select_right_tracks(games):
    for suffix in ('USA', 'Japan'):
        for i in (1, 2):
            base = f'Junction ({suffix}) (Disc {i})'
            sheet, track = make(games/'PS1', base+'.cue', base+'.bin')
            sheet.write_text(f'FILE "{track.name}" BINARY\n  TRACK 01 MODE1/2352\n')
    actual = []
    def choose(request):
        actual.extend(request.rows)
        return frozenset(range(len(actual)))
    controller, result = review(games, choose)
    assert len(actual) == 2
    for row in actual:
        assert '2 discs' in row.tags.details
        names = {f.name for f in row.files}
        assert len(names) == 5
        assert ('scph5500.bin' if 'Japan' in row.relative else 'scph5501.bin') in names
    controller.publish_discovery(result)
    game, = LibraryController().get_games()
    assert len(game.variants) == 2
    for variant in game.variants:
        profile, _ = launch(game, games, variant)
        assert profile.local_file_id == variant['local_file_id']
        entries = Path(profile.rom).read_text().splitlines()
        assert [(Path(profile.rom).parent / e).resolve() for e in entries] == list(variant['media_set'].paths)
        assert all(('Japan' in name) == ('Japan' in variant['rom']) for name in entries)


def test_skip_whole_set_on_next_open(games):
    for region in ('USA','Europe'):
        make(games/'PS1', *(f'Adventure ({region}) (Disc {i}).chd' for i in (1,2)))
    c, result = review(games, lambda r:frozenset(i for i, row in enumerate(r.rows) if 'USA' in row.relative))
    c.publish_discovery(result)
    game, = LibraryController().get_games()
    assert len(game.variants) == 1 and len(game.media_set.paths) == 2
    assert all('USA' in path.name for path in game.media_set.paths)


def test_respect_provided_order_and_generate_inert_playlist(games):
    disk, next_disk = make(games/'PS1', 'Data.chd', 'Discs/Start.chd')
    source = games/'PS1'/'Journey.m3u8'
    original = '\ufeff#EXTM3U\r\n#COMMAND:untrusted\r\nDiscs\\Start.chd\r\n./Data.chd\r\n'
    source.write_bytes(original.encode())
    game, = scan(games)
    assert game.media_set.paths == (next_disk, disk)
    runtime = Path(disk_player.prepare(game.media_set))
    assert source.read_bytes() == original.encode()
    lines = runtime.read_text().splitlines()
    assert all(not Path(line).is_absolute() for line in lines)
    assert [(runtime.parent/line).resolve() for line in lines] == [next_disk, disk]


def test_disc_race_after_selection(games):
    a, b = make(games/'PS1', 'Quest (Disc 1).chd', 'Quest (Disc 2).chd')
    game, = LibraryCanonicalizer().canonicalize(scan(games))
    def change():
        b.write_text('Different game')
    profile, calls = launch(game, games, mutate=change)
    assert profile is None and 'changed' in str(calls['status'].call_args)
    assert not (data_home()/'retrovault/disk-sets').exists()


@pytest.mark.parametrize('reference', ['../game.iso','https://example.invalid/game.iso', '/tmp/file.iso',
                                        'nested.m3u', 'first.sh', 'name|command.iso', 'c:\\remote.iso'])
def test_do_not_open_playlist_escape(games, reference):
    item = games / 'Game.m3u'
    item.write_text(reference + '\n')
    with pytest.raises(ValueError):
        playlist(item)


def test_missing_duplicate_or_missing_middle(games):
    make(games/'PS1','ABC (Disc 1 of 3).iso', 'ABC (Disc 3 of 3).iso')
    game, = LibraryCanonicalizer().canonicalize(scan(games))
    assert game.media_set.missing == ('Disc 2',)
    profile, calls = launch(game, games)
    assert profile is None and 'Disc 2' in str(calls['warning'].call_args)
    make(games/'PS1','ABC (Disc 01).iso')
    game, = scan(games)
    assert 'same disc' in game.media_set.problem


def test_disk_saves_in_private_copy(games):
    a, b = make(games, 'Journey (Side A).d64','Journey (Side B).d64')
    original = a.read_bytes()
    item, = scan(games)
    first = Path(disk_player.prepare(item.media_set, 'local-file:1'))
    working = first.parent / first.read_text().splitlines()[0]
    assert working != a and working.read_bytes() == original
    working.write_bytes(b'saved by a floppy player')
    new, = scan(games)
    assert disk_player.prepare(new.media_set, 'local-file:1') == str(first)
    assert working.read_bytes() == b'saved by a floppy player' and a.read_bytes() == original
    first.write_text('malicious')
    with pytest.raises(ValueError, match='disk list changed'):
        disk_player.prepare(new.media_set, 'local-file:1')
    assert first.read_text() == 'malicious'


def test_ordinary_sequels_unrelated_parts_and_cartridge(games):
    make(games/'PS1', 'Sequel 1.chd', 'Sequel 2.chd', 'Side A Story.chd',
         'Game (Disc 1) (USA).iso', 'Game (Disc 2) (Japan).iso')
    make(games, 'Demo (Disc 1).nes', 'Demo (Disc 2).nes')
    items = scan(games)
    assert len(items) == 7 and not any(g.media_set and len(g.media_set.paths) > 1 for g in items)
    assert all(not g.media_set for g in items if g.rom.endswith('.nes'))


def test_missing_playlist_member_and_track_list(games):
    make(games/'Dreamcast', 'data.bin')
    (games/'Dreamcast'/'Game.gdi').write_text('2\n1 0 4 2352 data.bin 0\n2 400 0 2352 "audio 2.raw" 0')
    (games/'Dreamcast'/'Game.m3u').write_text('Game.gdi\nSecond.chd\n')
    reviews = []
    _, prepared = review(games, lambda r: reviews.append(r) or frozenset({0}))
    assert len(reviews[0].rows) == 1
    row, = reviews[0].rows
    assert {f.name for f in row.files if f.status == 'Missing'} == {'audio 2.raw', 'Second.chd'}
    with pytest.raises(ValueError, match='audio 2.raw|Second.chd'):
        disk_player.prepare(prepared.physical[0].media_set)


def test_generic_floppy_system_chooser(games):
    make(games, 'Journey (Disk 1).dsk', 'Journey (Disk 2).dsk')
    item, = LibraryCanonicalizer().canonicalize(scan(games))
    assert not item.media_set.system
    assert launch(item, games, choose=lambda m: None)[0] is None
    assert launch(item, games, choose=lambda m: 'ps1')[0] is None
    profile, calls = launch(item, games, choose=lambda m:'cpc')
    assert profile.core.endswith('cap32_libretro.so') and profile.platform_id == 'media.cpc.cap32'


def test_track_drift_and_symlinks(games):
    sheet, track = make(games/'PS1','Title.cue','track.bin')
    sheet.write_text('FILE "track.bin" BINARY')
    item, = scan(games)
    assert disk_player.prepare(item.media_set) == str(sheet)
    track.unlink()
    track.symlink_to(sheet)
    with pytest.raises(ValueError):
        disk_player.prepare(item.media_set)
    item, = scan(games)
    with pytest.raises(ValueError):
        disk_player.prepare(item.media_set)


def test_bad_selector_binding(games):
    make(games/'PS1', 'A (Disc 1).chd', 'A (Disc 2).chd')
    game, = LibraryCanonicalizer().canonicalize(scan(games))
    variant = dict(game.variants[0])
    variant['media_set'] = replace(game.media_set, paths=game.media_set.paths[::-1])
    assert launch(game, games, variant)[0] is None


def pack(path, entries, tmp_path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == '.7z':
        writer = shutil.which('7z') or shutil.which('7za')
        if not writer:
            pytest.skip('7z unavailable')
        stage = tmp_path/'staging'/path.stem
        for name, data in entries.items():
            target = stage/name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        subprocess.run([writer, 'a', str(path), '.'], cwd=stage, check=True, capture_output=True)
    else:
        with ZipFile(path, 'w') as z:
            for name, data in entries.items():
                z.writestr(name, data)
    return path


@pytest.mark.parametrize('suffix', ['.zip', '.7z'])
def test_compressed_disc_set_with_auxiliary_tracks(tmp_path, games, suffix):
    entries = {}
    for index in (1,2):
        stem = f'track directory/Long Title (USA) (Disc {index})'
        entries[stem + '.cue'] = (f'FILE "data{index}.bin" BINARY\nFILE "audio{index}.wav" WAVE\n').encode()
        entries[f'track directory/data{index}.bin'] = b'game data'+bytes([index])
        entries[f'track directory/audio{index}.wav'] = b'track data'+bytes([index])
    entries['optional.txt'] = b'never extract this file'
    arc = pack(games/'Sega CD'/('Packed'+suffix), entries, tmp_path)
    before = arc.read_bytes()
    reports = []
    c, result = review(games,lambda r:reports.append(r) or frozenset({0}))
    row, = reports[0].rows
    assert len([f for f in row.files if f.status == 'Included']) == 6
    assert 'bios_CD_U.bin' in [f.name for f in row.files]
    assert not (Path(os.environ['XDG_CACHE_HOME'])/'retrovault/disk-files').exists()
    c.publish_discovery(result)
    game, = LibraryController().get_games()
    assert game.media_set.packed
    profile, calls = launch(game,games)
    assert profile is not None, calls['status'].call_args_list
    assert profile.source_rom == str(arc)
    playlist_path = Path(profile.rom)
    lines = playlist_path.read_text().splitlines()
    assert len(lines) == 2
    for i, line in enumerate(lines, 1):
        image = (playlist_path.parent/line).resolve()
        assert image.suffix == '.cue'
        assert (image.parent/f'audio{i}.wav').read_bytes() == b'track data'+bytes([i])
        assert (image.parent/f'data{i}.bin').read_bytes() == b'game data'+bytes([i])
        assert not (image.parent.parent/'optional.txt').exists()
    profile2, _ = launch(game,games)
    assert profile2.rom == profile.rom
    image.write_text('tampered')
    assert not launch(game,games)[0]
    assert image.read_text() == 'tampered' and arc.read_bytes() == before


@pytest.mark.parametrize('suffix', ['.zip', '.7z'])
def test_separately_packed_floppies(tmp_path, games, suffix):
    make_one = lambda n: pack(games/'Amiga'/('Quest (Disk '+str(n)+')'+suffix),
                              {'boot.adf': b'data'+bytes([n])}, tmp_path)
    second, first = make_one(2), make_one(1)
    game, = LibraryCanonicalizer().canonicalize(scan(games))
    assert game.media_set.paths == (first/'boot.adf', second/'boot.adf')
    profile, calls = launch(game, games)
    assert profile is not None, calls['status'].call_args_list
    files = Path(profile.rom)
    assert [(files.parent / name).read_bytes() for name in files.read_text().splitlines()] == [
        b'data\x01', b'data\x02']
    second.write_bytes(b'changed')
    assert not launch(game,games)[0]


@pytest.mark.parametrize('suffix', ['.zip', '.7z'])
def test_selection_in_packed_releases(tmp_path, games, suffix):
    archive = pack(games/'C64'/('Quest'+suffix), {f'Journey ({r}) (Disk {d}).d64': r.encode()+bytes([d])
                   for r in ('USA', 'Europe') for d in (1,2)}, tmp_path)
    def select(batch):
        assert len(batch.rows) == 2
        return frozenset(i for i,r in enumerate(batch.rows) if 'Europe' in r.member)
    c, result = review(games, select)
    c.publish_discovery(result)
    game, = LibraryController().get_games()
    assert len(game.media_choices) == 1 and 'Europe' in game.media_set.member
    profile, calls = launch(game,games)
    assert profile and profile.source_rom == str(archive)
    m = Path(profile.rom)
    assert all((m.parent/name).read_bytes().startswith(b'Europe') for name in m.read_text().splitlines())


def test_unsafe_or_missing_zip_track_never_unpacked(tmp_path, games):
    for name, ref in [('Outside','../private.bin'), ('Missing','disc.bin')]:
        pack(games/'PS1'/(name+'.zip'), {name+'.cue': ('FILE "'+ref+'" BINARY\n').encode()}, tmp_path)
    items = scan(games)
    assert len(items) == 2
    for item in items:
        assert item.media_set and item.media_set.packed
        with pytest.raises(ValueError):
            disk_player.prepare(item.media_set)
    assert not (Path(os.environ['XDG_CACHE_HOME'])/'retrovault/disk-files').exists()


@pytest.mark.parametrize('filename,platform,core', [
    ('mslug.zip', 'libretro.snk.neo.geo', 'fbneo'),
    ('samsh5fe.zip', 'libretro.snk.neo.geo', 'fbneo'),
    ('kinst.zip', 'platform.arcade', 'mame'),
])
def test_regular_arcade_zip_stays_one_game(tmp_path, games, filename, platform, core):
    pack(games/filename, {'first.p1': b'x','graphics.c1':b'y','sample.bin':b'z'}, tmp_path)
    pack(games/'neogeo.zip', {'sp-s2.sp1': b'shared'}, tmp_path)
    game, = scan(games)
    assert not game.media_set and game.rvdb_platform_id == platform
    assert game.core == f'{core}_libretro.so'
    assert Path(game.rom).name == filename


@pytest.mark.parametrize('folder,ext,core,required', [
    ('FDS', 'fds', 'fceumm', 'disksys.rom'),
    ('PC-FX', 'chd', 'mednafen_pcfx', 'pcfx.rom'),
    ('3DO', 'iso', 'opera', 'panafz1.bin'),
    ('PSP', 'cso', 'ppsspp', 'PPSSPP/ppge_atlas.zim'),
    ('X68000', 'hdm', 'px68k', 'keropi/iplrom.dat'),
    ('Amiga CD32', 'chd', 'puae', 'kick40060.CD32.ext'),
    ('MSX2', 'dsk', 'fmsx', 'MSX2EXT.ROM'),
    ('GameCube', 'rvz', 'dolphin', 'dolphin-emu/Sys/codehandler.bin'),
    ('PC-88', 'd88', 'quasi88', 'quasi88/n88.rom'),
    ('Sega CD', 'iso', 'genesis_plus_gx', 'bios_CD_U.bin'),
])
def test_file_names_follow_recommended_player(games, folder, ext, core, required):
    path, = make(games / folder, f'Example (USA).{ext}')
    seen = []
    _, result = review(games, lambda batch: seen.extend(batch.rows) or frozenset({0}))
    row, = seen
    assert required in {f.name for f in row.files}
    item, = result.physical
    assert item.core == core == item.media_set.core
    game, = LibraryCanonicalizer().canonicalize([item])
    profile, _ = launch(game, games)
    assert profile.core.endswith(core + '_libretro.so')
    actual = Path(profile.rom)
    assert actual.suffix == path.suffix and actual.read_bytes() == path.read_bytes()


def test_mixed_formats_and_titles_with_attached_parentheses(games):
    paths = make(games/'PS1', 'Trip(Disc 1).chd', 'Trip(Disc 2).cue')
    track, = make(games/'PS1', 'track.bin')
    paths[1].write_text(f'FILE "{track.name}" BINARY')
    game, = scan(games)
    assert game.media_set.paths == tuple(paths)
    assert game.media_set.core == 'mednafen_psx_hw'
    # A second dump of the whole game is not interchangeable with the first.
    first, second = make(games/'PS1', 'Trip(Disc 1).cue', 'Trip(Disc 2).chd')
    first.write_text(f'FILE "{track.name}" BINARY')
    assert {g.media_set.paths for g in scan(games)} == {(first, paths[1]), (paths[0], second)}


def test_7z_sheet_owns_matching_binary_outside_system_folders(tmp_path, games):
    pack(games/'Tracks.7z', {'Tracks.bin': b'SEGADISCSYSTEM', 'A game.cue': b'FILE "Tracks.bin" BINARY'}, tmp_path)
    fresh, = scan(games)
    assert fresh.media_set.member == 'A game.cue'
    item = disk_player.select(fresh.media_set, fresh.rom, lambda media: 'segacd')
    image = Path(disk_player.prepare(item))
    assert image.suffix == '.cue' and (image.parent/'Tracks.bin').read_bytes() == b'SEGADISCSYSTEM'


def test_writable_disk_progress_survives_copy_of_same_zip(tmp_path, games):
    path = pack(games/'Amiga'/'First.zip', {'First.adf': b'disk 1'}, tmp_path)
    item, = scan(games)
    copy = Path(disk_player.prepare(item.media_set, 'local-file:1'))
    assert copy.name == 'First.adf'
    copy.write_bytes(b'a saved level')
    path.write_bytes(path.read_bytes())
    with pytest.raises(ValueError, match='changed'):
        disk_player.prepare(item.media_set, 'local-file:1')
    fresh, = scan(games)
    assert disk_player.prepare(fresh.media_set, 'local-file:1') == str(copy)
    assert copy.read_bytes() == b'a saved level'
    with ZipFile(path) as z:
        assert z.read('First.adf') == b'disk 1'


def test_unsupported_list_never_downgrades_to_first_disk(games):
    make(games/'PSP', 'Trip (Disc 1).iso', 'Trip (Disc 2).iso')
    game, = scan(games)
    assert game.media_set.problem
    with pytest.raises(ValueError, match='individual'):
        disk_player.prepare(game.media_set)


@pytest.mark.parametrize('outcome', ['ok', 'cancel', 'error', 'disk-replaced', 'core-replaced'])
def test_live_dialog_worker_is_joined_and_rechecked_before_launch(tmp_path, games, monkeypatch, outcome):
    from PyQt6.QtCore import QThread, QTimer
    from PyQt6.QtWidgets import QApplication
    from ui.library.widgets.disk_setup import prepare_disks, _Progress
    from threading import Event
    from config.paths import cache_home
    from services.library.disk_archives import _Bundle

    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication.instance() or QApplication([])
    path = pack(games/'Sega CD'/'Ready.zip', {'Ready.chd': b'compressed game image'}, tmp_path)
    game, = LibraryCanonicalizer().canonicalize(scan(games))
    reached, released = Event(), Event()
    real = _Bundle.deliver
    progress = []

    def deliver(self, name, write, **kwargs):
        assert QThread.currentThread() is not app.thread()
        reached.set()
        if outcome == 'error':
            raise OSError('read failure')
        if outcome == 'cancel':
            write(b'partial')
            assert released.wait(4)
            self.control.check()
        real(self, name, write, **kwargs)

    def interrupt():
        for widget in app.topLevelWidgets():
            if isinstance(widget, _Progress) and widget.isVisible() and reached.is_set():
                progress.append(widget.label.text())
                widget.reject()
                released.set()
                break

    def wait_for_disks(prepare):
        result = prepare_disks(None, prepare)
        if outcome == 'disk-replaced':
            path.write_bytes(b'other disk')
        if outcome == 'core-replaced':
            (tmp_path/'fake-cores'/'genesis_plus_gx_libretro.so').write_bytes(b'other')
        return result

    monkeypatch.setattr(_Bundle, 'deliver', deliver)
    timer = QTimer()
    timer.timeout.connect(interrupt)
    if outcome == 'cancel':
        timer.start(50)
    try:
        profile, calls = launch(game, games, wait_for_disks=wait_for_disks)
    finally:
        timer.stop()
        app.processEvents()
    assert reached.is_set()
    assert not list(cache_home().rglob('*.partial'))
    assert not any(isinstance(w, _Progress) and w.isVisible() for w in app.topLevelWidgets())
    if outcome == 'ok':
        assert Path(profile.rom).read_bytes() == b'compressed game image'
    else:
        assert profile is None
        calls['played'].assert_not_called()
        if outcome == 'cancel':
            assert progress and 'cancelled' in calls['status'].call_args.args[0]
        if outcome == 'error':
            assert 'read failure' in calls['status'].call_args.args[0]
        if outcome in {'cancel', 'error'}:
            assert not list(cache_home().rglob('*.chd'))


def test_separate_disks_request_one_title_cover_with_no_disk_suffix(games):
    from services.artwork.catalog import Target
    from services.artwork.service import ArtworkService
    make(games, 'PS1/Welcome Home (USA) (Disc 1).chd', 'PS1/Welcome Home (USA) (Disc 2).chd')
    title, = scan(games)
    target = Target.from_game(title)
    assert target.title == 'Welcome Home' and target.stem == 'Welcome Home (USA)'
    assert target.region == 'North America'
    cover, = make(games.parent, 'pictures/PS1/Welcome Home (USA).png')
    assert ArtworkService(games.parent / 'pictures').get_artwork(title) == str(cover)
