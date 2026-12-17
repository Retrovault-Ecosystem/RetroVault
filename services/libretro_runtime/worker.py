"""Worker orchestration source candidate, without CLI or operational transport.
run_worker executes Qt and native code if called. It must never be called in the
RetroVault GUI process. No supplied channel is an authorization/containment proof.
"""
import time
from .models import LaunchRequest, Limits
from .protocol import Transcript
from .worker_clock import CoreClock


LIMITS = Limits()


def run_worker(channel, *, gameplay_trace=None):
    """Future isolated-process entry. Channel.receive is bounded/nonblocking;
    channel.send must retain framed bytes outside worker authority or raise.
    The independent supervisor must enforce startup, lifetime, memory and storage.
    This module does not implement that missing operational transport/supervisor.
    A fixture-only trace may be supplied by the pinned worker entry separately
    from the v1 frame stream.
    """
    from .core import CoreSession
    if gameplay_trace is None:
        return _run_worker(channel, CoreSession, headless=False)

    def make_session(request):
        return CoreSession(request, gameplay_trace=gameplay_trace)

    return _run_worker(channel, make_session, headless=False)


def run_profiled_worker(channel, plan, *, expected_plan_sha256, persistence=None,
                        startup_deadline_ns=None, observations=None):
    """Run an already isolated worker with the private plan and its independent pin.

    The supplied channel must already be authenticated and enforce the profiled
    packet budget. The caller must verify the private artifacts and enforce the
    launch gate and deadlines. The compact CONFIGURE only binds their plan.
    Library persistence uses a separate, already authenticated save port.
    """
    from .core import CoreSession
    from .profiled_protocol import ProfiledTranscript

    transcript = ProfiledTranscript(plan, expected_plan_sha256)
    if persistence is not None:
        from .launch_boundary import hex_digest
        from .worker_persistence import SaveBinding, WorkerSaveSession

        binding = SaveBinding(plan.request.run_id, expected_plan_sha256)
        if (type(persistence) is not WorkerSaveSession or persistence.binding != binding
                or not hex_digest(plan.candidate_sha256)):
            raise ValueError('Persistence requires the exact admitted Library edition and plan.')
    if startup_deadline_ns is None:
        session = CoreSession
    else:
        def session(request):
            return CoreSession(request, startup_deadline_ns=startup_deadline_ns)
    return _run_worker(channel, session, headless=False, profiled=transcript, persistence=persistence,
                       startup_deadline_ns=startup_deadline_ns, observations=observations)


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


