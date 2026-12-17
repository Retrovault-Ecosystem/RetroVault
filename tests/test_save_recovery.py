from dataclasses import replace
import hashlib
import json
import stat
import struct
from unittest.mock import Mock
import zipfile
import zlib

import pytest

from services.emulators.session import EmulatorSession
from services.saves import recovery as module
from services.saves.recovery import SaveRecovery, SaveTarget


@pytest.fixture
def recovery(tmp_path):
    retroarch = Mock()
    native = Mock()
    retroarch.process_running.return_value = False
    native.process_running.return_value = False
    session = EmulatorSession(retroarch, native)
    save = tmp_path / 'game.srm'
    save.write_bytes(b'progress one')
    target = SaveTarget(save, 'physical-one', 'retroarch', 'snes9x', 'sram', 'a' * 64, 'b' * 64)
    return SaveRecovery(session, tmp_path / 'backups'), target


def test_explicit_restore_preserves_previous_progress_in_safety_backup(recovery):
    service, target = recovery
    original = service.backup(target)
    target.path.write_bytes(b'progress two')
    result = service.restore(target, original)
    assert target.path.read_bytes() == b'progress one'
    service.restore(target, result['safety_backup'])
    assert target.path.read_bytes() == b'progress two'


@pytest.mark.parametrize('field,value', [('local_file_id', 'physical-two'),
    ('backend', 'snes9x'), ('core', 'other'), ('kind', 'state'),
    ('runtime_sha256', 'c' * 64), ('content_sha256', 'd' * 64)])
def test_rejects_incompatible_backup_without_touching_destination(recovery, field, value):
    service, target = recovery
    original = service.backup(target)
    target.path.write_bytes(b'new progress')
    with pytest.raises(ValueError, match='does not match'):
        service.restore(replace(target, **{field: value}), original)
    assert target.path.read_bytes() == b'new progress'
    assert len(list(service.backup_root.iterdir())) == 1


@pytest.mark.parametrize('backend', ['retroarch', 'snes9x'])
def test_owned_process_blocks_backup_and_restore(recovery, backend):
    service, target = recovery
    original = service.backup(target)
    getattr(service.session, backend).process_running.return_value = True
    with pytest.raises(ValueError, match='Quit'):
        service.backup(target)
    with pytest.raises(ValueError, match='Quit'):
        service.restore(target, original)
    assert target.path.read_bytes() == b'progress one'


def test_failed_safety_backup_never_changes_save(recovery, monkeypatch):
    service, target = recovery
    original = service.backup(target)
    target.path.write_bytes(b'new progress')
    monkeypatch.setattr(service, '_backup', Mock(side_effect=OSError('disk full')))
    with pytest.raises(OSError, match='disk full'):
        service.restore(target, original)
    assert target.path.read_bytes() == b'new progress'


@pytest.mark.parametrize('failure', ['fsync', 'rename'])
def test_failed_publication_preserves_destination_and_cleans_temp(recovery, monkeypatch, failure):
    service, target = recovery
    original = service.backup(target)
    target.path.write_bytes(b'new progress')
    owner = module.os if failure == 'fsync' else module.guard
    real = getattr(owner, failure)
    calls = 0
    def fail_second(*args):
        nonlocal calls
        if failure == 'fsync' and stat.S_ISDIR(module.os.fstat(args[0]).st_mode):
            return real(*args)
        calls += 1
        if calls == 2:
            raise OSError('injected failure')
        return real(*args)
    monkeypatch.setattr(owner, failure, fail_second)
    with pytest.raises(OSError, match='injected failure'):
        service.restore(target, original)
    assert target.path.read_bytes() == b'new progress'
    assert not list(target.path.parent.rglob('.save-*'))
    assert len(list(service.backup_root.iterdir())) == 2


def test_symlink_target_is_rejected(recovery):
    service, target = recovery
    link = target.path.with_name('link.srm')
    link.symlink_to(target.path)
    with pytest.raises(ValueError, match='symbolic'):
        service.backup(replace(target, path=link))
    assert not service.backup_root.exists()


def test_inspection_is_read_only_and_invalid_identity_is_rejected(recovery):
    service, target = recovery
    assert service.inspect(target)['size'] == len(b'progress one')
    assert not service.backup_root.exists()
    with pytest.raises(ValueError, match='unambiguous'):
        service.backup(replace(target, local_file_id=''))
    assert not service.backup_root.exists()


def _v1(target, payload, *, method=zipfile.ZIP_STORED, metadata=None):
    """Create a backup independently of the current app writer."""
    path = target.path.with_suffix('.rvsave')
    if metadata is None:
        metadata = json.dumps({**target.contract(), 'version': 1,
                               'sha256': hashlib.sha256(payload).hexdigest()}, sort_keys=True)
    with zipfile.ZipFile(path, 'w', compression=method) as bundle:
        bundle.writestr('manifest.json', metadata)
        bundle.writestr('save.bin', payload)
    return path


