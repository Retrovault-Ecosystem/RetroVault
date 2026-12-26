"""Discovery never turns a shared extension into authority to run a core."""
from pathlib import Path
from unittest.mock import Mock
from zlib import crc32

import pytest

from services.emulators import managed_archive as archive
from services.emulators.models import GENESIS, LYNX, MASTER_SYSTEM, SG1000
from services.library.archive_scan_cache import ArchiveScanCache
from services.library.rvdb_resolver import RVDBLibraryResolver
from services.library.scanner import RomScanner
from services.library.source_manager import LibrarySource
from services.libretro_runtime.cartridge_formats import check_cartridge
from services.libretro_runtime.desktop_catalog import entry, selected_template, template_for
from services.libretro_runtime.desktop_link import Cartridge, CoreStatus


@pytest.fixture(scope="module")
def resolver():
    return RVDBLibraryResolver.from_bundle(Path("data/rvdb/rvdb.bundle.json"))


def library(tmp_path, resolver, *, cache=None):
    cfg = LibrarySource(id='cartridges', name='Cartridges', path=str(tmp_path), enabled=True, type='local')
    scanner = RomScanner(resolver, cache or ArchiveScanCache(tmp_path/'scan.json'))
    return {Path(g.rom).name: g for g in scanner.scan(cfg)}


def raw_console():
    image = bytearray(32768)
    image[0x100:0x110] = b'SEGA MEGA DRIVE '
    image[4:8] = (512).to_bytes(4, 'big')
    image[0x1a4:0x1a8] = (len(image)-1).to_bytes(4, 'big')
    return bytes(image)


@pytest.mark.parametrize("banks", (1, 2, 4, 16, 24))
def test_snes_copier_prefix_only_removed_from_alternate_cartridge_buffer(banks):
    from services.emulators.models import SNES
    from services.libretro_runtime.core import _cartridge_buffer
    from services.libretro_runtime.core_profiles import profile_for_route

    prefix = (banks * 4).to_bytes(2, 'little') + b'\0' * 6 + bytes.fromhex('aabb04') + b'\0' * 501
    cartridge = bytes(range(256)) * (128 * banks)
    original = prefix + cartridge
    # The staging reader can keep a larger allocation than the file size.
    padded = bytearray(original.ljust(65536, b'\0'))
    alt = profile_for_route(SNES + '@bsnes2014_accuracy')
    payload, size = _cartridge_buffer(alt, padded, len(original))
    assert payload == cartridge.ljust(65536, b'\0') and size == len(cartridge)
    assert padded == original.ljust(65536, b'\0')
    for system in (SNES, GENESIS, LYNX):
        raw, supplied = _cartridge_buffer(profile_for_route(system), padded, len(original))
        assert raw is padded and supplied == len(original)
    for other in (cartridge, original[:-1], original + b'x', prefix):
        plain, size = _cartridge_buffer(alt, other, len(other))
        assert plain is other and size == len(other)


def test_snes_standard_lorom_save_memory_is_explicit():
    from services.libretro_runtime.core_profiles import standard_lorom_save_size
    image = bytearray(32768)
    base = 0x7fc0
    image[base+21:base+25] = bytes((0x20, 2, 5, 3))
    image[base+61] = 0x80
    for header in (b'', bytes(512)):
        cart = header + image
        assert standard_lorom_save_size(cart, len(cart)) == 8192
    for index, value in [(21, 0x21), (22, 0x15), (22, 0), (23, 6),
                         (24, 0), (24, 8), (61, 0)]:
        invalid = bytearray(image)
        invalid[base+index] = value
        with pytest.raises(ValueError, match="Snes9x"):
            standard_lorom_save_size(invalid, len(invalid))
    for bad_size in (0, 1, 32767, 65536):
        with pytest.raises(ValueError, match="Snes9x"):
            standard_lorom_save_size(image, bad_size)
    image[base+22] = image[base+24] = 0
    assert standard_lorom_save_size(image, len(image)) == 0


@pytest.mark.parametrize('core', ['mednafen_lynx', 'holani', 'gearlynx'])
def test_lynx_alternatives_require_a_self_contained_program(core):
    route = LYNX + '@' + core
    commercial_layout = b'LYNX' + bytes((0, 1, 0, 0, 1, 0)) + bytes(54 + 65536)
    cartridge = Cartridge('a' * 64, '.lnx', commercial_layout)
    assert selected_template(LYNX, entry(LYNX), cartridge)
    with pytest.raises(ValueError, match='BS93'):
        selected_template(route, entry(route), cartridge)
    data = bytes((0, 0, 0x20, 10, 0, 16)) + b'BS93' + bytes(6)
    assert selected_template(route, entry(route), Cartridge('b' * 64, '.lnx', data))
    for bad in (data[:-1], data[:2] + b'\x00\x03' + data[4:], data[:2] + b'\xff\xff' + data[4:]):
        reason = 'fits in Lynx RAM' if core in ('holani', 'gearlynx') and bad[2:4] == b'\xff\xff' else 'load address'
        with pytest.raises(ValueError, match=reason):
            selected_template(route, entry(route), Cartridge('b' * 64, '.lnx', bad))


@pytest.mark.parametrize('core', ['holani', 'gearlynx'])
def test_homebrew_only_cores_refuse_register_overlap_and_ambiguous_lynx_headers(core):
    route = LYNX + '@' + core
    end_of_ram = bytes((0, 0, 0xfb, 0xfa, 0, 16)) + b'BS93' + bytes(6)
    build = entry(route)
    assert selected_template(route, build, Cartridge('a' * 64, '.lnx', end_of_ram))
    for bad in (b'LYNX'+end_of_ram[4:], end_of_ram[:3]+b'\xfb'+end_of_ram[4:]):
        with pytest.raises(ValueError, match=core.capitalize()):
            selected_template(route, build, Cartridge('a' * 64, '.lnx', bad))


