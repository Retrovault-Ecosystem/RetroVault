"""Import dependency checks use fake games and user folders, never the real players."""
import os
from pathlib import Path

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtWidgets import QApplication
from config import ConfigWriter
from controllers.library_controller import LibraryController
from services.library.discovery import DiscoveryControl
from services.library.import_files import cue_tracks, ImportFileChecks, _arcade_index
from services.library.models import Game
from services.library.rom_tags import describe_rom
from ui.library.widgets.import_versions import ImportVersions, _RequiredFiles


@pytest.fixture
def library(tmp_path, monkeypatch):
    for env in ('XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME'):
        monkeypatch.setenv(env, str(tmp_path / env))
    root = tmp_path / 'Games'
    root.mkdir()
    ConfigWriter().update({'library': {'sources': []}, 'other': {'keep': True}})
    return root


def _review(folder, select=None):
    controller = LibraryController(load_on_start=False)
    reviews = []

    def choose(batch):
        reviews.append(batch)
        return frozenset(i for i, r in enumerate(batch.rows) if select(r)) if select else frozenset(
            i for i, r in enumerate(batch.rows) if r.checked)
    prepared = controller.prepare_discovery(controller.discovery_request('import', str(folder)),
                                             DiscoveryControl(choose_import=choose))
    return controller, prepared, reviews


@pytest.mark.parametrize('raw,expected', [
    (b'REM FILE "ignore" BINARY\nFiLE "Song One.BIN" BINARY\n  FILE song2.wav WAVE\n'
     b'FILE "Song One.BIN" BINARY', ('Song One.BIN', 'song2.wav')),
    ('FILE "Saison été.bin" BINARY'.encode('utf-16'), ('Saison été.bin',)),
    (b'\xef\xbb\xbfFILE "game.bin" BINARY', ('game.bin',)),
])
def test_cue_names(raw, expected):
    assert cue_tracks(raw) == expected


def test_cue_inspection_is_read_only_and_individual(library):
    folder = library / 'Sega CD'
    folder.mkdir()
    cue = folder / 'Orbit (USA).cue'
    cue.write_text('FILE "First Track.bin" BINARY\nFILE "Track2.WAV" WAVE')
    track = folder / 'First Track.bin'
    track.write_bytes(b'placeholder')
    before = {p:p.read_bytes() for p in folder.iterdir()}
    controller, prepared, (review,) = _review(library)
    rows = {row.relative:row for row in review.rows}
    main = rows['Sega CD/' + cue.name]
    assert {f.name for f in main.files} == {'First Track.bin', 'Track2.WAV', 'bios_CD_U.bin'}
    assert main.files[0].name == 'Track2.WAV' and main.files[0].status == 'Missing'
    assert any(f.status == 'Found' and f.name == track.name for f in main.files)
    if 'Sega CD/' + track.name in rows:
        assert not rows['Sega CD/' + track.name].checked
    controller.publish_discovery(prepared)
    assert [Path(g.rom) for g in LibraryController().get_games()] == [cue]
    assert before == {p:p.read_bytes() for p in folder.iterdir()}


def test_no_external_paths_or_links(library):
    forbidden = library.parent / 'outside.bin'
    forbidden.write_bytes(b'not part of the set')
    folder = library / 'PS1'
    folder.mkdir()
    (folder / 'linked.wav').symlink_to(forbidden)
    (folder / 'Game (Japan).cue').write_text(
        f'FILE "{forbidden}" BINARY\nFILE "../../outside.bin" BINARY\nFILE "linked.wav" WAVE')
    _, _, (review,) = _review(library)
    row, = review.rows
    assert len(row.files) == 4
    assert 'scph5500.bin' in {f.name for f in row.files}
    assert all(f.status == 'Check' for f in row.files)


@pytest.mark.parametrize('raw', [b'', b'FILE "missing name" \n', b'FILE x.wav WAVE\0', b'1' * 262145])
def test_bad_cue_does_not_hide_the_game(library, raw):
    (library / 'Game.cue').write_bytes(raw)
    _, prepared, (review,) = _review(library)
    assert review.rows[0].files[0].status == 'Check'
    assert len(prepared.physical) == 1


