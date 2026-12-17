"""Managed version selection and byte binding without loading an emulator."""
from hashlib import sha256
from time import monotonic_ns
from unittest.mock import Mock
from zlib import crc32

import pytest

from services.emulators import managed_archive as archive
from services.emulators.libretro_direct import DirectLibretroLauncher
from services.emulators.models import LibraryDirectRequest, NES
from services.libretro_runtime.desktop_catalog import entry


def row(name, data=b'foo', attrs='A', encrypted='-'):
    return (f'Path = {name}\nSize = {len(data)}\nAttributes = {attrs}\n'
            f'CRC = {crc32(data):08X}\nEncrypted = {encrypted}\n\n').encode()


def test_only_regular_compatible_entries_are_offered():
    raw = (row('Game.sfc') + row('a/Title (U) [!].nes', attrs='A -rw-r--r--') +
           row('link.nes', attrs='A lrwxrwxrwx') + row('folder.nes', attrs='D') +
           row('locked.nes', encrypted='+') + row('empty.nes', b'') +
           row('big.nes').replace(b'Size = 3', b'Size = 16777217'))
    assert archive._entries(raw, {'.nes'}) == {'a/Title (U) [!].nes': (3, crc32(b'foo'))}


@pytest.mark.parametrize('bad', [
    row('dup.nes') * 2, row('../escape.nes'), row('a/../other.nes'),
    row('/outside.nes'), row('dir\\game.nes'), row('C:/game.nes'),
    row('a.nes\nPath = b.nes'), row('a.nes\0.nes'), row('foo.nes', attrs='A lrwxrwxrwx'),
    row('a.txt'), row('a.nes').replace(b'CRC = ', b'CRC = junk'),
])
def test_invalid_listing_fails_closed(bad):
    with pytest.raises(ValueError):
        archive._entries(bad, {'.nes'})


@pytest.fixture
def source(tmp_path):
    path = tmp_path / 'Box.7z'
    path.write_bytes(b'archive')
    return str(path)


def test_selection_cancel_or_substitution_never_extracts(source, monkeypatch):
    read = Mock(return_value=row('Good.nes') + row('Bad.sfc'))
    monkeypatch.setattr(archive, '_read', read)
    choose = Mock(return_value=None)
    assert archive.resolve_archive(source, NES, choose) is None
    choose.assert_called_once_with(source, members=('Good.nes',))
    for choice in ('Bad.sfc', 'other.nes', ''):
        choose.return_value = choice
        with pytest.raises(ValueError, match='missing'):
            archive.resolve_archive(source, NES, choose)
    assert all(call.args[1][0] == 'l' for call in read.call_args_list)


def test_selected_bytes_and_identity_are_stable_and_reverified(source, monkeypatch):
    name = 'folder/Game (U) [!].nes'
    def read(fd, args, limit, deadline):
        if args[0] == 'l':
            return row(name) + row('alternate.nes')
        assert args == ['x', '-so', '-i!' + name] and limit == 3
        return b'foo'
    monkeypatch.setattr(archive, '_read', read)
    content = archive.resolve_archive(source, NES, lambda path, members: members[0])
    runtime = Mock(supports_archives=True)
    runtime.approved_core.return_value = entry(NES).artifact
    runtime.launch.return_value = {'success': True}
    launcher = DirectLibretroLauncher(runtime)
    request = LibraryDirectRequest(NES, 'local:box', source, content)
    launcher.launch(request)
    candidate = runtime.launch.call_args.args[0]
    assert candidate.content.path == source + '/' + name
    assert candidate.content.sha256 == sha256(b'foo').hexdigest()
    assert candidate.content.archive_member == name
    assert candidate.local_file_id == 'local:box'
    assert archive.verified_member(candidate, monotonic_ns() + 10**9) == b'foo'
    launcher.launch(request)
    assert runtime.launch.call_args.args[0].sha256 == candidate.sha256
    monkeypatch.setattr(archive, '_read', Mock(side_effect=[row(name, b'bar'), b'bar']))
    with pytest.raises(ValueError, match='changed before admission'):
        archive.verified_member(candidate, monotonic_ns() + 10**9)
    with pytest.raises(ValueError, match='Unexpected'):
        launcher.launch(LibraryDirectRequest(NES, 'local:box', source+'2.7z', content))
    runtime.supports_archives = False
    with pytest.raises(ValueError, match='Unexpected'):
        launcher.launch(request)


@pytest.mark.parametrize('payload', [b'fee', b'fo', b'fooo'])
def test_wrong_crc_or_length_is_rejected(source, monkeypatch, payload):
    monkeypatch.setattr(archive, '_read', Mock(side_effect=[row('Title.nes'), payload]))
    with pytest.raises(ValueError, match='changed'):
        archive.resolve_archive(source, NES, lambda path, members: members[0])


def test_expired_deadline_cannot_start_reader(monkeypatch):
    start = Mock()
    monkeypatch.setattr(archive.subprocess, 'Popen', start)
    with pytest.raises(TimeoutError):
        archive._read(-1, [], 5, 0)
    start.assert_not_called()
