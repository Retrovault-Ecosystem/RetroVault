"""Worker orchestration source candidate, without CLI or operational transport.
run_worker executes Qt and native code if called. It must never be called in the
RetroVault GUI process. No supplied channel is an authorization/containment proof.
"""
import math
import time
from .models import LaunchRequest
from .protocol import Transcript


def run_worker(channel, *, startup_deadline_ns):
    """Future isolated-process entry. Channel.receive is bounded/nonblocking;
    channel.send must retain framed bytes outside worker authority or raise.
    The independent supervisor must enforce startup, lifetime, memory and storage.
    This module does not implement that missing operational transport/supervisor.
    """
    if type(startup_deadline_ns) is not int or time.monotonic_ns() >= startup_deadline_ns:
        raise TimeoutError('Managed native startup deadline')

    from .core import CoreSession

    def make_session(request):
        return CoreSession(request, startup_deadline_ns=startup_deadline_ns)

    return _run_worker(channel, make_session, headless=False, native_deadline_ns=startup_deadline_ns)


def run_harmless_worker(channel, request):
    """Use the same worker lifecycle with the fixed no-core qualification backend."""
    from .harmless_backend import HarmlessSession

    return _run_harmless(channel, request, HarmlessSession, headless=True)


def run_harmless_qt_worker(channel, request):
    """Run Qt presentation with the fixed synthetic RGB and PCM backend."""
    from .harmless_backend import HarmlessQtSession

    return _run_harmless(channel, request, HarmlessQtSession, headless=False)


def _run_harmless(channel, request, session_type, *, headless):
    def make_session(configured):
        if configured != request:
            raise ValueError('Worker request differs from the observed fixture')
        return session_type(configured)

    return _run_worker(channel, make_session, headless=headless)


