"""Q05. Force the writer interleavings at the real Linux filesystem boundary."""
from contextlib import nullcontext
import fcntl
import json
import os
import subprocess
import sys
from unittest.mock import Mock
import zipfile

import pytest

from config.writer import ConfigWriter
from services import file_guard as guard
from services.saves.policy import SavePolicy
from services.saves.recovery import SaveRecovery, SaveTarget


def intercept(monkeypatch, name, change):
    actual = guard.rename

    def at_commit(source_fd, source, destination_fd, destination, flags):
        if destination == name:
            change()
        return actual(source_fd, source, destination_fd, destination, flags)

    monkeypatch.setattr(guard, 'rename', at_commit)


@pytest.mark.parametrize('mutation', ['replaced', 'rewritten', 'linked', 'removed', 'directory'])
def test_change_after_last_check_preserves_the_other_writer(tmp_path, mutation, monkeypatch):
    item = tmp_path / 'progress'
    item.write_bytes(b'first')
    outside = tmp_path / 'other'
    outside.write_bytes(b'other')
    before = item.stat()

    def change():
        if mutation == 'replaced':
            os.replace(outside, item)
        elif mutation == 'rewritten':
            item.write_bytes(b'other')
            os.utime(item, ns=(before.st_atime_ns, before.st_mtime_ns))
        else:
            item.unlink()
            if mutation == 'linked':
                item.symlink_to(outside)
            if mutation == 'directory':
                item.mkdir()
                (item / 'unrelated').write_bytes(b'personal')

    intercept(monkeypatch, item.name, change)
    with guard.directory(tmp_path) as parent, pytest.raises((guard.Changed, FileNotFoundError)):
        parent.write(item.name, b'restore', expected=before)
    if mutation == 'directory':
        assert (item / 'unrelated').read_bytes() == b'personal'
    elif mutation == 'removed':
        assert not item.exists()
    else:
        assert item.read_bytes() == b'other'
        assert item.is_symlink() == (mutation == 'linked')
    assert not list(tmp_path.glob('*.partial'))


def test_create_only_cannot_clobber_new_arrival(tmp_path, monkeypatch):
    item = tmp_path / 'new'
    intercept(monkeypatch, item.name, lambda: item.write_bytes(b'newer'))
    with guard.directory(tmp_path) as parent, pytest.raises(FileExistsError):
        parent.write(item.name, b'older', expected=None)
    assert item.read_bytes() == b'newer'
    assert list(tmp_path.iterdir()) == [item]


@pytest.mark.parametrize('redirect', [False, True])
def test_parent_changed_inside_rename_never_redirects_a_commit(tmp_path, monkeypatch, redirect):
    home, elsewhere, old = [tmp_path / part for part in ('home', 'other', 'original')]
    home.mkdir()
    elsewhere.mkdir()
    save = home / 'state'
    save.write_bytes(b'old')
    (elsewhere / 'state').write_bytes(b'unrelated')

    def change():
        home.rename(old)
        if redirect:
            home.symlink_to(elsewhere)
        else:
            elsewhere.rename(home)

    intercept(monkeypatch, save.name, change)
    with guard.directory(home) as parent, pytest.raises(guard.Changed):
        parent.write(save.name, b'ours', expected=save.stat())
    assert (old / 'state').read_bytes() == b'old'
    assert save.read_bytes() == b'unrelated'
    assert not list(tmp_path.rglob('*.partial'))


def test_cleanup_never_unlinks_substituted_temporary(tmp_path):
    with guard.directory(tmp_path) as parent, pytest.raises(guard.Changed) as error:
        with parent.writer('slot', expected=None) as pending:
            pending.stream.write(b'new')
            staged, = tmp_path.glob('*.partial')
            staged.unlink()
            staged.write_bytes(b'foreign')
    assert 'retained' in str(error.value.__notes__)
    assert staged.read_bytes() == b'foreign'
    assert not (tmp_path / 'slot').exists()


def test_open_reader_rejects_a_rebound_filename_and_unchanged_open_file(tmp_path):
    path = tmp_path / 'data'
    path.write_bytes(b'old')
    with guard.directory(tmp_path) as folder, pytest.raises(guard.Changed):
        with guard.regular(folder.fd, 'data') as (handle, _):
            path.rename(tmp_path / 'original')
            path.write_bytes(b'new')
            assert handle.read() == b'old'


