"""Test D1 persistence against Python callables with real bounded ctypes buffers."""
import ctypes as C
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase
from unittest.mock import patch

from services.libretro_runtime import abi, core
from services.libretro_runtime.models import LaunchRequest


class FakeEntry:
    def __init__(self, action):
        self.action = action
        self.calls = []
        self.argtypes = self.restype = None

    def __call__(self, *args):
        self.calls.append(args)
        return self.action(*args)


class FakeCore:
    def __init__(self):
        self.name = C.create_string_buffer(b'FCEUmm')
        self.extensions = C.create_string_buffer(b'nes')
        self.sram = C.create_string_buffer(b'<a\0bc>', 6)
        self.serialized = b'a\0bc'
        for name, action in {
            'api_version': lambda: 1,
            'get_system_info': self.system_info,
            'get_system_av_info': self.system_av,
            'init': lambda: None,
            'deinit': lambda: None,
            'load_game': lambda _: True,
            'unload_game': lambda: None,
            'run': lambda: None,
            'set_controller_port_device': lambda *_: None,
            'get_memory_size': lambda _: 4,
            'get_memory_data': lambda _: C.addressof(self.sram) + 1,
            'serialize_size': lambda: len(self.serialized),
            'serialize': self.serialize,
            'unserialize': lambda *_: True,
        }.items():
            setattr(self, 'retro_' + name, FakeEntry(action))
        for name in ('environment', 'video_refresh', 'audio_sample', 'audio_sample_batch',
                     'input_poll', 'input_state'):
            setattr(self, 'retro_set_' + name, FakeEntry(lambda _: None))

    def system_info(self, ref):
        info = C.cast(ref, C.POINTER(abi.SystemInfo)).contents
        info.library_name = C.addressof(self.name)
        info.valid_extensions = C.addressof(self.extensions)
        info.need_fullpath = True

    def system_av(self, ref):
        av = C.cast(ref, C.POINTER(abi.AVInfo)).contents
        av.geometry = abi.Geometry(256, 224, 256, 224, 4 / 3)
        av.timing = abi.Timing(60.0988, 48000)

    def serialize(self, target, size):
        C.memmove(target, self.serialized, size)
        return True


def request():
    return LaunchRequest(
        'test-persistence', '/artifact/core.so', '1' * 64, '/artifact/game.nes',
        '2' * 64, '/system', '/save', '3' * 64,
    )