@pytest.mark.parametrize('system,region,names', [
    ('PS1', 'Europe', {'scph5502.bin'}), ('PSX', 'USA', {'scph5501.bin'}),
    ('PlayStation', 'World', {'scph5500.bin', 'scph5501.bin', 'scph5502.bin'}),
    ('Sega Saturn', 'Japan', {'sega_101.bin'}), ('Saturn', 'Europe', {'mpr-17933.bin'}),
    ('PC Engine CD', 'Japan', {'syscard3.pce'}),
    ('Sega CD', 'USA', {'bios_CD_U.bin'}), ('Mega-CD', 'Europe', {'bios_CD_E.bin'}),
    ('Sega CD', 'Japan', {'bios_CD_J.bin'}),
])
def test_disc_region(system, region, names, library):
    folder = library / system
    folder.mkdir()
    (folder / f'Example ({region}).chd').write_bytes(b'placeholder')
    _, _, (review,) = _review(library)
    assert {f.name for f in review.rows[0].files} == names


def test_no_cd_bios_for_ordinary_cartridges(library):
    for name in ['Game.gen', 'Title.nes', 'Racing.sfc', 'Play.gba', 'Sample.sms']:
        (library / name).write_bytes(b'test')
    _, prepared, reviews = _review(library)
    assert not reviews and len(prepared.physical) == 5


def test_bios_trigger_even_without_version_tag(library):
    folder = library / 'Sega Saturn'
    folder.mkdir()
    (folder / 'Game.chd').write_bytes(b'x')
    _, _, (review,) = _review(library)
    files = review.rows[0].files
    assert {f.name for f in files} == {'sega_101.bin', 'mpr-17933.bin'}
    assert all('only the file' in f.note for f in files)


def test_arcade_reference_and_shared_files(library):
    data = _arcade_index()
    assert len(data) == 27300
    assert data['mslug']['bios'] == data['kof98h']['bios'] == 'neogeo'
    assert data['kof98h']['parent'] == 'kof98'
    assert data['kinst']['discs'] == ['kinst']
    assert data['sfa3']['devices'] == ['qsound_hle']
    for name in ['kof98h.zip', 'kof98.zip', 'neogeo.zip', 'kinst.zip', 'ordinary.zip']:
        (library / name).write_bytes(b'game')
    _, _, (review,) = _review(library)
    rows = {row.relative:row for row in review.rows}
    assert not rows['ordinary.zip'].files
    assert rows['kinst.zip'].files[0].name == 'kinst/kinst.chd'
    assert all(f.status == 'Found' for f in rows['kof98h.zip'].files)
    assert {f.name for f in rows['kof98h.zip'].files} == {'kof98.zip', 'neogeo.zip'}
    if 'neogeo.zip' in rows:
        assert not rows['neogeo.zip'].checked


def test_qsound_complete_match_suppresses_only_mame_device_and_respects_existing_files(
        library, monkeypatch):
    import hashlib
    import json
    from zipfile import ZipFile
    from zlib import crc32
    from services.library.import_files import _arcade_data, arcade_core
    from services.library.scanner import RomScanner
    from types import SimpleNamespace

    cart = library / '1944.zip'
    with ZipFile(cart, 'w') as archive:
        archive.writestr('a.rom', b'demo')
    signatures = _arcade_data()['fbneo_qsound']
    assert '1944' in signatures and 'willow' not in signatures
    data = json.dumps([['a.rom', 4, crc32(b'demo')]], separators=(',', ':')).encode()
    monkeypatch.setitem(signatures, '1944', hashlib.sha256(data).hexdigest())
    scanner = RomScanner()
    game = scanner.game_for_file(SimpleNamespace(name='arcade'), str(cart), None, False)
    assert game.core == 'fbneo_libretro.so'
    checks = ImportFileChecks({}, None, DiscoveryControl())
    def needs(core):
        return checks.for_game(game, '', (), game.platform, game.rvdb_platform_id, core, describe_rom(game.rom))
    assert not needs(game.core)
    assert [f.name for f in needs('mame_libretro.so')] == ['qsound_hle.zip']
    assert arcade_core(cart, '/explicit/mame_libretro.so') == '/explicit/mame_libretro.so'
    (library / 'qsound_hle.zip').write_bytes(b'existing')
    assert arcade_core(cart, game.core) == 'mame_libretro.so'


@pytest.mark.parametrize('defect', ['absent', 'badzip', 'missing', 'renamed', 'wrong-crc', 'extra',
                                    'duplicate', 'symlink', 'encrypted', 'bad-index', 'linked-set'])
