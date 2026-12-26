"""The real manager, Qt timer, worker loop and saves across disposable in-process pipes."""
from hashlib import sha256
import json
import socket
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from PyQt6.QtWidgets import QApplication, QWidget

from services.emulators import trial_runtime as trial
from services.emulators.models import NES, SNES
from services.libretro_runtime import desktop_worker
from services.libretro_runtime.core_selection import ResolvedContent, select_direct_candidate
from services.libretro_runtime.desktop_catalog import entry
from services.libretro_runtime.desktop_sandbox import TrialTicket
from services.libretro_runtime.desktop_wire import Wire
from services.libretro_runtime.harmless_backend import HarmlessQtSession
from services.libretro_runtime.input import Joypad


@pytest.mark.parametrize('platform, core, hold', [
    (trial.GENESIS, 'genesis_plus_gx', True), (trial.MASTER_SYSTEM, 'gearsystem', True),
    (trial.N64, 'mupen64plus_next', True), (trial.NDS, 'desmume', True),
    (NES, 'fceumm', False), (SNES, 'snes9x', False),
])
@pytest.mark.parametrize('operation', ['SAVE_STATE', 'LOAD_STATE'])
def test_state_audio_hold_is_scoped_and_never_repeats_the_command(monkeypatch, platform, core, hold, operation):
    player = SimpleNamespace(platform_id=platform, core_id=core,
                             during_state_transfer=Mock(side_effect=lambda op, slot, call: call(op, slot)))
    runtime = trial.TrialRuntime.__new__(trial.TrialRuntime)
    trial.ManagedLibraryRuntime.__init__(runtime)
    runtime._run = SimpleNamespace(player=player)
    command = Mock(return_value=True)
    monkeypatch.setattr(trial.ManagedLibraryRuntime, '_save_state', command)
    assert runtime._save_state(operation, 8)
    command.assert_called_once_with(operation, 8)
    assert player.during_state_transfer.call_count == int(hold)


def test_desktop_trial_keeps_its_console_switches_out_of_regular_settings(tmp_path, monkeypatch):
    from config import ConfigLoader
    from services.settings.service import SettingsService

    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))
    loader = ConfigLoader()
    loader.runtime_file.parent.mkdir()
    original = json.dumps({'emulation': {'libretro_direct_platforms': [SNES]}}).encode()
    loader.runtime_file.write_bytes(original)
    monkeypatch.setattr(ConfigLoader, 'desktop_trial', True)
    assert loader.load()['emulation']['libretro_direct_platforms'] == []
    SettingsService().save_direct_libretro([NES])
    assert ConfigLoader().load()['emulation']['libretro_direct_platforms'] == [NES]
    assert loader.runtime_file.read_bytes() == original
    loader.direct_selection_file.write_text('{"emulation":{"libretro_direct_platforms":[]},"paths":{}}')
    with pytest.raises(ValueError, match='Invalid desktop trial'):
        loader.load()
    monkeypatch.setattr(ConfigLoader, 'desktop_trial', False)
    assert ConfigLoader().load()['emulation']['libretro_direct_platforms'] == [SNES]


class _Player(QWidget):
    error = ''
    def __init__(self, *, title, on_stop, on_state=None):
        super().__init__()
        self.on_stop = on_stop

    def open(self):
        self.active = True

    def present(self, picture, aspect, pcm):
        assert self.active
        self.observed = picture, aspect, pcm

    def finish(self):
        self.active = False

    def buttons(self):
        return 0


class _Core(HarmlessQtSession):
    def __init__(self, request, *, startup_deadline_ns):
        super().__init__(request)
        self.request = request
        self.input = Joypad()
        self.phase = 'prepared'
        self.av.timing.sample_rate = request.profile.sample_rate_hz
        self.byte = b'empty'

    def effective_options(self):
        return dict(self.request.expected_options)

    def restore_sram(self, payload):
        self.byte = payload

    def serialize_state(self):
        return b'state'

    def unserialize_state(self, data):
        assert data == b'state'
        assert self.byte == b'battery'

    def snapshot_sram(self):
        return b'battery'