@pytest.fixture
def saves(tmp_path):
    session = Mock()
    session.idle_file_access.side_effect = nullcontext
    service = SaveRecovery(session, tmp_path / 'backups')
    path = tmp_path / 'edition' / 'game.srm'
    path.parent.mkdir()
    path.write_bytes(b'point')
    target = SaveTarget(path, 'edition', 'retroarch', 'nes', 'sram', 'a' * 64, 'b' * 64)
    backup = service.backup(target)
    path.write_bytes(b'progress')
    return service, target, backup


def test_recovery_cannot_replace_other_writer_during_commit(saves, monkeypatch):
    service, target, backup = saves
    intercept(monkeypatch, target.path.name, lambda: target.path.write_bytes(b'newest progress'))
    with pytest.raises(guard.Changed):
        service.restore(target, backup)
    assert target.path.read_bytes() == b'newest progress'
    safety, = set(backup.parent.glob('*.rvsave')) - {backup}
    with zipfile.ZipFile(safety) as archive:
        assert archive.read('save.bin') == b'progress'


def test_changed_safety_copy_blocks_restore_even_at_exchange(saves, monkeypatch):
    service, target, backup = saves

    def change():
        safety, = set(backup.parent.glob('*.rvsave')) - {backup}
        safety.write_bytes(b'other backup')

    intercept(monkeypatch, target.path.name, change)
    with pytest.raises(guard.Changed):
        service.restore(target, backup)
    assert target.path.read_bytes() == b'progress'


@pytest.mark.parametrize('damage', ['bytes', 'metadata', 'wrong-content'])
def test_unverified_stream_cannot_become_a_safety_backup(saves, monkeypatch, damage):
    import services.saves.recovery as recovery

    service, target, backup = saves
    original = recovery._stream_save

    def miswrite(source, size, output=None):
        if output is None:
            return original(source, size)
        data = source.read(size)
        output.write(data if damage == 'metadata' else b'X' * len(data))
        digest = recovery.hashlib.sha256(data).hexdigest()
        return digest

    if damage == 'metadata':
        writestr = zipfile.ZipFile.writestr

        def corrupt(bundle, name, data, *args, **kwargs):
            return writestr(bundle, name, b'{}', *args, **kwargs)

        monkeypatch.setattr(zipfile.ZipFile, 'writestr', corrupt)
    elif damage == 'bytes':
        close = zipfile.ZipFile.close

        def corrupt(bundle):
            raw = bundle.fp if bundle.mode == 'w' else None
            close(bundle)
            if raw is not None:
                raw.seek(0)
                offset = raw.read().index(b'progress')
                raw.seek(offset)
                raw.write(b'X')

        monkeypatch.setattr(zipfile.ZipFile, 'close', corrupt)
    else:
        monkeypatch.setattr(recovery, '_stream_save', miswrite)
    with pytest.raises(guard.Changed):
        service.restore(target, backup)
    assert target.path.read_bytes() == b'progress'
    assert list(backup.parent.iterdir()) == [backup]


def test_recovery_does_not_reopen_swapped_source_parent(saves):
    service, target, backup = saves
    old = target.path.parent.with_name('original')

    def redirect(*_):
        target.path.parent.rename(old)
        target.path.parent.mkdir()
        os.link(old / target.path.name, target.path)
        return True

    with pytest.raises(guard.Changed):
        service.restore(target, backup, confirm=redirect)
    assert target.path.read_bytes() == b'progress'
    assert list(backup.parent.iterdir()) == [backup]


def test_safety_copy_collision_never_replaces_existing_backup(saves, monkeypatch):
    service, target, backup = saves
    data = backup.read_bytes()
    monkeypatch.setattr('services.saves.recovery.uuid.uuid4', lambda: Mock(hex=backup.stem))
    with pytest.raises(guard.Changed):
        service.restore(target, backup)
    assert target.path.read_bytes() == b'progress'
    assert backup.read_bytes() == data


def test_intervening_unregistered_save_blocks_policy_enable(tmp_path, monkeypatch):
    policy = SavePolicy(tmp_path)
    root = policy.directory('edition', 'snes9x')
    progress = root / 'sram' / 'other.srm'
    intercept(monkeypatch, 'policy.json', lambda: progress.write_bytes(b'other progress'))
    session = Mock()
    session.idle_file_access.side_effect = nullcontext
    with pytest.raises(ValueError, match='not empty'):
        policy.enable(session, 'edition', 'snes9x', 'Game.sfc')
    assert progress.read_bytes() == b'other progress'
    assert not (root / 'policy.json').exists()


