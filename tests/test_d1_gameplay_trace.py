"""Observe the exact fixture inputs through fake ABI exports and the SDK worker entry."""

import ctypes as C
from dataclasses import FrozenInstanceError, replace
from hashlib import sha256
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from services.libretro_runtime import abi, core, worker
from services.libretro_runtime.gameplay_trace import CORE_SHA256, FIXTURE_SHA256, TRACE_FRAMES, GameplayTrace
from services.libretro_runtime.models import LaunchRequest


RUN = '9876543210abcdef' * 2
AB = (1 << 8) | 1


def request():
    return LaunchRequest(RUN, '/d1/core/fceumm_libretro.so', CORE_SHA256, '/d1/content/diagnostic.nes',
                         FIXTURE_SHA256, '/d1/system', '/d1/save', '1' * 64)


class FakeNative:
    def __init__(self):
        self.callbacks = {}
        self.name = C.create_string_buffer(b'FCEUmm')
        self.ext = C.create_string_buffer(b'nes')
        self.pixels = C.create_string_buffer(256 * 224 * 2)
        self.action = self.frame
        self.exports = SimpleNamespace()
        for symbol, action in {
            'api_version': lambda: 1, 'get_system_info': self.info, 'get_system_av_info': self.av,
            'init': lambda: None, 'deinit': lambda: None, 'load_game': lambda _: True,
            'unload_game': lambda: None, 'set_controller_port_device': lambda *_: None,
            'run': lambda: self.action(),
        }.items():
            setattr(self.exports, 'retro_' + symbol, Mock(side_effect=action))
        for symbol in ('environment', 'video_refresh', 'audio_sample', 'audio_sample_batch', 'input_poll', 'input_state'):
            setattr(self.exports, 'retro_set_' + symbol,
                    Mock(side_effect=lambda cb, name=symbol: self.callbacks.update({name: cb})))

    def info(self, result):
        info = C.cast(result, C.POINTER(abi.SystemInfo)).contents
        info.library_name = C.addressof(self.name)
        info.valid_extensions = C.addressof(self.ext)
        info.need_fullpath = True

    def av(self, result):
        av = C.cast(result, C.POINTER(abi.AVInfo)).contents
        av.geometry = abi.Geometry(256, 224, 256, 224, 4 / 3)
        av.timing = abi.Timing(60, 48000)

    def image(self):
        self.callbacks['video_refresh'](C.addressof(self.pixels), 256, 224, 512)

    def query(self, button, *, port=0):
        return self.callbacks['input_state'](port, abi.RETRO_DEVICE_JOYPAD, 0, button)

    def frame(self):
        self.callbacks['input_poll']()
        self.returned = (self.query(8) << 8) | self.query(0)
        self.image()


