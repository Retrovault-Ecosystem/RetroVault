"""Nonprivileged checks of the managed chroot directory lifecycle."""

from contextlib import contextmanager
import io
import json
import os
from pathlib import Path
import runpy
import stat

import pytest


DEPLOY = Path(__file__).resolve().parents[1] / 'qualification/d1/managed-deployment/deploy.py'
EXPECTED_MODES = {
    'work': 0o755, 'save': 0o755, 'gate-channel': 0o755,
    'proc': 0o755, 'dev': 0o755, 'run': 0o755,
    'etc': 0o755, 'root': 0o750, 'sys': 0o555, 'usr': 0o755, 'var': 0o755,
}


@pytest.fixture
def chroot(monkeypatch, tmp_path):
    module = runpy.run_path(str(DEPLOY))
    state = module['create_chroot_directories'].__globals__
    root = tmp_path / 'private-root'
    evidence = tmp_path / 'evidence'
    root.mkdir(mode=0o755)
    evidence.mkdir(mode=0o700)
    info = root.stat()
    root_id = tmp_path / 'root-identity.json'
    root_id.write_text(json.dumps({'dev': info.st_dev, 'ino': info.st_ino}))

    @contextmanager
    def temp_directory(path, *, protected=False):
        # Exercise the production no-follow traversal, with the current
        # test UID acting as the owner of the disposable protected tree.
        assert path.is_relative_to(tmp_path)
        with module['directory'](path) as fd:
            info = os.fstat(fd)
            if protected:
                assert info.st_uid == os.getuid() and info.st_mode & 0o022 == 0
            yield fd

    monkeypatch.setitem(state, 'ROOT', root)
    monkeypatch.setitem(state, 'ROOT_ID', root_id)
    monkeypatch.setitem(state, 'directory', temp_directory)
    return module, state, root, evidence


def test_create_record_and_remove_exact_modes_under_install_umask(chroot):
    api, _, root, evidence = chroot
    previous = os.umask(0o077)
    try:
        api['create_chroot_directories'](evidence)
    finally:
        os.umask(previous)
    assert {child.name: stat.S_IMODE(child.stat().st_mode) for child in root.iterdir()} == EXPECTED_MODES
    for name, mode in EXPECTED_MODES.items():
        info = (root / name).stat()
        receipt = evidence / f'chroot-{name}-identity.json'
        assert json.loads(receipt.read_bytes()) == {
            'dev': info.st_dev, 'ino': info.st_ino, 'uid': info.st_uid,
            'gid': info.st_gid, 'mode': mode,
        }
    api['remove_chroot'](evidence)
    assert not root.exists()
    assert {receipt.name for receipt in evidence.iterdir()} == {
        f'chroot-{name}-identity.json' for name in EXPECTED_MODES
    }


@pytest.mark.parametrize('relative', ['unexpected', 'etc/unexpected'])
def test_unknown_contents_are_preserved_without_removing_chroot_directories(chroot, relative):
    api, _, root, evidence = chroot
    api['create_chroot_directories'](evidence)
    unexpected = root / relative
    unexpected.write_bytes(b'retain these bytes')
    with pytest.raises(RuntimeError, match='Unexpected contents|not empty'):
        api['remove_chroot'](evidence)
    assert unexpected.read_bytes() == b'retain these bytes'
    assert all((root / name).is_dir() for name in EXPECTED_MODES)


def test_rejects_replacement_directory_with_same_mode(chroot, tmp_path):
    api, _, root, evidence = chroot
    api['create_chroot_directories'](evidence)
    original = tmp_path / 'original-etc'
    target = root / 'etc'
    target.rename(original)
    target.mkdir()
    target.chmod(0o755)
    with pytest.raises(RuntimeError, match='identity changed'):
        api['remove_chroot'](evidence)
    assert original.is_dir() and target.is_dir()


def test_rejects_symlink_and_preserves_target(chroot, tmp_path):
    api, _, root, evidence = chroot
    api['create_chroot_directories'](evidence)
    target = root / 'etc'
    outside = tmp_path / 'outside'
    outside.mkdir()
    sentinel = outside / 'untouched'
    sentinel.write_bytes(b'outside')
    target.rmdir()
    target.symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError):
        api['remove_chroot'](evidence)
    assert target.is_symlink() and sentinel.read_bytes() == b'outside'


def test_rejects_replaced_containing_root(chroot, tmp_path):
    api, _, root, evidence = chroot
    api['create_chroot_directories'](evidence)
    original = tmp_path / 'original-root'
    root.rename(original)
    root.mkdir(mode=0o755)
    with pytest.raises(RuntimeError, match='Private chroot directory identity changed'):
        api['remove_chroot'](evidence)
    assert root.is_dir() and original.is_dir()


def test_creation_rejects_replaced_containing_root(chroot, tmp_path):
    api, _, root, evidence = chroot
    original = tmp_path / 'original-root'
    root.rename(original)
    root.mkdir(mode=0o755)
    with pytest.raises(RuntimeError, match='Private chroot directory identity changed'):
        api['create_chroot_directories'](evidence)
    assert list(root.iterdir()) == []
    assert list(evidence.iterdir()) == []


def test_refuses_an_unrecorded_directory(chroot):
    api, _, root, evidence = chroot
    api['create_chroot_directories'](evidence)
    (evidence / 'chroot-etc-identity.json').unlink()
    with pytest.raises(FileNotFoundError):
        api['remove_chroot'](evidence)
    assert (root / 'etc').is_dir()


def test_install_does_not_adopt_existing_expected_directory(chroot):
    api, _, root, evidence = chroot
    (root / 'etc').mkdir(mode=0o755)
    with pytest.raises(FileExistsError):
        api['create_chroot_directories'](evidence)
    assert (root / 'etc').is_dir()
    assert not (evidence / 'chroot-etc-identity.json').exists()


def test_removes_recorded_directories_after_a_partial_install(chroot, monkeypatch):
    api, state, root, evidence = chroot
    real_create = state['create_directory']

    def interrupt_before_sys(path, mode):
        if path.name == 'sys':
            raise InterruptedError('mock interruption')
        real_create(path, mode)

    monkeypatch.setitem(state, 'create_directory', interrupt_before_sys)
    with pytest.raises(InterruptedError):
        api['create_chroot_directories'](evidence)
    assert (root / 'root').is_dir()
    assert not (root / 'sys').exists()
    api['remove_chroot'](evidence)
    assert not root.exists()


def test_rejects_a_mount_visible_to_pid_one(chroot, monkeypatch):
    api, state, root, evidence = chroot
    api['create_chroot_directories'](evidence)

    def mountinfo(source, mode):
        assert mode == 'rb'
        line = f'41 1 0:9 / {root}/sys rw - tmpfs tmpfs rw\n'
        return io.BytesIO(line.encode() if source == '/proc/1/mountinfo' else b'')

    monkeypatch.setitem(state, 'open', mountinfo)
    with pytest.raises(RuntimeError, match='Mount remains'):
        api['remove_chroot'](evidence)
    assert (root / 'sys').is_dir()