@pytest.mark.parametrize('length', [8192, 16384, 32768, 65536, 4194304])
def test_emux_admits_only_headered_master_system_cartridges(length):
    key = MASTER_SYSTEM + '@emux_sms'
    cart = bytearray(length)
    location = min(32768, length) - 16
    cart[location:location + 8] = b'TMR SEGA'
    for region in (0x30, 0x40):
        cart[location + 15] = region
        assert selected_template(key, entry(key), Cartridge('a' * 64, '.sms', bytes(cart)))
    cart[location + 15] = 0x60  # Game Gear, using the same header signature
    for bad in (bytes(cart), bytes(length), bytes(cart[:-1]), b''):
        with pytest.raises(ValueError):
            selected_template(key, entry(key), Cartridge('b' * 64, '.sms', bad))
    cart[location + 15] = 0x40
    with pytest.raises(ValueError):
        selected_template(key, entry(key), Cartridge('c' * 64, '.sms', bytes(cart) + bytes(512)))


@pytest.mark.parametrize('banks', (1, 2))
@pytest.mark.parametrize('core', ('emux_nes', 'fixnes'))
def test_limited_nes_cores_keep_nrom_geometry_and_mapper_strict(banks, core):
    key = 'platform.nintendo.nes@' + core

    def admit(image):
        return selected_template(key, entry(key), Cartridge('a' * 64, '.nes', bytes(image)))

    game = b'NES\x1a' + bytes([banks, 1, 3, 0, 1]) + bytes(7 + banks * 16384 + 8192)
    assert admit(game)
    for offset, value in [(3, 0), (4, 0), (5, 2), (6, 4), (6, 0x10), (7, 8), (8, 2), (15, 1)]:
        invalid = bytearray(game)
        invalid[offset] = value
        with pytest.raises(ValueError, match='NROM'):
            admit(invalid)
    for invalid in (game[0:14], game[:-1], game + b'x'):
        with pytest.raises(ValueError, match='NROM'):
            admit(invalid)


def test_emux_chip8_requires_the_program_to_fit_at_0x200():
    key = 'libretro.virtual.consoles.chip.8@emux_chip8'
    for length in (3584, 2):
        assert selected_template(key, entry(key), Cartridge('b' * 64, '.ch8', b'\x12\x00' + bytes(length - 2)))
    for length in (3585, 1):
        with pytest.raises(ValueError, match='3584'):
            selected_template(key, entry(key), Cartridge('c' * 64, '.ch8', bytes(length)))


@pytest.mark.parametrize('size_code', [0, 1, 2, 3, 4])
@pytest.mark.parametrize('core', ['emux_gb', 'fixgb'])
def test_mbc1_geometry_and_rejects_color_only_games(size_code, core):
    key = 'platform.nintendo.game.boy@' + core
    game = bytearray(32768 << size_code)
    game[0x147:0x14a] = bytes([3, size_code, 2])

    def admit(image):
        return selected_template(key, entry(key), Cartridge('a' * 64, '.gb', bytes(image)))

    assert admit(game)
    for offset, value in [(0x143, 0xc0), (0x147, 0), (0x147, 2), (0x148, 5),
                          (0x149, 0), (0x149, 3)]:
        invalid = game.copy()
        invalid[offset] = value
        with pytest.raises(ValueError, match='MBC1'):
            admit(invalid)
    for invalid in (game[:0x100], game[:-1], game + b'x'):
        with pytest.raises(ValueError, match='MBC1'):
            admit(invalid)


def test_fixgb_color_requires_color_header_and_one_battery_bank():
    key = 'platform.nintendo.game.boy.color@fixgb'
    game = bytearray(32768)
    game[0x147:0x14a] = bytes([3, 0, 2])

    def admit():
        return selected_template(key, entry(key), Cartridge('a' * 64, '.gbc', bytes(game)))

    with pytest.raises(ValueError, match='MBC1'):
        admit()
    for color_flag in (0x80, 0xc0):
        game[0x143] = color_flag
        assert admit()
    game[0x149] = 3
    with pytest.raises(ValueError, match='MBC1'):
        admit()


def test_sg_keeps_the_sc3000_distinct_and_preserves_retroarch(tmp_path, resolver):
    for name in ['SG-1000', 'Sega SG 1000', 'SC-3000', 'Other']:
        p = tmp_path / name
        p.mkdir()
        (p/(name+'.sg')).write_bytes(bytes(32768))
    games = library(tmp_path, resolver)
    for name in ['SG-1000.sg', 'Sega SG 1000.sg']:
        assert games[name].rvdb_platform_id == SG1000
        assert games[name].core == 'genesis_plus_gx_libretro.so'
    for name in ['SC-3000.sg', 'Other.sg']:
        assert not games[name].rvdb_platform_id and not games[name].core
    assert entry(SG1000).artifact.filename == 'gearsystem_libretro.so'


def test_only_positive_cartridge_header_identifies_a_bin(tmp_path, resolver):
    (tmp_path/'Game.BIN').write_bytes(raw_console())
    (tmp_path/'Blank.bin').write_bytes(bytes(32768))
    (tmp_path/'Link.bin').symlink_to(tmp_path/'Game.BIN')
    sub = tmp_path/'disc'
    sub.mkdir()
    (sub/'Track.bin').write_bytes(raw_console())
    (sub/'Other.bin').write_bytes(raw_console())
    (sub/'Track.CUE').write_text('FILE "Track.bin" BINARY')
    games = library(tmp_path, resolver)
    assert games['Game.BIN'].rvdb_platform_id == GENESIS
    for name in ['Blank.bin', 'Link.bin', 'Other.bin']:
        assert not games[name].rvdb_platform_id
    assert 'Track.bin' not in games
    assert games['Track.CUE'].rvdb_platform_id != GENESIS
    assert sub/'Track.bin' in dict(games['Track.CUE'].media_set.stamps)


