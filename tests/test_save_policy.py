from unittest.mock import Mock
from pathlib import Path
import pytest
from services.saves.policy import SavePolicy
from services.emulators.session import EmulatorSession
from services.retroarch.session_config import RetroArchSessionConfig


@pytest.fixture
def session():
    adapters = [Mock(), Mock()]
    for adapter in adapters:
        adapter.process_running.return_value = False
    return EmulatorSession(*adapters)


def test_edition_locks_span_process_lifetime_and_stop_second_recovery(tmp_path, session, monkeypatch):
    from models.launch_profile import LaunchProfile
    from services.retroarch.launcher import RetroArchLauncher
    from services.saves.recovery import SaveRecovery, SaveTarget

    monkeypatch.setenv('XDG_DATA_HOME', str(tmp_path))
    policy = SavePolicy()
    args = ('edition', 'snes9x', 'Game.sfc')
    values = policy.enable(session, *args)
    path = Path(values['savefile_directory'])/'Game.srm'
    path.write_bytes(b'previous')
    target = SaveTarget(path, 'edition', 'retroarch', 'snes9x', 'sram', 'a'*64, 'b'*64)
    recovery = SaveRecovery(session, tmp_path/'backups')
    saved = recovery.backup(target)
    path.write_bytes(b'progress')
    primary, settings = Mock(), Mock()
    primary.create.return_value = settings.create.return_value = ''
    adapter = RetroArchLauncher(primary_config_runtime=primary, session_config=settings)
    monkeypatch.setattr(adapter, '_process_group_exists', lambda _: False)
    monkeypatch.setattr('services.retroarch.launcher.LaunchValidator.validate',
                        lambda *args, **kwargs: {'ready': True})
    process = Mock(pid=1234)
    process.poll.return_value = None
    start = Mock(return_value=process)
    monkeypatch.setattr('services.retroarch.launcher.subprocess.Popen', start)
    result = adapter.launch(LaunchProfile('Game', args[2], args[1], local_file_id=args[0]))
    assert result['success'], result
    assert settings.create.call_args.kwargs['save_values'] == values
    start.assert_called_once()
    with pytest.raises(BlockingIOError):
        policy.disable(session, *args)
    with pytest.raises(BlockingIOError):
        recovery.restore(target, saved)
    with pytest.raises(BlockingIOError):
        recovery.backup(target)
    with pytest.raises(BlockingIOError), policy.for_launch(*args):
        pytest.fail('second owner')
    assert path.read_bytes() == b'progress'
    process.poll.return_value = 0
    adapter.clear_exited_process()
    assert recovery.inspect(target)['size'] == len(b'progress')
    policy.disable(session, *args)


def test_save_directory_replacement_refuses_the_launch_and_releases_locks(tmp_path, session):
    policy = SavePolicy(tmp_path)
    args = ('edition', 'snes9x', 'Game.sfc')
    sram = Path(policy.enable(session, *args)['savefile_directory'])
    with policy.for_launch(*args) as (_, check):
        sram.rename(tmp_path/'original')
        sram.mkdir()
        (sram/'other.srm').write_bytes(b'other')
        with pytest.raises(ValueError, match='changed'):
            check()
    policy.disable(session, *args)
    assert (sram/'other.srm').read_bytes() == b'other'


def test_default_policy_never_creates_or_changes_storage(tmp_path):
    policy = SavePolicy(tmp_path / 'managed')
    assert policy.settings('edition', 'snes9x', 'Game.sfc') == {}
    assert policy.settings('', 'snes9x', 'Game.sfc') == {}
    assert not policy.root.exists()


def test_opt_in_separates_editions_and_cores(tmp_path, session):
    policy = SavePolicy(tmp_path / 'managed')
    a = policy.enable(session, 'edition-a', 'snes9x', 'Game.sfc')
    b = policy.enable(session, 'edition-b', 'snes9x', 'Game.sfc')
    c = policy.enable(session, 'edition-a', 'mesen', 'Game.sfc')
    assert len({x['savefile_directory'] for x in (a, b, c)}) == 3
    assert a['savefiles_in_content_dir'] == 'false'
    assert a['sort_savefiles_enable'] == 'false'
    assert policy.settings('edition-a', '/cores/snes9x_libretro.so', 'Game.sfc') == a


def test_move_keeps_route_but_rename_requires_review(tmp_path, session):
    policy = SavePolicy(tmp_path)
    route = policy.enable(session, 'edition', 'snes9x', '/one/Game.sfc')
    assert policy.settings('edition', 'snes9x', '/two/Game.sfc') == route
    with pytest.raises(ValueError, match='filename or identity changed'):
        policy.settings('edition', 'snes9x', '/two/Renamed.sfc')


def test_no_archive_or_unregistered_guess(tmp_path, session):
    policy = SavePolicy(tmp_path)
    for identity, rom in [('', 'Game.sfc'), ('edition', 'Game.zip')]:
        with pytest.raises(ValueError):
            policy.enable(session, identity, 'snes9x', rom)
    assert list(tmp_path.iterdir()) == []


