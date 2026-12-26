"""No network, user data or native core execution. Test both first-use players."""
from base64 import b64decode
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest

from controllers.game_launch_controller import GameLaunchController
from services import file_guard
from services.emulators import core_manager, on_demand
from services.emulators.models import DIRECT, GENESIS, MASTER_SYSTEM, NES, RETROARCH
from services.emulators.session import EmulatorSession
from services.emulators.trial_runtime import TrialRuntime
from services.library.models import Game
from services.libretro_runtime import desktop_catalog
from services.libretro_runtime.core_acquisition import PinnedCoreArtifact
from services.retroarch import core_download as linux
from services.retroarch.core_resolver import CoreResolver


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for var in ('HOME', 'XDG_CACHE_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME'):
        monkeypatch.setenv(var, str(tmp_path / var))
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')


@pytest.fixture
def local(monkeypatch):
    blob = b'fixture, not a core' * 99
    pin = PinnedCoreArtifact('genesis_plus_gx_libretro.so', len(blob), sha256(blob).hexdigest())
    monkeypatch.setattr(desktop_catalog, 'entry', lambda route: SimpleNamespace(artifact=pin))
    return blob


def _owner():
    adapter = Mock(command='/usr/bin/true')
    adapter.process_running.return_value = False
    session = EmulatorSession(adapter, managed_libretro=TrialRuntime())
    session.launch = Mock(return_value={'success': True})
    session.launch_direct = Mock(return_value={'success': True})
    return session


def _game(tmp_path, session, player=DIRECT):
    loader = Mock()
    loader.load.return_value = {
        'retroarch': {'executable': '/usr/bin/true', 'cores': {'directory': ''}},
        'emulation': {'preferred_player': RETROARCH, 'libretro_direct_platforms': [GENESIS] if player == DIRECT else []}}
    ctrl = GameLaunchController(launcher=session, config_loader=loader)
    cart = tmp_path / 'diagnostic.md'
    cart.write_bytes(b'user selected game')
    game = Game('Selected', 'Genesis', 0, '', 'genesis_plus_gx', rom=str(cart),
                rvdb_platform_id=GENESIS, local_file_id='local-file:chosen')
    callbacks = dict(choose_edition=lambda: {'rom': game.rom, 'local_file_id': game.local_file_id},
                     choose_archive=lambda rom: '', choose_cheats=lambda *_: [],
                     status=Mock(), warning=Mock(), played=Mock())
    return ctrl, game, callbacks


def _cached(data):
    path = core_manager.build_path(GENESIS)
    path.parent.mkdir(parents=True, mode=0o700)
    path.write_bytes(data)
    return path


def _store(address='https://example.org/verified'):
    on_demand.set_source(file_guard.Snapshot(on_demand.source_file()), address)


def test_install_on_play_reuses_one_core_across_restarts_and_systems(tmp_path, local):
    path = _cached(local)
    session = _owner()
    controller, game, calls = _game(tmp_path, session)
    acquire = Mock()

    def install(offer, owner, check):
        assert offer.local == path and not offer.url and offer.route == GENESIS
        on_demand.install(offer, owner, pytest.fail, check=check)
        return True

    acquire.side_effect = install
    assert controller.launch(game, **calls, acquire_core=acquire)
    assert session.launch_direct.call_args.args[0].route == GENESIS
    session.launch.assert_not_called()
    assert path.read_bytes() == local
    other = _owner()
    assert other.managed_core_installed(GENESIS) and other.managed_core_installed(MASTER_SYSTEM)
    fresh, selected, prompt = _game(tmp_path, other)
    assert fresh.launch(selected, **prompt, acquire_core=acquire)
    acquire.assert_called_once()
    assert other.launch_direct.call_count == 1


