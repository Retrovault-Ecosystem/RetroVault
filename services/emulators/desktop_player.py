"""Foreground Qt display and sound for the isolated, single-player Library worker.

Only bounded RGB/PCM buffers reach Qt. No cartridge, native core, or save file
is opened here. Interactive exits require a choice before the session owner stops.
"""
import ctypes as C
import math
from time import monotonic

from PyQt6.QtCore import Qt, QRect, QTimer
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices
from PyQt6.QtWidgets import QMessageBox, QWidget

from services.input.devices import inventory
from services.libretro_runtime.audio import PCMQueue
from services.libretro_runtime.models import Limits
from services.libretro_runtime.save_limits import MAX_STATE_SLOT


_LIMITS = Limits()
_AUDIO_ERRORS = (OSError, RuntimeError, ValueError, TypeError, OverflowError)
_OUTPUT_CHECK_SECONDS = 1.0
_STATE_KEYS = (Qt.Key.Key_F5, Qt.Key.Key_F6, Qt.Key.Key_F7, Qt.Key.Key_F8)
_KEYS = {
    Qt.Key.Key_Z: 0, Qt.Key.Key_A: 1, Qt.Key.Key_Shift: 2, Qt.Key.Key_Return: 3,
    Qt.Key.Key_Up: 4, Qt.Key.Key_Down: 5, Qt.Key.Key_Left: 6, Qt.Key.Key_Right: 7,
    Qt.Key.Key_X: 8, Qt.Key.Key_S: 9, Qt.Key.Key_Q: 10, Qt.Key.Key_W: 11,
}
# SDL_GameControllerButton in RetroPad bit order. Use physical face positions.
_PAD = (0, 2, 4, 6, 11, 12, 13, 14, 1, 3, 9, 10)


class _Gamepad:
    """Explicit, non-exclusive pairing to one SDL standard controller."""

    def __init__(self):
        devices = [d for d in inventory.snapshot() if d['standardized']]
        if not devices:
            raise ValueError('No SDL gamepad found')
        device = devices[0]
        lib = self.lib = inventory.lib
        for name, args, result in (
            ('Open', [C.c_int], C.c_void_p), ('Close', [C.c_void_p], None),
            ('Update', [], None), ('GetAttached', [C.c_void_p], C.c_int),
            ('GetButton', [C.c_void_p, C.c_int], C.c_uint8),
            ('GetAxis', [C.c_void_p, C.c_int], C.c_int16),
            ('GetJoystick', [C.c_void_p], C.c_void_p),
        ):
            fn = getattr(lib, 'SDL_GameController' + name)
            fn.argtypes, fn.restype = args, result
        lib.SDL_JoystickInstanceID.argtypes = [C.c_void_p]
        lib.SDL_JoystickInstanceID.restype = C.c_int32
        self.handle = lib.SDL_GameControllerOpen(device['index'])
        if not self.handle:
            raise ValueError('Cannot open gamepad')
        stick = lib.SDL_GameControllerGetJoystick(self.handle)
        if not stick or device['instance'] < 0 or lib.SDL_JoystickInstanceID(stick) != device['instance']:
            self.close()
            raise ValueError('Gamepad changed during pairing')

    def close(self):
        if self.handle:
            self.lib.SDL_GameControllerClose(self.handle)
            self.handle = None

    def buttons(self):
        self.lib.SDL_GameControllerUpdate()
        if not self.lib.SDL_GameControllerGetAttached(self.handle):
            raise OSError('Gamepad disconnected')
        mask = sum(1 << bit for bit, key in enumerate(_PAD)
                   if self.lib.SDL_GameControllerGetButton(self.handle, key))
        for axis, negative, positive in ((0, 6, 7), (1, 4, 5)):
            value = self.lib.SDL_GameControllerGetAxis(self.handle, axis)
            if abs(value) > 16384:
                mask |= 1 << (negative if value < 0 else positive)
        return mask


