"""Normal RetroVault UI and file store with a disposable local D1 peer. No game code."""
from contextlib import contextmanager
from dataclasses import asdict, replace
from hashlib import sha256
import json
import os
import socket
from threading import Thread
from time import monotonic_ns, sleep
from unittest.mock import Mock
from uuid import uuid4

import pytest
from PyQt6.QtWidgets import QApplication

from services.emulators import managed_desktop as desktop
from services.emulators.models import DIRECT, NES, RETROARCH, SNES, selected_backend
from services.library.models import Game
from services.libretro_runtime import desktop_link as link
from services.libretro_runtime.core_acquisition import PinnedCoreArtifact
from services.libretro_runtime.core_profiles import CoreBuildPin, core_profile_for
from services.libretro_runtime.library_admission import CartridgeTemplate, LibraryTicket
from services.libretro_runtime.library_runtime import ManagedSaveFinalization
from services.libretro_runtime.library_supervisor import result_record
from services.libretro_runtime.profiled_request import ProfiledCoreRequest
from services.libretro_runtime.worker_persistence import (
    SaveBinding, SavePayload, SaveResult, StartupSram, StartupSramReceipt, StateCommand,
)


class LocalManager:
    def __init__(self):
        self.events = []
        self.errors = []
        self.threads = []
        self.state = 'ready'
        self.revision = 'a'

    def connect(self, deadline):
        client, server = socket.socketpair()

        def handle():
            try:
                with server:
                    link.serve_connection(server, self, monotonic_ns() + 10_000_000_000)
            except Exception as error:
                self.errors.append(error)

        thread = Thread(target=handle, daemon=True)
        thread.start()
        self.threads.append(thread)
        return client

    def authorized(self, peer):
        return peer == (os.getpid(), os.geteuid(), os.getegid())

    def status(self, peer, platform):
        profile = core_profile_for(platform)
        pin = PinnedCoreArtifact(profile.filename, 1024, self.revision * 64)
        build = CoreBuildPin(pin, profile.source_commit, '3' * 64)
        return link.CoreStatus(platform, self.state, build)

    def request_download(self, peer, offer):
        self.events.append(('download', offer.platform))
        self.state = 'pending'
        return True

    @contextmanager
    def prepare(self, peer, current, cart, deadline):
        self.events.append(('prepare', cart.data))
        pin = current.build.artifact
        request = ProfiledCoreRequest(
            'unbound', current.platform, pin, current.build, '/d1/core/' + pin.filename,
            '/d1/content/test' + cart.suffix, sha256(cart.data).hexdigest(), 'test', (),
        )
        self.template = CartridgeTemplate(request, cart.candidate_sha256, len(cart.data))
        self.ticket = LibraryTicket(
            uuid4().hex, str(uuid4()), str(uuid4()), '1'*64, '2'*64, '3'*64, '4'*64,
            '5'*64, self.template.sha256, cart.candidate_sha256, '6'*64,
        )
        try:
            yield self
        finally:
            self.events.append(('cleanup', current.platform))

    def serve(self, stream, deadline):
        ticket = self.ticket
        plan = self.template.bind(
            run_id=ticket.run_id, runtime_tree_sha256=ticket.runtime_sha256,
            worker_source_sha256=ticket.worker_source_sha256, admission_receipt_sha256='a'*64,
        )
        binding = SaveBinding(ticket.run_id, plan.sha256)
        identity = dict(plan_sha256=plan.sha256, worker_pid=12345)
        bound = {k: getattr(ticket, k) for k in (
            'vm_uuid', 'boot_id', 'run_id', 'runtime_sha256', 'manifest_sha256', 'archive_sha256'
        )}
        bound.update(**identity, core_sha256=plan.request.core_sha256,
                     content_sha256=plan.request.content_sha256, observer_pid=12344, invocation=uuid4().hex)
        stream.send('BOUND', dict(binding=bound, admission_sha256='a'*64), deadline)
        _, fields, initial = stream.receive({'STARTUP'}, deadline)
        assert fields == identity
        self.events.append(('startup', initial and initial.data))
        receipt = StartupSramReceipt.from_record(StartupSram(binding, initial))
        stream.send('PLAYING', dict(**identity, startup_sha256=receipt.sha256,
                    restored_sha256=receipt.restored_sram_sha256, evidence_sha256='b'*64), deadline)
        sequence = 0
        while True:
            kind, row, data = stream.receive({'STATE', 'STOP'}, deadline)
            if kind == 'STOP':
                assert row == identity
                break
            sequence += 1
            cmd = StateCommand(binding, sequence, row['operation'], 3, data)
            assert row['request_sha256'] == cmd.sha256
            self.events.append((cmd.operation, data and data.data))
            payload = SavePayload.from_bytes(b'state') if cmd.operation == 'SAVE_STATE' else None
            result = SaveResult(binding, sequence, cmd.operation, 3, 'OK', payload, cmd.sha256)
            stream.send('RESULT', result_record(result), deadline, payload)
        stream.send('STOPPING', identity, deadline)
        sram = SaveResult(binding, sequence + 1, 'FINAL_SRAM', None, 'OK', SavePayload.from_bytes(b'battery'))
        stream.send('TERMINAL', dict(binding=bound, frames=99, status='STOPPED_CLEAN',
                    evidence_sha256='c'*64, sram=result_record(sram)), deadline, sram.payload)
        _, row, _ = stream.receive({'FINALIZE'}, deadline)
        assert row.pop('binding') == asdict(binding)
        verdict = ManagedSaveFinalization(binding, **row)
        self.events.append(('finalize', verdict.publication))
        stream.send('RELEASED', dict(**identity, finalization_sha256=verdict.sha256,
                    release_evidence_sha256='d'*64), deadline)

    def check(self):
        for thread in self.threads:
            thread.join(1)
            assert not thread.is_alive()
        if self.errors:
            raise self.errors[0]


