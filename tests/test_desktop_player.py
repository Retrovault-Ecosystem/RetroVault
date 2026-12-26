"""Qt presentation, input and cleanup without a desktop server, sound card or core."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QFocusEvent, QKeyEvent
from PyQt6.QtMultimedia import QAudio
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication

from services.emulators import desktop_player as view


@pytest.fixture
def session(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication.instance() or QApplication([])
    device = Mock()
    device.id.return_value = b'disposable'
    device.description.return_value = 'Disposable output'
    device.isNull.return_value = False
    device.isFormatSupported.return_value = True
    sink = Mock()
    sink.error.return_value = QAudio.Error.NoError
    sink.state.return_value = QAudio.State.IdleState
    sink.bytesFree.return_value = 8192
    audio = bytearray()

    def write(block):
        audio.extend(block)
        return len(block)

    sink.start.return_value.write.side_effect = write
    stop = Mock()
    monkeypatch.setattr(view, 'QMediaDevices', SimpleNamespace(defaultAudioOutput=lambda: device))
    monkeypatch.setattr(view, 'QAudioSink', Mock(return_value=sink))
    monkeypatch.setattr(view.inventory, 'snapshot', Mock(return_value=[]))
    state = Mock(return_value=True)
    player = view.DesktopPlayer(title='Fixture', on_stop=stop, on_state=state)
    try:
        yield SimpleNamespace(app=app, player=player, device=device, sink=sink,
                              stop=stop, state=state, audio=audio)
    finally:
        player.finish()
        player.deleteLater()
        app.processEvents()


def exit_button(player):
    dialog = player._exit_dialog
    assert dialog.isVisible()
    assert dialog.defaultButton().text() == 'Keep playing'
    return next(b for b in dialog.buttons() if b.text() == 'Exit game')


def test_slot_shortcuts_share_the_dialog_and_only_dispatch_once(session):
    from ui.library.widgets.save_manager import ManagedSaveStates

    player = session.player
    player.open()
    session.app.processEvents()
    QTest.keyClick(player, Qt.Key.Key_F7)
    assert player.state_slot == 1 and 'Slot 1' in player.state_notice
    dialog = ManagedSaveStates(SimpleNamespace(active_process=SimpleNamespace(player=player)))
    try:
        assert dialog.slot.value() == 1
        dialog.slot.setValue(98)
    finally:
        dialog.close()
    assert player.state_slot == 98
    session.state.assert_not_called()
    QTest.keyClick(player, Qt.Key.Key_F5)
    session.state.assert_called_once_with('save', 98)
    assert 'Slot 98' in player.state_notice and 'saved' in player.state_notice
    session.state.reset_mock()
    QTest.keyClick(player, Qt.Key.Key_F8)
    session.state.assert_called_once_with('load', 98)
    assert 'Slot 98' in player.state_notice and 'loaded' in player.state_notice
    assert player.buttons() == 0


@pytest.mark.parametrize('key', [Qt.Key.Key_F5, Qt.Key.Key_F6, Qt.Key.Key_F7, Qt.Key.Key_F8])
def test_state_keys_ignore_repeats_modifiers_focus_loss_and_stopping(session, key):
    player = session.player
    player.open()
    session.app.processEvents()
    player.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier, '', True))
    QTest.keyClick(player, key, Qt.KeyboardModifier.ControlModifier)
    player.clearFocus()
    QTest.keyClick(player, key)
    player.setFocus()
    QTest.keyClick(player, Qt.Key.Key_Escape)
    exit_button(player).click()
    QTest.keyClick(player, key)
    assert not player.state_notice and player.state_slot == 0
    session.state.assert_not_called()
    session.stop.assert_called_once()


@pytest.mark.parametrize('key,reply,message', [
    (Qt.Key.Key_F5, False, 'Saving unavailable'),
    (Qt.Key.Key_F8, False, 'No state available'),
    (Qt.Key.Key_F5, TimeoutError('unknown receipt'), 'Save not confirmed'),
    (Qt.Key.Key_F8, ValueError('invalid file'), 'Load not confirmed'),
    (Qt.Key.Key_F8, None, 'Load not confirmed'),
])
def test_unconfirmed_state_actions_report_warning_without_retry(session, key, reply, message):
    player = session.player
    session.state.side_effect = [reply]
    player.open()
    session.app.processEvents()
    QTest.keyClick(player, key)
    session.app.processEvents()
    assert message in player.state_notice and 'Slot 0' in player.state_notice
    assert player._notice_warning and not player.error
    session.state.assert_called_once()
    session.stop.assert_not_called()


@pytest.mark.parametrize('fullscreen', [False, True])
def test_state_notice_visible_and_expires_even_on_static_frame(session, fullscreen):
    player = session.player
    player.resize(360, 270)
    player.open()
    if fullscreen:
        QTest.keyClick(player, Qt.Key.Key_F11)
    session.app.processEvents()
    player.present((1, 1, b'abc'), 1, b'')
    before = player.grab().toImage()
    QTest.keyClick(player, Qt.Key.Key_F5)
    assert player._notice_timer.isActive() and player._notice_timer.isSingleShot()
    assert player.grab().toImage() != before
    # Wait for the actual single-shot signal. A fixed sleep can finish
    # before the offscreen Qt event loop gets its next dispatch.
    expired = QSignalSpy(player._notice_timer.timeout)
    player._notice_timer.start(1)
    assert expired.wait(1000) and len(expired) == 1
    assert not player.state_notice and not player._notice_timer.isActive()
    assert player.grab().toImage() == before


def test_frames_keep_aspect_across_resize_duplicate_and_audio_only(session):
    player = session.player
    player.open()
    assert player.audio_device == 'Disposable output'
    fmt = session.device.isFormatSupported.call_args.args[0]
    assert (fmt.sampleRate(), fmt.channelCount(), fmt.bytesPerSample()) == (48000, 2, 2)
    picture = (2, 1, bytes.fromhex('ff0000 0000ff'))
    player.resize(500, 534)
    player.present(picture, 2, b'\x01\x02\x03\x04')
    player.present(picture, 2, b'\x05\x06\x07\x08')
    player.present(None, 2, b'')
    image = player.grab().toImage()
    assert image.pixelColor(100, 30).name() == '#000000'
    assert image.pixelColor(100, 250).name() == '#ff0000'
    assert image.pixelColor(400, 250).name() == '#0000ff'
    player.resize(800, 334)
    assert player.grab().toImage().pixelColor(25, 100).name() == '#000000'
    assert player.frames_presented == 2 and player.paints >= 2
    player.present(None, 3, b'')
    assert player.grab().toImage().pixelColor(25, 100).name() == '#ff0000'
    assert session.audio == bytes(range(1, 9)) and player.audio_bytes == 8
    assert not player.audio_dropped


@pytest.mark.parametrize(('platform', 'core'), [
    (view.VB, 'mednafen_vb'), (view.GBA, 'vba_next'), (view.LYNX, 'mednafen_lynx'),
    (view.GENESIS, 'genesis_plus_gx'), (view.MASTER_SYSTEM, 'gearsystem'),
])
def test_bursty_audio_primes_once_without_holding_video_or_losing_pcm(session, monkeypatch, platform, core):
    now = [1.0]
    monkeypatch.setattr(view, 'monotonic', lambda: now[0])
    player = session.player
    player.platform_id = platform
    player.core_id = core
    player.open()
    session.sink.bytesFree.return_value = 19200
    block = b'0123' * 950
    player.present((1, 1, b'rgb'), 1.0, block)
    assert player.frames_presented == 1 and not session.audio
    now[0] += .020
    player.present(None, 1.0, block)
    assert not session.audio
    now[0] += .020
    player.present(None, 1.0, block)
    assert session.audio == block * 3
    player.present(None, 1.0, b'next')
    assert session.audio == block * 3 + b'next' and not player.audio_dropped
    player._release_output()
    player._check_output()
    player.present(None, 1.0, b'lone')
    assert not session.audio.endswith(b'lone')
    now[0] += .061
    player._pump()
    assert session.audio.endswith(b'nextlone')


@pytest.mark.parametrize('platform', (view.GENESIS, view.MASTER_SYSTEM))
def test_sega_starts_with_headroom_for_the_two_initial_mixer_pulls(session, platform):
    player = session.player
    player.platform_id = platform
    player.open()
    session.sink.bytesFree.return_value = 19200
    prefill = b'NTSC' * 2402
    next_frame = b'game' * 801
    player.present((1, 1, b'rgb'), 1.0, prefill)
    assert player.frames_presented == 1 and not session.audio
    player.present(None, 1.0, next_frame)
    assert session.audio == prefill + next_frame
    assert len(session.audio) - 2 * 1024 * 4 > len(next_frame)
    assert player.audio_dropped == 0


def test_pet_stereo_waits_for_the_fourth_period_without_blocking_video(session, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(view, 'monotonic', lambda: now[0])
    player = session.player
    player.platform_id = view.PET
    player.open()
    session.sink.bytesFree.return_value = 19200
    first = b'1234' * 2784
    period = b'5678' * 960
    player.present((1, 1, b'rgb'), 1.0, first)
    assert player.frames_presented == 1 and not session.audio
    now[0] += .020
    player.present(None, 1.0, period)
    assert session.audio == first + period
    assert len(session.audio) - 2 * 1024 * 4 > len(period)
    player._release_output()
    player._check_output()
    player.present(None, 1.0, first)
    assert session.audio == first + period
    now[0] += .061
    player._pump()
    assert session.audio == first + period + first
    assert not player.audio_dropped


def test_normal_gba_player_keeps_its_existing_latency(session):
    player = session.player
    player.platform_id = view.GBA
    player.core_id = 'mgba'
    player.open()
    session.sink.bytesFree.return_value = 19200
    player.present(None, 1.0, b'0123')
    assert session.audio == b'0123'
    assert not player.audio_dropped


@pytest.mark.parametrize(('system', 'bits'), [(view.VB, (13, 15, 12, 14)),
                                              (view.WS, (10, 11, 13, 12)),
                                              (view.WSC, (10, 11, 13, 12))])
def test_second_pad_maps_keyboard_and_controller_independently(session, system, bits):
    player = session.player
    player.platform_id = system
    player.open()
    session.app.processEvents()
    pad = object.__new__(view._Gamepad)
    pad.lib = Mock()
    pad.handle = 42
    pad.keypad = False
    pad.nintendo64 = False
    pad.secondary = view._RIGHT_STICK[system]
    pad.lib.SDL_GameControllerGetButton.return_value = 0
    for index, (name, bit) in enumerate(zip('JLIK', bits)):
        key = getattr(Qt.Key, 'Key_' + name)
        QTest.keyPress(player, key)
        assert player.buttons() == 1 << bit
        QTest.keyRelease(player, key)
        assert player.buttons() == 0
        values = [0] * 4
        values[2 + index // 2] = 30000 if index % 2 else -30000
        pad.lib.SDL_GameControllerGetAxis.side_effect = lambda _, axis: values[axis]
        assert pad.buttons() == 1 << bit


def test_keymap_focus_and_owned_shutdown(session):
    player = session.player
    player.open()
    session.app.processEvents()
    assert player.hasFocus()
    for bit, name in enumerate(('Z', 'A', 'Shift', 'Return', 'Up', 'Down', 'Left', 'Right',
                                'X', 'S', 'Q', 'W')):
        key = getattr(Qt.Key, 'Key_' + name)
        QTest.keyPress(player, key)
        assert player.buttons() == 1 << bit
        player.keyReleaseEvent(QKeyEvent(QEvent.Type.KeyRelease, key, Qt.KeyboardModifier.NoModifier, '', True))
        assert player.buttons() == 1 << bit
        QTest.keyRelease(player, key)
        assert player.buttons() == 0
    QTest.keyPress(player, Qt.Key.Key_X)
    QTest.keyPress(player, Qt.Key.Key_Right)
    assert player.buttons() == (1 << 8) | (1 << 7)
    player.focusOutEvent(QFocusEvent(QEvent.Type.FocusOut))
    assert not player.buttons()
    QTest.keyClick(player, Qt.Key.Key_F1)
    assert player._help
    QTest.keyClick(player, Qt.Key.Key_F11)
    assert player.isFullScreen()
    QTest.keyClick(player, Qt.Key.Key_F11)
    assert not player.isFullScreen()
    QTest.keyClick(player, Qt.Key.Key_Escape)
    assert not player._help and player._exit_dialog is None
    QTest.keyClick(player, Qt.Key.Key_Escape)
    assert not player.close()
    session.stop.assert_not_called()
    exit_button(player).click()
    assert player.exit_source == 'escape'
    session.stop.assert_called_once_with()
    player.finish()
    player.finish()
    session.sink.reset.assert_called_once_with()
    assert not player.isVisible()
    with pytest.raises(RuntimeError):
        player.open()


def test_native_close_waits_for_owner(session):
    player = session.player
    player.open()
    assert not player.close()
    session.stop.assert_not_called()
    exit_button(player).click()
    assert player.exit_source == 'player_close'
    session.stop.assert_called_once_with()
    assert player.isVisible()
    player.finish()
    assert not player.isVisible()
    session.stop.assert_called_once_with()


def test_explicit_stop_error_is_distinct_from_prior_audio_loss(session):
    player = session.player
    player.open()
    session.stop.side_effect = OSError('Stop receipt missing')
    session.sink.error.return_value = QAudio.Error.IOError
    player._pump()
    assert 'audio output failed' in player.audio_error and not player.error
    session.stop.assert_not_called()
    assert not player.close()
    exit_button(player).click()
    assert 'Stop receipt missing' in player.error and 'audio output failed' in player.audio_error
    assert not player.close()
    session.stop.assert_called_once_with()


@pytest.mark.parametrize('cancel', ['default', 'escape', 'close'])
def test_exit_choice_is_nonblocking_and_cancel_keeps_the_same_game(session, cancel):
    player = session.player
    player.open()
    session.app.processEvents()
    QTest.keyPress(player, Qt.Key.Key_X)
    QTest.keyClick(player, Qt.Key.Key_Escape)
    dialog = player._exit_dialog
    assert not player.close() and player._exit_dialog is dialog
    assert player.buttons() == 0 and player._timer.isActive()
    QTest.keyClick(player, Qt.Key.Key_F5)
    session.state.assert_not_called()
    player.present((1, 1, b'abc'), 1, b'\x01\x02\x03\x04')
    assert player.audio_bytes == 4
    if cancel == 'close':
        dialog.close()
    else:
        QTest.keyClick(dialog, Qt.Key.Key_Return if cancel == 'default' else Qt.Key.Key_Escape)
    session.app.processEvents()
    assert player._exit_dialog is None and player.exit_source is None
    assert player.isVisible() and not player._closing and player.buttons() == 0
    session.stop.assert_not_called()


def test_mandatory_cleanup_dismisses_pending_exit_without_a_second_stop(session):
    player = session.player
    player.open()
    player.close()
    dialog = player._exit_dialog
    player.finish()
    assert not player.isVisible() and not dialog.isVisible()
    assert player._exit_dialog is None and player.exit_source is None
    session.stop.assert_not_called()


@pytest.mark.parametrize('picture,aspect', [
    ((1, 1, b'xx'), 1), ((1, 1, b'xxxx'), 1), ((True, 1, b'xxx'), 1),
    ((1025, 1, b'x'*3075), 1), ((1, 0, b''), 0),
    ((1, 1, b'xxx'), float('nan')), ((1, 1, b'xxx'), -1), ((1, 1, b'xxx'), 1e-300),
])
def test_malformed_frames_never_reach_qt(session, picture, aspect):
    session.player.open()
    with pytest.raises(RuntimeError):
        session.player.present(picture, aspect, b'abcd')
    assert session.player.audio_dropped == 4
    assert not session.audio and session.player.frames_presented == 0


def test_buffer_backpressure_and_short_write(session):
    player, sink = session.player, session.sink
    player.open()
    sink.bytesFree.return_value = 3
    player.present(None, 0, b'abcdefghijkl')
    assert session.audio == b'abc'
    sink.bytesFree.return_value = 0
    player._pump()
    assert session.audio == b'abc'
    sink.bytesFree.return_value = 30
    player._pump()
    assert session.audio == b'abcdefghijkl'
    assert player.audio_bytes == 12 and not player.audio_dropped


def test_blocked_device_cannot_accumulate_unbounded_audio(session):
    player = session.player
    player.open()
    session.sink.bytesFree.return_value = 0
    player.present(None, 0, bytes(48000))
    player.present(None, 0, bytes(4))
    assert player.audio_muted and player._pcm.bytes == 0 and not player.error
    assert player.audio_dropped == 48004
    session.stop.assert_not_called()
    player.finish()
    assert player.audio_dropped == 48004


def test_output_open_failure_is_not_silent(session):
    session.sink.start.return_value = None
    session.player.open()
    assert session.player.audio_muted and 'could not start' in session.player.audio_error
    session.sink.reset.assert_called_once_with()
    assert session.player.isVisible() and not session.player.error
    session.stop.assert_not_called()
    with pytest.raises(RuntimeError, match='exactly one'):
        session.player.open()


def test_output_write_failure_retains_dropped_bytes_exactly_once(session):
    session.sink.start.return_value.write.side_effect = lambda data: -1
    session.player.open()
    session.player.present(None, 0, bytes(32))
    assert session.player.audio_muted and 'write failure' in session.player.audio_error
    assert not session.player.error
    session.stop.assert_not_called()
    session.player.finish()
    assert session.player.audio_dropped == 32
    assert session.player.audio_bytes == 0


def test_audio_never_active_mutes_only_sound(session, monkeypatch):
    player = session.player
    player.open()
    monkeypatch.setattr(view, 'monotonic', lambda: 1)
    player.present(None, 0, bytes(20))
    monkeypatch.setattr(view, 'monotonic', lambda: 3)
    player._pump()
    assert 'never became active' in player.audio_error and player.audio_muted
    session.stop.assert_not_called()


@pytest.mark.parametrize('failure', ['none', 'suspend', 'resume', 'unavailable', 'save'])
def test_large_state_audio_hold_preserves_single_dispatch_and_save_result(session, failure):
    player, sink = session.player, session.sink
    player.open()
    sink.state.return_value = QAudio.State.ActiveState
    invoke = Mock(return_value=True)
    if failure in ('suspend', 'resume'):
        getattr(sink, failure).side_effect = RuntimeError('Device disconnected')
    if failure == 'unavailable':
        player._mute('Missing output')
    if failure == 'save':
        invoke.side_effect = TimeoutError('Ambiguous save')
        with pytest.raises(TimeoutError, match='Ambiguous save'):
            player.during_state_transfer('SAVE_STATE', 3, invoke)
    else:
        assert player.during_state_transfer('SAVE_STATE', 3, invoke) is True
    invoke.assert_called_once_with('SAVE_STATE', 3)
    assert sink.suspend.call_count == (failure != 'unavailable')
    assert sink.resume.call_count == (failure not in ('unavailable', 'suspend'))
    assert player.audio_muted == (failure in ('unavailable', 'suspend', 'resume'))
    session.stop.assert_not_called()


def test_state_transfer_never_resumes_a_detached_sink(session):
    player = session.player
    player.open()
    session.sink.state.return_value = QAudio.State.ActiveState

    def load(operation, slot):
        player._mute('Output removed')
        return False

    assert player.during_state_transfer('LOAD_STATE', 1, load) is False
    session.sink.resume.assert_not_called()
    assert player.audio_muted


def test_three_distinct_audio_underruns_retire_only_the_sink(session):
    player = session.player
    player.open()
    update = session.sink.stateChanged.connect.call_args.args[0]
    update(QAudio.State.IdleState)
    assert not player.underruns
    for _ in range(3):
        update(QAudio.State.ActiveState)
        update(QAudio.State.IdleState)
        update(QAudio.State.IdleState)
    player._pump()
    player._pump()
    assert player.underruns == 3 and 'underruns' in player.audio_error and player.audio_muted
    session.stop.assert_not_called()


def test_device_returns_after_silent_start_and_failed_open(session, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(view, 'monotonic', lambda: clock[0])
    player = session.player
    session.device.isNull.return_value = True
    player.open()
    assert player.audio_muted and player.isVisible()
    view.QAudioSink.assert_not_called()
    session.device.isNull.return_value = False
    session.device.isFormatSupported.return_value = False
    clock[0] = 1.1
    player._pump()
    assert '48 kHz' in player.audio_error
    session.device.isFormatSupported.return_value = True
    view.QAudioSink.side_effect = [OSError('Output busy'), session.sink]
    clock[0] = 2.2
    player._pump()
    for _ in range(100):
        player.present(None, 1, b'gone')
        player._pump()
    assert player.audio_muted and player.audio_error == 'Output busy'
    assert view.QAudioSink.call_count == 1
    clock[0] = 3.3
    player._pump()
    player.present(None, 1, b'live')
    assert session.audio == b'live' and player.audio_dropped == 400
    assert player.audio_interruptions == player.audio_recoveries == 1
    assert not player.audio_muted and not player.error
    session.stop.assert_not_called()


@pytest.mark.parametrize('failure', ['removed', 'stopped', 'suspended', 'io', 'write', 'destroyed'])
def test_disconnect_discards_stale_pcm_and_reopens_same_id(session, monkeypatch, failure):
    clock = [0.0]
    monkeypatch.setattr(view, 'monotonic', lambda: clock[0])
    player, old = session.player, session.sink
    player.open()
    session.app.processEvents()
    stale = old.stateChanged.connect.call_args.args[0]
    old.bytesFree.return_value = 3
    player.present(None, 1, b'12345678')
    assert player.audio_bytes == 3
    if failure == 'removed':
        session.device.isNull.return_value = True
        clock[0] = 1.25
    elif failure == 'stopped':
        old.state.return_value = QAudio.State.StoppedState
    elif failure == 'suspended':
        old.state.return_value = QAudio.State.SuspendedState
    elif failure == 'io':
        old.error.return_value = QAudio.Error.IOError
    elif failure == 'write':
        old.start.return_value.write.side_effect = OSError('Speaker disconnected')
    else:
        old.bytesFree.side_effect = RuntimeError('Qt object deleted')
        old.reset.side_effect = RuntimeError('Qt object deleted')
    player._pump()
    assert player.audio_muted and player.audio_dropped == 5 and player._pcm.bytes == 0
    assert not player.error and player.isVisible()
    old.deleteLater.assert_called_once_with()
    if failure == 'destroyed':
        assert player.audio_cleanup_error == 'Qt object deleted'
    QTest.keyPress(player, Qt.Key.Key_X)
    assert player.buttons() == 256
    QTest.keyRelease(player, Qt.Key.Key_X)
    player.present((1, 1, b'RGB'), 1, b'lost')
    assert player.frames_presented == 1 and player.buttons() == 0
    assert session.audio == b'123' and player.audio_dropped == 9
    new = Mock()
    new.error.return_value = QAudio.Error.NoError
    new.state.return_value = QAudio.State.IdleState
    new.bytesFree.return_value = 4096
    new.start.return_value.write.side_effect = len
    view.QAudioSink.return_value = new
    session.device.isNull.return_value = False
    clock[0] += 1.1
    player._pump()
    stale(QAudio.State.ActiveState)
    stale(QAudio.State.IdleState)
    assert player.underruns == 0 and not player._active
    player.present(None, 1, b'next')
    new.start.return_value.write.assert_called_once_with(b'next')
    assert not player.audio_muted and player.audio_bytes == 7
    assert player.audio_interruptions == player.audio_recoveries == 1
    session.stop.assert_not_called()
    player.finish()
    clock[0] += 3
    player._pump()
    assert view.QAudioSink.call_count == 2
    old.reset.assert_called_once_with()
    new.reset.assert_called_once_with()


def test_new_default_while_old_device_is_healthy(session, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(view, 'monotonic', lambda: clock[0])
    player = session.player
    player.open()
    session.device.id.return_value = b'new-output'
    session.device.description.return_value = 'New output'
    clock[0] += 1.1
    player._pump()
    assert player.audio_device == 'New output' and view.QAudioSink.call_count == 2
    session.sink.reset.assert_called_once_with()
    assert not player.audio_muted and not player.error
    session.stop.assert_not_called()


@pytest.mark.parametrize('payload', [b'bad', bytes(48004), None])
def test_muted_player_still_rejects_malformed_pcm(session, payload):
    session.device.isNull.return_value = True
    session.player.open()
    with pytest.raises(RuntimeError, match='PCM'):
        session.player.present(None, 1, payload)
    assert session.player.error


def test_gamepad_explicit_pairing_positions_and_disconnect(session, monkeypatch):
    player = session.player
    player.open()
    session.app.processEvents()
    view.inventory.snapshot.assert_not_called()
    view.inventory.snapshot.return_value = [dict(index=4, instance=12, standardized=True)]
    lib = Mock()
    lib.SDL_GameControllerOpen.return_value = 23
    lib.SDL_JoystickInstanceID.return_value = 12
    lib.SDL_GameControllerGetAttached.return_value = True
    lib.SDL_GameControllerGetButton.side_effect = lambda _, button: button in (0, 1, 4)
    lib.SDL_GameControllerGetAxis.side_effect = lambda _, axis: -25000 if axis == 0 else 0
    monkeypatch.setattr(view.inventory, 'lib', lib)
    QTest.keyClick(player, Qt.Key.Key_F2)
    assert player.buttons() == 1 | (1 << 8) | (1 << 2) | (1 << 6)
    lib.SDL_GameControllerGetAttached.return_value = False
    assert player.buttons() == 0
    lib.SDL_GameControllerClose.assert_called_once_with(23)
    lib.SDL_JoystickInstanceID.return_value = 13
    QTest.keyClick(player, Qt.Key.Key_F2)
    assert player.buttons() == 0
    assert lib.SDL_GameControllerClose.call_count == 2


@pytest.mark.parametrize('platform', ['platform.nintendo.nes', 'platform.nintendo.snes'])
def test_classic_frame_surrounds_real_player_paint_without_distorting_video(session, platform):
    from ui.widgets.media_preview import Bezel

    player = session.player
    decoration = Bezel.saved(platform, 'classic')
    player.set_desktop_frame(decoration)
    player.resize(960, 574)
    pixel = bytes((28, 207, 71))
    player._video((256, 224, pixel * (256 * 224)), 4/3)
    screen = player.grab().toImage()
    game = (28, 207, 71)
    def is_game(x, y):
        return screen.pixelColor(x, y).getRgb()[:3] == game

    center = decoration.opening.center()
    cx, cy = center.x() // 2, center.y() // 2
    assert is_game(cx, cy)
    width = sum(is_game(x, cy) for x in range(960))
    height = sum(is_game(cx, y) for y in range(540))
    assert abs(width - height * 4 / 3) <= 1
    assert 360 <= height <= decoration.opening.height()/2 + 1
    assert width <= decoration.opening.width()/2 + 1
    assert not is_game(10, cy) and not is_game(cx, 5)
    assert screen.pixelColor(cx, 5).getRgb()[:3] != (0, 0, 0)
    player.set_desktop_frame(None)
    screen = player.grab().toImage()
    assert is_game(cx, 5)
    assert sum(is_game(x, cy) for x in range(960)) == 720
    assert player.frames_presented == 1
    session.state.assert_not_called()


@pytest.mark.parametrize('style', ['classic', 'theme.ember', 'theme.lagoon', 'theme.midnight', 'theme.violet'])
def test_fullscreen_toggle_with_and_without_decoration_keeps_pixels_and_slots(session, style):
    from services.media_paks import NES
    from ui.widgets.media_preview import Bezel
    player = session.player
    player.set_desktop_frame(Bezel.saved(NES, style))
    player.start_fullscreen = True
    player.open()
    session.app.processEvents()
    assert player.isFullScreen()
    pixel = (38, 212, 12)
    player._video((256, 224, bytes(pixel)*(256*224)), 4/3)

    def field():
        screen = player.grab().toImage()
        midx, midy = screen.width()//2, screen.height()//2
        def game_at(x, y):
            return screen.pixelColor(x, y).getRgb()[:3] == pixel
        assert game_at(midx, midy)
        width = sum(game_at(x, midy) for x in range(screen.width()))
        height = sum(game_at(midx, y) for y in range(screen.height()))
        assert abs(width - height * 4/3) <= 1
        return width

    decorated = field()
    QTest.keyClick(player, Qt.Key.Key_F10)
    assert field() > decorated
    QTest.keyClick(player, Qt.Key.Key_F10)
    assert field() == decorated
    QTest.keyClick(player, Qt.Key.Key_F11)
    assert not player.isFullScreen() and not player._hide_decoration
    assert player.frames_presented == 1 and player.state_slot == 0
    session.state.assert_not_called()
    session.stop.assert_not_called()


def test_frame_choice_is_bound_to_the_profiled_console_and_only_applies_on_next_launch(session, tmp_path, monkeypatch):
    from services.emulators.trial_runtime import TrialRuntime
    from services.media_paks import NES, SNES

    monkeypatch.setenv('XDG_DATA_HOME', str(tmp_path))
    runtime = TrialRuntime()
    original = object()
    runtime.set_desktop_frame(NES, original)
    runtime.set_desktop_fullscreen(NES, True)
    runtime.set_desktop_frame(SNES, object())
    runtime.set_desktop_frame(SNES, None)
    windows = []

    def create(platform):
        request = SimpleNamespace(platform_id=platform, profile=SimpleNamespace(core_id='fceumm'))
        runtime._run = SimpleNamespace(plan=SimpleNamespace(request=request))
        window = runtime._create_player(title='Mock', on_stop=session.stop)
        windows.append(window)
        return window

    try:
        second = create(SNES)
        assert second._decoration is None and not second.start_fullscreen
        first = create(NES)
        assert first._decoration is original and first.start_fullscreen
        runtime.set_desktop_fullscreen(NES, False)
        runtime.set_desktop_frame(NES, None)
        new = create(NES)
        assert new._decoration is None and not new.start_fullscreen
        assert first._decoration is original and first.start_fullscreen
    finally:
        for window in windows:
            window.finish()
            window.deleteLater()
        session.app.processEvents()


def test_display_prepared_before_start_bound_to_edition_and_discarded_on_failure(session, tmp_path, monkeypatch):
    from services.emulators.trial_runtime import TrialRuntime
    from services.libretro_runtime.core_selection import DirectCoreCandidate
    from services.libretro_runtime.library_runtime import ManagedLibraryRuntime
    from services.media_paks import NES, SNES

    monkeypatch.setenv('XDG_DATA_HOME', str(tmp_path))
    runtime = TrialRuntime()
    default, special = object(), object()
    runtime.set_desktop_frame(NES, default)
    provider = Mock(return_value=(special, True))
    runtime.set_desktop_display_provider(provider)
    test_candidate = DirectCoreCandidate(NES, 'one', Mock(), Mock())

    def inspect(self, candidate):
        provider.assert_called_once_with(NES, 'one', default, False)
        for console, edition, frame, full in (
                (NES, 'one', special, True), (SNES, 'one', None, False), (NES, 'two', default, False)):
            request = SimpleNamespace(platform_id=console, profile=SimpleNamespace(core_id='fceumm'))
            self._run = SimpleNamespace(plan=SimpleNamespace(request=request))
            player = self._create_player(title='Test', on_stop=session.stop, edition=edition)
            try:
                assert player._decoration is frame and player.start_fullscreen is full
            finally:
                player.finish()
                player.deleteLater()
                self._run = None
        raise ValueError('mock refusal')

    monkeypatch.setattr(ManagedLibraryRuntime, 'launch', inspect)
    with pytest.raises(ValueError, match='mock refusal'):
        runtime.launch(test_candidate)
    assert runtime._prepared_display is None
    session.state.assert_not_called()

def test_ds_uses_lower_screen_only_and_keeps_a_fast_tap(session):
    from PyQt6.QtCore import QPointF, QRect

    p = session.player
    p.platform_id = view.NDS
    p.open()
    session.app.processEvents()
    p._drawn_area = QRect(73, 19, 512, 768)
    for x, y in [(73, 402), (72.9, 403), (585, 403), (73, 787), (0, 0)]:
        assert p._touch_at(QPointF(x, y)) is None
    assert p._touch_at(QPointF(73, 403)) == (0, 0)
    assert p._touch_at(QPointF(584.9, 786.7)) == (255, 191)
    event = Mock()
    event.position.return_value = QPointF(329, 595)
    event.buttons.return_value = event.button.return_value = Qt.MouseButton.LeftButton
    p.mousePressEvent(event)
    p.mouseReleaseEvent(event)
    assert p.stylus() == (128, 96) and p.stylus() is None
    p.mousePressEvent(event)
    p.stylus()
    event.position.return_value = QPointF(75, 411)
    p.mouseMoveEvent(event)
    assert p.stylus() == (1, 4)
    p.focusOutEvent(QFocusEvent(QEvent.Type.FocusOut))
    assert p.stylus() is None
    p._help = True
    p.mousePressEvent(event)
    assert p.stylus() is None
    p._help = False
    assert p.stylus() is None


def test_ds_clock_polls_latest_drag_without_losing_release_or_leaking_to_other_cores():
    from services.libretro_runtime.input import Joypad
    from services.libretro_runtime.worker_clock import CoreClock

    make = Mock()
    clock = CoreClock(make, SimpleNamespace(platform_id=view.NDS), Mock())
    other = CoreClock(make, SimpleNamespace(platform_id=view.NES), Mock())
    for bad in ([0, 192], [256, 0], [-1, 0], [True, 1], [1.0, 0], [1], (1, 2)):
        with pytest.raises(ValueError, match='stylus'):
            clock.queue_touch(bad)
    with pytest.raises(ValueError, match='stylus'):
        other.queue_touch(None)
    pad = Joypad()
    core = Mock()
    core.input = pad
    core.run_frame.side_effect = pad.poll
    move = [3, 4]
    for point in ([1, 2], move, None, [255, 191]):
        clock.queue_touch(point)
    move[0] = 400
    for expected in [(3, 4), None, (255, 191)]:
        assert clock._produce(core)
        assert pad.touch == expected
        assert pad.state(0, 6, 0, 2) == int(expected is not None)
        assert pad.state(1, 6, 0, 2) == pad.state(0, 6, 1, 2) == 0
        if expected:
            x = (pad.state(0, 6, 0, 0)+32768)*256//65536
            y = pad.state(0, 6, 0, 1)*384//65536
            assert (x, y) == expected
    pad.clear()
    assert pad.state(0, 6, 0, 2) == 0
    for _ in range(4):
        clock.queue_touch([0, 0])
        clock.queue_touch(None)
    with pytest.raises(ValueError, match='Too many'):
        clock.queue_touch([1, 2])
    make.assert_not_called()


def test_n64_stick_and_dpad_are_independent_and_release_on_focus_loss(session, monkeypatch):
    p = session.player
    p.platform_id = view.N64
    monkeypatch.setattr(p, 'hasFocus', lambda: True)
    monkeypatch.setattr(p, 'isActiveWindow', lambda: True)
    for key in (Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_A, Qt.Key.Key_X, Qt.Key.Key_I):
        QTest.keyPress(p, key)
    assert p.stick() == (32767, -32767)
    assert p.buttons() == (1 << 6) | 1 | (1 << 9)
    QTest.keyPress(p, Qt.Key.Key_Left)
    assert p.stick() == (0, -32767)
    QTest.keyRelease(p, Qt.Key.Key_Left)
    assert p.stick() == (32767, -32767)
    p.focusOutEvent(QFocusEvent(QEvent.Type.FocusOut))
    assert p.stick() == (0, 0) and p.buttons() == 0


def test_n64_analog_snapshot_uses_one_poll_and_only_one_controller():
    from services.libretro_runtime.input import Joypad
    from services.libretro_runtime.worker_clock import CoreClock

    clock = CoreClock(Mock(), SimpleNamespace(platform_id=view.N64), Mock())
    other = CoreClock(Mock(), SimpleNamespace(platform_id=view.NES), Mock())
    with pytest.raises(ValueError, match='analog'):
        other.queue_stick(0, [0, 0])
    for bad in ([0, 32768], [-32769, 0], [True, 1], [1.0, -1], [1], (1, 0), None):
        with pytest.raises(ValueError, match='analog'):
            clock.queue_stick(0, bad)
    pad = Joypad()
    core = Mock(input=pad)
    core.run_frame.side_effect = pad.poll
    axes = [-32768, 32767]
    clock.queue_stick(65535, [0, 0])
    clock.queue_stick(3, axes)
    axes[0] = 0
    assert clock._produce(core)
    assert pad.polled_mask() == 3
    assert (pad.state(0, 5, 0, 0), pad.state(0, 5, 0, 1)) == (-32768, 32767)
    assert pad.state(1, 5, 0, 0) == pad.state(0, 5, 1, 0) == pad.state(0, 5, 0, 2) == 0
    pad.clear()
    assert not pad.polled_mask() and not pad.state(0, 5, 0, 0)


@pytest.mark.parametrize('platform,core,labels,keys', [
    (view.ATARI_5200, 'atari800', ('Fire 1', 'Keypad'), {'Z': 0, 'X': 8, '2': 12, '3': 13, '7': 14}),
    (view.NDS, 'desmume', ('Blow', 'Close lid'), {'C': 12, 'M': 14}),
    (view.NDS, 'melonds', ('Blow', 'Close lid'), {'C': 14, 'M': 12}),
    (view.TVC, 'ep128emu_core', ('S   Fire', 'Show layout'), {'S': 9, '2': 12, '3': 13, 'L': 14}),
    (view.JAGUAR, 'virtualjaguar', ('Option', 'Keypad'), {str(n): 9 + n for n in range(7)}),
    (view.SG1000, 'bluemsx', ('X   Button 1',), {'Z': 0, 'X': 8}),
    (view.SG1000, 'gearsystem', ('Z   Button 1',), {'Z': 0, 'X': 8}),
    (view.MASTER_SYSTEM, 'genesis_plus_gx', ('Pause', 'Z   Button 1'), {'Z': 0, 'X': 8}),
    (view.GENESIS, 'genesis_plus_gx', ('Button A', 'Button C'), {'A': 1, 'Z': 0, 'X': 8}),
    (view.ZX_SPECTRUM, 'fuse', ('X   Fire', 'Keyboard'), {'X': 8, 'Q': 10}),
    (view.ZX81, '81', ('Z   Key 0',), {'Z': 0}),
    (view.VECTREX, 'vecx', ('X Z S A',), {'X': 8, 'Z': 0, 'S': 9, 'A': 1}),
])
def test_input_help_and_mapped_keys(session, monkeypatch, platform, core, labels, keys):
    player = session.player
    player.platform_id, player.core_id = platform, core
    monkeypatch.setattr(player, 'hasFocus', lambda: True)
    monkeypatch.setattr(player, 'isActiveWindow', lambda: True)
    assert all(label in player._control_help() for label in labels)
    for name, bit in keys.items():
        key = getattr(Qt.Key, 'Key_' + name)
        QTest.keyPress(player, key)
        assert player.buttons() == 1 << bit
        QTest.keyRelease(player, key)
        assert player.buttons() == 0


def test_ds_shortcuts_follow_selected_player(session):
    player = session.player
    player.platform_id = view.NDS
    for core in ('noods', 'melonds'):
        player.core_id = core
        assert 'stylus' in player._control_help()
        assert player._key_map()[Qt.Key.Key_X] == 8
        assert ('Close lid' in player._control_help()) == (core == 'melonds')
        for key in (Qt.Key.Key_C, Qt.Key.Key_M):
            assert (key in player._key_map()) == (core == 'melonds')


def test_n64_standard_pad_keeps_analog_values_and_maps_secondary_stick():
    pad = object.__new__(view._Gamepad)
    pad.lib, pad.handle, pad.nintendo64 = Mock(), object(), True
    pad.lib.SDL_GameControllerGetAxis.side_effect = lambda _, k: (928, -392, -16385, 16384, 17199, 0)[k]
    pad.lib.SDL_GameControllerGetButton.side_effect = lambda _, k: k in (0, 6, 9, 12)
    assert pad.buttons() == 1 | (1 << 3) | (1 << 2) | (1 << 5) | (1 << 10) | (1 << 12)
    assert pad.stick == (928, -392)
    pad.lib.SDL_GameControllerGetAttached.return_value = False
    with pytest.raises(OSError):
        pad.buttons()