class _Box:
    started = 0
    mismatch = False
    diagnostic_error = None

    def __init__(self, template, core, cart):
        self.ticket = TrialTicket(uuid4().hex, str(uuid4()), template.candidate_sha256,
                                  template.sha256, '1'*64, '2'*64, 'play')
        self.unit = 'retrovault-play-' + self.ticket.run_id + '.service'
        self.plan = template.bind(run_id=self.ticket.run_id, runtime_tree_sha256='1'*64,
                                  worker_source_sha256='2'*64, admission_receipt_sha256=self.ticket.sha256)
        self.worker_pid, self.invocation = 42, uuid4().hex
        self.closed = self.overflow = False
        self.stderr = b''
        self.error = None

    def start(self, deadline):
        self.proc, peer = socket.socketpair()
        self.wire = Wire(self.proc.fileno(), self.proc.fileno())

        def run():
            with peer:
                try:
                    desktop_worker.play(Wire(peer.fileno(), peer.fileno()), self.plan, deadline,
                                        session_factory=_Core)
                except Exception as exc:
                    self.error = exc

        self.thread = Thread(target=run, daemon=True)
        self.thread.start()

    def confirm(self, deadline):
        if self.mismatch:
            raise ValueError('Invocation changed')
        type(self).started += 1

    def close(self, deadline, *, abort):
        self.proc.close()
        self.thread.join(2)
        assert not self.thread.is_alive()
        self.closed = True
        if not abort and self.error:
            raise self.error
        return 1 if self.error else 0