@pytest.fixture
def manager(monkeypatch, tmp_path):
    for var in ('HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME'):
        monkeypatch.setenv(var, str(tmp_path / var))
    manager = LocalManager()
    monkeypatch.setattr(desktop, '_manager_connection', manager.connect)
    yield manager
    manager.check()


@pytest.fixture
def window(manager, monkeypatch, tmp_path):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    import ui.main_window as main
    monkeypatch.setattr(main, 'RVDB_BUNDLE', tmp_path / 'missing')
    app = QApplication.instance() or QApplication([])
    config = tmp_path / 'XDG_CONFIG_HOME/retrovault/runtime.json'
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({
        'library': {'sources': []}, 'retroarch': {'executable': '/usr/bin/true'},
        'emulation': {'preferred_player': RETROARCH},
        'paths': {k: {'directory': str(tmp_path/k)} for k in ('overlays', 'shaders', 'artwork')},
    }))
    ui = main.MainWindow()
    ui.retroarch_launcher.launch = Mock(return_value={'success': False, 'error': 'unexpected fallback'})
    try:
        yield ui
    finally:
        ui.close()
        ui.deleteLater()
        app.processEvents()
        ui.retroarch_launcher.launch.assert_not_called()


@pytest.mark.parametrize('platform,suffix', [(NES, 'nes'), (SNES, 'sfc')])
def test_app_library_then_playlist_battery_before_state(window, manager, tmp_path, platform, suffix):
    pages = window.pages.pages
    settings = pages['Settings']
    views = [pages[page].details for page in ('Library', 'Playlists')]
    cart = tmp_path / ('test.' + suffix)
    cart.write_bytes(b'local cartridge')
    game = Game('Example', 'Test', 0, '', 'legacy', rom=str(cart),
                local_file_id='test-copy', rvdb_platform_id=platform)
    for panel in views:
        panel.played_handler = None
        panel.show_game(game)
    assert selected_backend(settings.config_loader.load(), platform) == RETROARCH
    settings.direct_platforms[platform].click()
    settings.save_direct_button.click()
    assert selected_backend(settings.config_loader.load(), platform) == DIRECT
    assert all('Managed Libretro' in panel.launch_button.text() for panel in views)
    session = window.emulator_session
    for index, panel in enumerate(views):
        panel.launch_button.click()
        owner = session.active_process
        assert owner is not None, (panel.launch_status.text(), manager.errors)
        assert panel.save_button.isEnabled()
        if index == 0:
            assert session.save_state(3, owner=owner)
        else:
            assert manager.events[-1] == ('startup', b'battery')
            assert session.load_state(3, owner=owner)
        panel.stop_button.click()
        until = monotonic_ns() + 2_000_000_000
        while monotonic_ns() < until:
            window._poll_process_lifecycle()
            if not session.process_running():
                break
            sleep(0.005)
        assert not session.process_running(), (session.managed_libretro_error, manager.errors)
        manager.check()
        assert session.direct._runtime._desktop.connection is None
    assert manager.events == [
        ('prepare', cart.read_bytes()), ('startup', None), ('SAVE_STATE', None),
        ('finalize', 'PUBLISHED'), ('cleanup', platform),
        ('prepare', cart.read_bytes()), ('startup', b'battery'), ('LOAD_STATE', b'state'),
        ('finalize', 'PUBLISHED'), ('cleanup', platform),
    ]
    settings.direct_platforms[platform].click()
    settings.save_direct_button.click()
    assert selected_backend(settings.config_loader.load(), platform) == RETROARCH
    assert all('Managed Libretro' not in panel.launch_button.text() for panel in views)


