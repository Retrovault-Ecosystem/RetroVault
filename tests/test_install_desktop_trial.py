"""Exercise the installer only inside disposable user directories."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from scripts import install_desktop_trial as trial


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    for key in ('HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME'):
        monkeypatch.setenv(key, str(tmp_path / key))
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    return trial._locations()


@pytest.fixture
def build(sandbox, monkeypatch):
    files = {'app.py': b'pass\n', 'nested/module.py': b'pass\n'}
    monkeypatch.setattr(trial, '_files', lambda _: files)
    monkeypatch.setattr(trial, '_dependencies', lambda python, folder, **kw: {
        'python': str(python), 'sha256': trial._digest(python.read_bytes()), 'versions': ['test']})
    return files


def test_install_update_rollback_preserves_saves_and_other_versions(sandbox, build):
    root, launcher, desktop = sandbox
    one = trial.install()
    assert one == trial.active() == trial.install()
    assert one['previous'] is None
    assert launcher.read_bytes() == trial._program()
    with trial.zipfile.ZipFile(launcher) as archive:
        assert archive.read('__main__.py') == Path(trial.__file__).read_bytes()
        assert archive.read('services/file_guard.py') == Path(trial.guard.__file__).read_bytes()
        assert set(archive.namelist()) == {'__main__.py', 'services/__init__.py', 'services/file_guard.py'}
    assert f'Exec="{launcher}"' in desktop.read_text()
    assert 'Name=RetroVault (Desktop Trial)' in desktop.read_text()
    saves = root.parent / 'libretro/saves'
    saves.mkdir(parents=True)
    (saves/'data').write_bytes(b'untouched')
    build['app.py'] = b'# updated\n'
    two = trial.install()
    assert two['previous'] == one['current'] != two['current']
    assert trial.install() == two
    assert trial.active(rollback=True) == one == trial.active()
    with pytest.raises(ValueError, match='No previous'):
        trial.active(rollback=True)
    assert (root/'versions'/two['current']/'app.py').read_bytes() == build['app.py']
    assert (saves/'data').read_bytes() == b'untouched'


@pytest.mark.parametrize('index', [1, 2])
def test_never_replace_existing_launcher_or_desktop_entry(sandbox, build, index):
    path = sandbox[index]
    path.parent.mkdir(parents=True)
    path.write_bytes(b'unrelated')
    with pytest.raises(FileExistsError):
        trial.install()
    assert path.read_bytes() == b'unrelated'
    assert not (sandbox[0] / 'state.json').exists()


def test_unowned_root_is_refused(sandbox, build):
    root, launcher, _ = sandbox
    root.mkdir(mode=0o700, parents=True)
    (root/'unrelated').write_bytes(b'untouched')
    with pytest.raises((OSError, ValueError)):
        trial.install()
    assert list(root.iterdir()) == [root/'unrelated']
    assert not launcher.exists()


def test_install_rejects_redirected_launcher_parent(sandbox, build, tmp_path):
    root, launcher, _ = sandbox
    launcher.parent.parent.mkdir(parents=True)
    external = tmp_path / 'other'
    external.mkdir()
    launcher.parent.symlink_to(external, target_is_directory=True)
    with pytest.raises(ValueError, match='redirects'):
        trial.install()
    assert not list(external.iterdir())


@pytest.mark.parametrize('action', ['file', 'manifest', 'extra', 'symlink', 'entry'])
def test_modified_previous_install_cannot_be_activated(sandbox, build, action):
    root, _, desktop = sandbox
    before = trial.install()
    previous = root/'versions'/before['current']
    build['app.py'] = b'# newer\n'
    current = trial.install()
    if action == 'symlink':
        (previous/'alias').symlink_to(previous/'app.py')
    else:
        target = dict(file=previous/'app.py', manifest=previous/'manifest.json',
                      extra=previous/'unexpected.py', entry=desktop)[action]
        target.write_bytes(b'changed')
    with pytest.raises(ValueError):
        trial.active(rollback=True)
    assert trial._state(root) == current


def test_dependency_failure_does_not_replace_active_trial(sandbox, build, monkeypatch):
    original = trial.install()
    build['app.py'] = b'pass # changed\n'
    def absent(*args, **kwargs):
        raise ValueError('Qt unavailable')
    monkeypatch.setattr(trial, '_dependencies', absent)
    with pytest.raises(ValueError, match='Qt unavailable'):
        trial.install()
    assert trial._state(sandbox[0]) == original


@pytest.mark.parametrize('which', ['desktop', 'launcher', 'candidate', 'state'])
def test_changed_entry_during_trial_activation_is_never_overwritten(sandbox, build, monkeypatch, which):
    root, launcher, desktop = sandbox
    original = trial.install()
    build['app.py'] = b'updated'
    rename = trial.guard.rename
    after = []

    def change(src_fd, source, dst_fd, dest, flags):
        if dest == 'state.json':
            staged, = [item for item in (root/'versions').iterdir() if item.name != original['current']]
            target = dict(launcher=launcher, desktop=desktop, candidate=staged/'app.py',
                          state=root/'state.json')[which]
            target.write_bytes(b'other')
            after.append(target)
        rename(src_fd, source, dst_fd, dest, flags)

    monkeypatch.setattr(trial.guard, 'rename', change)
    with pytest.raises(trial.guard.Changed):
        trial.install()
    assert len(after) == 1 and after[0].read_bytes() == b'other'
    if which != 'state':
        assert trial._state(root) == original
    assert (root/'versions'/original['current']/'app.py').read_bytes() == b'pass\n'


def test_interpreter_digest_checked_on_the_probed_descriptor(tmp_path, monkeypatch):
    python = tmp_path/'python'
    python.write_bytes(b'harmless fixture')
    python.chmod(0o700)
    monkeypatch.setattr(trial.subprocess, 'run', lambda *a, **k: pytest.fail('ran unverified python'))
    with trial.guard.directory(tmp_path) as folder, pytest.raises(ValueError, match='identity changed'):
        trial._dependencies(python, folder, expected='0' * 64)


def test_source_inventory_is_limited_to_application_files(tmp_path, monkeypatch):
    wanted = {'app.py', 'services/file_guard.py', 'config/retroarch.yaml', 'data/rvdb/rvdb.bundle.json',
              'services/emulators/trial_runtime.py', 'services/libretro_runtime/desktop_catalog.json',
              'services/libretro_runtime/desktop_worker.py', 'services/libretro_runtime/desktop_wire.py',
              'ui/main_window.py', 'scripts/desktop_trial.py', 'retrovault/nes/classic/art.png'}
    unwanted = {'secrets.txt', 'user.srm', 'data/rvdb/private.json', '.env', 'scripts/test.py',
                'services/libretro_runtime/core.so', 'services/libretro_runtime/secrets.py',
                'services/emulators/private_key.py', 'qualification/d1/trace.json'}
    for name in wanted | unwanted:
        path = tmp_path/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'test')
    bundle = tmp_path / 'data/rvdb/rvdb.bundle.json'
    bundle.write_text('{"nodes":{"game":{"metadata":{"rom_path":"/private/file.nes","note":"keep"}}}}')
    monkeypatch.setattr(trial.subprocess, 'check_output',
                        lambda *a, **k: b'ui/main_window.py\0retrovault/nes/classic/art.png\0')
    included = trial._files(tmp_path)
    assert set(included) == wanted
    assert json.loads(included['data/rvdb/rvdb.bundle.json'])['nodes']['game']['metadata'] == {'note': 'keep'}
    assert '/private/file.nes' in bundle.read_text()


def test_real_launcher_uses_selected_python_and_takes_no_arguments(sandbox, monkeypatch):
    # Import the actual Qt modules. Never instantiate a window or load a core.
    files = {
        'app.py': b"""import sys, json
