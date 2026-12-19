"""Provider boundaries and selective media reads, without a network or account."""
from pathlib import Path
from stat import S_IFLNK
import zipfile

import pytest

from services import emumovies as media, file_guard, media_archive
from services.library.models import Game
from services.media_paks import NES, SNES, GENESIS, MAX_CLIP_BYTES
from ui.widgets import emumovies_browser as browser


@pytest.mark.parametrize('url', (
    'http://emumovies.com/login/', 'https://emumovies.com.example.net/',
    'https://emumovies.com@other.invalid/', 'https://other@emumovies.com/',
    'https://bad.invalid\\@emumovies.com/', 'file:///tmp/account',
    'https://emumovies.com:8000/', 'https://emumovies.com/\t',
))
def test_provider_rejects_untrusted_navigation_and_download(url):
    assert not browser.approved(url)
    assert not browser.approved(url, download=True)


def test_all_browser_destinations_are_explicit_and_official():
    assert browser.approved(browser.LOGIN)
    assert not browser.approved('https://files.emumovies.com/pack.zip')
    assert browser.approved('https://files.emumovies.com/pack.zip', download=True)
    for system in (NES, SNES, GENESIS, '', 'https://invalid.example/'):
        for kind in ('art', 'video', 'theme', 'overlay', 'bezel'):
            for role in ('render', 'front'):
                page = media.catalog_url(kind, system, role)
                assert browser.approved(page) and page.startswith(media.ROOT)
    assert media.catalog_url('theme', NES) != media.catalog_url('video', NES)
    assert media.catalog_url('art', NES, 'render') != media.catalog_url('art', NES)
    assert media.MAX_DOWNLOAD == browser.MAX_FILE
    free = browser.RESERVE + browser.MAX_FILE
    for name in ('Game.zip', 'Game.7Z', 'Cover.jpeg', 'Game.MP4'):
        assert browser.allowed(name, browser.MAX_FILE, free)
        assert not browser.allowed(name, browser.MAX_FILE + 1, free + 1)
        assert not browser.allowed(name, 1, browser.RESERVE)
    for name in ('game.nes', 'profile.cfg', 'game.sh', 'data.exe', 'folder/file.png', '../clip.mp4',
                 '.7z', 'a\\b.png', 'a\0.png', 'a' * 252 + '.zip'):
        assert not browser.allowed(name, 42, free)


def test_archive_review_retains_original_and_returns_only_checked_bytes(tmp_path):
    path = tmp_path / 'pack.zip'
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('Art/', '')
        z.writestr('Art/B.png', b'B'*78)
        z.writestr('ignore.cfg', b'never install')
        z.writestr('Art/C.png', b'C'*49)
        z.writestr('Art/A.png', b'A'*300)
    raw = path.read_bytes()
    pack = media.inspect_file(path)
    assert [m.name for m in pack.members] == ['Art/B.png', 'ignore.cfg', 'Art/C.png', 'Art/A.png']
    with media.prepare(pack, [2, 0], 'art') as stream:
        assert stream.read() == b'B' * 78 + b'C' * 49
    for ids in ((), (1,), (True,), (4,), (-1,), (0, 0), (0, '0')):
        with pytest.raises(ValueError):
            media.prepare(pack, ids, 'art')
    assert path.read_bytes() == raw and list(tmp_path.iterdir()) == [path]
    moved = tmp_path / 'other.zip'
    moved.write_bytes(raw)
    moved.replace(path)
    with pytest.raises(file_guard.Changed):
        media.prepare(pack, [0], 'art')


@pytest.mark.parametrize('entry', ['../B.png', '/tmp/B.png', 'one/../../B.png', 'link.png'])
def test_archive_refuses_unsafe_names_and_symlinks_everywhere(tmp_path, entry):
    path = tmp_path / 'unsafe.zip'
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('A.png', b'a' * 33)
        info = zipfile.ZipInfo(entry)
        if entry == 'link.png':
            info.create_system = 3
            info.external_attr = (S_IFLNK | 0o777) << 16
        z.writestr(info, b'A.png')
    with pytest.raises(ValueError):
        media.inspect_file(path)
    assert list(tmp_path.iterdir()) == [path]


def test_selection_size_type_and_single_file_change(tmp_path):
    path = tmp_path / 'art.png'
    path.write_bytes(b'Z'*82)
    opened = media.inspect_file(path)
    with pytest.raises(ValueError, match='Cancelled'):
        media.prepare(opened, [0], 'art', stopped=lambda: True)
    path.write_bytes(b'Q'*83)
    with pytest.raises(file_guard.Changed):
        media.prepare(opened, [0], 'art')
    assert media_archive.MAX_MEMBER == MAX_CLIP_BYTES
    pack = media.Pack(path, 'pack.zip', None, tuple(
        media.Member(i, f'{i}.mp4', MAX_CLIP_BYTES) for i in range(5)))
    assert len(media.selected_members(pack, range(4), 'video')) == 4
    with pytest.raises(ValueError, match='512 MB'):
        media.selected_members(pack, range(5), 'video')
    with pytest.raises(ValueError):
        media.selected_members(pack, [0], 'bezel')
    for data in (b'#EXTM3U\nhttps://localhost/test', b'\0\0\0\x10ftypisom0000', b'\0\0\0\x13ftypisom0000'):
        with pytest.raises(ValueError):
            media.validate('video', data)


def test_batch_matches_a_single_title_in_one_system_and_skips_ambiguity():
    def game(name, key, system=NES):
        return Game(name, 'Nintendo', 1991, '', '', rom=f'/mock/{key}.nes', rvdb_platform_id=system,
                    local_file_id=f'local-file:{key}')
    a, b = game('Mega Man', 'a'), game('Mega Man 2', 'b')
    rows = (media.Member(0, 'Boxes/Megaman (USA).png', 500), media.Member(1, 'Mega Man 2.png', 500),
            media.Member(2, 'Mega Man 3.png', 500))
    assert media.matches(rows, [a, b, game('Mega Man', 'c', SNES)], NES) == {0: a, 1: b}
    assert media.matches(rows, [a, b, game('Mega Man', 'd')], NES) == {1: b}