class DesktopPlayer(QWidget):
    """Single-use presenter. Call all methods from the Qt thread only."""

    def __init__(self, *, title, on_stop, on_state=None):
        super().__init__()
        self.setWindowTitle(f'RetroVault · {title}')
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(360, 270)
        self.resize(900, 704)
        self._on_stop = on_stop
        self._on_state = on_state
        self.state_slot = 0
        self.state_notice = ''
        self._notice_warning = False
        self._notice_timer = QTimer(self)
        self._notice_timer.setSingleShot(True)
        self._notice_timer.timeout.connect(self._clear_notice)
        self._opened = self._closing = self._finished = False
        self._exit_dialog = None
        self.exit_source = None
        self._help = False
        self._keys = 0
        self._pad = None
        self._pad_text = 'F2  Connect gamepad'
        self._picture = self._image = None
        self._decoration = None
        self.start_fullscreen = False
        self._hide_decoration = False
        self._aspect = 4 / 3
        self._sink = self._device = None
        self._output_id = None
        self._next_probe = 0.0
        self._pcm = PCMQueue(_LIMITS.audio_frames)
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._pump)
        self._active = self._idle = False
        self._first_write = None
        self._initial_underruns = 0
        self.audio_muted = False
        self.audio_error = self.audio_cleanup_error = ''
        self.audio_interruptions = self.audio_recoveries = 0
        self.audio_device = self.error = ''
        self.frames_presented = self.paints = 0
        self.audio_bytes = self.audio_dropped = self.underruns = 0

    def open(self):
        if self._opened or self._finished:
            raise RuntimeError('A desktop player receives exactly one session.')
        self._opened = True
        self._pump()
        self._timer.start(8)
        if self.start_fullscreen:
            self.showFullScreen()
        else:
            self.show()
        self.setFocus()

    def _release_output(self):
        # Detach first. reset() can itself emit stateChanged, and device removal
        # can invalidate the Qt objects before the next GUI tick.
        sink, self._sink = self._sink, None
        self._device = self._output_id = None
        self._active = self._idle = False
        self._first_write = None
        self.audio_dropped += self._pcm.bytes
        self._pcm = PCMQueue(_LIMITS.audio_frames)
        if sink is not None:
            try:
                sink.reset()
            except _AUDIO_ERRORS as exc:
                self.audio_cleanup_error = str(exc)[:256]
            try:
                sink.deleteLater()
            except _AUDIO_ERRORS as exc:
                self.audio_cleanup_error = str(exc)[:256]

    def _mute(self, reason):
        if self._sink is not None:
            self._release_output()
        self._next_probe = monotonic() + _OUTPUT_CHECK_SECONDS
        self.audio_error = str(reason)[:256] or 'Desktop audio unavailable.'
        if not self.audio_muted:
            self.audio_muted = True
            self.audio_interruptions += 1
            self.update()

    def _check_output(self):
        output = QMediaDevices.defaultAudioOutput()
        if output.isNull():
            raise RuntimeError('No desktop audio output.')
        output_id = bytes(output.id())
        if self._sink is not None and self._output_id == output_id:
            return
        fmt = QAudioFormat()
        fmt.setSampleRate(48000)
        fmt.setChannelCount(2)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not output.isFormatSupported(fmt):
            raise RuntimeError('The desktop output does not support 48 kHz stereo PCM16.')
        if self._sink is not None:
            self._release_output()
        self._initial_underruns = self.underruns
        sink = self._sink = QAudioSink(output, fmt, self)
        sink.setBufferSize(19200)  # 100 ms. No system mixer changes.
        sink.setVolume(0.25)
        sink.stateChanged.connect(lambda state: self._audio_state(sink, state))
        self._device = sink.start()
        if (self._device is None or sink.error() != QAudio.Error.NoError
                or sink.state() in (QAudio.State.StoppedState, QAudio.State.SuspendedState)):
            raise RuntimeError('The selected desktop sound output could not start.')
        self._output_id = output_id
        self.audio_device = output.description()
        if self.audio_muted:
            self.audio_muted = False
            self.audio_recoveries += 1
            self.update()

    def _audio_state(self, sink, state):
        if sink is not self._sink or self._finished:
            return
        if state == QAudio.State.ActiveState:
            self._active, self._idle = True, False
        elif state == QAudio.State.IdleState and self._active and not self._idle:
            self._idle = True
            self.underruns += 1

    def _drain(self):
        if (self._sink.error() != QAudio.Error.NoError
                or self._sink.state() in (QAudio.State.StoppedState, QAudio.State.SuspendedState)):
            raise RuntimeError('Desktop audio output failed.')
        if self.underruns - self._initial_underruns >= 3:
            raise RuntimeError('Three desktop audio underruns.')
        pending = self._pcm.bytes
        if pending:
            try:
                self._pcm.drain(self._device, self._sink.bytesFree())
            finally:
                self.audio_bytes += pending - self._pcm.bytes
            if self._first_write is None:
                self._first_write = monotonic()
        if self._first_write is not None and not self._active and monotonic() - self._first_write >= 2:
            raise RuntimeError('Desktop audio never became active.')

    def _pump(self):
        if not self._opened or self._closing or self._finished:
            return
        try:
            now = monotonic()
            if now >= self._next_probe:
                self._next_probe = now + _OUTPUT_CHECK_SECONDS
                self._check_output()
            if self._sink is not None:
                self._drain()
        except _AUDIO_ERRORS as exc:
            self._mute(exc)

    def present(self, picture, aspect, pcm):
        if not self._opened or self._finished:
            raise RuntimeError('Desktop player is offline.')
        if self._closing:
            if type(pcm) is bytes:
                self.audio_dropped += len(pcm)
            return
        try:
            # Validate worker data even when no audio hardware is available.
            if type(pcm) is not bytes or len(pcm) % 4 or len(pcm) > self._pcm.capacity:
                raise ValueError('Invalid or oversized stereo PCM block')
            if picture is not None:
                self._video(picture, aspect)
            elif self._picture is not None and aspect != self._aspect:
                # A repeated RGB buffer can still carry a new display aspect.
                self._video(self._picture, aspect)
        except (OSError, RuntimeError, ValueError) as exc:
            if type(pcm) is bytes:
                self.audio_dropped += len(pcm)
            self.error = str(exc)
            raise RuntimeError(self.error) from exc
        if self._sink is None:
            self.audio_dropped += len(pcm)
            return
        queued = False
        try:
            self._drain()
            self._pcm.enqueue_pcm(pcm)
            queued = True
            self._drain()
        except _AUDIO_ERRORS as exc:
            if not queued:
                self.audio_dropped += len(pcm)
            self._mute(exc)

    def _video(self, picture, aspect):
        if type(picture) is not tuple or len(picture) != 3:
            raise ValueError('Missing desktop video frame.')
        width, height, data = picture
        if (type(width) is not int or type(height) is not int
                or not 1 <= width <= _LIMITS.width or not 1 <= height <= _LIMITS.height
                or type(data) is not bytes or len(data) != width * height * 3
                or type(aspect) not in (int, float) or not 0 <= aspect <= _LIMITS.width
                or not math.isfinite(aspect)):
            raise ValueError('Invalid desktop RGB frame or aspect ratio.')
        ratio = aspect or width / height
        if ratio < 1 / _LIMITS.height:
            raise ValueError('Invalid desktop aspect ratio.')
        self.frames_presented += 1
        if self._picture == picture and self._aspect == ratio:
            return
        image = QImage(data, width, height, width * 3, QImage.Format.Format_RGB888).copy()
        if image.isNull():
            raise RuntimeError('Unable to copy the desktop frame.')
        self._picture, self._image, self._aspect = picture, image, ratio
        self.update()

    def set_desktop_frame(self, frame):
        # A prepared picture and its aperture only. No user file IO in the render loop.
        self._decoration = frame
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), Qt.GlobalColor.black)
            bar = 0 if self.isFullScreen() else 34
            width, height = self.width(), self.height() - bar
            if self._image is not None:
                screen = QRect(0, 0, width, height)
                if self._decoration is not None and not self._hide_decoration and width > 0 and height > 0:
                    screen = self._decoration.paint(painter, screen)
                w = max(1, min(screen.width(), round(screen.height() * self._aspect)))
                h = max(1, min(screen.height(), round(screen.width() / self._aspect)))
                painter.drawImage(QRect(screen.x() + (screen.width() - w)//2,
                                        screen.y() + (screen.height() - h)//2, w, h), self._image)
                self.paints += 1
            painter.setPen(QColor('#dceaf6'))
            center = Qt.AlignmentFlag.AlignCenter
            metrics = painter.fontMetrics()
            if bar and not self._help:
                footer = QRect(0, height, width, bar)
                painter.fillRect(footer, QColor('#172432'))
                text = f'Enter  Start      F1  Controls      Slot {self.state_slot}      F11  Full screen      Esc  Exit'
                if self.audio_muted:
                    text = 'Sound off · Reconnecting…      Enter  Start      F1  Controls      Esc  Exit'
                elif metrics.horizontalAdvance(text + '      ' + self._pad_text) <= width - 20:
                    text += '      ' + self._pad_text
                if metrics.horizontalAdvance(text) > width - 20:
                    status = 'Sound off' if self.audio_muted else f'Slot {self.state_slot}'
                    text = f'Enter  Start    F1  Help    {status}    Esc  Exit'
                painter.drawText(footer, center, text)
            if self._help:
                painter.fillRect(self.rect(), QColor(12, 22, 33, 225))
                help_area = self.rect().adjusted(0, metrics.height() + 34 if self.state_notice else 0, 0, 0)
                gap = '\n\n' if help_area.height() >= metrics.lineSpacing() * 12 else '\n'
                frame_key = 'F10   Show / hide frame\n' if self._decoration is not None else ''
                painter.drawText(help_area, center,
                                 'Arrows   Move       Enter   Start\nShift   Select       Q   L       W   R\n'
                                 'Z   B       X   A       A   Y       S   X\n'
                                 f'{self._pad_text}{gap}Save states   ·   Slot {self.state_slot}\n'
                                 f'F5   Save       F8   Load\nF6   Previous slot       F7   Next slot{gap}'
                                 f'{frame_key}F11   Full screen       Esc   Exit game\nF1   Hide controls')
            if self.state_notice:
                text = metrics.elidedText(self.state_notice, Qt.TextElideMode.ElideRight, width - 56)
                size = metrics.horizontalAdvance(text) + 32
                banner = QRect((width - size)//2, 12, size, metrics.height() + 14)
                accent = QColor('#ffca85' if self._notice_warning else '#91e5db')
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(accent)
                painter.setBrush(QColor(12, 22, 33, 242))
                painter.drawRoundedRect(banner, 8, 8)
                painter.drawText(banner, center, text)
        finally:
            painter.end()

    def _notify_state(self, message, *, warning=False):
        self.state_notice = f'Slot {self.state_slot}  ·  {message}'
        self._notice_warning = warning
        self._notice_timer.start(4000 if warning else 2200)
        self.update()

    def _clear_notice(self):
        self.state_notice = ''
        self.update()

    def select_state_slot(self, slot):
        if self._opened and not self._closing and not self._finished and 0 <= slot <= MAX_STATE_SLOT:
            self.state_slot = slot
            self._notify_state('Selected')

    def _state_key(self, key):
        if key in (Qt.Key.Key_F6, Qt.Key.Key_F7):
            step = -1 if key == Qt.Key.Key_F6 else 1
            self.select_state_slot((self.state_slot + step) % (MAX_STATE_SLOT + 1))
            return
        saving = key == Qt.Key.Key_F5
        try:
            confirmed = self._on_state('save' if saving else 'load', self.state_slot)
        except (OSError, RuntimeError, TypeError, ValueError):
            # Dispatch may already have reached the worker. Never repeat it.
            confirmed = None
        if confirmed is True:
            self._notify_state('State saved' if saving else 'State loaded')
        elif confirmed is False:
            self._notify_state('Saving unavailable' if saving else 'No state available', warning=True)
        else:
            self._notify_state('Save not confirmed' if saving else 'Load not confirmed', warning=True)

    def _disconnect(self, text):
        if self._pad is not None:
            self._pad.close()
            self._pad = None
        self._pad_text = text
        self.update()

    def buttons(self):
        if (self._finished or self._closing or self._exit_dialog is not None
                or not self.hasFocus() or not self.isActiveWindow()):
            return 0
        if self._pad is not None:
            try:
                return self._keys | self._pad.buttons()
            except OSError:
                self._disconnect('F2  Reconnect gamepad')
        return self._keys

    def keyPressEvent(self, event):
        if self._closing or self._finished or self._exit_dialog is not None or event.isAutoRepeat():
            return
        key = event.key()
        if key in _STATE_KEYS:
            if (self._opened and self._on_state is not None and self.hasFocus() and self.isActiveWindow()
                    and event.modifiers() == Qt.KeyboardModifier.NoModifier):
                self._state_key(key)
        elif key in _KEYS:
            self._keys |= 1 << _KEYS[key]
        elif key == Qt.Key.Key_Escape:
            if self._help:
                self._help = False
                self.update()
            else:
                self.confirm_exit('escape')
        elif key == Qt.Key.Key_F10 and self._decoration is not None:
            self._hide_decoration = not self._hide_decoration
            self.update()
        elif key == Qt.Key.Key_F11:
            self.showNormal() if self.isFullScreen() else self.showFullScreen()
        elif key == Qt.Key.Key_F1:
            self._help = not self._help
            self.update()
        elif key == Qt.Key.Key_F2:
            if self._pad is not None:
                self._disconnect('F2  Connect gamepad')
            else:
                try:
                    self._pad = _Gamepad()
                    self._pad_text = 'F2  Disconnect gamepad'
                except (OSError, ValueError, AttributeError):
                    self._pad_text = 'F2  No gamepad · Try again'
                self.update()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if not event.isAutoRepeat() and event.key() in _KEYS:
            self._keys &= ~(1 << _KEYS[event.key()])
        else:
            super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        self._keys = 0
        super().focusOutEvent(event)

    def confirm_exit(self, source, confirmed=None):
        """Keep pumping frames and audio while a single exit choice is open."""
        if self._finished or self._closing or self.exit_source is not None:
            return False
        if self._exit_dialog is not None:
            self._exit_dialog.raise_()
            self._exit_dialog.activateWindow()
            return True
        self._keys = 0
        quitting = source in ('library_close', 'app_quit')
        dialog = self._exit_dialog = QMessageBox(self)
        dialog.setWindowTitle('RetroVault')
        dialog.setText('Exit the game and quit RetroVault?' if quitting else 'Exit this game?')
        dialog.setInformativeText('The game keeps running until you exit. Save a state first to keep your exact position.')
        keep = dialog.addButton('Keep playing', QMessageBox.ButtonRole.RejectRole)
        leave = dialog.addButton('Exit game and quit' if quitting else 'Exit game',
                                  QMessageBox.ButtonRole.DestructiveRole)
        dialog.setDefaultButton(keep)
        dialog.setEscapeButton(keep)
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)

        def chosen(_result):
            if self._exit_dialog is not dialog:
                return
            self._exit_dialog = None
            dialog.deleteLater()
            if self._finished or self._closing:
                return
            if dialog.clickedButton() is not leave:
                self.activateWindow()
                self.setFocus()
                return
            self.exit_source = source
            if confirmed is None:
                self._request_stop()
            else:
                confirmed()

        dialog.finished.connect(chosen)
        dialog.show()
        return True

    def _request_stop(self):
        if self._closing or self._finished:
            return
        self._closing = True
        self._timer.stop()
        self._keys = 0
        # Qt event handlers must not propagate callback exceptions into C++.
        # A dispatch that may have reached the owner is never sent a second time.
        try:
            self._on_stop()
        except Exception as exc:
            message = f'Desktop stop could not be confirmed: {exc}'
            self.error = f'{self.error}. {message}' if self.error else message
            self.setWindowTitle('RetroVault · Check game cleanup in Library')
            if self.isFullScreen():
                self.showNormal()

    def closeEvent(self, event):
        if self._finished:
            event.accept()
        else:
            event.ignore()
            self.confirm_exit('player_close')

    def finish(self):
        if self._finished:
            return
        self._finished = True
        # Faults and mandatory shutdown still own cleanup while a choice is pending.
        if self._exit_dialog is not None:
            self._exit_dialog.reject()
        self._timer.stop()
        self._notice_timer.stop()
        self._on_state = None
        self._keys = 0
        self._on_stop = None
        self._image = self._picture = None
        try:
            self._release_output()
        finally:
            self._disconnect('')
            self.close()