def test_owned_process_rejects_policy_change(tmp_path, session):
    session.snes9x.process_running.return_value = True
    with pytest.raises(ValueError, match='Quit'):
        SavePolicy(tmp_path).enable(session, 'edition', 'snes9x', 'Game.sfc')
    assert list(tmp_path.iterdir()) == []


def test_session_save_config_does_not_change_presentation_baseline(tmp_path, session):
    values = SavePolicy(tmp_path / 'saves').enable(session, 'edition', 'snes9x', 'Game.sfc')
    runtime = RetroArchSessionConfig(tmp_path / 'runtime')
    filename = runtime.create(save_values=values)
    text = Path(filename).read_text()
    assert text.startswith(runtime.BASELINE)
    assert f'savefile_directory = "{values["savefile_directory"]}"' in text
    runtime.cleanup()
    assert not Path(filename).exists()


def test_disable_and_reenable_preserve_both_storage_sets(tmp_path, session):
    policy = SavePolicy(tmp_path / 'managed')
    legacy = tmp_path / 'legacy.srm'
    legacy.write_bytes(b'legacy')
    values = policy.enable(session, 'edition', 'snes9x', 'Game.sfc')
    save = Path(values['savefile_directory']) / 'Game.srm'
    save.write_bytes(b'isolated')
    policy.disable(session, 'edition', 'snes9x', 'Game.sfc')
    assert policy.settings('edition', 'snes9x', 'Game.sfc') == {}
    assert save.read_bytes() == b'isolated'
    assert legacy.read_bytes() == b'legacy'
    assert policy.enable(session, 'edition', 'snes9x', 'Game.sfc') == values
    assert save.read_bytes() == b'isolated'


def test_managed_subdirectory_symlink_is_rejected(tmp_path, session):
    policy = SavePolicy(tmp_path / 'managed')
    values = policy.enable(session, 'edition', 'snes9x', 'Game.sfc')
    folder = Path(values['savefile_directory'])
    folder.rmdir()
    folder.symlink_to(tmp_path)
    with pytest.raises(ValueError, match='symbolic link'):
        policy.settings('edition', 'snes9x', 'Game.sfc')


def test_save_directives_cannot_override_presentation(tmp_path):
    runtime = RetroArchSessionConfig(tmp_path)
    with pytest.raises(ValueError, match='Unsupported save'):
        runtime.create(save_values={'video_aspect_ratio': '2'})
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('data', [b' ' * 65537, b'{"version": true}', b'[' * 1024 + b']' * 1024])
def test_invalid_policy_is_not_silently_replaced_or_bypassed(tmp_path, session, data):
    policy = SavePolicy(tmp_path)
    args = ('edition', 'snes9x', 'Game.sfc')
    root = policy.directory(*args[:2])
    root.mkdir()
    path = root / 'policy.json'
    path.write_bytes(data)
    for fn in (policy.settings, lambda *a: policy.enable(session, *a), lambda *a: policy.disable(session, *a)):
        with pytest.raises(ValueError):
            fn(*args)
        assert path.read_bytes() == data
        assert list(root.iterdir()) == [path]


def test_duplicate_enabled_flag_cannot_change_routing(tmp_path, session):
    policy = SavePolicy(tmp_path)
    args = ('edition', 'snes9x', 'Game.sfc')
    policy.enable(session, *args)
    path = policy.directory(*args[:2]) / 'policy.json'
    path.write_text(path.read_text()[:-1] + ', "enabled": true, "enabled": false}')
    with pytest.raises(ValueError, match='Duplicate'):
        policy.settings(*args)


def test_dangling_policy_link_is_not_missing_policy(tmp_path, session):
    policy = SavePolicy(tmp_path)
    root = policy.directory('edition', 'snes9x')
    root.mkdir()
    path = root / 'policy.json'
    path.symlink_to(tmp_path / 'missing')
    with pytest.raises(ValueError, match='symbolic'):
        policy.enable(session, 'edition', 'snes9x', 'Game.sfc')
    assert path.is_symlink()


@pytest.mark.parametrize('linked', [False, True])
def test_reenable_checks_separate_folders_before_changing_routing(tmp_path, session, linked):
    policy = SavePolicy(tmp_path)
    args = ('edition', 'snes9x', 'Game.sfc')
    policy.enable(session, *args)
    policy.disable(session, *args)
    root = policy.directory(*args[:2])
    path = root / 'policy.json'
    original = path.read_bytes()
    folder = root / 'states'
    folder.rmdir()
    if linked:
        folder.symlink_to(tmp_path)
    with pytest.raises(ValueError, match='directory is missing'):
        policy.enable(session, *args)
    assert path.read_bytes() == original
    assert policy.settings(*args) == {}