@pytest.mark.parametrize('offset,data', [(256, b'SEGA 32X '), (4, b'\x00\x00\x02\x01'),
                                         (420, b'\xff\xff\xff\xff'), (416, b'\x01')])
def test_managed_admission_repeats_bin_checks_on_current_bytes(offset, data):
    status = CoreStatus(GENESIS, 'ready', entry(GENESIS))
    image = bytearray(raw_console())
    template_for(status, Cartridge('a'*64, '.bin', bytes(image)))
    image[offset:offset+len(data)] = data
    with pytest.raises(ValueError, match='Genesis cartridge header'):
        template_for(status, Cartridge('a'*64, '.bin', bytes(image)))


def cartridge(data):
    prefix = bytes((len(data) // 16384, 3)) + bytes(6) + b'\xaa\xbb\x06' + bytes(501)
    banks = [data[i:i + 16384] for i in range(0, len(data), 16384)]
    return prefix + b''.join(bank[1::2] + bank[::2] for bank in banks)


def test_single_interleaved_genesis_cart_and_archive(tmp_path, monkeypatch, resolver):
    from services.libretro_runtime.core_profiles import profile_for_route

    data = cartridge(raw_console())
    check_cartridge('.smd', data)
    (tmp_path/'Game.SMD').write_bytes(data)
    (tmp_path/'Packed.7z').write_bytes(b'archive')
    monkeypatch.setattr('services.retroarch.archive_runtime.ArchiveRuntime.preferred_member',
                        lambda self, path: 'Set/Game.SMD')
    games = library(tmp_path, resolver)
    assert set(games) == {'Game.SMD', 'Packed.7z'}
    assert all(g.rvdb_platform_id == GENESIS for g in games.values())
    for suffix in ('', '@blastem', '@picodrive', '@genesis_plus_gx_wide'):
        assert '.smd' in profile_for_route(GENESIS + suffix).content_suffixes
    assert '.smd' not in profile_for_route(GENESIS + '@clownmdemu').content_suffixes


def test_smd_rejects_split_malformed_and_wrong_platform():
    image = cartridge(raw_console())
    for index in (0, 1, 2, 8, 10, 512 + 3, 512 + 8192 + 128):
        broken = bytearray(image)
        broken[index] ^= 1
        with pytest.raises(ValueError):
            check_cartridge('.smd', bytes(broken))
    for bad in (image[:-1], image[:-16384], image[512:],
                cartridge(raw_console().replace(b'SEGA MEGA DRIVE ', b'SEGA 32X        '))):
        with pytest.raises(ValueError):
            check_cartridge('.smd', bad)


def test_jgenesis_only_admits_standard_mmc1_for_nes():
    from services.emulators.models import NES
    from services.libretro_runtime.desktop_catalog import selected_template

    route = NES + '@jgenesis'
    def admit(data):
        return selected_template(route, entry(route), Cartridge('a'*64, '.nes', data))

    header = b'NES\x1a\x02\x01\x12\x00\x01' + bytes(7)
    body = bytes(32768 + 8192)
    admit(header + body)
    for offset, bad in [(0, 0), (4, 3), (5, 0), (6, 2), (6, 0x16), (6, 0x32),
                        (7, 8), (7, 0x80), (8, 2), (9, 1), (15, 1)]:
        image = bytearray(header + body)
        image[offset] = bad
        with pytest.raises(ValueError, match='MMC1'):
            admit(bytes(image))
    for bad in (header[:11], header + body[1:], header + body + b'x'):
        with pytest.raises(ValueError, match='MMC1'):
            admit(bad)
    # The original primary route retains access to the battery NROM board.
    original = CoreStatus(NES, 'ready', entry(NES))
    template_for(original, Cartridge('a'*64, '.nes', header[:6] + b'\x02' + header[7:] + body))


def test_no_bin_track_in_disc_archive():
    def item(name, data=b'xyz'):
        return (f'Path = {name}\nSize = {len(data)}\nCRC = {crc32(data):08X}\n'
                'Attributes = A\nEncrypted = -\n\n').encode()
    data = item('Set/track.BIN', raw_console()) + item('Set/track.CUE')
    with pytest.raises(ValueError):
        archive._entries(data, {'.bin'})
    assert list(archive._entries(data+item('Cart.md'), {'.bin', '.md'})) == ['Cart.md']


def test_bin_archive_hint_expires_on_replacement(tmp_path, monkeypatch, resolver):
    source = tmp_path/'Game.7z'
    source.write_bytes(b'one')
    cache = ArchiveScanCache(tmp_path/'cache')
    pinned = Mock(side_effect=[True, False])
    monkeypatch.setattr(archive, 'genesis_bin_member', pinned)
    monkeypatch.setattr('services.retroarch.archive_runtime.ArchiveRuntime.preferred_member',
                        lambda self, path: 'Image.bin')
    for _ in range(2):
        assert library(tmp_path, resolver, cache=cache)['Game.7z'].rvdb_platform_id == GENESIS
    assert pinned.call_count == 1
    source.write_bytes(b'next')
    assert not library(tmp_path, resolver, cache=cache)['Game.7z'].rvdb_platform_id
    assert pinned.call_count == 2


@pytest.mark.parametrize('suffix', ['.unf', '.unif'])
def test_invalid_unif(suffix):
    with pytest.raises(ValueError):
        check_cartridge(suffix, b'0'*1024)
    check_cartridge(suffix, b'UNIF'+bytes(1024))

def test_primary_and_alternate_never_exchange_binary_or_unapproved_suffix():
    from services.libretro_runtime.desktop_catalog import selected_template

    other = GENESIS + '@picodrive'
    candidate = Cartridge('a' * 64, '.md', bytes(1024))
    assert selected_template(other, entry(other), candidate).request.profile.core_id == 'picodrive'
    with pytest.raises(ValueError):
        selected_template(other, entry(GENESIS), candidate)
    with pytest.raises(ValueError):
        selected_template(GENESIS, entry(other), candidate)
    with pytest.raises(ValueError):
        selected_template(other, entry(other), Cartridge('a'*64, '.cue', b'track'))


@pytest.mark.parametrize('suffix, size', [
    ('.nds', 512), ('.car', 8208), ('.gtr', 8192), ('.gtr', 1 << 21), ('.cpr', 1024),
    ('.min', 16384), ('.myv', 4096), ('.jag', 131072), ('.j64', 131072), ('.hex', 32),
    ('.uze', 514), ('.ngp', 65536), ('.ngc', 65536), ('.ngpc', 65536), ('.npc', 65536),
    ('.lnx', 1024), ('.a52', 8192 + 16), ('.sg', 1 << 21), ('.sv', 32768),
    ('.sc8', 65025), ('.wasm', 1024), ('.32x', 1024),
])
def test_invalid_or_oversize_images_rejected_before_loading(suffix, size):
    with pytest.raises(ValueError):
        check_cartridge(suffix, bytes(size))


def _ds(data):
    # Independent header CRC for a synthetic, non-executable layout.
    crc = 65535
    for byte in data[:350]:
        for k in range(8):
            bit = (crc ^ (byte >> k)) & 1
            crc = (crc >> 1) ^ (0xa001 * bit)
    data[350:352] = crc.to_bytes(2, 'little')
    return bytes(data)


def test_ds_requires_two_complete_programs_fitting_the_right_memory():
    import struct

    image = bytearray(16384)
    struct.pack_into('<4I', image, 32, 512, 0x02000000, 0x02000000, 128)
    struct.pack_into('<4I', image, 48, 640, 0x03800001, 0x03800000, 64)
    check_cartridge('.nds', _ds(image))
    for offset, value in [
        (0x12, 2), (32, 256), (36, 0x02000080), (40, 0x03800000), (44, 43),
        (48, 636), (52, 0x03800040), (56, 0x0380ffff), (60, 16384),
    ]:
        corrupt = image.copy()
        struct.pack_into('<I', corrupt, offset, value)
        with pytest.raises(ValueError):
            check_cartridge('.nds', _ds(corrupt))
    image[14] ^= 1
    with pytest.raises(ValueError, match='checksum'):
        check_cartridge('.nds', bytes(image))


def test_flash_and_battery_boards_are_not_interchangeable():
    cartridge = bytearray(2**21)
    cartridge[-4:-2] = b'\x00\xc0'
    with pytest.raises(ValueError):
        check_cartridge('.gtr', cartridge)
    cartridge[-16:-12] = b'SAVE'
    check_cartridge('.gtr', cartridge)
    for size in (8192, 32768):
        check_cartridge('.gtr', cartridge[-size:])
    cartridge[-4:-2] = b'\xff\xbf'
    with pytest.raises(ValueError):
        check_cartridge('.gtr', cartridge)


def test_neogeo_pocket_color_marker_and_bank_validation():
    data = bytearray(65536)
    data[28:31] = b'\x40\x00\x20'
    check_cartridge('.ngp', data)
    with pytest.raises(ValueError):
        check_cartridge('.ngc', data)
    data[35] = 16
    for suffix in ('.ngc', '.ngpc', '.npc'):
        check_cartridge(suffix, data)
    with pytest.raises(ValueError):
        check_cartridge('.ngp', data)
    data[30] = 0x40
    with pytest.raises(ValueError):
        check_cartridge('.ngc', data)


def test_32x_program_cannot_overrun_sh2_ram_or_cartridge():
    from struct import pack_into

    data = bytearray(4096)
    data[256:260] = b'SEGA'
    pack_into('>III', data, 0x3d4, 0x400, 0x3f400, 3072)
    check_cartridge('.32x', data)
    for index, value in [(0, 0x404), (1, 0x3f404), (2, 0), (2, 3)]:
        invalid = data.copy()
        pack_into('>I', invalid, 0x3d4+index*4, value)
        with pytest.raises(ValueError):
            check_cartridge('.32x', invalid)


def test_arduboy_intel_hex_requires_one_contiguous_flash_image():
    first = b':020000000000FE\r\n'
    eof = b':00000001FF\n'
    check_cartridge('.hex', first + eof)
    check_cartridge('.hex', b':020000040000FA\n' + first + eof)
    for bad in (first, first+first+eof, eof, first+eof+first, first.replace(b'FE', b'F0')+eof,
                first+b':020003000000FB\n'+eof):
        with pytest.raises(ValueError):
            check_cartridge('.hex', bad)


def test_wasm_game_requires_bounded_env_memory_and_update_export():
    def section(ident, block):
        return bytes((ident, len(block))) + block

    header = b'\0asm\1\0\0\0'
    imports = section(2, b'\1\3env\6memory\2\1\1\1')
    update = section(7, b'\1\6update\0\0')
    code = section(10, b'\1\2\0\x0b')
    head = header + section(1, b'\1\x60\0\0')
    valid = head + imports + section(3, b'\1\0') + update + code
    check_cartridge('.wasm', valid)
    micro = valid.replace(imports, imports[:-2]+b'\4\4').replace(update, section(7, b'\1\3upd\0\0'))
    check_cartridge('.uw8', micro)
    with pytest.raises(ValueError):
        check_cartridge('.wasm', micro)
    for bad in (valid, micro.replace(b'\4\4', b'\1\4'), micro.replace(b'upd', b'run'),
                micro.replace(b'env', b'net'), micro[:-2], b'\1' + micro, micro + bytes(262144)):
        with pytest.raises(ValueError):
            check_cartridge('.uw8', bad)
    for bad in (valid[:-1], valid.replace(b'env', b'net'), valid.replace(b'update', b'ignore'),
                valid.replace(imports, imports[:-1]+b'\2'), valid + imports,
                header+section(0, imports+update+code), header+b'\x80'*6):
        with pytest.raises(ValueError):
            check_cartridge('.wasm', bad)


def test_ordered_cpr_banks_and_atari_checksum():
    banks = b'cb00\4\0\0\0data' + b'cb01\2\0\0\0ok'
    data = b'RIFF'+(4+len(banks)).to_bytes(4, 'little')+b'AMS!'+banks
    check_cartridge('.cpr', data)
    with pytest.raises(ValueError):
        check_cartridge('.cpr', data.replace(b'cb01', b'cb02'))
    payload = b'B'*8192
    data = b'CART\0\0\0\1'+sum(payload).to_bytes(4, 'big')+bytes(4)+payload
    check_cartridge('.car', data)
    for bad in (data[:-1]+b'A', data[:7]+b'\0'+data[8:], data[:-1]):
        with pytest.raises(ValueError):
            check_cartridge('.car', bad)


@pytest.mark.parametrize('extension,magic', (('.z64', '80371240'), ('.n64', '40123780'), ('.v64', '37804012')))
def test_n64_byte_order_and_private_cartridge_only(extension, magic):
    from services.emulators.models import N64
    from services.library.core_mapper import CoreMapper
    from services.libretro_runtime.core_profiles import core_profile_for

    assert CoreMapper().get_core(N64) == 'mupen64plus_next_libretro.so'
    assert core_profile_for(N64).core_id == 'parallel_n64'
    data = bytes.fromhex(magic) + bytes(60) + b'Homebrew' + bytes(4096)
    check_cartridge(extension, data)
    for bad in (data[:256], data[:-1], data[:64]+bytes(4096), b'PK00'+data[4:]):
        with pytest.raises(ValueError):
            check_cartridge(extension, bad)
    for other in {'.n64', '.v64', '.z64'} - {extension}:
        with pytest.raises(ValueError):
            check_cartridge(other, data)


@pytest.mark.parametrize('extension,system', [
    ('.nds', 'platform.nintendo.ds'), ('.n64', 'platform.nintendo.n64'),
    ('.v64', 'platform.nintendo.n64'), ('.z64', 'platform.nintendo.n64'),
])
def test_large_cartridges_stay_visible_for_other_players(tmp_path, resolver, extension, system):
    from services.libretro_runtime.models import Limits

    game = tmp_path / ('Large' + extension)
    with game.open('wb') as stream:
        stream.truncate(32 * 1024 * 1024)
    assert library(tmp_path, resolver)[game.name].rvdb_platform_id == system
    with pytest.raises(ValueError, match='size'):
        check_cartridge(extension, bytes(Limits().rom_bytes + 1))


def _snapshots():
    cpc = bytearray(256 + 65536)
    cpc[:8] = b'MV - SNA'
    cpc[16] = 1
    cpc[107] = 64
    speccy = bytearray(27 + 49152)
    speccy[23:25] = b'\x00\x80'
    return bytes(cpc), bytes(speccy)


def test_sna_routes_by_bytes_and_rejects_crossed_player(tmp_path, resolver):
    from services.emulators.models import CPC, ZX_SPECTRUM
    from services.library.core_mapper import SUPPLEMENTAL_ROUTES
    from services.libretro_runtime.desktop_catalog import selected_template

    assert '.sna' not in SUPPLEMENTAL_ROUTES
    a, b = _snapshots()
    (tmp_path/'A.sna').write_bytes(a)
    (tmp_path/'B.SNA').write_bytes(b)
    (tmp_path/'Short.sna').write_bytes(a[:256])
    (tmp_path/'Bad.sna').write_bytes(bytes(len(b)))
    games = library(tmp_path, resolver)
    assert set(games) == {'A.sna', 'B.SNA'}
    for name, target, forbidden, data in (('A.sna', CPC, ZX_SPECTRUM, a), ('B.SNA', ZX_SPECTRUM, CPC, b)):
        assert games[name].rvdb_platform_id == target
        candidate = Cartridge('d'*64, '.sna', data)
        assert selected_template(target, entry(target), candidate).request.platform_id == target
        with pytest.raises(ValueError):
            selected_template(forbidden, entry(forbidden), candidate)
    for index, value in ((16, 2), (37, 3), (90, 16), (107, 128)):
        corrupt = bytearray(a)
        corrupt[index] = value
        with pytest.raises(ValueError):
            selected_template(CPC, entry(CPC), Cartridge('a'*64, '.sna', bytes(corrupt)))


def test_snapshot_hint_follows_member_and_rejects_changes(tmp_path, resolver, monkeypatch):
    from services.emulators.models import CPC, ZX_SPECTRUM

    game = tmp_path/'Snapshot.7z'
    game.write_bytes(b'first')
    cache = ArchiveScanCache(tmp_path/'classification.json')
    monkeypatch.setattr('services.retroarch.archive_runtime.ArchiveRuntime.preferred_member',
                        lambda self, path: 'Game.sna')
    cpc, spectrum = _snapshots()

    def replacing(*args):
        game.write_bytes(b'changed during read')
        return cpc

    reader = Mock(side_effect=[cpc, spectrum, b'incomplete'])
    monkeypatch.setattr(archive, 'scan_member', reader)
    for _ in range(2):
        assert library(tmp_path, resolver, cache=cache)[game.name].rvdb_platform_id == CPC
    assert reader.call_count == 1
    game.write_bytes(b'replaced')
    assert library(tmp_path, resolver, cache=cache)[game.name].rvdb_platform_id == ZX_SPECTRUM
    cache.entries[str(game)]['cartridge_v1'] = GENESIS
    assert not library(tmp_path, resolver, cache=cache)
    monkeypatch.setattr(archive, 'scan_member', replacing)
    assert not library(tmp_path, resolver, cache=cache)


@pytest.mark.parametrize('name', [
    'certificate.crt', 'code.wasm', 'script.sc', 'code.p', 'firmware.hex', 'other.prg', 'setup.exe'])
def test_non_cartridges_stay_out_of_library_even_in_archives(tmp_path, resolver, monkeypatch, name):
    data = b'unrelated' * 32
    (tmp_path/name).write_bytes(data)
    (tmp_path/'Compressed.7z').write_bytes(b'archive')
    monkeypatch.setattr('services.retroarch.archive_runtime.ArchiveRuntime.preferred_member',
                        lambda self, source: name)
    monkeypatch.setattr(archive, 'scan_member', lambda *args: data)
    assert not library(tmp_path, resolver)


@pytest.mark.parametrize('suffix, data', [
    ('.mx1', b'AB\0\x40' + bytes(8192-4)),
    ('.mx2', b'AB\0\x80' + bytes(32768-4)),
    ('.crt', b'MOPS' + bytes(16384-4)),
    ('.sc', b'\xf3' + bytes(8191)),
    ('.vec', b'g GCE 2026\x80\xf8\x00\x00\x01'),
    ('.m5', bytes(16382) + b'\xb0\x00'),
    ('.p8', b'pico-8 cartridge //\nversion 34\n__lua__\nprint(1)\n'),
])
def test_new_cartridge_profiles_require_a_consistent_header(suffix, data):
    check_cartridge(suffix, data)
    for bad in (bytes(len(data)), data[:3], b''):
        with pytest.raises(ValueError):
            check_cartridge(suffix, bad)


def test_dos_requires_folder_and_raw_program_and_uses_constant_83_filename(tmp_path, resolver):
    from services.emulators.models import DOS
    raw = b'\xb8\x13\x00\xcd\x10' + (b'\x90' * 13) + b'\xcd\x20'
    for folder in ('DOS', 'MS-DOS'):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / (folder + ' long name.com')).write_bytes(raw)
    (tmp_path / 'mail.com').write_bytes(raw)
    for index, invalid in enumerate((b'0', b'MZ', b'#!', b'\x7fELF', b'PK\x03\x04', bytes(16))):
        data = invalid + raw if index else invalid
        (tmp_path / 'DOS' / f'wrong{index}.com').write_bytes(data)
        with pytest.raises(ValueError):
            check_cartridge('.com', data)
    found = library(tmp_path, resolver)
    assert set(found) == {'DOS long name.com', 'MS-DOS long name.com'}
    assert all(game.rvdb_platform_id == DOS for game in found.values())
    template = selected_template(DOS, entry(DOS), Cartridge('b' * 64, '.com', raw))
    assert template.request.content_path == '/d1/content/game.com'


def test_atari_st_disk_requires_geometry_and_boot_sum_in_their_native_endianness():
    import runpy
    disk = runpy.run_path('qualification/d1/core-expansion/atari_st.py')['disk']
    code = bytes.fromhex('603a5256535430315256010002020100027000a005f90300090002000000')
    image = bytes(disk(code + bytes(30) + b'\x4e\x75'))
    check_cartridge('.st', image)
    for invalid in (image[1:], image + b'0', disk(code), image[:60] + b'X' + image[61:],
                    disk(code[:24] + b'\x00\x09' + code[26:] + bytes(30) + b'\x4e\x75')):
        with pytest.raises(ValueError):
            check_cartridge('.st', bytes(invalid))


def test_amiga_boot_block_requires_code_geometry_and_end_around_carry():
    image = bytearray(901120)
    image[:4] = b'DOS\0'
    image[8:12] = (880).to_bytes(4, 'big')
    image[12:16] = bytes.fromhex('f1ff4e75')
    total = 0x444f5300 + 880 + 0xf1ff4e75
    assert total > 0xffffffff
    image[4:8] = ((total & 0xffffffff) ^ 0xffffffff).to_bytes(4, 'big')
    with pytest.raises(ValueError, match='checksum'):
        check_cartridge('.adf', bytes(image))
    image[4:8] = (0xffffffff - (total & 0xffffffff) - 1).to_bytes(4, 'big')
    check_cartridge('.adf', bytes(image))
    for bad in (image[1:], image + b'1', b'DOS\x08' + image[4:],
                image[:12] + bytes(len(image) - 12), bytes(len(image))):
        with pytest.raises(ValueError):
            check_cartridge('.adf', bytes(bad))


@pytest.mark.parametrize('suffix', ['.pz', '.pzp'])
def test_puzzlescript_rejects_incomplete_levels_and_nontext(suffix):
    source = Path('qualification/d1/core-expansion/signal.pz').read_bytes()
    check_cartridge(suffix, source)
    check_cartridge(suffix, b'\xef\xbb\xbf' + source.replace(b'\n', b'\r\n'))
    for bad in (source.split(b'\nPPPP')[0], source.replace(b'RULES', b'LEVELS'),
                source + b'\0', source + b'\xff', source + b'a' * 4097):
        with pytest.raises(ValueError):
            check_cartridge(suffix, bad)


def test_pico8_bounds_every_graphics_row_and_refuses_sidecars():
    script = b'pico-8 cartridge //\nversion 34\n__lua__\nprint(1)\n'
    row = b'0' * 128 + b'\n'
    section = b'__gfx__\n'
    check_cartridge('.p8', script + section + row * 128)
    for extra in (b'#include path\n', section + row * 129, section + row[1:],
                  section + row + section, section + b'y' + row[1:], b'__external__\n'):
        with pytest.raises(ValueError):
            check_cartridge('.p8', script + extra)


def test_psx_filters_windows_utility_even_when_its_name_matches_the_archive(tmp_path, resolver):
    from services.retroarch.archive_runtime import ArchiveRuntime

    saved = 'Sega Title (USA).sms'
    assert ArchiveRuntime().preferred_from_members(
        tmp_path/'Setup.7z', ['Setup.EXE', saved]) == saved
    assert ArchiveRuntime._game_candidates(['Game.exe', 'setup.exe', saved]) == [saved]
    (tmp_path/'Windows.exe').write_bytes(b'MZ' + bytes(4094))
    assert not library(tmp_path, resolver)


def test_psx_requires_complete_executable_and_entry_inside_the_declared_program(tmp_path, resolver):
    from services.emulators.models import PSX

    data = bytearray(4096)
    data[:8] = b'PS-X EXE'
    data[16:20] = data[24:28] = (0x80010000).to_bytes(4, 'little')
    data[28:32] = (2048).to_bytes(4, 'little')
    data[2048:2052] = b'\x08\x00\xe0\x03'
    (tmp_path/'Game.exe').write_bytes(data)
    assert library(tmp_path, resolver)['Game.exe'].rvdb_platform_id == PSX
    for offset, value in ((8, 1), (16, 0x80010800), (16, 0x80010001), (24, 0x8000ffff),
                          (24, 0x801ffffc), (28, 4096)):
        bad = data.copy()
        bad[offset:offset+4] = value.to_bytes(4, 'little')
        with pytest.raises(ValueError):
            selected_template(PSX, entry(PSX), Cartridge('a'*64, '.exe', bytes(bad)))


def test_c64_requires_linked_basic_loader_and_bounded_program():
    from services.emulators.models import C64

    loader = b'\x01\x08\x0b\x08\x0a\x00\x9e2061\x00\x00\x00'
    title = Cartridge('a'*64, '.prg', loader + b'\x60')
    assert selected_template(C64, entry(C64), title)
    for bad in (loader[:-1], loader[:2] + b'\x01\x08' + loader[4:],
                b'\x01\x20' + loader[2:], loader[:-3] + b'?\0\0',
                loader[:-2] + b'\x0b\x08', loader + bytes(0xa000)):
        with pytest.raises(ValueError):
            check_cartridge('.prg', bad)


def test_commodore_programs_need_matching_memory_maps(tmp_path, resolver):
    from services.emulators.models import C64, PET, PLUS4, VIC20

    families = [(C64, 'C64', 0x0801), (VIC20, 'VIC-20', 0x1201), (PLUS4, 'Plus 4', 0x1001),
                (PET, 'Commodore PET', 0x0401)]
    retained = {}
    for system, folder, start in families:
        program = (start.to_bytes(2, 'little') + (start+10).to_bytes(2, 'little')
                   + b'\x0a\x00\x9e' + str(start+12).encode() + b'\0\0\0\x60')
        (tmp_path / folder).mkdir()
        (tmp_path / folder / (folder + '-game.prg')).write_bytes(program)
        for target, _, _ in families:
            cart = Cartridge('4'*64, '.prg', program)
            if target == system:
                assert selected_template(target, entry(target), cart)
            else:
                with pytest.raises(ValueError):
                    selected_template(target, entry(target), cart)
        if system != C64:
            (tmp_path / (folder + '.prg')).write_bytes(program)
        retained[folder] = program
    (tmp_path / 'C64' / 'broken.prg').write_bytes(retained['C64'][:-3])
    (tmp_path / 'VIC-20' / 'plus.prg').write_bytes(retained['Plus 4'])
    (tmp_path / 'Plus 4' / 'other.prg').write_bytes(retained['C64'])
    (tmp_path / 'Commodore PET' / 'wrong-address.prg').write_bytes(retained['C64'])
    (tmp_path / 'C64' / 'pet.prg').write_bytes(retained['Commodore PET'])
    games = library(tmp_path, resolver)
    assert len(games) == len(families)
    for system, folder, _ in families:
        assert games[folder+'-game.prg'].rvdb_platform_id == system
        assert folder+'.prg' not in games


def test_cbm_ii_rechecks_the_boot_bank_before_handoff(tmp_path, resolver):
    from services.emulators.models import C64, CBM510, CBM610, PET
    from services.libretro_runtime.cartridge_formats import SMALL_FORMATS

    assert SMALL_FORMATS['.prg'] == 0xf800 - 3 + 2

    for cpu_bank, (platform, folder) in enumerate([(CBM510, 'CBM510'), (CBM610, 'CBM-II')]):
        data = bytearray(SMALL_FORMATS['.prg'])
        data[0] = 3
        for i, link in ((2, 17), (16, 25), (24, 39), (38, 47), (46, 57), (56, 79)):
            data[i] = link
        data[50:56] = b'\x9e 256\0'
        data[60:78] = b'\x83 120,169,' + str(cpu_bank).encode() + b',133,0\0'
        (tmp_path / folder).mkdir()
        (tmp_path / folder / (folder + '.prg')).write_bytes(data)
        for target in (CBM510, CBM610, C64, PET):
            title = Cartridge('5'*64, '.prg', bytes(data))
            if target == platform:
                assert selected_template(target, entry(target), title)
            else:
                with pytest.raises(ValueError):
                    selected_template(target, entry(target), title)
        for offset, invalid in ((46, 0), (52, 49), (70, 50), (75, 0)):
            damaged = data.copy()
            damaged[offset] = invalid
            with pytest.raises(ValueError):
                check_cartridge('.prg', bytes(damaged))
        if not cpu_bank:
            (tmp_path / 'anonymous.prg').write_bytes(data)
        else:
            (tmp_path / 'CBM510' / 'wrong.prg').write_bytes(data)
    visible = {k: v.rvdb_platform_id for k, v in library(tmp_path, resolver).items()}
    assert visible == {'CBM510.prg': CBM510, 'CBM-II.prg': CBM610}


def test_vmu_games_never_route_memory_cards_or_dreamcast_saves(tmp_path, resolver):
    from services.emulators.models import VMU

    def admit(image, ext='.vms'):
        return selected_template(VMU, entry(VMU), Cartridge('b' * 64, ext, bytes(image)))

    game = bytearray(2048)
    game[0:3] = b'\x21\x05\x00'
    game[512:528] = b'Test VMU program'
    game[576] = 1
    assert admit(game)
    for offset, value in [(0, 0), (1, 8), (576, 4), (580, 22), (580, 2), (590, 1)]:
        malformed = game.copy()
        malformed[offset] = value
        with pytest.raises(ValueError, match='VMU'):
            admit(malformed)
    for wrong in (game[:1023], game[512:], game + bytes(128 * 1024)):
        with pytest.raises(ValueError):
            admit(wrong)
    for ext in ('.bin', '.dci', '.srm'):
        with pytest.raises(ValueError):
            admit(game, ext)
    (tmp_path/'Game.vms').write_bytes(game)
    (tmp_path/'Save.vms').write_bytes(game[512:])
    assert {k: v.rvdb_platform_id for k, v in library(tmp_path, resolver).items()} == {'Game.vms': VMU}


def test_m2000_accepts_only_matching_read_only_tape_records(tmp_path, resolver):
    from services.emulators.models import P2000T

    tape = bytearray(2560)
    for pos, remaining in ((48, 2), (1328, 1)):
        tape[pos:pos+21] = b'\x47\x65\x01\x04\x01\x04CHECK   BASBN\x01\x04'
        tape[pos+31] = remaining
    assert selected_template(P2000T, entry(P2000T), Cartridge('f'*64, '.cas', bytes(tape)))
    (tmp_path / 'P2000T.cas').write_bytes(tape)
    for offset in (48, 53, 62, 79, 1328, 1331, 1333, 1340, 1343, 1347, 1359):
        bad = tape.copy()
        bad[offset] ^= 1
        with pytest.raises(ValueError):
            check_cartridge('.cas', bytes(bad))
    for name, bad in [('wrong', b'FUJI'+bytes(tape[4:48])+bytes(32)+bytes(tape[80:])),
                      ('atari', b'FUJI' + bytes(tape[4:])),
                      ('short', tape[:-1]), ('empty', b''), ('trailing', tape+bytes(1280))]:
        (tmp_path / (name + '.cas')).write_bytes(bad)
        with pytest.raises(ValueError):
            check_cartridge('.cas', bytes(bad))
    assert {k: v.rvdb_platform_id for k, v in library(tmp_path, resolver).items()} == {'P2000T.cas': P2000T}


def test_zx81_validates_every_display_and_variable_pointer():
    image = bytearray(256)
    for offset, value in ((3, 0x4080), (7, 0x4108), (11, 0x4109)):
        image[offset:offset + 2] = value.to_bytes(2, 'little')
    image[0x4080 - 0x4009] = 0x76
    image[-1] = 0x80
    check_cartridge('.p', bytes(image))
    for offset in (4, 8, 12, 0x4080 - 0x4009, -1):
        bad = image.copy()
        bad[offset] = 0xff
        with pytest.raises(ValueError):
            check_cartridge('.p', bytes(bad))


def test_lutro_text_packages_require_game_state_methods_and_unique_safe_names(tmp_path, resolver):
    import io
    import zipfile

    from services.emulators.models import LUTRO

    def archive(main, *more, method=zipfile.ZIP_DEFLATED, name='main.lua', extra=b''):
        with io.BytesIO() as output:
            with zipfile.ZipFile(output, 'w', compression=method) as bundle:
                info = zipfile.ZipInfo(name)
                info.extra = extra
                bundle.writestr(info, main, compress_type=method)
                for path, body in more:
                    bundle.writestr(path, body)
            return output.getvalue()

    def admit(data):
        return selected_template(LUTRO, entry(LUTRO), Cartridge('c' * 64, '.lutro', data))

    program = b'function lutro.serializeSize() return 8 end\nfunction lutro.serialize() return "x" end\nfunction lutro.unserialize(s) end'
    ok = archive(program, ('images/tiles.png', b'dummy'))
    assert admit(ok)
    assert admit(archive(program, method=0, extra=b'UT\x05\0\x01\0\0\0\0'))
    for data in (
        archive(program.replace(b'.serialize()', b'.missing()')),
        archive(program, name='alt/main.lua'),
        archive(program, ('Main.lua', b'bad')),
        archive(program, ('../asset.png', b'bad')),
        archive(program, ('a\\b.lua', b'bad')),
        archive(program, ('x.lua', b'\x1bLua')),
        archive(program, ('lib.so', b'data')),
        archive(program, ('asset.wav', b'0'*(8*1024**2+1))),
        archive(program, extra=b'up\x02\0\xff\xff'),
        archive(program, method=zipfile.ZIP_BZIP2),
        ok.replace(b'main.lua', b'edit.lua', 1),
        ok[:40]+bytes((ok[40]^0xff,))+ok[41:],
        ok + b'append',
        ok[:-22],
        program,
    ):
        with pytest.raises(ValueError):
            admit(data)
    (tmp_path/'Test.lutro').write_bytes(ok)
    (tmp_path/'Invalid.lutro').write_bytes(program)
    assert {k: v.rvdb_platform_id for k, v in library(tmp_path, resolver).items()} == {'Test.lutro': LUTRO}


def test_lowres_nx_requires_single_pad_text_and_distinguishes_rem_comments(tmp_path, resolver):
    from services.emulators.models import LOWRES_NX

    def admit(data):
        return selected_template(LOWRES_NX, entry(LOWRES_NX), Cartridge('e' * 64, '.nx', data))

    body = b'gamepad 1\nREM SAVE TO $E000\nDO\nWAIT VBL\nLOOP\n'
    assert admit(body)
    for data in (body + b'\x00', b'rem GAMEPAD 1', b"' GAMEPAD 1", b'GAMEPAD 12', b'GAMEPAD 2',
                 b'\n#1\nGAMEPAD 1', body+b'\nLOAD 0', body+b'\nINPUT P$', body+b'\nTOUCHSCREEN'):
        with pytest.raises(ValueError):
            admit(data)
    (tmp_path/'Demo.nx').write_bytes(body)
    (tmp_path/'Bad.nx').write_bytes(b'test')
    assert {k: v.rvdb_platform_id for k, v in library(tmp_path, resolver).items()} == {'Demo.nx': LOWRES_NX}

