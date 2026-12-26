"""Offline Linux installer checks using short-lived Python fixtures only."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from types import SimpleNamespace

import pytest

from scripts import linux_release as release


def test_each_step_has_a_deadline_and_disposable_profile(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setenv('PYTHONPATH', '/outside')
    monkeypatch.setenv('PIP_TARGET', '/outside')
    monkeypatch.setenv('DISPLAY', ':7')

    def inspect(label, command, *, cwd, env, timeout, anchors):
        assert anchors[0].path == cwd and anchors[1].path.parent == cwd
        assert cwd == tmp_path
        for key in ('HOME', 'TMPDIR', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
                    'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR'):
            assert Path(env[key]).is_relative_to(tmp_path)
        assert not {'PIP_TARGET', 'PYTHONPATH', 'DISPLAY', 'WAYLAND_DISPLAY'} & env.keys()
        assert env['PIP_CONFIG_FILE'] == os.devnull and env['PIP_NO_INDEX'] == '1'
        assert env['QT_QPA_PLATFORM'] == 'offscreen'
        if label == 'environment':
            _interpreter(cwd)
            (cwd/'.venv/lib').mkdir()
            (cwd/'.venv/pyvenv.cfg').write_text('fixture')
        calls.append((label, timeout, command))

    monkeypatch.setattr(release, '_run_step', inspect)
    release._prepare_environment(tmp_path)
    assert [seconds for _, seconds, _ in calls] == [90, 180, 30, 45]
    assert 'venv' in calls[0][2]
    assert {'--no-index', '--only-binary=:all:', str(tmp_path/'wheels')} <= set(calls[1][2])
    assert 'scripts.check_startup' in calls[2][2]
    assert release._WINDOW_CHECK in calls[3][2]
    assert list(tmp_path.iterdir()) == [tmp_path / '.venv']


def _run(tmp_path, code, timeout=3):
    release._run_step('fixture', [sys.executable, '-I', '-B', '-c', code],
                      cwd=tmp_path, env={'HOME': str(tmp_path)}, timeout=timeout)


def test_successful_step_cannot_interact_with_the_terminal(tmp_path):
    _run(tmp_path, """
import os, sys
assert os.getpgrp() == os.getpid() == os.getsid(0)
assert not sys.stdin.read()
""")


def test_setup_profile_uses_only_inherited_private_folder(tmp_path, monkeypatch):
    from services import file_guard as guard

    private, moved = tmp_path/'private', tmp_path/'original'
    private.mkdir(mode=0o700)
    with guard.directory(private) as held, guard.directory(tmp_path) as other:
        alias = Path(f'/proc/self/fd/{held.fd}')
        monkeypatch.setenv('HOME', str(alias))
        with pytest.raises(guard.Changed):
            guard.Snapshot(alias/'example')
        with guard.installer_profile(held.fd):
            private.rename(moved)
            private.mkdir()
            guard.Snapshot(alias/'config'/'test').publish(b'private')
            assert (moved/'config/test').read_bytes() == b'private'
            assert not list(private.iterdir())
            (moved/'link').symlink_to(private)
            with pytest.raises(guard.Changed):
                guard.Snapshot(alias/'link'/'test')
            with pytest.raises(guard.Changed):
                guard.Snapshot(Path(f'/proc/self/fd/{other.fd}')/'test')
            with pytest.raises(ValueError):
                guard.Snapshot(alias/'..'/'test')
        with pytest.raises(guard.Changed):
            guard.Snapshot(alias/'example')


def test_setup_profile_rejects_wrong_reused_or_shared_descriptor(tmp_path, monkeypatch):
    from services import file_guard as guard

    one, other = tmp_path/'one', tmp_path/'other'
    one.mkdir(mode=0o700)
    other.mkdir(mode=0o700)
    with guard.directory(one) as held, guard.directory(other) as different:
        alias = Path(f'/proc/self/fd/{held.fd}')
        monkeypatch.setenv('HOME', str(alias))
        with pytest.raises(guard.Changed), guard.installer_profile(different.fd):
            pytest.fail('wrong fd')
        one.chmod(0o750)
        with pytest.raises(guard.Changed), guard.installer_profile(held.fd):
            pytest.fail('shared profile')
        one.chmod(0o700)
        with guard.installer_profile(held.fd):
            os.dup2(different.fd, held.fd)
            with pytest.raises(guard.Changed):
                guard.Snapshot(alias/'test')


def test_hung_step_and_ignoring_descendant_are_stopped(tmp_path):
    with pytest.raises(subprocess.TimeoutExpired) as caught:
        _run(tmp_path, """
