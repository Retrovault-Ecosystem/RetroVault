"""Qt presentation, input and cleanup without a desktop server, sound card or core."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QFocusEvent, QKeyEvent
from PyQt6.QtMultimedia import QAudio
from PyQt6.QtTest import QTest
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
    player._notice_timer.start(1)
    QTest.qWait(35)
    assert player.grab().toImage() == before and not player.state_notice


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
        runtime._run = SimpleNamespace(plan=SimpleNamespace(request=SimpleNamespace(platform_id=platform)))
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
            self._run = SimpleNamespace(plan=SimpleNamespace(request=SimpleNamespace(platform_id=console)))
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