def test_download_button_only_requests_chosen_build(window, manager):
    manager.state = 'offered'
    settings = window.pages.pages['Settings']
    settings.check_direct_button.click()
    assert not manager.events
    settings.core_download_buttons[NES].click()
    settings.check_direct_button.click()
    assert manager.events == [('download', NES)]
    assert settings.core_download_buttons[NES].isHidden()
    assert selected_backend(settings.config_loader.load(), NES) == RETROARCH


def test_stale_offer_cannot_request_new_build(manager):
    manager.state = 'offered'
    runtime = desktop.DesktopLibraryRuntime()
    assert not runtime.desktop_status(NES)[0]
    manager.revision = 'b'
    with pytest.raises(ValueError, match='declined'):
        runtime.request_core(NES)
    assert not manager.events and not runtime.can_request_core(NES)


def test_no_untrusted_save_path(tmp_path):
    redirected = tmp_path/'other'
    redirected.mkdir()
    (tmp_path/'link').symlink_to(redirected, target_is_directory=True)
    with pytest.raises(OSError):
        desktop._private_tree(tmp_path/'link'/'saves')
    assert not list(redirected.iterdir())


def test_no_wrong_platform_or_extra_fields(manager):
    offer = manager.status(None, NES)
    with pytest.raises(ValueError):
        link.CoreStatus.decode(asdict(offer), SNES)
    with pytest.raises(ValueError):
        link.CoreStatus.decode(dict(asdict(offer), path='/untrusted'), NES)
    with pytest.raises(ValueError):
        replace(offer, state='unavailable')


def test_desktop_socket_redirect_is_rejected_before_sending(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    endpoint = tmp_path / 'library.sock'
    monkeypatch.setattr(desktop, '_SOCKET', endpoint)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind('redirect.sock')
        listener.listen(1)
        listener.setblocking(False)
        endpoint.symlink_to('redirect.sock')
        with pytest.raises(ValueError, match='not trusted'):
            desktop._manager_connection(monotonic_ns() + 1_000_000_000)
        with pytest.raises(BlockingIOError):
            listener.accept()


def test_unapproved_client_cannot_query_catalog(manager):
    manager.authorized = lambda peer: False
    manager.status = Mock()
    client, server = socket.socketpair()
    with client, server:
        with pytest.raises(PermissionError):
            link.serve_connection(server, manager, monotonic_ns() + 1_000_000_000)
    manager.status.assert_not_called()


@pytest.mark.parametrize('corruption', ['content', 'candidate', 'size', 'build'])
def test_desktop_rejects_substitution_before_reserve(manager, corruption):
    status = manager.status(None, NES)
    cart = link.Cartridge('a'*64, '.nes', b'fixture')
    with manager.prepare(None, status, cart, None) as held:
        if corruption == 'build':
            manager.revision = 'f'
            status = manager.status(None, NES)
        elif corruption == 'candidate':
            cart = replace(cart, candidate_sha256='b'*64)
        else:
            cart = replace(cart, data=b'altered' if corruption == 'content' else b'longer fixture')
        with pytest.raises(ValueError, match='different build or cartridge'):
            cart.verify(status, held.ticket, held.template)


def test_abandoned_handoff_releases_held_installation_before_reserve(manager):
    status = manager.status(None, NES)
    cart = link.Cartridge('b'*64, '.nes', b'fixture')
    message = link.request('play', NES, build=asdict(status.build), cartridge=cart.metadata())
    deadline = monotonic_ns() + 1_000_000_000
    with manager.connect(deadline) as client:
        assert 'ticket' in link.exchange(client, message, deadline, cart.data)
    with pytest.raises(ConnectionError):
        manager.check()
    assert len(manager.errors) == 1
    manager.errors.clear()
    assert manager.events == [('prepare', cart.data), ('cleanup', NES)]
