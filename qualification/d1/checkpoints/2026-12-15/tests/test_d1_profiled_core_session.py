"""Exercise shared native lifecycle with Python exports and disposable cartridge bytes."""

import ctypes as C
from collections import deque
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
from struct import pack
import sys
import tempfile
from threading import Condition, Event, get_ident
from time import sleep
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from services.libretro_runtime import abi, core, profiled_protocol, protocol, worker
from services.libretro_runtime.core_acquisition import PinnedCoreArtifact
from services.libretro_runtime.core_profiles import CoreBuildPin, NativeContentMode, core_profile_for
from services.libretro_runtime.profiled_request import ProfiledCoreRequest, ProfiledWorkerPlan


NES = 'platform.nintendo.nes'
SNES = 'platform.nintendo.snes'
GENESIS = 'platform.sega.genesis'
MASTER_SYSTEM = 'platform.sega.master.system'
OPTIONS = (('fixture_region', 'auto'), ('fixture_diagnostic', 'enabled'))
DEFINITIONS = (('fixture_region', 'Region; auto|ntsc'), ('fixture_diagnostic', 'Diagnostic; disabled|enabled'))
VERSION = 'fixture-build-1'
NATIVE_BYTES = b'not a shared library'
CONTENT_BYTES = bytes(range(256)) * 270


class Entry:
    def __init__(self, action):
        self.action = action

    def __call__(self, *args):
        return self.action(*args)


class FakeNative:
    def __init__(self, request):
        profile = request.profile
        self.name = profile.library_name
        self.extensions = profile.advertised_extensions
        self.full_path = profile.content_mode is NativeContentMode.FULL_PATH
        self.block_extract = False
        self.rate = profile.sample_rate_hz
        self.version = request.expected_library_version
        self.definitions = DEFINITIONS
        self.events = []
        self.strings = []
        self.callbacks = {}
        self.on_run = self.present
        self.on_load = lambda: None
        self.maximum = (512, 480)
        exports = {
            'api_version': lambda: 1, 'get_system_info': self.system_info, 'get_system_av_info': self.av_info,
            'init': lambda: self.events.append('init'), 'deinit': lambda: self.events.append('deinit'),
            'load_game': self.load, 'run': lambda: self.on_run(), 'unload_game': self.unload,
            'set_controller_port_device': lambda port, device: self.events.append((port, device)),
        }
        for name, implementation in exports.items():
            setattr(self, 'retro_' + name, Entry(implementation))
        for name in ('environment', 'video_refresh', 'audio_sample', 'audio_sample_batch', 'input_poll', 'input_state'):
            setattr(self, 'retro_set_' + name, Entry(self.setter(name)))

    def setter(self, name):
        def register(callback):
            self.callbacks[name] = callback
            if name == 'environment':
                self.register_options()

        return register

    def string(self, text):
        buf = C.create_string_buffer(text.encode())
        self.strings.append(buf)
        return C.addressof(buf)

    def register_options(self):
        variables = (abi.Variable * (len(self.definitions) + 1))()
        for index, (key, value) in enumerate(self.definitions):
            variables[index] = abi.Variable(self.string(key), self.string(value))
        return self.callbacks['environment'](16, C.addressof(variables))

    def system_info(self, target):
        info = C.cast(target, C.POINTER(abi.SystemInfo)).contents
        info.library_name = self.string(self.name)
        info.library_version = self.string(self.version)
        info.valid_extensions = self.string(self.extensions)
        info.need_fullpath = self.full_path
        info.block_extract = self.block_extract

    def av_info(self, target):
        av = C.cast(target, C.POINTER(abi.AVInfo)).contents
        av.geometry = abi.Geometry(256, 224, *self.maximum, 4 / 3)
        av.timing = abi.Timing(60, self.rate)

    def load(self, target):
        self.events.append('load')
        game = C.cast(target, C.POINTER(abi.GameInfo)).contents
        self.path, self.pointer, self.size = game.path, game.data, game.size
        self.on_load()
        return True

    def unload(self):
        self.events.append('unload')
        self.final_buffer = C.string_at(self.pointer, self.size) if self.pointer else None

    def viewport(self, geometry, *, command=37):
        return self.callbacks['environment'](command, C.addressof(geometry))

    def present(self):
        pixels = C.create_string_buffer(b'\x00\x7c\xe0\x03')
        self.callbacks['video_refresh'](C.addressof(pixels), 2, 1, 4)
        samples = C.create_string_buffer(b''.join(pack('<hh', n, -n) for n in range(20)))
        self.accepted = self.callbacks['audio_sample_batch'](C.addressof(samples), 20)