def test_settings_merge_never_clobbers_an_intervening_edit(tmp_path, monkeypatch):
    runtime = tmp_path / 'runtime.json'
    runtime.write_text('{"old":1}')
    new = b'{"other":2}'
    intercept(monkeypatch, runtime.name, lambda: runtime.write_bytes(new))
    with pytest.raises(guard.Changed):
        ConfigWriter(runtime).update({'custom': 3})
    assert runtime.read_bytes() == new


def test_settings_use_same_lock_for_merge_and_write(tmp_path):
    writer = ConfigWriter(tmp_path / 'runtime.json')
    with guard.directory(tmp_path, lock=fcntl.LOCK_EX):
        for action in (writer.write, writer.update):
            with pytest.raises(BlockingIOError):
                action({'extra': 1})
    assert not writer.runtime_file.exists()
    writer.update({'extra': 1})
    assert json.loads(writer.runtime_file.read_bytes()) == {'extra': 1}


def test_independent_process_cannot_open_a_second_writer(tmp_path):
    with guard.directory(tmp_path, lock=fcntl.LOCK_EX):
        script = """
import fcntl, os, sys
fd = os.open(sys.argv[1], os.O_DIRECTORY)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(0)
sys.exit(1)
"""
        subprocess.run([sys.executable, '-IB', '-c', script, tmp_path], check=True, timeout=5)


@pytest.mark.parametrize('change', ['replace', 'rewrite', 'remove'])
def test_an_intervening_writer_after_exchange_keeps_the_public_name(tmp_path, monkeypatch, change):
    path = tmp_path / 'slot'
    path.write_bytes(b'original')
    actual = guard.rename
    script = """
from pathlib import Path
import os, sys
path = Path(sys.argv[1])
when = path.stat()
if sys.argv[2] == 'remove':
    path.unlink()
elif sys.argv[2] == 'replace':
    other = path.with_name('other')
    other.write_bytes(b'edit')
    other.replace(path)
else:
    path.write_bytes(b'edit')
    os.utime(path, ns=(when.st_atime_ns, when.st_mtime_ns))
"""

    def race(src_fd, source, dst_fd, dest, flags):
        actual(src_fd, source, dst_fd, dest, flags)
        if dest == path.name:
            subprocess.run([sys.executable, '-IB', '-c', script, path, change], check=True, timeout=5)

    monkeypatch.setattr(guard, 'rename', race)
    with guard.directory(tmp_path) as parent, pytest.raises(guard.Changed, match='Undo failed') as result:
        parent.write(path.name, b'ours', expected=path.stat())
    if change == 'remove':
        assert not path.exists()
    else:
        assert path.read_bytes() == b'edit'
    old, = tmp_path.glob('*.partial')
    assert old.read_bytes() == b'original' and str(old) in str(result.value)


def test_retirement_detects_even_same_length_edits_with_restored_mtime(tmp_path, monkeypatch):
    path = tmp_path / 'slot'
    path.write_bytes(b'before')
    before = path.stat()
    actual = guard.rename

    def race(src_fd, source, dst_fd, dest, flags):
        if source == path.name:
            path.write_bytes(b'newest')
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        actual(src_fd, source, dst_fd, dest, flags)

    monkeypatch.setattr(guard, 'rename', race)
    with guard.directory(tmp_path) as parent, pytest.raises(guard.Changed):
        with guard.detached(parent.fd, path.name, before):
            pytest.fail('changed file reached deletion')
    assert list(tmp_path.iterdir()) == [path] and path.read_bytes() == b'newest'


def test_reader_pins_without_opening_a_substituted_fifo(tmp_path, monkeypatch):
    path = tmp_path / 'save.srm'
    path.write_bytes(b'original')
    actual = os.open
    seen = []

    def switched(name, flags, *args, **kwargs):
        if name == path.name:
            seen.append(flags)
            assert flags & os.O_PATH
            path.rename(tmp_path / 'original')
            os.mkfifo(path)
        return actual(name, flags, *args, **kwargs)

    monkeypatch.setattr(os, 'open', switched)
    with pytest.raises(guard.Changed):
        guard.read(path)
    assert len(seen) == 1 and path.is_fifo()
    assert (tmp_path / 'original').read_bytes() == b'original'