def _reject(service, target, archive, match=None):
    before = target.path.read_bytes()
    identity = target.path.stat()
    with pytest.raises(ValueError, match=match):
        service.restore(target, archive)
    assert target.path.read_bytes() == before
    assert target.path.stat() == identity
    assert not service.backup_root.exists()
    assert not list(target.path.parent.rglob('.save-*'))


@pytest.mark.parametrize('kind', ['sram', 'state'])
@pytest.mark.parametrize('method', [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED])
def test_v1_restore_at_limit_preserves_original_and_recovers_safety_backup(
        recovery, monkeypatch, kind, method):
    service, target = recovery
    target = replace(target, kind=kind)
    payload = bytes(range(256)) * 513
    monkeypatch.setitem(module.SAVE_LIMITS, kind, len(payload))
    archive = _v1(target, payload, method=method)
    result = service.restore(target, archive)
    assert target.path.read_bytes() == payload
    assert service.inspect(target)['size'] == len(payload)
    service.restore(target, result['safety_backup'])
    assert target.path.read_bytes() == b'progress one'


@pytest.mark.parametrize('kind,mib', [('sram', 8), ('state', 32)])
def test_oversize_selected_save_refused_before_read_or_publication(recovery, monkeypatch, kind, mib):
    service, target = recovery
    target = replace(target, kind=kind)
    archive = _v1(target, b'old')
    with target.path.open('r+b') as handle:
        handle.truncate(mib * 1024 * 1024 + 1)
    identity = target.path.stat()
    monkeypatch.setattr(module, '_restore_payload', Mock(side_effect=AssertionError))
    for action in (service.inspect, service.backup, lambda t: service.restore(t, archive)):
        with pytest.raises(ValueError, match=f'{mib} MiB'):
            action(target)
        assert target.path.stat() == identity
        assert not service.backup_root.exists()


def test_oversize_archive_rejected_before_zip_parsing(recovery, monkeypatch):
    service, target = recovery
    archive = _v1(target, b'older')
    with archive.open('r+b') as handle:
        handle.truncate(9 * 1024 * 1024)
    monkeypatch.setattr(zipfile, 'ZipFile', Mock(side_effect=AssertionError))
    _reject(service, target, archive, 'Save backup exceeds')


def test_directory_budget_applies_before_building_member_list(recovery, monkeypatch):
    service, target = recovery
    archive = _v1(target, b'older')
    with zipfile.ZipFile(archive, 'a') as bundle:
        for n in range(1400):
            bundle.writestr(f'extra{n}', b'')
    monkeypatch.setattr(zipfile, 'ZipInfo', Mock(side_effect=AssertionError))
    _reject(service, target, archive, 'directory is too large')


@pytest.mark.parametrize('entry', ['save.bin', 'manifest.json'])
@pytest.mark.parametrize('field', ['packed', 'unpacked'])
def test_member_size_checked_before_either_member_is_read(recovery, monkeypatch, entry, field):
    service, target = recovery
    archive = _v1(target, b'older', method=zipfile.ZIP_DEFLATED)
    raw = bytearray(archive.read_bytes())
    central = raw.rindex(entry.encode()) - 46
    struct.pack_into('<I', raw, central + (20 if field == 'packed' else 24), 1024**3)
    archive.write_bytes(raw)
    monkeypatch.setattr(module, '_read_member', Mock(side_effect=AssertionError))
    _reject(service, target, archive, 'exceeds')


def test_compressed_save_over_limit_is_not_inflated(recovery, monkeypatch):
    service, target = recovery
    archive = _v1(target, bytes(8 * 1024 * 1024 + 1), method=zipfile.ZIP_DEFLATED)
    assert archive.stat().st_size < 16 * 1024
    monkeypatch.setattr(zlib, 'decompressobj', Mock(side_effect=AssertionError))
    _reject(service, target, archive, 'save.bin exceeds')


def test_compressed_payload_cannot_hide_data_after_valid_prefix(recovery):
    service, target = recovery
    prefix = b'valid'
    manifest = json.dumps({**target.contract(), 'version': 1,
                           'sha256': hashlib.sha256(prefix).hexdigest()})
    archive = _v1(target, prefix + bytes(128 * 1024), method=zipfile.ZIP_DEFLATED, metadata=manifest)
    raw = bytearray(archive.read_bytes())
    for start, crc, size in ((raw.index(b'save.bin') - 30, 14, 22),
                             (raw.rindex(b'save.bin') - 46, 16, 24)):
        struct.pack_into('<I', raw, start + crc, zlib.crc32(prefix))
        struct.pack_into('<I', raw, start + size, len(prefix))
    archive.write_bytes(raw)
    _reject(service, target, archive, 'declared size')