def test_qsound_route_refuses_ambiguous_or_incomplete_sets(library, monkeypatch, defect):
    from io import BytesIO
    from zipfile import ZipFile, ZipInfo
    from zlib import crc32
    from scripts.build_arcade_requirements import qsound_index
    from services.library.import_files import _arcade_data, arcade_core, fbneo_qsound_set

    game = library / '1944.zip'
    crc = crc32(b'demo')
    xml = (f'<datafile><game name="1944" sourcefile="capcom/d_cps2.cpp">'
           f'<rom name="a.bin" size="4" crc="{crc:08x}"/>'
           f'<rom name="b.bin" size="4" crc="{crc:08x}" merge="b.bin"/></game></datafile>')
    reference = qsound_index(BytesIO(xml.encode()), _arcade_index())
    monkeypatch.setitem(_arcade_data()['fbneo_qsound'], '1944', reference['1944'])
    if defect == 'badzip':
        game.write_bytes(b'not a ZIP')
    elif defect != 'absent':
        with ZipFile(game, 'w') as archive:
            item = ZipInfo('other.bin' if defect == 'renamed' else 'a.bin')
            if defect == 'symlink':
                item.external_attr = 0o120777 << 16
            archive.writestr(item, b'fake' if defect == 'wrong-crc' else b'demo')
            if defect != 'missing':
                archive.writestr('b.bin', b'demo')
            if defect == 'extra':
                archive.writestr('extra.bin', b'demo')
            if defect == 'duplicate':
                archive.writestr('A.BIN', b'demo')
        if defect == 'bad-index':
            game.write_bytes(game.read_bytes() + b'suffix')
        if defect == 'linked-set':
            target = game.rename(library / 'actual.zip')
            game.symlink_to(target)
        if defect == 'encrypted':
            raw = bytearray(game.read_bytes())
            raw[raw.index(b'PK\x01\x02')+8] |= 1
            game.write_bytes(raw)
    assert not fbneo_qsound_set(game)
    assert arcade_core(game, 'fbneo_libretro.so') == 'mame_libretro.so'


def test_only_required_info_entries_and_actual_active_folder(library):
    folder = library.parent / 'system files'
    folder.mkdir()
    config = library.parent / 'retroarch.cfg'
    config.write_text(f'system_directory = "{folder}"\nlibretro_info_path = "{folder}"\n')
    (folder / 'machine_libretro.info').write_text(
        'firmware0_path = "path/test.bin"\nfirmware0_opt = "false"\n'
        'firmware1_path = "optional.rom"\nfirmware1_opt = "true"\n'
        'firmware2_path = "../not-a-file"\nfirmware2_opt = "false"\n'
        'firmware3_path = "maybe.bin"\nfirmware4_opt = "false"\nfirmware4_path = "needed.rom"')
    (folder / 'path').mkdir()
    (folder / 'path/test.bin').write_bytes(b'present')
    cfg = {'retroarch':{'primary_config':str(config), 'executable':'/usr/bin/true'}}
    game = Game('Disk', 'System', 0, '', 'machine_libretro.so', str(library / 'Disk.rom'))
    scan = ImportFileChecks(cfg, None, DiscoveryControl())
    needs = scan.for_game(game, '', (), game.platform, '', game.core, describe_rom(game.rom))
    assert [(x.name, x.status) for x in needs] == [('needed.rom', 'Missing'), ('path/test.bin', 'Found')]
    assert all(item.location == str(folder) for item in needs)


def test_direct_route_does_not_claim_host_firmware(library):
    from services.emulators.models import LYNX
    cfg = {'emulation':{'libretro_core_choices':{LYNX:'gearlynx'}}}
    game = Game('Game','Atari Lynx',0,'','handy_libretro.so',str(library / 'Game.lnx'))
    scan = ImportFileChecks(cfg, None, DiscoveryControl())
    need, = scan.for_game(game, '', (), game.platform, LYNX, game.core, describe_rom(game.rom))
    assert need.name == 'lynxboot.img' and need.status == 'Check' and 'isolated' in need.location


def test_required_files_dialog_search_filter_details_and_cancel(library):
    app = QApplication.instance() or QApplication([])
    (library / 'kinst.zip').write_bytes(b'x')
    (library / 'mslug.zip').write_bytes(b'x')
    (library / 'Other.nes').write_bytes(b'x')
    _, _, (review,) = _review(library)
    dlg = ImportVersions(review)
    dlg.open()
    app.processEvents()
    try:
        assert dlg.model.columnCount() == 7 and dlg.attention
        dlg.attention.click()
        assert dlg.model.rowCount() == 2
        dlg.search.setText('neogeo.zip')
        assert dlg.model.rowCount() == 1
        assert 'neogeo.zip' in dlg.model.index(0,6).data()
        dlg.files_button.click()
        app.processEvents()
        child = dlg.findChild(_RequiredFiles)
        assert child and child.isVisible()
        assert 'neogeo.zip' in child.details.toPlainText()
        child.close()
        dlg.clear.click()
        assert dlg.model.rowCount() == 3
    finally:
        dlg.reject()
        app.processEvents()