class GameplayTraceTests(TestCase):
    def prepared(self, trace):
        session = core.CoreSession(request(), gameplay_trace=trace)
        session.environment.registered = True
        fake = FakeNative()
        with patch.object(core, 'check_file', return_value=(1, 2, 3, 4, 5)), \
                patch.object(core.C, 'CDLL', return_value=fake.exports):
            session.prepare()
        self.addCleanup(session.close)
        return session, fake

    def test_only_one_bounded_window_records_exact_delivered_masks_and_rgb(self):
        records = []
        trace = GameplayTrace(RUN, lambda record, rgb: records.append((record, rgb)))
        session, fake = self.prepared(trace)
        schedule = [0] * 16 + [1 << 8] * 6 + [0] * 6 + [1] * 6 + [0] * 6
        self.assertEqual(len(schedule), TRACE_FRAMES)
        for mask in schedule + [AB, AB]:
            session.input.set_button(8, bool(mask & (1 << 8)))
            session.input.set_button(0, bool(mask & 1))
            session.run_frame()
            self.assertEqual(fake.returned, mask)
        self.assertEqual(session.frames, TRACE_FRAMES + 2)
        self.assertEqual(trace.count, TRACE_FRAMES)
        self.assertEqual(len(records), TRACE_FRAMES)
        for ordinal, (expected, (observed, rgb)) in enumerate(zip(schedule, records, strict=True), 1):
            self.assertEqual((observed.run_id, observed.core_sha256, observed.content_sha256),
                             (RUN, CORE_SHA256, FIXTURE_SHA256))
            self.assertEqual((observed.frame, observed.callback_sequence), (ordinal, ordinal))
            self.assertEqual((observed.polled_mask, observed.queried_mask, observed.returned_mask), (expected, AB, expected))
            self.assertEqual((observed.width, observed.height, rgb), (256, 224, bytes(256 * 224 * 3)))
            self.assertEqual(observed.rgb_sha256, sha256(rgb).hexdigest())
        with self.assertRaises(FrozenInstanceError):
            records[0][0].returned_mask = AB

    def test_missing_native_poll_and_missing_query_are_distinct_from_neutral(self):
        records = []
        trace = GameplayTrace(RUN, lambda record, _rgb: records.append(record), first_frame=2)
        session, fake = self.prepared(trace)
        session.run_frame()
        session.input.clear()  # A focus event calls Joypad.poll outside the core callback.
        fake.action = fake.image
        session.run_frame()
        self.assertEqual((records[0].frame, records[0].polled_mask, records[0].queried_mask), (2, None, 0))
        session.input.set_button(8, True)

        def query_other():
            fake.callbacks['input_poll']()
            fake.query(8, port=1)
            fake.query(0)
            fake.image()

        fake.action = query_other
        session.run_frame()
        self.assertEqual((records[1].polled_mask, records[1].queried_mask, records[1].returned_mask), (1 << 8, 1, 0))

    def test_pending_key_change_cannot_replace_the_mask_sampled_by_core(self):
        sink = Mock()
        session, fake = self.prepared(GameplayTrace(RUN, sink))
        session.input.set_button(8, True)

        def after_poll_change():
            fake.callbacks['input_poll']()
            session.input.set_button(8, False)
            self.assertEqual(fake.query(8), 1)
            fake.query(0)
            fake.image()

        fake.action = after_poll_change
        session.run_frame()
        observed, _ = sink.call_args.args
        self.assertEqual((observed.polled_mask, observed.returned_mask), (1 << 8, 1 << 8))

    def test_inconsistent_poll_or_video_fails_without_reusing_frame(self):
        for defect in ('query before poll', 'repeat poll', 'missing image', 'duplicate image'):
            with self.subTest(defect=defect):
                sink = Mock()
                trace = GameplayTrace(RUN, sink)
                session, fake = self.prepared(trace)
                session.run_frame()

                def invalid():
                    if defect == 'query before poll':
                        fake.query(0)
                    elif defect == 'repeat poll':
                        fake.callbacks['input_poll']()
                        fake.callbacks['input_poll']()
                    elif defect == 'duplicate image':
                        fake.callbacks['video_refresh'](None, 0, 0, 0)

                fake.action = invalid
                with self.assertRaises(RuntimeError if 'poll' in defect else ValueError):
                    session.run_frame()
                self.assertEqual(sink.call_count, 1)
                self.assertEqual(trace.count, 1)
                with self.assertRaises(RuntimeError):
                    session.run_frame()

    def test_uncertain_retention_never_reissues_the_frame(self):
        retain = Mock(side_effect=OSError('fixture evidence delivery uncertain'))
        trace = GameplayTrace(RUN, retain)
        session, fake = self.prepared(trace)
        with self.assertRaisesRegex(OSError, 'delivery uncertain'):
            session.run_frame()
        with self.assertRaisesRegex(RuntimeError, 'delivery uncertain'):
            session.run_frame()
        self.assertEqual(retain.call_count, 1)
        self.assertEqual(fake.exports.retro_run.call_count, 1)
        self.assertEqual((trace.count, session.frames), (0, 1))

    def test_run_and_artifact_pins_are_checked_before_binding(self):
        for change in ({'run_id': 'e' * 32}, {'core_sha256': 'a' * 64}, {'content_sha256': 'c' * 64},
                       {'core_path': '/other/fceumm_libretro.so'}, {'content_path': '/other/diagnostic.nes'}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'exact run, core or fixture'):
                core.CoreSession(replace(request(), **change), gameplay_trace=GameplayTrace(RUN, Mock()))
        trace = GameplayTrace(RUN, Mock())
        core.CoreSession(request(), gameplay_trace=trace)
        with self.assertRaisesRegex(ValueError, 'single-use'):
            core.CoreSession(request(), gameplay_trace=trace)
        with self.assertRaisesRegex(ValueError, 'frame bound'):
            GameplayTrace(RUN, Mock(), first_frame=480)

    def test_worker_entry_injects_trace_separately_from_v1_message_processing(self):
        channel = Mock()
        trace = GameplayTrace(RUN, Mock())

        def make(used_channel, make_session, *, headless):
            self.assertIs(used_channel, channel)
            self.assertFalse(headless)
            return make_session(request())

        with patch.object(worker, '_run_worker', side_effect=make):
            self.assertIsNone(worker.run_worker(channel)._gameplay_trace)
            self.assertIs(worker.run_worker(channel, gameplay_trace=trace)._gameplay_trace, trace)
        self.assertFalse(channel.mock_calls)