@pytest.mark.parametrize('damage', ['crc', 'truncated', 'extra', 'header', 'encrypted', 'codec'])
def test_corrupt_or_unsupported_archive_preserves_save(recovery, damage):
    service, target = recovery
    archive = _v1(target, b'stored content')
    raw = bytearray(archive.read_bytes())
    if damage == 'extra':
        with zipfile.ZipFile(archive, 'a') as bundle:
            bundle.writestr('../surprise', b'')
    else:
        if damage == 'crc':
            raw[raw.index(b'stored content')] ^= 1
        elif damage == 'truncated':
            del raw[-15:]
        elif damage == 'header':
            raw[raw.index(b'save.bin')] ^= 1
        elif damage == 'encrypted':
            raw[raw.rindex(b'save.bin') - 46 + 8] |= 1
        elif damage == 'codec':
            raw[raw.rindex(b'save.bin') - 46 + 10] = zipfile.ZIP_LZMA
        archive.write_bytes(raw)
    _reject(service, target, archive)


@pytest.mark.parametrize('metadata', [
    b'{' * 65537, b'[' * 4096 + b']' * 4096, b'\xff',
    b'{"version":1,"version":1}', b'{"version":true}', b'{"version":1.0}', b'[]',
])
def test_bad_metadata_rejected_before_reading_save(recovery, monkeypatch, metadata):
    service, target = recovery
    archive = _v1(target, b'older', metadata=metadata)
    reader = Mock(wraps=module._read_member)
    monkeypatch.setattr(module, '_read_member', reader)
    _reject(service, target, archive)
    assert all(call.args[1].filename == 'manifest.json' for call in reader.call_args_list)


def test_writer_never_creates_unreadable_manifest(recovery):
    service, target = recovery
    with pytest.raises(ValueError, match='metadata exceeds'):
        service.backup(replace(target, core='é' * 13000))
    assert not service.backup_root.exists()
    assert target.path.read_bytes() == b'progress one'


def test_restore_keeps_exact_verified_bytes_across_confirmation(recovery):
    service, target = recovery
    archive = _v1(target, b'expected')

    def confirm(*_):
        _v1(target, b'different')
        return True

    service.restore(target, archive, confirm=confirm)
    assert target.path.read_bytes() == b'expected'


def test_launch_during_confirmation_blocks_restore(recovery):
    service, target = recovery
    archive = _v1(target, b'older')

    def confirm(*_):
        service.session.retroarch.process_running.return_value = True
        return True

    with pytest.raises(ValueError, match='Quit'):
        service.restore(target, archive, confirm=confirm)
    assert target.path.read_bytes() == b'progress one'
    assert not service.backup_root.exists()


def test_save_replaced_while_awaiting_confirmation_is_preserved(recovery):
    service, target = recovery
    archive = _v1(target, b'older')

    def confirm(*_):
        other = target.path.with_name('new')
        other.write_bytes(b'progress two')
        other.replace(target.path)
        return True

    with pytest.raises(ValueError, match='changed'):
        service.restore(target, archive, confirm=confirm)
    assert target.path.read_bytes() == b'progress two'
    assert not service.backup_root.exists()


def test_save_changed_during_final_write_is_preserved(recovery, monkeypatch):
    service, target = recovery
    archive = _v1(target, b'older')
    real_fsync = module.os.fsync
    synced = 0

    def change_destination(fd):
        nonlocal synced
        real_fsync(fd)
        if stat.S_ISDIR(module.os.fstat(fd).st_mode):
            return
        synced += 1
        if synced == 2:
            target.path.write_bytes(b'new progress during write')

    monkeypatch.setattr(module.os, 'fsync', change_destination)
    with pytest.raises(ValueError, match='changed'):
        service.restore(target, archive)
    assert target.path.read_bytes() == b'new progress during write'
    safety, = service.backup_root.glob('*.rvsave')
    with zipfile.ZipFile(safety) as bundle:
        assert bundle.read('save.bin') == b'progress one'
    assert not list(target.path.parent.rglob('.save-*'))


def test_restrictive_mode_and_warning_if_prior_permissions_cannot_be_restored(recovery, monkeypatch):
    service, target = recovery
    archive = _v1(target, b'older')
    monkeypatch.setattr(module.os, 'fchmod', Mock(side_effect=OSError('unable to restore mode')))
    result = service.restore(target, archive)
    assert result['permission_warning'] == 'unable to restore mode'
    assert target.path.stat().st_mode & 0o077 == 0
    assert target.path.read_bytes() == b'older'
