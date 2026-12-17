from ctypes import addressof, create_string_buffer
from threading import current_thread
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from services.libretro_runtime.core import CoreSession
from services.libretro_runtime.core_acquisition import PinnedCoreArtifact
from services.libretro_runtime.core_profiles import CoreBuildPin, core_profile_for
from services.libretro_runtime.profiled_request import ProfiledCoreRequest


CAPACITY = 65536


def loaded(profile_key='platform.sega.genesis', *, advertised=CAPACITY, fill=0xff):
    profile = core_profile_for(profile_key)
    suffix = sorted(profile.content_suffixes)[0]
    artifact = PinnedCoreArtifact(profile.filename, 100, '1' * 64)
    expected = CoreBuildPin(artifact, profile.source_commit, '2' * 64)
    request = ProfiledCoreRequest('fake', profile_key, artifact, expected, f'/d1/core/{artifact.filename}',
                                  '/d1/content/fake' + suffix, '3' * 64, 'fixture', ())
    session = CoreSession(request)
    storage = create_string_buffer(bytes([fill]) * CAPACITY, CAPACITY)
    session.loaded = True
    session.phase = 'prepared'
    session._native_owner = current_thread()
    session.lib = SimpleNamespace(retro_get_memory_size=Mock(return_value=advertised),
                                  retro_get_memory_data=Mock(return_value=addressof(storage)))
    return session, storage


class GxRestoreTests(TestCase):
    def test_exact_trimmed_prefix_with_verified_erased_suffix_for_both_profiles(self):
        for platform in ('platform.sega.genesis', 'platform.sega.master.system'):
            with self.subTest(platform=platform):
                session, backing = loaded(platform)
                session.restore_sram(b'\x00\x7f\xff\x04')
                self.assertEqual(backing.raw, b'\x00\x7f\xff\x04' + b'\xff' * (CAPACITY - 4))

    def test_full_save_does_not_depend_on_initial_fill(self):
        session, backing = loaded(fill=0)
        data = b'\x86' * CAPACITY
        session.restore_sram(data)
        self.assertEqual(backing.raw, data)

    def test_short_prefix_refuses_any_non_erased_suffix_without_mutation(self):
        session, backing = loaded()
        backing[-1] = 0
        before = backing.raw
        with self.assertRaisesRegex(ValueError, 'erased backing suffix'):
            session.restore_sram(b'\x7f')
        self.assertEqual(backing.raw, before)

    def test_post_frame_refuses_before_native_queries(self):
        session, backing = loaded(advertised=17)
        session.phase = 'running'
        session.frames = 1
        with self.assertRaisesRegex(RuntimeError, 'pre-frame capacity'):
            session.restore_sram(b'\x05' * 17)
        session.lib.retro_get_memory_size.assert_not_called()
        session.lib.retro_get_memory_data.assert_not_called()
        self.assertEqual(backing.raw, b'\xff' * CAPACITY)

    def test_pre_frame_capacity_and_pointer_are_required(self):
        for reported in (0, 111, CAPACITY + 1):
            with self.subTest(reported=reported):
                session, backing = loaded(advertised=reported)
                with self.assertRaises((NotImplementedError, ValueError)):
                    session.restore_sram(b'\x00')
                session.lib.retro_get_memory_data.assert_not_called()
                self.assertEqual(backing.raw, b'\xff' * CAPACITY)
        session, backing = loaded()
        session.lib.retro_get_memory_data.return_value = None
        with self.assertRaisesRegex(RuntimeError, 'invalid save RAM region'):
            session.restore_sram(b'\x00')
        self.assertEqual(backing.raw, b'\xff' * CAPACITY)

    def test_wrong_type_or_size_is_refused_before_native_queries(self):
        for data in (b'', b'0' * (CAPACITY + 1), bytearray(b'3')):
            with self.subTest(size=len(data)):
                session, _ = loaded()
                with self.assertRaises((TypeError, ValueError)):
                    session.restore_sram(data)
                session.lib.retro_get_memory_size.assert_not_called()

    def test_other_profiles_keep_exact_size_and_running_restore(self):
        session, backing = loaded('platform.nintendo.snes', advertised=2)
        session.phase = 'running'
        session.frames = 1
        with self.assertRaisesRegex(ValueError, 'region size'):
            session.restore_sram(b'1')
        session.restore_sram(b'12')
        self.assertEqual(backing.raw[:3], b'12\xff')