def _run_worker(channel, make_session, *, headless, native_deadline_ns=None):
    if native_deadline_ns is not None and (
            type(native_deadline_ns) is not int or time.monotonic_ns() >= native_deadline_ns):
        raise TimeoutError('Managed native startup deadline')
    app = window = timer = None
    exit_code = None
    if not headless:
        from PyQt6.QtCore import Qt, QTimer
        from PyQt6.QtGui import QImage, QPixmap
        from PyQt6.QtWidgets import QApplication, QLabel
        from PyQt6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
        app = QApplication([])
    started_at = time.monotonic()
    state = {'core':None, 'transcript':None, 'sequence':0, 'running':False,
             'finished':False, 'deadline':None, 'next_frame':None, 'last_status':0,
             'sink':None, 'device':None, 'started_event':False, 'underruns':0,
             'audio_started':False, 'active_seen':False, 'idle_episode':False,
             'audio_fault':None, 'prime_deadline':None, 'prime_frames':0,
             'activation_deadline':None, 'sink_free':None,
             'presented_frame':None, 'presented_size':None}
    def exit_worker(code):
        nonlocal exit_code
        exit_code = code
        if app is not None:
            app.exit(code)

    def check_startup_deadline():
        cutoff_ns = native_deadline_ns if native_deadline_ns is not None else int((started_at + 15) * 1e9)
        if time.monotonic_ns() >= cutoff_ns:
            raise RuntimeError('Startup deadline')

    def audio_state_changed(value):
        # Initial empty-device idle is not an underrun. Thereafter count only
        # Active -> Idle episodes, not repeated timer observations of one idle.
        if state['finished'] or not state['audio_started']:
            return
        if value.name == 'ActiveState':
            state['active_seen'] = True
            state['idle_episode'] = False
        elif value.name == 'IdleState' and state['active_seen'] and not state['idle_episode']:
            state['idle_episode'] = True
            state['underruns'] += 1
            if state['underruns'] >= 3:
                state['audio_fault'] = 'Three distinct audio underrun episodes'

    def emit(kind, payload):
        state['sequence'] += 1
        record={'version':1,'run_id':state['transcript'].run_id,
                'sequence':state['sequence'],'type':kind,'payload':payload}
        state['transcript'].observe('worker',record)
        channel.send(record)

    def finish(primary, error=None):
        if state['finished']:
            return
        state['finished'] = True
        if timer is not None:
            timer.stop()
        core=state['core'];cleanup=[]
        # Finalization is the common failure-precedence boundary for STOP,
        # window close, core shutdown and session expiry as well as exceptions.
        failures = []
        for reason in (core.failure if core else None, state['audio_fault'], error):
            if reason and reason not in failures:
                failures.append(str(reason)[:1024])
        if failures:
            primary = 'FAILED'
            if core:
                core.fail(failures[0])  # never replaces an earlier primary error
        if state['sink']:
            try:
                state['sink'].stop()
            except BaseException as exc:
                cleanup.append('audio stop: '+str(exc)[:480])
        if core:
            cleanup.extend(core.close())
            if core.failure:
                primary='FAILED'
            if native_deadline_ns is not None:
                try:
                    import json

                    lifecycle = json.dumps(core.native_lifecycle(), sort_keys=True, separators=(',', ':'),
                                           ensure_ascii=True, allow_nan=False)
                    if len(lifecycle) > 2048:
                        raise ValueError('Native lifecycle exceeds its record limit')
                    print('D1_NATIVE_LIFECYCLE ' + lifecycle, flush=True)
                except Exception as exc:
                    cleanup.append('Native lifecycle retention: ' + str(exc)[:480])
        if state['transcript']:
            try:
                for reason in failures:
                    emit('FAILURE', {'error': reason})
                emit('TERMINAL',{'primary':primary,'cleanup':cleanup[:8],
                                 'frames':core.frames if core else 0})
            except BaseException:
                # Missing terminal evidence is an independent parent-side failure.
                exit_worker(2)
                return
        exit_worker(0 if primary in ('COMPLETED','STOPPED') and not cleanup else 1)

    if not headless:
        keys = {Qt.Key.Key_Z:0, Qt.Key.Key_Shift:2, Qt.Key.Key_Return:3,
                Qt.Key.Key_Up:4, Qt.Key.Key_Down:5, Qt.Key.Key_Left:6,
                Qt.Key.Key_Right:7, Qt.Key.Key_X:8}

        class Window(QLabel):
            def keyPressEvent(self,event):
                if native_deadline_ns is None and not event.isAutoRepeat() and event.key() in keys and state['core']:
                    state['core'].input.set_button(keys[event.key()],True)
            def keyReleaseEvent(self,event):
                if native_deadline_ns is None and not event.isAutoRepeat() and event.key() in keys and state['core']:
                    state['core'].input.set_button(keys[event.key()],False)
            def focusOutEvent(self,event):
                if state['core']:
                    state['core'].input.clear()
                super().focusOutEvent(event)
            def closeEvent(self,event):
                finish('STOPPED');event.accept()

        window=Window();window.setWindowTitle('RetroVault — D1 experimental runtime')
        window.setAlignment(Qt.AlignmentFlag.AlignCenter)
        window.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        window.resize(768,720)

    def configure(message):
        request=dict(message['payload']['request'])
        request['absent_options']=tuple(request['absent_options'])
        core = make_session(LaunchRequest(**request))
        state['core'] = core
        av=core.prepare()
        check_startup_deadline()
        if not headless:
            fmt=QAudioFormat();fmt.setSampleRate(48000);fmt.setChannelCount(2)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            device=QMediaDevices.defaultAudioOutput()
            if device.isNull() or not device.isFormatSupported(fmt):
                raise RuntimeError('48 kHz stereo PCM16 audio unavailable')
            sink=QAudioSink(device,fmt);sink.setBufferSize(48000)
            state['sink']=sink
            sink.stateChanged.connect(audio_state_changed)
            window.show()
        check_startup_deadline()
        emit('READY',{'options':core.environment.effective_options(),
                      'fps':float(av.timing.fps),'sample_rate':48000,
                      'width':av.geometry.base_width,'height':av.geometry.base_height})

    def produce_frame():
        core = state['core']
        core.run_frame()
        if not state['started_event']:
            emit('STARTED', {'frames': core.frames})
            state['started_event'] = True

    def present_frame():
        core = state['core']
        frame = core.video.frame
        if not frame:
            return
        width, height, data = frame
        aspect = core.av.geometry.aspect_ratio or width/height
        target_h = min(window.height(), int(window.width()/aspect))
        size = max(1, int(target_h*aspect)), max(1, target_h)
        if frame is state['presented_frame'] and size == state['presented_size']:
            return
        picture = QImage(data, width, height, width*3, QImage.Format.Format_RGB888).copy()
        window.setPixmap(QPixmap.fromImage(picture).scaled(
            *size, Qt.AspectRatioMode.IgnoreAspectRatio))
        state['presented_frame'] = frame
        state['presented_size'] = size

    def drain_audio(core, sink):
        state['sink_free'] = sink.bytesFree()
        core.audio.drain(state['device'], state['sink_free'])

    def check_frame_lateness(now, period, phase, core, reserve):
        lag = now - state['next_frame']
        if lag > 4*period:
            queued = core.audio.bytes
            raise RuntimeError(
                f'Frame scheduling lateness exceeded ({phase}, lag_us={int(lag * 1_000_000)}, '
                f'frames={core.frames}, pcm_bytes={queued}, pcm_free={core.audio.capacity - queued}, '
                f'pcm_reserve={reserve}, sink_free={state["sink_free"]})')

    def tick():
        try:
            startup_pending = not (state['started_event'] if headless else state['audio_started'])
            if startup_pending:
                check_startup_deadline()
            # At most eight messages per tick; transport must separately cap bytes.
            for _ in range(8):
                message = channel.receive()
                if message is None:
                    break
                kind = message['type']
                if kind == 'START':
                    # Recheck BEFORE mutating the transcript or accepting START.
                    check_startup_deadline()
                if state['transcript'] is None:
                    state['transcript'] = Transcript(message['run_id'])
                state['transcript'].observe('parent', message)
                if kind == 'CONFIGURE':
                    configure(message)
                elif kind == 'START':
                    check_startup_deadline()
                    state['running'] = True
                    state['deadline'] = time.monotonic() + 60
                    state['prime_deadline'] = time.monotonic() + 2
                    if headless:
                        state['next_frame'] = time.monotonic()
                elif kind == 'STOP':
                    finish('STOPPED')
                    return
            if not state['running']:
                return
            core, sink = state['core'], state['sink']
            if core.environment.stop_requested:
                finish('STOPPED')
                return
            if time.monotonic() >= state['deadline']:
                finish('COMPLETED')
                return
            if headless:
                now = time.monotonic()
                if now >= state['next_frame']:
                    produce_frame()
                    state['next_frame'] = now + 1.0 / core.av.timing.fps
                return
            if state['audio_fault']:
                raise RuntimeError(state['audio_fault'])
            if sink.error().value != 0:
                raise RuntimeError('Audio device reported an error')
            period = 1.0/core.av.timing.fps
            reserve = 2*math.ceil(48000/core.av.timing.fps)*4
            if not state['audio_started']:
                # At least 50 ms PCM before device startup; at most two native
                # frame calls per tick, eight in total, and two seconds elapsed.
                for _ in range(2):
                    check_startup_deadline()
                    if time.monotonic() >= state['prime_deadline']:
                        raise RuntimeError('Audio prefill deadline')
                    if core.audio.bytes >= 2400*4:
                        break
                    if state['prime_frames'] >= 8 or core.audio.capacity-core.audio.bytes < reserve:
                        raise RuntimeError('Audio prefill budget exhausted')
                    produce_frame()
                    state['prime_frames'] += 1
                    check_startup_deadline()
                    if time.monotonic() >= state['prime_deadline']:
                        raise RuntimeError('Audio prefill deadline')
                    if core.environment.stop_requested:
                        finish('STOPPED')
                        return
                present_frame()
                if core.audio.bytes < 2400*4:
                    return
                check_startup_deadline()
                state['audio_started'] = True
                state['device'] = sink.start()
                check_startup_deadline()
                if state['device'] is None:
                    raise RuntimeError('Audio start failed')
                drain_audio(core, sink)
                state['activation_deadline'] = time.monotonic() + 2
                state['next_frame'] = time.monotonic() + period
                audio_state_changed(sink.state())
            else:
                drain_audio(core, sink)
                audio_state_changed(sink.state())
                if state['audio_fault']:
                    raise RuntimeError(state['audio_fault'])
                if not state['active_seen'] and time.monotonic() >= state['activation_deadline']:
                    raise RuntimeError('Audio never became active')
                # Anchor to prior scheduled deadline, not the callback's arrival.
                # At most two catch-up frames per tick; >4 periods late is failure.
                for _ in range(2):
                    now = time.monotonic()
                    if now >= state['deadline']:
                        finish('COMPLETED')
                        return
                    check_frame_lateness(now, period, 'before-frame', core, reserve)
                    if now < state['next_frame'] or core.audio.capacity-core.audio.bytes < reserve:
                        break
                    produce_frame()
                    state['next_frame'] += period
                    check_frame_lateness(time.monotonic(), period, 'after-frame', core, reserve)
                    if core.environment.stop_requested:
                        finish('STOPPED')
                        return
                    drain_audio(core, sink)
                present_frame()
            now = time.monotonic()
            if now-state['last_status'] >= 1 and state['started_event']:
                emit('STATUS', {'frames':core.frames, 'audio_frames':core.audio.accepted_frames,
                                'video_frames':core.video.count})
                state['last_status'] = now
        except BaseException as exc:
            finish('FAILED', type(exc).__name__+': '+str(exc))

    if headless:
        while not state['finished']:
            tick()
            if not state['finished']:
                time.sleep(0.002)
        return exit_code
    timer=QTimer();timer.setInterval(2);timer.timeout.connect(tick);timer.start()
    return app.exec()