def test_managed_removal_requires_fresh_play_before_reinstall(tmp_path, local):
    _store()
    owner = _owner()
    controller, game, calls = _game(tmp_path, owner)
    offered = on_demand.managed(GENESIS)
    transfer = Mock(side_effect=lambda url, limit, stream: stream.write(local))
    installed = on_demand.install(offered, owner, transfer, check=lambda: None)
    assert installed.is_relative_to(tmp_path)
    assert controller.launch(game, **calls, acquire_core=pytest.fail)
    transfer.assert_called_once()
    installed.rename(tmp_path / 'removed')
    declined = Mock(return_value=False)
    assert not controller.launch(game, **calls, acquire_core=declined)
    assert declined.call_args.args[0] == offered
    transfer.assert_called_once()
    assert not installed.exists()
    owner.launch_direct.assert_called_once()

    def confirm(offer, session, check):
        assert offer == offered
        assert on_demand.install(offer, session, transfer, check=check) == installed
        return True

    assert controller.launch(game, **calls, acquire_core=confirm)
    assert controller.launch(game, **calls, acquire_core=pytest.fail)
    assert transfer.call_count == 2
    assert owner.launch_direct.call_count == 3
    owner.launch.assert_not_called()


@pytest.mark.parametrize('case', ('cancel', 'backend', 'route', 'edition', 'busy', 'missing', 'wrong-build'))
def test_first_play_never_switches_silently_or_records_a_failed_launch(case, tmp_path, local):
    path = _cached(local)
    session = _owner()
    controller, game, calls = _game(tmp_path, session)
    config = controller.config_loader.load.return_value['emulation']

    def acquire(offer, owner, check):
        if case == 'cancel':
            return False
        if case == 'backend':
            config['libretro_direct_platforms'] = []
        if case == 'route':
            config['libretro_core_choices'] = {GENESIS: 'picodrive'}
        if case == 'edition':
            Path(game.rom).write_bytes(b'another game')
        if case == 'busy':
            session.retroarch.process_running.return_value = True
        if case == 'missing':
            return True  # A callback alone cannot claim success.
        if case == 'wrong-build':
            path.write_bytes(bytes(len(local)))
        on_demand.install(offer, owner, pytest.fail, check=check)
        return True

    assert not controller.launch(game, **calls, acquire_core=acquire)
    session.launch.assert_not_called()
    session.launch_direct.assert_not_called()
    calls['played'].assert_not_called()
    assert session.managed_core_installed(GENESIS) is False


def test_mirror_is_optional_exact_and_rechecked_after_transfer(tmp_path, local):
    session = _owner()
    assert not on_demand.managed(GENESIS).url
    _store()
    offer = on_demand.managed(GENESIS)
    assert offer.url == 'https://example.org/verified/' + sha256(local).hexdigest() + '/' + offer.filename

    def send(url, limit, stream):
        assert url == offer.url and limit == len(local)
        stream.write(local)

    def changed(*args):
        send(*args)
        _store('https://different.example.org')

    with pytest.raises(ValueError, match='source changed'):
        on_demand.install(offer, session, changed, check=lambda: None)
    assert not session.managed_core_installed(GENESIS)
    _store()
    for payload in (local[:-1], bytes(len(local)), local + b'!'):
        with pytest.raises(ValueError):
            on_demand.install(offer, session, lambda _, __, out: out.write(payload), check=lambda: None)
        assert not session.managed_core_installed(GENESIS)
    installed = on_demand.install(offer, session, send, check=lambda: None)
    assert installed.read_bytes() == local
    assert not list(tmp_path.rglob('*.partial'))
    _store('')
    assert not on_demand.source()


def test_no_provider_fallback_for_missing_pinned_core(local, tmp_path):
    session = _owner()
    request = on_demand.managed(GENESIS)
    assert not request.url and not request.local
    with pytest.raises(ValueError):
        on_demand.install(replace(request, url='https://unwanted.invalid'), session, pytest.fail, check=lambda: None)
    manual = tmp_path / request.filename
    manual.write_bytes(local)
    assert on_demand.install(request, session, pytest.fail, check=lambda: None, chosen=manual).read_bytes() == local


@pytest.mark.parametrize('value', ('http://example.org', 'https://example.org/a/../b',
                                   'https://user:pw@host', 'https://host:0', 'https://host?s=x',
                                   'https://host/secret#x', 'file:///tmp', 'https://host\\evil'))