class ProfiledSessionTests(TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.core_path = self.root / 'fake-core'
        self.content_path = self.root / 'cartridge'
        self.core_path.write_bytes(NATIVE_BYTES)
        self.content_path.write_bytes(CONTENT_BYTES)

    def request(self, platform=SNES, suffix='.sfc', **kwargs):
        profile = core_profile_for(platform)
        artifact = PinnedCoreArtifact(profile.filename, len(NATIVE_BYTES), sha256(NATIVE_BYTES).hexdigest())
        request = ProfiledCoreRequest(
            'profiled-fixture', platform, artifact, CoreBuildPin(artifact, profile.source_commit, 'e' * 64),
            f'/d1/core/{artifact.filename}', '/d1/content/fixture' + suffix, sha256(CONTENT_BYTES).hexdigest(),
            VERSION, OPTIONS,
        )
        return replace(request, **kwargs)

    def open(self, session, fake):
        paths = {session.request.core_path: self.core_path, session.request.content_path: self.content_path}
        open_local = os.open
        with (patch.object(core.os, 'open', side_effect=lambda path, flags: open_local(paths[path], flags)),
              patch.object(core.C, 'CDLL', return_value=fake) as loader):
            self.loader = loader
            av = session.prepare()
        loader.assert_called_once_with(session.request.core_path, mode=os.RTLD_LOCAL | os.RTLD_NOW)
        return av

    def test_profiled_buffer_path_audio_and_controller_modes(self):
        for platform, suffix in ((SNES, '.sfc'), (NES, '.nes'), (GENESIS, '.md'), (MASTER_SYSTEM, '.sms')):
            with self.subTest(platform=platform):
                request = self.request(platform, suffix)
                fake = FakeNative(request)
                session = core.CoreSession(request)
                av = self.open(session, fake)
                self.assertEqual(av.timing.sample_rate, request.profile.sample_rate_hz)
                self.assertEqual(fake.path, request.content_path.encode())
                self.assertEqual(fake.events, ['init', 'load', (0, request.profile.port_zero_device)])
                self.assertEqual(session.environment.effective_options(), dict(OPTIONS))
                if platform == SNES:
                    self.assertEqual(fake.size, len(CONTENT_BYTES))
                    self.assertEqual(C.string_at(fake.pointer, fake.size), CONTENT_BYTES)
                    self.content_path.write_bytes(b'the retained C buffer does not reopen the pathname')
                else:
                    self.assertEqual((fake.pointer, fake.size), (None, 0))
                session.run_frame()
                self.assertEqual(fake.accepted, 20)
                self.assertEqual(session.audio.accepted_frames, 1 + (19 * 48000) // request.profile.sample_rate_hz)
                self.assertEqual(session.video.frame, (2, 1, b'\xff\x00\x00\x00\xff\x00'))
                self.assertEqual(session.frames, 1)
                self.assertEqual(session.close(), ())
                self.assertEqual(fake.events[-2:], ['unload', 'deinit'])
                if platform == SNES:
                    self.assertEqual(fake.final_buffer, CONTENT_BYTES)
                    self.content_path.write_bytes(CONTENT_BYTES)

    def test_profiled_request_rejects_build_substitution_or_invalid_input(self):
        request = self.request()
        pins = (replace(request.approved_build, source_commit='1' * 40),
                replace(request.approved_build, manifest_sha256='invalid'),
                replace(request.approved_build, artifact=replace(request.selected_core, sha256='2' * 64)))
        for build in pins:
            with self.subTest(build=build), self.assertRaisesRegex(ValueError, 'approved build'):
                core.CoreSession(replace(request, approved_build=build))
        for fields in ({'core_path': '/user/core.so'}, {'content_path': '/d1/content/../fixture.sfc'},
                       {'content_path': '/d1/content/fixture.bin'}, {'content_sha256': ''},
                       {'allow_viewport_updates': 1}, {'expected_library_version': ''},
                       {'expected_options': (OPTIONS[0], OPTIONS[0])}, {'expected_options': [OPTIONS[0]]}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                core.CoreSession(replace(request, **fields))

    def test_short_snes_cartridge_keeps_zero_filled_header_backing_and_original_size(self):
        cartridge = b'\x7f' * 32768
        self.content_path.write_bytes(cartridge)
        request = self.request(content_sha256=sha256(cartridge).hexdigest())
        session = core.CoreSession(request)
        fake = FakeNative(request)
        self.open(session, fake)
        self.assertEqual(fake.size, len(cartridge))
        self.assertEqual(C.sizeof(session.content_buffer), 65536)
        self.assertEqual(bytes(session.content_buffer), cartridge + b'\0' * 32768)
        self.assertEqual(session.close(), ())
        self.assertEqual(fake.final_buffer, cartridge)

    def test_actual_size_core_hash_content_hash_and_buffer_limit_precede_loader(self):
        request = self.request()
        wrong_size = replace(request.selected_core, size=request.selected_core.size + 1)
        wrong_hash = replace(request.selected_core, sha256='0' * 64)
        cases = [(replace(request, selected_core=artifact, approved_build=replace(request.approved_build, artifact=artifact)),
                  CONTENT_BYTES, reason)
                 for artifact, reason in ((wrong_size, 'size/type'), (wrong_hash, 'identity/hash'))]
        cases.append((request, b'wrong content', 'identity/hash'))
        cases.append((request, None, 'size/type'))
        for candidate, data, reason in cases:
            with self.subTest(reason=reason):
                if data is None:
                    with self.content_path.open('wb') as stream:
                        stream.truncate(16 * 1024 * 1024 + 1)
                else:
                    self.content_path.write_bytes(data)
                with self.assertRaisesRegex(ValueError, reason):
                    self.open(core.CoreSession(candidate), FakeNative(candidate))
                self.loader.assert_not_called()

    def test_exact_metadata_and_options_rejected_before_content_load(self):
        request = self.request()
        for attribute, value in (('name', 'alternate'), ('extensions', 'sfc'), ('version', 'wrong'),
                                 ('full_path', True), ('block_extract', True),
                                 ('definitions', DEFINITIONS[:1]),
                                 ('definitions', DEFINITIONS + (('unknown', 'Unknown; off|on'),)),
                                 ('definitions', (DEFINITIONS[0], ('fixture_diagnostic', 'Diagnostic; disabled')))):
            with self.subTest(attribute=attribute):
                fake = FakeNative(request)
                setattr(fake, attribute, value)
                session = core.CoreSession(request)
                with self.assertRaises((ValueError, RuntimeError)):
                    self.open(session, fake)
                self.assertNotIn('load', fake.events)
                self.assertEqual(session.close(), ())

    def test_wrong_startup_rate_blocks_frames_and_keeps_cleanup(self):
        request = self.request()
        session = core.CoreSession(request)
        fake = FakeNative(request)
        fake.rate = 48000
        with self.assertRaisesRegex(ValueError, 'timing or sample rate'):
            self.open(session, fake)
        with self.assertRaisesRegex(RuntimeError, 'timing or sample rate'):
            session.run_frame()
        self.assertEqual(session.frames, 0)
        self.assertEqual(session.close(), ())
        self.assertEqual(fake.events[-2:], ['unload', 'deinit'])

    def test_opted_in_viewport_updates_presentation_without_changing_ceilings(self):
        request = self.request(allow_viewport_updates=True)
        session = core.CoreSession(request)
        fake = FakeNative(request)
        av = self.open(session, fake)
        observations = []
        fake.on_run = lambda: observations.append(fake.viewport(abi.Geometry(320, 240, 9999, 9999, 1.25)))
        session.run_frame()
        self.assertEqual(observations, [True])
        self.assertEqual((av.geometry.base_width, av.geometry.base_height, av.geometry.aspect_ratio), (320, 240, 1.25))
        self.assertEqual((av.geometry.max_width, av.geometry.max_height, av.timing.sample_rate), (512, 480, 32040))
        self.assertEqual(session.close(), ())

    def test_viewport_refuses_unordered_or_oversized_updates_and_dynamic_av(self):
        for allow, stage, command, width in ((False, 'frame', 37, 320), (True, 'prepare', 37, 320),
                                             (True, 'frame', 37, 513), (True, 'frame', 32, 320)):
            with self.subTest(allow=allow, stage=stage, command=command, width=width):
                request = self.request(GENESIS, '.md', allow_viewport_updates=allow)
                session = core.CoreSession(request)
                fake = FakeNative(request)
                attempted = []

                def update():
                    geometry = abi.Geometry(width, 224, width, 224, 0)
                    attempted.append(fake.viewport(geometry, command=command))

                if stage == 'prepare':
                    fake.on_load = update
                    with self.assertRaises(RuntimeError):
                        self.open(session, fake)
                else:
                    self.open(session, fake)
                    fake.on_run = update
                    with self.assertRaises(RuntimeError):
                        session.run_frame()
                    self.assertEqual(session.av.geometry.base_width, 256)
                self.assertEqual(attempted, [False])
                self.assertEqual(session.frames, 0)
                self.assertEqual(session.close(), ())

    def test_video_ceiling_and_bad_pcm_refuse_before_copy(self):
        for sample in ('video', 'audio'):
            with self.subTest(sample=sample):
                request = self.request()
                session = core.CoreSession(request)
                fake = FakeNative(request)
                self.open(session, fake)
                honest_buffer = C.create_string_buffer(b'\0' * 8)
                pointer = C.addressof(honest_buffer)
                if sample == 'video':
                    fake.on_run = lambda: fake.callbacks['video_refresh'](pointer, 513, 1, 1026)
                else:
                    fake.on_run = lambda: fake.callbacks['audio_sample_batch'](pointer, 12001)
                with patch.object(core.C, 'string_at') as copy, self.assertRaises(RuntimeError):
                    session.run_frame()
                copy.assert_not_called()
                self.assertEqual(session.close(), ())

    def test_escaped_core_failure_stops_later_frames_and_allows_cleanup(self):
        request = self.request()
        session = core.CoreSession(request)
        fake = FakeNative(request)
        self.open(session, fake)

        def fail():
            raise ValueError('mock native failure')

        fake.on_run = fail
        with self.assertRaisesRegex(ValueError, 'mock native failure'):
            session.run_frame()
        fake.on_run = fake.present
        with self.assertRaisesRegex(RuntimeError, 'mock native failure'):
            session.run_frame()
        self.assertEqual(session.frames, 0)
        self.assertEqual(session.close(), ())

    def profiled_plan(self, **request_fields):
        return ProfiledWorkerPlan(self.request(**request_fields), '1' * 64, '2' * 64, '3' * 64)

    def run_profiled(self, plan, fake, commands, *, receive_delay=0, qt=None, allow_stop=lambda: True,
                     observations=None):
        qt = FakeQt() if qt is None else qt
        channel = FakeProfileChannel(commands, allow_stop=allow_stop,
                                     on_receive=lambda: setattr(qt, 'now', qt.now + receive_delay))
        paths = {plan.request.core_path: self.core_path, plan.request.content_path: self.content_path}
        open_local = os.open
        with (patch.dict(sys.modules, qt.modules), patch.object(worker.time, 'monotonic', lambda: qt.now),
              patch.object(core.os, 'open', side_effect=lambda path, flags: open_local(paths[path], flags)),
              patch.object(core.C, 'CDLL', return_value=fake) as loader):
            status = worker.run_profiled_worker(channel, plan, expected_plan_sha256=plan.sha256,
                                                observations=observations)
        return status, channel, qt, loader

    def test_profiled_qt_entry_binds_plan_then_starts_snes_buffer_and_48khz_sink(self):
        options = tuple((f'snes9x_mock_{index}', 'pinned-' + ('a' * 76)) for index in range(64))
        plan = self.profiled_plan(expected_options=options)
        fake = FakeNative(plan.request)
        fake.definitions = tuple((key, f'Mock setting; {value}') for key, value in options)
        configure = profiled_message(plan, 'CONFIGURE', 1, {'plan_sha256': plan.sha256})
        start = profiled_message(plan, 'START', 2, {})
        stop = profiled_message(plan, 'STOP', 3, {})
        rectangle = C.create_string_buffer(b'\x00\x7c\xe0\x03')
        audio = C.create_string_buffer(pack('<hh', 100, -100) * 900)

        def frame():
            fake.callbacks['video_refresh'](C.addressof(rectangle), 2, 1, 4)
            self.assertEqual(fake.callbacks['audio_sample_batch'](C.addressof(audio), 900), 900)

        fake.on_run = frame
        status, channel, qt, loader = self.run_profiled(plan, fake, [configure, start, None, stop])
        self.assertEqual(status, 0)
        loader.assert_called_once()
        self.assertEqual(fake.final_buffer, CONTENT_BYTES)
        self.assertEqual(fake.events, ['init', 'load', (0, abi.RETRO_DEVICE_JOYPAD), 'unload', 'deinit'])
        self.assertEqual(qt.format.setSampleRate.call_args.args, (48000,))
        self.assertGreater(qt.written, 1800 * 4)  # Native 32,040 Hz frames were resampled.
        self.assertEqual([message['type'] for message in channel.sent], ['READY', 'STARTED', 'STATUS', 'TERMINAL'])
        ready = channel.sent[0]['payload']
        self.assertEqual((ready['plan_sha256'], ready['source_sample_rate'], ready['sample_rate']),
                         (plan.sha256, 32040, 48000))
        audited = profiled_protocol.ProfiledTranscript(plan, plan.sha256)
        audited.observe('parent', configure)
        audited.observe('worker', channel.sent[0])
        audited.observe('parent', start)
        audited.observe('worker', channel.sent[1])
        audited.observe('worker', channel.sent[2])
        audited.observe('parent', stop)
        audited.observe('worker', channel.sent[3])
        self.assertEqual(audited.state, 'TERMINAL')
        self.assertLess(len(channel.wire[0]), 500)
        self.assertNotIn(options[0][1].encode(), channel.wire[0])

    def test_qt_keeps_static_pixmap_but_presents_a_pixel_change_and_a_resize(self):
        plan = self.profiled_plan()
        fake = FakeNative(plan.request)
        qt = FakeQt()
        paints = []
        samples = C.create_string_buffer(pack('<hh', 10, -10) * 535)
        width = 768
        frames = 0

        def frame():
            nonlocal frames
            frames += 1
            # Each refresh allocates a new buffer. Only frame 6 changes a pixel.
            pixels = C.create_string_buffer(pack('<HH', 0, int(frames >= 6)))
            fake.callbacks['video_refresh'](C.addressof(pixels), 2, 1, 4)
            fake.callbacks['audio_sample_batch'](C.addressof(samples), 535)

        def resize():
            nonlocal width
            if frames >= 9:
                width = 640

        fake.on_run = frame
        qt.on_tick = resize
        qt.on_paint = lambda data: paints.append((data, width))
        commands = [profiled_message(plan, 'CONFIGURE', 1, {'plan_sha256': plan.sha256}),
                    profiled_message(plan, 'START', 2, {}), profiled_message(plan, 'STOP', 3, {})]
        with patch.object(FakeLabel, 'width', lambda _: width):
            status, channel, _, _ = self.run_profiled(plan, fake, commands, qt=qt,
                                                      allow_stop=lambda: frames >= 12)
        self.assertEqual(status, 0)
        self.assertEqual([w for _, w in paints], [768, 768, 640])
        self.assertNotEqual(paints[0][0], paints[1][0])
        self.assertEqual(paints[1][0], paints[2][0])
        self.assertGreaterEqual(frames, 12)
        self.assertGreaterEqual(qt.written, 10 * 800 * 4)
        self.assertEqual(channel.sent[-1]['payload']['frames'], frames)
        self.assertEqual(channel.sent[-1]['payload']['primary'], 'STOPPED')

    def test_qt_paint_stall_does_not_advance_or_delay_the_core_clock(self):
        from services.libretro_runtime.worker_clock import CoreClock

        plan = self.profiled_plan()
        fake = FakeNative(plan.request)
        qt = FakeQt()
        condition = Condition()
        produced = []
        during_stall = []
        resumed = []
        observations = Mock()
        stall_tick = []
        stall_ended = False
        main_thread = get_ident()
        produce = CoreClock._produce
        samples = C.create_string_buffer(pack('<hh', 123, -123) * 900)

        def frame():
            pixels = C.create_string_buffer(pack('<H', len(produced) + 1))
            fake.callbacks['video_refresh'](C.addressof(pixels), 1, 1, 2)
            self.assertEqual(fake.callbacks['audio_sample_batch'](C.addressof(samples), 900), 900)

        def record(clock, session):
            if not produce(clock, session):
                return False
            with condition:
                produced.append((get_ident(), clock.frame.picture))
                condition.notify()
            return True

        def stall(data):
            nonlocal stall_ended
            if not qt.written:
                return
            if stall_ended:
                resumed.append(data)
                return
            written_at_start = qt.written
            stall_start = qt.now
            with condition:
                initial = len(produced)
                for step in range(1, 5):
                    qt.now = stall_start + step / 60 + 0.00001
                    self.assertTrue(condition.wait_for(lambda: len(produced) >= initial + step, timeout=1))
                qt.now = stall_start + 0.080
                during_stall.extend(produced[initial:])
                # The snapshot being painted predates the four new frames.
                painted = next(i for i, (_, pic) in enumerate(produced, 1) if pic[2] == data)
                stall_tick.append((qt.now, painted))
                self.assertEqual(qt.written, written_at_start)
                stall_ended = True

        qt.on_paint = stall
        fake.on_run = frame
        commands = [profiled_message(plan, 'CONFIGURE', 1, {'plan_sha256': plan.sha256}),
                    profiled_message(plan, 'START', 2, {}), profiled_message(plan, 'STOP', 3, {})]
        with patch.object(CoreClock, '_produce', record):
            status, channel, _, _ = self.run_profiled(plan, fake, commands, qt=qt, observations=observations,
                                                       allow_stop=lambda: bool(resumed))
        self.assertEqual(status, 0)
        self.assertEqual(len(during_stall), 4)
        self.assertEqual(len(stall_tick), 1)
        observations.qt_tick.assert_any_call(*stall_tick[0])
        self.assertEqual(len({owner for owner, _ in produced}), 1)
        self.assertNotEqual(produced[0][0], main_thread)
        # The first repaint may show a newer frame due after the stall. None
        # of the queued intermediate pictures should be presented in a burst.
        self.assertNotIn(resumed[0], {picture[2] for _, picture in during_stall[:-1]})
        self.assertIn(resumed[0], {picture[2] for _, picture in produced[5:]})
        self.assertGreaterEqual(qt.written, 900 * 6 * 4)
        self.assertEqual([message['type'] for message in channel.sent], ['READY', 'STARTED', 'STATUS', 'TERMINAL'])
        self.assertEqual(channel.sent[-1]['payload']['primary'], 'STOPPED')
        self.assertEqual(fake.events[-2:], ['unload', 'deinit'])
        print('80 ms blocked Qt paint: 4 native-clock frames, PCM drained after resume, STOP and cleanup retained')

    def test_qt_worker_still_rejects_a_late_core_clock(self):
        plan = self.profiled_plan()
        fake = FakeNative(plan.request)
        qt = FakeQt()
        samples = C.create_string_buffer(pack('<hh', 123, -123) * 900)
        frames = 0

        def frame():
            nonlocal frames
            frames += 1
            if frames == 3:
                # This is the first paced frame after two priming frames.
                # The 100 ms jump still exceeds the four-period tolerance
                # after advancing the scheduled deadline by one period.
                qt.now += 0.100
            fake.callbacks['audio_sample_batch'](C.addressof(samples), 900)

        fake.on_run = frame
        commands = [profiled_message(plan, 'CONFIGURE', 1, {'plan_sha256': plan.sha256}),
                    profiled_message(plan, 'START', 2, {})]
        status, channel, _, _ = self.run_profiled(plan, fake, commands, qt=qt)
        self.assertEqual(status, 1)
        self.assertEqual(frames, 3)
        self.assertIn('Frame scheduling lateness exceeded (after-frame', channel.sent[-2]['payload']['error'])
        self.assertEqual(channel.sent[-1]['payload']['primary'], 'FAILED')
        self.assertEqual(fake.events[-2:], ['unload', 'deinit'])
        print('100 ms core stall: original lateness guard rejected the run and retained cleanup')

    def test_core_failure_survives_the_worker_cleanup_deadline(self):
        for completion_visible in (False, True):
            with self.subTest(completion_visible=completion_visible):
                self.check_core_cleanup_cutoff(completion_visible)

    def check_core_cleanup_cutoff(self, completion_visible):
        from services.libretro_runtime.worker_clock import CoreClock

        plan = self.profiled_plan()
        fake = FakeNative(plan.request)
        qt = FakeQt()
        samples = C.create_string_buffer(pack('<hh', 123, -123) * 900)
        frames = 0
        cleanup_entered, allow_cleanup, owner_exited = Event(), Event(), Event()
        run = CoreClock._run

        def frame():
            nonlocal frames
            frames += 1
            if frames == 3:
                raise ValueError('injected core failure')
            fake.callbacks['audio_sample_batch'](C.addressof(samples), 900)

        def unload():
            cleanup_entered.set()
            allow_cleanup.wait(2)
            fake.unload()

        def owner(clock, *args):
            try:
                run(clock, *args)
            finally:
                owner_exited.set()

        def advance_deadline():
            if qt.sink_stopped:
                self.assertTrue(cleanup_entered.wait(1))
                qt.now += 3.001
                if completion_visible:
                    allow_cleanup.set()
                    self.assertTrue(owner_exited.wait(1))

        qt.on_tick = advance_deadline
        fake.on_run = frame
        fake.retro_unload_game = Entry(unload)
        commands = [profiled_message(plan, 'CONFIGURE', 1, {'plan_sha256': plan.sha256}),
                    profiled_message(plan, 'START', 2, {})]
        with patch.object(CoreClock, '_run', owner):
            try:
                status, channel, _, _ = self.run_profiled(plan, fake, commands, qt=qt)
                self.assertEqual(status, 1)
                self.assertTrue(cleanup_entered.is_set())
                self.assertIn('injected core failure', channel.sent[-2]['payload']['error'])
                self.assertEqual(channel.sent[-1]['payload'], {
                    'primary': 'FAILED', 'frames': 2,
                    'cleanup': ['Core owner did not finish cleanup before shutdown deadline'],
                })
            finally:
                allow_cleanup.set()
                self.assertTrue(owner_exited.wait(1))

    def test_qt_enforces_session_cutoff_while_core_frame_is_in_flight(self):
        from services.libretro_runtime.worker_clock import CoreClock

        plan = self.profiled_plan()
        fake = FakeNative(plan.request)
        qt = FakeQt()
        samples = C.create_string_buffer(pack('<hh', 123, -123) * 900)
        frames = 0
        frame_in_flight, return_frame, owner_exited = Event(), Event(), Event()
        run = CoreClock._run

        def frame():
            nonlocal frames
            frames += 1
            if frames == 3:
                frame_in_flight.set()
                return_frame.wait(2)
            fake.callbacks['audio_sample_batch'](C.addressof(samples), 900)

        def owner(clock, *args):
            try:
                run(clock, *args)
            finally:
                owner_exited.set()

        def advance_deadline():
            if qt.sink_stopped:
                qt.now += 3.001
            elif frame_in_flight.is_set():
                qt.now += 60

        qt.on_tick = advance_deadline
        fake.on_run = frame
        commands = [profiled_message(plan, 'CONFIGURE', 1, {'plan_sha256': plan.sha256}),
                    profiled_message(plan, 'START', 2, {})]
        with patch.object(CoreClock, '_run', owner):
            try:
                status, channel, _, _ = self.run_profiled(plan, fake, commands, qt=qt)
                self.assertEqual(status, 1)
                self.assertEqual(frames, 3)
                self.assertTrue(qt.sink_stopped)
                self.assertEqual(channel.sent[-1]['payload'], {
                    'primary': 'INCOMPLETE', 'frames': 2,
                    'cleanup': ['Core owner did not finish cleanup before shutdown deadline'],
                })
            finally:
                return_frame.set()
                self.assertTrue(owner_exited.wait(1))
        self.assertEqual(frames, 3)

    def test_profiled_entry_refuses_context_and_wire_substitutions_before_native_load(self):
        plan = self.profiled_plan()
        with self.assertRaisesRegex(ValueError, 'private pin'), patch.object(worker, '_run_worker') as run:
            worker.run_profiled_worker(Mock(), plan, expected_plan_sha256='0' * 64)
        run.assert_not_called()
        correct = profiled_message(plan, 'CONFIGURE', 1, {'plan_sha256': plan.sha256})
        for message in (dict(correct, version=1), dict(correct, run_id='foreign'), dict(correct, sequence=2),
                        dict(correct, payload={'plan_sha256': 'f' * 64}),
                        dict(correct, payload={'plan_sha256': plan.sha256, 'options': dict(OPTIONS)}),
                        profiled_message(plan, 'START', 1, {})):
            with self.subTest(message=message):
                status, channel, qt, loader = self.run_profiled(plan, FakeNative(plan.request), [message])
                self.assertEqual(status, 2)  # No accepted configuration or lifecycle transcript.
                loader.assert_not_called()
                self.assertEqual(channel.sent, [])
                self.assertIsNone(qt.format)

    def test_profiled_pinned_input_failure_or_wrong_core_rate_is_terminal(self):
        for kind in ('content', 'rate'):
            with self.subTest(kind=kind):
                plan = self.profiled_plan(content_sha256='1' * 64) if kind == 'content' else self.profiled_plan()
                fake = FakeNative(plan.request)
                if kind == 'rate':
                    fake.rate = 48000
                start = profiled_message(plan, 'CONFIGURE', 1, {'plan_sha256': plan.sha256})
                status, channel, qt, loader = self.run_profiled(plan, fake, [start])
                self.assertEqual(status, 1)
                self.assertEqual([message['type'] for message in channel.sent], ['FAILURE', 'TERMINAL'])
                self.assertEqual(channel.sent[-1]['payload']['primary'], 'FAILED')
                self.assertIsNone(qt.format)
                if kind == 'content':
                    loader.assert_not_called()
                else:
                    loader.assert_called_once()
                    self.assertEqual(fake.events[-2:], ['unload', 'deinit'])

    def test_profiled_preconfigure_deadline_rechecked_after_receive(self):
        plan = self.profiled_plan()
        configure = profiled_message(plan, 'CONFIGURE', 1, {'plan_sha256': plan.sha256})
        status, channel, qt, loader = self.run_profiled(plan, FakeNative(plan.request), [configure], receive_delay=15)
        self.assertEqual(status, 1)
        loader.assert_not_called()
        self.assertIsNone(qt.format)
        self.assertEqual(channel.sent[0]['payload']['error'], 'RuntimeError: Startup deadline')
        self.assertEqual(channel.sent[-1]['payload']['primary'], 'FAILED')

    def test_profiled_reader_rejects_ready_substitutions_and_plan_pin_covers_options(self):
        plan = self.profiled_plan()
        changed = self.profiled_plan(expected_options=((OPTIONS[0][0], 'ntsc'), OPTIONS[1]))
        self.assertNotEqual(plan.sha256, changed.sha256)
        transcript = profiled_protocol.ProfiledTranscript(plan, plan.sha256)
        transcript.observe('parent', profiled_message(plan, 'CONFIGURE', 1, {'plan_sha256': plan.sha256}))
        ready = transcript.ready_payload(options=dict(OPTIONS), source_rate=32040, fps=60, width=256, height=224)
        for fields in ({'plan_sha256': changed.sha256}, {'options_sha256': 'c' * 64}, {'source_sample_rate': 44100}):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, 'READY differs'):
                transcript.observe('worker', profiled_message(plan, 'READY', 1, {**ready, **fields}))
        transcript.observe('worker', profiled_message(plan, 'READY', 1, ready))
        self.assertEqual(transcript.state, 'READY')

    def test_profiled_codec_refs_fit_and_refuse_v1_or_malformed_packets(self):
        plan = self.profiled_plan()
        configure = profiled_message(plan, 'CONFIGURE', 1, {'plan_sha256': plan.sha256})
        wire = profiled_protocol.encode(configure)
        self.assertEqual(profiled_protocol.decode(wire), configure)
        with self.assertRaisesRegex(ValueError, 'version'):
            protocol.Decoder().feed(wire)
        for bad in (wire + wire, wire[:-1], wire + b'\0' * 4096):
            with self.subTest(size=len(bad)), self.assertRaises(ValueError):
                profiled_protocol.decode(bad)
        terminal = {'primary': 'FAILED', 'frames': 0, 'cleanup': ['Ω' * 512] * 8}
        with self.assertRaisesRegex(ValueError, 'byte budget'):
            profiled_protocol.encode(profiled_message(plan, 'TERMINAL', 3, terminal))
        fitted = profiled_protocol.fit_diagnostics('TERMINAL', terminal)
        self.assertEqual(len(fitted['cleanup']), 8)
        for item in fitted['cleanup']:
            self.assertTrue(item.endswith('...'))
        self.assertLess(len(profiled_protocol.encode(profiled_message(plan, 'TERMINAL', 3, fitted))), 4096)


def profiled_message(plan, kind, sequence, payload):
    return {'version': 2, 'run_id': plan.request.run_id, 'type': kind, 'sequence': sequence, 'payload': payload}


class FakeProfileChannel:
    def __init__(self, commands, *, on_receive, allow_stop):
        self.commands = deque(commands)
        self.on_receive = on_receive
        self.allow_stop = allow_stop
        self.configured = False
        self.sent = []
        self.wire = []

    def receive(self):
        if not self.commands:
            return None
        message = self.commands[0]
        if message is not None:
            sent = {record['type'] for record in self.sent}
            if self.configured and message['type'] == 'START' and 'READY' not in sent:
                return None
            if message['type'] == 'STOP' and ('STATUS' not in sent or not self.allow_stop()):
                return None
            self.configured |= message['type'] == 'CONFIGURE'
            self.on_receive()
        return self.commands.popleft()

    def send(self, message):
        packet = profiled_protocol.encode(message)
        self.wire.append(packet)
        self.sent.append(profiled_protocol.decode(packet))


class FakeQt:
    def __init__(self):
        self.now = 100.0
        self.exit_status = None
        self.format = None
        self.written = 0
        self.tick = None
        self.on_paint = lambda _: None
        self.on_tick = lambda: None
        self.sink_stopped = False
        app = SimpleNamespace(exec=self.exec, exit=self.exit, setQuitOnLastWindowClosed=Mock())
        timer = SimpleNamespace(timeout=SimpleNamespace(connect=self.connect), setInterval=Mock(),
                                start=Mock(), stop=Mock())
        keys = {name: index for index, name in enumerate(('Z', 'Shift', 'Return', 'Up', 'Down', 'Left', 'Right', 'X'))}
        qt = SimpleNamespace(Key=SimpleNamespace(**{f'Key_{key}': value for key, value in keys.items()}),
                             AlignmentFlag=SimpleNamespace(AlignCenter=0), FocusPolicy=SimpleNamespace(StrongFocus=0),
                             AspectRatioMode=SimpleNamespace(IgnoreAspectRatio=0))
        format_type = Mock(side_effect=self.make_format, SampleFormat=SimpleNamespace(Int16=0))
        image = Mock(side_effect=self.paint, Format=SimpleNamespace(Format_RGB888=0))
        audio_device = SimpleNamespace(isNull=lambda: False, isFormatSupported=lambda _: True)
        self.modules = {
            'PyQt6.QtCore': SimpleNamespace(Qt=qt, QTimer=lambda: timer),
            'PyQt6.QtGui': SimpleNamespace(QImage=image, QPixmap=Mock()),
            'PyQt6.QtWidgets': SimpleNamespace(QApplication=lambda _: app, QLabel=FakeLabel),
            'PyQt6.QtMultimedia': SimpleNamespace(QAudioFormat=format_type, QAudioSink=self.make_sink,
                                                QMediaDevices=SimpleNamespace(defaultAudioOutput=lambda: audio_device)),
        }

    def exit(self, status):
        self.exit_status = status

    def exec(self):
        for _ in range(200):
            self.tick()
            if self.exit_status is not None:
                return self.exit_status
            self.on_tick()
            self.now += 0.002
            sleep(0.002)  # Give the owner a turn without advancing its synthetic clock too fast.
        raise AssertionError('Fake worker did not terminate')

    def connect(self, tick):
        self.tick = tick

    def make_format(self):
        self.format = Mock()
        return self.format

    def paint(self, data, *_):
        self.on_paint(data)
        return Mock()

    def make_sink(self, *_):
        return SimpleNamespace(setBufferSize=Mock(), stateChanged=SimpleNamespace(connect=Mock()),
                               stop=lambda: setattr(self, 'sink_stopped', True),
                               error=lambda: SimpleNamespace(value=0), bytesFree=lambda: 48000,
                               state=lambda: SimpleNamespace(name='ActiveState'),
                               start=lambda: SimpleNamespace(write=self.write))

    def write(self, block):
        self.written += len(block)
        return len(block)


class FakeLabel:
    def __getattr__(self, name):
        return Mock()

    def height(self):
        return 720

    def width(self):
        return 768