@pytest.fixture
def offscreen_runtime(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    monkeypatch.setenv('XDG_DATA_HOME', str(tmp_path))
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(trial, 'Sandbox', _Box)
    monkeypatch.setattr(trial, 'environment', lambda: {})
    monkeypatch.setattr(trial, 'verified_core', lambda *args: b'harmless')
    monkeypatch.setattr(_Box, 'started', 0)
    yield trial.TrialRuntime()
    app.processEvents()


@pytest.fixture
def runtime(offscreen_runtime, monkeypatch):
    monkeypatch.setattr('services.emulators.desktop_player.DesktopPlayer', _Player)
    return offscreen_runtime


@pytest.fixture
def audio_trial(offscreen_runtime, monkeypatch):
    """Keep the real DesktopPlayer and Qt event loop, replace only the audio endpoint."""
    from PyQt6.QtMultimedia import QAudio
    from services.emulators import desktop_player as view

    output = Mock()
    output.id.return_value = b'fixture-bluetooth'
    output.description.return_value = 'Fixture Bluetooth speaker'
    output.isNull.return_value = False
    output.isFormatSupported.return_value = True
    sink = Mock()
    sink.error.return_value = QAudio.Error.NoError
    sink.state.return_value = QAudio.State.ActiveState
    sink.bytesFree.return_value = 19200
    sink.start.return_value.write.side_effect = len
    monkeypatch.setattr(view, 'QMediaDevices', SimpleNamespace(defaultAudioOutput=lambda: output))
    monkeypatch.setattr(view, 'QAudioSink', Mock(return_value=sink))
    try:
        yield offscreen_runtime, output, sink
    finally:
        if offscreen_runtime.process_running():
            offscreen_runtime.shutdown()


def selection(folder, platform):
    data = b'synthetic'
    path = folder / ('game.nes' if platform == NES else 'game.sfc')
    path.write_bytes(data)
    where = str(path)
    return select_direct_candidate(platform, {'rom': where, 'local_file_id': 'edition'},
        ResolvedContent(where, '', where, sha256(data).hexdigest()), entry(platform).artifact)


@pytest.mark.parametrize('platform', [NES, SNES])
def test_full_trial_pair(runtime, tmp_path, platform):
    candidate = selection(tmp_path, platform)
    for second in (False, True):
        result = runtime.launch(candidate)
        assert result['success'], (result, runtime.active_process.box.error if runtime.active_process else None)
        run = runtime.active_process
        assert run.media.frame > 0 and run.media.samples > 0
        if second:
            assert runtime._restored_sram_sha256 == sha256(b'battery').hexdigest()
            assert runtime.load_state(3)
        else:
            assert runtime._restored_sram_sha256 is None
            assert runtime.save_state(3)
        run.player.on_stop()
        runtime.shutdown()
        assert run.box.closed and not run.player.active
        assert json.loads((run.folder/'terminal.json').read_bytes())['error'] is None
        assert json.loads((run.folder/'finalization.json').read_bytes())['verdict']['publication'] == 'PUBLISHED'
    assert _Box.started == 2
    assert not list((runtime.root/'leases').glob('*/active'))


@pytest.mark.parametrize('source', ['library_close', 'app_quit'])
def test_quit_defers_discovery_and_final_save_until_confirmed(audio_trial, tmp_path, source):
    from PyQt6.QtCore import QEvent
    from PyQt6.QtWidgets import QMainWindow
    from services.emulators.session import EmulatorSession
    from ui.main_window import MainWindow

    runtime, _, _ = audio_trial
    session = EmulatorSession(Mock(), managed_libretro=runtime)
    assert runtime.launch(selection(tmp_path, NES))['success']
    session._owner = session.direct
    run = runtime.active_process
    window = MainWindow.__new__(MainWindow)
    QMainWindow.__init__(window)
    window.emulator_session = session
    window.retroarch_launcher = session.retroarch
    window.discovery_jobs = Mock()
    window.process_lifecycle_timer = Mock()
    window.show()

    def attempt():
        if source == 'app_quit':
            event = QEvent(QEvent.Type.Quit)
            assert window.eventFilter(QApplication.instance(), event)
            assert not event.isAccepted()
        else:
            assert not window.close()
        return run.player._exit_dialog

    try:
        dialog = attempt()
        assert dialog is attempt()
        dialog.defaultButton().click()
        assert not run.stopping and session.active_process is run
        window.discovery_jobs.shutdown.assert_not_called()
        assert runtime.save_state(5)
        assert not (run.folder/'terminal.json').exists()
        dialog = attempt()
        next(b for b in dialog.buttons() if b.text() == 'Exit game and quit').click()
        assert not window.isVisible() and run.box.closed
        window.discovery_jobs.shutdown.assert_called_once_with()
        result = json.loads((run.folder/'terminal.json').read_bytes())
        assert result['stop_source'] == source and not result['error']
        final = json.loads((run.folder/'finalization.json').read_bytes())
        assert final['verdict']['publication'] == 'PUBLISHED'
        assert not list((runtime.root/'leases').glob('*/active'))
        # The disposable core requires its published battery on restore.
        assert runtime.launch(selection(tmp_path, NES))['success']
        assert runtime._restored_sram_sha256 == sha256(b'battery').hexdigest()
        assert runtime.load_state(5)
        runtime.shutdown()
    finally:
        window.deleteLater()


def test_elapsed_play_does_not_stop_a_pending_exit_but_worker_loss_does(audio_trial, tmp_path, monkeypatch):
    runtime, _, _ = audio_trial
    assert runtime.launch(selection(tmp_path, NES))['success']
    run = runtime.active_process
    run.player.close()
    assert run.player._exit_dialog.isVisible() and not run.stopping
    with monkeypatch.context() as patch:
        later = trial.monotonic_ns() + 24 * 3600 * 10**9
        patch.setattr(trial, 'monotonic_ns', lambda: later)
        run._tick()
    assert runtime.active_process is run and not run.stopping and not run.fault
    assert run.player._exit_dialog.isVisible()
    run.box.proc.shutdown(socket.SHUT_RDWR)
    assert run.finished.wait(2)
    run._tick()
    with pytest.raises(RuntimeError, match='clean worker terminal'):
        runtime.shutdown()
    assert run.box.closed and run.player._exit_dialog is None
    result = json.loads((run.folder/'terminal.json').read_bytes())
    assert result['stop_source'] == 'worker_finished' and result['error']
    assert json.loads((run.folder/'finalization.json').read_bytes())['verdict']['publication'] == 'WITHHELD'


@pytest.mark.parametrize('platform', [NES, SNES])
def test_state_keys_round_trip_across_trial_sessions(audio_trial, tmp_path, platform):
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest

    runtime, output, _ = audio_trial
    candidate = selection(tmp_path, platform)
    for relaunch in (False, True):
        output.isNull.return_value = relaunch
        assert runtime.launch(candidate)['success']
        run = runtime.active_process
        player = run.player
        player.activateWindow()
        QApplication.processEvents()
        assert player.hasFocus() and player.isActiveWindow()
        assert player.audio_muted is relaunch
        assert player.state_slot == 0
        if relaunch:
            assert runtime._restored_sram_sha256 == sha256(b'battery').hexdigest()

        # An empty slot must not dispatch a worker command, even with slot 99 occupied.
        QTest.keyClick(player, Qt.Key.Key_F8)
        assert player.state_notice and run.sequence == 0
        QTest.keyClick(player, Qt.Key.Key_F6)
        assert player.state_slot == 99
        QTest.keyClick(player, Qt.Key.Key_F7)
        assert player.state_slot == 0
        QTest.keyClick(player, Qt.Key.Key_F6)
        assert player.state_slot == 99 and run.sequence == 0
        selection_notice = player.state_notice
        QTest.keyClick(player, Qt.Key.Key_F8 if relaunch else Qt.Key.Key_F5)
        assert player.state_notice and player.state_notice != selection_notice
        assert run.sequence == 1 and run.input_edges == 0
        receipt = json.loads((run.folder/'state-1.json').read_bytes())
        assert receipt['operation'] == ('LOAD_STATE' if relaunch else 'SAVE_STATE')
        assert receipt['slot'] == 99 and receipt['status'] == 'OK'
        state, = (runtime.root/'saves').glob('*/state-*.bin')
        assert state.name == 'state-99.bin'
        if relaunch:
            assert state.read_bytes() == original
        else:
            original = state.read_bytes()

        assert runtime.stop()
        runtime.shutdown()
        assert run.box.closed and not run.fault
        assert json.loads((run.folder/'finalization.json').read_bytes())['verdict']['publication'] == 'PUBLISHED'


def test_old_player_cannot_write_states_to_new_trial_session(audio_trial, tmp_path):
    runtime, _, _ = audio_trial
    candidate = selection(tmp_path, NES)
    assert runtime.launch(candidate)['success']
    old_action = runtime.active_process.player._on_state
    runtime.shutdown()
    assert runtime.launch(candidate)['success']
    with pytest.raises(ValueError, match='original desktop game'):
        old_action('save', 5)
    assert runtime.active_process.sequence == 0
    assert not list((runtime.root/'saves').glob('*/state-*.bin'))


@pytest.mark.parametrize('platform', [NES, SNES])
def test_bluetooth_loss_then_silent_relaunch_preserves_sram_and_state(audio_trial, tmp_path, platform):
    from PyQt6.QtMultimedia import QAudio
    from PyQt6.QtTest import QTest

    runtime, output, sink = audio_trial
    candidate = selection(tmp_path, platform)
    for relaunch in (False, True):
        result = runtime.launch(candidate)
        assert result['success'], result
        run = runtime.active_process
        player = run.player
        if not relaunch:
            assert not player.audio_muted and player.audio_bytes > 0
            assert runtime._restored_sram_sha256 is None
            output.isNull.return_value = True
            sink.error.return_value = QAudio.Error.IOError
            sink.state.return_value = QAudio.State.StoppedState
            player._pump()
        else:
            # The same output is still unavailable at startup. Establish battery
            # restoration independently before asking the core to load its state.
            assert player.audio_bytes == 0
            assert runtime._restored_sram_sha256 == sha256(b'battery').hexdigest()
        assert player.audio_muted and player.audio_error and not player.error
        frame, dropped = run.media.frame, player.audio_dropped
        for _ in range(100):
            QTest.qWait(5)
            if run.media.frame > frame and player.audio_dropped > dropped:
                break
        assert run.media.frame > frame and player.audio_dropped > dropped
        assert player.isVisible() and player.frames_presented > 0
        assert not run.stopping and not run.fault and runtime.process_running()
        if relaunch:
            assert runtime.load_state(3)
        else:
            assert runtime.save_state(3)
        assert player.audio_muted and not player.error
        assert runtime.stop()
        runtime.shutdown()
        assert run.box.closed and not player.isVisible()
        terminal = json.loads((run.folder/'terminal.json').read_bytes())
        assert terminal['error'] is None and terminal['exit'] == 0 and terminal['sram']
        assert terminal['desktop']['audio_dropped'] > 0
        assert terminal['desktop']['audio_muted'] is True
        assert terminal['desktop']['audio_error']
        assert terminal['desktop']['audio_interruptions'] == 1
        final = json.loads((run.folder/'finalization.json').read_bytes())
        assert final['verdict']['publication'] == 'PUBLISHED'
    sink.start.assert_called_once()
    assert _Box.started == 2 and not list((runtime.root/'leases').glob('*/active'))


def test_muted_session_still_fails_closed_on_invalid_video(audio_trial, tmp_path, monkeypatch):
    runtime, output, sink = audio_trial
    output.isNull.return_value = True
    assert runtime.launch(selection(tmp_path, NES))['success']
    run = runtime.active_process
    assert run.player.audio_muted and not run.player.error
    sink.start.assert_not_called()
    monkeypatch.setattr(run.media, 'take', lambda: ((1, 1, b'xx'), 1.0, b''))
    run._tick()
    with pytest.raises(RuntimeError, match='clean worker terminal'):
        runtime.shutdown()
    assert run.box.closed
    terminal = json.loads((run.folder/'terminal.json').read_bytes())
    assert 'RGB' in terminal['error']
    assert json.loads((run.folder/'finalization.json').read_bytes())['verdict']['publication'] == 'WITHHELD'
    assert not list((runtime.root/'leases').glob('*/active'))


def test_worker_identity_changes_before_startup(runtime, tmp_path, monkeypatch):
    monkeypatch.setattr(_Box, 'mismatch', True)
    result = runtime.launch(selection(tmp_path, NES))
    assert not result['success'] and 'Invocation changed' in result['error']
    assert _Box.started == 0
    assert not list((runtime.root/'sessions').glob('*/start-intent.json'))
    assert not runtime.process_running()
    assert not list((runtime.root/'leases').glob('*/active'))


def test_release_read_failure_recovers_without_second_publication(runtime, tmp_path, monkeypatch):
    assert runtime.launch(selection(tmp_path, NES))['success']
    run = runtime.active_process
    original = run.lease.read_back
    reads = []

    def delayed(ticket, receipt):
        reads.append(receipt)
        if len(reads) == 1:
            raise OSError('Temporary read error')
        return original(ticket, receipt)

    monkeypatch.setattr(run.lease, 'read_back', delayed)
    assert runtime.stop() and run.finished.wait(2)
    assert runtime.process_running() and 'Temporary read error' in runtime.last_error
    assert not runtime.process_running() and runtime.last_error is None
    assert reads == [run.release, run.release]
    assert len(list((runtime.root/'leases').glob('*/*.done'))) == 1
    assert not list((runtime.root/'leases').glob('*/active'))


def test_capture_loss_withholds_save_after_cleanup(runtime, tmp_path):
    assert runtime.launch(selection(tmp_path, NES))['success']
    run = runtime.active_process
    run.box.diagnostic_error = 'Diagnostic pipe error'
    run.player.underruns = 0
    assert runtime.stop()
    run.player.underruns = 1
    with pytest.raises(RuntimeError, match='clean worker terminal'):
        runtime.shutdown()
    assert run.box.closed
    terminal = json.loads((run.folder/'terminal.json').read_bytes())
    assert terminal['diagnostic_error'] == 'Diagnostic pipe error'
    assert terminal['underruns_at_stop'] == 0 and terminal['desktop']['underruns'] == 1
    assert json.loads((run.folder/'finalization.json').read_bytes())['verdict']['publication'] == 'WITHHELD'


def test_media_thread_start_failure_releases_owned_worker(runtime, tmp_path, monkeypatch):
    class RefuseThread(Thread):
        def start(self):
            raise RuntimeError('Media thread unavailable')
    monkeypatch.setattr(trial, 'Thread', RefuseThread)
    result = runtime.launch(selection(tmp_path, NES))
    assert not result['success'] and 'Media thread unavailable' in result['error']
    assert not runtime.process_running()
    assert not list((runtime.root/'leases').glob('*/active'))
    record, = (runtime.root/'sessions').glob('*/finalization.json')
    assert json.loads(record.read_bytes())['verdict']['publication'] == 'WITHHELD'


@pytest.mark.parametrize('drift', [
    dict(pcm=True),dict(frame=0),dict(height=0),dict(width=-1),dict(aspect=float('inf')),
    dict(pcm=4),dict(extra=1),dict(width=1025),
])
def test_media_rejects_invalid_record(drift):
    media = trial._Media()
    row = dict(frame=1, width=1,height=1,aspect=1.0,pcm=0)
    with pytest.raises(ValueError):
        media.ingest({**row,**drift},b'RGB')
    assert media.frame == media.samples == 0


def test_coalescing_retains_order_and_enforces_pcm_budget():
    media = trial._Media()
    row = dict(frame=1, width=1,height=1,aspect=1.0,pcm=4)
    media.ingest(row,b'RGBabcd')
    media.ingest(dict(row,frame=2,width=0,height=0),b'efgh')
    assert media.take() == ((1,1,b'RGB'),1.0,b'abcdefgh')
    with pytest.raises(ValueError):
        media.ingest(row,b'RGBabcd')
    for i in (3, 4):
        media.ingest(dict(row, frame=i, pcm=48000), b'RGB' + bytes([i]) * 48000)
    assert media.peak == media.dropped == 48000
    assert media.take() == ((1, 1, b'RGB'), 1.0, bytes([4]) * 48000)
    with pytest.raises(ValueError, match='Malformed'):
        media.ingest(dict(row, frame=5, pcm=48004), b'RGB' + bytes(48004))