def test_source_rejects_unsafe_address(value):
    with pytest.raises(ValueError):
        _store(value)
    assert not on_demand.source_file().exists()


def test_stale_source_edit_does_not_replace_another_choice():
    first = file_guard.Snapshot(on_demand.source_file())
    _store('https://current.example.org/')
    with pytest.raises((ValueError, OSError)):
        on_demand.set_source(first, 'https://stale.example.org')
    assert on_demand.source() == 'https://current.example.org'


def test_authenticates_public_linux_signature_metadata_offline():
    if not linux.supported('fceumm'):
        pytest.skip('Requires Linux x86-64 with OpenSSL')
    # Libretro buildbot fceumm_libretro.so.sig, 2026-12-26. No executable.
    proof = b64decode('UkFDU0lHMDHSiYm2r0A6kgAAAABrLyT+UBIVJHamvOAHhYntB5dQST9PHyatEDDrmKEinaJ1vpgSZmNldW1tX2xpYnJldHJvLnNvmrfDgR84NTKP4TYuxzeSbbgA4v5B6XyzbQbFbra4EUBQHLGQwXNdipHOc/q0N1T8hXIPRqVb4vwmUYAfO+bNQg==')
    name = 'fceumm_libretro.so'
    assert linux._signature(name, proof).hex() == '5012152476a6bce0078589ed079750493f4f1f26ad1030eb98a1229da275be98'
    with pytest.raises(ValueError):
        linux._signature('snes9x_libretro.so', proof)
    for index in (0, 8, 23, 24, 56, 57, len(proof) - 1):
        invalid = bytearray(proof)
        invalid[index] ^= 1
        with pytest.raises(ValueError):
            linux._signature(name, bytes(invalid))
    for bad in (proof[:-1], proof + b'\0', proof[:16] + bytes(8) + proof[24:]):
        with pytest.raises(ValueError):
            linux._signature(name, bad)


def test_immutable_linux_catalog_uses_exact_id_and_case():
    assert set(linux._NAMES) <= core_manager.CORE_NAMES.keys()
    assert len(linux._NAMES) == 259
    assert linux._NAMES['doublecherrygb'] == 'DoubleCherryGB_libretro.so'
    assert not on_demand.retroarch('../../fceumm')
    assert not on_demand.retroarch('fceumm_libretro.so')


def _archive(name, data, *, extra=False, symlink=False):
    result = BytesIO()
    with ZipFile(result, 'w', compression=ZIP_DEFLATED) as archive:
        entry = ZipInfo(name)
        if symlink:
            entry.external_attr = 0o120777 << 16
        archive.writestr(entry, data, compress_type=ZIP_DEFLATED)
        if extra:
            archive.writestr('second.so', data)
    return result.getvalue()


@pytest.fixture
def remote(monkeypatch):
    if not linux.supported('genesis_plus_gx'):
        pytest.skip('Linux x86-64 download path')
    name = linux.filename('genesis_plus_gx')
    blob = b'\x7fELF\x02\x01\x01' + bytes(9) + b'\x03\x00\x3e\x00' + bytes(400)
    state = SimpleNamespace(calls=[], name=name, blob=blob, proof=sha256(blob).digest(),
                            archive=_archive(name, blob))

    def authorize(requested, proof):
        if requested != name or proof != sha256(blob).digest():
            raise ValueError('Unexpected mock signature')
        return proof

    def transfer(url, bound, out):
        state.calls.append(url)
        assert url in [linux.PROVIDER + name + suffix for suffix in ('.sig', '.zip')]
        data = state.proof if url.endswith('.sig') else state.archive
        assert len(data) <= bound
        out.write(data)

    state.transfer = transfer
    monkeypatch.setattr(linux, '_signature', authorize)
    return state