import os, signal, subprocess, sys, time
from pathlib import Path
signal.signal(signal.SIGTERM, signal.SIG_IGN)
child = subprocess.Popen([sys.executable, '-I', '-c', 'import time; time.sleep(35)'])
Path('group').write_text(f'{os.getpid()} {child.pid}')
time.sleep(35)
""", timeout=1)
    leader, child = map(int, (tmp_path/'group').read_text().split())
    assert leader != os.getpgrp()
    assert not release._group_alive(leader)
    assert not Path(f'/proc/{child}').exists()
    assert caught.value.__notes__ == ['Installation step: fixture']


@pytest.mark.parametrize('code', [0, 7])
def test_group_outliving_its_leader_fails_the_step(tmp_path, code):
    error = subprocess.CalledProcessError if code else RuntimeError
    with pytest.raises(error) as caught:
        _run(tmp_path, f"""
import os, subprocess, sys
from pathlib import Path
child = subprocess.Popen([sys.executable, '-I', '-c', 'import time; time.sleep(35)'])
Path('group').write_text(f'{{os.getpid()}} {{child.pid}}')
sys.exit({code})
""")
    if code:
        assert caught.value.returncode == code
    else:
        assert 'running descendant' in str(caught.value)
    leader, child = map(int, (tmp_path/'group').read_text().split())
    assert not release._group_alive(leader)
    assert not Path(f'/proc/{child}').exists()


@pytest.mark.parametrize('sig', ['SIGINT', 'SIGTERM', 'SIGHUP'])
def test_cancel_during_setup_reaps_child_and_restores_handlers(tmp_path, sig):
    # Run the supervisor in a separate interpreter to keep signals out of pytest.
    root = Path(release.__file__).resolve().parents[1]
    script = """
import os, signal, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from scripts import linux_release as r
name = sys.argv[2]
signal_number = getattr(signal, name)
signal.signal(signal_number, signal.SIG_DFL)
code = 'import os,signal,time;assert os.getppid()==%d;os.kill(%d,signal.%s);time.sleep(25)' % (
    os.getpid(), os.getpid(), name)
try:
    r._run_step('interrupted', [sys.executable, '-I', '-c', code],
                cwd=Path.cwd(), env={}, timeout=4)
except InterruptedError as exc:
    assert name in str(exc)
    assert exc.__notes__ == ['Installation step: interrupted']
else:
    raise AssertionError('cancel was ignored')
assert signal.getsignal(signal_number) == signal.SIG_DFL
try:
    os.waitpid(-1, os.WNOHANG)
except ChildProcessError:
    pass
else:
    raise AssertionError('unreaped child')
"""
    subprocess.run([sys.executable, '-IB', '-c', script, str(root), sig],
                   cwd=tmp_path, check=True, timeout=12, start_new_session=True)


def _candidate(tmp_path):
    install = tmp_path/'install'
    with release.owned_root(install, create=True):
        old = install/'releases/old'
        _interpreter(old)
        (old/'app.py').write_bytes(b'original')
        receipt = dict(format=1, release='old', target=release.TARGET,
                       files={'app.py': release.sha(b'original')},
                       environment=release.environment_inventory(old))
        (old/'release.json').write_text(json.dumps(receipt))
        release.atomic(install/'retrovault', release._LAUNCHER, mode=0o755)
        (install/'state.json').write_text(json.dumps(dict(current='old', previous=None)))
    archive = tmp_path/'new.tar.gz'
    files = {'app.py': b'', 'requirements.txt': b'', 'scripts/check_startup.py': b'',
             'data/rvdb/rvdb.bundle.json': b'{}'}
    return archive, release.make_archive(files, archive, 'new', {}), install


def _interpreter(folder):
    binary = folder/'.venv/bin/python'
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b'fixture, never run')
    binary.chmod(0o755)


def test_installed_launcher_holds_both_locks_in_the_venv_until_exit(tmp_path):
    _, _, root = _candidate(tmp_path)
    target = root/'releases/old'
    python = target/'.venv/bin/python'
    python.unlink()
    python.symlink_to('/usr/bin/python3.14')
    (target/'.venv/pyvenv.cfg').write_text('home = /usr/bin\ninclude-system-site-packages = false\n')
    (target/'example.py').write_text('OK = True\n')
    (target/'app.py').write_text("""