from pathlib import Path
def main(*, desktop_trial):
    assert desktop_trial and sys.flags.isolated and sys.dont_write_bytecode
    (Path.home()/'receipt').write_text(json.dumps([sys.executable, sys.argv, __file__]))
""",
        'config/__init__.py': b'',
        'config/paths.py': b'RVDB_BUNDLE = None',
        'services/__init__.py': b'',
        'services/rvdb.py': b'class RVDBService:\n    from_bundle = staticmethod(lambda bundle: None)',
        'services/libretro_runtime/__init__.py': b'',
        'services/libretro_runtime/desktop_catalog.py': b'PLATFORMS = (); entry = None',
        'services/emulators/__init__.py': b'trial_runtime = desktop_player = None',
    }
    monkeypatch.setattr(trial, '_files', lambda _: files)
    python = Path(sys.executable)
    root, launcher, _ = sandbox
    current = trial.install(python)
    receipt = Path.home()/'receipt'
    result = subprocess.run([launcher, 'unexpected'], capture_output=True, timeout=15)
    assert result.returncode != 0 and not receipt.exists()
    result = subprocess.run([launcher], capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert json.loads(receipt.read_text()) == [
        str(python), ['retrovault-trial'], str(root/'versions'/current['current']/'app.py')]
    assert trial.active() == current