def test_first_retroarch_play_only_requests_selected_core_then_works_offline(remote, tmp_path):
    session = _owner()
    controller, game, calls = _game(tmp_path, session, RETROARCH)

    def consent(offer, owner, check):
        assert offer.player == RETROARCH and offer.filename == remote.name
        on_demand.install(offer, owner, remote.transfer, check=check)
        return True

    assert controller.launch(game, **calls, acquire_core=consent)
    path = linux.directory() / remote.name
    assert Path(session.launch.call_args.args[0].core) == path
    assert path.read_bytes() == remote.blob
    assert controller.launch(game, **calls, acquire_core=pytest.fail)
    assert len(remote.calls) == 2
    assert session.launch.call_count == 2
    assert not session.managed_core_installed(GENESIS)
    session.launch_direct.assert_not_called()
    path.unlink()
    assert controller.launch(game, **calls, acquire_core=consent)
    assert len(remote.calls) == 4


@pytest.mark.parametrize('player', [DIRECT, RETROARCH])
def test_play_automatically_installs_once_then_starts_game_without_prompt(
        tmp_path, local, remote, monkeypatch, player):
    from ui.widgets import core_download as gui
    _store()
    events = []
    monkeypatch.setattr(gui, '_confirm', lambda *_: pytest.fail('Unexpected second approval'))
    monkeypatch.setattr(gui.QFileDialog, 'getOpenFileName', lambda *_: pytest.fail('Unexpected file prompt'))

    def download(_parent, _title, url, limit, output):
        events.append('download')
        if player == RETROARCH:
            remote.transfer(url, limit, output)
        else:
            assert url.endswith('/' + sha256(local).hexdigest() + '/genesis_plus_gx_libretro.so')
            output.write(local)

    monkeypatch.setattr(gui, '_transfer', download)
    def acquire(*args):
        return gui.request(None, *args)

    for _ in range(2):
        owner = _owner()
        controller, game, calls = _game(tmp_path, owner, player)
        assert controller.launch(game, **calls, acquire_core=acquire)
        assert owner.launch_direct.call_count == int(player == DIRECT)
        assert owner.launch.call_count == int(player == RETROARCH)
        calls['played'].assert_called_once()
        events.append('started')
    assert events == ['download'] * (2 if player == RETROARCH else 1) + ['started', 'started']


@pytest.mark.parametrize('mode', ['cache', 'cancel', 'missing', 'bad', 'selection'])
def test_play_reuses_local_data_and_never_falls_through_or_runs_after_failed_setup(
        tmp_path, local, monkeypatch, mode):
    from ui.widgets import core_download as gui
    session = _owner()
    controller, game, calls = _game(tmp_path, session)
    if mode == 'cache':
        _cached(local)
    else:
        _store()
    monkeypatch.setattr(gui, '_confirm', lambda *_: pytest.fail('Unexpected second approval'))

    def transfer(_parent, _title, url, limit, stream):
        if mode == 'cancel':
            raise gui._Cancelled()
        if mode == 'bad':
            stream.write(b'x' * len(local))
        elif mode == 'selection':
            stream.write(local)
            Path(game.rom).write_bytes(b'changed')
        else:
            pytest.fail('No transfer expected')
    monkeypatch.setattr(gui, '_transfer', transfer)
    if mode == 'missing':
        Path(game.rom).unlink()
    result = controller.launch(game, **calls, acquire_core=lambda *args: gui.request(None, *args))
    assert result == (mode == 'cache')
    assert session.managed_core_installed(GENESIS) == result
    assert session.launch_direct.call_count == calls['played'].call_count == int(result)
    session.launch.assert_not_called()


@pytest.mark.parametrize('kwargs', [{'play': False}, {'select_for': 'Genesis'}])
def test_play_does_not_approve_settings_changes_or_manual_core_manager_install(
        tmp_path, local, monkeypatch, kwargs):
    from ui.widgets import core_download as gui
    _store()
    confirm = Mock(return_value=False)
    monkeypatch.setattr(gui, '_confirm', confirm)
    monkeypatch.setattr(gui, '_transfer', pytest.fail)
    owner = _owner()
    assert not gui.request(None, on_demand.managed(GENESIS), owner, lambda: None, **kwargs)
    confirm.assert_called_once()
    assert owner.managed_core_installed(GENESIS) is False