class CorePersistenceTests(TestCase):
    def prepared(self, library=None):
        library = library or FakeCore()
        session = core.CoreSession(request())
        session.environment.registered = True
        with (patch.object(core.C, 'CDLL', return_value=library) as loader,
              patch.object(core, 'check_file', return_value=(1, 2, 3, 4, 5)),
              patch.object(core.platform, 'system', return_value='Linux'),
              patch.object(core.platform, 'machine', return_value='x86_64')):
            session.prepare()
        loader.assert_called_once()
        self.addCleanup(session.close)
        return session, library

    def test_existing_prepare_run_and_close_need_no_persistence_exports(self):
        library = FakeCore()
        for name in abi._PERSISTENCE_ABI:
            delattr(library, name)
        session, _ = self.prepared(library)
        session.run_frame()
        self.assertEqual(session.frames, 1)
        with self.assertRaisesRegex(NotImplementedError, 'retro_get_memory_size'):
            session.snapshot_sram()
        with self.assertRaisesRegex(NotImplementedError, 'retro_serialize_size'):
            session.serialize_state()
        self.assertEqual(session.close(), ())
        self.assertEqual(len(library.retro_deinit.calls), 1)

    def test_individual_missing_entry_points_refuse_without_poisoning_the_session(self):
        session, library = self.prepared()
        del library.retro_get_memory_data, library.retro_serialize, library.retro_unserialize
        for name, operation in (('retro_get_memory_data', session.snapshot_sram),
                                ('retro_serialize', session.serialize_state),
                                ('retro_unserialize', lambda: session.unserialize_state(b'blob'))):
            with self.subTest(symbol=name), self.assertRaisesRegex(NotImplementedError, name):
                operation()
        session.run_frame()
        self.assertEqual(session.frames, 1)

    def test_sram_returns_a_copy_and_writes_only_the_reported_region(self):
        session, library = self.prepared()
        self.assertIsNone(library.retro_get_memory_size.argtypes)
        snapshot = session.snapshot_sram()
        session.run_frame()
        session.restore_sram(b'z\0yx')
        self.assertEqual(snapshot, b'a\0bc')
        self.assertEqual(library.sram.raw, b'<z\0yx>')
        self.assertEqual(library.retro_get_memory_size.calls, [(0,), (0,)])
        self.assertEqual(library.retro_get_memory_data.calls, [(0,), (0,)])
        self.assertEqual(library.retro_get_memory_size.argtypes, [C.c_uint])
        self.assertIs(library.retro_get_memory_size.restype, C.c_size_t)
        self.assertEqual(library.retro_get_memory_data.argtypes, [C.c_uint])
        self.assertIs(library.retro_get_memory_data.restype, C.c_void_p)

    def test_sram_rejects_mismatched_or_invalid_input_before_getting_pointer(self):
        session, library = self.prepared()
        for payload in (b'', b'123', b'12345', bytearray(b'1234')):
            with self.subTest(payload=payload), self.assertRaises((TypeError, ValueError)):
                session.restore_sram(payload)
        self.assertEqual(library.retro_get_memory_data.calls, [])
        self.assertEqual(library.sram.raw, b'<a\0bc>')

    def test_sram_checks_size_and_pointer_before_copying(self):
        session, library = self.prepared()
        with patch.object(core.C, 'string_at') as read:
            for size, expected in ((0, NotImplementedError), (True, RuntimeError),
                                   (-1, RuntimeError), (core.MAX_SRAM_BYTES + 1, RuntimeError)):
                library.retro_get_memory_size.action = lambda _, size=size: size
                with self.subTest(size=size), self.assertRaises(expected):
                    session.snapshot_sram()
            self.assertEqual(library.retro_get_memory_data.calls, [])
            library.retro_get_memory_size.action = lambda _: 4
            for pointer in (None, 0, -1, core._ADDRESS_SPACE - 3):
                library.retro_get_memory_data.action = lambda _, pointer=pointer: pointer
                with self.subTest(pointer=pointer), self.assertRaisesRegex(RuntimeError, 'invalid save RAM'):
                    session.snapshot_sram()
            read.assert_not_called()

    def test_serialize_and_restore_use_exact_c_signatures(self):
        session, library = self.prepared()
        snapshot = session.serialize_state()
        self.assertEqual(snapshot, b'a\0bc')
        payload = b'longer\0historical-state'

        def record_restore(address, size):
            self.assertEqual(size, len(payload))
            self.assertEqual(C.string_at(address, size), payload)
            # A buggy core can overwrite its input buffer without changing caller bytes.
            C.memmove(address, b'x', 1)
            return True

        library.retro_unserialize.action = record_restore
        session.unserialize_state(payload)
        self.assertEqual(payload, b'longer\0historical-state')
        self.assertEqual(library.retro_serialize_size.argtypes, [])
        self.assertIs(library.retro_serialize_size.restype, C.c_size_t)
        for function in (library.retro_serialize, library.retro_unserialize):
            self.assertEqual(function.argtypes, [C.c_void_p, C.c_size_t])
            self.assertIs(function.restype, C.c_bool)

    def test_unavailable_or_oversized_state_does_not_allocate_or_pass_a_buffer(self):
        session, library = self.prepared()
        with patch.object(core.C, 'create_string_buffer') as allocate:
            for size, expected in ((0, NotImplementedError), (core.MAX_STATE_BYTES + 1, RuntimeError)):
                library.retro_serialize_size.action = lambda size=size: size
                with self.subTest(size=size), self.assertRaises(expected):
                    session.serialize_state()
                with self.assertRaises(expected):
                    session.unserialize_state(b'four')
            allocate.assert_not_called()
        self.assertEqual(library.retro_serialize.calls, [])
        self.assertEqual(library.retro_unserialize.calls, [])

    def test_oversized_or_non_bytes_input_does_not_enter_native_abi(self):
        session, library = self.prepared()
        with patch.object(core, 'MAX_STATE_BYTES', 4):
            for payload in (b'', bytearray(b'test'), b'12345'):
                with self.subTest(payload=payload), self.assertRaises((TypeError, ValueError)):
                    session.unserialize_state(payload)
        self.assertEqual(library.retro_serialize_size.calls, [])
        self.assertEqual(library.retro_unserialize.calls, [])

    def test_serialize_refusal_returns_no_bytes_and_keeps_original_state_usable(self):
        session, library = self.prepared()

        def reject_after_output(address, size):
            library.serialize(address, size)
            return False

        library.retro_serialize.action = reject_after_output
        with self.assertRaisesRegex(RuntimeError, 'did not serialize'):
            session.serialize_state()
        session.run_frame()
        self.assertEqual(session.frames, 1)

    def test_unserialize_refusal_poisoned_session_can_still_close(self):
        session, library = self.prepared()
        library.retro_unserialize.action = lambda *_: False
        with self.assertRaisesRegex(RuntimeError, 'may have partially restored'):
            session.unserialize_state(b'bad')
        with self.assertRaisesRegex(RuntimeError, 'may have partially restored'):
            session.run_frame()
        self.assertEqual(library.retro_run.calls, [])
        self.assertEqual(session.close(), ())
        self.assertEqual(len(library.retro_unload_game.calls), 1)

    def test_callback_failure_prevents_returning_a_snapshot(self):
        session, library = self.prepared()

        def callback_failed(address, size):
            library.serialize(address, size)
            session.fail('primary callback failure')
            return True

        library.retro_serialize.action = callback_failed
        with self.assertRaisesRegex(RuntimeError, 'primary callback failure'):
            session.serialize_state()
        self.assertEqual(session.failure, 'primary callback failure')

    def test_exception_during_mutation_fails_closed(self):
        session, library = self.prepared()

        def failed_copy(*_):
            raise OSError('copy fault')

        with patch.object(core.C, 'memmove', side_effect=failed_copy):
            with self.assertRaisesRegex(OSError, 'copy fault'):
                session.restore_sram(b'abcd')
        with self.assertRaisesRegex(RuntimeError, 'copy fault'):
            session.run_frame()
        self.assertEqual(library.retro_run.calls, [])

    def test_persistence_rejects_unprepared_and_closed_sessions(self):
        session = core.CoreSession(request())
        with self.assertRaisesRegex(RuntimeError, 'requires loaded content'):
            session.snapshot_sram()
        session, library = self.prepared()
        session.close()
        with self.assertRaisesRegex(RuntimeError, 'requires loaded content'):
            session.serialize_state()
        self.assertEqual(library.retro_serialize_size.calls, [])

    def test_prepare_thread_owns_native_access(self):
        session, library = self.prepared()
        with ThreadPoolExecutor(max_workers=1) as thread:
            for operation in (session.snapshot_sram, session.serialize_state,
                              session.run_frame, session.close):
                with self.subTest(operation=operation.__name__):
                    with self.assertRaisesRegex(RuntimeError, 'preparing thread'):
                        thread.submit(operation).result(timeout=3)
        self.assertEqual(library.retro_unload_game.calls, [])
        self.assertEqual(library.retro_get_memory_size.calls, [])
        self.assertEqual(library.retro_serialize_size.calls, [])
        self.assertEqual(library.retro_run.calls, [])

    def test_persistence_and_close_cannot_reenter_from_a_frame(self):
        session, library = self.prepared()

        def frame():
            for operation in (session.snapshot_sram, session.serialize_state, session.close):
                with self.assertRaisesRegex(RuntimeError, 'operation in progress'):
                    operation()

        library.retro_run.action = frame
        session.run_frame()
        self.assertEqual(session.frames, 1)
        self.assertEqual(session.snapshot_sram(), b'a\0bc')
        self.assertEqual(library.retro_unload_game.calls, [])