def _run_worker(channel, make_session, *, headless, profiled=None, persistence=None,
                startup_deadline_ns=None, observations=None):
    if startup_deadline_ns is not None and (type(startup_deadline_ns) is not int
            or not 0 < startup_deadline_ns - time.monotonic_ns() <= 1_000_000_000 * LIMITS.startup_seconds):
        raise TimeoutError('Managed worker startup deadline')
    app = window = timer = None
    exit_code = None
    if profiled is not None:
        from .profiled_protocol import fit_diagnostics
    if not headless:
        from PyQt6.QtCore import Qt, QTimer
        from PyQt6.QtGui import QImage, QPixmap
        from PyQt6.QtWidgets import QApplication, QLabel
        from PyQt6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
        app = QApplication([])
        app.setQuitOnLastWindowClosed(False)
    observe_qt_tick = getattr(observations, 'qt_tick', None)
    started_at = time.monotonic()
    state = {'core':None, 'transcript':profiled, 'sequence':0, 'running':False,
             'finished':False, 'deadline':None, 'next_frame':None, 'last_status':0,
             'sink':None, 'device':None, 'started_event':False, 'underruns':0,
             'audio_started':False, 'active_seen':False, 'idle_episode':False,
             'audio_fault':None, 'clock':None, 'ending':None, 'ready_sent':False,
             'activation_deadline':None,
             'presented_frame':None, 'presented_size':None}
    def exit_worker(code):
        nonlocal exit_code
        exit_code = code
        if app is not None:
            app.exit(code)

    def check_startup_deadline():
        if (time.monotonic() >= started_at + LIMITS.startup_seconds
                or (startup_deadline_ns is not None and time.monotonic_ns() >= startup_deadline_ns)):
            raise RuntimeError('Startup deadline')

    def audio_state_changed(value):
        # Initial empty-device idle is not an underrun. Thereafter count only
        # Active -> Idle episodes, not repeated timer observations of one idle.
        if state['ending'] is not None or not state['audio_started']:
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
        if profiled is not None:
            payload = fit_diagnostics(kind, payload)
        record={'version':1 if profiled is None else 2,'run_id':state['transcript'].run_id,
                'sequence':state['sequence'],'type':kind,'payload':payload}
        state['transcript'].observe('worker',record)
        channel.send(record)

    def emit_terminal(primary, failures, cleanup, frames):
        state['finished'] = True
        if timer is not None:
            timer.stop()
        if state['transcript']:
            try:
                for reason in dict.fromkeys(failures):
                    if reason:
                        emit('FAILURE', {'error': str(reason)[:1024]})
                emit('TERMINAL', {'primary':primary, 'cleanup':cleanup[:8], 'frames':frames})
            except BaseException:
                # Missing terminal evidence is an independent parent-side failure.
                exit_worker(2)
                return
        exit_worker(0 if primary in ('COMPLETED','STOPPED') and not cleanup else 1)

    def finish_qt():
        primary, error, deadline, cleanup = state['ending']
        clock = state['clock']
        terminal = clock.terminal if clock is not None else None
        outcome = clock.outcome if clock is not None else None
        failures = [state['audio_fault'], error]
        if terminal is not None:
            failures[:0] = terminal.failures
            cleanup.extend(terminal.cleanup)
        elif outcome is not None:
            failures[:0] = outcome.failures
        if any(failures):
            primary = 'FAILED'
        if clock is not None and terminal is None and time.monotonic() < deadline:
            return
        if clock is not None and (terminal is None or terminal.finished_at >= deadline):
            cleanup.append('Core owner did not finish cleanup before shutdown deadline')
            if primary != 'FAILED':
                primary = 'INCOMPLETE'
        emit_terminal(primary, failures, cleanup, clock.frame.frames if clock is not None else 0)

    def finish(primary, error=None):
        if state['finished'] or state['ending'] is not None:
            return
        cleanup = []
        if not headless:
            clock = state['clock']
            now = time.monotonic()
            outcome = clock.outcome if clock is not None else None
            began = now if outcome is None else min(now, outcome.decided_at)
            state['ending'] = (primary, error, began + LIMITS.shutdown_seconds, cleanup)
            if clock is not None:
                if persistence is None:
                    clock.stop()
                else:
                    clock.stop(retain_sram=primary in ('COMPLETED', 'STOPPED') and error is None)
            if state['sink'] is not None:
                try:
                    state['sink'].stop()
                except BaseException as exc:
                    cleanup.append('audio stop: ' + str(exc)[:480])
            finish_qt()
            return
        core = state['core']
        failures = [core.failure if core else None, error]
        if core:
            try:
                cleanup.extend(core.close())
            except BaseException as exc:
                cleanup.append('core close: ' + str(exc)[:480])
            failures.append(core.failure)
        emit_terminal('FAILED' if any(failures) else primary, failures, cleanup, core.frames if core else 0)

    if not headless:
        keys = {Qt.Key.Key_Z:0, Qt.Key.Key_Shift:2, Qt.Key.Key_Return:3,
                Qt.Key.Key_Up:4, Qt.Key.Key_Down:5, Qt.Key.Key_Left:6,
                Qt.Key.Key_Right:7, Qt.Key.Key_X:8}

        class Window(QLabel):
            def keyPressEvent(self,event):
                if not event.isAutoRepeat() and event.key() in keys and state['clock'] is not None:
                    state['clock'].buttons |= 1 << keys[event.key()]
            def keyReleaseEvent(self,event):
                if not event.isAutoRepeat() and event.key() in keys and state['clock'] is not None:
                    state['clock'].buttons &= ~(1 << keys[event.key()])
            def focusOutEvent(self,event):
                if state['clock'] is not None:
                    state['clock'].buttons = 0
                super().focusOutEvent(event)
            def closeEvent(self,event):
                finish('STOPPED');event.accept()

        window=Window();window.setWindowTitle('RetroVault — D1 experimental runtime')
        window.setAlignment(Qt.AlignmentFlag.AlignCenter)
        window.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        window.resize(768,720)

    def configure(message):
        if profiled is None:
            request = dict(message['payload']['request'])
            request['absent_options'] = tuple(request['absent_options'])
            requested = LaunchRequest(**request)
        else:
            # The transcript already verified the exact run, sequence and plan digest.
            requested = profiled.plan.request
        check_startup_deadline()
        if not headless:
            clock = CoreClock(make_session, requested, check_startup_deadline, persistence=persistence)
            clock.observations = observations
            clock.start()
            state['clock'] = clock
            return
        core = make_session(requested)
        state['core'] = core
        av=core.prepare()
        check_startup_deadline()
        emit('READY', {'options':core.environment.effective_options(), 'fps':float(av.timing.fps),
                       'sample_rate':48000, 'width':av.geometry.base_width, 'height':av.geometry.base_height})

    def ready_qt(prepared):
        check_startup_deadline()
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
        options, fps, source_rate, width, height = prepared
        if profiled is None:
            ready = {'options':options, 'fps':fps, 'sample_rate':48000, 'width':width, 'height':height}
        else:
            ready = profiled.ready_payload(options=options, source_rate=source_rate,
                                           fps=fps, width=width, height=height)
        emit('READY', ready)
        state['ready_sent'] = True

    def produce_frame():
        core = state['core']
        core.run_frame()
        if not state['started_event']:
            emit('STARTED', {'frames': core.frames})
            state['started_event'] = True

    def present_frame(snapshot):
        frame = snapshot.picture
        if not frame:
            return
        width, height, data = frame
        aspect = snapshot.aspect or width/height
        target_h = min(window.height(), int(window.width()/aspect))
        size = max(1, int(target_h*aspect)), max(1, target_h)
        # The core can return a fresh immutable RGB buffer for an unchanged
        # picture. Keep the QLabel pixmap until pixels or dimensions change.
        if size == state['presented_size'] and frame == state['presented_frame']:
            state['presented_frame'] = frame
            return
        picture = QImage(data, width, height, width*3, QImage.Format.Format_RGB888).copy()
        window.setPixmap(QPixmap.fromImage(picture).scaled(
            *size, Qt.AspectRatioMode.IgnoreAspectRatio))
        state['presented_frame'] = frame
        state['presented_size'] = size

    def drain_audio(clock, sink):
        clock.sink_free = sink.bytesFree()
        clock.audio.drain(state['device'], clock.sink_free)

    def tick_qt(clock):
        outcome = clock.outcome
        snapshot = clock.frame
        if snapshot.frames and not state['started_event']:
            emit('STARTED', {'frames':1})
            state['started_event'] = True
        if outcome is not None:
            finish(outcome.primary)
            return
        if not state['running']:
            return
        if time.monotonic() >= state['deadline']:
            finish('COMPLETED')
            return
        sink = state['sink']
        if state['audio_fault']:
            raise RuntimeError(state['audio_fault'])
        if sink.error().value != 0:
            raise RuntimeError('Audio device reported an error')
        if not state['audio_started'] and clock.primed:
            check_startup_deadline()
            state['audio_started'] = True
            state['device'] = sink.start()
            check_startup_deadline()
            if state['device'] is None:
                raise RuntimeError('Audio start failed')
            drain_audio(clock, sink)
            check_startup_deadline()
            now = time.monotonic()
            state['activation_deadline'] = now + 2
            clock.audio_started_at = now
        if state['audio_started']:
            drain_audio(clock, sink)
            audio_state_changed(sink.state())
            if state['audio_fault']:
                raise RuntimeError(state['audio_fault'])
            if not state['active_seen'] and time.monotonic() >= state['activation_deadline']:
                raise RuntimeError('Audio never became active')
        present_frame(snapshot)
        now = time.monotonic()
        if observe_qt_tick is not None:
            # Use this tick's snapshot even if the owner advanced during paint.
            observe_qt_tick(now, snapshot.frames)
        interval = 0.2 if observations is not None else 1
        if state['audio_started'] and state['started_event'] and now - state['last_status'] >= interval:
            emit('STATUS', {'frames':snapshot.frames, 'audio_frames':snapshot.audio_frames,
                            'video_frames':snapshot.video_frames})
            state['last_status'] = now

    def tick():
        if state['ending'] is not None:
            finish_qt()
            return
        try:
            startup_pending = not (state['started_event'] if headless else state['audio_started'])
            if startup_pending:
                check_startup_deadline()
            clock = state['clock']
            if clock is not None and not state['ready_sent']:
                if clock.outcome is not None:
                    finish(clock.outcome.primary)
                    return
                if clock.ready is not None:
                    ready_qt(clock.ready)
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
                    now = time.monotonic()
                    state['running'] = True
                    state['deadline'] = now + LIMITS.session_seconds
                    if headless:
                        state['next_frame'] = now
                    else:
                        state['clock'].start_at = now
                elif kind == 'STOP':
                    finish('STOPPED')
                    return
            if not headless:
                clock = state['clock']
                if clock is not None:
                    tick_qt(clock)
                return
            if not state['running']:
                return
            core = state['core']
            if core.environment.stop_requested:
                finish('STOPPED')
                return
            if time.monotonic() >= state['deadline']:
                finish('COMPLETED')
                return
            now = time.monotonic()
            if now >= state['next_frame']:
                produce_frame()
                state['next_frame'] = now + 1.0 / core.av.timing.fps
        except BaseException as exc:
            finish('FAILED', type(exc).__name__+': '+str(exc))

    if headless:
        while not state['finished']:
            tick()
            if not state['finished']:
                time.sleep(0.002)
        return exit_code
    timer=QTimer();timer.setInterval(2);timer.timeout.connect(tick);timer.start()
    try:
        app.exec()
    finally:
        if not state['finished'] and state['clock'] is not None:
            state['clock'].stop()
    return 2 if exit_code is None else exit_code