@pytest.mark.parametrize('case', ('signature', 'damage', 'extra', 'symlink', 'path', 'badelf', 'truncated'))
def test_no_unsafe_or_incomplete_zip_published(remote, case, tmp_path):
    if case == 'signature':
        remote.proof = b'bad'
    if case == 'damage':
        remote.archive = _archive(remote.name, remote.blob + b'x')
    if case == 'extra':
        remote.archive = _archive(remote.name, remote.blob, extra=True)
    if case == 'symlink':
        remote.archive = _archive(remote.name, remote.blob, symlink=True)
    if case == 'path':
        remote.archive = _archive('../' + remote.name, remote.blob)
    if case == 'badelf':
        remote.archive = _archive(remote.name, bytes(400))
    if case == 'truncated':
        remote.archive = remote.archive[:-10]
    with pytest.raises((ValueError, OSError)):
        linux.install('genesis_plus_gx', remote.transfer, check=lambda: None)
    assert not list(tmp_path.rglob('*.so')) and not list(tmp_path.rglob('*.partial'))
    assert len(remote.calls) == (1 if case == 'signature' else 2)


@pytest.mark.parametrize('case', ('mismatch', 'file', 'duplicate', 'damaged', 'symlink', 'directory'))
def test_retroarch_choices_are_preserved_and_never_trigger_replacement(tmp_path, remote, case):
    session = _owner()
    controller, game, calls = _game(tmp_path, session, RETROARCH)
    root = tmp_path / 'user'
    root.mkdir()
    folder = controller.config['retroarch']['cores']
    folder['directory'] = str(root)
    target = root / remote.name
    if case == 'mismatch':
        game.core = 'snes9x'
    if case == 'file':
        game.core = str(target)
    if case == 'duplicate':
        target.write_bytes(b'existing')
        (root / 'alt').mkdir()
        (root / 'alt' / remote.name).write_bytes(b'second')
    if case == 'directory':
        folder['directory'] = str(root / 'missing')
    if case in ('damaged', 'symlink'):
        path = linux.install('genesis_plus_gx', remote.transfer, check=lambda: None)
        if case == 'damaged':
            path.write_bytes(remote.blob + b'bad')
        else:
            target.write_bytes(remote.blob)
            path.unlink()
            path.symlink_to(target)
            target.rename(root / 'foreign')
    assert not controller.launch(game, **calls, acquire_core=pytest.fail)
    session.launch.assert_not_called()


def test_configured_retroarch_core_takes_priority(tmp_path, remote):
    linux.install('genesis_plus_gx', remote.transfer, check=lambda: None)
    root = tmp_path / 'external'
    root.mkdir()
    existing = root / remote.name
    existing.write_bytes(b'user installation')
    settings = {'retroarch': {'cores': {'directory': str(root)}}}
    assert CoreResolver(settings).resolve('genesis_plus_gx', GENESIS).path == str(existing)


def test_explicit_path_cannot_redirect_a_private_download(tmp_path, remote):
    path = linux.install('genesis_plus_gx', remote.transfer, check=lambda: None)
    foreign = tmp_path / 'foreign.so'
    foreign.write_bytes(b'other file')
    path.unlink()
    path.symlink_to(foreign)
    assert CoreResolver({}).resolve(str(path), GENESIS).status == 'unusable'
    config = {'retroarch': {'cores': {'directory': str(path.parent)}}}
    assert CoreResolver(config).resolve('genesis_plus_gx', GENESIS).status == 'unusable'


def test_never_overwrite_a_concurrent_install(remote):
    def race(url, bound, out):
        remote.transfer(url, bound, out)
        if url.endswith('.zip'):
            linux.directory().mkdir(parents=True)
            (linux.directory() / remote.name).write_bytes(b'another installation')

    with pytest.raises((ValueError, OSError)):
        linux.install('genesis_plus_gx', race, check=lambda: None)
    assert (linux.directory() / remote.name).read_bytes() == b'another installation'