import os, fcntl, sys, pathlib, example
assert example.OK and sys.flags.isolated and sys.dont_write_bytecode
assert pathlib.Path(sys.prefix) == pathlib.Path.cwd() / '.venv'
for path in ('../..', '../../.lock'):
    fd = os.open(path, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        pass
    else:
        raise AssertionError('installer lock missing during use')
    os.close(fd)
print('application ran')
""")
    def launch():
        return subprocess.run([root/'retrovault'], cwd=tmp_path, capture_output=True, text=True, timeout=8)

    with release.owned_root(root):
        refused = launch()
    assert refused.returncode != 0 and 'in progress' in refused.stderr
    finished = launch()
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout == 'application ran\n'
    with release.owned_root(root):
        assert not list(target.rglob('*.pyc'))


def test_previous_exact_launcher_is_recognized_without_rewriting_it(tmp_path):
    _, _, root = _candidate(tmp_path)
    launcher = root/'retrovault'
    launcher.write_bytes(release._PREVIOUS_LAUNCHER)
    assert release.verify(root) == 'old'
    assert launcher.read_bytes() == release._PREVIOUS_LAUNCHER
    launcher.write_bytes(release._PREVIOUS_LAUNCHER + b'changed')
    with pytest.raises(ValueError, match='Unrecognized launcher'):
        release.remove(root)
    assert (root/'releases/old/app.py').is_file()


@pytest.mark.parametrize('phase', ['activate', 'rollback'])
@pytest.mark.parametrize('item', ['.lock', '.retrovault-release-root', 'retrovault',
                                  'state.json', 'target', 'prior'])
def test_activation_requires_original_owner_state_and_releases(tmp_path, monkeypatch, phase, item):
    archive, pin, root = _candidate(tmp_path)
    monkeypatch.setattr(release, 'check_host', lambda: None)
    monkeypatch.setattr(release, '_prepare_environment', lambda path, **kw: _interpreter(path))
    def install():
        return release.install(archive, pin, root, legacy=True)

    if phase == 'rollback':
        install()
    before = (root/'state.json').read_bytes()
    original = root/'releases/old/app.py'
    target = root/'releases/new/app.py' if phase == 'activate' else original
    prior = original if phase == 'activate' else original.parent/'.venv/bin/python'
    victim = {'target': target, 'prior': prior}.get(item, root/item)
    actual = release.guard.rename

    def race(src_fd, src, dst_fd, dest, flags):
        if dest == 'state.json':
            saved = victim.rename(tmp_path/'retained')
            victim.write_bytes(saved.read_bytes())  # Same content is still another identity.
            victim.chmod(saved.stat().st_mode & 0o777)
        return actual(src_fd, src, dst_fd, dest, flags)

    monkeypatch.setattr(release.guard, 'rename', race)
    with pytest.raises(release.guard.Changed):
        if phase == 'activate':
            install()
        else:
            release.rollback(root)
    assert (root/'state.json').read_bytes() == before
    assert victim.read_bytes() == (tmp_path/'retained').read_bytes()
    assert not victim.samefile(tmp_path/'retained')


def test_failed_setup_cleanup_cannot_follow_replaced_candidate(tmp_path, monkeypatch):
    archive, pin, root = _candidate(tmp_path)
    monkeypatch.setattr(release, 'check_host', lambda: None)
    other = tmp_path/'personal'
    other.mkdir()
    (other/'file').write_bytes(b'unrelated')

    def fail(directory, **kw):
        directory.rename(tmp_path/'initial')
        directory.symlink_to(other)
        raise RuntimeError('fixture setup failure')

    monkeypatch.setattr(release, '_prepare_environment', fail)
    with pytest.raises(RuntimeError, match='fixture setup failure') as caught:
        release.install(archive, pin, root, legacy=True)
    assert any('Retained candidate' in text for text in caught.value.__notes__)
    assert (other/'file').read_bytes() == b'unrelated'
    assert (tmp_path/'initial/app.py').is_file()
    assert release.read_state(root)['current'] == 'old'


@pytest.mark.parametrize('entry', ['.venv', '.venv/bin', '.venv/lib', '.venv/pyvenv.cfg'])
def test_setup_never_passes_a_redirected_environment_to_the_next_step(tmp_path, monkeypatch, entry):
    folder, foreign = tmp_path/'setup', tmp_path/'outside'
    folder.mkdir()
    foreign.mkdir()
    calls = []

    def redirect(label, command, **kwargs):
        calls.append(label)
        _interpreter(folder)
        (folder/'.venv/lib').mkdir()
        (folder/'.venv/pyvenv.cfg').write_bytes(b'fixture')
        (folder/entry).rename(tmp_path/'prior')
        (folder/entry).symlink_to(foreign)

    monkeypatch.setattr(release, '_run_step', redirect)
    with pytest.raises(release.guard.Changed):
        release._prepare_environment(folder)
    assert calls == ['environment']
    assert not list(foreign.iterdir())


def test_unrelated_arrival_during_remove_restores_the_whole_installation(tmp_path, monkeypatch):
    _, _, root = _candidate(tmp_path)
    versions = root/'releases'
    state = (root/'state.json').read_bytes()
    actual = release.guard.rename

    def arrival(src_fd, src, dst_fd, dest, flags):
        if src == 'releases':
            (versions/'old/user-save').write_bytes(b'new progress')
        actual(src_fd, src, dst_fd, dest, flags)

    monkeypatch.setattr(release.guard, 'rename', arrival)
    with pytest.raises((ValueError, OSError)):
        release.remove(root)
    assert (versions/'old/user-save').read_bytes() == b'new progress'
    assert (versions/'old/app.py').read_bytes() == b'original'
    assert (root/'retrovault').read_bytes() == release._LAUNCHER
    assert (root/'state.json').read_bytes() == state
    assert not list(root.rglob('.retiring-*'))


def test_uncertain_cleanup_retains_candidate_and_reports_every_error(tmp_path, monkeypatch):
    archive, digest, root = _candidate(tmp_path)
    monkeypatch.setattr(release, 'check_host', lambda: None)
    sent = []

    class Process:
        pid = 99999999
        returncode = 11

        def poll(self):
            return self.returncode

    def refused(pid, sig):
        assert pid == Process.pid
        if sig:
            sent.append(sig)
            raise PermissionError('cleanup refused')

    def missing(pid):
        raise ProcessLookupError

    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **kw: Process())
    monkeypatch.setattr(os, 'killpg', refused)
    monkeypatch.setattr(os, 'getsid', missing)
    ticks = iter(range(0, 2000, 10))
    monkeypatch.setattr(release, 'time', SimpleNamespace(monotonic=lambda: next(ticks)))
    with pytest.raises(subprocess.CalledProcessError) as caught:
        release.install(archive, digest, root, legacy=True)
    assert caught.value.returncode == 11
    assert sent == [signal.SIGTERM, signal.SIGKILL]
    notes = '\n'.join(caught.value.__notes__)
    assert 'environment' in notes and 'Retained candidate' in notes
    assert 'SIGTERM' in notes and 'SIGKILL' in notes and notes.count('cleanup refused') == 2
    assert (root/'releases/new/app.py').is_file()
    assert release.read_state(root)['current'] == 'old'


def test_failed_directory_cleanup_cannot_hide_setup_failure(tmp_path, monkeypatch):
    archive, digest, root = _candidate(tmp_path)
    monkeypatch.setattr(release, 'check_host', lambda: None)

    def fail(*args, **kwargs):
        raise OSError('environment setup failed')

    def retained(*args, **kwargs):
        raise PermissionError('cleanup refused')

    monkeypatch.setattr(release, '_prepare_environment', fail)
    monkeypatch.setattr(release.guard, 'remove_tree', retained)
    with pytest.raises(OSError, match='environment setup failed') as caught:
        release.install(archive, digest, root, legacy=True)
    assert 'cleanup refused' in caught.value.__notes__[0]
    assert release.read_state(root)['current'] == 'old'
    assert (root/'releases/new/app.py').is_file()


def test_portable_bundle_removes_only_local_rom_path():
    graph = {'nodes': {'g': {'metadata': {'rom_path': '/local/game', 'label': 'test'}},
                       'p': {'title': 'Platform'}}}
    pinned = json.dumps(graph, indent=2).encode()
    actual, count = release._portable_bundle(pinned)
    assert count == 1
    assert json.loads(pinned) == graph
    del graph['nodes']['g']['metadata']['rom_path']
    assert json.loads(actual) == graph
    clean = json.dumps(graph, indent=2).encode()
    assert release._portable_bundle(clean) == (clean, 0)


def test_verify_only_reads_and_never_invokes_installed_code(tmp_path, monkeypatch):
    _, _, root = _candidate(tmp_path)
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **k: pytest.fail('unexpected execution'))
    before = {p: p.stat().st_mtime_ns for p in root.rglob('*')}
    assert release.verify(root) == 'old'
    assert before == {p: p.stat().st_mtime_ns for p in root.rglob('*')}
    (root/'.lock').unlink()
    with pytest.raises(FileNotFoundError):
        release.verify(root)
    assert not (root/'.lock').exists()


@pytest.mark.parametrize('damage', ['launcher', 'application', 'environment', 'identity',
                                    'target', 'state', 'link', 'untracked', 'fifo'])
def test_failed_verification_blocks_upgrade_and_removal(tmp_path, monkeypatch, damage):
    archive, pin, root = _candidate(tmp_path)
    old = root/'releases/old'
    receipt = old/'release.json'
    if damage == 'launcher':
        (root/'retrovault').write_bytes(b'other software')
    elif damage == 'application':
        (old/'app.py').write_bytes(b'modified')
    elif damage == 'environment':
        (old/'.venv/bin/python').write_bytes(b'modified')
    elif damage in ('identity', 'target'):
        meta = json.loads(receipt.read_text())
        meta['release' if damage == 'identity' else 'target'] = 'other'
        receipt.write_text(json.dumps(meta))
    elif damage == 'state':
        (root/'state.json').write_text('{"current":"old","previous":"old"}')
    elif damage == 'link':
        (root/'retrovault').unlink()
        (root/'retrovault').symlink_to(old/'app.py')
    elif damage == 'untracked':
        (old/'untracked').write_bytes(b'private')
    elif damage == 'fifo':
        (old/'app.py').unlink()
        os.mkfifo(old/'app.py')
    monkeypatch.setattr(release, 'check_host', lambda: None)
    monkeypatch.setattr(release, '_prepare_environment', lambda *_: pytest.fail('touched candidate'))
    before = {p: p.lstat().st_mtime_ns for p in root.rglob('*')}
    for operation in (release.verify, release.remove, lambda p: release.install(archive, pin, p, legacy=True)):
        with pytest.raises(ValueError):
            operation(root)
        assert before == {p: p.lstat().st_mtime_ns for p in root.rglob('*')}


@pytest.mark.parametrize('committed', [False, True])
def test_activation_interruption_preserves_selected_release(tmp_path, monkeypatch, committed):
    archive, pin, root = _candidate(tmp_path)
    monkeypatch.setattr(release, 'check_host', lambda: None)
    monkeypatch.setattr(release, '_prepare_environment', lambda path, **kw: _interpreter(path))
    launcher_identity = (root/'retrovault').stat().st_ino
    rename = release.guard.rename

    def interrupt(src_fd, source, dst_fd, dest, flags):
        if dest == 'state.json':
            assert os.path.samestat(os.fstat(dst_fd), root.stat())
            if committed:
                rename(src_fd, source, dst_fd, dest, flags)
            raise KeyboardInterrupt('interrupt at publish')
        return rename(src_fd, source, dst_fd, dest, flags)

    monkeypatch.setattr(release.guard, 'rename', interrupt)
    with pytest.raises(KeyboardInterrupt):
        release.install(archive, pin, root, legacy=True)
    assert release.verify(root) == ('new' if committed else 'old')
    assert (root/'retrovault').stat().st_ino == launcher_identity
    assert (root/'releases/new').exists() == committed
    assert (root/'releases/old/app.py').read_bytes() == b'original'


def test_ambiguous_group_identity_never_signals_an_unrelated_process(monkeypatch):
    process = SimpleNamespace(pid=1234567, poll=lambda: 3)
    sent = []
    monkeypatch.setattr(os, 'killpg', lambda pid, sig: sent.append((pid, sig)))
    monkeypatch.setattr(os, 'getsid', lambda pid: pid + 17)
    error = RuntimeError('fixture')
    assert not release._stop_step(process, error)
    assert sent == [(process.pid, 0)]
    assert 'reused' in error.__notes__[0]


def test_exiting_after_deadline_cannot_pass(tmp_path, monkeypatch):
    process = SimpleNamespace(pid=1234567, poll=lambda: 0, returncode=0)
    ticks = iter((0.0, 4.0))
    monkeypatch.setattr(release, 'time', SimpleNamespace(monotonic=lambda: next(ticks)))
    monkeypatch.setattr(release, '_group_alive', lambda _: False)
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **kw: process)
    with pytest.raises(subprocess.TimeoutExpired):
        _run(tmp_path, 'pass', timeout=4.0)