@pytest.mark.parametrize('change', [False, True], ids=('successful', 'disk-replaced-during-setup'))
def test_one_click_for_missing_disc_player_is_bound_to_the_whole_set(tmp_path, monkeypatch, remote, change):
    from services.library.canonicalization import LibraryCanonicalizer
    from services.library.scanner import RomScanner
    from ui.widgets import core_download as gui

    source = tmp_path / 'Sega CD'
    source.mkdir()
    first, last = [source / f'Adventure (Disc {i}).chd' for i in (1, 2)]
    first.write_bytes(b'first')
    last.write_bytes(b'second')
    game, = LibraryCanonicalizer().canonicalize(RomScanner().scan(SimpleNamespace(path=str(source), name='CDs')))
    assert game.media_set.core == 'genesis_plus_gx'
    monkeypatch.setattr(gui, '_confirm', lambda *_: pytest.fail('Play already requested the disk player'))

    def download(_parent, _title, url, limit, output):
        remote.transfer(url, limit, output)
        if change and url.endswith('.zip'):
            last.write_bytes(b'different disc')

    monkeypatch.setattr(gui, '_transfer', download)
    owner = _owner()
    controller, _, calls = _game(tmp_path, owner, RETROARCH)
    calls['choose_edition'] = lambda: game.variants[0]
    result = controller.launch(game, **calls, acquire_core=lambda *args: gui.request(None, *args))
    assert remote.calls == [linux.PROVIDER + remote.name + ext for ext in ('.sig', '.zip')]
    assert result == (not change), controller.last_result
    if change:
        owner.launch.assert_not_called()
        assert not (linux.directory() / remote.name).exists()
        return
    profile = owner.launch.call_args.args[0]
    assert profile.platform_id == 'media.segacd.genesis_plus_gx'
    assert Path(profile.core) == linux.directory() / remote.name
    playlist = Path(profile.rom)
    assert [(playlist.parent / line).resolve() for line in playlist.read_text().splitlines()] == [first, last]
    assert controller.launch(game, **calls, acquire_core=pytest.fail)
    assert owner.launch.call_count == 2 and len(remote.calls) == 2


@pytest.mark.parametrize('identity,platform', [
    ('fbneo', 'libretro.snk.neo.geo'), ('mame', 'platform.arcade'),
])
def test_arcade_flatpak_matches_player_before_host_or_network(tmp_path, identity, platform):
    from services.retroarch.discovery import flatpak_arcade_directory
    command = tmp_path/'retroarch'
    command.write_text('#!/bin/sh\nflatpak run org.libretro.RetroArch "$@"\n')
    command.chmod(0o700)
    directory = '/opt/retropie/libretrocores'
    config = {'retroarch': {'executable':str(command), 'cores':{'directory':directory}}}
    resolver = CoreResolver(config)
    folder = flatpak_arcade_directory(str(command), directory)
    assert folder.is_relative_to(Path.home())
    folder.mkdir(parents=True, mode=0o700)
    selected = folder / f'{identity}_libretro.so'
    assert resolver.resolve(identity, platform).status == 'missing'
    elf = b'\x7fELF\x02\x01\x01'.ljust(16, b'\0') + b'\x03\0>\0' + b'\0'*44
    selected.write_bytes(elf)
    assert resolver.resolve(identity, platform).path == str(selected)
    other = tmp_path/'chosen'
    other.mkdir()
    manual = other / selected.name
    manual.write_bytes(b'local')
    assert resolver.resolve(str(manual), platform).path == str(manual)
    resolver.core_directory = str(other)
    assert resolver.resolve(identity, platform).path == str(manual)
    assert flatpak_arcade_directory('/usr/bin/true', directory) is None
    resolver.core_directory = directory
    selected.write_bytes(b'damaged')
    assert resolver.resolve(identity, platform).status == 'unusable'
    selected.unlink()
    selected.symlink_to(manual)
    assert resolver.resolve(identity, platform).status == 'unusable'
